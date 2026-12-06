"""The minimal-agent example is real code, so it is tested like real code.

An example that does not run is worse than no example. These tests also double
as the proof of the claim the example makes: that a differently-shaped agent
composes on this base without touching the base.
"""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage

# `examples/` is on sys.path via tests/conftest.py.
from minimal_agent import build_minimal_graph, build_minimal_service

from agent_starter_demo.application.ports import GraphRunner
from agent_starter_demo.config import AgentConfig


def _fake_llm(content: str = "Paris.", stop_reason: str = "end_turn") -> MagicMock:
    response = AIMessage(content=content)
    response.response_metadata = {"stop_reason": stop_reason}
    llm = MagicMock()
    llm.invoke.return_value = response
    return llm


def test_the_minimal_graph_satisfies_the_same_port_as_the_full_one():
    """That structural conformance is what lets AgentService take either."""
    with patch("minimal_agent.build_llm", return_value=_fake_llm()):
        assert isinstance(build_minimal_graph(AgentConfig(_env_file=None)), GraphRunner)


def test_one_call_produces_one_answer():
    llm = _fake_llm("Paris.")

    with patch("minimal_agent.build_llm", return_value=llm):
        service = build_minimal_service(AgentConfig(_env_file=None))
        answer = service.run("What is the capital of France?")

    assert answer == "Paris."
    assert llm.invoke.call_count == 1


def test_the_system_prompt_leads_the_conversation():
    llm = _fake_llm()

    with patch("minimal_agent.build_llm", return_value=llm):
        build_minimal_service(AgentConfig(_env_file=None)).run("hello")

    sent = llm.invoke.call_args.args[0]
    assert "concise assistant" in str(sent[0].content)


def test_a_truncated_answer_is_marked_escalated():
    """Even at this size, a cut-off response must not pass as complete."""
    llm = _fake_llm("Paris is the ca", stop_reason="max_tokens")

    with patch("minimal_agent.build_llm", return_value=llm):
        graph = build_minimal_graph(AgentConfig(_env_file=None))
        result = graph.invoke(
            {
                "messages": [],
                "iteration": 0,
                "max_iterations": 1,
                "reflection_notes": "",
                "stop_reason": "",
                "escalated": False,
            }
        )

    assert result["escalated"] is True
    assert result["stop_reason"] == "max_tokens"


def test_a_complete_answer_is_not_escalated():
    llm = _fake_llm("Paris.")

    with patch("minimal_agent.build_llm", return_value=llm):
        graph = build_minimal_graph(AgentConfig(_env_file=None))
        result = graph.invoke(
            {
                "messages": [],
                "iteration": 0,
                "max_iterations": 1,
                "reflection_notes": "",
                "stop_reason": "",
                "escalated": False,
            }
        )

    assert result["escalated"] is False


def test_the_example_reuses_the_base_rather_than_forking_it():
    """The claim in the module docstring, checked rather than asserted in prose.

    Reads the imports rather than the raw text: the docstring names the packages
    it deliberately avoids, and a substring search would trip over its own
    explanation.
    """
    source = (
        Path(__file__).resolve().parents[1] / "examples" / "minimal_agent.py"
    ).read_text()
    tree = ast.parse(source)
    imported = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }

    # It leans on the shared pieces...
    assert "agent_starter_demo.application.agent_service" in imported
    assert "agent_starter_demo.infrastructure.model.llm" in imported
    # ...and pulls in none of the optional capability packages.
    optional_prefixes = (
        "agent_starter_demo.domain.policy",
        "agent_starter_demo.domain.evidence",
        "agent_starter_demo.domain.extraction",
        "agent_starter_demo.domain.review",
        "agent_starter_demo.domain.batch",
        "agent_starter_demo.application.coordinator_service",
    )
    reached = [
        module
        for module in imported
        for prefix in optional_prefixes
        if module.startswith(prefix)
    ]
    assert not reached, f"The minimal example should not need: {reached}"
