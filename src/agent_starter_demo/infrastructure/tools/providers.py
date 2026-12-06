"""Concrete tool providers and the one ambient registry.

A caller may build a graph without passing tools (a bare
``build_graph(config)``), so *some* process-level default has to exist. This module is where it lives — named,
typed, and confined to infrastructure — instead of being a bare mutable global
that any importer can rewrite.

Everything on the request path injects its tools explicitly. The registry below
is consulted only when a caller passes nothing at all, which in practice means
the LangGraph dev server.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from agent_starter_demo.application.tool_registry import (
    StaticToolProvider,
    ToolRegistry,
)
from agent_starter_demo.infrastructure.tools.wikipedia import build_wikipedia_tool

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from agent_starter_demo.config import AgentConfig

logger = logging.getLogger(__name__)

ToolList = list[Any]


def build_local_tools(config: AgentConfig | None = None) -> ToolList:
    """Build the tools this agent owns. **The seam to edit.**

    A derived agent replaces the body with its own tools, built from its own
    settings::

        return build_notes_tools(NotesClient(config.notes_base_url))

    This one function feeds every entry point: the CLI, the API, the Studio
    server and a bare ``Agent()`` all bind what it returns, so a tool added
    here cannot be present in one process and missing from another. Tools that
    come from somewhere else (MCP servers, peer agents) are loaded separately,
    by ``infrastructure/tools/dynamic.py``, and are added to these.

    ``config`` is ``None`` only when a graph is built with no configuration at
    all; fall back to something that needs none, or return an empty list.

    Keep it synchronous and network-free: it runs while the agent is being
    constructed. A tool should open its connection when it is called.
    """
    del config  # The template's one tool needs no settings; yours will.
    return [build_wikipedia_tool()]


class DefaultToolProvider:
    """The local tools every run gets when nothing was injected.

    A thin provider over :func:`build_local_tools`, which is where the tool
    list actually lives.
    """

    def __init__(self, config: AgentConfig | None = None) -> None:
        self._config = config

    def get_tools(self) -> ToolList:
        return build_local_tools(self._config)


# The single process-level seam. Prefer `Agent(tools=...)` everywhere else.
_DEFAULT_REGISTRY: ToolRegistry | None = None


def default_tool_registry() -> ToolRegistry:
    """Return the process-wide registry, creating it on first use."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = ToolRegistry(DefaultToolProvider())
    return _DEFAULT_REGISTRY


# ---------------------------------------------------------------------------
# Backwards-compatible free functions
# ---------------------------------------------------------------------------


def get_default_tools(config: AgentConfig | None = None) -> ToolList:
    """Build the agent's own local tools; see :func:`build_local_tools`."""
    return DefaultToolProvider(config).get_tools()


def set_tools_registry(tools: Sequence[Any]) -> None:
    """Override the process-wide default tools."""
    default_tool_registry().override_with(tools)


def clear_tools_registry() -> None:
    """Drop any process-wide override."""
    default_tool_registry().reset()


def get_registered_tools() -> ToolList | None:
    """Return the overriding tools, or None when no override is in force."""
    registry = default_tool_registry()
    if not registry.overridden:
        return None
    return registry.resolve()


def resolve_tools(
    tools: Sequence[Any] | None = None, config: AgentConfig | None = None
) -> ToolList:
    """Resolve tools with precedence: explicit > override > the agent's own.

    ``config`` reaches :func:`build_local_tools` when nothing was injected and
    nothing overrides, which is what lets ``Agent()`` bind tools that need
    settings without the caller building them first.
    """
    registry = default_tool_registry()
    if tools is None and not registry.overridden:
        return build_local_tools(config)
    return registry.resolve(tools)


async def build_startup_tools(
    config: AgentConfig,
    *,
    async_loader: Callable[[AgentConfig], Awaitable[ToolList]] | None = None,
    include_default_tools: bool = True,
) -> ToolList:
    """Build the tools for a process, optionally loading async tools first.

    Parameters
    ----------
    config:
        Agent configuration.
    async_loader:
        Optional async callable returning extra tools. The extension point for
        MCP tool loading.
    include_default_tools:
        Append the agent's own tools (:func:`build_local_tools`) to the result.
    """
    loaded: ToolList = []
    if async_loader is not None:
        loaded = list(await async_loader(config))

    if include_default_tools:
        loaded.extend(get_default_tools(config))

    return loaded


def bootstrap_tools_sync(
    config: AgentConfig,
    *,
    async_loader: Callable[[AgentConfig], Awaitable[ToolList]] | None = None,
    include_default_tools: bool = True,
) -> ToolList:
    """Synchronous bootstrap for CLI and test contexts.

    Returns the tools so the caller can inject them. It also publishes them to
    the process registry, so a graph later built without explicit tools in the
    same process binds the same ones.
    """
    try:
        tools = asyncio.run(
            build_startup_tools(
                config,
                async_loader=async_loader,
                include_default_tools=include_default_tools,
            )
        )
    except RuntimeError:
        logger.warning(
            "Event loop already running during sync bootstrap; "
            "falling back to resolved tools."
        )
        tools = resolve_tools()

    set_tools_registry(tools)
    return tools


__all__ = [
    "DefaultToolProvider",
    "StaticToolProvider",
    "bootstrap_tools_sync",
    "build_local_tools",
    "build_startup_tools",
    "clear_tools_registry",
    "default_tool_registry",
    "get_default_tools",
    "get_registered_tools",
    "resolve_tools",
    "set_tools_registry",
]
