"""Graph builder: one model call, one answer.

No tools, no critic, no loop. Right for anything a single call settles —
classification, extraction, routing, rewriting — where a tool loop is machinery
you pay for and never use.

This blueprint defines its own node rather than reusing `_build_nodes`, because
that factory binds tools and loads a reflection prompt this shape has no use for.
A minimal agent that quietly constructs a tool registry is not minimal.

What it keeps: the config, the provider-agnostic model factory, the stop-reason
policy, and the escalation branch. A truncated or refused response is not an
answer at any size.

Topology
--------
::

    START ──► answer ──[stop_reason]──┬─ end_turn ─────────────► END
                                      └─ max_tokens / refusal ─► escalate ─► END
"""

import logging
from typing import TYPE_CHECKING, Any

from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, StateGraph

from langchain_agent.config import AgentConfig
from langchain_agent.domain.orchestration.loop import (
    LoopAction,
    next_action,
    normalize_stop_reason,
)
from langchain_agent.infrastructure.graph.nodes import read_stop_reason
from langchain_agent.infrastructure.graph.state import AgentState
from langchain_agent.infrastructure.model.llm import build_llm
from langchain_agent.infrastructure.prompts.loader import PromptLoader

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
    """Build and compile the single-call StateGraph.

    Parameters
    ----------
    config:
        Agent configuration. A default :class:`~langchain_agent.config.AgentConfig`
        is used when *None* is passed.
    tools:
        Accepted and ignored. This shape calls no tools; the parameter stays so
        the signature matches every other blueprint and `Agent` needs no
        special-casing.
    checkpointer:
        Optional LangGraph checkpointer, for multi-turn conversations.
    policy, facts_from_state, tool_choice:
        Accepted and ignored, for the same reason as ``tools``: this shape
        makes no tool calls, so there is nothing for a policy to guard and no
        choice to force. The parameters stay so `Agent` needs no
        special-casing per blueprint.

    Returns
    -------
    CompiledStateGraph
        A compiled graph ready for ``.invoke()`` or ``.stream()``.
    """
    if config is None:
        config = AgentConfig()
    if tools:
        logger.debug("The minimal blueprint calls no tools; %d ignored.", len(tools))
    ignored = [
        name
        for name, value in (
            ("policy", policy),
            ("facts_from_state", facts_from_state),
            ("tool_choice", tool_choice),
        )
        if value is not None
    ]
    if ignored:
        logger.debug(
            "The minimal blueprint calls no tools; %s ignored.", ", ".join(ignored)
        )

    llm = build_llm(config)
    system_prompt = PromptLoader(config).get_system_prompt()

    def answer(state: AgentState) -> dict:
        """Call the model once and record why it stopped."""
        response = llm.invoke(
            [SystemMessage(content=system_prompt), *state["messages"]]
        )
        stop_reason = normalize_stop_reason(read_stop_reason(response))
        return {
            "messages": [response],
            # One model call per run, by construction. Counting up from the
            # state would carry the previous turn's count across a
            # checkpointed thread, where this shape has no `begin_run` to
            # reset it.
            "iteration": 1,
            "stop_reason": stop_reason.value,
            "escalated": next_action(stop_reason) is LoopAction.ESCALATE,
        }

    def escalate(state: AgentState) -> dict:
        """Terminal node for a turn that produced no usable answer."""
        stop_reason = state.get("stop_reason", "")
        logger.info("Escalating: the turn ended with stop_reason=%s", stop_reason)
        return {"escalated": True}

    def route_after_answer(state: AgentState) -> str:
        """Send a truncated or refused turn to escalation rather than to the caller."""
        return "escalate" if state.get("escalated") else END

    graph = StateGraph(AgentState)

    graph.add_node("answer", answer)
    graph.add_node("escalate", escalate)

    graph.add_edge(START, "answer")
    graph.add_conditional_edges(
        "answer",
        route_after_answer,
        {"escalate": "escalate", END: END},
    )
    graph.add_edge("escalate", END)

    compiled = graph.compile(checkpointer=checkpointer)
    logger.debug(
        "Minimal graph compiled (checkpointer=%s).", type(checkpointer).__name__
    )
    return compiled
