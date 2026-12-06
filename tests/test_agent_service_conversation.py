"""Conversation, resume, and fork on the agent use case.

Everything runs against a fake graph and a fake store, so the multi-turn
behaviour is exercised with LangGraph absent from the process.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.application.ports import ConversationStore


class FakeGraph:
    """Echoes back the state it was given, plus a canned answer."""

    def __init__(self) -> None:
        self.seen_states: list[dict[str, Any]] = []

    def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
        self.seen_states.append(input)
        return {
            "messages": [*input["messages"], AIMessage(content="the answer")],
        }

    def stream(self, input: dict[str, Any], config: Any = None):
        yield {"llm_call": {"messages": [AIMessage(content="the answer")]}}


class NullTracer:
    def build_callbacks(self) -> list[Any]:
        return []

    def build_run_config(self, **_: Any) -> dict[str, Any] | None:
        return None


class InMemoryConversationStore:
    """Threads in a dict; fork copies the prefix into a new thread."""

    def __init__(self) -> None:
        self.threads: dict[str, list[Any]] = {}
        self._forks = 0

    def load(self, thread_id: str) -> list[Any]:
        return list(self.threads.get(thread_id, []))

    def append(self, thread_id: str, messages) -> None:
        self.threads.setdefault(thread_id, []).extend(messages)

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        self._forks += 1
        new_id = f"{thread_id}-fork-{self._forks}"
        source = self.threads.get(thread_id, [])
        cut = len(source) if checkpoint_id is None else int(checkpoint_id)
        self.threads[new_id] = list(source[:cut])
        return new_id

    def checkpoints(self, thread_id: str) -> list[str]:
        return [str(i) for i in range(len(self.threads.get(thread_id, [])))]


def _service(store: InMemoryConversationStore | None = None) -> AgentService:
    return AgentService(
        FakeGraph(),
        tracer=NullTracer(),
        agent_name="test",
        max_iterations=3,
        session_id="s-1",
        conversation=store,
    )


def test_the_fake_store_satisfies_the_port():
    assert isinstance(InMemoryConversationStore(), ConversationStore)


def test_without_a_thread_the_run_is_stateless_as_before():
    """The pre-existing behaviour has to survive the addition."""
    service = _service(InMemoryConversationStore())

    assert service.run("first") == "the answer"
    assert service.run("second") == "the answer"


def test_a_second_turn_on_a_thread_sees_the_first():
    store = InMemoryConversationStore()
    graph = FakeGraph()
    service = AgentService(
        graph,
        tracer=NullTracer(),
        agent_name="test",
        max_iterations=3,
        session_id="s-1",
        conversation=store,
    )

    service.run("My name is Ada.", thread_id="t-1")
    service.run("What is my name?", thread_id="t-1")

    second_turn = graph.seen_states[1]["messages"]
    assert any(
        isinstance(m, HumanMessage) and "Ada" in str(m.content) for m in second_turn
    )


def test_the_exchange_is_appended_to_the_thread():
    store = InMemoryConversationStore()

    _service(store).run("hello", thread_id="t-1")

    assert len(store.threads["t-1"]) == 2
    assert isinstance(store.threads["t-1"][0], HumanMessage)
    assert isinstance(store.threads["t-1"][1], AIMessage)


def test_threads_do_not_bleed_into_each_other():
    store = InMemoryConversationStore()
    service = _service(store)

    service.run("thread one", thread_id="t-1")
    service.run("thread two", thread_id="t-2")

    assert len(store.threads["t-1"]) == 2
    assert len(store.threads["t-2"]) == 2


def test_forking_branches_without_disturbing_the_original():
    store = InMemoryConversationStore()
    service = _service(store)
    service.run("shared prefix", thread_id="t-1")

    forked = service.fork("t-1")
    service.run("only on the fork", thread_id=forked)

    assert len(store.threads["t-1"]) == 2
    assert len(store.threads[forked]) == 4


def test_forking_from_a_checkpoint_truncates_the_prefix():
    store = InMemoryConversationStore()
    service = _service(store)
    service.run("first", thread_id="t-1")
    service.run("second", thread_id="t-1")

    forked = service.fork("t-1", checkpoint_id="2")

    assert len(store.threads[forked]) == 2


def test_forking_without_a_store_fails_loudly():
    with pytest.raises(RuntimeError, match="needs a ConversationStore"):
        _service().fork("t-1")


def test_history_is_empty_rather_than_failing_without_a_store():
    assert _service().history("t-1") == []


def test_history_returns_the_thread():
    store = InMemoryConversationStore()
    service = _service(store)
    service.run("hello", thread_id="t-1")

    assert len(service.history("t-1")) == 2


class SelfPersistingStore(InMemoryConversationStore):
    """A store over a graph that checkpoints its own runs, and says so."""

    persists_runs = True

    def __init__(self) -> None:
        super().__init__()
        self.discarded: list[str] = []

    def discard(self, thread_id: str) -> None:
        self.discarded.append(thread_id)


def test_a_self_persisting_graph_is_not_handed_its_own_history_back():
    """The checkpointer already holds it; prepending it is redundant."""
    store = SelfPersistingStore()
    store.threads["t-1"] = [HumanMessage(content="earlier")]
    graph = FakeGraph()
    service = AgentService(
        graph,
        tracer=NullTracer(),
        agent_name="test",
        max_iterations=3,
        session_id="s-1",
        conversation=store,
    )

    service.run("now", thread_id="t-1")

    assert [m.content for m in graph.seen_states[0]["messages"]] == ["now"]


def test_a_self_persisting_graph_is_not_appended_to_a_second_time():
    """Appending what the checkpointer stored is how turns doubled (B-02)."""
    store = SelfPersistingStore()

    _service(store).run("hello", thread_id="t-1")

    assert "t-1" not in store.threads


def test_the_private_thread_of_a_threadless_run_is_discarded():
    store = SelfPersistingStore()

    _service(store).run("hello")

    assert len(store.discarded) == 1
    assert store.discarded[0].startswith("run-")


def test_a_named_thread_is_never_discarded():
    store = SelfPersistingStore()

    _service(store).run("hello", thread_id="t-1")

    assert store.discarded == []


def test_an_abandoned_stream_still_discards_its_private_thread():
    store = SelfPersistingStore()
    stream = _service(store).stream("hello")

    next(stream)
    stream.close()

    assert len(store.discarded) == 1


def test_a_store_without_discard_is_tolerated():
    """A derived project's store predates the optional member."""
    assert _service(InMemoryConversationStore()).run("hello") == "the answer"


def test_a_failing_discard_does_not_fail_the_run(caplog):
    """Housekeeping must not cost the caller an answer they already have."""

    class BrokenDiscard(SelfPersistingStore):
        def discard(self, thread_id: str) -> None:
            raise OSError("disk full")

    assert _service(BrokenDiscard()).run("hello") == "the answer"
    assert "Could not discard the private thread" in caplog.text
