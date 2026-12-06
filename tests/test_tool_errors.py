"""Unit tests for the tool result envelope and its failure taxonomy."""

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
    categorise_exception,
    is_retryable_for,
)


def test_only_transient_failures_are_retryable():
    assert is_retryable_for(ErrorCategory.TRANSIENT) is True
    for category in (
        ErrorCategory.VALIDATION,
        ErrorCategory.BUSINESS,
        ErrorCategory.PERMISSION,
    ):
        assert is_retryable_for(category) is False


def test_is_retryable_covers_every_category():
    for category in ErrorCategory:
        assert isinstance(is_retryable_for(category), bool)


def test_ok_carries_data_and_no_error_fields():
    result = ToolResultEnvelope.ok("Found 3 orders.", {"count": 3})

    assert result.status is ResultStatus.OK
    assert result.data == {"count": 3}
    assert result.error_category is None
    assert result.is_retryable is False


def test_empty_is_a_success_not_a_failure():
    """A query that ran and matched nothing must not look like an outage."""
    result = ToolResultEnvelope.empty("No orders matched.", attempted="order#999")

    assert result.status is ResultStatus.EMPTY
    assert result.error_category is None
    assert result.is_retryable is False
    assert result.to_mcp_payload()["isError"] is False


def test_failed_derives_retryability_from_the_category():
    transient = ToolResultEnvelope.failed(
        "Upstream timed out.",
        category=ErrorCategory.TRANSIENT,
        attempted="GET /orders",
    )
    business = ToolResultEnvelope.failed(
        "Refunds above 500 need approval.",
        category=ErrorCategory.BUSINESS,
        attempted="process_refund",
    )

    assert transient.is_retryable is True
    assert business.is_retryable is False


def test_an_error_without_a_category_is_rejected():
    with pytest.raises(ValidationError, match="must carry an error_category"):
        ToolResultEnvelope(status=ResultStatus.ERROR, message="It broke.")


def test_retryability_may_not_contradict_the_category():
    with pytest.raises(ValidationError, match="contradicts category"):
        ToolResultEnvelope(
            status=ResultStatus.ERROR,
            message="Bad argument.",
            error_category=ErrorCategory.VALIDATION,
            is_retryable=True,
        )


@pytest.mark.parametrize("status", [ResultStatus.OK, ResultStatus.EMPTY])
def test_non_errors_may_not_claim_an_error_category(status):
    with pytest.raises(ValidationError, match="Only an error result"):
        ToolResultEnvelope(
            status=status,
            message="Fine.",
            error_category=ErrorCategory.TRANSIENT,
        )


def test_non_errors_may_not_claim_retryability():
    with pytest.raises(ValidationError, match="Only an error result"):
        ToolResultEnvelope(status=ResultStatus.OK, message="Fine.", is_retryable=True)


def test_mcp_payload_shape_for_a_failure():
    result = ToolResultEnvelope.failed(
        "Rate limited by the upstream API.",
        category=ErrorCategory.TRANSIENT,
        attempted="GET /customers?q=acme",
        detail={"retry_after_seconds": 30},
    )

    payload = result.to_mcp_payload()

    assert payload["isError"] is True
    assert payload["content"] == [
        {"type": "text", "text": "Rate limited by the upstream API."}
    ]
    assert payload["_meta"]["errorCategory"] == "transient"
    assert payload["_meta"]["isRetryable"] is True
    assert payload["_meta"]["attempted"] == "GET /customers?q=acme"
    assert payload["_meta"]["detail"] == {"retry_after_seconds": 30}


def test_mcp_payload_omits_category_when_there_is_none():
    payload = ToolResultEnvelope.ok("Done.", {"id": 1}).to_mcp_payload()

    assert "errorCategory" not in payload["_meta"]
    assert payload["_meta"]["data"] == {"id": 1}


def test_the_envelope_is_immutable():
    result = ToolResultEnvelope.ok("Done.", {"id": 1})

    with pytest.raises(ValidationError):
        result.message = "changed"


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        ToolResultEnvelope(status=ResultStatus.OK, message="Done.", unexpected="field")


# ---------------------------------------------------------------------------
# retry_after_seconds — first-class retry pacing, not free-form detail
# ---------------------------------------------------------------------------


def test_a_retryable_error_may_carry_a_retry_delay():
    result = ToolResultEnvelope.failed(
        "Rate limited.",
        category=ErrorCategory.TRANSIENT,
        attempted="GET /orders",
        retry_after_seconds=30,
    )

    assert result.retry_after_seconds == 30
    assert result.to_mcp_payload()["_meta"]["retryAfterSeconds"] == 30


def test_a_non_retryable_error_may_not_carry_a_retry_delay():
    """A delay on a failure that repeats identically is a contradiction."""
    with pytest.raises(ValidationError, match="retryable"):
        ToolResultEnvelope.failed(
            "Refund exceeds the policy limit.",
            category=ErrorCategory.BUSINESS,
            attempted="process_refund",
            retry_after_seconds=30,
        )


def test_a_success_may_not_carry_a_retry_delay():
    with pytest.raises(ValidationError, match="retryable"):
        ToolResultEnvelope(
            status=ResultStatus.OK, message="Fine.", retry_after_seconds=5
        )


def test_the_retry_delay_may_not_be_negative():
    with pytest.raises(ValidationError):
        ToolResultEnvelope.failed(
            "Timed out.",
            category=ErrorCategory.TRANSIENT,
            attempted="GET /orders",
            retry_after_seconds=-1,
        )


def test_mcp_payload_omits_the_retry_delay_when_unset():
    payload = ToolResultEnvelope.failed(
        "Timed out.", category=ErrorCategory.TRANSIENT, attempted="GET /orders"
    ).to_mcp_payload()

    assert "retryAfterSeconds" not in payload["_meta"]


# ---------------------------------------------------------------------------
# categorise_exception — the one shared exception→category mapper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exception", "category"),
    [
        (TimeoutError("slow"), ErrorCategory.TRANSIENT),
        (ConnectionError("down"), ErrorCategory.TRANSIENT),
        (PermissionError("denied"), ErrorCategory.PERMISSION),
        (ValueError("bad"), ErrorCategory.VALIDATION),
        (TypeError("wrong"), ErrorCategory.VALIDATION),
    ],
)
def test_unambiguous_exceptions_map_to_their_category(exception, category):
    assert categorise_exception(exception) is category


def test_an_unknown_exception_falls_back_to_the_callers_default():
    class Weird(Exception):
        pass

    assert categorise_exception(Weird()) is ErrorCategory.BUSINESS
    assert (
        categorise_exception(Weird(), default=ErrorCategory.TRANSIENT)
        is ErrorCategory.TRANSIENT
    )
