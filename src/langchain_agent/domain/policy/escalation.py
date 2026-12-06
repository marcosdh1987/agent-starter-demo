"""When to hand a conversation to a human, and what to hand over.

Three triggers justify escalation, and the exam is specific about them: the user
explicitly asked for a person, policy is silent or ambiguous on the request, or
the agent cannot make progress. The first is unconditional — an explicit request
is honoured immediately, without one more attempt to resolve the issue, because
"let me try once more" is precisely what the user just declined.

Two tempting signals are *not* triggers. Sentiment reads frustration, not
complexity: an angry user with a simple password reset does not need a human. A
model's self-rated confidence is not calibrated against difficulty either. Both
appear in ``UNRELIABLE_PROXIES`` so that "do not escalate on sentiment" is an
assertion rather than a footnote.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final


class EscalationTrigger(str, Enum):
    """Why a conversation is being handed to a human."""

    EXPLICIT_REQUEST = "explicit_request"
    POLICY_GAP = "policy_gap"
    NO_PROGRESS = "no_progress"


UNRELIABLE_PROXIES: Final[frozenset[str]] = frozenset(
    {"sentiment", "self_rated_confidence", "message_length", "tone"}
)
"""Signals that correlate with frustration, not with case complexity."""


def is_reliable_trigger(signal: str) -> bool:
    """Whether a signal is a sound basis for escalating."""
    return signal.strip().lower() not in UNRELIABLE_PROXIES


@dataclass(frozen=True, slots=True)
class EscalationDecision:
    """Whether to escalate, and the structured handoff if so."""

    should_escalate: bool
    trigger: EscalationTrigger | None = None
    summary: str = ""

    def __post_init__(self) -> None:
        """An escalation must name its trigger."""
        if self.should_escalate and self.trigger is None:
            raise ValueError("An escalation must name its trigger.")
        if not self.should_escalate and self.trigger is not None:
            raise ValueError("A non-escalation must not name a trigger.")


def evaluate_escalation(
    *,
    user_requested_human: bool,
    policy_covers_request: bool,
    failed_attempts: int,
    attempt_limit: int = 2,
) -> EscalationDecision:
    """Decide whether this conversation needs a human.

    An explicit request short-circuits: it is honoured before any other check,
    and without one more attempt to resolve the issue first.

    Raises:
        ValueError: if ``failed_attempts`` is negative or ``attempt_limit`` < 1.
    """
    if failed_attempts < 0:
        raise ValueError(f"failed_attempts cannot be {failed_attempts}.")
    if attempt_limit < 1:
        raise ValueError(f"attempt_limit must be at least 1, got {attempt_limit}.")

    if user_requested_human:
        return EscalationDecision(
            should_escalate=True,
            trigger=EscalationTrigger.EXPLICIT_REQUEST,
            summary="The user asked for a human; honoured without further attempts.",
        )
    if not policy_covers_request:
        return EscalationDecision(
            should_escalate=True,
            trigger=EscalationTrigger.POLICY_GAP,
            summary="Policy is silent or ambiguous for this request.",
        )
    if failed_attempts >= attempt_limit:
        return EscalationDecision(
            should_escalate=True,
            trigger=EscalationTrigger.NO_PROGRESS,
            summary=f"No progress after {failed_attempts} attempts.",
        )
    return EscalationDecision(should_escalate=False)


@dataclass(frozen=True, slots=True)
class Handoff:
    """The structured summary a human receives.

    A handoff that says "customer is upset about their order" forces the human to
    redo the whole investigation. Naming the case, the ask, what was tried, and
    what is recommended is what makes the transfer worth anything.
    """

    case_id: str
    trigger: EscalationTrigger
    customer_request: str
    steps_taken: tuple[str, ...]
    recommended_action: str

    def render(self) -> str:
        """Render the handoff as text a human can read at a glance."""
        steps = (
            "\n".join(f"  {n}. {step}" for n, step in enumerate(self.steps_taken, 1))
            or "  (none)"
        )
        return (
            f"Case: {self.case_id}\n"
            f"Escalated because: {self.trigger.value}\n"
            f"Customer asked for: {self.customer_request}\n"
            f"Already attempted:\n{steps}\n"
            f"Recommended: {self.recommended_action}"
        )


__all__ = [
    "UNRELIABLE_PROXIES",
    "EscalationDecision",
    "EscalationTrigger",
    "Handoff",
    "evaluate_escalation",
    "is_reliable_trigger",
]
