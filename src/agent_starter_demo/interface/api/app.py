"""FastAPI application.

Start the server with:

.. code-block:: bash

    uvicorn agent_starter_demo.interface.api.app:app --host 0.0.0.0 --port 8008 --reload

Or via the Makefile:

.. code-block:: bash

    make run-api

Twilio integration
------------------
The ``POST /twilio/sms`` endpoint accepts form data from Twilio's SMS webhook
and replies in TwiML format so it can be used directly as a Twilio number's
messaging webhook URL.

Agent discovery
---------------
``GET /.well-known/agent.json`` exposes metadata about the agent following
the A2A (Agent-to-Agent) convention. It renders the same manifest as
``GET /capabilities``, so the two cannot drift apart.

The service contract
--------------------
``GET /health``, ``GET /capabilities`` and ``POST /invoke`` are what make this
agent addressable by another program rather than only by a person. They share
their implementation with the CLI: ``Agent.manifest()`` and ``Agent.invoke()``
are the one place the behaviour lives, and this module is a transport over them.

``POST /invoke`` always returns a
:class:`~agent_starter_demo.domain.tools.errors.ToolResultEnvelope` as its body,
including on 404 and 422. The status code is a derived, lossless function of
``error_category`` — see ``_CATEGORY_STATUS`` — so a client that reads only the
body is correct and a proxy that reads only the status is also correct.

Blocking work
-------------
The agent is synchronous and the routes are coroutines. Every call that runs
the agent or an embedding model goes through ``run_in_threadpool``; called
directly it would hold the event loop for the whole run, so the server would
answer one request at a time and ``/health`` would time out behind a slow
model. Concurrent runs are safe because a run without a ``thread_id`` gets a
thread of its own, and runs that share a ``thread_id`` take turns inside this
process (see ``AgentService.run``). Several server processes over one
checkpoint store are not serialised against each other.

These routes are defined here rather than in an ``APIRouter`` because the app
still keeps its agent in a module global. Extracting a router is the follow-up
once that state moves to ``app.state``.
"""

import logging
import time
from contextlib import asynccontextmanager
from json import dumps
from typing import Annotated, Final
from uuid import uuid4

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from agent_starter_demo.agent import Agent
from agent_starter_demo.application.capability_service import envelope_from_error
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.model_catalog import (
    list_chat_models,
    list_embedding_models,
    resolve_chat_model,
    resolve_embedding_model,
)
from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilityRequest,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory, ResultStatus
from agent_starter_demo.infrastructure.model import build_embeddings, embed_input
from agent_starter_demo.infrastructure.tools.dynamic import build_process_tools
from agent_starter_demo.interface.api.schemas import (
    OpenAIChatCompletionsRequest,
    OpenAIEmbeddingsRequest,
    OpenAIMessage,
    QueryRequest,
    QueryResponse,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Application state
# ---------------------------------------------------------------------------

_agent: Agent | None = None
_config: AgentConfig | None = None

# How a failure category becomes an HTTP status. Every entry is a status a
# caller or a proxy already knows how to act on: 503 with `Retry-After` is what
# HTTP clients retry, 403 is what an operator greps for, and 409 says the
# request was understood and refused rather than malformed.
_CATEGORY_STATUS: Final[dict[ErrorCategory, int]] = {
    ErrorCategory.TRANSIENT: 503,
    ErrorCategory.VALIDATION: 422,
    ErrorCategory.BUSINESS: 409,
    ErrorCategory.PERMISSION: 403,
}


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    """Initialise the agent once on startup."""
    global _agent, _config
    _config = AgentConfig()

    # The same loader the CLI and the Studio entrypoint use, so the three
    # processes bind the same toolset from the same configuration.
    startup_tools = await build_process_tools(_config)

    # Tools are injected explicitly rather than published to a process-wide
    # registry: the API owns its agent, and ambient state is what makes a second
    # instance in the same process behave unpredictably.
    _agent = Agent(config=_config, tools=startup_tools)
    logger.info("Agent '%s' initialised.", _config.agent_name)
    yield
    logger.info("Shutting down.")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(
    title="LangChain Agent API",
    description="Generic LangChain/LangGraph agent exposed via FastAPI.",
    # Hardcoded on purpose: reading AgentConfig() at import time would give this
    # module an environment dependency it deliberately does not have. It shows
    # only in the OpenAPI header; the service version a caller acts on comes
    # from AGENT_VERSION, via /health and /capabilities.
    version="0.1.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_agent() -> Agent:
    """Return the initialised agent, or fail with a meaningful status.

    This used to be ``assert _agent is not None``. Assertions are stripped under
    ``python -O``, which would turn "not ready yet" into an AttributeError and a
    500 — a 503 is both the honest status and the one a load balancer acts on.
    """
    if _agent is None:
        raise HTTPException(status_code=503, detail="Agent not initialised")
    return _agent


def _require_config() -> AgentConfig:
    """Return the initialised configuration, or fail with a meaningful status."""
    if _config is None:
        raise HTTPException(status_code=503, detail="Agent not initialised")
    return _config


def _serialize_model_catalog(config: AgentConfig) -> list[dict[str, object]]:
    """Build an OpenAI-compatible model list from chat and embeddings registries.

    The registries hold what the template ships; a deployment may serve model ids
    only its own server knows -- an LM Studio install serves whatever the operator
    loaded. Appending the resolved active models keeps the catalog a description
    of this deployment rather than of the template.
    """
    created = int(time.time())
    active_ids = {config.active_model_name, config.active_embedding_model}
    items = list_chat_models() + list_embedding_models()
    listed = {item["id"] for item in items}

    for spec in (
        resolve_chat_model(config.active_model_name, config.active_model_provider),
        resolve_embedding_model(
            config.active_embedding_model, config.active_embedding_provider
        ),
    ):
        if spec.alias not in listed:
            items.append(spec.to_api_dict())
            listed.add(spec.alias)

    serialized: list[dict[str, object]] = []

    for item in items:
        serialized.append(
            {
                **item,
                "created": created,
                "owned_by": "langchain-agent",
                "active": item["id"] in active_ids,
            }
        )

    return serialized


def _finish_reason(answer: object) -> str:
    """Map the agent's escalation signal onto OpenAI's ``finish_reason``.

    ``Agent.run`` returns a string that also carries ``stop_reason``; a client
    speaking the OpenAI wire format reads truncation from ``finish_reason``, so
    reporting ``"stop"`` for a truncated answer would hide the escalation the
    graph went out of its way to record.

    ``escalated`` is the authority, not the reason string: a run stopped by the
    safety valve carries ``stop_reason="safety_valve"``, which has no OpenAI
    equivalent. It still must not be reported as a clean stop, so anything
    escalated without a more specific mapping falls to ``"length"`` — the only
    value in the vocabulary that means "cut short".
    """
    stop_reason = getattr(answer, "stop_reason", "")
    if stop_reason == "refusal":
        return "content_filter"
    if stop_reason == "max_tokens" or getattr(answer, "escalated", False):
        return "length"
    return "stop"


def _build_question_from_messages(messages: list[OpenAIMessage]) -> str:
    """Fold OpenAI-style messages into one prompt, keeping the prior turns.

    This used to return only the last user message, which silently made every
    conversation single-turn: a client sending a full transcript got an agent
    that had forgotten all of it.

    Folding the history into the prompt is the transport-level fix. The durable
    one is a ``thread_id`` and a checkpointer -- see ``POST /chat`` -- but an
    OpenAI-compatible client has no way to pass one, so the transcript it sends
    is the only history available.
    """
    if not messages:
        return ""

    turns = [message for message in messages if message.content.strip()]
    if not turns:
        return ""

    if len(turns) == 1:
        return turns[0].content

    rendered = "\n".join(f"{turn.role}: {turn.content}" for turn in turns[:-1])
    last = turns[-1]
    return (
        f"<conversation_so_far>\n{rendered}\n</conversation_so_far>\n\n{last.content}"
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/.well-known/agent.json", include_in_schema=False)
async def agent_discovery():
    """A2A agent discovery metadata, rendered from the service manifest.

    ``capabilities`` used to be the literal ``["tool_use", "reflection"]``.
    Those are *traits*, not invocable operations, and nothing produced them —
    a peer reading them could not act on either. They now list what
    ``POST /invoke`` accepts, which is what a discovering agent needs.
    """
    return {
        **_require_agent().manifest().to_api_dict(),
        "endpoints": {
            "capabilities": "/capabilities",
            "invoke": "/invoke",
            "chat": "/chat",
        },
    }


@app.get("/health")
async def health_check():
    """Liveness probe, and the target of the container HEALTHCHECK.

    Reads configuration rather than the agent on purpose: this must stay a
    liveness probe and never quietly become a readiness one. Uvicorn does not
    serve a request until ``lifespan`` startup completes, so readiness is
    already implied by the socket being open.

    ``name`` and ``version`` are additive — ``{"status": "ok"}`` is still a
    subset — and are what makes the response useful when several agents on a
    network answer the same path.
    """
    config = _require_config()
    return {
        "status": "ok",
        "name": config.agent_slug,
        "version": config.agent_version,
    }


@app.get("/capabilities")
async def capabilities():
    """Machine-readable description of what this service can do."""
    return _require_agent().manifest().to_api_dict()


@app.post("/invoke")
async def invoke(request: CapabilityRequest):
    """Run one named capability.

    The body is always a ``ToolResultEnvelope``; the status code is derived
    from it. An unknown capability is 404 and a bad argument set is 422 —
    both routing failures, where the request never reached a handler — while a
    handler that ran and failed maps through ``_CATEGORY_STATUS``.
    """
    agent = _require_agent()
    status = 200

    try:
        envelope = await run_in_threadpool(agent.invoke, request)
    except UnknownCapabilityError as exc:
        envelope = envelope_from_error(exc, attempted=request.capability)
        status = 404
    except CapabilityArgumentError as exc:
        envelope = envelope_from_error(exc, attempted=request.capability)
        status = 422
    except Exception as exc:
        logger.exception("Capability dispatch error: %s", exc)
        raise HTTPException(status_code=500, detail="Agent error") from exc
    else:
        if envelope.status is ResultStatus.ERROR and envelope.error_category:
            status = _CATEGORY_STATUS[envelope.error_category]

    headers = (
        {"Retry-After": str(envelope.retry_after_seconds)}
        if envelope.retry_after_seconds is not None
        else None
    )
    return JSONResponse(
        content=envelope.model_dump(mode="json"),
        status_code=status,
        headers=headers,
    )


@app.post("/chat", response_model=QueryResponse)
async def chat(request: QueryRequest):
    """Send a question to the agent and receive an answer.

    Parameters
    ----------
    request:
        JSON body with a ``question`` field.

    Returns
    -------
    QueryResponse
        JSON body with the ``answer`` field.

    Raises
    ------
    HTTPException
        500 if the agent encounters an unhandled error.
    """
    agent = _require_agent()
    try:
        answer = await run_in_threadpool(agent.run, request.question)
        return QueryResponse(
            answer=str(answer),
            escalated=bool(getattr(answer, "escalated", False)),
            stop_reason=getattr(answer, "stop_reason", "") or None,
        )
    except Exception as exc:
        logger.exception("Agent error: %s", exc)
        raise HTTPException(status_code=500, detail="Agent error") from exc


@app.get("/v1/models")
async def openai_models():
    """OpenAI-compatible model listing used by Open WebUI."""
    config = _require_config()
    return {
        "object": "list",
        "data": _serialize_model_catalog(config),
    }


@app.post("/v1/embeddings")
async def openai_embeddings(request: OpenAIEmbeddingsRequest):
    """OpenAI-compatible embeddings endpoint."""
    config = _require_config()

    if request.encoding_format != "float":
        raise HTTPException(
            status_code=400,
            detail="Only float encoding_format is supported.",
        )

    try:
        embedder = build_embeddings(config, model_name=request.model)
        embeddings = await run_in_threadpool(embed_input, embedder, request.input)
    except Exception as exc:
        logger.exception("Embedding error: %s", exc)
        raise HTTPException(status_code=500, detail="Embedding error") from exc

    data: list[dict[str, object]] = []
    if isinstance(request.input, str):
        data.append(
            {
                "object": "embedding",
                "embedding": embeddings,
                "index": 0,
            }
        )
    else:
        for index, vector in enumerate(embeddings):
            data.append(
                {
                    "object": "embedding",
                    "embedding": vector,
                    "index": index,
                }
            )

    return {
        "object": "list",
        "data": data,
        "model": request.model or config.active_embedding_model,
        "usage": {
            "prompt_tokens": 0,
            "total_tokens": 0,
        },
    }


@app.post("/v1/chat/completions")
async def openai_chat_completions(request: OpenAIChatCompletionsRequest):
    """OpenAI-compatible chat completions endpoint used by Open WebUI."""
    agent = _require_agent()
    config = _require_config()

    question = _build_question_from_messages(request.messages)
    if not question:
        raise HTTPException(status_code=400, detail="No usable message content found.")

    try:
        answer = await run_in_threadpool(agent.run, question)
    except Exception as exc:
        logger.exception("Agent error: %s", exc)
        raise HTTPException(status_code=500, detail="Agent error") from exc

    model_id = request.model or config.active_model_name
    created = int(time.time())
    completion_id = f"chatcmpl-{uuid4().hex}"

    if request.stream:

        async def event_stream():
            """Emit OpenAI-style SSE stream with a single content chunk."""
            chunk_start = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_id,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant"},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {dumps(chunk_start)}\n\n"

            chunk_content = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_id,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": answer},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {dumps(chunk_content)}\n\n"

            chunk_end = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_id,
                "choices": [
                    {"index": 0, "delta": {}, "finish_reason": _finish_reason(answer)}
                ],
            }
            yield f"data: {dumps(chunk_end)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": str(answer)},
                "finish_reason": _finish_reason(answer),
            }
        ],
        "usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }


@app.post("/twilio/sms", response_class=PlainTextResponse)
async def twilio_sms(
    request: Request,  # noqa: ARG001
    Body: Annotated[str, Form()],
    From: Annotated[str, Form()] = "unknown",
):
    """Twilio SMS webhook endpoint.

    Configure your Twilio phone number's messaging webhook to this URL.
    Twilio sends form-encoded POST requests; the agent replies in TwiML.

    Parameters
    ----------
    Body:
        The SMS message body sent by the user.
    From:
        The sender's phone number (used for logging only).

    Returns
    -------
    PlainTextResponse
        TwiML ``<Response><Message>…</Message></Response>`` string.
    """
    agent = _require_agent()
    logger.info("SMS from %s: %s", From, Body)
    try:
        result = await run_in_threadpool(agent.run, Body)
        # An SMS has no field for an escalation flag, so a truncated or refused
        # answer says so in the text rather than passing as a complete reply.
        message = (
            f"{result} (incomplete answer)"
            if getattr(result, "escalated", False)
            else str(result)
        )
    except Exception as exc:
        logger.exception("Agent error processing SMS: %s", exc)
        message = "Sorry, something went wrong. Please try again."

    twiml = f"<?xml version='1.0' encoding='UTF-8'?><Response><Message>{message}</Message></Response>"
    return PlainTextResponse(content=twiml, media_type="text/xml")
