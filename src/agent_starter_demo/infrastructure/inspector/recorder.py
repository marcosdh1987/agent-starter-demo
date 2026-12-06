"""Record what a graph run did from LangGraph's own debug stream.

:class:`RecordingGraphRunner` satisfies the ``GraphRunner`` port, so the
composition root can wrap the compiled graph with it and nothing in the
application layer changes. Its ``invoke`` drives the graph through
``stream(stream_mode=["debug", "values"])`` — the documented equivalent of
``invoke`` — and turns each native event into an
:class:`~agent_starter_demo.domain.execution.events.ExecutionEvent`:

==================  ===========================================================
LangGraph event     Recorded as
==================  ===========================================================
``task``            ``node_started`` (node, task id, step, triggers, how many
                    messages were in the state the node was handed)
``task_result``     ``node_completed`` / ``node_failed`` (duration, state
                    scalars written, messages written), plus one
                    ``model_response`` per AI message and one ``tool_result``
                    per tool message in the node's writes
``checkpoint``      ``checkpoint_saved`` (checkpoint id, parent, source, next
                    nodes); the run's ``input`` checkpoint also says what the
                    thread already held
==================  ===========================================================

A run that continues a conversation is told apart from a new one by two
measurements, never by subtraction. With a checkpointer, the first event of a
run that was given input is a checkpoint whose ``metadata.source`` is ``input``
and whose ``values`` are the thread *before* that input is applied: that is
what was restored. A caller that keeps the history itself, as ``AgentService``
does with a plain conversation store, sends it inside the input instead, and
``run_started`` counts it there. What a node was then handed is the ``input``
of its ``task`` event; whether the node used it is not something the stream
says, so the attribute is named ``state_messages_in``, not "read".

No node is instrumented and nothing is inferred. Durations come from the
timestamps LangGraph stamps on its own events; token usage is what the
provider put on the message, or nothing. A recorder failure is counted and
logged, never raised: observability must not be the reason a run fails.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from agent_starter_demo.domain.execution.events import (
    EventStatus,
    EventType,
    ExecutionEvent,
    TokenUsage,
)
from agent_starter_demo.domain.execution.redaction import (
    CaptureMode,
    redact_text,
    redact_value,
)
from agent_starter_demo.domain.orchestration.loop import normalize_stop_reason
from agent_starter_demo.domain.skills.activation import ActivationSource
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    categorise_exception,
)
from agent_starter_demo.infrastructure.graph.topology import topology_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from pydantic import JsonValue

    from agent_starter_demo.config import AgentConfig
    from agent_starter_demo.domain.execution.topology import GraphTopology

logger = logging.getLogger(__name__)

# State keys that are bookkeeping rather than information: a process-relative
# monotonic clock means nothing outside the process that read it.
# `skill_events` is hidden because each record becomes an event of its own.
_HIDDEN_STATE_KEYS = frozenset({"messages", "run_started_at", "skill_events"})
_SKILL_EVENT_TYPES = {
    "skills_available": EventType.SKILLS_AVAILABLE,
    "skill_activated": EventType.SKILL_ACTIVATED,
    "skill_deactivated": EventType.SKILL_DEACTIVATED,
    "skill_denied": EventType.SKILL_DENIED,
}
_ACTIVATION_SOURCES = frozenset(source.value for source in ActivationSource)
# State keys whose values are tool names, not content: which tools a model
# call was bound to is structure, and stays readable under capture=none.
_IDENTIFIER_STATE_KEYS = frozenset({"disclosed_tools"})
# Matched against whole ``_``-separated name segments, not substrings: a
# substring match on "token" would drop ``max_tokens`` — a limit that decides
# whether a turn truncates and escalates — from the configuration fingerprint.
_SECRET_FIELD_HINTS = frozenset({"key", "secret", "token", "password"})
_ERROR_CATEGORIES = frozenset(category.value for category in ErrorCategory)
_RESULT_STATUSES = frozenset(status.value for status in ResultStatus)
# LangGraph's own values for a checkpoint's `metadata.source`. Allowlisted like
# the taxonomies above, so the attribute can only ever hold one of these.
_CHECKPOINT_SOURCES = frozenset({"input", "loop", "update", "fork"})
_INPUT_CHECKPOINT = "input"
THREAD_PREVIEW_MESSAGES = 6
"""How many prior messages a run records a preview of: the most recent ones.

The counts beside a preview are always exact. Only the preview is bounded, so
the hundredth turn of a conversation costs the store what the second did.
"""


class EventSink(Protocol):
    """Where recorded events go. :class:`JsonlRunStore` is the shipped one."""

    def append(self, event: ExecutionEvent) -> None: ...

    def save_topology(self, topology: GraphTopology) -> None: ...


def configuration_fingerprint(config: AgentConfig) -> str:
    """A short hash of the non-secret configuration a run executed with.

    Two runs with the same fingerprint ran with the same model, limits, prompts
    switches and tool settings. Secret-looking fields are excluded, so the
    fingerprint can be logged and compared without exposing a credential.
    """
    public = {
        name: value
        for name, value in sorted(config.model_dump(mode="json").items())
        if not _SECRET_FIELD_HINTS.intersection(name.lower().split("_"))
    }
    blob = json.dumps(public, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def _message_text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    parts = [
        block if isinstance(block, str) else str(block.get("text", ""))
        for block in content
        if isinstance(block, (str, dict))
    ]
    return "".join(parts)


def _messages_of(state: Any) -> list[Any] | None:
    """The ``messages`` of a state mapping, or ``None`` when it has none.

    ``None`` is not zero: a node whose input schema leaves ``messages`` out
    read no transcript at all, which is a different fact from reading an empty
    one. Whatever the graph accepts is accepted here too: a lone message is a
    valid ``messages`` value under the ``add_messages`` reducer.
    """
    if not isinstance(state, dict) or "messages" not in state:
        return None
    raw = state["messages"]
    if isinstance(raw, BaseMessage):
        return [raw]
    if isinstance(raw, list | tuple):
        return list(raw)
    return None


def _type_counts(messages: list[Any]) -> dict[str, int]:
    """How many messages of each type, in first-seen order. Structure only."""
    counts: dict[str, int] = {}
    for message in messages:
        kind = message.type if isinstance(message, BaseMessage) else "unknown"
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _has_checkpointer(graph: Any) -> bool | None:
    """Whether ``graph`` restores threads itself; ``None`` when it cannot say.

    A compiled LangGraph graph carries its saver as ``checkpointer`` (``None``
    without one). Any other ``GraphRunner`` has no such attribute, and asking
    must not be what stops the wrapper from being built.
    """
    try:
        saver = graph.checkpointer
    except Exception:
        return None
    return saver is not None and saver is not False


def _raw_stop_reason(message: BaseMessage) -> str | None:
    metadata = getattr(message, "response_metadata", None) or {}
    for key in ("stop_reason", "finish_reason"):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _names(value: Any) -> list[JsonValue]:
    """A list of identifiers, copied as strings and never redacted."""
    if not isinstance(value, list | tuple):
        return []
    return [str(item) for item in value]


def _writes_as_dict(result: Any) -> dict[str, Any]:
    """LangGraph reports a task's writes as a mapping or as (channel, value)s."""
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        merged: dict[str, Any] = {}
        for item in result:
            if isinstance(item, tuple | list) and len(item) == 2:
                merged[str(item[0])] = item[1]
        return merged
    return {}


def _as_uuid(raw: Any) -> UUID:
    """The caller's run id as a UUID, or a fresh one when absent or malformed."""
    if isinstance(raw, UUID):
        return raw
    if raw:
        try:
            return UUID(str(raw))
        except ValueError:
            logger.warning("Ignoring a run_id that is not a UUID: %r", raw)
    return uuid4()


def _parse_timestamp(raw: Any) -> datetime:
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            pass
    return datetime.now(UTC)


class _RunRecorder:
    """Translates one run's native events. One instance per run."""

    def __init__(
        self,
        sink: EventSink,
        *,
        agent_id: str,
        agent_version: str,
        graph_version: str | None,
        configuration_version: str | None,
        session_id: str | None,
        capture: CaptureMode,
        run_id: str,
        thread_id: str | None,
        parent_run_id: str | None,
        checkpointer: bool | None = None,
    ) -> None:
        self._sink = sink
        self._capture = capture
        self._checkpointer = checkpointer
        self._common: dict[str, Any] = {
            "run_id": run_id,
            "thread_id": thread_id,
            "parent_run_id": parent_run_id,
            "session_id": session_id,
            "agent_id": agent_id,
            "agent_version": agent_version,
            "graph_version": graph_version,
            "configuration_version": configuration_version,
        }
        self._sequence = 0
        self._dropped = 0
        self._task_started: dict[str, datetime] = {}
        # How many state messages each running task was handed, so the model
        # responses it goes on to write can say what their node had read.
        self._task_messages_in: dict[str, int] = {}
        self._thread_recorded = False
        self._started_monotonic = time.monotonic()
        self._finished = False

    # -- emission ----------------------------------------------------------

    def _emit(
        self,
        event_type: EventType,
        *,
        timestamp: datetime | None = None,
        **fields: Any,
    ) -> None:
        try:
            event = ExecutionEvent(
                event_id=str(uuid4()),
                event_type=event_type,
                timestamp=timestamp or datetime.now(UTC),
                sequence=self._sequence,
                **self._common,
                **fields,
            )
            self._sequence += 1
            self._sink.append(event)
        except Exception:
            self._count_failure()

    def _count_failure(self) -> None:
        self._dropped += 1
        if self._dropped == 1:
            logger.warning(
                "Inspector could not record an event; the run continues. "
                "Further failures for this run are counted, not logged.",
                exc_info=True,
            )

    def safely(self, step: Callable[..., None], *args: Any) -> None:
        """Run one recording step; a failure is counted, never raised.

        Every call the runner makes into the recorder goes through here, so a
        recorder bug — an input shape it did not expect, a payload it cannot
        parse — costs events, not the run.
        """
        try:
            step(*args)
        except Exception:
            self._count_failure()

    def _text(self, text: str) -> str | None:
        return redact_text(text, self._capture)

    def _previews(self, messages: list[Any]) -> list[JsonValue]:
        """The most recent of ``messages``, each as its type and redacted text.

        The type is structure and survives ``capture=none``; the text goes
        through the capture policy like every other payload.
        """
        return [
            {"type": m.type, "preview": self._text(_message_text(m))}
            for m in messages[-THREAD_PREVIEW_MESSAGES:]
            if isinstance(m, BaseMessage)
        ]

    # -- lifecycle ---------------------------------------------------------

    def start(self, state: Any) -> None:
        messages = _messages_of(state) or []
        asked = next(
            (
                index
                for index in range(len(messages) - 1, -1, -1)
                if isinstance(messages[index], HumanMessage)
            ),
            None,
        )
        question = messages[asked] if asked is not None else None
        attributes: dict[str, JsonValue] = {
            # What was handed to the graph. Not what the model saw: a
            # checkpointer adds the thread it restores, and the input
            # checkpoint reports that (`thread_messages_restored`).
            "input_messages": len(messages),
            # Messages ahead of the question in that input: history a caller
            # carried in itself, as `AgentService` does when the graph does
            # not persist its own runs. `None` when no question marks the turn.
            "input_prior_messages": asked,
            # Whether the graph restores a thread by itself. It says whether an
            # input checkpoint is still to come, so a reader can tell "nothing
            # was restored" from "what was restored is not recorded yet".
            "checkpointer": self._checkpointer,
            "max_iterations": (
                state.get("max_iterations") if isinstance(state, dict) else None
            ),
        }
        if asked:
            attributes["input_prior_preview"] = self._previews(messages[:asked])
        self._emit(
            EventType.RUN_STARTED,
            status=EventStatus.RUNNING,
            input_preview=self._text(_message_text(question)) if question else None,
            attributes=attributes,
        )

    def complete(self, final: dict[str, Any]) -> None:
        if self._finished:
            return
        self._finished = True
        escalated = bool(final.get("escalated", False))
        answer = next(
            (
                m
                for m in reversed(final.get("messages") or [])
                if isinstance(m, AIMessage) and _message_text(m)
            ),
            None,
        )
        interrupts = final.get("__interrupt__") or ()
        attributes: dict[str, JsonValue] = {
            "stop_reason": str(final.get("stop_reason") or "") or None,
            "escalated": escalated,
            "iteration": final.get("iteration"),
            "tool_call_count": final.get("tool_call_count"),
            "interrupts": len(interrupts)
            if isinstance(interrupts, list | tuple)
            else 1,
        }
        if interrupts:
            # Paused for input (`interrupt()`), not finished: reporting it as
            # `ok` would state an outcome the run never reached.
            status = EventStatus.INTERRUPTED
        else:
            status = EventStatus.ESCALATED if escalated else EventStatus.OK
        self._finish(
            EventType.RUN_COMPLETED,
            status,
            attributes,
            output_preview=self._text(_message_text(answer)) if answer else None,
        )

    def fail(self, exc: BaseException) -> None:
        if self._finished:
            return
        self._finished = True
        category = (
            categorise_exception(exc, default=ErrorCategory.TRANSIENT).value
            if isinstance(exc, Exception)
            else None
        )
        self._finish(
            EventType.RUN_FAILED,
            EventStatus.ERROR,
            {"exception": type(exc).__name__},
            error_category=category,
            error_message=self._text(str(exc).splitlines()[0] if str(exc) else ""),
        )

    def interrupt(self, reason: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._finish(
            EventType.RUN_COMPLETED, EventStatus.INTERRUPTED, {"reason": reason}
        )

    def _finish(
        self,
        event_type: EventType,
        status: EventStatus,
        attributes: dict[str, JsonValue],
        **fields: Any,
    ) -> None:
        duration = (time.monotonic() - self._started_monotonic) * 1000
        # Read the drop count last so the final event reports every loss
        # before it. Its own failure, if any, cannot be reported anywhere.
        attributes["events_dropped"] = self._dropped
        self._emit(
            event_type,
            status=status,
            duration_ms=round(duration, 3),
            attributes=attributes,
            **fields,
        )

    # -- native events -----------------------------------------------------

    def on_debug(self, chunk: dict[str, Any]) -> None:
        kind = chunk.get("type")
        payload = chunk.get("payload") or {}
        step = chunk.get("step")
        timestamp = _parse_timestamp(chunk.get("timestamp"))
        if kind == "task":
            self._on_task(payload, step, timestamp)
        elif kind == "task_result":
            self._on_task_result(payload, step, timestamp)
        elif kind == "checkpoint":
            self._on_checkpoint(payload, step, timestamp)

    def _on_task(self, payload: dict[str, Any], step: Any, ts: datetime) -> None:
        task_id = str(payload.get("id", ""))
        self._task_started[task_id] = ts
        # The state LangGraph handed the node, already narrowed to the node's
        # input schema. It is neither what the node used (`begin_run` ignores
        # its state) nor the prompt: a node is free to prepend a system
        # message, trim or summarise before it calls a model.
        handed = _messages_of(payload.get("input"))
        if handed is not None:
            self._task_messages_in[task_id] = len(handed)
        self._emit(
            EventType.NODE_STARTED,
            timestamp=ts,
            node_id=payload.get("name"),
            task_id=task_id or None,
            step=step,
            status=EventStatus.RUNNING,
            attributes={
                "triggers": [str(t) for t in payload.get("triggers") or []],
                "state_messages_in": len(handed) if handed is not None else None,
                "state_message_types_in": (
                    _type_counts(handed) if handed is not None else None
                ),
            },
        )

    def _on_task_result(self, payload: dict[str, Any], step: Any, ts: datetime) -> None:
        task_id = str(payload.get("id", ""))
        node = payload.get("name")
        started = self._task_started.pop(task_id, None)
        messages_in = self._task_messages_in.pop(task_id, None)
        duration = (ts - started).total_seconds() * 1000 if started else None
        writes = _writes_as_dict(payload.get("result"))
        error = payload.get("error")
        interrupts = payload.get("interrupts") or []

        state: dict[str, JsonValue] = {
            key: (
                _names(value)
                if key in _IDENTIFIER_STATE_KEYS
                else redact_value(value, self._capture)
            )
            for key, value in writes.items()
            if key not in _HIDDEN_STATE_KEYS
        }
        messages = writes.get("messages") or []
        if isinstance(messages, BaseMessage):
            messages = [messages]
        written: list[JsonValue] = [
            {"type": m.type, "preview": self._text(_message_text(m))}
            for m in messages
            if isinstance(m, BaseMessage)
        ]

        if error:
            status = EventStatus.ERROR
        elif interrupts:
            status = EventStatus.INTERRUPTED
        else:
            status = EventStatus.OK
        self._emit(
            EventType.NODE_FAILED if error else EventType.NODE_COMPLETED,
            timestamp=ts,
            node_id=node,
            task_id=task_id or None,
            step=step,
            status=status,
            duration_ms=round(duration, 3) if duration is not None else None,
            error_message=self._text(str(error)) if error else None,
            attributes={
                "state_update": state,
                "keys_written": sorted(writes),
                "messages_written": written,
                "interrupts": len(interrupts),
            },
        )
        for message in messages:
            if isinstance(message, AIMessage):
                self._on_model_response(message, node, task_id, step, ts, messages_in)
            elif isinstance(message, ToolMessage):
                self._on_tool_result(message, node, task_id, step, ts)
        for record in writes.get("skill_events") or []:
            if isinstance(record, dict):
                self._on_skill_event(record, node, task_id, step, ts)

    def _on_skill_event(
        self, record: dict[str, Any], node: Any, task_id: str, step: Any, ts: datetime
    ) -> None:
        """Record what a skill-aware node reported it did about skills.

        The record is what the node wrote to state, not an inference: a
        ``skill_activated`` event exists because the registry approved an
        activation and the node said so.
        """
        event_type = _SKILL_EVENT_TYPES.get(str(record.get("type")))
        if event_type is None:
            return
        source = record.get("source")
        # Skill and tool names, versions and digests are identifiers the
        # deployment chose, like `tool` on a tool event. They are copied as
        # they are under every capture mode: redacting them would leave a
        # structure-only store unable to say which skill it is describing.
        # Only free text (`reason`) goes through the capture policy.
        attributes: dict[str, JsonValue] = {}
        for key in ("tools", "base_tools"):
            if key in record:
                attributes[key] = _names(record[key])
        if "skills" in record:
            attributes["skills"] = [
                {
                    "name": str(item.get("name", "")),
                    "version": str(item.get("version", "")),
                    "digest": str(item.get("digest", "")),
                    "tools": _names(item.get("tools")),
                }
                for item in record["skills"] or []
                if isinstance(item, dict)
            ]
        if "disclosure" in record:
            attributes["disclosure"] = str(record["disclosure"])
        if "carried_over" in record:
            attributes["carried_over"] = bool(record["carried_over"])
        if source in _ACTIVATION_SOURCES:
            attributes["activation_source"] = source
        if record.get("reason"):
            attributes["reason"] = self._text(str(record["reason"]))
        denied = event_type is EventType.SKILL_DENIED
        self._emit(
            event_type,
            timestamp=ts,
            node_id=node,
            task_id=task_id or None,
            step=step,
            status=EventStatus.ERROR if denied else EventStatus.OK,
            skill=str(record["name"]) if record.get("name") else None,
            skill_version=str(record["version"]) if record.get("version") else None,
            skill_digest=str(record["digest"]) if record.get("digest") else None,
            attributes=attributes,
        )

    def _on_model_response(
        self,
        message: AIMessage,
        node: Any,
        task_id: str,
        step: Any,
        ts: datetime,
        state_messages_in: int | None = None,
    ) -> None:
        metadata = message.response_metadata or {}
        raw_stop = _raw_stop_reason(message)
        usage = message.usage_metadata
        tool_calls: list[JsonValue] = [
            {
                "name": call.get("name"),
                "id": call.get("id"),
                "args": redact_value(call.get("args", {}), self._capture),
            }
            for call in message.tool_calls or []
        ]
        self._emit(
            EventType.MODEL_RESPONSE,
            timestamp=ts,
            node_id=node,
            task_id=task_id or None,
            step=step,
            status=EventStatus.OK,
            model=metadata.get("model_name") or metadata.get("model"),
            usage=(
                TokenUsage(
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                    total_tokens=usage.get("total_tokens"),
                )
                if usage
                else None
            ),
            output_preview=self._text(_message_text(message)),
            attributes={
                "stop_reason": normalize_stop_reason(raw_stop).value,
                "provider_stop_reason": raw_stop,
                "tool_calls": tool_calls,
                # What the node that wrote this response was handed, as on
                # its `node_started`. Named for the state, not the prompt.
                "state_messages_in": state_messages_in,
            },
            evidence_refs=tuple(str(c.get("id")) for c in message.tool_calls or []),
        )

    def _on_tool_result(
        self, message: ToolMessage, node: Any, task_id: str, step: Any, ts: datetime
    ) -> None:
        text = _message_text(message)
        envelope: dict[str, Any] = {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "status" in parsed:
                envelope = parsed
        except (json.JSONDecodeError, TypeError):
            pass
        detail = (
            envelope.get("detail") if isinstance(envelope.get("detail"), dict) else {}
        )
        failed = envelope.get("status") == "error" or message.status == "error"
        self._emit(
            EventType.TOOL_RESULT,
            timestamp=ts,
            node_id=node,
            task_id=task_id or None,
            step=step,
            tool=message.name,
            status=EventStatus.ERROR if failed else EventStatus.OK,
            # Tool output is untrusted: only taxonomy values pass through as-is.
            error_category=(
                envelope.get("error_category")
                if failed and envelope.get("error_category") in _ERROR_CATEGORIES
                else None
            ),
            output_preview=self._text(text),
            attributes={
                "tool_call_id": message.tool_call_id,
                # Allowlisted like `error_category`: a tool can put any text in
                # `status`, and it must not reach the store under capture=none.
                "envelope_status": (
                    envelope.get("status")
                    if envelope.get("status") in _RESULT_STATUSES
                    else None
                ),
                "retryable": (
                    envelope["is_retryable"]
                    if isinstance(envelope.get("is_retryable"), bool)
                    else None
                ),
                "blocked_by": redact_value(
                    (detail or {}).get("blocked_by"), self._capture
                ),
            },
            evidence_refs=(message.tool_call_id,),
        )

    def _on_checkpoint(self, payload: dict[str, Any], step: Any, ts: datetime) -> None:
        configurable = (payload.get("config") or {}).get("configurable") or {}
        checkpoint_id = configurable.get("checkpoint_id")
        if not checkpoint_id:
            return  # no checkpointer: nothing was persisted, so nothing to show
        parent = ((payload.get("parent_config") or {}).get("configurable") or {}).get(
            "checkpoint_id"
        )
        metadata = payload.get("metadata")
        source = metadata.get("source") if isinstance(metadata, dict) else None
        if not isinstance(source, str) or source not in _CHECKPOINT_SOURCES:
            source = None
        attributes: dict[str, JsonValue] = {
            "checkpoint_id": checkpoint_id,
            "parent_checkpoint_id": parent,
            "checkpoint_ns": configurable.get("checkpoint_ns"),
            "source": source,
            "next": [str(n) for n in payload.get("next") or []],
        }
        if source == _INPUT_CHECKPOINT and not self._thread_recorded:
            # LangGraph writes this checkpoint on receiving the input, with
            # `__start__` still pending: its values are the thread as the
            # checkpointer restored it, before this run's messages join it.
            # Recorded here, once, rather than on every node that is then
            # handed the same messages. A run resumed without input has no
            # such checkpoint, and records nothing about the thread.
            restored = _messages_of(payload.get("values"))
            if restored is not None:
                self._thread_recorded = True
                attributes["thread_messages_restored"] = len(restored)
                attributes["thread_restored_preview"] = self._previews(restored)
        self._emit(
            EventType.CHECKPOINT_SAVED,
            timestamp=ts,
            step=step,
            status=EventStatus.OK,
            attributes=attributes,
            evidence_refs=(str(checkpoint_id),),
        )


class RecordingGraphRunner:
    """A ``GraphRunner`` that records every run it executes.

    Parameters
    ----------
    graph:
        The compiled graph to run.
    sink:
        Where events go — normally a :class:`JsonlRunStore`.
    agent_id, agent_version:
        The deployment identity stamped on every event.
    session_id:
        The process session, distinct from any conversation thread.
    configuration_version:
        See :func:`configuration_fingerprint`.
    capture:
        How much payload content events may carry.
    """

    def __init__(
        self,
        graph: Any,
        sink: EventSink,
        *,
        agent_id: str,
        agent_version: str,
        session_id: str | None = None,
        configuration_version: str | None = None,
        capture: CaptureMode = CaptureMode.PREVIEW,
    ) -> None:
        self._graph = graph
        self._sink = sink
        self._agent_id = agent_id
        self._agent_version = agent_version
        self._session_id = session_id
        self._configuration_version = configuration_version
        self._capture = capture
        self._checkpointer = _has_checkpointer(graph)
        self._topology: GraphTopology | None = None
        try:
            self._topology = topology_of(graph)
            sink.save_topology(self._topology)
        except Exception:
            logger.warning(
                "Inspector could not read or save the graph topology; runs are "
                "recorded without it.",
                exc_info=True,
            )

    @property
    def topology(self) -> GraphTopology | None:
        return self._topology

    def _begin(
        self, state: dict[str, Any], config: Any
    ) -> tuple[_RunRecorder, dict[str, Any]]:
        run_config = dict(config or {})
        # Reuse the caller's run id when there is one; otherwise mint one and
        # hand it to LangChain too, so callback-based tracers see the same id.
        # LangChain types `run_id` as a UUID and hands it to every callback
        # (Langfuse included), so the config keeps a UUID; events keep a str.
        run_uuid = _as_uuid(run_config.get("run_id"))
        run_config["run_id"] = run_uuid
        run_id = str(run_uuid)
        configurable = run_config.get("configurable") or {}
        metadata = run_config.get("metadata") or {}
        recorder = _RunRecorder(
            self._sink,
            agent_id=self._agent_id,
            agent_version=self._agent_version,
            graph_version=self._topology.fingerprint if self._topology else None,
            configuration_version=self._configuration_version,
            session_id=self._session_id,
            capture=self._capture,
            run_id=run_id,
            thread_id=configurable.get("thread_id"),
            parent_run_id=metadata.get("parent_run_id"),
            checkpointer=self._checkpointer,
        )
        recorder.safely(recorder.start, state)
        return recorder, run_config

    def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
        """Run to completion, recording, and return the final state."""
        recorder, run_config = self._begin(input, config)
        final: dict[str, Any] = {}
        try:
            for mode, chunk in self._graph.stream(
                input, run_config, stream_mode=["debug", "values"]
            ):
                if mode == "values":
                    final = chunk
                else:
                    recorder.safely(recorder.on_debug, chunk)
        except BaseException as exc:
            # Only the graph's own exceptions reach here: recorder steps are
            # guarded, so a recorder bug can never become a run failure.
            recorder.safely(recorder.fail, exc)
            raise
        recorder.safely(recorder.complete, final)
        return final

    def stream(
        self, input: dict[str, Any], config: Any = None
    ) -> Iterator[dict[str, Any]]:
        """Yield the same per-node updates as ``graph.stream``, recording too."""
        recorder, run_config = self._begin(input, config)
        merged: dict[str, Any] = {}
        try:
            for mode, chunk in self._graph.stream(
                input, run_config, stream_mode=["debug", "updates"]
            ):
                if mode == "updates":
                    if "__interrupt__" in chunk:
                        merged["__interrupt__"] = chunk["__interrupt__"]
                    for update in chunk.values():
                        if isinstance(update, dict):
                            merged.update(update)
                    yield chunk
                else:
                    recorder.safely(recorder.on_debug, chunk)
        except GeneratorExit:
            recorder.safely(
                recorder.interrupt, "the consumer stopped reading the stream"
            )
            raise
        except BaseException as exc:
            recorder.safely(recorder.fail, exc)
            raise
        recorder.safely(recorder.complete, merged)

    def __getattr__(self, name: str) -> Any:
        # Everything that is not running a graph (get_state, get_graph, ...)
        # belongs to the graph itself.
        return getattr(self._graph, name)


__all__ = [
    "THREAD_PREVIEW_MESSAGES",
    "EventSink",
    "RecordingGraphRunner",
    "configuration_fingerprint",
]
