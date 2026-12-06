"""Unit tests for batch correlation, review planning, and rule scoping."""

import pytest

from agent_starter_demo.domain.batch.requests import (
    BATCH_CONSTRAINTS,
    BatchRequest,
    BatchResultItem,
    BatchResultStatus,
    build_batch,
    index_results_by_custom_id,
    resubmittable,
    suits_batch_processing,
)
from agent_starter_demo.domain.review.passes import (
    Finding,
    PassKind,
    SelfReviewError,
    Severity,
    assert_independent,
    build_review_plan,
    filter_by_severity,
    merge_findings,
)


def test_the_batch_constraints_are_recorded():
    assert BATCH_CONSTRAINTS["cost_multiplier"] == 0.5
    assert BATCH_CONSTRAINTS["max_window_hours"] == 24
    assert BATCH_CONSTRAINTS["latency_guarantee"] is False
    assert BATCH_CONSTRAINTS["supports_multi_turn_tool_calling"] is False


def test_an_overnight_audit_suits_batching():
    assert suits_batch_processing(blocks_a_person=False, needs_tool_loop=False)


def test_a_pre_merge_check_does_not_suit_batching():
    """No latency guarantee means nothing blocking may wait on it."""
    assert not suits_batch_processing(blocks_a_person=True, needs_tool_loop=False)


def test_an_agentic_loop_does_not_suit_batching():
    assert not suits_batch_processing(blocks_a_person=False, needs_tool_loop=True)


def test_duplicate_custom_ids_are_rejected_before_submission():
    requests = [
        BatchRequest(custom_id="doc-1", prompt="a"),
        BatchRequest(custom_id="doc-1", prompt="b"),
    ]

    with pytest.raises(ValueError, match="Duplicate custom_id"):
        build_batch(requests)


def test_a_request_needs_a_correlation_key():
    with pytest.raises(ValueError, match="non-empty custom_id"):
        BatchRequest(custom_id="  ", prompt="a")


def test_an_empty_batch_is_rejected():
    with pytest.raises(ValueError, match="at least one request"):
        build_batch([])


def test_results_key_by_custom_id_not_by_position():
    """Results arrive in any order; position is the bug this prevents."""
    results = [
        BatchResultItem(
            custom_id="doc-3", status=BatchResultStatus.SUCCEEDED, content="third"
        ),
        BatchResultItem(
            custom_id="doc-1", status=BatchResultStatus.SUCCEEDED, content="first"
        ),
        BatchResultItem(
            custom_id="doc-2", status=BatchResultStatus.SUCCEEDED, content="second"
        ),
    ]

    indexed = index_results_by_custom_id(results)

    assert indexed["doc-1"].content == "first"
    assert indexed["doc-2"].content == "second"
    assert indexed["doc-3"].content == "third"


def test_duplicate_results_are_rejected():
    results = [
        BatchResultItem(custom_id="doc-1", status=BatchResultStatus.SUCCEEDED),
        BatchResultItem(custom_id="doc-1", status=BatchResultStatus.ERRORED),
    ]

    with pytest.raises(ValueError, match="Duplicate result"):
        index_results_by_custom_id(results)


def test_only_failures_are_resubmitted():
    """Re-running the whole batch would pay for the successes twice."""
    results = [
        BatchResultItem(custom_id="ok", status=BatchResultStatus.SUCCEEDED),
        BatchResultItem(custom_id="bad", status=BatchResultStatus.ERRORED),
        BatchResultItem(custom_id="late", status=BatchResultStatus.EXPIRED),
        BatchResultItem(custom_id="stopped", status=BatchResultStatus.CANCELED),
    ]

    assert resubmittable(results) == ("bad", "late")


def test_an_instance_may_not_review_its_own_output():
    with pytest.raises(SelfReviewError, match="cannot review its own output"):
        assert_independent("session-a", "session-a")


def test_an_independent_reviewer_is_accepted():
    """Does not raise."""
    assert_independent("session-a", "session-b")


@pytest.mark.parametrize(("author", "reviewer"), [("", "b"), ("a", "  ")])
def test_both_identifiers_are_required(author, reviewer):
    with pytest.raises(ValueError, match="Both an author and a reviewer"):
        assert_independent(author, reviewer)


def test_a_multi_file_plan_adds_an_integration_pass():
    plan = build_review_plan(
        ("a.py", "b.py"), author_id="writer", reviewer_id="reviewer"
    )

    assert len(plan.passes) == 3
    assert len(plan.cross_file_passes) == 1
    assert plan.cross_file_passes[0].files == ("a.py", "b.py")


def test_a_single_file_plan_has_nothing_to_integrate():
    plan = build_review_plan(("a.py",), author_id="writer", reviewer_id="reviewer")

    assert [p.kind for p in plan.passes] == [PassKind.PER_FILE]


def test_planning_a_self_review_is_refused():
    with pytest.raises(SelfReviewError):
        build_review_plan(("a.py",), author_id="same", reviewer_id="same")


def test_a_plan_needs_files():
    with pytest.raises(ValueError, match="at least one file"):
        build_review_plan((), author_id="writer", reviewer_id="reviewer")


def test_a_finding_must_be_addressable():
    with pytest.raises(ValueError, match="Line numbers start at 1"):
        Finding(file="a.py", line=0, severity=Severity.HIGH, summary="x")


def test_finding_confidence_is_a_proportion():
    with pytest.raises(ValueError, match=r"confidence must be in \[0, 1\]"):
        Finding(
            file="a.py",
            line=1,
            severity=Severity.HIGH,
            summary="x",
            confidence=1.4,
        )


def test_merging_keeps_the_most_confident_duplicate():
    weak = Finding(
        file="a.py",
        line=7,
        severity=Severity.HIGH,
        summary="Off by one",
        confidence=0.4,
    )
    strong = Finding(
        file="a.py",
        line=7,
        severity=Severity.HIGH,
        summary="Off by one",
        confidence=0.9,
    )

    merged = merge_findings((weak,), (strong,))

    assert len(merged) == 1
    assert merged[0].confidence == 0.9


def test_merging_keeps_distinct_findings():
    first = Finding(file="a.py", line=7, severity=Severity.HIGH, summary="One")
    second = Finding(file="b.py", line=7, severity=Severity.HIGH, summary="Two")

    assert len(merge_findings((first,), (second,))) == 2


def test_severity_filtering_happens_after_collection():
    findings = (
        Finding(file="a.py", line=1, severity=Severity.LOW, summary="nit"),
        Finding(file="a.py", line=2, severity=Severity.HIGH, summary="bug"),
        Finding(file="a.py", line=3, severity=Severity.CRITICAL, summary="crash"),
    )

    kept = filter_by_severity(findings, Severity.HIGH)

    assert [f.summary for f in kept] == ["bug", "crash"]
