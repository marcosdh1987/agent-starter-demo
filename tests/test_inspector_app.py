"""The inspector's read-only HTTP surface and its entry point.

Most tests populate a store with hand-written events, because the endpoints
are a view over whatever the store holds and the assertions are easier to read
against known data. One test records a real graph run end to end, so the view
is also proven against what the recorder actually writes.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.execution.events import (
    EventStatus,
    EventType,
    ExecutionEvent,
)
from agent_starter_demo.domain.execution.topology import (
    END_NODE,
    START_NODE,
    GraphEdge,
    GraphTopology,
)
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.inspector import (
    JsonlRunStore,
    RecordingGraphRunner,
)
from agent_starter_demo.interface.inspector import app as app_module
from agent_starter_demo.interface.inspector.app import create_app

_T0 = datetime(2026, 1, 1, tzinfo=UTC)

_TOPOLOGY = GraphTopology(
    nodes=(START_NODE, "begin_run", "llm_call", END_NODE),
    edges=(
        GraphEdge(source=START_NODE, target="begin_run"),
        GraphEdge(source="begin_run", target="llm_call"),
        GraphEdge(source="llm_call", target=END_NODE, conditional=True),
    ),
)


def _run_events(
    run_id: str,
    *,
    agent_id: str = "a1",
    thread_id: str = "th1",
    session_id: str = "s1",
    terminal: EventStatus | None = EventStatus.OK,
    graph_version: str | None = _TOPOLOGY.fingerprint,
) -> list[ExecutionEvent]:
    """begin_run -> llm_call, then a terminal event unless ``terminal=None``."""
    common: dict[str, Any] = {
        "run_id": run_id,
        "agent_id": agent_id,
        "agent_version": "1.0",
        "thread_id": thread_id,
        "session_id": session_id,
        "graph_version": graph_version,
    }
    specs: list[dict[str, Any]] = [
        {"event_type": EventType.RUN_STARTED, "input_preview": f"question {run_id}"},
        {
            "event_type": EventType.NODE_STARTED,
            "node_id": "begin_run",
            "task_id": "t1",
            "step": 1,
        },
        {
            "event_type": EventType.NODE_COMPLETED,
            "node_id": "begin_run",
            "task_id": "t1",
            "step": 1,
        },
        {
            "event_type": EventType.NODE_STARTED,
            "node_id": "llm_call",
            "task_id": "t2",
            "step": 2,
        },
        {
            "event_type": EventType.NODE_COMPLETED,
            "node_id": "llm_call",
            "task_id": "t2",
            "step": 2,
        },
    ]
    if terminal is not None:
        escalated = terminal is EventStatus.ESCALATED
        specs.append(
            {
                "event_type": EventType.RUN_COMPLETED,
                "status": terminal,
                "attributes": {
                    "escalated": escalated,
                    "stop_reason": "max_tokens" if escalated else None,
                    "events_dropped": 0,
                },
            }
        )
    return [
        ExecutionEvent(
            event_id=f"{run_id}-{n}",
            timestamp=_T0 + timedelta(seconds=n),
            sequence=n,
            **common,
            **spec,
        )
        for n, spec in enumerate(specs)
    ]


def _write(store: JsonlRunStore, events: list[ExecutionEvent], mtime: float) -> None:
    for event in events:
        store.append(event)
    path = store.root / "runs" / f"{events[0].run_id}.jsonl"
    os.utime(path, (mtime, mtime))


@pytest.fixture
def store(tmp_path) -> JsonlRunStore:
    """Three runs, oldest to newest: completed, escalated, still running."""
    store = JsonlRunStore(tmp_path)
    store.save_topology(_TOPOLOGY)
    _write(store, _run_events("run-ok"), 1_000)
    _write(
        store,
        _run_events(
            "run-esc", thread_id="th2", session_id="s2", terminal=EventStatus.ESCALATED
        ),
        2_000,
    )
    _write(store, _run_events("run-live", agent_id="a2", terminal=None), 3_000)
    return store


@pytest.fixture
def client(store) -> TestClient:
    return TestClient(create_app(store, allowed_hosts=["testserver"]))


def _sse_ids(body: str) -> list[int]:
    return [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]


class TestPages:
    def test_the_index_page_is_served(self, client):
        response = client.get("/")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "Agent Inspector" in response.text

    def test_health_reports_the_run_count(self, client):
        assert client.get("/api/health").json() == {"status": "ok", "runs": 3}


class TestRunList:
    def test_runs_are_listed_newest_first_with_their_summaries(self, client):
        rows = client.get("/api/runs").json()

        assert [row["run_id"] for row in rows] == ["run-live", "run-esc", "run-ok"]
        by_id = {row["run_id"]: row for row in rows}
        assert by_id["run-ok"]["status"] == "ok"
        assert by_id["run-esc"]["status"] == "escalated"
        assert by_id["run-esc"]["stop_reason"] == "max_tokens"
        assert by_id["run-live"]["status"] == "running"
        assert by_id["run-ok"]["loops"] == {}
        assert by_id["run-ok"]["question_preview"] == "question run-ok"

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("agent_id=a2", ["run-live"]),
            ("thread_id=th1", ["run-live", "run-ok"]),
            ("session_id=s2", ["run-esc"]),
            ("status=escalated", ["run-esc"]),
            ("status=running", ["run-live"]),
            ("agent_id=a1&thread_id=th1", ["run-ok"]),
            ("agent_id=nobody", []),
            ("limit=2", ["run-live", "run-esc"]),
        ],
    )
    def test_filters_and_limit(self, client, query, expected):
        rows = client.get(f"/api/runs?{query}").json()
        assert [row["run_id"] for row in rows] == expected

    @pytest.mark.parametrize("limit", [0, 501])
    def test_an_out_of_range_limit_is_rejected(self, client, limit):
        assert client.get(f"/api/runs?limit={limit}").status_code == 422

    def test_a_run_file_with_no_events_yet_is_left_out(self, client, store):
        """A run whose first line is still being written is not a run yet."""
        (store.root / "runs" / "run-empty.jsonl").write_text("", encoding="utf-8")

        rows = client.get("/api/runs").json()

        assert "run-empty" not in [row["run_id"] for row in rows]


class TestRunDetail:
    def test_a_run_comes_with_its_events_and_topology(self, client):
        body = client.get("/api/runs/run-ok").json()

        assert body["total_events"] == 6
        assert [e["sequence"] for e in body["events"]] == list(range(6))
        assert body["topology"]["nodes"] == list(_TOPOLOGY.nodes)
        summary = body["summary"]
        assert summary["status"] == "ok"
        assert summary["current_node"] is None
        assert summary["transitions"] == {
            f"{START_NODE}->begin_run": 1,
            "begin_run->llm_call": 1,
            f"llm_call->{END_NODE}": 1,
        }

    def test_upto_replays_the_run_as_it_stood_mid_way(self, client):
        """The debugger's step-through uses the same projection as the live view."""
        body = client.get("/api/runs/run-ok?upto=3").json()

        assert [e["sequence"] for e in body["events"]] == [0, 1, 2, 3]
        assert body["total_events"] == 6
        assert body["summary"]["status"] == "running"
        assert body["summary"]["current_node"] == "llm_call"
        assert f"llm_call->{END_NODE}" not in body["summary"]["transitions"]

    def test_a_negative_upto_is_rejected(self, client):
        assert client.get("/api/runs/run-ok?upto=-1").status_code == 422

    def test_an_unknown_run_is_404(self, client):
        assert client.get("/api/runs/no-such-run").status_code == 404

    def test_an_id_that_could_escape_the_store_is_400(self, client):
        response = client.get("/api/runs/..x")

        assert response.status_code == 400
        assert response.json()["detail"] == "invalid run id"

    def test_a_run_with_no_events_yet_is_404(self, client, store):
        (store.root / "runs" / "run-empty.jsonl").write_text("", encoding="utf-8")

        response = client.get("/api/runs/run-empty")

        assert response.status_code == 404
        assert "no events" in response.json()["detail"]

    def test_a_run_whose_topology_was_never_saved_has_none(self, client, store):
        _write(store, _run_events("run-orphan", graph_version="0123456789ab"), 4_000)

        body = client.get("/api/runs/run-orphan").json()

        assert body["topology"] is None
        # Without a topology no START/END edges are invented.
        assert body["summary"]["transitions"] == {"begin_run->llm_call": 1}


class TestRunStream:
    def test_a_completed_run_streams_every_event_then_ends(self, client):
        response = client.get("/api/runs/run-ok/stream")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert _sse_ids(response.text) == list(range(6))
        assert response.text.endswith("event: end\ndata: {}\n\n")
        data = [
            json.loads(line[6:])
            for line in response.text.splitlines()
            if line.startswith("data: ") and line != "data: {}"
        ]
        assert data[0]["event_type"] == "run_started"
        assert data[-1]["event_type"] == "run_completed"

    def test_a_reconnecting_browser_resumes_after_the_last_event_it_saw(self, client):
        response = client.get("/api/runs/run-ok/stream", headers={"Last-Event-ID": "3"})

        assert _sse_ids(response.text) == [4, 5]
        assert response.text.endswith("event: end\ndata: {}\n\n")

    def test_a_malformed_last_event_id_replays_from_the_start(self, client):
        response = client.get(
            "/api/runs/run-ok/stream", headers={"Last-Event-ID": "not-a-number"}
        )
        assert _sse_ids(response.text) == list(range(6))

    def test_errors_are_reported_before_the_stream_opens(self, client):
        assert client.get("/api/runs/no-such-run/stream").status_code == 404
        assert client.get("/api/runs/..x/stream").status_code == 400

    def test_a_live_run_streams_what_exists_and_sends_heartbeats(
        self, client, monkeypatch
    ):
        """A run with no terminal event keeps the stream open until the cap."""
        monkeypatch.setattr(app_module, "_POLL_SECONDS", 0.01)
        monkeypatch.setattr(app_module, "_HEARTBEAT_SECONDS", 0.0)
        monkeypatch.setattr(app_module, "_MAX_STREAM_SECONDS", 0.05)

        response = client.get("/api/runs/run-live/stream")

        assert _sse_ids(response.text) == list(range(5))
        assert ": heartbeat" in response.text
        assert "event: end" not in response.text

    def test_a_disconnected_browser_stops_the_polling(self, store):
        """A closed tab must not keep a poller reading the store for 30 minutes.

        Called directly rather than through TestClient, which cannot drop the
        connection mid-response.
        """

        class _GoneRequest:
            headers: dict[str, str] = {}  # noqa: RUF012 - a read-only stub

            async def is_disconnected(self) -> bool:
                return True

        route = next(
            r
            for r in create_app(store).routes
            if getattr(r, "path", "") == "/api/runs/{run_id}/stream"
        )

        async def drain() -> list[Any]:
            response = await route.endpoint("run-live", _GoneRequest())
            return [chunk async for chunk in response.body_iterator]

        assert asyncio.run(drain()) == []


class TestAgainstARecordedRun:
    def test_a_run_recorded_from_the_real_graph_is_served(self, tmp_path):
        """The view must read what the recorder writes, not only hand-made data."""
        llm = MagicMock()
        llm.bind_tools.return_value = llm
        llm.invoke.side_effect = [
            AIMessage("answer", response_metadata={"finish_reason": "stop"}),
            AIMessage("DONE"),
        ]
        config = AgentConfig(
            _env_file=None, openai_api_key="test-key", max_iterations=1
        )
        store = JsonlRunStore(tmp_path)
        with ExitStack() as stack:
            for target in (
                "agent_starter_demo.infrastructure.graph.nodes.build_llm",
                "agent_starter_demo.infrastructure.graph.builder.build_llm",
            ):
                try:
                    stack.enter_context(patch(target, return_value=llm))
                except (AttributeError, ModuleNotFoundError):
                    continue
            runner = RecordingGraphRunner(
                build_graph(config, []), store, agent_id="real", agent_version="1"
            )
            runner.invoke(
                {
                    "messages": [HumanMessage(content="hello")],
                    "iteration": 0,
                    "max_iterations": 1,
                    "reflection_notes": "",
                    "stop_reason": "",
                    "escalated": False,
                    "tool_call_count": 0,
                    "run_started_at": 0.0,
                    "resume_count": 0,
                }
            )
        client = TestClient(create_app(store, allowed_hosts=["testserver"]))

        (row,) = client.get("/api/runs?agent_id=real").json()
        body = client.get(f"/api/runs/{row['run_id']}").json()

        assert body["summary"]["status"] == "ok"
        assert body["summary"]["question_preview"] == "hello"
        # The page's "continues / new" marker reads this derived number, in
        # the run list and in the run itself. No checkpointer, one message.
        assert row["prior_messages"] == body["summary"]["prior_messages"] == 0
        assert body["summary"]["input_messages"] == 1
        assert body["topology"] == runner.topology.model_dump(mode="json")
        first_node = next(
            e["node_id"] for e in body["events"] if e["event_type"] == "node_started"
        )
        assert body["summary"]["transitions"][f"{START_NODE}->{first_node}"] == 1
        stream = client.get(f"/api/runs/{row['run_id']}/stream")
        assert stream.text.endswith("event: end\ndata: {}\n\n")


class TestEntryPoint:
    @pytest.fixture
    def served(self, monkeypatch) -> list[dict[str, Any]]:
        main_module = importlib.import_module(
            "agent_starter_demo.interface.inspector.__main__"
        )
        calls: list[dict[str, Any]] = []

        def fake_run(app: Any, **kwargs: Any) -> None:
            calls.append({"app": app, **kwargs})

        monkeypatch.setattr(main_module.uvicorn, "run", fake_run)
        return calls

    def test_it_serves_on_loopback_by_default(self, served, tmp_path, capsys):
        main_module = importlib.import_module(
            "agent_starter_demo.interface.inspector.__main__"
        )

        assert main_module.main(["--dir", str(tmp_path)]) == 0

        (call,) = served
        assert isinstance(call["app"], FastAPI)
        assert call["host"] == "127.0.0.1"
        assert call["port"] == 8765
        assert capsys.readouterr().err == ""

    def test_a_non_loopback_host_is_warned_about(self, served, tmp_path, capsys):
        """Every recorded prompt preview would be published to that network."""
        main_module = importlib.import_module(
            "agent_starter_demo.interface.inspector.__main__"
        )

        main_module.main(
            ["--host", "0.0.0.0", "--port", "9000", "--dir", str(tmp_path)]
        )  # nosec B104

        (call,) = served
        assert call["host"] == "0.0.0.0"  # nosec B104
        assert call["port"] == 9000
        assert "not loopback" in capsys.readouterr().err


def test_a_foreign_host_header_is_refused(tmp_path):
    """DNS rebinding: another origin resolving to 127.0.0.1 still sends its Host."""
    from fastapi.testclient import TestClient

    from agent_starter_demo.infrastructure.inspector.store import JsonlRunStore
    from agent_starter_demo.interface.inspector.app import LOOPBACK_HOSTS, create_app

    client = TestClient(create_app(JsonlRunStore(tmp_path)))

    assert (
        client.get("/api/health", headers={"host": "evil.example"}).status_code == 400
    )
    assert (
        client.get("/api/health", headers={"host": "127.0.0.1:8765"}).status_code == 200
    )
    assert "localhost" in LOOPBACK_HOSTS


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("127.0.0.1:8765", "127.0.0.1"),
        ("localhost", "localhost"),
        ("[::1]:8765", "::1"),
        ("[::1]", "::1"),
        ("LOCALHOST:8765", "localhost"),
        ("[::1", None),
        ("", None),
    ],
)
def test_host_names_are_parsed_including_ipv6_literals(header, expected):
    """Review of PR #14: Starlette 0.52 split ``[::1]:8765`` on the first ``:``."""
    from agent_starter_demo.interface.inspector.app import host_name

    assert host_name(header) == expected


def test_an_ipv6_bound_inspector_answers_its_own_host(tmp_path):
    from fastapi.testclient import TestClient

    from agent_starter_demo.infrastructure.inspector.store import JsonlRunStore
    from agent_starter_demo.interface.inspector.app import create_app

    client = TestClient(create_app(JsonlRunStore(tmp_path)))

    assert client.get("/api/health", headers={"host": "[::1]:8765"}).status_code == 200
    assert client.get("/api/health", headers={"host": "[::1"}).status_code == 400
    assert (
        client.get("/api/health", headers={"host": "evil.example"}).status_code == 400
    )
