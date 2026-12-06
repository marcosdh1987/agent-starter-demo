"""The validate-and-retry loop for structured extraction.

The policy lives in ``domain/extraction/validation.py``; this is the loop that
applies it. Splitting them this way means the interesting behaviour — that a
schema-valid but arithmetically wrong extraction triggers exactly one targeted
retry, and that an unrecoverable gap triggers none — is testable against a fake
extractor with no model in the process.

Every attempt is kept, not just the last one. When the loop gives up, the caller
needs to see what was tried in order to decide between human review and a
different document.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_starter_demo.domain.extraction.schemas import InvoiceExtraction
from agent_starter_demo.domain.extraction.validation import (
    decide_retry,
    validate_invoice,
)

if TYPE_CHECKING:
    from agent_starter_demo.application.ports import StructuredExtractor
    from agent_starter_demo.domain.extraction.schemas import ExtractionAttempt
    from agent_starter_demo.domain.extraction.validation import ValidationIssue


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    """The end state of an extraction, successful or not."""

    extraction: InvoiceExtraction | None
    issues: tuple[ValidationIssue, ...] = field(default_factory=tuple)
    attempts: tuple[ExtractionAttempt, ...] = field(default_factory=tuple)
    stopped_because: str = ""

    @property
    def succeeded(self) -> bool:
        """True when an extraction survived both schema and semantic checks."""
        return self.extraction is not None and not self.issues

    @property
    def needs_human(self) -> bool:
        """True when the loop stopped with problems it cannot fix."""
        return not self.succeeded


class ExtractionService:
    """Runs extraction until it is correct, or until retrying stops helping."""

    def __init__(
        self,
        extractor: StructuredExtractor,
        *,
        max_attempts: int = 3,
    ) -> None:
        if max_attempts < 1:
            raise ValueError(f"max_attempts must be at least 1, got {max_attempts}.")
        self._extractor = extractor
        self._max_attempts = max_attempts

    def extract(self, *, instructions: str, document: str) -> ExtractionOutcome:
        """Extract, validate, and retry with specific feedback where useful."""
        attempts: list[ExtractionAttempt] = []
        prompt = instructions

        for attempt_number in range(1, self._max_attempts + 1):
            attempt = self._extractor.extract(
                instructions=prompt,
                document=document,
                schema=InvoiceExtraction,
            )
            attempts.append(attempt)

            if not attempt.conforms:
                # A schema violation is still worth feeding back, but it is not a
                # semantic issue, so it does not go through validate_invoice.
                if attempt_number >= self._max_attempts:
                    return ExtractionOutcome(
                        extraction=None,
                        attempts=tuple(attempts),
                        stopped_because=(
                            "The output never satisfied the schema; last errors: "
                            + "; ".join(attempt.schema_errors)
                        ),
                    )
                prompt = self._schema_retry_prompt(instructions, attempt)
                continue

            # Narrowed by .conforms above; the assert is for the type checker.
            assert attempt.parsed is not None
            issues = validate_invoice(attempt.parsed)
            decision = decide_retry(
                issues,
                attempts_made=attempt_number,
                max_attempts=self._max_attempts,
            )

            if not decision.should_retry:
                return ExtractionOutcome(
                    extraction=attempt.parsed,
                    issues=issues,
                    attempts=tuple(attempts),
                    stopped_because=decision.reason,
                )

            prompt = f"{instructions}\n\n{decision.feedback}"

        # Unreachable in practice: decide_retry stops at the attempt budget.
        return ExtractionOutcome(
            extraction=None,
            attempts=tuple(attempts),
            stopped_because="Attempt budget exhausted.",
        )

    @staticmethod
    def _schema_retry_prompt(instructions: str, attempt: ExtractionAttempt) -> str:
        """Compose feedback for output that did not fit the schema at all."""
        errors = "\n".join(f"  - {error}" for error in attempt.schema_errors)
        return (
            f"{instructions}\n\n"
            "The previous output did not match the required schema:\n"
            f"{errors}\n"
            "Return only data matching the schema exactly."
        )


__all__ = ["ExtractionOutcome", "ExtractionService"]
