"""The Agent Inspector's HTTP surface: read-only views over the run store.

Deliberately a separate, tiny app rather than routes on the agent's API: it
reads the files the agent writes, so it inspects runs from the CLI, the API and
any other process alike, keeps working while the agent is down, and adds
nothing to the agent's attack surface. It binds to ``127.0.0.1`` by default
and has no write endpoints.

Every number it serves is computed by
:func:`~agent_starter_demo.domain.execution.projection.summarize` from recorded
events — the page draws what the store holds and nothing else.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

from agent_starter_demo.domain.execution.events import EventType, ExecutionEvent
from agent_starter_demo.domain.execution.projection import RunSummary, summarize
from agent_starter_demo.infrastructure.inspector.store import (
    InvalidRunIdError,
    JsonlRunStore,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from starlette.types import ASGIApp, Receive, Scope, Send

_STATIC = Path(__file__).with_name("static")
_TERMINAL = frozenset({EventType.RUN_COMPLETED, EventType.RUN_FAILED})
_POLL_SECONDS = 0.4
_HEARTBEAT_SECONDS = 10.0
_MAX_STREAM_SECONDS = 30 * 60


def _summary_dict(summary: RunSummary) -> dict[str, Any]:
    data = summary.model_dump(mode="json")
    data["loops"] = summary.loops
    data["prior_messages"] = summary.prior_messages
    return data


# Host names a loopback-bound inspector answers to. Checking the Host header is
# what defeats DNS rebinding: a page on another origin that re-resolves its
# name to 127.0.0.1 still sends its own name as Host, and is refused.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def host_name(header: str) -> str | None:
    """The host part of a ``Host`` header, without port or IPv6 brackets.

    ``urlsplit`` parses ``[::1]:8765`` correctly; Starlette 0.52's
    ``TrustedHostMiddleware`` splits on the first ``:`` and compares ``"["``,
    so it refused every request to an IPv6-bound inspector.
    """
    try:
        return urlsplit(f"//{header}").hostname
    except ValueError:
        return None  # e.g. an unbalanced "[::1"


class HostAllowlistMiddleware:
    """Refuse requests whose ``Host`` is not on the allowlist (pure ASGI)."""

    def __init__(self, app: ASGIApp, allowed_hosts: Sequence[str]) -> None:
        self.app = app
        self.allowed = frozenset(h.strip("[]").lower() for h in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            raw = dict(scope["headers"]).get(b"host", b"").decode("latin-1")
            if host_name(raw) not in self.allowed:
                response = PlainTextResponse("Invalid host header", status_code=400)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    store: JsonlRunStore, *, allowed_hosts: Sequence[str] = LOOPBACK_HOSTS
) -> FastAPI:
    """Build the inspector app over ``store``.

    ``allowed_hosts`` is the Host-header allowlist; add the bind name when
    serving on anything other than loopback.
    """
    app = FastAPI(
        title="Agent Inspector",
        description="Local, read-only views over recorded agent runs.",
        version="0.1.0",
    )
    app.add_middleware(HostAllowlistMiddleware, allowed_hosts=list(allowed_hosts))

    def _load(run_id: str, upto: int | None = None) -> list[ExecutionEvent]:
        try:
            if not store.has_run(run_id):
                raise HTTPException(status_code=404, detail="unknown run")
            events = store.events(run_id)
        except InvalidRunIdError as exc:
            raise HTTPException(status_code=400, detail="invalid run id") from exc
        if upto is not None:
            events = [e for e in events if e.sequence <= upto]
        if not events:
            raise HTTPException(status_code=404, detail="run has no events yet")
        return events

    def _summarize(events: list[ExecutionEvent]) -> RunSummary:
        fingerprint = events[0].graph_version
        topology = store.topology(fingerprint) if fingerprint else None
        return summarize(events, topology)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> str:
        return (_STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "runs": len(store.run_ids())}

    @app.get("/api/runs")
    def list_runs(
        agent_id: str | None = None,
        thread_id: str | None = None,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for run_id in store.run_ids():
            events = store.events(run_id)
            if not events:
                continue
            summary = _summarize(events)
            if agent_id and summary.agent_id != agent_id:
                continue
            if thread_id and summary.thread_id != thread_id:
                continue
            if session_id and summary.session_id != session_id:
                continue
            if status and summary.status.value != status:
                continue
            rows.append(_summary_dict(summary))
            if len(rows) >= limit:
                break
        return rows

    @app.get("/api/runs/{run_id}")
    def get_run(
        run_id: str, upto: int | None = Query(default=None, ge=0)
    ) -> dict[str, Any]:
        """One run: its summary, its events and the topology it ran against.

        ``upto`` replays the run as it stood after event ``upto`` — the
        debugger's step-through — using the same projection as the live view.
        """
        events = _load(run_id, upto)
        fingerprint = events[0].graph_version
        topology = store.topology(fingerprint) if fingerprint else None
        return {
            "summary": _summary_dict(summarize(events, topology)),
            "events": [e.model_dump(mode="json") for e in events],
            "topology": topology.model_dump(mode="json") if topology else None,
            "total_events": len(store.events(run_id)),
        }

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(run_id: str, request: Request) -> StreamingResponse:
        """Server-sent events: each recorded event as it is appended.

        SSE rather than a WebSocket because the flow is one-way and the browser
        reconnects on its own (resuming from ``Last-Event-ID``). The stream
        ends after the run's terminal event.
        """
        await asyncio.to_thread(_load, run_id)  # 400 / 404 before the stream opens
        resume = request.headers.get("last-event-id")
        last = int(resume) if resume and resume.isdigit() else -1

        async def events() -> AsyncIterator[str]:
            cursor = last
            idle = 0.0
            waited = 0.0
            while waited < _MAX_STREAM_SECONDS:
                if await request.is_disconnected():
                    return
                fresh = await asyncio.to_thread(store.events, run_id, after=cursor)
                for event in fresh:
                    cursor = event.sequence
                    payload = json.dumps(event.model_dump(mode="json"))
                    yield f"id: {cursor}\ndata: {payload}\n\n"
                    if event.event_type in _TERMINAL:
                        yield "event: end\ndata: {}\n\n"
                        return
                if fresh:
                    idle = 0.0
                elif idle >= _HEARTBEAT_SECONDS:
                    idle = 0.0
                    yield ": heartbeat\n\n"
                await asyncio.sleep(_POLL_SECONDS)
                idle += _POLL_SECONDS
                waited += _POLL_SECONDS

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


__all__ = ["create_app"]
