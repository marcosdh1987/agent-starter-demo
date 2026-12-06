"""Fold a run's events into the summary an inspector draws.

Pure on purpose: the visualisation is a function of recorded events and the
recorded topology, nothing else. If the summary says a node ran three times,
three ``node_started`` events say so — the projection adds arithmetic, never
facts.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from agent_starter_demo.domain.execution.events import (
    EventStatus,
    EventType,
    ExecutionEvent,
    TokenUsage,
)
from agent_starter_demo.domain.execution.topology import END_NODE, START_NODE

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.domain.execution.topology import GraphTopology


class RunSummary(BaseModel):
    """What one run did, derived from its events."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    agent_id: str | None = None
    agent_version: str | None = None
    thread_id: str | None = None
    session_id: str | None = None
    graph_version: str | None = None
    status: EventStatus = EventStatus.RUNNING
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_ms: float | None = None
    current_node: str | None = None
    node_visits: dict[str, int] = Field(default_factory=dict)
    transitions: dict[str, int] = Field(
        default_factory=dict, description='Keyed "source->target".'
    )
    tool_calls: int = 0
    errors: int = 0
    stop_reason: str | None = None
    escalated: bool = False
    usage: TokenUsage | None = None
    events: int = 0
    events_dropped: int = 0
    question_preview: str | None = None
    input_messages: int | None = Field(
        default=None,
        description="Messages handed to the graph, as `run_started` recorded.",
    )
    input_prior_messages: int | None = Field(
        default=None,
        description=(
            "Of those, the ones ahead of the question: history that travelled "
            "inside the input instead of being restored by a checkpointer."
        ),
    )
    thread_messages_restored: int | None = Field(
        default=None,
        description=(
            "Messages the thread already held when the run began, as its "
            "input checkpoint recorded. None when no such checkpoint was "
            "recorded: a graph without a checkpointer restores nothing, and "
            "the summary does not turn that absence into a zero."
        ),
    )
    checkpointer: bool | None = Field(
        default=None,
        description=(
            "Whether the graph restores threads by itself, as `run_started` "
            "recorded. None when the run did not say."
        ),
    )
    skills_available: tuple[str, ...] = ()
    skills_active: dict[str, dict[str, str | None]] = Field(
        default_factory=dict,
        description=(
            "Skills in force at the last event read, keyed by name, each with "
            "its version, digest and activation source as recorded."
        ),
    )
    skills_denied: int = 0

    @property
    def loops(self) -> dict[str, int]:
        """Nodes that ran more than once, with their repeat counts."""
        return {node: n - 1 for node, n in self.node_visits.items() if n > 1}

    @property
    def prior_messages(self) -> int | None:
        """Messages the run started with besides its own question.

        The sum of the two places prior turns can come from, so one number
        tells a turn that continues a conversation from one that starts it.

        None while that is not known: when the run recorded neither count, and
        when the graph has a checkpointer but its input checkpoint is not among
        the events (a replay stopped before it, or the event was dropped). Only
        a graph recorded as having no checkpointer restores nothing for sure.
        """
        if self.input_prior_messages is None:
            return None
        if self.thread_messages_restored is None and self.checkpointer is not False:
            return None
        return (self.thread_messages_restored or 0) + self.input_prior_messages


def _count(value: object) -> int | None:
    """A recorded count, or None for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _add(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return left + right


def summarize(
    events: Sequence[ExecutionEvent],
    topology: GraphTopology | None = None,
) -> RunSummary:
    """Summarise one run's events.

    Transitions are counted between consecutive *supersteps*: every node that
    started in step ``n`` is linked to every node that started in the previous
    non-empty step. When a topology is given, only pairs the graph can actually
    take are counted, so parallel branches in one superstep do not invent edges
    between siblings. For a graph with one node per step — every shape this
    template ships — the result is exact.
    """
    ordered = sorted(events, key=lambda e: e.sequence)
    if not ordered:
        raise ValueError("Cannot summarise a run with no events.")

    first = ordered[0]
    visits: dict[str, int] = {}
    transitions: dict[str, int] = {}
    open_tasks: dict[str, str] = {}
    steps: dict[int, list[str]] = {}
    status = EventStatus.RUNNING
    ended_at: datetime | None = None
    duration_ms: float | None = None
    tool_calls = errors = dropped = 0
    stop_reason: str | None = None
    escalated = False
    usage: TokenUsage | None = None
    question: str | None = None
    last_model_stop: str | None = None
    skills_available: tuple[str, ...] = ()
    skills_active: dict[str, dict[str, str | None]] = {}
    skills_denied = 0
    input_messages: int | None = None
    input_prior_messages: int | None = None
    thread_messages_restored: int | None = None
    checkpointer: bool | None = None

    for event in ordered:
        kind = event.event_type
        if kind is EventType.RUN_STARTED:
            question = event.input_preview
            input_messages = _count(event.attributes.get("input_messages"))
            input_prior_messages = _count(event.attributes.get("input_prior_messages"))
            has_saver = event.attributes.get("checkpointer")
            checkpointer = has_saver if isinstance(has_saver, bool) else None
        elif kind is EventType.CHECKPOINT_SAVED:
            # Only a run's input checkpoint carries this, and only once.
            restored = _count(event.attributes.get("thread_messages_restored"))
            if restored is not None and thread_messages_restored is None:
                thread_messages_restored = restored
        elif kind is EventType.NODE_STARTED and event.node_id:
            visits[event.node_id] = visits.get(event.node_id, 0) + 1
            if event.task_id:
                open_tasks[event.task_id] = event.node_id
            if event.step is not None:
                steps.setdefault(event.step, []).append(event.node_id)
        elif kind in (EventType.NODE_COMPLETED, EventType.NODE_FAILED):
            if event.task_id:
                open_tasks.pop(event.task_id, None)
            if kind is EventType.NODE_FAILED:
                errors += 1
        elif kind is EventType.MODEL_RESPONSE:
            # The last model response's own stop reason, as recorded. The run's
            # final state only carries one when the turn escalated, so without
            # this a normal completion would have no recorded stop reason.
            model_stop = event.attributes.get("stop_reason")
            if isinstance(model_stop, str) and model_stop:
                last_model_stop = model_stop
            calls = event.attributes.get("tool_calls")
            tool_calls += len(calls) if isinstance(calls, list) else 0
            if event.usage is not None:
                usage = TokenUsage(
                    input_tokens=_add(
                        usage.input_tokens if usage else None,
                        event.usage.input_tokens,
                    ),
                    output_tokens=_add(
                        usage.output_tokens if usage else None,
                        event.usage.output_tokens,
                    ),
                    total_tokens=_add(
                        usage.total_tokens if usage else None,
                        event.usage.total_tokens,
                    ),
                )
        elif kind is EventType.TOOL_RESULT and event.status is EventStatus.ERROR:
            errors += 1
        elif kind is EventType.SKILLS_AVAILABLE:
            offered = event.attributes.get("skills")
            skills_available = tuple(
                str(item["name"])
                for item in (offered if isinstance(offered, list) else [])
                if isinstance(item, dict) and item.get("name")
            )
        elif kind is EventType.SKILL_ACTIVATED and event.skill:
            source = event.attributes.get("activation_source")
            skills_active[event.skill] = {
                "version": event.skill_version,
                "digest": event.skill_digest,
                "source": source if isinstance(source, str) else None,
            }
        elif kind is EventType.SKILL_DEACTIVATED and event.skill:
            skills_active.pop(event.skill, None)
        elif kind is EventType.SKILL_DENIED:
            skills_denied += 1
        elif kind in (EventType.RUN_COMPLETED, EventType.RUN_FAILED):
            status = event.status or (
                EventStatus.ERROR if kind is EventType.RUN_FAILED else EventStatus.OK
            )
            ended_at = event.timestamp
            duration_ms = event.duration_ms
            raw_stop = event.attributes.get("stop_reason")
            stop_reason = raw_stop if isinstance(raw_stop, str) and raw_stop else None
            escalated = event.attributes.get("escalated") is True
            raw_dropped = event.attributes.get("events_dropped")
            dropped = raw_dropped if isinstance(raw_dropped, int) else 0
            if kind is EventType.RUN_FAILED:
                errors += 1

    def count(source: str, target: str) -> None:
        if topology is None or topology.has_edge(source, target):
            key = f"{source}->{target}"
            transitions[key] = transitions.get(key, 0) + 1

    # The entry and exit edges have no node events of their own, but they are
    # traversed by definition: a run that started reached its first node from
    # START, and a run that completed left its last node for END. They are
    # counted only when the topology confirms the edge exists.
    previous: list[str] = [START_NODE] if topology is not None else []
    for step in sorted(steps):
        current = steps[step]
        for source in previous:
            for target in current:
                count(source, target)
        previous = current
    if topology is not None and status in (EventStatus.OK, EventStatus.ESCALATED):
        for source in previous:
            if source != START_NODE:
                count(source, END_NODE)

    running = status is EventStatus.RUNNING
    current_node = next(reversed(open_tasks.values()), None) if running else None
    if stop_reason is None and not running:
        stop_reason = last_model_stop

    return RunSummary(
        run_id=first.run_id,
        agent_id=first.agent_id,
        agent_version=first.agent_version,
        thread_id=first.thread_id,
        session_id=first.session_id,
        graph_version=first.graph_version,
        status=status,
        started_at=first.timestamp,
        ended_at=ended_at,
        duration_ms=duration_ms,
        current_node=current_node,
        node_visits=visits,
        transitions=transitions,
        tool_calls=tool_calls,
        errors=errors,
        stop_reason=stop_reason,
        escalated=escalated,
        usage=usage,
        events=len(ordered),
        events_dropped=dropped,
        question_preview=question,
        input_messages=input_messages,
        input_prior_messages=input_prior_messages,
        thread_messages_restored=thread_messages_restored,
        checkpointer=checkpointer,
        skills_available=skills_available,
        skills_active=skills_active,
        skills_denied=skills_denied,
    )


__all__ = ["RunSummary", "summarize"]
