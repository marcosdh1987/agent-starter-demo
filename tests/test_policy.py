"""Unit tests for deterministic policy: preconditions, escalation, ambiguity."""

import pytest

from agent_starter_demo.domain.policy.disambiguation import (
    needs_more_identifiers,
    request_identifiers,
)
from agent_starter_demo.domain.policy.escalation import (
    UNRELIABLE_PROXIES,
    EscalationDecision,
    EscalationTrigger,
    Handoff,
    evaluate_escalation,
    is_reliable_trigger,
)
from agent_starter_demo.domain.policy.preconditions import (
    HookDecision,
    HookOutcome,
    PolicyEngine,
    Precondition,
    ThresholdRule,
)

REFUND_PRECONDITION = Precondition(
    tool="process_refund",
    requires_fact="customer_verified",
    reason="Verify the customer with get_customer before issuing a refund.",
    escalate_to="escalate_to_human",
)
REFUND_CEILING = ThresholdRule(
    tool="process_refund",
    argument="amount",
    maximum=500.0,
    reason="Refunds above 500 require human approval.",
    escalate_to="escalate_to_human",
)


def _engine(**kwargs) -> PolicyEngine:
    return PolicyEngine(
        preconditions=(REFUND_PRECONDITION,),
        thresholds=(REFUND_CEILING,),
        **kwargs,
    )


def test_a_refund_is_blocked_until_the_customer_is_verified():
    """The canonical case: prompts guide, preconditions guarantee."""
    decision = _engine().decide("process_refund", {"amount": 50.0}, [])

    assert decision.outcome is HookOutcome.DENY
    assert "get_customer" in decision.reason
    assert decision.escalate_to == "escalate_to_human"


def test_a_refund_is_allowed_once_the_fact_is_established():
    decision = _engine().decide(
        "process_refund", {"amount": 50.0}, ["customer_verified"]
    )

    assert decision.outcome is HookOutcome.ALLOW


def test_a_refund_above_the_ceiling_is_denied_not_clamped():
    """Silently reducing the amount would be a policy decision nobody made."""
    decision = _engine().decide(
        "process_refund", {"amount": 750.0}, ["customer_verified"]
    )

    assert decision.outcome is HookOutcome.DENY
    assert "human approval" in decision.reason


def test_the_ceiling_is_inclusive():
    decision = _engine().decide(
        "process_refund", {"amount": 500.0}, ["customer_verified"]
    )

    assert decision.outcome is HookOutcome.ALLOW


def test_preconditions_are_checked_before_thresholds():
    """An over-limit call by an unverified caller fails on identity first."""
    decision = _engine().decide("process_refund", {"amount": 5000.0}, [])

    assert "get_customer" in decision.reason


def test_a_non_numeric_threshold_argument_is_denied():
    decision = _engine().decide(
        "process_refund", {"amount": "lots"}, ["customer_verified"]
    )

    assert decision.outcome is HookOutcome.DENY
    assert "must be numeric" in decision.reason


def test_a_missing_threshold_argument_is_not_a_denial():
    decision = _engine().decide("process_refund", {}, ["customer_verified"])

    assert decision.outcome is HookOutcome.ALLOW


def test_unrelated_tools_pass_through():
    assert (
        _engine().decide("lookup_order", {"id": "1"}, []).outcome is HookOutcome.ALLOW
    )


def test_a_normalizer_rewrites_arguments():
    """PostToolUse normalisation: unify date formats before the model sees them."""
    engine = _engine(
        normalizers={
            "lookup_order": lambda args: {**args, "placed_on": "2026-07-30"},
        }
    )

    decision = engine.decide("lookup_order", {"placed_on": 1785369600}, [])

    assert decision.outcome is HookOutcome.NORMALIZE
    assert decision.arguments == {"placed_on": "2026-07-30"}


def test_a_no_op_normalizer_allows_rather_than_normalizes():
    engine = _engine(normalizers={"lookup_order": lambda args: dict(args)})

    decision = engine.decide("lookup_order", {"id": "1"}, [])

    assert decision.outcome is HookOutcome.ALLOW


def test_an_empty_engine_allows_everything():
    assert PolicyEngine().decide("anything", {}, []).outcome is HookOutcome.ALLOW


def test_a_denial_must_explain_itself():
    with pytest.raises(ValueError, match="must carry a reason"):
        HookDecision(outcome=HookOutcome.DENY)


def test_a_normalization_must_carry_arguments():
    with pytest.raises(ValueError, match="must carry rewritten arguments"):
        HookDecision(outcome=HookOutcome.NORMALIZE, reason="rewritten")


def test_an_explicit_request_escalates_immediately():
    """ "Let me try once more" is exactly what the user declined."""
    decision = evaluate_escalation(
        user_requested_human=True,
        policy_covers_request=True,
        failed_attempts=0,
    )

    assert decision.should_escalate
    assert decision.trigger is EscalationTrigger.EXPLICIT_REQUEST


def test_a_policy_gap_escalates():
    decision = evaluate_escalation(
        user_requested_human=False,
        policy_covers_request=False,
        failed_attempts=0,
    )

    assert decision.trigger is EscalationTrigger.POLICY_GAP


def test_no_progress_escalates_at_the_limit():
    decision = evaluate_escalation(
        user_requested_human=False,
        policy_covers_request=True,
        failed_attempts=2,
        attempt_limit=2,
    )

    assert decision.trigger is EscalationTrigger.NO_PROGRESS


def test_below_the_attempt_limit_the_agent_keeps_trying():
    decision = evaluate_escalation(
        user_requested_human=False,
        policy_covers_request=True,
        failed_attempts=1,
        attempt_limit=2,
    )

    assert decision.should_escalate is False
    assert decision.trigger is None


@pytest.mark.parametrize("signal", sorted(UNRELIABLE_PROXIES))
def test_sentiment_and_self_confidence_are_not_triggers(signal):
    """Both read frustration or style, not case complexity."""
    assert is_reliable_trigger(signal) is False


@pytest.mark.parametrize("signal", ["explicit_request", "policy_gap", "no_progress"])
def test_the_real_triggers_are_reliable(signal):
    assert is_reliable_trigger(signal) is True


def test_trigger_reliability_ignores_case_and_padding():
    assert is_reliable_trigger("  Sentiment  ") is False


def test_negative_attempt_counts_are_rejected():
    with pytest.raises(ValueError, match="failed_attempts cannot be"):
        evaluate_escalation(
            user_requested_human=False,
            policy_covers_request=True,
            failed_attempts=-1,
        )


def test_an_attempt_limit_below_one_is_rejected():
    with pytest.raises(ValueError, match="attempt_limit must be at least 1"):
        evaluate_escalation(
            user_requested_human=False,
            policy_covers_request=True,
            failed_attempts=0,
            attempt_limit=0,
        )


def test_an_escalation_must_name_its_trigger():
    with pytest.raises(ValueError, match="must name its trigger"):
        EscalationDecision(should_escalate=True)


def test_a_non_escalation_must_not_name_a_trigger():
    with pytest.raises(ValueError, match="must not name a trigger"):
        EscalationDecision(should_escalate=False, trigger=EscalationTrigger.POLICY_GAP)


def test_a_handoff_carries_everything_the_human_needs():
    rendered = Handoff(
        case_id="CASE-42",
        trigger=EscalationTrigger.POLICY_GAP,
        customer_request="Refund a gift purchased 400 days ago",
        steps_taken=("Verified the customer", "Located order ORD-7"),
        recommended_action="Approve as a goodwill exception",
    ).render()

    assert "CASE-42" in rendered
    assert "policy_gap" in rendered
    assert "1. Verified the customer" in rendered
    assert "Recommended: Approve as a goodwill exception" in rendered


def test_a_handoff_with_no_steps_says_so():
    rendered = Handoff(
        case_id="CASE-1",
        trigger=EscalationTrigger.EXPLICIT_REQUEST,
        customer_request="Speak to a person",
        steps_taken=(),
        recommended_action="Transfer immediately",
    ).render()

    assert "(none)" in rendered


@pytest.mark.parametrize(
    ("matches", "expected"), [(0, False), (1, False), (2, True), (17, True)]
)
def test_only_multiple_matches_need_disambiguating(matches, expected):
    assert needs_more_identifiers(matches) is expected


def test_a_negative_match_count_is_rejected():
    with pytest.raises(ValueError, match="match_count cannot be"):
        needs_more_identifiers(-1)


def test_an_expected_count_below_one_is_rejected():
    with pytest.raises(ValueError, match="expected must be at least 1"):
        needs_more_identifiers(3, expected=0)


def test_the_disambiguation_question_lists_the_candidate_fields():
    question = request_identifiers(["postcode", "date of birth"], 3)

    assert "3 matching records" in question
    assert "postcode or date of birth" in question


def test_a_single_candidate_field_reads_naturally():
    assert "your postcode" in request_identifiers(["postcode"], 2)


def test_asking_for_identifiers_needs_at_least_one_field():
    with pytest.raises(ValueError, match="at least one field"):
        request_identifiers([], 3)
