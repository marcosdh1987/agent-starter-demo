"""A different agent, built on the same base.

The template ships one agent: a reflection loop with tools, escalation and
memory. This is a second one that shares none of that shape — no reflection, no
critic, no tool loop. One model call, one answer.

The point is what it *reuses*. It takes the config, the provider-agnostic model
factory, the tracer, and the stop-reason policy exactly as they are, and it
supplies its own graph. Nothing from ``domain/policy``, ``domain/evidence``,
``domain/extraction``, ``application/coordinator_service`` or the rest is
imported, because this agent does not need them.

That is the test of whether the base is reusable: can you build something with a
different shape without deleting anything? Copy this file, change the graph, keep
the rest.

Run it::

    uv run python examples/minimal_agent.py "What is the Eiffel Tower?"
"""

from __future__ import annotations

import sys
from typing import Any

from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from langchain_agent.application.agent_service import AgentService
from langchain_agent.config import AgentConfig
from langchain_agent.domain.orchestration.loop import (
    LoopAction,
    next_action,
    normalize_stop_reason,
)
from langchain_agent.infrastructure.graph.nodes import read_stop_reason
from langchain_agent.infrastructure.model.llm import build_llm
from langchain_agent.infrastructure.observability import LangfuseTracer

SYSTEM_PROMPT = "You are a concise assistant. Answer directly, without preamble."


class MinimalState(TypedDict):
    """This agent's state. Deliberately not the template's ``AgentState``.

    A graph's state is part of its shape, so a different agent gets a different
    one. ``AgentService`` never reads these keys -- it seeds them and pulls the
    answer out of ``messages`` -- which is why the two can differ at all.
    """

    messages: list[Any]
    iteration: int
    max_iterations: int
    reflection_notes: str
    stop_reason: str
    escalated: bool


def build_minimal_graph(config: AgentConfig | None = None) -> Any:
    """Build a one-shot graph: ask the model, return the answer.

    Escalation is kept even at this size, because it is the cheap half of the
    stop-reason lesson: a response truncated at ``max_tokens`` must not be
    returned as though it were complete.
    """
    settings = config or AgentConfig()
    llm = build_llm(settings)

    def answer(state: MinimalState) -> dict[str, Any]:
        response = llm.invoke(
            [SystemMessage(content=SYSTEM_PROMPT), *state["messages"]]
        )
        stop_reason = normalize_stop_reason(read_stop_reason(response))
        return {
            "messages": [response],
            "iteration": state["iteration"] + 1,
            "stop_reason": stop_reason.value,
            "escalated": next_action(stop_reason) is LoopAction.ESCALATE,
        }

    graph = StateGraph(MinimalState)
    graph.add_node("answer", answer)
    graph.add_edge(START, "answer")
    graph.add_edge("answer", END)
    return graph.compile()


def build_minimal_service(config: AgentConfig | None = None) -> AgentService:
    """Wire the graph into the same use case the full agent uses.

    ``AgentService`` is framework-free and takes anything satisfying
    ``GraphRunner``, so a compiled graph of any shape drops straight in.
    """
    settings = config or AgentConfig()
    return AgentService(
        build_minimal_graph(settings),
        tracer=LangfuseTracer(settings),
        agent_name="minimal-agent",
        max_iterations=1,
        session_id="minimal",
    )


def main() -> None:
    """Answer the question given on the command line."""
    question = " ".join(sys.argv[1:]) or "What is the Eiffel Tower?"
    print(build_minimal_service().run(question))


if __name__ == "__main__":
    main()


__all__ = [
    "MinimalState",
    "build_minimal_graph",
    "build_minimal_service",
]
