"""Scoping a toolset to one agent's role.

Selection reliability degrades as a toolset grows: an agent handed eighteen tools
picks worse than one handed four, and the extra fourteen are not free context
either. The remedy is per-agent scoping, not a better prompt.

``scope_tools`` filters a shared registry down to what one
:class:`AgentDefinition` is allowed, and logs when the result is still large
enough to be a problem — a silent scoping that scopes nothing is worse than none.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.tools.catalog import (
    SelectionQuality,
    assess_toolset_size,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.domain.orchestration.agents import AgentDefinition


def tool_name(tool: Any) -> str:
    """Return a tool's name, tolerating both LangChain tools and plain objects."""
    return str(getattr(tool, "name", "") or getattr(tool, "__name__", ""))


def scope_tools(tools: Sequence[Any], agent: AgentDefinition) -> list[Any]:
    """Return only the tools ``agent`` is allowed to use.

    An agent with an empty allow-list gets everything, matching the convention
    that an unset allow-list is not an empty one.

    Raises:
        ValueError: if the allow-list names a tool the registry does not have.
    """
    if not agent.allowed_tools:
        scoped = list(tools)
    else:
        available = {tool_name(tool) for tool in tools}
        missing = [name for name in agent.allowed_tools if name not in available]
        if missing:
            raise ValueError(
                f"Agent '{agent.name}' is allowed tools that do not exist: "
                f"{', '.join(missing)}."
            )
        scoped = [tool for tool in tools if agent.may_use(tool_name(tool))]

    quality = assess_toolset_size(len(scoped))
    if quality is not SelectionQuality.GOOD:
        logger.warning(
            "Agent '%s' has %d tools (%s). Selection reliability drops as the "
            "toolset grows; consider splitting the role.",
            agent.name,
            len(scoped),
            quality.value,
        )
    return scoped


__all__ = ["scope_tools", "tool_name"]
