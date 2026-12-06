"""Structured tool results, including the failure taxonomy.

A tool that reports failure as prose destroys the only thing the caller needs in
order to recover. "Sorry, something went wrong" cannot be distinguished from a
timeout, a bad argument, a policy refusal, or a missing permission — so the model
either retries what will never succeed, or gives up on what would have worked on
the second attempt.

The fix is to make the category part of the contract. Two distinctions carry most
of the weight:

- **Retryable or not.** Only transient failures are worth retrying. A validation
  error, a business-rule refusal, and a permissions failure will all fail again
  identically, so retrying them wastes a turn and hides the real problem.
- **Empty is not an error.** A search that ran correctly and matched nothing
  succeeded. Collapsing that into "error" makes the model retry a query that is
  already answered, and makes a genuine outage look like an empty shelf.

``to_mcp_payload`` renders the envelope in MCP's ``CallToolResult`` shape, where
``isError`` is the flag the protocol defines and the structured detail rides in
``_meta``.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ErrorCategory(str, Enum):
    """Why a tool call failed, in the terms a caller can act on."""

    TRANSIENT = "transient"
    """Timeouts, rate limits, upstream blips. Retrying may work."""

    VALIDATION = "validation"
    """The arguments were malformed. Retrying unchanged cannot work."""

    BUSINESS = "business"
    """A policy or business rule refused the operation. Not a bug; not retryable."""

    PERMISSION = "permission"
    """The caller lacks access. Needs a credential change, not a retry."""


class ResultStatus(str, Enum):
    """The outcome of a tool call."""

    OK = "ok"
    EMPTY = "empty"
    """The tool ran correctly and found nothing. A success, not a failure."""

    ERROR = "error"


_RETRYABLE: Final[dict[ErrorCategory, bool]] = {
    ErrorCategory.TRANSIENT: True,
    ErrorCategory.VALIDATION: False,
    ErrorCategory.BUSINESS: False,
    ErrorCategory.PERMISSION: False,
}


def is_retryable_for(category: ErrorCategory) -> bool:
    """Whether a failure of this category is worth retrying."""
    return _RETRYABLE[category]


def categorise_exception(
    exc: BaseException, *, default: ErrorCategory = ErrorCategory.BUSINESS
) -> ErrorCategory:
    """Classify a raised exception into the failure taxonomy.

    One mapper, shared by every adapter that turns an exception into an
    envelope — a tool wrapper and a subagent runner must not disagree about
    what a ``TimeoutError`` means. The mapping covers the exception types whose
    category is unambiguous; everything else falls back to ``default``, which
    the caller picks from what it knows about the code that raised. An adapter
    wrapping a flaky network API passes ``TRANSIENT``; a coordinator judging a
    subagent keeps the non-retryable ``BUSINESS`` default, because retrying an
    unknown failure identically is the costlier mistake there.

    Note that ``json.JSONDecodeError`` subclasses ``ValueError``: a caller that
    can tell a malformed *response* (transport, transient) from a malformed
    *argument* (validation) should branch on it before calling this.
    """
    if isinstance(exc, TimeoutError | ConnectionError):
        return ErrorCategory.TRANSIENT
    if isinstance(exc, PermissionError):
        return ErrorCategory.PERMISSION
    if isinstance(exc, ValueError | TypeError):
        return ErrorCategory.VALIDATION
    return default


class ToolResultEnvelope(BaseModel):
    """A tool result carrying enough structure to decide what to do next."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: ResultStatus
    message: str
    """Human-readable, always present, safe to show a user."""

    data: dict[str, Any] | None = None
    error_category: ErrorCategory | None = None
    is_retryable: bool = False
    attempted: str | None = None
    """What the tool actually tried -- the query, the endpoint, the record id."""

    retry_after_seconds: int | None = Field(default=None, ge=0)
    """How long to wait before retrying, when the source said (a rate limit's
    ``Retry-After``, a maintenance window). Only a retryable error may carry it;
    a delay on a failure that will repeat identically is a contradiction."""

    detail: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_category_matches_status(self) -> ToolResultEnvelope:
        """Keep status, category and retryability from drifting apart."""
        if self.status is ResultStatus.ERROR:
            if self.error_category is None:
                raise ValueError("An error result must carry an error_category.")
            expected = is_retryable_for(self.error_category)
            if self.is_retryable != expected:
                raise ValueError(
                    f"is_retryable={self.is_retryable} contradicts category "
                    f"'{self.error_category.value}' (expected {expected})."
                )
        elif self.error_category is not None or self.is_retryable:
            raise ValueError(
                "Only an error result may set error_category or is_retryable."
            )
        if self.retry_after_seconds is not None and not self.is_retryable:
            raise ValueError(
                "Only a retryable error may set retry_after_seconds; a delay on "
                "a failure that will repeat identically is a contradiction."
            )
        return self

    @classmethod
    def ok(cls, message: str, data: dict[str, Any]) -> ToolResultEnvelope:
        """A successful call that produced results."""
        return cls(status=ResultStatus.OK, message=message, data=data)

    @classmethod
    def empty(cls, message: str, *, attempted: str) -> ToolResultEnvelope:
        """A successful call that matched nothing. Deliberately not an error."""
        return cls(status=ResultStatus.EMPTY, message=message, attempted=attempted)

    @classmethod
    def failed(
        cls,
        message: str,
        *,
        category: ErrorCategory,
        attempted: str,
        detail: dict[str, Any] | None = None,
        retry_after_seconds: int | None = None,
    ) -> ToolResultEnvelope:
        """A failed call, categorised so the caller can decide about retrying."""
        return cls(
            status=ResultStatus.ERROR,
            message=message,
            error_category=category,
            is_retryable=is_retryable_for(category),
            attempted=attempted,
            retry_after_seconds=retry_after_seconds,
            detail=detail or {},
        )

    def to_mcp_payload(self) -> dict[str, Any]:
        """Render as an MCP ``CallToolResult``.

        ``isError`` is the flag MCP defines; the category, the retry hint and
        what was attempted ride in ``_meta``, where a client can read them
        without parsing the human-readable text.
        """
        payload: dict[str, Any] = {
            "isError": self.status is ResultStatus.ERROR,
            "content": [{"type": "text", "text": self.message}],
            "_meta": {
                "status": self.status.value,
                "isRetryable": self.is_retryable,
                "attempted": self.attempted,
            },
        }
        if self.error_category is not None:
            payload["_meta"]["errorCategory"] = self.error_category.value
        if self.retry_after_seconds is not None:
            payload["_meta"]["retryAfterSeconds"] = self.retry_after_seconds
        if self.data is not None:
            payload["_meta"]["data"] = self.data
        if self.detail:
            payload["_meta"]["detail"] = self.detail
        return payload


__all__ = [
    "ErrorCategory",
    "ResultStatus",
    "ToolResultEnvelope",
    "categorise_exception",
    "is_retryable_for",
]
