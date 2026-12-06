"""Tests for the shared remote-tool loader in ``infrastructure/tools/dynamic.py``.

The FastAPI server, the CLI and the Studio entrypoint each used to carry a copy
of "load the MCP tools, then the peer agents", and the copies drifted. These
tests pin the one shared loader: what it loads, in what order, how it degrades
when a remote catalogue is down, and that both older entry points now call it
instead of a private copy.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.tools import dynamic
from agent_starter_demo.infrastructure.tools.providers import get_default_tools

MODULE = "agent_starter_demo.infrastructure.tools.dynamic"


class FakeTool:
    """The loader only ever reads a tool's name."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"FakeTool({self.name!r})"


def _config(**overrides: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "_env_file": None,
        "openai_api_key": "test-key",
        "mcp_tools_enabled_flag": False,
        "mcp_fail_fast": False,
        "peer_agents_json": "{}",
    }
    values.update(overrides)
    return AgentConfig(**values)


def _names(tools: list[Any]) -> list[str]:
    return [tool.name for tool in tools]


# ---------------------------------------------------------------------------
# load_dynamic_tools
# ---------------------------------------------------------------------------


def test_mcp_is_not_contacted_when_it_is_disabled():
    """MCP is off by default; an agent that does not use it must not dial out."""
    mcp = AsyncMock(return_value=[FakeTool("mcp_search")])
    with (
        patch(f"{MODULE}.build_mcp_tools", mcp),
        patch(f"{MODULE}.build_remote_agent_tools", return_value=[FakeTool("peer")]),
    ):
        tools = asyncio.run(dynamic.load_dynamic_tools(_config()))

    mcp.assert_not_called()
    assert _names(tools) == ["peer"]


def test_mcp_tools_come_before_peer_tools_when_enabled():
    """Order is part of the contract: the three processes must bind one list."""
    config = _config(mcp_tools_enabled_flag=True)
    mcp = AsyncMock(return_value=[FakeTool("mcp_a"), FakeTool("mcp_b")])
    peers = MagicMock(return_value=[FakeTool("peer__answer")])
    with (
        patch(f"{MODULE}.build_mcp_tools", mcp),
        patch(f"{MODULE}.build_remote_agent_tools", peers),
    ):
        tools = asyncio.run(dynamic.load_dynamic_tools(config))

    mcp.assert_awaited_once_with(config)
    peers.assert_called_once_with(config)
    assert _names(tools) == ["mcp_a", "mcp_b", "peer__answer"]


def test_no_remote_catalogue_configured_yields_no_tools():
    with (
        patch(f"{MODULE}.build_mcp_tools", AsyncMock(return_value=[])),
        patch(f"{MODULE}.build_remote_agent_tools", return_value=[]),
    ):
        assert asyncio.run(dynamic.load_dynamic_tools(_config())) == []


# ---------------------------------------------------------------------------
# build_process_tools
# ---------------------------------------------------------------------------


def test_process_tools_are_remote_first_then_local():
    """The real startup builder appends the local defaults after the remote ones."""
    config = _config(mcp_tools_enabled_flag=True)
    with (
        patch(f"{MODULE}.build_mcp_tools", AsyncMock(return_value=[FakeTool("mcp")])),
        patch(f"{MODULE}.build_remote_agent_tools", return_value=[FakeTool("peer")]),
    ):
        tools = asyncio.run(dynamic.build_process_tools(config))

    # The same configuration on both sides: an agent's own tools are built
    # from it, and may be none at all.
    assert _names(tools) == ["mcp", "peer", *_names(get_default_tools(config))]


def test_process_tools_delegate_to_the_startup_builder_with_the_shared_loader():
    """The loader handed to ``build_startup_tools`` is this module's, not a copy."""
    builder = AsyncMock(return_value=[FakeTool("x")])
    config = _config()
    with patch(f"{MODULE}.build_startup_tools", builder):
        tools = asyncio.run(dynamic.build_process_tools(config))

    assert _names(tools) == ["x"]
    builder.assert_awaited_once_with(
        config,
        async_loader=dynamic.load_dynamic_tools,
        include_default_tools=True,
    )


def test_an_unreachable_remote_degrades_to_the_local_tools(caplog):
    """Without fail-fast a dead MCP server costs the remote tools, not the process."""
    config = _config(mcp_tools_enabled_flag=True, mcp_fail_fast=False)
    with (
        patch(
            f"{MODULE}.build_mcp_tools",
            AsyncMock(side_effect=ConnectionError("mcp down")),
        ),
        patch(f"{MODULE}.build_remote_agent_tools", return_value=[FakeTool("peer")]),
        caplog.at_level(logging.ERROR, logger=MODULE),
    ):
        tools = asyncio.run(dynamic.build_process_tools(config))

    assert _names(tools) == _names(get_default_tools(config))
    assert "Using the local tools only" in caplog.text
    # The traceback is logged, so the log says exactly why the tools are missing.
    assert "mcp down" in caplog.text


def test_fallback_retries_without_the_remote_loader():
    """The second attempt must not call the loader that just failed."""
    local = [FakeTool("wikipedia")]
    builder = AsyncMock(side_effect=[RuntimeError("peer down"), local])
    with patch(f"{MODULE}.build_startup_tools", builder):
        tools = asyncio.run(dynamic.build_process_tools(_config(mcp_fail_fast=False)))

    assert tools == local
    assert builder.await_count == 2
    retry = builder.await_args_list[1]
    assert "async_loader" not in retry.kwargs
    assert retry.kwargs["include_default_tools"] is True


def test_fail_fast_reraises_the_remote_failure(caplog):
    config = _config(mcp_tools_enabled_flag=True, mcp_fail_fast=True)
    with (
        patch(
            f"{MODULE}.build_mcp_tools",
            AsyncMock(side_effect=ConnectionError("mcp down")),
        ),
        patch(f"{MODULE}.build_remote_agent_tools", return_value=[]),
        caplog.at_level(logging.ERROR, logger=MODULE),
        pytest.raises(ConnectionError, match="mcp down"),
    ):
        asyncio.run(dynamic.build_process_tools(config))

    assert "fail-fast enabled" in caplog.text


def test_fail_fast_also_governs_a_failing_peer():
    """One knob for "a remote catalogue could not be read", not two."""
    config = _config(mcp_fail_fast=True)
    with (
        patch(
            f"{MODULE}.build_remote_agent_tools",
            side_effect=RuntimeError("peer down"),
        ),
        pytest.raises(RuntimeError, match="peer down"),
    ):
        asyncio.run(dynamic.build_process_tools(config))


# ---------------------------------------------------------------------------
# The entry points use the shared loader
# ---------------------------------------------------------------------------


def test_the_api_lifespan_binds_the_shared_process_tools():
    """The server's startup tools come from ``build_process_tools``, unchanged."""
    from agent_starter_demo.interface.api import app as api_module

    startup_tools = [FakeTool("shared")]
    loader = AsyncMock(return_value=startup_tools)
    agent_cls = MagicMock()
    previous = (api_module._agent, api_module._config)

    async def _drive() -> None:
        async with api_module.lifespan(api_module.app):
            pass

    try:
        with (
            patch.object(api_module, "build_process_tools", loader),
            patch.object(api_module, "Agent", agent_cls),
        ):
            asyncio.run(_drive())
        config = api_module._config
    finally:
        api_module._agent, api_module._config = previous

    loader.assert_awaited_once_with(config)
    agent_cls.assert_called_once_with(config=config, tools=startup_tools)


def test_the_cli_hands_the_shared_loader_to_its_bootstrap():
    """The CLI's private loader copy is gone; it passes the shared one."""
    from agent_starter_demo.interface.cli.main import load_tools

    local = [FakeTool("wikipedia")]
    with patch(
        "agent_starter_demo.interface.cli.main.bootstrap_tools_sync",
        return_value=local,
    ) as bootstrap:
        assert load_tools(_config()) == local

    assert bootstrap.call_args.kwargs["async_loader"] is dynamic.load_dynamic_tools
    assert bootstrap.call_args.kwargs["include_default_tools"] is True
