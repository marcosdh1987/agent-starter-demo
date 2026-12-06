"""MCP tool integration helpers.

This module is optional: it only activates when MCP loading is enabled and the
adapter dependency is installed.

Two properties of MCP shape what happens here.

**Server boundaries are invisible to the model.** A client hands the model every
tool from every connected server as one flat list, so connecting a second server
does not partition anything — it just makes the list longer, and selection
reliability falls with length. ``MCP_TOOL_ALLOWLIST`` is where that list is kept
to a size an agent can choose from.

**A server is a network dependency.** Discovery is bounded by
``MCP_LOAD_TIMEOUT_SECONDS`` so an unreachable server degrades to "no MCP tools"
rather than hanging startup.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, cast

from agent_starter_demo.domain.tools.catalog import (
    SelectionQuality,
    assess_toolset_size,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.config import AgentConfig

logger = logging.getLogger(__name__)


def _tool_name(tool: Any) -> str:
    """Return a tool's name, tolerating adapters that expose it differently."""
    return str(getattr(tool, "name", "") or getattr(tool, "__name__", ""))


def filter_mcp_tools(tools: Sequence[Any], allowlist: frozenset[str]) -> list[Any]:
    """Keep only the allow-listed tools, warning about names that matched nothing.

    An empty allow-list keeps everything: an unset list is not an empty one.
    A name that matches no discovered tool is logged rather than raised — the
    servers decide what they expose, and a typo must not take startup down.
    """
    if not allowlist:
        return list(tools)

    kept = [tool for tool in tools if _tool_name(tool) in allowlist]
    missing = allowlist - {_tool_name(tool) for tool in tools}
    if missing:
        logger.warning(
            "MCP_TOOL_ALLOWLIST names tools no server exposes: %s",
            ", ".join(sorted(missing)),
        )
    logger.info("Kept %d of %d MCP tools after allow-listing.", len(kept), len(tools))
    return kept


async def build_mcp_tools(config: AgentConfig) -> list[Any]:
    """Build tools from MCP server definitions in configuration.

    Parameters
    ----------
    config:
        Agent configuration containing MCP settings.

    Returns
    -------
    list[Any]
        LangChain-compatible tool objects discovered from configured servers,
        filtered by ``MCP_TOOL_ALLOWLIST`` when one is set.

    Raises
    ------
    TimeoutError
        If discovery exceeds ``MCP_LOAD_TIMEOUT_SECONDS``. The caller decides
        what that means: the API and the CLI both honour ``MCP_FAIL_FAST``.
    """
    server_config = config.mcp_server_config
    if not server_config:
        return []

    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except ImportError as exc:
        raise RuntimeError(
            "MCP tool loading requires 'langchain-mcp-adapters'. "
            "Install it with: uv add langchain-mcp-adapters"
        ) from exc

    # The server map arrives as free-form JSON from MCP_SERVER_CONFIG_JSON, so
    # its per-server shape can only be validated by the client itself.
    client = MultiServerMCPClient(cast("Any", server_config))
    try:
        discovered = await asyncio.wait_for(
            client.get_tools(), timeout=config.mcp_load_timeout_seconds
        )
    except TimeoutError:
        logger.error(
            "MCP tool discovery exceeded %.1fs across %d server(s).",
            config.mcp_load_timeout_seconds,
            len(server_config),
        )
        raise

    tools = filter_mcp_tools(list(discovered), config.mcp_tool_allowlist)

    quality = assess_toolset_size(len(tools))
    if quality is not SelectionQuality.GOOD:
        logger.warning(
            "MCP contributed %d tools (%s). Every server's tools reach the model "
            "as one flat list; use MCP_TOOL_ALLOWLIST to scope it.",
            len(tools),
            quality.value,
        )

    return tools


__all__ = ["build_mcp_tools", "filter_mcp_tools"]
