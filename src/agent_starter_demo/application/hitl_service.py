"""Routing work to humans: by field confidence, and by escalation trigger.

Two entry points, one queue. Extraction routes individual *fields* — one weak
total on an otherwise clean invoice sends that field for review, not the whole
document. Conversation routes whole *cases*, when the user asked for a person,
policy is silent, or the agent has stopped making progress.

Both refuse to guess. A field whose source text was unclear goes to a human even
when the model scored it highly, because confidence in a reading of unclear text
is confidence in a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_starter_demo.domain.evidence.confidence import (
    ConfidenceThresholds,
    ReviewItem,
    ReviewRoute,
    route_fields,
)
from agent_starter_demo.domain.policy.escalation import evaluate_escalation

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.application.ports import HumanReviewQueue
    from agent_starter_demo.domain.evidence.confidence import (
        FieldConfidence,
        ReviewDecision,
    )
    from agent_starter_demo.domain.policy.escalation import EscalationDecision


@dataclass(frozen=True, slots=True)
class RoutingSummary:
    """What happened to a document's fields."""

    auto_accepted: tuple[str, ...] = ()
    queued: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()

    @property
    def needs_attention(self) -> bool:
        """True when anything did not clear automatically."""
        return bool(self.queued or self.rejected)


class HitlService:
    """Decides what a human sees, and puts it in front of them."""

    def __init__(
        self,
        queue: HumanReviewQueue,
        *,
        thresholds: ConfidenceThresholds | None = None,
    ) -> None:
        self._queue = queue
        self._thresholds = thresholds or ConfidenceThresholds()

    def route_extraction(
        self,
        document_id: str,
        fields: Sequence[FieldConfidence],
    ) -> RoutingSummary:
        """Route each field independently and queue the ones needing a human."""
        routed = route_fields(fields, self._thresholds)
        by_name = {entry.field: entry for entry in fields}

        accepted: list[str] = []
        queued: list[str] = []
        rejected: list[str] = []

        for name, destination in routed.items():
            entry = by_name[name]
            if destination is ReviewRoute.AUTO_ACCEPT:
                accepted.append(name)
                continue

            self._queue.enqueue(
                ReviewItem(
                    item_id=f"{document_id}:{name}",
                    document_id=document_id,
                    field=name,
                    value=entry.value,
                    confidence=entry.confidence,
                    reason=self._reason_for(entry, destination),
                )
            )
            if destination is ReviewRoute.REJECT:
                rejected.append(name)
            else:
                queued.append(name)

        return RoutingSummary(
            auto_accepted=tuple(accepted),
            queued=tuple(queued),
            rejected=tuple(rejected),
        )

    def route_conversation(
        self,
        case_id: str,
        *,
        user_requested_human: bool,
        policy_covers_request: bool,
        failed_attempts: int,
    ) -> EscalationDecision:
        """Escalate a whole case when a trigger fires, and queue it if so."""
        decision = evaluate_escalation(
            user_requested_human=user_requested_human,
            policy_covers_request=policy_covers_request,
            failed_attempts=failed_attempts,
        )
        if decision.should_escalate:
            # evaluate_escalation guarantees a trigger when it escalates.
            assert decision.trigger is not None
            self._queue.enqueue(
                ReviewItem(
                    item_id=f"{case_id}:escalation",
                    document_id=case_id,
                    field="conversation",
                    value=decision.summary,
                    confidence=0.0,
                    reason=f"Escalation trigger: {decision.trigger.value}.",
                )
            )
        return decision

    def resolve(self, item_id: str, decision: ReviewDecision) -> None:
        """Record a human's verdict on a queued item."""
        self._queue.resolve(item_id, decision)

    def pending(self) -> list[ReviewItem]:
        """Everything still waiting on a person."""
        return self._queue.pending()

    @staticmethod
    def _reason_for(entry: FieldConfidence, destination: ReviewRoute) -> str:
        if entry.source_is_ambiguous:
            return "The source text was ambiguous, whatever the score suggests."
        if destination is ReviewRoute.REJECT:
            return f"Confidence {entry.confidence:.2f} is below the reject floor."
        return f"Confidence {entry.confidence:.2f} is short of auto-accept."


__all__ = ["HitlService", "RoutingSummary"]
