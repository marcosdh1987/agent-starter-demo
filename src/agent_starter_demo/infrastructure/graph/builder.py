"""Graph builder: a tool loop, without a critic.

The most common agent shape in practice. The model calls tools until it has what
it needs, then answers — no second model call to judge the first.

Compared with a reflection loop, this has no `reflect` node and so no extra LLM
call per turn. That is a real saving: reflection roughly doubles the model
calls, and it earns that cost on open-ended questions and rarely on anything
else. The building blocks are still here (`domain/reflection.py`, and the
`reflect` node `_build_nodes` returns), unwired, so a critic can be added when
a task needs one.

The `escalate` branch stays. A response truncated at `max_tokens` or a refusal is
not an answer, and it must not be returned as though it were — that holds
regardless of whether a critic is involved.

Topology
--------
::

    START
      │
      ▼
    begin_run   (zeroes the safety-valve counters for this run)
      │
      ▼
    llm_call ──[stop_reason]──┬─ tool_use ──► tools ──► llm_call
                              ├─ pause_turn ──► llm_call
                              ├─ end_turn ──► END
                              └─ max_tokens / refusal / valve ──► escalate ──► END
"""

import logging
from typing import TYPE_CHECKING, Any

from langgraph.graph import END, START, StateGraph

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.graph.nodes import _build_nodes
from agent_starter_demo.infrastructure.graph.state import AgentState

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent_starter_demo.domain.policy.preconditions import PolicyEngine
    from agent_starter_demo.domain.tools.choice import ToolChoice
    from agent_starter_demo.infrastructure.graph.hooks import FactExtractor


def build_graph(
    config: AgentConfig | None = None,
    tools: list | None = None,
    checkpointer: Any = None,
    *,
    policy: "PolicyEngine | None" = None,
    facts_from_state: "FactExtractor | None" = None,
    tool_choice: "ToolChoice | None" = None,
):
    """Build and compile the tool-loop StateGraph.

    Parameters
    ----------
    config:
        Agent configuration. A default :class:`~agent_starter_demo.config.AgentConfig`
        is used when *None* is passed.
    tools:
        Optional list of LangChain tools to bind. Falls back to the runtime
        tools resolver.
    checkpointer:
        Optional LangGraph checkpointer. Without one the graph keeps no state
        between invocations, so ``thread_id`` identifies traces but not history.
    policy:
        Optional :class:`~agent_starter_demo.domain.policy.preconditions.PolicyEngine`.
        With one, a tool call the policy denies is never executed and the model
        receives a structured refusal instead. Without one the tool node runs
        unguarded, which is the behaviour every existing caller had.
    facts_from_state:
        How established facts are read from state when a policy is wired.
        Defaults to
        :func:`~agent_starter_demo.infrastructure.graph.hooks.envelope_facts`.
    tool_choice:
        Optional :class:`~agent_starter_demo.domain.tools.choice.ToolChoice`
        controlling whether the model may answer without calling a tool.

    Returns
    -------
    CompiledStateGraph
        A compiled graph ready for ``.invoke()`` or ``.stream()``.
    """
    if config is None:
        config = AgentConfig()

    # `_build_nodes` also returns `reflect` and `route_after_reflect`; this shape
    # simply does not wire them, which is why no separate node module is needed.
    (
        begin_run,
        llm_call,
        execute_tools,
        _reflect,
        escalate,
        route_after_llm,
        _route_after_reflect,
    ) = _build_nodes(
        config,
        tools,
        policy=policy,
        facts_from_state=facts_from_state,
        tool_choice=tool_choice,
    )

    graph = StateGraph(AgentState)

    graph.add_node("begin_run", begin_run)
    graph.add_node("llm_call", llm_call)
    graph.add_node("tools", execute_tools)
    graph.add_node("escalate", escalate)

    # The safety-valve counters bound a run; the state they live in is
    # checkpointed per thread, so every run starts by zeroing them.
    graph.add_edge(START, "begin_run")
    graph.add_edge("begin_run", "llm_call")

    # `route_after_llm` returns "reflect" for a finished turn. There is no critic
    # here, so a finished turn is the answer: map it straight to END. A
    # `pause_turn` returns "llm_call" and resumes the model.
    graph.add_conditional_edges(
        "llm_call",
        route_after_llm,
        {
            "tools": "tools",
            "reflect": END,
            "escalate": "escalate",
            "llm_call": "llm_call",
        },
    )

    graph.add_edge("tools", "llm_call")
    graph.add_edge("escalate", END)

    compiled = graph.compile(checkpointer=checkpointer)
    logger.debug(
        "Tool-loop graph compiled (checkpointer=%s).", type(checkpointer).__name__
    )
    return compiled
