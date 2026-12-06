"""Unit tests for tool resolution.

Pins the precedence rule that used to be implicit in a module-level global:
explicit argument > override provider > default provider.
"""

from __future__ import annotations

import pytest

from agent_starter_demo.application.tool_registry import (
    StaticToolProvider,
    ToolRegistry,
)


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(StaticToolProvider(["default-tool"]))


class TestStaticToolProvider:
    def test_copies_on_the_way_in(self):
        source = ["a"]
        provider = StaticToolProvider(source)
        source.append("b")

        assert provider.get_tools() == ["a"]

    def test_copies_on_the_way_out(self):
        provider = StaticToolProvider(["a"])
        provider.get_tools().append("b")

        assert provider.get_tools() == ["a"]


class TestResolutionPrecedence:
    def test_falls_back_to_the_default_provider(self, registry):
        assert registry.resolve() == ["default-tool"]

    def test_an_explicit_argument_wins_over_everything(self, registry):
        registry.override_with(["override-tool"])

        assert registry.resolve(["explicit-tool"]) == ["explicit-tool"]

    def test_an_override_wins_over_the_default(self, registry):
        registry.override_with(["override-tool"])

        assert registry.resolve() == ["override-tool"]

    def test_an_empty_explicit_list_is_honoured_not_treated_as_absent(self, registry):
        """`[]` means "no tools", which is different from "decide for me"."""
        assert registry.resolve([]) == []

    def test_reset_restores_the_default(self, registry):
        registry.override_with(["override-tool"])
        registry.reset()

        assert registry.resolve() == ["default-tool"]
        assert registry.overridden is False

    def test_overridden_reports_the_current_state(self, registry):
        assert registry.overridden is False
        registry.override_with([])
        assert registry.overridden is True
