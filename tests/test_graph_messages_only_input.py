"""The graph must run from a ``messages``-only input.

LangGraph Studio's input form, and any raw ``graph.invoke``, send just the
messages; ``AgentService`` seeds the counters, but nothing else does. Before
this guard, ``llm_call`` read ``state["iteration"]`` directly and the first
Studio run of the template died with ``KeyError: 'iteration'`` — found while
restoring the Studio workflow (ADR-0010), invisible to every service-level
test because the service always seeds the field.

Written against the graph ``build_graph`` actually compiles, so it holds
whatever shape that graph has.
"""

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.prompts.defaults import REFLECTION_SYSTEM_PROMPT
from agent_starter_demo.infrastructure.graph.builder import build_graph

_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


def _model() -> MagicMock:
    """Answers once; says DONE when the reflection critic asks."""

    def reply(messages, *args, **kwargs):
        first = messages[0]
        if (
            isinstance(first, SystemMessage)
            and first.content == REFLECTION_SYSTEM_PROMPT
        ):
            return AIMessage("DONE")
        return AIMessage("Paris.", response_metadata={"finish_reason": "stop"})

    model = MagicMock()
    model.bind_tools.return_value = model
    model.invoke.side_effect = reply
    return model


def _build():
    model = _model()
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=model))
            except AttributeError:
                continue
        return build_graph(AgentConfig(_env_file=None, openai_api_key="test-key"), [])


def test_a_messages_only_input_runs_to_an_answer():
    graph = _build()

    result = graph.invoke({"messages": [HumanMessage(content="Capital of France?")]})

    assert result["messages"][-1].content == "Paris."
    assert not result.get("escalated", False)


def test_the_iteration_counter_starts_from_zero_when_absent():
    """A shape that counts iterations counts the first call as 1, not KeyError."""
    graph = _build()

    result = graph.invoke({"messages": [HumanMessage(content="Capital of France?")]})

    if "iteration" in result:  # a single-call shape keeps no counter
        assert result["iteration"] >= 1


def test_a_second_messages_only_turn_starts_from_a_fresh_run_state():
    """Studio's server checkpoints each thread and sends only ``messages``.

    ``begin_run`` once reset only the safety-valve counters, so turn two
    inherited turn one's iteration count (and its verdict and escalation) and,
    after a few turns, skipped reflection entirely.
    """
    from langgraph.checkpoint.memory import InMemorySaver

    model = _model()
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=model))
            except AttributeError:
                continue
        graph = build_graph(
            AgentConfig(_env_file=None, openai_api_key="test-key"),
            [],
            checkpointer=InMemorySaver(),
        )
    config = {"configurable": {"thread_id": "studio-thread"}}

    first = graph.invoke({"messages": [HumanMessage(content="one")]}, config)
    second = graph.invoke({"messages": [HumanMessage(content="two")]}, config)

    if "iteration" in first:  # a single-call shape keeps no counter
        assert second["iteration"] == first["iteration"]
    assert not second.get("escalated", False)
