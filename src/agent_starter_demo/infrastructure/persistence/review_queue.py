"""The human review queue.

Deliberately in-memory. A durable queue is a database decision that depends on
how the surrounding system already stores things, and guessing at it here would
be the speculative generality ``ports.py`` warns about. What matters for the
teaching case is the contract: items go in with a stated reason, and come out
only when a person has ruled on them.

Resolution is append-only. A resolved item keeps its decision rather than being
deleted, because "who accepted this and why" is exactly the trail a calibration
review needs later.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent_starter_demo.domain.evidence.confidence import (
        ReviewDecision,
        ReviewItem,
    )


class InMemoryReviewQueue:
    """Queued items and their resolutions, in process memory."""

    def __init__(self) -> None:
        self._items: dict[str, ReviewItem] = {}
        self._decisions: dict[str, ReviewDecision] = {}

    def enqueue(self, item: ReviewItem) -> str:
        """Queue an item for a human, returning its id.

        Re-queuing the same id replaces the item, which is what a re-extraction
        of the same field should do.
        """
        self._items[item.item_id] = item
        logger.debug("Queued for review: %s (%s)", item.item_id, item.reason)
        return item.item_id

    def pending(self) -> list[ReviewItem]:
        """Items still waiting on a person, oldest first."""
        return [
            item
            for item_id, item in self._items.items()
            if item_id not in self._decisions
        ]

    def resolve(self, item_id: str, decision: ReviewDecision) -> None:
        """Record a human's verdict.

        Raises:
            KeyError: if the item was never queued.
        """
        if item_id not in self._items:
            raise KeyError(f"No queued review item '{item_id}'.")
        self._decisions[item_id] = decision

    def decision_for(self, item_id: str) -> ReviewDecision | None:
        """Return a recorded verdict, for calibration and audit."""
        return self._decisions.get(item_id)

    def resolved(self) -> list[tuple[ReviewItem, ReviewDecision]]:
        """Every item that has been ruled on, with its verdict.

        This is the labelled set confidence thresholds should be calibrated
        against; see ``domain/evidence/confidence.py``.
        """
        return [
            (self._items[item_id], decision)
            for item_id, decision in self._decisions.items()
        ]


__all__ = ["InMemoryReviewQueue"]
