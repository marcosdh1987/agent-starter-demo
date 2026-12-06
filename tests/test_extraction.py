"""Unit tests for extraction schemas, semantic validation, and retry policy."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.extraction.schemas import (
    DocumentKind,
    ExtractionAttempt,
    InvoiceExtraction,
    LineItem,
)
from agent_starter_demo.domain.extraction.validation import (
    IssueCode,
    ValidationIssue,
    build_retry_feedback,
    decide_retry,
    validate_invoice,
)


def _invoice(**overrides) -> InvoiceExtraction:
    defaults = {
        "invoice_number": "INV-1",
        "kind": DocumentKind.INVOICE,
        "currency": "EUR",
        "line_items": (
            LineItem(
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("10.00"),
            ),
        ),
        "stated_total": Decimal("20.00"),
    }
    return InvoiceExtraction(**{**defaults, **overrides})


def test_a_schema_valid_payload_can_still_be_arithmetically_wrong():
    """The money cell: strict schemas kill syntax errors, not semantic ones."""
    payload = {
        "invoice_number": "INV-1",
        "kind": "invoice",
        "currency": "EUR",
        "line_items": [
            {"description": "Widget", "quantity": "2", "unit_price": "10.00"}
        ],
        "stated_total": "25.00",
    }

    extraction = InvoiceExtraction.model_validate(payload)
    issues = validate_invoice(extraction)

    assert extraction.calculated_total == Decimal("20.00")
    assert [issue.code for issue in issues] == [IssueCode.TOTAL_MISMATCH]
    assert "20.00" in issues[0].message
    assert "25.00" in issues[0].message


def test_a_reconciling_invoice_has_no_issues():
    assert validate_invoice(_invoice()) == ()


def test_rounding_within_tolerance_is_not_a_mismatch():
    assert validate_invoice(_invoice(stated_total=Decimal("20.01"))) == ()


def test_beyond_tolerance_is_a_mismatch():
    issues = validate_invoice(_invoice(stated_total=Decimal("20.02")))

    assert issues[0].code is IssueCode.TOTAL_MISMATCH


def test_a_missing_total_cannot_be_recovered_by_retrying():
    """Nothing in a re-prompt can conjure a figure the document lacks."""
    issues = validate_invoice(_invoice(stated_total=None))

    assert issues[0].code is IssueCode.MISSING_TOTAL
    assert issues[0].recoverable_from_source is False


def test_empty_line_items_are_flagged():
    issues = validate_invoice(_invoice(line_items=(), stated_total=Decimal("0")))

    assert IssueCode.EMPTY_LINE_ITEMS in {issue.code for issue in issues}


def test_a_negative_quantity_is_flagged():
    issues = validate_invoice(
        _invoice(
            line_items=(
                LineItem(
                    description="Widget",
                    quantity=Decimal("-2"),
                    unit_price=Decimal("10.00"),
                ),
            ),
            stated_total=Decimal("-20.00"),
        )
    )

    assert IssueCode.NEGATIVE_QUANTITY in {issue.code for issue in issues}


def test_other_without_detail_defeats_the_escape_hatch():
    issues = validate_invoice(_invoice(kind=DocumentKind.OTHER))

    assert issues[0].code is IssueCode.UNCATEGORISED_OTHER


def test_other_with_detail_is_accepted():
    assert (
        validate_invoice(_invoice(kind=DocumentKind.OTHER, kind_detail="credit note"))
        == ()
    )


def test_unclear_is_an_honest_answer_but_not_recoverable():
    issues = validate_invoice(_invoice(kind=DocumentKind.UNCLEAR))

    assert issues[0].code is IssueCode.UNCLEAR_DOCUMENT
    assert issues[0].recoverable_from_source is False


def test_optional_fields_may_be_absent_without_invention():
    invoice = _invoice()

    assert invoice.vat_id is None
    assert invoice.purchase_order is None


def test_the_currency_code_is_length_checked():
    with pytest.raises(ValidationError):
        _invoice(currency="EURO")


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        _invoice(unexpected="field")


def test_the_tool_schema_is_strict():
    schema = InvoiceExtraction.json_schema_for_tool()

    assert schema["additionalProperties"] is False
    assert "invoice_number" in schema["properties"]


def test_an_attempt_reports_conformance():
    assert ExtractionAttempt(parsed=_invoice()).conforms is True
    assert ExtractionAttempt(schema_errors=("bad type",)).conforms is False
    assert ExtractionAttempt().conforms is False


RECOVERABLE = ValidationIssue(code=IssueCode.TOTAL_MISMATCH, message="Totals disagree.")
UNRECOVERABLE = ValidationIssue(
    code=IssueCode.MISSING_TOTAL,
    message="No total in the document.",
    recoverable_from_source=False,
)


def test_no_issues_means_no_retry():
    decision = decide_retry((), attempts_made=1)

    assert decision.should_retry is False
    assert "valid" in decision.reason


def test_a_recoverable_issue_earns_a_retry_with_specific_feedback():
    decision = decide_retry((RECOVERABLE,), attempts_made=1, max_attempts=3)

    assert decision.should_retry
    assert "total_mismatch" in decision.feedback
    assert "Totals disagree." in decision.feedback


def test_a_spent_budget_stops_retrying():
    decision = decide_retry((RECOVERABLE,), attempts_made=3, max_attempts=3)

    assert decision.should_retry is False
    assert "budget spent" in decision.reason


def test_unrecoverable_issues_stop_retrying_even_with_budget_left():
    """Re-prompting for a figure the source lacks burns turns for nothing."""
    decision = decide_retry((UNRECOVERABLE,), attempts_made=0, max_attempts=3)

    assert decision.should_retry is False
    assert "human review" in decision.reason


def test_a_mixed_batch_retries_only_the_recoverable_part():
    decision = decide_retry(
        (RECOVERABLE, UNRECOVERABLE), attempts_made=0, max_attempts=3
    )

    assert decision.should_retry
    assert "total_mismatch" in decision.feedback
    assert "missing_total" not in decision.feedback


def test_negative_attempt_counts_are_rejected():
    with pytest.raises(ValueError, match="attempts_made cannot be"):
        decide_retry((RECOVERABLE,), attempts_made=-1)


def test_a_max_attempts_below_one_is_rejected():
    with pytest.raises(ValueError, match="max_attempts must be at least 1"):
        decide_retry((RECOVERABLE,), attempts_made=0, max_attempts=0)


def test_feedback_names_the_document_and_the_specific_points():
    feedback = build_retry_feedback((RECOVERABLE,))

    assert "well-formed but incorrect" in feedback
    assert "original document" in feedback


def test_feedback_needs_something_to_report():
    with pytest.raises(ValueError, match="at least one issue"):
        build_retry_feedback(())
