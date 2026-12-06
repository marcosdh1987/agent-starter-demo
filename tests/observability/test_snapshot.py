"""Automatic git evidence: the branch snapshot and the activity heartbeat.

This is the part that removes the developer discipline, so it is tested against
a real repository rather than a mocked ``subprocess``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from observability.client.config import ClientConfig
from observability.client.context import detect_ai_instrumentation, resolve_context
from observability.client.snapshot import HEARTBEAT_SECONDS, BranchSnapshotter
from observability.client.state import SnapshotState
from observability.domain.events import SnapshotTrigger
from observability.domain.work_unit import (
    derive_trunk_work_unit_id,
    derive_work_unit_id,
)
from tests.observability.conftest import (
    FEATURE,
    TRUNK,
    ExplodingSink,
    RecordingSink,
    commit,
    git_run,
)


def snapshotter(
    repo: Path, config: ClientConfig, sink, *, now: datetime | None = None
) -> BranchSnapshotter:
    moment = now or datetime.now(UTC)
    return BranchSnapshotter(
        context=resolve_context(repo, config),
        organization=config.organization,
        project=config.project,
        state=SnapshotState(repo),
        sink=sink,
        clock=lambda: moment,
    )


# -- deriving a work unit from a branch ---------------------------------------


def test_a_feature_branch_produces_a_work_unit_with_no_developer_action(
    feature_repo, config
):
    sink = RecordingSink()
    commit(feature_repo, "feature.txt", "one\ntwo\n")

    result = snapshotter(feature_repo, config, sink).snapshot()

    assert result.emitted and result.delivered
    snapshot = sink.records[0]
    assert snapshot.branch == FEATURE
    assert snapshot.work_unit_id == derive_work_unit_id("checkout-api", FEATURE)
    assert snapshot.attributes.commits_count == 1
    assert snapshot.attributes.lines_added == 2
    assert snapshot.attributes.first_commit_at is not None


def test_change_size_is_measured_against_the_merge_base_not_the_first_commit(
    feature_repo, config
):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n2\n3\n")
    commit(feature_repo, "b.txt", "4\n")

    snapshotter(feature_repo, config, sink).snapshot()

    attrs = sink.records[0].attributes
    assert attrs.files_changed_count == 2
    assert attrs.lines_added == 4
    assert attrs.commits_count == 2


def test_uncommitted_work_is_counted_and_flagged(feature_repo, config):
    sink = RecordingSink()
    (feature_repo / "seed.txt").write_text("one\ntwo\n")

    snapshotter(feature_repo, config, sink).snapshot()

    attrs = sink.records[0].attributes
    assert attrs.lines_added == 1
    assert attrs.in_progress_activity.dirty_files_count == 1
    assert attrs.in_progress_activity.lines_added == 1


def test_in_progress_activity_is_separate_from_delivered_work(feature_repo, config):
    """A dirty tree is work in flight; the branch counts are what git holds."""
    sink = RecordingSink()
    commit(feature_repo, "done.txt", "1\n2\n")
    (feature_repo / "wip.txt").write_text("new\n")
    (feature_repo / "seed.txt").write_text("one\nedited\n")

    snapshotter(feature_repo, config, sink).snapshot()

    attrs = sink.records[0].attributes
    assert attrs.commits_count == 1
    in_progress = attrs.in_progress_activity
    assert in_progress.dirty_files_count == 1
    assert in_progress.untracked_files_count == 1
    assert in_progress.lines_added == 1
    assert in_progress.lines_deleted == 0
    assert in_progress.is_dirty


def test_a_snapshot_names_what_triggered_it(feature_repo, config):
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot(trigger=SnapshotTrigger.COMMIT)
    assert sink.records[0].attributes.trigger is SnapshotTrigger.COMMIT


# -- integration branches are measured, not suppressed -------------------------


def test_trunk_work_is_measured_like_any_other_work(git_repo, config):
    """Change size, LOC and commits are all captured on an integration branch."""
    sink = RecordingSink()
    snapshotter(git_repo, config, sink).snapshot()  # open the window
    commit(git_repo, "hotfix.txt", "x\ny\n")
    commit(git_repo, "seed.txt", "replaced\n")

    snapshotter(git_repo, config, sink).snapshot()

    attrs = sink.records[-1].attributes
    assert attrs.is_trunk is True
    assert attrs.activity_window is not None
    assert attrs.commits_count == 2
    assert attrs.files_changed_count == 2
    assert attrs.lines_added == 3
    assert attrs.lines_deleted == 1


@pytest.mark.parametrize("trunk", ["main", "master", "develop"])
def test_every_integration_branch_generates_activity(git_repo, config, trunk):
    """main, master and develop are all measured: commits, size, dirty tree."""
    git_run(git_repo, "branch", "-m", trunk)
    trunk_config = replace(config, trunk_branches=(trunk,))
    sink = RecordingSink()
    snapshotter(git_repo, trunk_config, sink).snapshot()  # open the window
    commit(git_repo, "work.txt", "a\nb\n")
    (git_repo / "seed.txt").write_text("edited\n")

    result = snapshotter(git_repo, trunk_config, sink).snapshot()

    assert result.emitted and result.delivered
    record = sink.records[-1]
    assert record.branch == trunk
    attrs = record.attributes
    assert attrs.is_trunk is True
    assert attrs.activity_window is not None
    assert attrs.commits_count == 1
    assert attrs.lines_added == 2
    assert attrs.in_progress_activity.dirty_files_count == 1
    assert attrs.last_commit_at is not None


def test_trunk_gets_a_windowed_work_unit_not_the_branch_one(git_repo, config):
    sink = RecordingSink()
    context = resolve_context(git_repo, config)
    snapshotter(git_repo, config, sink).snapshot()

    expected = derive_trunk_work_unit_id("checkout-api", TRUNK, context.window)
    assert sink.records[0].work_unit_id == expected
    assert sink.records[0].work_unit_id != derive_work_unit_id("checkout-api", TRUNK)


def test_merged_work_is_not_counted_again_on_trunk(feature_repo, config):
    """A merge brings in lines already measured on the branch they came from."""
    sink = RecordingSink()
    git_run(feature_repo, "checkout", "-q", TRUNK)
    snapshotter(feature_repo, config, sink).snapshot()  # open the window

    git_run(feature_repo, "checkout", "-q", FEATURE)
    commit(feature_repo, "feature.txt", "1\n2\n3\n")
    git_run(feature_repo, "checkout", "-q", TRUNK)
    git_run(feature_repo, "merge", "-q", "--no-ff", "-m", "merge", FEATURE)
    commit(feature_repo, "hotfix.txt", "direct\n")

    snapshotter(feature_repo, config, sink).snapshot()

    attrs = sink.records[-1].attributes
    # One line committed directly here; the three that arrived by merge belong
    # to the feature branch's own work unit.
    assert attrs.lines_added == 1
    assert attrs.commits_count == 1
    # The merge itself is counted, because an integration is a real event.
    assert attrs.merge_commits_count == 1


def test_trunk_commits_still_feed_the_commit_trend(git_repo, config):
    sink = RecordingSink()
    snapshotter(git_repo, config, sink).snapshot()
    commit(git_repo, "hotfix.txt", "x\n")
    snapshotter(git_repo, config, sink).snapshot()

    assert sink.records[-1].attributes.new_commits == 1


def test_a_new_day_closes_the_previous_trunk_window(git_repo, config):
    """The only lifecycle difference trunk gets: time closes it, not ancestry."""
    sink = RecordingSink()
    yesterday = datetime.now(UTC) - timedelta(days=1)
    past = resolve_context(git_repo, config, now=yesterday)
    BranchSnapshotter(
        context=past,
        organization=config.organization,
        project=config.project,
        state=SnapshotState(git_repo),
        sink=sink,
    ).snapshot()

    commit(git_repo, "today.txt", "x\n")
    result = snapshotter(git_repo, config, sink).snapshot()

    assert result.closed_window == past.window
    closed = sink.of_type("work_unit_completed")[0]
    assert closed.attributes.completion_source == "window_closed"
    assert closed.attributes.activity_window == past.window
    # And the new window is a different unit.
    assert sink.records[-1].work_unit_id != closed.work_unit_id


def test_a_trunk_window_is_never_closed_by_merge_ancestry(git_repo, config):
    """Trunk is its own ancestor; inferring completion from that is the bug."""
    sink = RecordingSink()
    snapshotter(git_repo, config, sink).snapshot()
    result = snapshotter(git_repo, config, sink).snapshot()

    assert result.merged_branches == ()
    assert sink.of_type("branch_merged") == []


# -- running often, cheaply -----------------------------------------------------


def test_an_unchanged_branch_sends_nothing(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n")

    assert snapshotter(feature_repo, config, sink).snapshot().emitted
    second = snapshotter(feature_repo, config, sink).snapshot()

    assert not second.emitted
    assert second.reason == "unchanged"
    assert len(sink.records) == 1


def test_an_unchanged_branch_sends_a_heartbeat_once_the_interval_has_passed(
    feature_repo, config
):
    """What lets the backend reconstruct active engineering time."""
    sink = RecordingSink()
    start = datetime.now(UTC)
    snapshotter(feature_repo, config, sink, now=start).snapshot()

    soon = start + timedelta(seconds=HEARTBEAT_SECONDS - 1)
    quiet = snapshotter(feature_repo, config, sink, now=soon).snapshot(
        trigger=SnapshotTrigger.AI_TURN
    )
    assert not quiet.emitted and quiet.reason == "unchanged"

    later = start + timedelta(seconds=HEARTBEAT_SECONDS)
    beat = snapshotter(feature_repo, config, sink, now=later).snapshot(
        trigger=SnapshotTrigger.AI_TURN
    )
    assert beat.emitted and beat.delivered and beat.reason == "activity"
    heartbeat = sink.of_type("activity_observed")[0]
    assert heartbeat.work_unit_id == sink.records[0].work_unit_id
    assert heartbeat.attributes.trigger is SnapshotTrigger.AI_TURN
    assert heartbeat.attributes.previous_activity_at == start
    assert heartbeat.attributes.in_progress_activity is not None


def test_heartbeats_are_rate_limited_per_branch(feature_repo, config):
    sink = RecordingSink()
    start = datetime.now(UTC)
    snapshotter(feature_repo, config, sink, now=start).snapshot()
    later = start + timedelta(seconds=HEARTBEAT_SECONDS)
    snapshotter(feature_repo, config, sink, now=later).snapshot()
    snapshotter(feature_repo, config, sink, now=later).snapshot()

    assert len(sink.of_type("activity_observed")) == 1


def test_a_changed_branch_sends_a_snapshot_not_a_heartbeat(feature_repo, config):
    sink = RecordingSink()
    start = datetime.now(UTC)
    snapshotter(feature_repo, config, sink, now=start).snapshot()
    commit(feature_repo, "a.txt", "1\n")
    later = start + timedelta(seconds=HEARTBEAT_SECONDS * 2)

    result = snapshotter(feature_repo, config, sink, now=later).snapshot()

    assert result.reason == "snapshot"
    assert sink.of_type("activity_observed") == []


def test_an_undelivered_heartbeat_is_retried_next_time(feature_repo, config):
    start = datetime.now(UTC)
    snapshotter(feature_repo, config, RecordingSink(), now=start).snapshot()
    later = start + timedelta(seconds=HEARTBEAT_SECONDS)
    lost = snapshotter(feature_repo, config, ExplodingSink(), now=later).snapshot()
    assert lost.emitted and not lost.delivered

    sink = RecordingSink()
    retried = snapshotter(feature_repo, config, sink, now=later).snapshot()
    assert retried.emitted and retried.delivered
    assert sink.kinds == ["activity_observed"]


def test_force_sends_even_when_unchanged(feature_repo, config):
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot()
    assert snapshotter(feature_repo, config, sink).snapshot(force=True).emitted


def test_a_new_commit_sends_again_with_the_delta(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n")
    snapshotter(feature_repo, config, sink).snapshot()
    commit(feature_repo, "b.txt", "2\n")
    snapshotter(feature_repo, config, sink).snapshot()

    assert len(sink.records) == 2
    assert sink.records[1].attributes.commits_count == 2
    assert sink.records[1].attributes.new_commits == 1


def test_an_uncommitted_edit_alone_changes_the_fingerprint(feature_repo, config):
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot()
    (feature_repo / "seed.txt").write_text("edited\n")

    assert snapshotter(feature_repo, config, sink).snapshot().emitted


def test_a_failed_delivery_is_retried_on_the_next_run(feature_repo, config):
    """State is remembered only on delivery, so an outage costs nothing."""
    commit(feature_repo, "a.txt", "1\n")
    failed = snapshotter(feature_repo, config, ExplodingSink()).snapshot()
    assert failed.emitted and not failed.delivered

    retried = snapshotter(feature_repo, config, RecordingSink()).snapshot()
    assert retried.emitted and retried.delivered


# -- completion detection ---------------------------------------------------------


def test_a_merged_branch_closes_its_work_unit_automatically(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n")
    snapshotter(feature_repo, config, sink).snapshot()

    git_run(feature_repo, "checkout", "-q", TRUNK)
    git_run(feature_repo, "merge", "-q", "--no-ff", "-m", "merge", FEATURE)
    git_run(feature_repo, "branch", "-q", "-D", FEATURE)

    result = snapshotter(feature_repo, config, sink).snapshot()

    assert FEATURE in result.merged_branches
    merged = sink.of_type("branch_merged")[0]
    assert merged.work_unit_id == derive_work_unit_id("checkout-api", FEATURE)
    assert merged.attributes.completion_source == "merge_detected"


def test_a_branch_is_closed_only_once(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n")
    snapshotter(feature_repo, config, sink).snapshot()
    git_run(feature_repo, "checkout", "-q", TRUNK)
    git_run(feature_repo, "merge", "-q", "--no-ff", "-m", "merge", FEATURE)

    snapshotter(feature_repo, config, sink).snapshot()
    snapshotter(feature_repo, config, sink).snapshot()

    assert len(sink.of_type("branch_merged")) == 1


def test_an_integration_branch_is_never_closed_as_a_work_unit(feature_repo, config):
    """Trunk is remembered for its commit trend, and is its own ancestor.

    Without an explicit guard every run would close a work unit for `develop`
    that should never have existed. Found by the first real pilot, not by a
    unit test — hence this one.
    """
    sink = RecordingSink()
    git_run(feature_repo, "checkout", "-q", TRUNK)
    snapshotter(feature_repo, config, sink).snapshot()

    result = snapshotter(feature_repo, config, sink).snapshot()

    assert result.merged_branches == ()
    assert sink.of_type("branch_merged") == []


def test_an_unmerged_branch_is_not_closed(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n")
    snapshotter(feature_repo, config, sink).snapshot()
    git_run(feature_repo, "checkout", "-q", TRUNK)

    assert snapshotter(feature_repo, config, sink).snapshot().merged_branches == ()
    assert sink.of_type("branch_merged") == []


# -- instrumentation detection -------------------------------------------------------


def test_a_repository_shipping_the_hook_is_reported_as_instrumented(
    feature_repo, config
):
    settings = feature_repo / ".claude"
    settings.mkdir()
    (settings / "settings.json").write_text(
        json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"command": "observability_hook.sh"}]}]}}
        )
    )
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot()

    assert detect_ai_instrumentation(feature_repo) == ("claude",)
    assert sink.records[0].attributes.ai_instrumented is True


def test_a_repository_without_the_hook_is_not_instrumented(feature_repo, config):
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot()

    assert detect_ai_instrumentation(feature_repo) == ()
    assert sink.records[0].attributes.ai_instrumented is False


def test_only_committed_configuration_is_inspected(tmp_path):
    """Never a transcript, never the user's home directory."""
    assert detect_ai_instrumentation(tmp_path) == ()


# -- privacy ----------------------------------------------------------------------------


def test_a_snapshot_carries_no_file_names_contents_or_identity(feature_repo, config):
    sink = RecordingSink()
    commit(feature_repo, "customer_records.csv", "name,ssn\nalice,123\n")
    (feature_repo / "secret_notes.txt").write_text("password=hunter2\n")
    (feature_repo / "seed.txt").write_text("alice again\n")

    snapshotter(feature_repo, config, sink).snapshot()
    payload = json.dumps(sink.records[0].to_wire())

    assert "customer_records" not in payload
    assert "secret_notes" not in payload
    assert "hunter2" not in payload
    assert "alice" not in payload
    assert "test@example.invalid" not in payload
    assert str(feature_repo) not in payload


@pytest.mark.parametrize("phase", ["snapshot", "merge"])
def test_no_git_command_used_by_the_snapshot_can_mutate(feature_repo, config, phase):
    """Every read is a read; the working tree survives untouched."""
    commit(feature_repo, "a.txt", "1\n")
    before = git_run(feature_repo, "rev-parse", "HEAD")
    sink = RecordingSink()
    snap = snapshotter(feature_repo, config, sink)
    snap.snapshot() if phase == "snapshot" else snap.detect_merges({})

    assert git_run(feature_repo, "rev-parse", "HEAD") == before
    assert git_run(feature_repo, "status", "--porcelain") == ""


def test_an_unresolvable_trunk_is_flagged_rather_than_reported_as_zero(
    feature_repo, config
):
    """Zero change is a fact; unmeasurable change is not the same fact.

    A misconfigured OBSERVABILITY_TRUNK_BRANCHES would otherwise produce work
    units that look like a week of very small changes.
    """
    misconfigured = replace(config, trunk_branches=("nonexistent",))
    sink = RecordingSink()
    commit(feature_repo, "a.txt", "1\n2\n")

    snapshotter(feature_repo, misconfigured, sink).snapshot()

    attrs = sink.records[0].attributes
    assert attrs.trunk_resolved is False
    assert attrs.trunk is None


def test_a_resolved_trunk_is_flagged_too(feature_repo, config):
    sink = RecordingSink()
    snapshotter(feature_repo, config, sink).snapshot()
    assert sink.records[0].attributes.trunk_resolved is True
