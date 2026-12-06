"""The provider-independent execution event.

One event per observable thing a run did: it started, a node ran, a model
answered, a tool returned, a checkpoint was written, it ended. The shape is
the seed of the runtime-observability contract proposed in
``docs/architecture/roadmap.md`` (T3): every field an exporter needs to map
onto OpenTelemetry is here, and fields a source cannot fill stay ``None``.

Three rules keep the contract honest:

- **Nothing is estimated.** ``usage`` and ``cost_usd`` are what the provider
  reported, or ``None``. An inspector that shows "0 tokens" for a provider that
  reported nothing is lying; one that shows "not reported" is not.
- **Payloads are references, not copies.** ``input_preview`` and
  ``output_preview`` are already redacted and truncated by the capture policy
  in :mod:`~agent_starter_demo.domain.execution.redaction` before they get here.
- **Identity is explicit.** ``run_id``, ``thread_id``, ``session_id`` and
  ``parent_run_id`` are separate fields, because "which conversation", "which
  invocation" and "which process session" are three different questions.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue

SCHEMA_VERSION: Final = 2
"""Version 2 adds the skill event types and the ``skill*`` identity fields.

It is additive: every version 1 event is a valid version 2 event, so a store
written before the change still loads. A version 1 *reader* does not know the
new event types, which is what the number is for.
"""


class EventType(str, Enum):
    """What happened."""

    RUN_STARTED = "run_started"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    NODE_STARTED = "node_started"
    NODE_COMPLETED = "node_completed"
    NODE_FAILED = "node_failed"
    MODEL_RESPONSE = "model_response"
    TOOL_RESULT = "tool_result"
    CHECKPOINT_SAVED = "checkpoint_saved"
    SKILLS_AVAILABLE = "skills_available"
    SKILL_ACTIVATED = "skill_activated"
    SKILL_DEACTIVATED = "skill_deactivated"
    SKILL_DENIED = "skill_denied"


class EventStatus(str, Enum):
    """The outcome an event reports, where it reports one."""

    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    ESCALATED = "escalated"
    INTERRUPTED = "interrupted"


class TokenUsage(BaseModel):
    """Token counts exactly as the provider reported them."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class ExecutionEvent(BaseModel):
    """One observable step of one agent run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION
    event_id: str
    event_type: EventType
    timestamp: datetime
    sequence: int = Field(ge=0, description="Monotonic order within the run.")

    # Correlation.
    run_id: str
    parent_run_id: str | None = None
    thread_id: str | None = None
    session_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None

    # What was running.
    agent_id: str
    agent_version: str
    graph_version: str | None = None
    configuration_version: str | None = None
    node_id: str | None = None
    task_id: str | None = None
    step: int | None = None

    # Outcome.
    status: EventStatus | None = None
    duration_ms: float | None = None
    error_category: str | None = None
    error_message: str | None = None

    # Identity of what was called.
    model: str | None = None
    tool: str | None = None
    # Which revision of which skill: the digest ties a run to exact content.
    skill: str | None = None
    skill_version: str | None = None
    skill_digest: str | None = None

    # Accounting, as reported; never estimated.
    usage: TokenUsage | None = None
    cost_usd: float | None = None

    # Redacted payload references.
    input_preview: str | None = None
    output_preview: str | None = None

    attributes: dict[str, JsonValue] = Field(default_factory=dict)
    evidence_refs: tuple[str, ...] = ()


__all__ = [
    "SCHEMA_VERSION",
    "EventStatus",
    "EventType",
    "ExecutionEvent",
    "TokenUsage",
]
