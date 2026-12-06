"""The remote tool catalogues, loaded the same way by every entry point.

Three processes build an agent graph from configuration: the FastAPI server,
the CLI, and the LangGraph Agent Server behind ``langgraph dev`` / Studio. Each
used to carry its own copy of "load the MCP tools, then the peer agents", and
the copies are exactly where the three graphs drift apart: a fix to one leaves
the others serving a different toolset from the same ``.env``.

So the loader lives here, once, in infrastructure where all three can reach it.

This module is deliberately *not* imported by
:mod:`agent_starter_demo.infrastructure.tools.providers`: that module sits on the
path of ``from agent_starter_demo.agent import Agent``, and the MCP and HTTP
clients should not load for an agent that uses neither.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from agent_starter_demo.infrastructure.tools.mcp import build_mcp_tools
from agent_starter_demo.infrastructure.tools.providers import build_startup_tools
from agent_starter_demo.infrastructure.tools.remote_agent import (
    build_remote_agent_tools,
)

if TYPE_CHECKING:
    from agent_starter_demo.config import AgentConfig

logger = logging.getLogger(__name__)


async def load_dynamic_tools(config: AgentConfig) -> list[Any]:
    """Load the tools that come from somewhere else: MCP servers and peer agents.

    Both are remote catalogues, both are off by default, and both degrade the
    same way — see ``MCP_FAIL_FAST``, which governs the pair.
    """
    tools: list[Any] = []
    if config.mcp_tools_enabled:
        tools.extend(await build_mcp_tools(config))
    tools.extend(build_remote_agent_tools(config))
    return tools


async def build_process_tools(config: AgentConfig) -> list[Any]:
    """Return every tool a long-lived process should bind: remote, then local.

    ``MCP_FAIL_FAST`` decides whether an unreachable MCP server or peer is
    fatal. When it is not, the failure is logged with its traceback and the
    process continues with the local tools alone — a degraded agent is more
    useful than one that refuses to start, and the log says exactly why the
    remote tools are missing.

    Raises:
        Exception: whatever the remote loader raised, when ``MCP_FAIL_FAST``
            is set.
    """
    try:
        return await build_startup_tools(
            config,
            async_loader=load_dynamic_tools,
            include_default_tools=True,
        )
    except Exception:
        if config.mcp_fail_fast:
            logger.exception("Failed to load remote tools with fail-fast enabled.")
            raise
        logger.exception("Failed to load remote tools. Using the local tools only.")
        return await build_startup_tools(config, include_default_tools=True)


__all__ = ["build_process_tools", "load_dynamic_tools"]
