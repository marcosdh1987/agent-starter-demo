"""Batch requests and the ``custom_id`` correlation rule.

Batch results come back in **any order**. Keying them by position is the bug this
module exists to prevent: it works in testing, where the batch is small and the
results happen to arrive in order, and silently mis-attributes every result in
production.

``custom_id`` is the only safe key, which makes uniqueness a hard requirement
rather than a nicety -- two requests sharing an id are indistinguishable on the
way back.

The constraints in ``BATCH_CONSTRAINTS`` decide whether a workload belongs in a
batch at all. No latency guarantee rules out anything blocking a merge or a user;
no multi-turn tool calling rules out agentic loops.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

BATCH_CONSTRAINTS: Final[Mapping[str, Any]] = {
    "cost_multiplier": 0.5,
    "max_window_hours": 24,
    "latency_guarantee": False,
    "supports_multi_turn_tool_calling": False,
}


class BatchResultStatus(str, Enum):
    """How one request in a batch ended."""

    SUCCEEDED = "succeeded"
    ERRORED = "errored"
    CANCELED = "canceled"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class BatchRequest:
    """One request in a batch, carrying its correlation key."""

    custom_id: str
    prompt: str
    metadata: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        """A request without a usable key cannot be correlated on the way back."""
        if not self.custom_id.strip():
            raise ValueError("A batch request needs a non-empty custom_id.")


@dataclass(frozen=True, slots=True)
class BatchResultItem:
    """One result, identified by the id its request carried."""

    custom_id: str
    status: BatchResultStatus
    content: str = ""
    error: str = ""

    @property
    def is_resubmittable(self) -> bool:
        """Whether re-sending this one request is the right recovery.

        A batch that half-failed is repaired by resubmitting the failures, not by
        re-running the whole batch and paying for the successes twice.
        """
        return self.status in {
            BatchResultStatus.ERRORED,
            BatchResultStatus.EXPIRED,
        }


def build_batch(requests: Sequence[BatchRequest]) -> tuple[BatchRequest, ...]:
    """Validate a batch before submission.

    Raises:
        ValueError: if the batch is empty or any ``custom_id`` repeats.
    """
    if not requests:
        raise ValueError("A batch needs at least one request.")

    seen: set[str] = set()
    for request in requests:
        if request.custom_id in seen:
            raise ValueError(
                f"Duplicate custom_id '{request.custom_id}': results could not "
                "be correlated back to their requests."
            )
        seen.add(request.custom_id)
    return tuple(requests)


def index_results_by_custom_id(
    results: Iterable[BatchResultItem],
) -> dict[str, BatchResultItem]:
    """Key results by ``custom_id``, order-independently.

    Raises:
        ValueError: if two results share an id.
    """
    indexed: dict[str, BatchResultItem] = {}
    for result in results:
        if result.custom_id in indexed:
            raise ValueError(f"Duplicate result for custom_id '{result.custom_id}'.")
        indexed[result.custom_id] = result
    return indexed


def resubmittable(results: Iterable[BatchResultItem]) -> tuple[str, ...]:
    """Return the ids worth resubmitting, in encounter order."""
    return tuple(result.custom_id for result in results if result.is_resubmittable)


def suits_batch_processing(*, blocks_a_person: bool, needs_tool_loop: bool) -> bool:
    """Whether a workload fits the Batch API's constraints.

    Blocking work fails on the missing latency guarantee; an agentic loop fails
    on the absent multi-turn tool calling.
    """
    return not blocks_a_person and not needs_tool_loop


__all__ = [
    "BATCH_CONSTRAINTS",
    "BatchRequest",
    "BatchResultItem",
    "BatchResultStatus",
    "build_batch",
    "index_results_by_custom_id",
    "resubmittable",
    "suits_batch_processing",
]
