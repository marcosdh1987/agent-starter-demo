"""The recording graph runner, against the real compiled graph.

The recorder's claim is that it observes LangGraph's own debug stream without
changing what the graph does. So most tests here run the production graph from
``build_graph`` with only the chat model scripted, and compare what the
recorder wrote with what actually happened. A handful use a fake graph that
replays hand-written debug chunks, to reach branches (node errors, interrupts,
odd payload shapes) a scripted model cannot provoke.

Like ``tests/test_graph.py``, this file does not assume the graph's shape.
Tests that need a tool node skip on capability, read from the graph
``build_graph`` actually compiles, so they stay honest if that shape changes.
"""

from __future__ import annotations

import json
import logging
from contextlib import ExitStack, contextmanager
from itertools import pairwise
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.application.ports import GraphRunner
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.execution.events import (
    EventStatus,
    EventType,
    ExecutionEvent,
    TokenUsage,
)
from agent_starter_demo.domain.execution.projection import summarize
from agent_starter_demo.domain.execution.redaction import REDACTED, CaptureMode
from agent_starter_demo.domain.execution.topology import END_NODE, GraphTopology
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.conversation import (
    InMemoryConversationStore,
    LangGraphConversationStore,
)
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.inspector import (
    JsonlRunStore,
    RecordingGraphRunner,
    build_recording_runner,
    configuration_fingerprint,
)
from agent_starter_demo.infrastructure.observability import NullTracer

# Every module that may hold a `build_llm` binding for the installed shape.
_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


@contextmanager
def patched_llm(mock_llm):
    """Patch `build_llm` wherever the installed graph shape binds it."""
    with ExitStack() as stack:
        patched = 0
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=mock_llm))
            except (AttributeError, ModuleNotFoundError):
                continue
            patched += 1
        assert patched, "no build_llm binding found — the graph would call out"
        yield


def _config(**overrides: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "_env_file": None,
        "model_provider": "openai",
        "model_name": "",
        "openai_api_key": "test-key",
        "max_iterations": 1,
        "langfuse_enabled_flag": False,
    }
    return AgentConfig(**{**values, **overrides})


GRAPH_NODES = frozenset(build_graph(_config(), []).get_graph().nodes)

requires_tools = pytest.mark.skipif(
    "tools" not in GRAPH_NODES,
    reason="this graph shape has no tool node",
)


class ListSink:
    """An in-memory EventSink."""

    def __init__(self) -> None:
        self.events: list[ExecutionEvent] = []
        self.topologies: list[GraphTopology] = []

    def append(self, event: ExecutionEvent) -> None:
        self.events.append(event)

    def save_topology(self, topology: GraphTopology) -> None:
        self.topologies.append(topology)

    def of(self, kind: EventType) -> list[ExecutionEvent]:
        return [e for e in self.events if e.event_type is kind]


class FlakySink(ListSink):
    """Fails the first ``failures`` appends, then works."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures

    def append(self, event: ExecutionEvent) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise OSError("disk full")
        super().append(event)


class BrokenSink:
    """Fails at everything."""

    def append(self, event: ExecutionEvent) -> None:
        raise OSError("disk full")

    def save_topology(self, topology: GraphTopology) -> None:
        raise OSError("disk full")


def _state(question: str = "q") -> dict[str, Any]:
    """The initial state AgentService builds."""
    return {
        "messages": [HumanMessage(content=question)],
        "iteration": 0,
        "max_iterations": 1,
        "reflection_notes": "",
        "stop_reason": "",
        "escalated": False,
        "tool_call_count": 0,
        "run_started_at": 0.0,
        "resume_count": 0,
    }


def _llm(*responses: AIMessage | Exception) -> MagicMock:
    mock = MagicMock()
    mock.bind_tools.return_value = mock
    mock.invoke.side_effect = list(responses)
    return mock


def _answer(text: str = "answer", **metadata: Any) -> AIMessage:
    return AIMessage(
        text, response_metadata={"finish_reason": "stop", "model_name": "m", **metadata}
    )


def _plain_run_llm() -> MagicMock:
    """An answer, then the critic's verdict (unused by shapes without one)."""
    return _llm(_answer(), AIMessage("DONE"), AIMessage("DONE"))


def _turns_llm(*answers: str) -> MagicMock:
    """One answer per turn, each followed by the critic's verdict if there is one."""
    responses: list[AIMessage] = []
    for text in answers:
        responses.append(_answer(text))
        if "reflect" in GRAPH_NODES:
            responses.append(AIMessage("DONE"))
    return _llm(*responses)


def _runner(graph: Any, sink: Any, **kwargs: Any) -> RecordingGraphRunner:
    return RecordingGraphRunner(
        graph, sink, agent_id="agent", agent_version="1.0", **kwargs
    )


def _service(runner: RecordingGraphRunner, conversation: Any) -> AgentService:
    return AgentService(
        runner,
        tracer=NullTracer(),
        agent_name="t",
        max_iterations=1,
        session_id="s",
        conversation=conversation,
    )


def _input_checkpoints(events: list[ExecutionEvent]) -> list[ExecutionEvent]:
    """The checkpoints LangGraph wrote on receiving a run's input."""
    return [
        e
        for e in events
        if e.event_type is EventType.CHECKPOINT_SAVED
        and e.attributes.get("source") == "input"
    ]


def _first(events: list[ExecutionEvent], kind: EventType) -> ExecutionEvent:
    return next(e for e in events if e.event_type is kind)


@tool
def lookup(query: str, api_key: str = "") -> str:
    """Look something up. Fails the way a flaky upstream does."""
    return ToolResultEnvelope.failed(
        "Upstream timed out.",
        category=ErrorCategory.TRANSIENT,
        attempted=f"lookup({query!r})",
    ).model_dump_json()


def _tool_call_llm() -> MagicMock:
    return _llm(
        AIMessage(
            "",
            tool_calls=[
                {
                    "name": "lookup",
                    "args": {"query": "q", "api_key": "sk-live-abcdefgh1234"},
                    "id": "call-1",
                    "type": "tool_call",
                }
            ],
            response_metadata={"finish_reason": "tool_calls", "model_name": "m"},
        ),
        AIMessage(
            "answer",
            response_metadata={"finish_reason": "stop", "model_name": "m"},
            usage_metadata={"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
        ),
        AIMessage("DONE"),
    )


# ---------------------------------------------------------------------------
# The real graph
# ---------------------------------------------------------------------------


class TestTransparency:
    def test_the_runner_satisfies_the_graph_runner_port(self):
        """That conformance is what lets the composition root swap it in."""
        with patched_llm(_plain_run_llm()):
            graph = build_graph(_config(), [])
        assert isinstance(_runner(graph, ListSink()), GraphRunner)

    def test_invoke_returns_what_the_bare_graph_returns(self):
        """Recording must not change the result the service reads."""
        with patched_llm(_plain_run_llm()):
            bare = build_graph(_config(), []).invoke(_state())
        with patched_llm(_plain_run_llm()):
            recorded = _runner(build_graph(_config(), []), ListSink()).invoke(_state())

        assert recorded.keys() == bare.keys()
        assert [m.content for m in recorded["messages"]] == [
            m.content for m in bare["messages"]
        ]
        assert recorded["escalated"] is bare["escalated"] is False

    def test_the_topology_is_saved_once_at_construction(self):
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            graph = build_graph(_config(), [])
        runner = _runner(graph, sink)

        assert sink.topologies == [runner.topology]
        assert set(runner.topology.nodes) == set(graph.get_graph().nodes)

    def test_attributes_that_are_not_runs_belong_to_the_graph(self):
        """get_graph, get_state and friends must keep working on the wrapper."""
        with patched_llm(_plain_run_llm()):
            graph = build_graph(_config(), [], checkpointer=InMemorySaver())
            runner = _runner(graph, ListSink())
            config = {"configurable": {"thread_id": "t"}}
            runner.invoke(_state(), config)

        assert set(runner.get_graph().nodes) == set(graph.get_graph().nodes)
        assert runner.get_state(config).values["messages"][-1].content in {
            "answer",
            "DONE",
        }
        with pytest.raises(AttributeError):
            _ = runner.no_such_attribute


class TestWhatARunRecords:
    def test_every_event_carries_the_run_identity(self):
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            runner = _runner(
                build_graph(_config(), []),
                sink,
                session_id="sess",
                configuration_version="cfg123",
            )
            runner.invoke(
                _state(),
                {
                    "run_id": "11111111-2222-3333-4444-555555555555",
                    "configurable": {"thread_id": "th"},
                    "metadata": {"parent_run_id": "parent"},
                },
            )

        assert sink.events, "nothing was recorded"
        for event in sink.events:
            assert event.run_id == "11111111-2222-3333-4444-555555555555"
            assert event.thread_id == "th"
            assert event.parent_run_id == "parent"
            assert event.session_id == "sess"
            assert event.agent_id == "agent"
            assert event.agent_version == "1.0"
            assert event.configuration_version == "cfg123"
            assert event.graph_version == runner.topology.fingerprint
        assert [e.sequence for e in sink.events] == list(range(len(sink.events)))

    def test_a_run_id_is_minted_when_the_caller_has_none(self):
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            _runner(build_graph(_config(), []), sink).invoke(_state())

        assert len({e.run_id for e in sink.events}) == 1
        assert sink.events[0].run_id

    def test_a_plain_run_starts_runs_nodes_and_completes(self):
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            _runner(build_graph(_config(), []), sink).invoke(_state("hello there"))

        first, last = sink.events[0], sink.events[-1]
        assert first.event_type is EventType.RUN_STARTED
        assert first.input_preview == "hello there"
        assert last.event_type is EventType.RUN_COMPLETED
        assert last.status is EventStatus.OK
        assert last.attributes["events_dropped"] == 0
        assert last.attributes["escalated"] is False
        assert last.output_preview is not None

        started = [e.node_id for e in sink.of(EventType.NODE_STARTED)]
        completed = [e.node_id for e in sink.of(EventType.NODE_COMPLETED)]
        assert started == completed
        assert set(started) <= set(GRAPH_NODES)

    def test_reported_usage_is_recorded_and_unreported_usage_is_none(self):
        """The inspector must say "not reported" rather than show zero tokens."""
        sink = ListSink()
        llm = _llm(
            AIMessage(
                "answer",
                response_metadata={"finish_reason": "stop", "model_name": "m"},
                usage_metadata={
                    "input_tokens": 3,
                    "output_tokens": 4,
                    "total_tokens": 7,
                },
            ),
            AIMessage("DONE"),
        )
        with patched_llm(llm):
            _runner(build_graph(_config(), []), sink).invoke(_state())
        responses = sink.of(EventType.MODEL_RESPONSE)
        assert responses[0].usage == TokenUsage(
            input_tokens=3, output_tokens=4, total_tokens=7
        )
        assert responses[0].model == "m"
        assert responses[0].attributes["stop_reason"] == "end_turn"
        assert responses[0].attributes["provider_stop_reason"] == "stop"

        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            _runner(build_graph(_config(), []), sink).invoke(_state())
        assert all(e.usage is None for e in sink.of(EventType.MODEL_RESPONSE))

    @requires_tools
    def test_a_tool_run_records_calls_results_and_their_failure_category(self):
        sink = ListSink()
        with patched_llm(_tool_call_llm()):
            graph = build_graph(_config(), [lookup])
            result = _runner(graph, sink).invoke(_state())

        assert result["messages"][-1].content in {"answer", "DONE"}
        started = {e.node_id for e in sink.of(EventType.NODE_STARTED)}
        assert {"begin_run", "llm_call", "tools"} <= started

        call, final = sink.of(EventType.MODEL_RESPONSE)[:2]
        assert call.model == "m"
        assert call.usage is None
        assert call.attributes["stop_reason"] == "tool_use"
        (recorded_call,) = call.attributes["tool_calls"]
        assert recorded_call["name"] == "lookup"
        assert recorded_call["args"] == {"query": "q", "api_key": REDACTED}
        assert call.evidence_refs == ("call-1",)
        assert final.usage == TokenUsage(
            input_tokens=3, output_tokens=4, total_tokens=7
        )

        (tool_result,) = sink.of(EventType.TOOL_RESULT)
        assert tool_result.tool == "lookup"
        assert tool_result.node_id == "tools"
        assert tool_result.status is EventStatus.ERROR
        assert tool_result.error_category == "transient"
        assert tool_result.attributes["retryable"] is True
        assert tool_result.attributes["envelope_status"] == "error"
        assert tool_result.attributes["tool_call_id"] == "call-1"
        assert tool_result.attributes["blocked_by"] is None
        assert tool_result.evidence_refs == ("call-1",)

        summary = summarize(sink.events)
        assert summary.tool_calls == 1
        assert summary.errors == 1
        assert summary.status is EventStatus.OK

    @requires_tools
    def test_the_secret_never_reaches_the_store_in_any_field(self, tmp_path):
        """Redaction is applied before the event exists, not when it is shown."""
        store = JsonlRunStore(tmp_path)
        with patched_llm(_tool_call_llm()):
            _runner(build_graph(_config(), [lookup]), store).invoke(_state())

        (run_file,) = (tmp_path / "runs").iterdir()
        assert "sk-live-abcdefgh1234" not in run_file.read_text(encoding="utf-8")

    @requires_tools
    def test_capture_none_keeps_the_shape_and_drops_the_content(self):
        sink = ListSink()
        with patched_llm(_tool_call_llm()):
            graph = build_graph(_config(), [lookup])
            _runner(graph, sink, capture=CaptureMode.NONE).invoke(_state("secret q"))

        assert sink.events[0].input_preview is None
        assert all(e.output_preview is None for e in sink.events)
        args = sink.of(EventType.MODEL_RESPONSE)[0].attributes["tool_calls"][0]["args"]
        assert args == {"query": "<str, 1 chars>", "api_key": REDACTED}

    @requires_tools
    def test_a_policy_refusal_is_recorded_as_blocked_by_a_precondition(self):
        """The inspector must show *why* a tool did not run, not just that it failed."""
        from agent_starter_demo.domain.policy.preconditions import (
            PolicyEngine,
            Precondition,
        )

        policy = PolicyEngine(
            preconditions=(
                Precondition(
                    tool="lookup",
                    requires_fact="get_customer:succeeded",
                    reason="Verify the customer first.",
                ),
            )
        )
        sink = ListSink()
        with patched_llm(_tool_call_llm()):
            graph = build_graph(_config(), [lookup], policy=policy)
            _runner(graph, sink).invoke(_state())

        (refusal,) = sink.of(EventType.TOOL_RESULT)
        assert refusal.attributes["blocked_by"] == "precondition"
        assert refusal.status is EventStatus.ERROR
        assert refusal.error_category == "business"
        assert refusal.attributes["retryable"] is False


class TestCheckpoints:
    def test_checkpoints_are_recorded_when_a_checkpointer_is_present(self):
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            graph = build_graph(_config(), [], checkpointer=InMemorySaver())
            _runner(graph, sink).invoke(_state(), {"configurable": {"thread_id": "t"}})

        checkpoints = sink.of(EventType.CHECKPOINT_SAVED)
        assert checkpoints
        ids = [c.attributes["checkpoint_id"] for c in checkpoints]
        assert all(ids)
        assert len(set(ids)) == len(ids)
        # Each checkpoint after the first points at the one before it.
        for previous, current in pairwise(checkpoints):
            parent = current.attributes["parent_checkpoint_id"]
            assert parent == previous.attributes["checkpoint_id"]
        assert checkpoints[0].evidence_refs == (ids[0],)

    def test_no_checkpoint_events_without_a_checkpointer(self):
        """Nothing was persisted, so the inspector must not claim otherwise."""
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            _runner(build_graph(_config(), []), sink).invoke(_state())

        assert sink.of(EventType.CHECKPOINT_SAVED) == []


class TestConversationContext:
    """A run that continues a thread must say so, without reading checkpoints.

    Driven through ``AgentService`` and the real stores, because where the
    history comes from is the service's decision: restored by the checkpointer
    when the graph persists its runs, carried inside the input when it does not.
    """

    @pytest.mark.parametrize("thread_id", [None, "t"])
    def test_a_run_that_starts_a_thread_restores_nothing(self, thread_id):
        sink = ListSink()
        with patched_llm(_turns_llm("first answer")):
            graph = build_graph(_config(), [], checkpointer=InMemorySaver())
            service = _service(_runner(graph, sink), LangGraphConversationStore(graph))
            service.run("first question", thread_id=thread_id)

        started = sink.events[0]
        assert started.attributes["input_messages"] == 1
        assert started.attributes["input_prior_messages"] == 0
        assert "input_prior_preview" not in started.attributes
        (entry,) = _input_checkpoints(sink.events)
        assert entry.attributes["thread_messages_restored"] == 0
        assert entry.attributes["thread_restored_preview"] == []
        answered = _first(sink.events, EventType.MODEL_RESPONSE)
        assert answered.attributes["state_messages_in"] == 1
        assert started.attributes["checkpointer"] is True
        summary = summarize(sink.events)
        assert summary.thread_messages_restored == 0
        assert summary.input_messages == 1
        assert summary.prior_messages == 0

    def test_a_second_turn_reports_the_thread_it_restored(self):
        sink = ListSink()
        config = {"configurable": {"thread_id": "t"}}
        with patched_llm(_turns_llm("first answer", "second answer")):
            graph = build_graph(_config(), [], checkpointer=InMemorySaver())
            service = _service(_runner(graph, sink), LangGraphConversationStore(graph))
            service.run("first question", thread_id="t")
            thread = list(graph.get_state(config).values["messages"])
            first_turn = len(sink.events)
            answer = service.run("second question", thread_id="t")

        assert answer == "second answer"
        assert [m.content for m in thread[:2]] == ["first question", "first answer"]
        events = sink.events[first_turn:]
        started = events[0]
        # What was handed to the graph has not changed meaning: one message.
        assert started.attributes["input_messages"] == 1
        assert started.attributes["input_prior_messages"] == 0
        (entry,) = _input_checkpoints(events)
        assert entry.attributes["thread_messages_restored"] == len(thread)
        assert entry.attributes["thread_restored_preview"] == [
            {"type": m.type, "preview": m.content} for m in thread
        ]
        # The node was handed the restored thread plus this turn's question.
        answered = _first(events, EventType.MODEL_RESPONSE)
        assert answered.attributes["state_messages_in"] == len(thread) + 1
        node = next(
            e
            for e in events
            if e.event_type is EventType.NODE_STARTED and e.task_id == answered.task_id
        )
        assert node.attributes["state_messages_in"] == len(thread) + 1
        assert node.attributes["state_message_types_in"]["human"] == 2
        summary = summarize(events)
        assert summary.thread_messages_restored == len(thread)
        assert summary.input_messages == 1
        assert summary.prior_messages == len(thread)
        # Until the input checkpoint is among the events, a graph that has a
        # checkpointer has not said what it restored: not "nothing".
        assert summarize(events[:1]).prior_messages is None

    def test_the_restored_thread_is_previewed_once_per_run(self):
        """Every model call re-reads the thread; the store must not re-copy it."""
        sink = ListSink()
        with patched_llm(_turns_llm("first answer", "second answer")):
            graph = build_graph(_config(), [], checkpointer=InMemorySaver())
            service = _service(_runner(graph, sink), LangGraphConversationStore(graph))
            service.run("first question", thread_id="t")
            first_turn = len(sink.events)
            service.run("second question", thread_id="t")

        events = sink.events[first_turn:]
        carriers = [e for e in events if "thread_restored_preview" in e.attributes]
        assert len(carriers) == 1
        elsewhere = [e for e in events if e is not carriers[0]]
        assert "first question" not in json.dumps(
            [e.model_dump(mode="json") for e in elsewhere]
        )

    @requires_tools
    def test_the_state_messages_grow_between_model_calls_of_one_run(self):
        sink = ListSink()
        with patched_llm(_tool_call_llm()):
            _runner(build_graph(_config(), [lookup]), sink).invoke(_state())

        calls = sink.of(EventType.MODEL_RESPONSE)
        # The question; then the question, the tool call and its result.
        assert [c.attributes["state_messages_in"] for c in calls] == [1, 3]
        second = next(
            e for e in sink.of(EventType.NODE_STARTED) if e.task_id == calls[1].task_id
        )
        assert second.attributes["state_message_types_in"] == {
            "human": 1,
            "ai": 1,
            "tool": 1,
        }

    def test_history_carried_in_the_input_is_reported_as_input(self):
        """No checkpointer, and a plain conversation store on the service.

        The service then loads the history into the input itself. (``Agent``
        wires no store under ``CHECKPOINTER=none``; a service built with one
        is how this path is reached.) Nothing was restored from a checkpoint,
        so nothing may say it was; the prior turns are counted and previewed
        where they really arrived.
        """
        sink = ListSink()
        with patched_llm(_turns_llm("first answer", "second answer")):
            graph = build_graph(_config(), [])
            service = _service(_runner(graph, sink), InMemoryConversationStore())
            service.run("first question", thread_id="t")
            first_turn = len(sink.events)
            service.run("second question", thread_id="t")

        events = sink.events[first_turn:]
        started = events[0]
        assert started.attributes["input_messages"] == 3
        assert started.attributes["input_prior_messages"] == 2
        assert started.attributes["input_prior_preview"] == [
            {"type": "human", "preview": "first question"},
            {"type": "ai", "preview": "first answer"},
        ]
        assert not any("thread_messages_restored" in e.attributes for e in events)
        answered = _first(events, EventType.MODEL_RESPONSE)
        assert answered.attributes["state_messages_in"] == 3
        summary = summarize(events)
        assert started.attributes["checkpointer"] is False
        assert summary.thread_messages_restored is None
        assert summary.input_messages == 3
        assert summary.input_prior_messages == 2
        assert summary.prior_messages == 2
        # The first turn on this path started a conversation, and with no
        # checkpointer to wait for, the summary can say so.
        assert summarize(sink.events[:first_turn]).prior_messages == 0

    @pytest.mark.parametrize("persists", [True, False])
    def test_capture_none_keeps_the_counts_and_types_and_drops_the_text(self, persists):
        sink = ListSink()
        with patched_llm(_turns_llm("first answer", "second answer")):
            if persists:
                graph = build_graph(_config(), [], checkpointer=InMemorySaver())
                store: Any = LangGraphConversationStore(graph)
            else:
                graph = build_graph(_config(), [])
                store = InMemoryConversationStore()
            service = _service(_runner(graph, sink, capture=CaptureMode.NONE), store)
            service.run("first question", thread_id="t")
            first_turn = len(sink.events)
            service.run("second question", thread_id="t")

        events = sink.events[first_turn:]
        if persists:
            (entry,) = _input_checkpoints(events)
            assert entry.attributes["thread_messages_restored"] >= 2
            previews = entry.attributes["thread_restored_preview"]
        else:
            assert events[0].attributes["input_prior_messages"] == 2
            previews = events[0].attributes["input_prior_preview"]
        assert [p["type"] for p in previews][:2] == ["human", "ai"]
        assert all(p["preview"] is None for p in previews)
        answered = _first(events, EventType.MODEL_RESPONSE)
        assert answered.attributes["state_messages_in"] >= 3
        stored = json.dumps([e.model_dump(mode="json") for e in sink.events])
        for text in ("first question", "first answer", "second question"):
            assert text not in stored


class TestEndings:
    def test_a_truncated_turn_is_recorded_as_escalated(self):
        """A response cut off at max_tokens must not look like a complete run."""
        sink = ListSink()
        llm = _llm(
            AIMessage("Half an ans", response_metadata={"finish_reason": "length"}),
            AIMessage("DONE"),
        )
        with patched_llm(llm):
            runner = _runner(build_graph(_config(), []), sink)
            result = runner.invoke(_state())

        assert result["escalated"] is True
        last = sink.events[-1]
        assert last.event_type is EventType.RUN_COMPLETED
        assert last.status is EventStatus.ESCALATED
        assert last.attributes["stop_reason"] == "max_tokens"
        assert last.attributes["escalated"] is True
        response = sink.of(EventType.MODEL_RESPONSE)[0]
        assert response.attributes["stop_reason"] == "max_tokens"
        assert response.attributes["provider_stop_reason"] == "length"

        summary = summarize(sink.events, runner.topology)
        assert summary.status is EventStatus.ESCALATED
        assert summary.stop_reason == "max_tokens"
        assert summary.transitions.get(f"escalate->{END_NODE}") == 1

    def test_a_failing_model_records_run_failed_and_reraises(self):
        """The recorder reports the failure; it must not swallow it."""
        sink = ListSink()
        with patched_llm(_llm(ConnectionError("network down\nstack detail"))):
            runner = _runner(build_graph(_config(), []), sink)
            with pytest.raises(ConnectionError):
                runner.invoke(_state())

        last = sink.events[-1]
        assert last.event_type is EventType.RUN_FAILED
        assert last.status is EventStatus.ERROR
        assert last.error_category == ErrorCategory.TRANSIENT.value
        assert last.error_message == "network down"
        assert last.attributes["exception"] == "ConnectionError"
        assert last.duration_ms is not None
        assert summarize(sink.events).status is EventStatus.ERROR


class TestSinkFailures:
    def test_a_sink_that_always_fails_does_not_break_the_run(self, caplog):
        """Observability must never be the reason a run fails."""
        with patched_llm(_plain_run_llm()):
            graph = build_graph(_config(), [])
            with caplog.at_level(logging.WARNING):
                runner = _runner(graph, BrokenSink())
                result = runner.invoke(_state())

        assert result["messages"][-1].content in {"answer", "DONE"}
        messages = [r.getMessage() for r in caplog.records]
        assert any("topology" in m for m in messages)
        # The first lost event is logged; the rest are only counted.
        assert sum("could not record" in m for m in messages) == 1

    def test_lost_events_are_counted_on_the_final_event(self):
        """A gap in the record must be visible, not silently absorbed."""
        sink = FlakySink(failures=2)
        with patched_llm(_plain_run_llm()):
            _runner(build_graph(_config(), []), sink).invoke(_state())

        last = sink.events[-1]
        assert last.event_type is EventType.RUN_COMPLETED
        assert last.attributes["events_dropped"] == 2
        # The lost events keep their sequence numbers, so the gap is visible.
        assert sink.events[0].sequence == 2
        assert summarize(sink.events).events_dropped == 2


class TestStream:
    def test_stream_yields_the_same_updates_as_the_bare_graph(self):
        with patched_llm(_plain_run_llm()):
            bare = list(build_graph(_config(), []).stream(_state()))
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            recorded = list(_runner(build_graph(_config(), []), sink).stream(_state()))

        assert [list(chunk) for chunk in recorded] == [list(chunk) for chunk in bare]
        assert [list(chunk) for chunk in recorded] == [
            [e.node_id] for e in sink.of(EventType.NODE_STARTED)
        ]
        assert sink.events[-1].event_type is EventType.RUN_COMPLETED
        assert sink.events[-1].status is EventStatus.OK

    def test_a_stream_closed_early_is_recorded_as_interrupted(self):
        """The consumer walked away; the run neither completed nor failed."""
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            stream = _runner(build_graph(_config(), []), sink).stream(_state())
            next(stream)
            stream.close()

        last = sink.events[-1]
        assert last.event_type is EventType.RUN_COMPLETED
        assert last.status is EventStatus.INTERRUPTED
        assert "stopped reading" in str(last.attributes["reason"])

    def test_a_failing_stream_records_run_failed_and_reraises(self):
        sink = ListSink()
        with patched_llm(_llm(ConnectionError("network down"))):
            stream = _runner(build_graph(_config(), []), sink).stream(_state())
            with pytest.raises(ConnectionError):
                list(stream)

        assert sink.events[-1].event_type is EventType.RUN_FAILED

    def test_a_streamed_escalation_is_recorded_and_still_marked_for_the_user(self):
        """AgentService.stream reads the escalation flag from the updates."""
        sink = ListSink()
        llm = _llm(
            AIMessage("Half an ans", response_metadata={"finish_reason": "length"}),
        )
        with patched_llm(llm):
            runner = _runner(build_graph(_config(), []), sink)
            service = AgentService(
                runner,
                tracer=NullTracer(),
                agent_name="t",
                max_iterations=1,
                session_id="s",
            )
            chunks = list(service.stream("write an essay"))

        # The marker's reason depends on the shape (an `escalate` node need
        # not re-emit `stop_reason`); the recorded run must know it either way.
        assert "[incomplete answer" in chunks[-1]
        last = sink.events[-1]
        assert last.status is EventStatus.ESCALATED
        assert last.attributes["stop_reason"] == "max_tokens"


# ---------------------------------------------------------------------------
# The configuration fingerprint and the factory
# ---------------------------------------------------------------------------


class TestConfigurationFingerprint:
    def test_equal_configurations_have_equal_fingerprints(self):
        assert configuration_fingerprint(_config()) == configuration_fingerprint(
            _config()
        )
        assert len(configuration_fingerprint(_config())) == 12

    @pytest.mark.parametrize(
        "change",
        [
            {"model_name": "gpt-4o"},
            {"temperature": 0.1},
            {"max_iterations": 5},
            {"max_tool_calls": 3},
            {"max_tokens": 256},
        ],
    )
    def test_a_non_secret_change_changes_the_fingerprint(self, change):
        """Two runs with one fingerprint must have run with the same settings."""
        assert configuration_fingerprint(_config(**change)) != (
            configuration_fingerprint(_config())
        )

    @pytest.mark.parametrize(
        "change",
        [
            {"openai_api_key": "another-key"},
            {"anthropic_api_key": "sk-ant-x"},
            {"langfuse_secret_key": "sk-lf-x"},
            {"lmstudio_api_key": "proxy-key"},
        ],
    )
    def test_a_secret_change_does_not_change_the_fingerprint(self, change):
        """Rotating a key is not a configuration change, and must not be hashed."""
        assert configuration_fingerprint(_config(**change)) == (
            configuration_fingerprint(_config())
        )


class TestBuildRecordingRunner:
    def test_the_factory_reads_its_settings_from_the_config(self, tmp_path):
        config = _config(
            inspector_dir=str(tmp_path),
            inspector_max_runs=5,
            inspector_capture="none",
            agent_slug="my-agent",
            agent_version="9.9.9",
        )
        with patched_llm(_plain_run_llm()):
            runner = build_recording_runner(
                build_graph(config, []), config, session_id="sess"
            )
            runner.invoke(_state("private question"))

        store = JsonlRunStore(tmp_path)
        (run_id,) = store.run_ids()
        events = store.events(run_id)
        assert events[0].agent_id == "my-agent"
        assert events[0].agent_version == "9.9.9"
        assert events[0].session_id == "sess"
        assert events[0].configuration_version == configuration_fingerprint(config)
        assert events[0].input_preview is None  # capture "none"
        assert store.topology(runner.topology.fingerprint) == runner.topology
        assert runner._sink._max_runs == 5


# ---------------------------------------------------------------------------
# Payload shapes a scripted model cannot produce
# ---------------------------------------------------------------------------


class _ReplayGraph:
    """Replays hand-written ``(mode, chunk)`` pairs as LangGraph would."""

    def __init__(self, chunks: list[tuple[str, Any]], error: BaseException | None):
        self._chunks = chunks
        self._error = error
        self.stream_modes: list[Any] = []

    def get_graph(self) -> Any:
        edge = SimpleNamespace
        return SimpleNamespace(
            nodes={"__start__": None, "work": None, "__end__": None},
            edges=[
                edge(source="__start__", target="work", conditional=False),
                edge(source="work", target="__end__", conditional=False),
            ],
        )

    def stream(self, input: Any, config: Any = None, *, stream_mode: Any = None):
        self.stream_modes.append(stream_mode)
        yield from self._chunks
        if self._error is not None:
            raise self._error


def _debug(kind: str, payload: dict[str, Any], *, ts: Any, step: int = 1):
    return ("debug", {"type": kind, "step": step, "timestamp": ts, "payload": payload})


def _replay(
    *chunks: tuple[str, Any],
    error: BaseException | None = None,
    state: dict[str, Any] | None = None,
    **runner_options: Any,
) -> tuple[ListSink, _ReplayGraph]:
    sink = ListSink()
    graph = _ReplayGraph(list(chunks), error)
    runner = _runner(graph, sink, **runner_options)
    if error is None:
        runner.invoke(_state() if state is None else state)
    else:
        with pytest.raises(type(error)):
            runner.invoke(_state() if state is None else state)
    return sink, graph


def _input_checkpoint(messages: Any, *, checkpoint_id: str = "c1", **extra: Any):
    """The checkpoint LangGraph writes on receiving a run's input."""
    return _debug(
        "checkpoint",
        {
            "config": {"configurable": {"checkpoint_id": checkpoint_id}},
            "metadata": {"source": "input"},
            "values": {"messages": messages},
            "next": ["__start__"],
            **extra,
        },
        ts="2026-01-01T00:00:00+00:00",
        step=4,
    )


def _task(task_input: Any = None, **payload: Any):
    body = {"id": "t1", "name": "work", "triggers": ["start"], **payload}
    if task_input is not None:
        body["input"] = task_input
    return _debug("task", body, ts="2026-01-01T00:00:01+00:00")


class TestNativePayloads:
    def test_invoke_drives_the_debug_and_values_stream(self):
        _, graph = _replay(("values", {"messages": []}))
        assert graph.stream_modes == [["debug", "values"]]

    def test_durations_come_from_langgraphs_own_timestamps(self):
        sink, _ = _replay(
            _debug(
                "task",
                {"id": "t1", "name": "work", "triggers": ["start:work"]},
                ts="2026-01-01T00:00:00+00:00",
            ),
            _debug(
                "task_result",
                {"id": "t1", "name": "work", "result": {"count": 2}},
                ts="2026-01-01T00:00:01.500000+00:00",
            ),
        )
        (completed,) = sink.of(EventType.NODE_COMPLETED)
        assert completed.duration_ms == 1500.0
        assert completed.attributes["state_update"] == {"count": 2}
        assert sink.of(EventType.NODE_STARTED)[0].attributes["triggers"] == [
            "start:work"
        ]

    def test_a_node_error_is_recorded_as_node_failed(self):
        sink, _ = _replay(
            _debug("task", {"id": "t1", "name": "work"}, ts="bad timestamp"),
            _debug(
                "task_result",
                {"id": "t1", "name": "work", "result": [], "error": "boom"},
                ts=None,
            ),
        )
        (failed,) = sink.of(EventType.NODE_FAILED)
        assert failed.status is EventStatus.ERROR
        assert failed.error_message == "boom"
        assert failed.duration_ms is not None  # both stamps fell back to "now"

    def test_an_interrupted_node_is_marked_interrupted(self):
        sink, _ = _replay(
            _debug(
                "task_result",
                {"id": "t9", "name": "work", "result": {}, "interrupts": [{"v": 1}]},
                ts="2026-01-01T00:00:00+00:00",
            ),
        )
        (completed,) = sink.of(EventType.NODE_COMPLETED)
        assert completed.status is EventStatus.INTERRUPTED
        assert completed.attributes["interrupts"] == 1
        assert completed.duration_ms is None  # its start was never seen

    def test_writes_reported_as_channel_pairs_are_read(self):
        """LangGraph reports writes as a mapping or as (channel, value) pairs."""
        message = AIMessage(
            content=[{"type": "text", "text": "hel"}, "lo", {"type": "image"}],
            response_metadata={"model": "fallback-model-key"},
        )
        sink, _ = _replay(
            _debug(
                "task_result",
                {
                    "id": "t1",
                    "name": "work",
                    "result": [("messages", message), ("count", 2), "junk"],
                },
                ts="2026-01-01T00:00:00+00:00",
            ),
        )
        (completed,) = sink.of(EventType.NODE_COMPLETED)
        assert completed.attributes["keys_written"] == ["count", "messages"]
        assert completed.attributes["messages_written"] == [
            {"type": "ai", "preview": "hello"}
        ]
        (response,) = sink.of(EventType.MODEL_RESPONSE)
        assert response.output_preview == "hello"
        assert response.model == "fallback-model-key"
        # No stop reason reported: normalised to end_turn, raw kept as None.
        assert response.attributes["stop_reason"] == "end_turn"
        assert response.attributes["provider_stop_reason"] is None

    def test_writes_of_an_unknown_shape_are_ignored(self):
        sink, _ = _replay(
            _debug(
                "task_result",
                {"id": "t1", "name": "work", "result": "opaque"},
                ts="2026-01-01T00:00:00+00:00",
            ),
            _debug("something_new", {}, ts="2026-01-01T00:00:00+00:00"),
        )
        (completed,) = sink.of(EventType.NODE_COMPLETED)
        assert completed.attributes["keys_written"] == []

    @pytest.mark.parametrize(
        ("content", "status", "expected"),
        [
            ("plain text, not JSON", "success", EventStatus.OK),
            ('["a", "list"]', "success", EventStatus.OK),
            ("Error: the tool raised", "error", EventStatus.ERROR),
            ('{"status": "empty", "message": "none"}', "success", EventStatus.OK),
        ],
    )
    def test_tool_results_without_an_error_envelope(self, content, status, expected):
        message = ToolMessage(
            content=content, tool_call_id="c1", name="t", status=status
        )
        sink, _ = _replay(
            _debug(
                "task_result",
                {"id": "t1", "name": "tools", "result": {"messages": [message]}},
                ts="2026-01-01T00:00:00+00:00",
            ),
        )
        (result,) = sink.of(EventType.TOOL_RESULT)
        assert result.status is expected
        assert result.error_category is None
        assert result.attributes["blocked_by"] is None

    def test_a_checkpoint_without_an_id_is_not_recorded(self):
        sink, _ = _replay(
            _debug(
                "checkpoint",
                {"config": {"configurable": {}}, "next": ["work"]},
                ts="2026-01-01T00:00:00+00:00",
            ),
        )
        assert sink.of(EventType.CHECKPOINT_SAVED) == []

    def test_the_preview_of_a_long_thread_is_bounded_and_the_count_is_not(self):
        """The store must not grow with the length of the conversation."""
        from agent_starter_demo.infrastructure.inspector.recorder import (
            THREAD_PREVIEW_MESSAGES,
        )

        thread = [
            HumanMessage(f"turn {i}") if i % 2 == 0 else AIMessage(f"reply {i}")
            for i in range(40)
        ]
        sink, _ = _replay(_input_checkpoint(thread))

        (entry,) = sink.of(EventType.CHECKPOINT_SAVED)
        assert entry.attributes["thread_messages_restored"] == 40
        preview = entry.attributes["thread_restored_preview"]
        assert len(preview) == THREAD_PREVIEW_MESSAGES < 40
        assert preview[-1] == {"type": "ai", "preview": "reply 39"}
        assert preview[0]["preview"] == f"turn {40 - THREAD_PREVIEW_MESSAGES}"

    def test_a_long_restored_message_is_truncated_by_the_capture_policy(self):
        sink, _ = _replay(_input_checkpoint([HumanMessage("x" * 5000)]))

        (entry,) = sink.of(EventType.CHECKPOINT_SAVED)
        (preview,) = entry.attributes["thread_restored_preview"]
        assert len(preview["preview"]) < 400

    def test_a_secret_in_the_restored_thread_is_redacted(self):
        thread = [HumanMessage("my key is sk-live-abcdefgh1234")]
        sink, _ = _replay(_input_checkpoint(thread))

        (entry,) = sink.of(EventType.CHECKPOINT_SAVED)
        stored = json.dumps(entry.model_dump(mode="json"))
        assert "sk-live-abcdefgh1234" not in stored
        assert REDACTED in stored

    def test_only_the_first_input_checkpoint_of_a_run_carries_the_thread(self):
        thread = [HumanMessage("q"), AIMessage("a")]
        sink, _ = _replay(
            _input_checkpoint(thread),
            _input_checkpoint(thread, checkpoint_id="c2"),
        )

        first, second = sink.of(EventType.CHECKPOINT_SAVED)
        assert first.attributes["thread_messages_restored"] == 2
        assert second.attributes["source"] == "input"
        assert "thread_messages_restored" not in second.attributes
        assert "thread_restored_preview" not in second.attributes

    def test_a_checkpoint_written_inside_the_loop_does_not_describe_the_thread(self):
        """Its values already hold this run's messages: they were not restored."""
        sink, _ = _replay(
            _debug(
                "checkpoint",
                {
                    "config": {"configurable": {"checkpoint_id": "c1"}},
                    "metadata": {"source": "loop"},
                    "values": {"messages": [HumanMessage("q")]},
                },
                ts="2026-01-01T00:00:00+00:00",
            ),
        )

        (checkpoint,) = sink.of(EventType.CHECKPOINT_SAVED)
        assert checkpoint.attributes["source"] == "loop"
        assert "thread_messages_restored" not in checkpoint.attributes

    @pytest.mark.parametrize(
        "metadata", [None, {}, {"source": "made up"}, {"source": 7}, "junk"]
    )
    def test_a_checkpoint_source_outside_langgraphs_own_is_not_stored(self, metadata):
        sink, _ = _replay(
            _debug(
                "checkpoint",
                {
                    "config": {"configurable": {"checkpoint_id": "c1"}},
                    "metadata": metadata,
                    "values": {"messages": [HumanMessage("q")]},
                },
                ts="2026-01-01T00:00:00+00:00",
            ),
        )

        (checkpoint,) = sink.of(EventType.CHECKPOINT_SAVED)
        assert checkpoint.attributes["source"] is None
        assert "thread_messages_restored" not in checkpoint.attributes

    @pytest.mark.parametrize("values", [None, "junk", {}, {"messages": "junk"}])
    def test_an_input_checkpoint_whose_state_cannot_be_read_claims_nothing(
        self, values
    ):
        sink, _ = _replay(
            _debug(
                "checkpoint",
                {
                    "config": {"configurable": {"checkpoint_id": "c1"}},
                    "metadata": {"source": "input"},
                    "values": values,
                },
                ts="2026-01-01T00:00:00+00:00",
            ),
        )

        (checkpoint,) = sink.of(EventType.CHECKPOINT_SAVED)
        assert "thread_messages_restored" not in checkpoint.attributes
        assert sink.events[-1].attributes["events_dropped"] == 0

    def test_a_node_reports_the_state_messages_it_was_handed(self):
        state = {"messages": [HumanMessage("q"), AIMessage("a"), HumanMessage("q2")]}
        sink, _ = _replay(
            _task(state),
            _debug(
                "task_result",
                {"id": "t1", "name": "work", "result": {"messages": [_answer()]}},
                ts="2026-01-01T00:00:02+00:00",
            ),
        )

        started = sink.of(EventType.NODE_STARTED)[0]
        assert started.attributes["state_messages_in"] == 3
        assert started.attributes["state_message_types_in"] == {"human": 2, "ai": 1}
        assert sink.of(EventType.MODEL_RESPONSE)[0].attributes["state_messages_in"] == 3

    @pytest.mark.parametrize(
        "task_input", [None, "junk", {"iteration": 1}, {"messages": 7}]
    )
    def test_a_node_whose_input_has_no_messages_reports_none_not_zero(self, task_input):
        """Zero would say the node read an empty transcript; this one read none."""
        sink, _ = _replay(
            _task(task_input),
            _debug(
                "task_result",
                {"id": "t1", "name": "work", "result": {"messages": [_answer()]}},
                ts="2026-01-01T00:00:02+00:00",
            ),
        )

        started = sink.of(EventType.NODE_STARTED)[0]
        assert started.attributes["state_messages_in"] is None
        assert started.attributes["state_message_types_in"] is None
        assert (
            sink.of(EventType.MODEL_RESPONSE)[0].attributes["state_messages_in"] is None
        )
        assert sink.events[-1].attributes["events_dropped"] == 0

    def test_a_lone_message_in_a_nodes_input_counts_as_one(self):
        sink, _ = _replay(_task({"messages": HumanMessage("q")}))

        started = sink.of(EventType.NODE_STARTED)[0]
        assert started.attributes["state_messages_in"] == 1

    def test_a_runner_that_is_not_a_compiled_graph_has_an_unknown_checkpointer(
        self,
    ):
        """The replay graph has no ``checkpointer`` attribute to ask."""
        sink, _ = _replay()

        assert sink.events[0].attributes["checkpointer"] is None
        assert summarize(sink.events).prior_messages is None

    def test_a_graph_that_fails_when_asked_for_its_checkpointer_is_still_wrapped(
        self,
    ):
        class Touchy(_ReplayGraph):
            @property
            def checkpointer(self) -> Any:
                raise RuntimeError("not ready")

        sink = ListSink()
        _runner(Touchy([], None), sink).invoke(_state())

        assert sink.events[0].attributes["checkpointer"] is None
        assert sink.events[-1].event_type is EventType.RUN_COMPLETED

    def test_an_input_without_a_question_reports_no_prior_messages(self):
        """Nothing marks where this turn begins, so nothing is called prior."""
        sink, _ = _replay(state={"messages": [AIMessage("a"), AIMessage("b")]})

        started = sink.events[0]
        assert started.attributes["input_messages"] == 2
        assert started.attributes["input_prior_messages"] is None
        assert "input_prior_preview" not in started.attributes

    def test_the_preview_of_history_carried_in_the_input_is_bounded_too(self):
        from agent_starter_demo.infrastructure.inspector.recorder import (
            THREAD_PREVIEW_MESSAGES,
        )

        history = [
            HumanMessage(f"turn {i}") if i % 2 == 0 else AIMessage(f"reply {i}")
            for i in range(40)
        ]
        sink, _ = _replay(state={"messages": [*history, HumanMessage("now")]})

        started = sink.events[0]
        assert started.attributes["input_messages"] == 41
        assert started.attributes["input_prior_messages"] == 40
        preview = started.attributes["input_prior_preview"]
        assert len(preview) == THREAD_PREVIEW_MESSAGES
        assert preview[-1] == {"type": "ai", "preview": "reply 39"}

    def test_an_interrupt_from_outside_the_process_is_recorded_and_reraised(self):
        """Ctrl-C is a BaseException, not an Exception: no category, still a failure."""
        sink, _ = _replay(error=KeyboardInterrupt())

        last = sink.events[-1]
        assert last.event_type is EventType.RUN_FAILED
        assert last.error_category is None
        assert last.attributes["exception"] == "KeyboardInterrupt"
        assert last.error_message == ""


def test_callbacks_receive_the_run_id_as_a_uuid(tmp_path):
    """LangChain types ``run_id`` as a UUID and passes it to every callback.

    The recorder once put a *string* in the config, so with the inspector on
    a Langfuse handler received ``str`` where LangChain promises ``UUID``.
    """
    from uuid import UUID

    from langchain_core.callbacks import BaseCallbackHandler
    from langchain_core.messages import AIMessage, HumanMessage

    from agent_starter_demo.config import AgentConfig
    from agent_starter_demo.infrastructure.graph.builder import build_graph
    from agent_starter_demo.infrastructure.inspector import (
        JsonlRunStore,
        RecordingGraphRunner,
    )

    class Spy(BaseCallbackHandler):
        def __init__(self):
            self.root_ids = []

        def on_chain_start(
            self, serialized, inputs, *, run_id, parent_run_id=None, **kw
        ):
            if parent_run_id is None:
                self.root_ids.append(run_id)

    model = MagicMock()
    model.bind_tools.return_value = model
    from agent_starter_demo.domain.prompts.defaults import REFLECTION_SYSTEM_PROMPT

    model.invoke.side_effect = lambda messages, *a, **k: AIMessage(
        "DONE" if messages[0].content == REFLECTION_SYSTEM_PROMPT else "Paris.",
        response_metadata={"finish_reason": "stop"},
    )
    with ExitStack() as stack:
        for target in (
            "agent_starter_demo.infrastructure.graph.nodes.build_llm",
            "agent_starter_demo.infrastructure.graph.builder.build_llm",
        ):
            try:
                stack.enter_context(patch(target, return_value=model))
            except AttributeError:
                continue
        graph = build_graph(AgentConfig(_env_file=None, openai_api_key="test-key"), [])

    store = JsonlRunStore(tmp_path)
    runner = RecordingGraphRunner(graph, store, agent_id="a", agent_version="1")
    spy = Spy()
    given = "a6c05052-8dd3-441b-8c01-34c275a0f600"

    runner.invoke(
        {"messages": [HumanMessage("q")]}, {"run_id": given, "callbacks": [spy]}
    )

    assert spy.root_ids and all(isinstance(r, UUID) for r in spy.root_ids)
    assert store.run_ids() == [given]


def test_a_run_id_is_normalised_to_a_uuid():
    """UUID objects pass through, UUID strings parse, anything else is replaced."""
    from uuid import UUID

    from agent_starter_demo.infrastructure.inspector.recorder import _as_uuid

    given = UUID("a6c05052-8dd3-441b-8c01-34c275a0f600")
    assert _as_uuid(given) is given
    assert _as_uuid(str(given)) == given
    assert isinstance(_as_uuid("not-a-uuid"), UUID)
    assert isinstance(_as_uuid(None), UUID)


# ---------------------------------------------------------------------------
# Review regressions: a recorder problem must never become a run problem
# ---------------------------------------------------------------------------


class TestRecorderNeverBreaksARun:
    def test_a_lone_message_input_runs_as_it_does_without_the_recorder(self):
        """The add_messages reducer accepts one message; ``start`` once did not."""
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            runner = _runner(build_graph(_config(), []), sink)
            result = runner.invoke({"messages": HumanMessage("hi")})

        assert result["messages"][-1].content == "answer"
        started = sink.of(EventType.RUN_STARTED)[0]
        assert started.input_preview == "hi"

    def test_a_failing_recording_step_is_counted_not_raised(self, monkeypatch):
        from agent_starter_demo.infrastructure.inspector import recorder as module

        def explode(self, chunk):
            raise RuntimeError("recorder bug")

        monkeypatch.setattr(module._RunRecorder, "on_debug", explode)
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            runner = _runner(build_graph(_config(), []), sink)
            result = runner.invoke(_state())

        assert result["messages"][-1].content == "answer"
        final = sink.events[-1]
        assert final.event_type is EventType.RUN_COMPLETED
        assert final.attributes["events_dropped"] > 0

    def test_an_unreadable_topology_does_not_stop_construction(self, monkeypatch):
        from agent_starter_demo.infrastructure.inspector import recorder as module

        def broken(graph):
            raise RuntimeError("no drawable graph")

        monkeypatch.setattr(module, "topology_of", broken)
        sink = ListSink()
        with patched_llm(_plain_run_llm()):
            runner = _runner(build_graph(_config(), []), sink)
            runner.invoke(_state())

        assert runner.topology is None
        assert sink.events and all(e.graph_version is None for e in sink.events)

    def test_an_interrupted_run_is_recorded_as_interrupted_not_ok(self):
        from langgraph.graph import START, StateGraph
        from langgraph.types import interrupt
        from typing_extensions import TypedDict

        class State(TypedDict, total=False):
            answer: str

        def ask(state: State) -> State:
            return {"answer": interrupt("approve?")}

        builder = StateGraph(State)
        builder.add_node("ask", ask)
        builder.add_edge(START, "ask")
        graph = builder.compile(checkpointer=InMemorySaver())
        sink = ListSink()

        result = _runner(graph, sink).invoke({}, {"configurable": {"thread_id": "t"}})

        assert "__interrupt__" in result
        final = sink.events[-1]
        assert final.event_type is EventType.RUN_COMPLETED
        assert final.status is EventStatus.INTERRUPTED

    def test_tool_derived_attributes_are_sanitised(self):
        """Tool output is untrusted: unknown categories and non-bools are dropped."""
        sink = ListSink()
        recorder = module_recorder(sink)
        message = ToolMessage(
            content=json.dumps(
                {
                    "status": "error",
                    "error_category": "<script>",
                    "is_retryable": "yes",
                    "detail": {"blocked_by": "sk-abcdefghijklmnop"},
                }
            ),
            tool_call_id="c1",
            name="t",
        )

        recorder._on_tool_result(message, "tools", "task", 1, _now())

        event = sink.of(EventType.TOOL_RESULT)[0]
        assert event.error_category is None
        assert event.attributes["retryable"] is None
        assert "sk-abcdefghijklmnop" not in json.dumps(event.attributes)


def module_recorder(sink: ListSink):
    from agent_starter_demo.infrastructure.inspector.recorder import _RunRecorder

    return _RunRecorder(
        sink,
        agent_id="a",
        agent_version="1",
        graph_version=None,
        configuration_version=None,
        session_id=None,
        capture=CaptureMode.PREVIEW,
        run_id="r",
        thread_id=None,
        parent_run_id=None,
    )


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def test_an_envelope_status_outside_the_taxonomy_is_not_stored():
    """``status`` is tool output: free text there must not reach the store.

    Review of PR #14: ``envelope_status`` was copied verbatim, so a tool
    answering ``{"status": "<an email or a token>"}`` wrote that text to the
    JSONL even under ``INSPECTOR_CAPTURE=none``.
    """
    sink = ListSink()
    recorder = module_recorder(sink)
    message = ToolMessage(
        content=json.dumps({"status": "ana@example.com sk-abcdefghijklmnop"}),
        tool_call_id="c1",
        name="t",
    )

    recorder._on_tool_result(message, "tools", "task", 1, _now())

    event = sink.of(EventType.TOOL_RESULT)[0]
    assert event.attributes["envelope_status"] is None
    assert "ana@example.com" not in json.dumps(event.attributes)


@pytest.mark.parametrize("status", ["ok", "empty", "error"])
def test_taxonomy_statuses_are_kept(status):
    sink = ListSink()
    recorder = module_recorder(sink)
    message = ToolMessage(
        content=json.dumps({"status": status}), tool_call_id="c1", name="t"
    )

    recorder._on_tool_result(message, "tools", "task", 1, _now())

    assert sink.of(EventType.TOOL_RESULT)[0].attributes["envelope_status"] == status
