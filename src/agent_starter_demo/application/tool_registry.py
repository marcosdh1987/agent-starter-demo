"""Tool resolution, framework-free.

Replaces the mutable module-level ``_TOOLS_REGISTRY`` that used to live in
``agent_starter_demo.tools``. The precedence rule is unchanged — explicit argument
beats override beats default — but it is now an object you can construct, pass
around, and assert on, instead of process-wide state that any import can rewrite.

One ambient default still exists for callers that pass no tools at all (a
bare ``build_graph(config)``); it lives in ``infrastructure.tools.providers``
and is the only seam of its kind. ``langgraph dev`` no longer depends on it:
its entrypoint, ``infrastructure/graph/studio.py``, injects tools explicitly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.application.ports import ToolProvider


class StaticToolProvider:
    """A :class:`ToolProvider` over a fixed list. Copies on the way in and out."""

    def __init__(self, tools: Sequence[Any]) -> None:
        self._tools = list(tools)

    def get_tools(self) -> list[Any]:
        return list(self._tools)


class ToolRegistry:
    """Resolves the tool list for a run.

    Precedence: explicit argument > override provider > default provider.
    """

    def __init__(self, default_provider: ToolProvider) -> None:
        self._default_provider = default_provider
        self._override: ToolProvider | None = None

    def resolve(self, tools: Sequence[Any] | None = None) -> list[Any]:
        """Return the tools to use, honouring the precedence rule."""
        if tools is not None:
            return list(tools)
        if self._override is not None:
            return self._override.get_tools()
        return self._default_provider.get_tools()

    def override(self, provider: ToolProvider) -> None:
        """Replace the provider consulted when no explicit tools are given."""
        self._override = provider

    def override_with(self, tools: Sequence[Any]) -> None:
        """Convenience wrapper around :meth:`override` for a fixed list."""
        self.override(StaticToolProvider(tools))

    def reset(self) -> None:
        """Drop any override, restoring the default provider."""
        self._override = None

    @property
    def overridden(self) -> bool:
        """True when an override is currently in force."""
        return self._override is not None


__all__ = ["StaticToolProvider", "ToolRegistry"]
