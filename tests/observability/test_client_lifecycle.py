"""The manual override, layered on top of the automatically derived unit."""

from __future__ import annotations

from pathlib import Path

import pytest

from observability.client.context import resolve_context
from observability.client.lifecycle import WorkUnitLifecycle, resolve_observation
from observability.client.state import STATE_DIR_NAME, LocalState
from observability.domain.work_unit import AiObservationStatus, derive_work_unit_id
from tests.observability.conftest import (
    FEATURE,
    TRUNK,
    ExplodingSink,
    RecordingSink,
    commit,
)


def lifecycle_for(repo: Path, config, sink) -> WorkUnitLifecycle:
    return WorkUnitLifecycle(
        context=resolve_context(repo, config),
        config=config,
        state=LocalState(repo),
        sink=sink,
    )


@pytest.fixture
def feature_lifecycle(feature_repo, config):
    sink = RecordingSink()
    return lifecycle_for(feature_repo, config, sink), sink, feature_repo


@pytest.fixture
def trunk_lifecycle(git_repo, config):
    sink = RecordingSink()
    return lifecycle_for(git_repo, config, sink), sink, git_repo


# -- observation status -------------------------------------------------------


def test_a_declared_tool_is_observed():
    assert resolve_observation("Claude") == (AiObservationStatus.OBSERVED, "claude")


def test_an_explicit_none_is_no_observed_signal_not_observed():
    status, tool = resolve_observation("none")
    assert status is AiObservationStatus.NO_OBSERVED_SIGNAL
    assert tool is None


def test_an_undeclared_tool_is_unknown():
    assert resolve_observation(None) == (AiObservationStatus.UNKNOWN, None)


# -- declaring ------------------------------------------------------------------


def test_a_declaration_enriches_the_branchs_derived_unit(feature_lifecycle):
    lifecycle, sink, _ = feature_lifecycle
    result = lifecycle.start(task_id="ABC-123")

    assert result.ok
    # The declaration lands on the id the snapshot already uses — no new unit.
    assert result.work_unit.work_unit_id == derive_work_unit_id("checkout-api", FEATURE)
    assert sink.records[0].attributes.task_id == "ABC-123"
    assert sink.records[0].attributes.work_unit_source == "manual"


def test_a_declaration_on_trunk_gets_a_unit_of_its_own(trunk_lifecycle):
    """The window covers everything that happened that day, not one task."""
    lifecycle, _, _ = trunk_lifecycle
    result = lifecycle.start(tool="claude", task_id="OPS-1")

    assert result.ok
    assert result.work_unit.work_unit_id != derive_work_unit_id(
        "checkout-api", "develop"
    )
    assert "activity window" in result.message


def test_a_duplicate_declaration_is_refused(feature_lifecycle):
    lifecycle, sink, _ = feature_lifecycle
    first = lifecycle.start(task_id="ABC-1")
    second = lifecycle.start(task_id="ABC-2")

    assert not second.ok
    assert "already declared" in second.message
    assert second.work_unit.task_id == first.work_unit.task_id
    assert len(sink.records) == 1


def test_a_forced_declaration_replaces_the_open_one(feature_lifecycle):
    lifecycle, _, _ = feature_lifecycle
    lifecycle.start(task_id="ABC-1")
    assert lifecycle.start(task_id="ABC-2", force=True).ok


def test_state_lives_in_a_dot_observability_directory(feature_lifecycle):
    lifecycle, _, repo = feature_lifecycle
    lifecycle.start(tool="claude")

    assert (repo / STATE_DIR_NAME / "current-work-unit.json").exists()
    # The directory ignores itself, so local scratch state can never be committed.
    assert (repo / STATE_DIR_NAME / ".gitignore").read_text().strip().endswith("*")


# -- status ---------------------------------------------------------------------


def test_status_reports_automatic_observation_on_a_feature_branch(feature_lifecycle):
    lifecycle, sink, _ = feature_lifecycle
    result = lifecycle.status()

    assert result.ok
    assert "observed automatically" in result.message
    assert sink.records == []


def test_status_describes_the_trunk_activity_window(trunk_lifecycle):
    lifecycle, _, _ = trunk_lifecycle
    result = lifecycle.status()

    assert result.ok
    assert "activity window" in result.message
    assert "closes when the day does" in result.message


def test_status_reports_a_declaration_when_there_is_one(feature_lifecycle):
    lifecycle, _, _ = feature_lifecycle
    lifecycle.start(task_id="ABC-1")
    assert "Declared work unit" in lifecycle.status().message


# -- verification -----------------------------------------------------------------


def test_verification_works_on_a_derived_unit_without_any_declaration(
    feature_lifecycle,
):
    lifecycle, sink, _ = feature_lifecycle
    assert lifecycle.begin_verification().ok
    assert lifecycle.finish_verification(passed=True).ok

    assert sink.kinds == ["verification_started", "verification_passed"]
    assert sink.records[0].work_unit_id == derive_work_unit_id("checkout-api", FEATURE)


def test_verification_outcomes_carry_duration_and_attempt(feature_lifecycle):
    """Wall time and attempt number — never the command's output."""
    lifecycle, sink, _ = feature_lifecycle
    lifecycle.start(tool="claude")
    lifecycle.begin_verification()
    lifecycle.finish_verification(passed=False, duration_seconds=12.5)
    lifecycle.begin_verification()
    lifecycle.finish_verification(passed=True, duration_seconds=9.0)

    failed = sink.of_type("verification_failed")[0]
    passed = sink.of_type("verification_passed")[0]
    assert (failed.attributes.attempt, failed.attributes.duration_seconds) == (1, 12.5)
    assert (passed.attributes.attempt, passed.attributes.duration_seconds) == (2, 9.0)
    assert sink.of_type("verification_started")[0].attributes.attempt == 1


def test_a_failing_verification_does_not_close_the_work_unit(feature_lifecycle):
    lifecycle, _, _ = feature_lifecycle
    lifecycle.start(tool="claude")
    lifecycle.begin_verification()
    result = lifecycle.finish_verification(passed=False)

    assert not result.ok
    assert result.work_unit.verification_failures == 1
    assert lifecycle.status().ok


def test_several_verification_attempts_accumulate(feature_lifecycle):
    lifecycle, sink, _ = feature_lifecycle
    lifecycle.start(tool="claude")
    for passed in (False, False, True):
        lifecycle.begin_verification()
        lifecycle.finish_verification(passed=passed)

    final = lifecycle.status().work_unit
    assert final.verification_attempts == 3
    assert final.verification_failures == 2
    assert sink.kinds.count("verification_failed") == 2


def test_verification_on_trunk_is_recorded_against_the_activity_window(
    trunk_lifecycle, config, git_repo
):
    """Integration branches are not excluded from verification metrics."""
    from observability.client.context import resolve_context
    from observability.domain.work_unit import derive_trunk_work_unit_id

    lifecycle, sink, _ = trunk_lifecycle
    assert lifecycle.begin_verification().ok
    assert lifecycle.finish_verification(passed=True).ok

    window = resolve_context(git_repo, config).window
    expected = derive_trunk_work_unit_id("checkout-api", TRUNK, window)
    assert sink.kinds == ["verification_started", "verification_passed"]
    assert {r.work_unit_id for r in sink.records} == {expected}


# -- closing ------------------------------------------------------------------------


def test_end_derives_change_size_from_git(feature_lifecycle):
    lifecycle, sink, repo = feature_lifecycle
    lifecycle.start(tool="claude")
    commit(repo, "feature.txt", "one\ntwo\nthree\n")
    commit(repo, "seed.txt", "")

    result = lifecycle.end()
    completed = sink.records[-1]

    assert result.ok
    assert completed.event_type.value == "work_unit_completed"
    assert completed.attributes.files_changed_count == 2
    assert completed.attributes.lines_added == 3
    assert completed.attributes.lines_deleted == 1
    assert completed.attributes.commits_count == 2
    assert completed.attributes.completion_source == "manual"


def test_end_closes_the_derived_unit_even_with_no_declaration(feature_lifecycle):
    lifecycle, sink, repo = feature_lifecycle
    commit(repo, "feature.txt", "one\n")

    result = lifecycle.end()

    assert result.ok
    assert sink.records[-1].work_unit_id == derive_work_unit_id("checkout-api", FEATURE)


def test_end_carries_the_authoritative_verification_counts(feature_lifecycle):
    lifecycle, sink, _ = feature_lifecycle
    lifecycle.start(tool="claude")
    lifecycle.begin_verification()
    lifecycle.finish_verification(passed=False)
    lifecycle.begin_verification()
    lifecycle.finish_verification(passed=True)
    lifecycle.end()

    assert sink.records[-1].attributes.verification_attempts == 2
    assert sink.records[-1].attributes.verification_failures == 1


def test_end_sends_no_file_names_diffs_or_identity(feature_lifecycle):
    import json

    lifecycle, sink, repo = feature_lifecycle
    lifecycle.start(tool="claude")
    commit(repo, "secret_plan.txt", "confidential\n")

    lifecycle.end()
    payload = json.dumps(sink.records[-1].to_wire())

    assert "secret_plan" not in payload
    assert "confidential" not in payload
    assert "test@example.invalid" not in payload


def test_end_clears_local_state(feature_lifecycle):
    lifecycle, _, repo = feature_lifecycle
    lifecycle.start(tool="claude")
    lifecycle.end()
    assert not (repo / STATE_DIR_NAME / "current-work-unit.json").exists()


def test_abandon_records_the_event_and_clears_state(feature_lifecycle):
    lifecycle, sink, repo = feature_lifecycle
    lifecycle.start(tool="claude")

    assert lifecycle.abandon().ok
    assert sink.kinds[-1] == "work_unit_abandoned"
    assert not (repo / STATE_DIR_NAME / "current-work-unit.json").exists()


def test_closing_a_trunk_window_by_hand_is_refused(trunk_lifecycle):
    """A window ends because time passed; closing it would invent a completion."""
    lifecycle, _, _ = trunk_lifecycle
    result = lifecycle.end()

    assert not result.ok
    assert "closes on its own" in result.message
    assert not lifecycle.abandon().ok


def test_an_explicit_trunk_declaration_can_still_be_closed(trunk_lifecycle):
    lifecycle, _, _ = trunk_lifecycle
    lifecycle.start(task_id="OPS-1")
    assert lifecycle.end().ok


# -- resilience ------------------------------------------------------------------------


def test_a_downed_collector_does_not_break_the_lifecycle(feature_repo, config):
    lifecycle = lifecycle_for(feature_repo, config, ExplodingSink())
    start = lifecycle.start(tool="claude")
    end = lifecycle.end()

    assert start.ok and not start.delivered
    assert end.ok and not end.delivered
    assert not (feature_repo / STATE_DIR_NAME / "current-work-unit.json").exists()


def test_corrupt_local_state_does_not_block_declaring_new_work(feature_lifecycle):
    lifecycle, _, repo = feature_lifecycle
    state_dir = repo / STATE_DIR_NAME
    state_dir.mkdir(exist_ok=True)
    (state_dir / "current-work-unit.json").write_text("{not json")

    assert lifecycle.start(tool="claude").ok
