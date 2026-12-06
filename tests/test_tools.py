"""Unit tests for the Wikipedia tool."""

import json
from unittest.mock import patch

from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
)
from agent_starter_demo.infrastructure.tools.providers import (
    clear_tools_registry,
    get_default_tools,
    resolve_tools,
    set_tools_registry,
)
from agent_starter_demo.infrastructure.tools.wikipedia import (
    WIKIPEDIA_DESCRIPTOR,
    build_wikipedia_tool,
)


def test_build_wikipedia_tool_returns_tool():
    """build_wikipedia_tool creates a usable LangChain tool."""
    tool = build_wikipedia_tool()
    assert hasattr(tool, "invoke")
    assert hasattr(tool, "name")
    assert "wikipedia" in tool.name.lower()


def test_the_model_facing_description_states_when_not_to_use_the_tool():
    """The description is the selection mechanism, not documentation.

    Upstream ships a one-liner; boundaries are what keep a live-status
    question from being routed to an encyclopedia.
    """
    description = build_wikipedia_tool().description

    assert description == WIKIPEDIA_DESCRIPTOR.render()
    assert "Do not use this for:" in description
    assert "Input format:" in description
    assert "current events" in description


def test_the_agents_own_tools_are_named_and_distinct():
    """Whatever `build_local_tools` returns, the model must be able to tell the
    tools apart. Written without naming a tool, so it holds once a derived
    agent replaces Wikipedia with its own."""
    from agent_starter_demo.config import AgentConfig

    names = [tool.name for tool in get_default_tools(AgentConfig(_env_file=None))]

    assert all(names)
    assert len(names) == len(set(names))


def test_wikipedia_tool_invoke_returns_a_structured_envelope():
    """A hit comes back as an OK envelope carrying the content."""
    tool = build_wikipedia_tool()
    mock_result = "Paris is the capital of France."

    with patch(
        "langchain_community.utilities.WikipediaAPIWrapper.run",
        return_value=mock_result,
    ):
        result = tool.invoke("capital of France")

    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.status is ResultStatus.OK
    assert envelope.data == {"content": mock_result}
    assert envelope.to_mcp_payload()["isError"] is False


def test_wikipedia_no_match_is_empty_not_an_error():
    """A search that ran and matched nothing is a success, not an outage."""
    tool = build_wikipedia_tool()

    with patch(
        "langchain_community.utilities.WikipediaAPIWrapper.run",
        return_value="",
    ):
        result = tool.invoke("a query matching nothing")

    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.status is ResultStatus.EMPTY
    assert envelope.is_retryable is False
    assert envelope.to_mcp_payload()["isError"] is False


def test_wikipedia_transport_failure_is_categorised_and_retryable():
    """The category is what lets the caller decide about retrying."""
    tool = build_wikipedia_tool()

    with patch(
        "langchain_community.utilities.WikipediaAPIWrapper.run",
        side_effect=TimeoutError("upstream timed out"),
    ):
        result = tool.invoke("capital of France")

    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.status is ResultStatus.ERROR
    assert envelope.error_category is ErrorCategory.TRANSIENT
    assert envelope.is_retryable is True
    assert envelope.attempted == "capital of France"


def test_wikipedia_malformed_response_is_transient():
    """A JSON decode failure is a transport problem, not a bad query."""
    tool = build_wikipedia_tool()

    with patch(
        "langchain_community.utilities.WikipediaAPIWrapper.run",
        side_effect=json.JSONDecodeError("bad", "doc", 0),
    ):
        result = tool.invoke("capital of France")

    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.error_category is ErrorCategory.TRANSIENT


def test_wikipedia_blank_query_is_a_validation_error_not_a_network_call():
    """Bad input fails the same way every retry; the envelope must say so."""
    tool = build_wikipedia_tool()

    with patch("langchain_community.utilities.WikipediaAPIWrapper.run") as mock_run:
        result = tool.invoke("   ")

    mock_run.assert_not_called()
    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.status is ResultStatus.ERROR
    assert envelope.error_category is ErrorCategory.VALIDATION
    assert envelope.is_retryable is False
    # Recovery guidance rides in the message, per the structured-error pattern.
    assert "non-empty" in envelope.message


def test_wikipedia_permission_failure_is_not_retryable():
    """An auth failure must not be retried as though it were a blip."""
    tool = build_wikipedia_tool()

    with patch(
        "langchain_community.utilities.WikipediaAPIWrapper.run",
        side_effect=PermissionError("forbidden"),
    ):
        result = tool.invoke("capital of France")

    envelope = ToolResultEnvelope.model_validate_json(result)
    assert envelope.error_category is ErrorCategory.PERMISSION
    assert envelope.is_retryable is False


def test_build_wikipedia_tool_custom_params():
    """Custom parameters are forwarded to the API wrapper."""
    tool = build_wikipedia_tool(doc_content_chars_max=500, top_k_results=1)
    assert tool.api_wrapper.top_k_results == 1
    assert tool.api_wrapper.doc_content_chars_max == 500


def test_resolve_tools_uses_registry_when_present():
    """resolve_tools returns registered tools when available."""
    registered = [build_wikipedia_tool(top_k_results=1)]
    clear_tools_registry()
    set_tools_registry(registered)

    try:
        resolved = resolve_tools()
        assert resolved == registered
    finally:
        clear_tools_registry()


def test_resolve_tools_prefers_explicit_argument():
    """resolve_tools prefers explicit tools over registry/defaults."""
    explicit = [build_wikipedia_tool(top_k_results=1)]
    resolved = resolve_tools(explicit)
    assert resolved == explicit


class TestTheLocalToolSeam:
    """`build_local_tools` is the one place an agent's own tools are listed.

    Both agents derived from this template had to work around its absence: one
    built its tools separately in the CLI and in the API, the other rewrote the
    default provider to accept a configuration.
    """

    @staticmethod
    def _marker_tool(config):
        from langchain_core.tools import StructuredTool

        name = "configured" if config is not None else "unconfigured"
        return StructuredTool.from_function(
            func=lambda: name, name=name, description="Says how it was built."
        )

    def test_every_default_path_asks_the_seam(self, monkeypatch):
        import asyncio

        from agent_starter_demo.config import AgentConfig
        from agent_starter_demo.infrastructure.tools import providers

        monkeypatch.setattr(
            providers,
            "build_local_tools",
            lambda config=None: [self._marker_tool(config)],
        )
        providers.clear_tools_registry()
        config = AgentConfig(_env_file=None)

        assert [t.name for t in providers.get_default_tools(config)] == ["configured"]
        assert [t.name for t in providers.resolve_tools(None, config)] == ["configured"]
        started = asyncio.run(providers.build_startup_tools(config))
        assert [t.name for t in started] == ["configured"]

    def test_without_a_configuration_the_seam_is_told_so(self, monkeypatch):
        from agent_starter_demo.infrastructure.tools import providers

        monkeypatch.setattr(
            providers,
            "build_local_tools",
            lambda config=None: [self._marker_tool(config)],
        )
        providers.clear_tools_registry()

        assert [t.name for t in providers.resolve_tools()] == ["unconfigured"]

    def test_explicit_tools_and_an_override_still_win(self, monkeypatch):
        from agent_starter_demo.infrastructure.tools import providers

        monkeypatch.setattr(
            providers,
            "build_local_tools",
            lambda config=None: [self._marker_tool(config)],
        )
        explicit = [self._marker_tool(None)]
        assert providers.resolve_tools(explicit) == explicit

        providers.set_tools_registry([])
        try:
            assert providers.resolve_tools() == []
        finally:
            providers.clear_tools_registry()

    def test_a_graph_built_without_tools_binds_what_the_seam_returns(self, monkeypatch):
        from unittest.mock import MagicMock, patch

        from agent_starter_demo.config import AgentConfig
        from agent_starter_demo.infrastructure.graph import nodes
        from agent_starter_demo.infrastructure.tools import providers

        monkeypatch.setattr(
            providers,
            "build_local_tools",
            lambda config=None: [self._marker_tool(config)],
        )
        providers.clear_tools_registry()
        llm = MagicMock()
        llm.bind_tools.return_value = llm

        with patch.object(nodes, "build_llm", return_value=llm):
            nodes._build_nodes(AgentConfig(_env_file=None, openai_api_key="k"))

        bound = llm.bind_tools.call_args.args[0]
        assert [tool.name for tool in bound] == ["configured"]
