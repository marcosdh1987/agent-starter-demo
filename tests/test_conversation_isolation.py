"""Conversation isolation against the compiled graph and a real checkpointer.

``tests/test_agent_service_conversation.py`` drives the service with a fake
graph and a fake store, which is exactly why two defects survived it: both
only exist when the graph itself checkpoints.

- A run with no ``thread_id`` used the agent's session id as its thread, so
  every "stateless" caller appended to one shared, ever-growing transcript
  (backlog B-01).
- A threaded turn was stored twice: once by the checkpointer during the run,
  and again by the service appending the exchange afterwards (backlog B-02).

Written against the graph ``build_graph`` actually compiles, so it holds
whatever shape that graph has.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent_starter_demo.agent import Agent
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.prompts.defaults import REFLECTION_SYSTEM_PROMPT

_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


class RecordingModel:
    """Answers ``re: <question>`` and remembers what each call was shown."""

    def __init__(self) -> None:
        self.seen: list[list[str]] = []

    def bind_tools(self, *_args, **_kwargs) -> RecordingModel:
        return self

    def invoke(self, messages, *_args, **_kwargs) -> AIMessage:
        first = messages[0]
        if (
            isinstance(first, SystemMessage)
            and first.content == REFLECTION_SYSTEM_PROMPT
        ):
            return AIMessage("DONE")
        humans = [str(m.content) for m in messages if isinstance(m, HumanMessage)]
        self.seen.append(humans)
        return AIMessage(
            f"re: {humans[-1]}", response_metadata={"finish_reason": "stop"}
        )


@pytest.fixture
def model():
    recording = RecordingModel()
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=recording))
            except (AttributeError, ModuleNotFoundError):
                continue
        yield recording


def _agent(**overrides) -> Agent:
    settings = {
        "openai_api_key": "test-key",
        "max_iterations": 1,
        "langfuse_enabled_flag": False,
        "checkpointer": "memory",
        **overrides,
    }
    config = AgentConfig(_env_file=None, **settings)
    return Agent(config=config, tools=[])


def _stored_threads(agent: Agent) -> set[str]:
    """Every thread the checkpointer still holds anything for."""
    checkpointer = agent._graph.checkpointer
    return {
        item.config["configurable"]["thread_id"] for item in checkpointer.list(None)
    }


def _texts(messages) -> list[str]:
    return [str(message.content) for message in messages]


class TestRunsWithoutAThread:
    def test_a_second_caller_does_not_see_the_first_callers_question(self, model):
        agent = _agent()

        agent.run("first caller's secret")
        agent.run("second caller's question")

        assert model.seen[1] == ["second caller's question"]

    def test_nothing_is_left_in_the_checkpointer(self, model):
        """Otherwise every stateless request grows the store forever."""
        agent = _agent()

        agent.run("one")
        agent.run("two")

        assert _stored_threads(agent) == set()

    def test_the_stream_is_isolated_and_leaves_nothing_behind_too(self, model):
        agent = _agent()

        "".join(agent.stream("first caller's secret"))
        "".join(agent.stream("second caller's question"))

        assert model.seen[1] == ["second caller's question"]
        assert _stored_threads(agent) == set()

    def test_a_failed_run_leaves_nothing_behind_either(self, model):
        agent = _agent()
        model.invoke = MagicMock(side_effect=RuntimeError("provider down"))

        with pytest.raises(RuntimeError, match="provider down"):
            agent.run("one")

        assert _stored_threads(agent) == set()

    def test_concurrent_callers_stay_apart(self, model):
        """What the API does once runs leave the event loop (backlog B-06)."""
        agent = _agent()
        questions = [f"question {index}" for index in range(8)]

        with ThreadPoolExecutor(max_workers=8) as pool:
            answers = list(pool.map(agent.run, questions))

        assert answers == [f"re: {question}" for question in questions]
        assert sorted(model.seen) == sorted([question] for question in questions)

    def test_it_does_not_disturb_a_named_thread(self, model):
        agent = _agent()
        agent.run("My name is Ada.", thread_id="t-1")

        agent.run("unrelated")

        assert _texts(agent.history("t-1")) == [
            "My name is Ada.",
            "re: My name is Ada.",
        ]
        assert _stored_threads(agent) == {"t-1"}


class TestRunsOnAThread:
    def test_each_turn_is_stored_once(self, model):
        agent = _agent()

        agent.run("a", thread_id="t")
        agent.run("b", thread_id="t")

        assert _texts(agent.history("t")) == ["a", "re: a", "b", "re: b"]

    def test_the_second_turn_sees_the_first_exactly_once(self, model):
        agent = _agent()

        agent.run("My name is Ada.", thread_id="t")
        agent.run("What is my name?", thread_id="t")

        assert model.seen[1] == ["My name is Ada.", "What is my name?"]

    def test_threads_do_not_bleed_into_each_other(self, model):
        agent = _agent()

        agent.run("thread one", thread_id="t-1")
        agent.run("thread two", thread_id="t-2")

        assert model.seen[1] == ["thread two"]
        assert _texts(agent.history("t-1")) == ["thread one", "re: thread one"]

    def test_a_fork_inherits_the_prefix_once_and_then_diverges(self, model):
        agent = _agent()
        agent.run("shared", thread_id="t")

        forked = agent.fork("t")
        agent.run("only on the fork", thread_id=forked)

        assert _texts(agent.history("t")) == ["shared", "re: shared"]
        assert _texts(agent.history(forked)) == [
            "shared",
            "re: shared",
            "only on the fork",
            "re: only on the fork",
        ]


class OverlappingModel(RecordingModel):
    """Holds each answer until a second run is inside the model too.

    Two runs that are allowed to overlap meet at the barrier and proceed
    together, so the overlap is certain and not a matter of timing. Runs that
    are serialised never meet: the first waits out the timeout alone.
    """

    def __init__(self) -> None:
        super().__init__()
        self.overlapped = False
        self._barrier = threading.Barrier(2, timeout=0.5)

    def invoke(self, messages, *args, **kwargs) -> AIMessage:
        first = messages[0]
        is_reflection = (
            isinstance(first, SystemMessage)
            and first.content == REFLECTION_SYSTEM_PROMPT
        )
        if not is_reflection:
            try:
                self._barrier.wait()
                self.overlapped = True
            except threading.BrokenBarrierError:
                pass
        return super().invoke(messages, *args, **kwargs)


@pytest.fixture
def overlapping_model():
    recording = OverlappingModel()
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=recording))
            except (AttributeError, ModuleNotFoundError):
                continue
        yield recording


class TestConcurrentRunsOnOneThread:
    """Two requests for one conversation at once, as the API's worker pool
    allows. Unserialised, both start from the same checkpoint and one turn is
    lost from the thread."""

    def test_both_turns_are_kept(self, overlapping_model):
        agent = _agent()

        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(
                pool.map(lambda q: str(agent.run(q, thread_id="t")), ["a", "b"])
            )

        assert answers == ["re: a", "re: b"]
        assert not overlapping_model.overlapped
        assert sorted(_texts(agent.history("t"))) == ["a", "b", "re: a", "re: b"]

    def test_the_later_turn_sees_the_earlier_one(self, overlapping_model):
        agent = _agent()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda q: agent.run(q, thread_id="t"), ["a", "b"]))

        assert sorted(len(seen) for seen in overlapping_model.seen) == [1, 2]

    def test_different_threads_still_run_together(self, overlapping_model):
        agent = _agent()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda t: agent.run("a", thread_id=t), ["t-1", "t-2"]))

        assert overlapping_model.overlapped

    def test_no_lock_is_kept_for_an_idle_thread(self, model):
        agent = _agent()

        agent.run("a", thread_id="t")

        assert agent._service._thread_locks == {}


class TestWithoutACheckpointer:
    def test_a_thread_id_is_accepted_and_the_run_is_stateless(self, model):
        """``CHECKPOINTER=none`` must keep working, thread or no thread."""
        agent = _agent(checkpointer="none")

        agent.run("first", thread_id="t")
        agent.run("second", thread_id="t")

        assert model.seen[1] == ["second"]
        assert agent.history("t") == []


class TestSqliteCheckpointer:
    """``CHECKPOINTER=sqlite`` used to fail at construction (backlog B-05)."""

    def test_a_conversation_survives_a_new_agent_over_the_same_file(
        self, model, tmp_path
    ):
        path = str(tmp_path / "state" / "checkpoints.sqlite")

        first = _agent(checkpointer="sqlite", checkpointer_path=path)
        first.run("My name is Ada.", thread_id="t")
        first.run("And I live in Turin.", thread_id="t")

        second = _agent(checkpointer="sqlite", checkpointer_path=path)
        second.run("What is my name?", thread_id="t")

        assert model.seen[-1] == [
            "My name is Ada.",
            "And I live in Turin.",
            "What is my name?",
        ]
        assert len(second.history("t")) == 6

    def test_runs_without_a_thread_leave_the_file_empty(self, model, tmp_path):
        agent = _agent(
            checkpointer="sqlite", checkpointer_path=str(tmp_path / "c.sqlite")
        )

        agent.run("one")
        agent.run("two")

        assert model.seen[1] == ["two"]
        assert _stored_threads(agent) == set()

    def test_it_is_usable_from_threads_other_than_the_one_that_built_it(
        self, model, tmp_path
    ):
        """The API builds the agent at startup and runs it on worker threads."""
        agent = _agent(
            checkpointer="sqlite", checkpointer_path=str(tmp_path / "c.sqlite")
        )

        def turn(index: int) -> str:
            return str(agent.run(f"question {index}", thread_id=f"t-{index}"))

        with ThreadPoolExecutor(max_workers=4) as pool:
            answers = list(pool.map(turn, range(8)))

        assert answers == [f"re: question {index}" for index in range(8)]
        assert _stored_threads(agent) == {f"t-{index}" for index in range(8)}
