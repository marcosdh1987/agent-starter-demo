"""Preconditions: refusing a tool call the conversation has not earned.

The exam's sharpest distinction in Domain 1 is between *programmatic enforcement*
and *prompt guidance*. Telling the model "always verify the customer before
issuing a refund" is guidance: it usually works. A precondition that refuses
``process_refund`` until ``get_customer`` has returned a verified id is
enforcement: it always works, including when the model is confused, jailbroken,
or simply unlucky.

The engine below is a pure function of the tool name, its arguments, and the
facts established so far. It never calls a model and never performs the call it
is judging -- that separation is what makes the guarantee auditable.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from langchain_agent.domain.tools.errors import ErrorCategory


class HookOutcome(str, Enum):
    """What the enforcement layer should do with a pending tool call."""

    ALLOW = "allow"
    DENY = "deny"
    NORMALIZE = "normalize"
    """Allow, but with the arguments rewritten first."""


@dataclass(frozen=True, slots=True)
class HookDecision:
    """The verdict on one pending tool call."""

    outcome: HookOutcome
    reason: str = ""
    arguments: Mapping[str, Any] | None = None
    """Rewritten arguments; only meaningful for ``NORMALIZE``."""

    escalate_to: str | None = None
    """The tool to redirect to when a denial should become a handoff."""

    category: ErrorCategory = ErrorCategory.BUSINESS
    """How a denial should be reported to the model.

    A policy refusal is ``BUSINESS`` (the rule applies every time; not
    retryable), but a denial caused by malformed arguments is ``VALIDATION`` —
    the model can fix the input and resubmit, and the envelope should say so.
    """

    def __post_init__(self) -> None:
        """A denial or a rewrite has to say why, or what to."""
        if self.outcome is HookOutcome.DENY and not self.reason:
            raise ValueError("A denial must carry a reason the model can act on.")
        if self.outcome is HookOutcome.NORMALIZE and self.arguments is None:
            raise ValueError("A NORMALIZE decision must carry rewritten arguments.")


@dataclass(frozen=True, slots=True)
class Precondition:
    """A tool call that may not happen until some fact is established."""

    tool: str
    requires_fact: str
    reason: str
    escalate_to: str | None = None


@dataclass(frozen=True, slots=True)
class ThresholdRule:
    """A ceiling on a numeric argument, above which the call is refused.

    This is the "block refunds above 500" rule. Note that it denies rather than
    clamps: silently reducing a refund to the limit would be a policy decision
    the caller never made.
    """

    tool: str
    argument: str
    maximum: float
    reason: str
    escalate_to: str | None = None


Normalizer = Callable[[Mapping[str, Any]], Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class PolicyEngine:
    """Evaluates pending tool calls against preconditions and thresholds.

    Evaluation order is deliberate: preconditions first, then thresholds, then
    normalizers. A call that fails a precondition is never checked against a
    threshold, because the arguments of a call that should not happen at all are
    not worth arguing about.
    """

    preconditions: tuple[Precondition, ...] = field(default_factory=tuple)
    thresholds: tuple[ThresholdRule, ...] = field(default_factory=tuple)
    normalizers: Mapping[str, Normalizer] = field(default_factory=dict)

    def decide(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        established_facts: Sequence[str],
    ) -> HookDecision:
        """Judge one pending call.

        Args:
            tool: The tool the model wants to call.
            arguments: The arguments it proposes.
            established_facts: Fact names already satisfied this session.
        """
        facts = set(established_facts)

        for rule in self.preconditions:
            if rule.tool == tool and rule.requires_fact not in facts:
                return HookDecision(
                    outcome=HookOutcome.DENY,
                    reason=rule.reason,
                    escalate_to=rule.escalate_to,
                )

        for threshold in self.thresholds:
            if threshold.tool != tool:
                continue
            raw = arguments.get(threshold.argument)
            if raw is None:
                continue
            if not isinstance(raw, int | float):
                return HookDecision(
                    outcome=HookOutcome.DENY,
                    reason=(
                        f"'{threshold.argument}' must be numeric to check the "
                        f"limit, got {type(raw).__name__}."
                    ),
                    # Malformed input, not a policy verdict: the model can fix
                    # the argument and resubmit, and the category says so.
                    category=ErrorCategory.VALIDATION,
                )
            if float(raw) > threshold.maximum:
                return HookDecision(
                    outcome=HookOutcome.DENY,
                    reason=threshold.reason,
                    escalate_to=threshold.escalate_to,
                )

        normalizer = self.normalizers.get(tool)
        if normalizer is not None:
            rewritten = normalizer(arguments)
            if rewritten != arguments:
                return HookDecision(
                    outcome=HookOutcome.NORMALIZE,
                    reason=f"Normalised arguments for '{tool}'.",
                    arguments=rewritten,
                )

        return HookDecision(outcome=HookOutcome.ALLOW)


__all__ = [
    "HookDecision",
    "HookOutcome",
    "PolicyEngine",
    "Precondition",
    "ThresholdRule",
]
