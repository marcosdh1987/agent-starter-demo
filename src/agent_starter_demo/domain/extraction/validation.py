"""Semantic validation, and the decision to retry.

`tool_use` with a strict JSON Schema eliminates syntax errors: the output parses,
the fields exist, the types are right. It says nothing about whether the numbers
add up, whether the currency matches the document, or whether an ``OTHER``
category came with the detail that makes it meaningful. Those are semantic errors,
and they are the ones that reach production.

The retry decision is the second half. Retrying is worth a turn only when the
model could plausibly do better with feedback. If the required figure is simply
not in the document, no amount of re-prompting will conjure it, and a loop that
keeps trying is burning budget to arrive at the same gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from agent_starter_demo.domain.extraction.schemas import (
    DocumentKind,
    InvoiceExtraction,
)


class IssueCode(str, Enum):
    """What kind of semantic problem was found."""

    TOTAL_MISMATCH = "total_mismatch"
    MISSING_TOTAL = "missing_total"
    EMPTY_LINE_ITEMS = "empty_line_items"
    UNCATEGORISED_OTHER = "uncategorised_other"
    NEGATIVE_QUANTITY = "negative_quantity"
    UNCLEAR_DOCUMENT = "unclear_document"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One semantic problem with an otherwise schema-valid extraction."""

    code: IssueCode
    message: str
    recoverable_from_source: bool = True
    """False when the document simply does not contain what is needed."""


def validate_invoice(
    extraction: InvoiceExtraction,
    *,
    tolerance: Decimal = Decimal("0.01"),
) -> tuple[ValidationIssue, ...]:
    """Check an extraction for problems the schema could not catch.

    ``tolerance`` absorbs rounding: a stated total one cent off a computed one is
    a rounding convention, not a misread.
    """
    issues: list[ValidationIssue] = []

    if not extraction.line_items:
        issues.append(
            ValidationIssue(
                code=IssueCode.EMPTY_LINE_ITEMS,
                message="No line items were extracted.",
            )
        )

    for item in extraction.line_items:
        if item.quantity < 0:
            issues.append(
                ValidationIssue(
                    code=IssueCode.NEGATIVE_QUANTITY,
                    message=(
                        f"Line '{item.description}' has a negative quantity "
                        f"({item.quantity})."
                    ),
                )
            )

    if extraction.stated_total is None:
        issues.append(
            ValidationIssue(
                code=IssueCode.MISSING_TOTAL,
                message="The document shows no total to reconcile against.",
                recoverable_from_source=False,
            )
        )
    else:
        difference = abs(extraction.calculated_total - extraction.stated_total)
        if difference > tolerance:
            issues.append(
                ValidationIssue(
                    code=IssueCode.TOTAL_MISMATCH,
                    message=(
                        f"Line items sum to {extraction.calculated_total}, but the "
                        f"document states {extraction.stated_total} "
                        f"(difference {difference})."
                    ),
                )
            )

    if extraction.kind is DocumentKind.OTHER and not extraction.kind_detail:
        issues.append(
            ValidationIssue(
                code=IssueCode.UNCATEGORISED_OTHER,
                message="kind is 'other' but kind_detail is empty.",
            )
        )

    if extraction.kind is DocumentKind.UNCLEAR:
        issues.append(
            ValidationIssue(
                code=IssueCode.UNCLEAR_DOCUMENT,
                message="The document type could not be determined.",
                recoverable_from_source=False,
            )
        )

    return tuple(issues)


@dataclass(frozen=True, slots=True)
class RetryDecision:
    """Whether to try again, and what to say if so."""

    should_retry: bool
    feedback: str = ""
    reason: str = ""


def decide_retry(
    issues: tuple[ValidationIssue, ...],
    *,
    attempts_made: int,
    max_attempts: int = 3,
) -> RetryDecision:
    """Decide whether another extraction attempt is worth a turn.

    Raises:
        ValueError: if ``attempts_made`` is negative or ``max_attempts`` < 1.
    """
    if attempts_made < 0:
        raise ValueError(f"attempts_made cannot be {attempts_made}.")
    if max_attempts < 1:
        raise ValueError(f"max_attempts must be at least 1, got {max_attempts}.")

    if not issues:
        return RetryDecision(should_retry=False, reason="The extraction is valid.")

    if attempts_made >= max_attempts:
        return RetryDecision(
            should_retry=False,
            reason=f"Attempt budget spent ({attempts_made}/{max_attempts}).",
        )

    recoverable = tuple(issue for issue in issues if issue.recoverable_from_source)
    if not recoverable:
        return RetryDecision(
            should_retry=False,
            reason=(
                "Every remaining issue is absent from the source; re-prompting "
                "cannot fix it. Route to human review instead."
            ),
        )

    return RetryDecision(
        should_retry=True,
        feedback=build_retry_feedback(recoverable),
        reason=f"{len(recoverable)} issue(s) the model can plausibly correct.",
    )


def build_retry_feedback(issues: tuple[ValidationIssue, ...]) -> str:
    """Compose the feedback for a retry.

    Naming the specific failures beats "try again": a generic retry re-runs the
    same reasoning and usually reproduces the same error.

    Raises:
        ValueError: if there is nothing to feed back.
    """
    if not issues:
        raise ValueError("Retry feedback needs at least one issue to report.")

    lines = ["The previous extraction was well-formed but incorrect:"]
    lines.extend(f"  - [{issue.code.value}] {issue.message}" for issue in issues)
    lines.append(
        "Re-extract from the original document and correct these specific points."
    )
    return "\n".join(lines)


__all__ = [
    "IssueCode",
    "RetryDecision",
    "ValidationIssue",
    "build_retry_feedback",
    "decide_retry",
    "validate_invoice",
]
