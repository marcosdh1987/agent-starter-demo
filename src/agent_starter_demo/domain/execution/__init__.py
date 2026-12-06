"""What an agent run did, as data: topology, execution events and redaction.

Everything here is pure — stdlib and ``pydantic`` — because it is the part of
observability that must not depend on how events are collected. LangGraph's
stream, an OpenTelemetry exporter and a test fixture all produce the same
:class:`~agent_starter_demo.domain.execution.events.ExecutionEvent`, and the
projection that turns events into a run summary neither knows nor cares which.

The contract is deliberately *observational*. It records decisions the system
made (routing, tool calls, policy refusals, escalations, state transitions) and
the evidence they rest on. It has no field for a model's private reasoning, and
nothing in it is inferred: a value the runtime did not report — a token count, a
cost — is ``None``, never an estimate.
"""

from agent_starter_demo.domain.execution.events import (
    SCHEMA_VERSION,
    EventStatus,
    EventType,
    ExecutionEvent,
    TokenUsage,
)
from agent_starter_demo.domain.execution.projection import RunSummary, summarize
from agent_starter_demo.domain.execution.redaction import (
    CaptureMode,
    redact_text,
    redact_value,
)
from agent_starter_demo.domain.execution.topology import (
    END_NODE,
    START_NODE,
    GraphEdge,
    GraphTopology,
)

__all__ = [
    "END_NODE",
    "SCHEMA_VERSION",
    "START_NODE",
    "CaptureMode",
    "EventStatus",
    "EventType",
    "ExecutionEvent",
    "GraphEdge",
    "GraphTopology",
    "RunSummary",
    "TokenUsage",
    "redact_text",
    "redact_value",
    "summarize",
]
