"""Submitting a batch and correlating what comes back.

The whole service exists to make one thing impossible: reading results
positionally. ``collect`` returns a dict keyed by ``custom_id``, and the failed
ids come back separately so a partial failure is repaired by resubmitting only
what failed rather than re-running — and re-paying for — the successes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_starter_demo.domain.batch.requests import (
    build_batch,
    index_results_by_custom_id,
    resubmittable,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.application.ports import BatchClient
    from agent_starter_demo.domain.batch.requests import BatchRequest, BatchResultItem


@dataclass(frozen=True, slots=True)
class BatchOutcome:
    """Collected batch results, keyed rather than ordered."""

    by_custom_id: dict[str, BatchResultItem] = field(default_factory=dict)
    failed_ids: tuple[str, ...] = field(default_factory=tuple)

    @property
    def all_succeeded(self) -> bool:
        """True when nothing needs resubmitting."""
        return not self.failed_ids


class BatchService:
    """Submits batches and collects their results by ``custom_id``."""

    def __init__(self, client: BatchClient) -> None:
        self._client = client

    def submit(self, requests: Sequence[BatchRequest]) -> str:
        """Validate and submit a batch, returning its id.

        Raises:
            ValueError: if the batch is empty or any ``custom_id`` repeats.
        """
        return self._client.submit(build_batch(requests))

    def collect(self, batch_id: str) -> BatchOutcome:
        """Collect results, keyed by ``custom_id`` and never by position.

        Raises:
            ValueError: if two results share a ``custom_id``.
        """
        results = list(self._client.results(batch_id))
        return BatchOutcome(
            by_custom_id=index_results_by_custom_id(results),
            failed_ids=resubmittable(results),
        )

    def resubmit_failures(
        self,
        original: Sequence[BatchRequest],
        outcome: BatchOutcome,
    ) -> str | None:
        """Resubmit only the requests that failed.

        Returns ``None`` when there is nothing to resubmit, so a caller can
        branch without inspecting the outcome twice.
        """
        if outcome.all_succeeded:
            return None
        failed = set(outcome.failed_ids)
        retry = [request for request in original if request.custom_id in failed]
        return self._client.submit(build_batch(retry))


__all__ = ["BatchOutcome", "BatchService"]
