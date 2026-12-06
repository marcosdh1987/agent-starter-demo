"""Opt-in live checks against a running LM Studio server.

Every other test in this suite is offline: the model factories are exercised
with stub modules, so they pin the kwargs we send and nothing about what the
server does with them. These cover the other half -- that an OpenAI-compatible
local server actually honours the shapes the adapter builds.

They are skipped unless ``LMSTUDIO_LIVE_TESTS`` is set. Gating on
``LMSTUDIO_BASE_URL`` alone would not do: ``make check`` runs the whole suite,
so a developer with LM Studio in their ``.env`` would silently start hitting the
network during the quality gate.

Run with::

    LMSTUDIO_LIVE_TESTS=1 LMSTUDIO_BASE_URL=http://host:1234/v1 \
        LMSTUDIO_MODEL=qwen/qwen3.6-35b-a3b make test-lmstudio
"""

import os

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.tools.choice import ToolChoice
from agent_starter_demo.infrastructure.graph.nodes import _serialize_tool_choice
from agent_starter_demo.infrastructure.model.embeddings import build_embeddings
from agent_starter_demo.infrastructure.model.llm import build_llm

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("LMSTUDIO_LIVE_TESTS"),
        reason="set LMSTUDIO_LIVE_TESTS=1 (and LMSTUDIO_BASE_URL) to run",
    ),
]

# Reasoning models spend hundreds of tokens before emitting anything at all --
# 935 before a tool call, in the run these tests were written against. A small
# ceiling truncates the turn and the assertions fail for the wrong reason.
_MAX_TOKENS = 4000


def _config(**overrides) -> AgentConfig:
    return AgentConfig(
        _env_file=None,
        model_provider="lmstudio",
        model_name=os.environ.get("LMSTUDIO_MODEL", "qwen/qwen3.6-35b-a3b"),
        max_tokens=_MAX_TOKENS,
        **overrides,
    )


def _search_tool():
    from langchain_core.tools import tool

    @tool
    def search_wikipedia(query: str) -> str:
        """Search Wikipedia for a topic."""
        return "stub"

    return search_wikipedia


def test_a_live_chat_turn_reports_a_usable_stop_reason():
    """A truncated turn must be distinguishable from a complete one."""
    response = build_llm(_config()).invoke("Say OK and nothing else.")

    assert response.content is not None
    assert response.response_metadata.get("finish_reason") == "stop"


def test_a_live_embedding_returns_a_non_empty_vector():
    """Proves check_embedding_ctx_length=False is doing its job.

    With the check left on, the client posts token ids and the server answers
    400 "'input' field must be a string or an array of strings".
    """
    config = _config(
        embedding_provider="lmstudio",
        embedding_model=os.environ.get(
            "LMSTUDIO_EMBEDDING_MODEL", "text-embedding-nomic-embed-text-v1.5"
        ),
    )

    vector = build_embeddings(config).embed_query("hola")

    assert len(vector) > 0


def test_a_live_any_tool_choice_actually_produces_a_tool_call():
    """The guarantee ANY makes has to hold on the wire, not only in our types."""
    llm = build_llm(_config())
    serialized = _serialize_tool_choice(ToolChoice.any_tool(), "lmstudio")

    response = llm.bind_tools([_search_tool()], tool_choice=serialized).invoke(
        "Who was Ada Lovelace?"
    )

    assert [call["name"] for call in response.tool_calls] == ["search_wikipedia"]


def test_a_forced_tool_choice_is_refused_before_it_reaches_the_server():
    """Our refusal must fire first; otherwise the caller gets a raw HTTP 400."""
    with pytest.raises(ValueError, match="only auto/required/none"):
        _serialize_tool_choice(ToolChoice.forced("search_wikipedia"), "lmstudio")
