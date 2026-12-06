"""Unit tests for the agent use case.

This file is the proof that the layering did something. It exercises the full
run/stream behaviour against a hand-written fake graph, and
``test_the_service_module_imports_no_framework`` asserts that the module under
test pulls in neither LangGraph nor Langfuse — the property that makes these
tests fast and the use case portable.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent_starter_demo.application.agent_service import AgentRunResult, AgentService


class FakeGraph:
    """A hand-written :class:`GraphRunner`. No LangGraph involved."""

    def __init__(self, result: dict[str, Any] | None = None, events=None) -> None:
        self.result = result or {"messages": []}
        self.events = events or []
        self.invoke_calls: list[tuple[dict, Any]] = []
        self.stream_calls: list[tuple[dict, Any]] = []

    def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
        self.invoke_calls.append((input, config))
        return self.result

    def stream(self, input: dict[str, Any], config: Any = None):
        self.stream_calls.append((input, config))
        yield from self.events


class SilentTracer:
    """A Tracer that never produces a run config."""

    def build_callbacks(self) -> list[Any]:
        return []

    def build_run_config(self, *, agent_name, question, session_id):
        return None


class RecordingTracer:
    """A Tracer that always produces a run config and records its arguments."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    def build_callbacks(self) -> list[Any]:
        return [object()]

    def build_run_config(self, *, agent_name, question, session_id):
        self.calls.append(
            {
                "agent_name": agent_name,
                "question": question,
                "session_id": session_id,
            }
        )
        return {"run_name": "langchain-agent-run", "session": session_id}


def _service(graph, tracer=None, *, max_iterations: int = 3) -> AgentService:
    return AgentService(
        graph,
        tracer=tracer or SilentTracer(),
        agent_name="TestAgent",
        max_iterations=max_iterations,
        session_id="session-1",
    )


class TestRun:
    def test_returns_the_last_assistant_message(self):
        graph = FakeGraph(
            {
                "messages": [
                    HumanMessage(content="What is Python?"),
                    AIMessage(content="A programming language."),
                ]
            }
        )

        assert _service(graph).run("What is Python?") == "A programming language."

    def test_seeds_the_initial_state(self):
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})

        _service(graph, max_iterations=7).run("hello")

        state, _ = graph.invoke_calls[0]
        assert state["iteration"] == 0
        assert state["max_iterations"] == 7
        assert state["reflection_notes"] == ""
        assert isinstance(state["messages"][0], HumanMessage)
        assert state["messages"][0].content == "hello"

    def test_seeds_the_escalation_fields(self):
        """A run must start unescalated; the graph writes them, not the reader."""
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})

        _service(graph).run("hello")

        state, _ = graph.invoke_calls[0]
        assert state["stop_reason"] == ""
        assert state["escalated"] is False

    def test_an_escalated_run_is_not_returned_as_a_plain_answer(self):
        """The graph's escalation signal must survive the service boundary.

        A response truncated at ``max_tokens`` used to come back as an ordinary
        string, so every caller presented half an answer as though it were
        complete.
        """
        graph = FakeGraph(
            {
                "messages": [AIMessage(content="Half an ans")],
                "stop_reason": "max_tokens",
                "escalated": True,
            }
        )

        result = _service(graph).run("q")

        assert result == "Half an ans"  # still usable as the string it was
        assert result.escalated is True
        assert result.stop_reason == "max_tokens"

    def test_a_complete_run_reports_no_escalation(self):
        graph = FakeGraph({"messages": [AIMessage(content="Done.")]})

        result = _service(graph).run("q")

        assert isinstance(result, AgentRunResult)
        assert result.escalated is False
        assert result.stop_reason == ""

    def test_skips_empty_assistant_messages(self):
        graph = FakeGraph(
            {
                "messages": [
                    AIMessage(content=""),
                    AIMessage(content="The real answer."),
                ]
            }
        )

        assert _service(graph).run("q") == "The real answer."

    def test_skips_internal_reflection_messages(self):
        """`[Self-...]` messages are scaffolding, never the caller's answer."""
        graph = FakeGraph(
            {
                "messages": [
                    AIMessage(content="The real answer."),
                    AIMessage(content="[Self-critique] could be clearer"),
                ]
            }
        )

        assert _service(graph).run("q") == "The real answer."

    def test_ignores_non_assistant_messages(self):
        graph = FakeGraph(
            {
                "messages": [
                    SystemMessage(content="you are helpful"),
                    HumanMessage(content="q"),
                ]
            }
        )

        assert _service(graph).run("q") == ""

    def test_returns_empty_string_when_there_are_no_messages(self):
        assert _service(FakeGraph({})).run("q") == ""

    def test_a_thread_id_reaches_the_graph_even_with_no_tracer(self):
        """A checkpointed graph raises without `configurable.thread_id`.

        That key used to come only from the tracer, so with Langfuse disabled --
        the default -- every run against the default in-memory checkpointer
        failed. Tracing is a side concern that may be absent; thread identity
        is not.
        """
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})

        _service(graph).run("q")

        assert graph.invoke_calls[0][1]["configurable"]["thread_id"]

    def test_runs_without_a_thread_never_share_one(self):
        """They used to share the session id, and so one transcript (B-01)."""
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})
        service = _service(graph)

        service.run("first")
        service.run("second")

        first, second = (
            call[1]["configurable"]["thread_id"] for call in graph.invoke_calls
        )
        assert first != second
        assert "session-1" not in {first, second}

    def test_an_explicit_thread_id_is_what_the_checkpointer_sees(self):
        """It used to be overwritten by the session id, so two conversations
        shared one checkpoint namespace."""
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})

        _service(graph, RecordingTracer()).run("q", thread_id="conversation-7")

        configurable = graph.invoke_calls[0][1]["configurable"]
        assert configurable["thread_id"] == "conversation-7"

    def test_forwards_the_run_config_when_the_tracer_provides_one(self):
        graph = FakeGraph({"messages": [AIMessage(content="ok")]})
        tracer = RecordingTracer()

        _service(graph, tracer).run("trace me")

        sent = graph.invoke_calls[0][1]
        assert sent["run_name"] == "langchain-agent-run"
        # The trace session still groups by the agent's session id; only the
        # checkpoint thread is private to the run.
        assert sent["session"] == "session-1"
        assert sent["configurable"]["thread_id"].startswith("run-")
        assert tracer.calls == [
            {
                "agent_name": "TestAgent",
                "question": "trace me",
                "session_id": "session-1",
            }
        ]


class TestExtraState:
    """A custom graph's own state keys can be seeded; the service's cannot."""

    def test_extra_state_reaches_the_graph_alongside_the_seeded_keys(self):
        graph = FakeGraph()

        _service(graph).run("q", extra_state={"skill_requests": [{"name": "x"}]})

        state, _ = graph.invoke_calls[0]
        assert state["skill_requests"] == [{"name": "x"}]
        assert state["iteration"] == 0

    def test_extra_state_cannot_replace_the_transcript_or_a_counter(self):
        import pytest

        graph = FakeGraph()

        for key in ("messages", "tool_call_count", "max_iterations"):
            with pytest.raises(ValueError, match=key):
                _service(graph).run("q", extra_state={key: 0})
        assert graph.invoke_calls == []


class TestStream:
    def test_yields_content_from_every_node_output(self):
        graph = FakeGraph(
            events=[
                {"llm_call": {"messages": [AIMessage(content="Hello ")]}},
                {"llm_call": {"messages": [AIMessage(content="World")]}},
            ]
        )

        assert list(_service(graph).stream("hi")) == ["Hello ", "World"]

    def test_skips_empty_chunks(self):
        graph = FakeGraph(
            events=[
                {"llm_call": {"messages": [AIMessage(content="")]}},
                {"llm_call": {"messages": [AIMessage(content="text")]}},
            ]
        )

        assert list(_service(graph).stream("hi")) == ["text"]

    def test_an_escalated_stream_says_so_in_a_final_chunk(self):
        """A stream has no flag field, so the signal has to ride the text.

        Without it a consumer concatenating chunks receives a truncated answer
        that looks exactly like a complete one.
        """
        graph = FakeGraph(
            events=[
                {"llm_call": {"messages": [AIMessage(content="Half an ans")]}},
                {"escalate": {"escalated": True, "stop_reason": "max_tokens"}},
            ]
        )

        chunks = list(_service(graph).stream("q"))

        assert chunks[0] == "Half an ans"
        assert "incomplete answer" in chunks[-1]
        assert "max_tokens" in chunks[-1]

    def test_a_complete_stream_gains_no_extra_chunk(self):
        graph = FakeGraph(
            events=[{"llm_call": {"messages": [AIMessage(content="Done.")]}}]
        )

        assert list(_service(graph).stream("q")) == ["Done."]

    def test_tolerates_node_outputs_without_messages(self):
        graph = FakeGraph(events=[{"router": {"reflection_notes": "DONE"}}])

        assert list(_service(graph).stream("hi")) == []

    def test_forwards_the_run_config(self):
        graph = FakeGraph(events=[])

        list(_service(graph, RecordingTracer()).stream("q"))

        sent = graph.stream_calls[0][1]
        assert sent["run_name"] == "langchain-agent-run"
        assert sent["session"] == "session-1"
        assert sent["configurable"]["thread_id"].startswith("run-")


def test_the_service_module_imports_no_framework():
    """The use case must stay portable: no LangGraph, no Langfuse, no FastAPI.

    Asserted statically over the AST rather than by inspecting ``sys.modules``,
    because the rest of the suite has already imported those packages by the
    time this runs.
    """
    source = Path(AgentService.__module__.replace(".", "/"))
    module_path = Path(sys.modules[AgentService.__module__].__file__ or str(source))
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    forbidden = {"langgraph", "langfuse", "fastapi", "uvicorn", "pydantic_settings"}
    assert not (imported & forbidden), (
        f"agent_service imports a framework: {sorted(imported & forbidden)}"
    )
