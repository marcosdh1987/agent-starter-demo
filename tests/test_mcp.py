"""Tests for MCP tool loading, allow-listing, and failure handling.

MCP is the one tool path that had no tests at all, which is also the path most
likely to fail in production: it is a network dependency configured by an
environment variable and loaded during startup.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.tools.mcp import (
    build_mcp_tools,
    filter_mcp_tools,
)


class FakeTool:
    """The only thing the loader needs from a tool is its name."""

    def __init__(self, name: str) -> None:
        self.name = name


# ----------------------------------------------------------------------
# The allow-list
# ----------------------------------------------------------------------


def test_an_empty_allowlist_keeps_every_tool():
    """An unset allow-list is not an empty one."""
    tools = [FakeTool("a"), FakeTool("b")]

    assert filter_mcp_tools(tools, frozenset()) == tools


def test_an_allowlist_keeps_only_what_it_names():
    tools = [FakeTool("keep"), FakeTool("drop")]

    kept = filter_mcp_tools(tools, frozenset({"keep"}))

    assert [tool.name for tool in kept] == ["keep"]


def test_an_allowlisted_name_that_matches_nothing_warns_but_does_not_raise(caplog):
    """A typo must not take startup down; the servers decide what they expose."""
    with caplog.at_level("WARNING"):
        kept = filter_mcp_tools([FakeTool("real")], frozenset({"real", "typo"}))

    assert [tool.name for tool in kept] == ["real"]
    assert "typo" in caplog.text


def test_the_allowlist_is_parsed_from_a_comma_separated_setting():
    config = AgentConfig(mcp_tool_allowlist_raw=" search ,, fetch ")

    assert config.mcp_tool_allowlist == frozenset({"search", "fetch"})


def test_an_unset_allowlist_setting_is_empty():
    assert AgentConfig().mcp_tool_allowlist == frozenset()


# ----------------------------------------------------------------------
# build_mcp_tools
# ----------------------------------------------------------------------


def _config(**overrides: Any) -> AgentConfig:
    defaults: dict[str, Any] = {
        "mcp_tools_enabled_flag": True,
        "mcp_server_config_json": '{"local": {"command": "echo"}}',
    }
    return AgentConfig(**{**defaults, **overrides})


def test_no_server_configuration_means_no_tools():
    """Absent configuration is not an error; it is simply no MCP."""
    config = AgentConfig(mcp_tools_enabled_flag=True, mcp_server_config_json="{}")

    assert asyncio.run(build_mcp_tools(config)) == []


def _patched_client(tools: list[Any], *, delay: float = 0.0) -> MagicMock:
    async def get_tools() -> list[Any]:
        if delay:
            await asyncio.sleep(delay)
        return tools

    client = MagicMock()
    client.get_tools = get_tools
    return client


def test_discovered_tools_are_returned():
    tools = [FakeTool("search"), FakeTool("fetch")]

    with patch.dict(
        "sys.modules",
        {"langchain_mcp_adapters.client": MagicMock()},
    ) as modules:
        modules["langchain_mcp_adapters.client"].MultiServerMCPClient = (
            lambda _config: _patched_client(tools)
        )
        loaded = asyncio.run(build_mcp_tools(_config()))

    assert [tool.name for tool in loaded] == ["search", "fetch"]


def test_the_allowlist_is_applied_to_discovered_tools():
    tools = [FakeTool("search"), FakeTool("dangerous")]

    with patch.dict(
        "sys.modules",
        {"langchain_mcp_adapters.client": MagicMock()},
    ) as modules:
        modules["langchain_mcp_adapters.client"].MultiServerMCPClient = (
            lambda _config: _patched_client(tools)
        )
        loaded = asyncio.run(build_mcp_tools(_config(mcp_tool_allowlist_raw="search")))

    assert [tool.name for tool in loaded] == ["search"]


def test_a_hanging_server_times_out_instead_of_blocking_startup():
    """An unreachable server must degrade, not hang the process."""
    with patch.dict(
        "sys.modules",
        {"langchain_mcp_adapters.client": MagicMock()},
    ) as modules:
        modules["langchain_mcp_adapters.client"].MultiServerMCPClient = (
            lambda _config: _patched_client([], delay=1.0)
        )
        with pytest.raises(TimeoutError):
            asyncio.run(build_mcp_tools(_config(mcp_load_timeout_seconds=0.01)))


# ----------------------------------------------------------------------
# The CLI's failure handling -- it used to ignore MCP_FAIL_FAST entirely
# ----------------------------------------------------------------------


def test_the_cli_falls_back_to_local_tools_when_mcp_fails():
    from agent_starter_demo.interface.cli.main import load_tools

    config = _config(mcp_fail_fast=False)
    local = [FakeTool("wikipedia")]

    with patch(
        "agent_starter_demo.interface.cli.main.bootstrap_tools_sync",
        side_effect=[RuntimeError("server down"), local],
    ):
        assert load_tools(config) == local


def test_the_cli_honours_fail_fast():
    from agent_starter_demo.interface.cli.main import load_tools

    config = _config(mcp_fail_fast=True)

    with (
        patch(
            "agent_starter_demo.interface.cli.main.bootstrap_tools_sync",
            side_effect=RuntimeError("server down"),
        ),
        pytest.raises(RuntimeError, match="server down"),
    ):
        load_tools(config)


# ----------------------------------------------------------------------
# The CLI's escalation warning -- the user-visible half of the change
# ----------------------------------------------------------------------


def test_the_cli_warns_when_the_answer_is_incomplete(capsys):
    from agent_starter_demo.application.agent_service import AgentRunResult
    from agent_starter_demo.interface.cli.main import _warn_if_escalated

    _warn_if_escalated(
        AgentRunResult("Half an ans", escalated=True, stop_reason="max_tokens")
    )

    stderr = capsys.readouterr().err
    assert "max_tokens" in stderr
    assert "Incomplete" in stderr


def test_the_cli_says_nothing_about_a_complete_answer(capsys):
    from agent_starter_demo.application.agent_service import AgentRunResult
    from agent_starter_demo.interface.cli.main import _warn_if_escalated

    _warn_if_escalated(AgentRunResult("Done."))

    assert capsys.readouterr().err == ""


def test_the_cli_tolerates_a_plain_string(capsys):
    """An injected fake service may return a bare str; that is not an error."""
    from agent_starter_demo.interface.cli.main import _warn_if_escalated

    _warn_if_escalated("Done.")

    assert capsys.readouterr().err == ""
