"""Field-level confidence, routing, and stratified sampling.

An aggregate accuracy figure hides exactly what you need to know. "97% accurate"
can mean 99% on invoices and 62% on handwritten receipts, and the average will
never tell you which. Two habits fix that, and both are here:

- **Route per field, not per document.** One low-confidence total on an otherwise
  clean extraction should send that field to a human, not the whole document.
- **Sample by stratum.** Random sampling over everything mostly re-checks the
  easy majority. Sampling within each document type surfaces the segment that is
  quietly failing.

``stratified_sample`` seeds its own ``random.Random`` so results are reproducible
-- an audit you cannot re-run is not an audit.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class ReviewRoute(str, Enum):
    """Where an extracted field should go next."""

    AUTO_ACCEPT = "auto_accept"
    HUMAN_REVIEW = "human_review"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class ConfidenceThresholds:
    """The two cut points that define the three routes.

    Calibrate these against a labelled validation set. Numbers chosen by
    intuition tend to auto-accept a band that is quietly wrong.
    """

    auto_accept_at: float = 0.95
    reject_below: float = 0.40

    def __post_init__(self) -> None:
        """Keep the thresholds ordered and inside the unit interval."""
        for name, value in (
            ("auto_accept_at", self.auto_accept_at),
            ("reject_below", self.reject_below),
        ):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be in [0, 1], got {value}.")
        if self.reject_below >= self.auto_accept_at:
            raise ValueError(
                f"reject_below ({self.reject_below}) must be under "
                f"auto_accept_at ({self.auto_accept_at})."
            )


def route(confidence: float, thresholds: ConfidenceThresholds) -> ReviewRoute:
    """Route one field by its confidence score.

    The boundaries are inclusive at the top: a score exactly at
    ``auto_accept_at`` is accepted, and one exactly at ``reject_below`` is
    reviewed rather than rejected.

    Raises:
        ValueError: if ``confidence`` is outside ``[0, 1]``.
    """
    if not 0.0 <= confidence <= 1.0:
        raise ValueError(f"confidence must be in [0, 1], got {confidence}.")
    if confidence >= thresholds.auto_accept_at:
        return ReviewRoute.AUTO_ACCEPT
    if confidence < thresholds.reject_below:
        return ReviewRoute.REJECT
    return ReviewRoute.HUMAN_REVIEW


@dataclass(frozen=True, slots=True)
class FieldConfidence:
    """One extracted field and how sure the extractor was."""

    field: str
    value: str
    confidence: float
    source_is_ambiguous: bool = False
    """Set when the source text itself was unclear, regardless of the score."""


def route_fields(
    fields: Sequence[FieldConfidence],
    thresholds: ConfidenceThresholds,
) -> dict[str, ReviewRoute]:
    """Route every field independently.

    An ambiguous source always goes to a human, whatever the score says: high
    confidence in a reading of unclear text is confidence in a guess.
    """
    routed: dict[str, ReviewRoute] = {}
    for entry in fields:
        if entry.source_is_ambiguous:
            routed[entry.field] = ReviewRoute.HUMAN_REVIEW
        else:
            routed[entry.field] = route(entry.confidence, thresholds)
    return routed


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """One field routed to a human, with the context needed to judge it."""

    item_id: str
    document_id: str
    field: str
    value: str
    confidence: float
    reason: str

    def __post_init__(self) -> None:
        """A queued item must be identifiable and explain why it is queued."""
        if not self.item_id.strip():
            raise ValueError("A review item needs an id.")
        if not self.reason.strip():
            raise ValueError(
                f"Item '{self.item_id}' must say why a human is being asked."
            )


class ReviewVerdict(str, Enum):
    """What the human decided."""

    ACCEPTED = "accepted"
    CORRECTED = "corrected"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    """A human's resolution of one queued item.

    A correction that does not supply the corrected value is not a correction,
    so the two fields are validated together.
    """

    verdict: ReviewVerdict
    corrected_value: str | None = None
    note: str = ""

    def __post_init__(self) -> None:
        """Keep the verdict and the corrected value consistent."""
        if self.verdict is ReviewVerdict.CORRECTED and self.corrected_value is None:
            raise ValueError("A CORRECTED verdict must supply the corrected value.")
        if self.verdict is not ReviewVerdict.CORRECTED and self.corrected_value:
            raise ValueError(
                f"A {self.verdict.value} verdict must not supply a corrected value."
            )


T = TypeVar("T")


def stratified_sample(
    population: Mapping[str, Sequence[T]],
    *,
    per_stratum: int,
    seed: int,
) -> dict[str, tuple[T, ...]]:
    """Draw a reproducible sample from within each stratum.

    A stratum smaller than ``per_stratum`` is returned whole rather than
    padded -- under-sampling a small segment is better than pretending it was
    sampled more heavily than it was.

    Raises:
        ValueError: if ``per_stratum`` is not positive.
    """
    if per_stratum < 1:
        raise ValueError(f"per_stratum must be at least 1, got {per_stratum}.")

    # Deterministic by design: an audit sample you cannot re-run is not an audit.
    rng = random.Random(seed)
    sampled: dict[str, tuple[T, ...]] = {}
    for stratum in sorted(population):
        items = list(population[stratum])
        if len(items) <= per_stratum:
            sampled[stratum] = tuple(items)
        else:
            sampled[stratum] = tuple(rng.sample(items, per_stratum))
    return sampled


__all__ = [
    "ConfidenceThresholds",
    "FieldConfidence",
    "ReviewDecision",
    "ReviewItem",
    "ReviewRoute",
    "ReviewVerdict",
    "route",
    "route_fields",
    "stratified_sample",
]
