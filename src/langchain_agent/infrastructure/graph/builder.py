"""Graph builder: assembles the LangGraph StateGraph.

Call :func:`build_graph` to get a compiled, ready-to-invoke graph.

Example
-------
::

    from langchain_agent.config import AgentConfig
    from langchain_agent.infrastructure.graph.builder import build_graph
    from langchain_core.messages import HumanMessage

    config = AgentConfig()
    graph = build_graph(config)

    result = graph.invoke(
        {
            "messages": [HumanMessage(content="What is the capital of France?")],
            "iteration": 0,
            "max_iterations": config.max_iterations,
            "reflection_notes": "",
        }
    )
    print(result["messages"][-1].content)
"""

import logging
from typing import TYPE_CHECKING, Any

from langgraph.graph import END, START, StateGraph

from langchain_agent.config import AgentConfig
from langchain_agent.infrastructure.graph.nodes import _build_nodes
from langchain_agent.infrastructure.graph.state import AgentState

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from langchain_agent.domain.policy.preconditions import PolicyEngine
    from langchain_agent.domain.tools.choice import ToolChoice
    from langchain_agent.infrastructure.graph.hooks import FactExtractor


def build_graph(
    config: AgentConfig | None = None,
    tools: list | None = None,
    checkpointer: Any = None,
    *,
    policy: "PolicyEngine | None" = None,
    facts_from_state: "FactExtractor | None" = None,
    tool_choice: "ToolChoice | None" = None,
):
    """Build and compile the agent StateGraph.

    Parameters
    ----------
    config:
        Agent configuration.  A default :class:`~langchain_agent.config.AgentConfig`
        is used when *None* is passed.
    tools:
        Optional list of LangChain tools to bind to the agent.  Falls back
        to the runtime tools resolver.
    checkpointer:
        Optional LangGraph checkpointer.  Without one the graph keeps no state
        between invocations, so ``thread_id`` identifies traces but not
        history.  Build one with
        :func:`~langchain_agent.infrastructure.graph.checkpointing.build_checkpointer`.
        Defaults to ``None`` so every existing caller keeps working unchanged;
        the Studio entrypoint (``graph/studio.py``) relies on it, because the
        LangGraph Agent Server supplies its own persistence.
    policy:
        Optional :class:`~langchain_agent.domain.policy.preconditions.PolicyEngine`.
        With one, a tool call the policy denies is never executed and the model
        receives a structured refusal instead. Without one the tool node runs
        unguarded, which is the behaviour every existing caller had.
    facts_from_state:
        How established facts are read from state when a policy is wired.
        Defaults to
        :func:`~langchain_agent.infrastructure.graph.hooks.envelope_facts`.
    tool_choice:
        Optional :class:`~langchain_agent.domain.tools.choice.ToolChoice`
        controlling whether the model may answer without calling a tool.

    Returns
    -------
    CompiledStateGraph
        A compiled LangGraph graph ready for ``.invoke()`` or ``.stream()``.
    """
    if config is None:
        config = AgentConfig()

    (
        begin_run,
        llm_call,
        execute_tools,
        reflect,
        escalate,
        route_after_llm,
        route_after_reflect,
    ) = _build_nodes(
        config,
        tools,
        policy=policy,
        facts_from_state=facts_from_state,
        tool_choice=tool_choice,
    )

    graph = StateGraph(AgentState)

    # ------------------------------------------------------------------
    # Register nodes
    # ------------------------------------------------------------------
    graph.add_node("begin_run", begin_run)
    graph.add_node("llm_call", llm_call)
    graph.add_node("tools", execute_tools)
    graph.add_node("reflect", reflect)
    graph.add_node("escalate", escalate)

    # ------------------------------------------------------------------
    # Wire edges
    # ------------------------------------------------------------------
    # Every run starts by zeroing the safety-valve counters. They bound a run,
    # and the state they live in is checkpointed per thread, so without this a
    # second turn inherits the first turn's budget and eventually escalates a
    # question that did nothing wrong.
    graph.add_edge(START, "begin_run")
    graph.add_edge("begin_run", "llm_call")

    # "llm_call" is a target as well as the source: a `pause_turn` resumes the
    # model rather than handing an unfinished turn to the critic.
    graph.add_conditional_edges(
        "llm_call",
        route_after_llm,
        {
            "tools": "tools",
            "reflect": "reflect",
            "escalate": "escalate",
            "llm_call": "llm_call",
        },
    )

    graph.add_edge("tools", "llm_call")

    # A truncated or refused turn is terminal: there is no usable answer to
    # improve, so it must not loop back for another attempt.
    graph.add_edge("escalate", END)

    graph.add_conditional_edges(
        "reflect",
        route_after_reflect,
        {"llm_call": "llm_call", END: END},
    )

    compiled = graph.compile(checkpointer=checkpointer)
    logger.debug("Graph compiled (checkpointer=%s).", type(checkpointer).__name__)
    return compiled
