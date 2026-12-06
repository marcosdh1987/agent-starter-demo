"""Multi-pass review, and the independence rule.

Self-review is weaker than it looks. The instance that wrote the code still holds
the reasoning that produced it, and that reasoning is exactly what would have to
be doubted to find the bug. It reliably re-derives why the code is correct.
``assert_independent`` makes that a raised exception rather than a footnote.

Two passes, not one. A per-file pass reads each file closely; a cross-file pass
looks only at how they fit together. Merging them into a single review of
everything dilutes attention across both jobs and does neither well.

Severity filtering is the other trap. Telling a reviewer to "only report
high-severity issues" measurably lowers recall: it finds the same bugs and then
declines to mention them. Collect everything with a confidence and a severity,
and filter afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Severity(str, Enum):
    """How much a finding matters."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class PassKind(str, Enum):
    """What a review pass is looking at."""

    PER_FILE = "per_file"
    CROSS_FILE = "cross_file"


class SelfReviewError(RuntimeError):
    """Raised when a reviewer would be reviewing its own output."""


def assert_independent(author_id: str, reviewer_id: str) -> None:
    """Refuse a review by the instance that produced the work.

    Raises:
        SelfReviewError: when author and reviewer are the same instance.
        ValueError: when either identifier is blank.
    """
    if not author_id.strip() or not reviewer_id.strip():
        raise ValueError("Both an author and a reviewer id are required.")
    if author_id == reviewer_id:
        raise SelfReviewError(
            f"Instance '{author_id}' cannot review its own output: it still holds "
            "the reasoning that produced it. Use a fresh instance."
        )


@dataclass(frozen=True, slots=True)
class Finding:
    """One review finding, with the metadata a downstream filter needs."""

    file: str
    line: int
    severity: Severity
    summary: str
    confidence: float = 1.0
    detected_pattern: str = ""
    """Which cue triggered it -- for analysing false positives by pattern."""

    def __post_init__(self) -> None:
        """Keep the finding addressable and its confidence a proportion."""
        if self.line < 1:
            raise ValueError(f"Line numbers start at 1, got {self.line}.")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be in [0, 1], got {self.confidence}.")

    @property
    def key(self) -> tuple[str, int, str]:
        """Identity for de-duplication across passes."""
        return (self.file, self.line, self.summary)


@dataclass(frozen=True, slots=True)
class ReviewPass:
    """One planned pass over some subset of the changed files."""

    kind: PassKind
    files: tuple[str, ...]
    reviewer_id: str


@dataclass(frozen=True, slots=True)
class ReviewPlan:
    """The full plan: a pass per file, plus one integration pass."""

    passes: tuple[ReviewPass, ...] = field(default_factory=tuple)

    @property
    def cross_file_passes(self) -> tuple[ReviewPass, ...]:
        """The integration passes in this plan."""
        return tuple(p for p in self.passes if p.kind is PassKind.CROSS_FILE)


def build_review_plan(
    files: tuple[str, ...],
    *,
    author_id: str,
    reviewer_id: str,
) -> ReviewPlan:
    """Plan a per-file pass for each file, plus one cross-file pass.

    A single changed file gets no integration pass -- there is nothing to
    integrate, and a second pass over the same file is just a re-read.

    Raises:
        SelfReviewError: if the reviewer wrote the code.
        ValueError: if there are no files to review.
    """
    assert_independent(author_id, reviewer_id)
    if not files:
        raise ValueError("A review plan needs at least one file.")

    passes = [
        ReviewPass(kind=PassKind.PER_FILE, files=(name,), reviewer_id=reviewer_id)
        for name in files
    ]
    if len(files) > 1:
        passes.append(
            ReviewPass(kind=PassKind.CROSS_FILE, files=files, reviewer_id=reviewer_id)
        )
    return ReviewPlan(passes=tuple(passes))


def merge_findings(*groups: tuple[Finding, ...]) -> tuple[Finding, ...]:
    """Merge findings from several passes, keeping the most confident duplicate.

    Passes overlap by design, so the same issue arrives more than once. Keeping
    the highest-confidence version preserves the best-evidenced wording.
    """
    best: dict[tuple[str, int, str], Finding] = {}
    for group in groups:
        for finding in group:
            existing = best.get(finding.key)
            if existing is None or finding.confidence > existing.confidence:
                best[finding.key] = finding
    return tuple(best.values())


def filter_by_severity(
    findings: tuple[Finding, ...],
    minimum: Severity,
) -> tuple[Finding, ...]:
    """Filter findings *after* collection, never during it."""
    order = [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
    cutoff = order.index(minimum)
    return tuple(f for f in findings if order.index(f.severity) >= cutoff)


__all__ = [
    "Finding",
    "PassKind",
    "ReviewPass",
    "ReviewPlan",
    "SelfReviewError",
    "Severity",
    "assert_independent",
    "build_review_plan",
    "filter_by_severity",
    "merge_findings",
]
