"""Unit tests for tool descriptions, toolset sizing, and tool_choice."""

import pytest

from agent_starter_demo.domain.tools.catalog import (
    SelectionQuality,
    ToolDescriptor,
    ToolsetProfile,
    assess_toolset_size,
    find_confusable,
)
from agent_starter_demo.domain.tools.choice import ToolChoice, ToolChoiceMode


@pytest.mark.parametrize(
    ("count", "quality"),
    [
        (0, SelectionQuality.GOOD),
        (4, SelectionQuality.GOOD),
        (5, SelectionQuality.GOOD),
        (6, SelectionQuality.STRAINED),
        (9, SelectionQuality.STRAINED),
        (10, SelectionQuality.DEGRADED),
        (18, SelectionQuality.DEGRADED),
    ],
)
def test_toolset_size_assessment_boundaries(count, quality):
    assert assess_toolset_size(count) is quality


def test_a_negative_toolset_size_is_rejected():
    with pytest.raises(ValueError, match="cannot have -1 tools"):
        assess_toolset_size(-1)


def _tool(name: str, summary: str, when: str, **kwargs) -> ToolDescriptor:
    return ToolDescriptor(name=name, summary=summary, when_to_use=when, **kwargs)


def test_render_includes_every_populated_section():
    tool = _tool(
        "lookup_order",
        "Fetch one order by its identifier.",
        "the customer gives an order number",
        boundaries="searching by customer name",
        input_format="order_id: string, e.g. 'ORD-1234'",
        examples=("lookup_order('ORD-1234')",),
    )

    rendered = tool.render()

    assert "Use this when: the customer gives an order number" in rendered
    assert "Do not use this for: searching by customer name" in rendered
    assert "Input format:" in rendered
    assert "Examples:" in rendered


def test_render_omits_empty_sections():
    rendered = _tool("ping", "Check liveness.", "you need a health probe").render()

    assert "Do not use this for" not in rendered
    assert "Examples" not in rendered


def test_confusable_tools_are_flagged():
    """Two tools described in the same words will be selected at random."""
    tools = (
        _tool(
            "analyze_content",
            "Analyze web search content results.",
            "you need to analyze web search results",
        ),
        _tool(
            "extract_web_results",
            "Analyze web search content results.",
            "you need to analyze web search results",
        ),
    )

    assert find_confusable(tools) == (("analyze_content", "extract_web_results"),)


def test_distinct_tools_are_not_flagged():
    tools = (
        _tool("lookup_order", "Fetch a single order.", "an order number is known"),
        _tool("process_refund", "Issue money back.", "a refund was approved"),
    )

    assert find_confusable(tools) == ()


def test_a_single_tool_cannot_be_confusable():
    assert find_confusable((_tool("only", "One tool.", "always"),)) == ()


def test_tools_with_no_comparable_vocabulary_are_skipped():
    """All-short-word descriptions yield empty vocabularies; do not divide by zero."""
    tools = (
        _tool("a", "Get it.", "now"),
        _tool("b", "Set it.", "now"),
    )

    assert find_confusable(tools) == ()


@pytest.mark.parametrize("threshold", [0.0, 1.1, -0.5])
def test_confusable_threshold_must_be_a_proportion(threshold):
    with pytest.raises(ValueError, match="threshold must be in"):
        find_confusable((), threshold=threshold)


def test_toolset_profile_reports_its_own_quality():
    tools = tuple(
        _tool(f"tool_{index}", "Does a thing.", "sometimes") for index in range(12)
    )
    profile = ToolsetProfile(agent="researcher", tools=tools)

    assert profile.quality is SelectionQuality.DEGRADED


def test_scoping_a_toolset_restores_good_selection():
    """The remedy for 18 tools is fewer tools per agent, not a better prompt."""
    wide = ToolsetProfile(
        agent="generalist",
        tools=tuple(
            _tool(f"tool_{i}", "Does a thing.", "sometimes") for i in range(18)
        ),
    )
    scoped = ToolsetProfile(agent="refunds", tools=wide.tools[:4])

    assert wide.quality is SelectionQuality.DEGRADED
    assert scoped.quality is SelectionQuality.GOOD


def test_auto_lets_the_model_answer_in_prose():
    choice = ToolChoice.auto()

    assert choice.mode is ToolChoiceMode.AUTO
    assert choice.to_anthropic() == {"type": "auto"}
    assert choice.to_openai() == "auto"


def test_any_guarantees_a_tool_call():
    """The providers spell 'must call something' differently."""
    choice = ToolChoice.any_tool()

    assert choice.to_anthropic() == {"type": "any"}
    assert choice.to_openai() == "required"


def test_forced_names_the_tool():
    choice = ToolChoice.forced("extract_invoice")

    assert choice.to_anthropic() == {"type": "tool", "name": "extract_invoice"}
    assert choice.to_openai() == {
        "type": "function",
        "function": {"name": "extract_invoice"},
    }


def test_none_forbids_tool_calls():
    choice = ToolChoice.none()

    assert choice.to_anthropic() == {"type": "none"}
    assert choice.to_openai() == "none"


@pytest.mark.parametrize("name", ["", "   "])
def test_a_forced_choice_needs_a_real_tool_name(name):
    with pytest.raises(ValueError, match="non-empty tool name"):
        ToolChoice.forced(name)


def test_required_without_a_name_is_rejected():
    with pytest.raises(ValueError, match="needs a tool_name"):
        ToolChoice(ToolChoiceMode.REQUIRED)


def test_a_name_without_required_is_rejected():
    with pytest.raises(ValueError, match="only meaningful with REQUIRED"):
        ToolChoice(ToolChoiceMode.ANY, "extract_invoice")
