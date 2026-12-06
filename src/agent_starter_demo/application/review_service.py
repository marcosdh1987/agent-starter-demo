"""Multi-pass review, run by an instance that did not write the code.

``build_review_plan`` refuses a self-review, so this service cannot be
constructed into an arrangement where the author reviews itself. That is the
point: the guarantee is structural rather than a convention someone remembers.

Findings are collected without a severity filter and merged afterwards. Asking a
reviewer to report only high-severity issues measurably lowers recall — it finds
the same bugs and declines to mention them — so filtering is the caller's step,
via ``domain/review/passes.filter_by_severity``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_starter_demo.domain.orchestration.agents import SubagentTask
from agent_starter_demo.domain.review.passes import (
    PassKind,
    build_review_plan,
    merge_findings,
)

if TYPE_CHECKING:
    from agent_starter_demo.application.ports import SubagentRunner
    from agent_starter_demo.domain.review.passes import Finding, ReviewPlan

_PER_FILE_INSTRUCTION = (
    "Review this file on its own. Report every issue you find, including ones "
    "you are uncertain about or consider low-severity; a separate step will "
    "rank them. For each finding give the line, a one-line summary, a severity, "
    "and your confidence."
)
_CROSS_FILE_INSTRUCTION = (
    "Review how these files fit together: data flow across boundaries, "
    "contracts that no longer match, and behaviour that is only wrong in "
    "combination. Ignore issues local to a single file; those are covered."
)


class ReviewService:
    """Plans and runs per-file and cross-file review passes."""

    def __init__(
        self,
        runner: SubagentRunner,
        *,
        parse_findings: object = None,
    ) -> None:
        self._runner = runner
        self._parse_findings = parse_findings

    def review(
        self,
        files: tuple[str, ...],
        *,
        author_id: str,
        reviewer_id: str,
        sources: dict[str, str] | None = None,
    ) -> tuple[ReviewPlan, tuple[str, ...]]:
        """Run every pass in the plan and return it with the raw outputs.

        Parsing model output into :class:`Finding` objects belongs to the
        adapter that knows the output format, so this returns the raw text and
        the plan that produced it.

        Raises:
            SelfReviewError: if the reviewer wrote the code.
            ValueError: if there are no files to review.
        """
        plan = build_review_plan(files, author_id=author_id, reviewer_id=reviewer_id)
        payloads = sources or {}

        tasks = [
            SubagentTask(
                agent=review_pass.reviewer_id,
                instruction=(
                    _PER_FILE_INSTRUCTION
                    if review_pass.kind is PassKind.PER_FILE
                    else _CROSS_FILE_INSTRUCTION
                ),
                payload=self._payload_for(review_pass.files, payloads),
            )
            for review_pass in plan.passes
        ]

        results = self._runner.run_parallel(tasks)
        return plan, tuple(result.output for result in results)

    @staticmethod
    def _payload_for(files: tuple[str, ...], sources: dict[str, str]) -> str:
        """Assemble the source text a pass needs, labelled by file."""
        return "\n\n".join(
            f"--- {name} ---\n{sources.get(name, '(source not supplied)')}"
            for name in files
        )

    @staticmethod
    def consolidate(*groups: tuple[Finding, ...]) -> tuple[Finding, ...]:
        """Merge findings across passes, keeping the best-evidenced duplicate."""
        return merge_findings(*groups)


__all__ = ["ReviewService"]
