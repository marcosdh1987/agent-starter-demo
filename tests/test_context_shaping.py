"""Unit tests for the case-facts block, finding order, and output trimming."""

import pytest

from agent_starter_demo.domain.context.facts import CaseFacts, order_findings_first
from agent_starter_demo.domain.context.trimming import (
    TRUNCATION_MARKER,
    trim_tool_output,
    truncate_text,
)


def test_facts_preserve_insertion_order():
    facts = (
        CaseFacts()
        .upsert("customer_id", "CUS-9")
        .upsert("order_id", "ORD-7")
        .upsert("refund_amount", "42.50")
    )

    assert facts.keys == ("customer_id", "order_id", "refund_amount")


def test_upserting_the_same_value_is_a_no_op():
    """Callers should be able to re-establish a fact without churning the block."""
    facts = CaseFacts().upsert("customer_id", "CUS-9")

    assert facts.upsert("customer_id", "CUS-9") is facts


def test_upserting_a_new_value_replaces_without_reordering():
    facts = (
        CaseFacts()
        .upsert("customer_id", "CUS-9")
        .upsert("order_id", "ORD-7")
        .upsert("customer_id", "CUS-10")
    )

    assert facts.keys == ("customer_id", "order_id")
    assert facts.get("customer_id") == "CUS-10"


def test_the_original_block_is_not_mutated():
    original = CaseFacts().upsert("customer_id", "CUS-9")
    original.upsert("order_id", "ORD-7")

    assert original.keys == ("customer_id",)


def test_an_unknown_fact_reads_as_none():
    assert CaseFacts().get("missing") is None


def test_a_blank_fact_key_is_rejected():
    with pytest.raises(ValueError, match="non-empty key"):
        CaseFacts().upsert("   ", "value")


def test_rendering_keeps_exact_values_that_summarisation_would_lose():
    rendered = (
        CaseFacts()
        .upsert("order_id", "ORD-7781")
        .upsert("refund_amount", "142.50")
        .upsert("purchased_on", "2026-03-14")
        .render()
    )

    assert "ORD-7781" in rendered
    assert "142.50" in rendered
    assert "2026-03-14" in rendered
    assert rendered.startswith("CASE FACTS")


def test_an_empty_block_renders_explicitly():
    assert CaseFacts().render() == "CASE FACTS\n(none established)"


def test_the_block_title_is_configurable():
    assert CaseFacts().render(title="ESTABLISHED").startswith("ESTABLISHED")


def test_findings_come_before_context():
    """Burying conclusions mid-input puts them where attention is thinnest."""
    rendered = order_findings_first(
        ("Revenue rose 12%.",),
        ("Raw table dump ...",),
    )
    lines = rendered.splitlines()

    assert lines[0] == "KEY FINDINGS"
    assert lines.index("SUPPORTING CONTEXT") > lines.index("KEY FINDINGS")


def test_findings_only_renders_without_a_context_heading():
    rendered = order_findings_first(("A finding.",), ())

    assert "SUPPORTING CONTEXT" not in rendered


def test_context_only_renders_without_a_findings_heading():
    rendered = order_findings_first((), ("Some context.",))

    assert rendered.startswith("SUPPORTING CONTEXT")


def test_ordering_nothing_yields_nothing():
    assert order_findings_first((), ()) == ""


def test_headings_are_configurable():
    rendered = order_findings_first(("A finding.",), (), findings_heading="CONCLUSIONS")

    assert rendered.startswith("CONCLUSIONS")


def test_trimming_keeps_only_the_requested_fields():
    payload = {f"field_{index}": index for index in range(40)}

    result = trim_tool_output(payload, ["field_0", "field_1", "field_2"])

    assert set(result.kept) == {"field_0", "field_1", "field_2"}
    assert result.dropped_count == 37


def test_trimming_preserves_the_requested_order_not_the_payload_order():
    result = trim_tool_output({"b": 2, "a": 1}, ["a", "b"])

    assert list(result.kept) == ["a", "b"]


def test_trimming_keeps_exact_values():
    result = trim_tool_output({"total": "1234.56", "noise": "x"}, ["total"])

    assert result.kept["total"] == "1234.56"


def test_a_requested_field_that_is_absent_is_reported_not_hidden():
    """ "No email" and "we forgot to ask" are different facts."""
    result = trim_tool_output({"name": "Ada"}, ["name", "email"])

    assert result.missing == ("email",)
    assert "email" not in result.kept


def test_trimming_requires_at_least_one_field():
    with pytest.raises(ValueError, match="at least one field"):
        trim_tool_output({"a": 1}, [])


def test_the_rendering_states_how_much_was_dropped():
    payload = {f"field_{index}": index for index in range(40)}

    rendered = trim_tool_output(payload, ["field_0"]).render()

    assert "39 other field(s) omitted" in rendered


def test_nothing_dropped_means_no_omission_note():
    rendered = trim_tool_output({"a": 1}, ["a"]).render()

    assert "omitted" not in rendered


def test_rendering_with_no_matching_fields_says_so():
    rendered = trim_tool_output({"a": 1}, ["b"]).render()

    assert "no requested fields present" in rendered


def test_short_text_is_returned_unchanged():
    assert truncate_text("short", max_chars=10) == "short"


def test_text_at_the_limit_is_not_marked():
    assert truncate_text("exactly10!", max_chars=10) == "exactly10!"


def test_truncation_is_always_visible():
    """An unmarked cut reads as a complete but oddly terse result."""
    result = truncate_text("a" * 50, max_chars=10)

    assert result.startswith("a" * 10)
    assert result.endswith(TRUNCATION_MARKER)


def test_a_non_positive_truncation_limit_is_rejected():
    with pytest.raises(ValueError, match="max_chars must be at least 1"):
        truncate_text("text", max_chars=0)
