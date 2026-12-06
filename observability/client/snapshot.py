"""Automatic git evidence: the branch snapshot and the activity heartbeat.

This is the primary source of work units. Nobody declares anything; a hook
runs this after a commit, after a checkout, at the start and end of an AI
session, and at the end of every AI turn, and the snapshot describes the branch
in aggregate: where it diverged from trunk, how many commits it carries, how
large the change is, when its first and last commits happened, and how much
uncommitted work is in flight.

Two properties keep it cheap enough to run that often:

- **It deduplicates.** A fingerprint of the branch state is kept in
  ``.observability/``; an unchanged branch sends no snapshot.
- **It never reads content.** Counts, SHAs and timestamps only — the same
  rule as every other git read in this package.

An unchanged branch is not an idle one, though: a developer may be thinking,
reading, or editing a line back and forth. So when the fingerprint is
unchanged the snapshot sends a small ``activity_observed`` heartbeat instead —
at most one per ``HEARTBEAT_SECONDS`` per branch — which is what lets the
central Observatory reconstruct active engineering time without this client
trying to measure it.

It also does the one piece of *completion* detection git can offer locally:
when a branch it has seen before becomes an ancestor of trunk, the unit is
closed as ``merge_detected``. Squash merges defeat this; the pull-request
source will not be fooled by them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from observability.client import git
from observability.client.state import BranchMemory, SnapshotState
from observability.domain.events import (
    DevelopmentAttributes,
    DevelopmentEvent,
    DevelopmentEventType,
    InProgressActivity,
    SnapshotTrigger,
)
from observability.domain.work_unit import (
    CompletionSource,
    derive_trunk_work_unit_id,
    derive_work_unit_id,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from observability.client.context import RepoContext

logger = logging.getLogger(__name__)

#: Minimum spacing between two heartbeats for one branch. Coarse on purpose: a
#: five-minute grain is enough to draw an activity window and keeps a chatty
#: AI session from sending an event per turn.
HEARTBEAT_SECONDS = 300


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class SnapshotResult:
    emitted: bool
    #: ``snapshot``, ``activity`` (heartbeat), ``unchanged`` or why nothing ran.
    reason: str
    delivered: bool = False
    merged_branches: tuple[str, ...] = field(default_factory=tuple)
    #: The trunk activity window this run closed, if it rolled one over.
    closed_window: str | None = None


class BranchSnapshotter:
    def __init__(
        self,
        *,
        context: RepoContext,
        organization: str,
        project: str,
        state: SnapshotState,
        sink: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._ctx = context
        self._organization = organization
        self._project = project
        self._state = state
        self._sink = sink
        self._clock = clock

    def _event(
        self,
        event_type: DevelopmentEventType,
        *,
        branch: str,
        work_unit_id: str,
        attributes: DevelopmentAttributes,
    ) -> DevelopmentEvent:
        return DevelopmentEvent(
            event_type=event_type,
            organization=self._organization,
            project=self._project,
            repository=self._ctx.repository,
            branch=branch,
            work_unit_id=work_unit_id,
            attributes=attributes,
        )

    # -- completion detection -------------------------------------------------

    def detect_merges(self, branches: dict[str, BranchMemory]) -> tuple[str, ...]:
        """Close every remembered feature branch whose head is now on trunk.

        Integration branches are excluded explicitly. Trunk is remembered too —
        its snapshots carry the commit trend — and trunk's head is trivially an
        ancestor of itself, so without this guard every run would "close" a work
        unit for `develop` that should never have existed.
        """
        if self._ctx.trunk is None:
            return ()
        merged: list[str] = []
        for name, memory in branches.items():
            if memory.merged or name == self._ctx.branch:
                continue
            if name in self._ctx.trunk_names:
                continue
            if not git.is_ancestor(memory.head_sha, self._ctx.trunk, self._ctx.root):
                continue
            event = self._event(
                DevelopmentEventType.BRANCH_MERGED,
                branch=name,
                work_unit_id=derive_work_unit_id(self._ctx.repository, name),
                attributes=DevelopmentAttributes(
                    completion_source=CompletionSource.MERGE_DETECTED,
                    trunk=self._ctx.trunk,
                    git_head_sha=memory.head_sha,
                ),
            )
            if self._sink.emit(event):
                memory.merged = True
                merged.append(name)
        return tuple(merged)

    # -- the snapshot -----------------------------------------------------------

    def _roll_window(
        self, branch: str, previous: BranchMemory | None, head: str
    ) -> tuple[str | None, str | None]:
        """Close the previous trunk window and open one from here.

        This is the *only* lifecycle difference trunk gets. A feature branch is
        completed when its head reaches trunk; trunk has no such moment, so its
        window ends because time passed — never because an ancestry check said
        so. The completion is stated as `window_closed`, which is what happened.
        """
        window = self._ctx.window
        if previous is None or previous.window is None:
            return window, head
        if previous.window == window:
            return window, previous.window_base_sha or head

        closed = self._event(
            DevelopmentEventType.WORK_UNIT_COMPLETED,
            branch=branch,
            work_unit_id=derive_trunk_work_unit_id(
                self._ctx.repository, branch, previous.window
            ),
            attributes=DevelopmentAttributes(
                completion_source=CompletionSource.WINDOW_CLOSED,
                activity_window=previous.window,
                git_head_sha=previous.head_sha,
            ),
        )
        self._sink.emit(closed)
        # The new window measures from where the previous one ended.
        return window, previous.head_sha

    def snapshot(
        self, *, force: bool = False, trigger: SnapshotTrigger = SnapshotTrigger.MANUAL
    ) -> SnapshotResult:
        branches = self._state.load()
        merged = self.detect_merges(branches)

        branch = self._ctx.branch
        head = git.current_sha(self._ctx.root)
        if branch is None or head is None:
            self._state.save(branches)
            return SnapshotResult(False, "not on a branch", merged_branches=merged)

        previous = branches.get(branch)
        in_progress = git.working_tree_stats(self._ctx.root)
        window = window_base = None
        if self._ctx.is_trunk:
            window, window_base = self._roll_window(branch, previous, head)
            closed_window = (
                previous.window
                if previous is not None and previous.window not in (None, window)
                else None
            )
            attributes, fingerprint = self._trunk_attributes(
                head, previous, window_base, in_progress, trigger
            )
        else:
            closed_window = None
            attributes, fingerprint = self._branch_attributes(
                head, previous, in_progress, trigger
            )
        work_unit_id = self._ctx.work_unit_id or derive_work_unit_id(
            self._ctx.repository, branch
        )
        now = self._clock()

        if not force and previous is not None and previous.fingerprint == fingerprint:
            result = self._heartbeat(
                branch, previous, head, work_unit_id, in_progress, trigger, now
            )
            self._state.save(branches)
            return SnapshotResult(
                result.emitted, result.reason, result.delivered, merged_branches=merged
            )

        event = self._event(
            DevelopmentEventType.BRANCH_SNAPSHOT,
            branch=branch,
            work_unit_id=work_unit_id,
            attributes=attributes,
        )
        delivered = self._sink.emit(event)
        if delivered:
            # Remembered only on delivery, so an outage retries on the next
            # run for free instead of losing the snapshot.
            branches[branch] = BranchMemory(
                fingerprint=fingerprint,
                head_sha=head,
                snapshot_at=now,
                merged=previous.merged if previous else False,
                window=window,
                window_base_sha=window_base,
                last_activity_at=now,
            )
        self._state.save(branches)
        return SnapshotResult(True, "snapshot", delivered, merged, closed_window)

    def _heartbeat(
        self,
        branch: str,
        memory: BranchMemory,
        head: str,
        work_unit_id: str,
        in_progress: InProgressActivity,
        trigger: SnapshotTrigger,
        now: datetime,
    ) -> SnapshotResult:
        """Report that work continued on an unchanged branch, at most once per
        ``HEARTBEAT_SECONDS``.

        The event carries the interval it closes — ``previous_activity_at`` to
        ``occurred_at`` — so the backend can chain heartbeats into windows
        without guessing a grain of its own.
        """
        last = memory.last_activity_at or memory.snapshot_at
        if (now - last).total_seconds() < HEARTBEAT_SECONDS:
            return SnapshotResult(False, "unchanged")
        event = self._event(
            DevelopmentEventType.ACTIVITY_OBSERVED,
            branch=branch,
            work_unit_id=work_unit_id,
            attributes=DevelopmentAttributes(
                trigger=trigger,
                is_trunk=self._ctx.is_trunk,
                activity_window=self._ctx.window,
                git_head_sha=head,
                previous_activity_at=last,
                in_progress_activity=in_progress,
            ),
        )
        delivered = self._sink.emit(event)
        if delivered:
            memory.last_activity_at = now
        return SnapshotResult(True, "activity", delivered)

    def _new_commits(
        self, head: str, previous: BranchMemory | None, fallback: int
    ) -> int:
        """Commits since the last delivered snapshot, for the commit trend.

        After a rebase the old head is no longer an ancestor; the fallback is
        the branch's whole count, which may double-count. Documented, accepted.
        """
        if previous is None or previous.head_sha == head:
            return fallback if previous is None else 0
        since = git.commits_between(previous.head_sha, self._ctx.root)
        return since if since is not None else fallback

    @staticmethod
    def _fingerprint(*parts: object) -> str:
        return ":".join(str(part) for part in parts)

    def _branch_attributes(
        self,
        head: str,
        previous: BranchMemory | None,
        in_progress: InProgressActivity,
        trigger: SnapshotTrigger,
    ) -> tuple[DevelopmentAttributes, str]:
        root = self._ctx.root
        base = git.merge_base(self._ctx.trunk, root) if self._ctx.trunk else None
        stats = git.change_stats(base, root)
        # Dirty *line* counts are left out of the fingerprint on purpose: they
        # move on every keystroke, and a snapshot per keystroke is what the
        # heartbeat exists to avoid. File counts change rarely enough to count.
        fingerprint = self._fingerprint(
            head,
            stats.files_changed_count,
            stats.lines_added,
            stats.lines_deleted,
            in_progress.dirty_files_count,
            in_progress.untracked_files_count,
        )
        attributes = DevelopmentAttributes(
            trigger=trigger,
            is_trunk=False,
            git_base_sha=base,
            git_head_sha=head,
            trunk=self._ctx.trunk,
            # Without a trunk there is nothing to measure the branch against,
            # and the change counts below are zero because they are unknown --
            # not because the branch is empty. The flag is what stops a
            # misconfigured OBSERVABILITY_TRUNK_BRANCHES from looking like a
            # week of very small changes.
            trunk_resolved=self._ctx.trunk is not None,
            commits_count=stats.commits_count,
            new_commits=self._new_commits(head, previous, stats.commits_count),
            files_changed_count=stats.files_changed_count,
            lines_added=stats.lines_added,
            lines_deleted=stats.lines_deleted,
            first_commit_at=git.first_commit_at(base, root) if base else None,
            last_commit_at=git.last_commit_at(root),
            in_progress_activity=in_progress,
            ai_instrumented=self._ctx.ai_instrumented,
            instrumentation=list(self._ctx.instrumentation),
        )
        return attributes, fingerprint

    def _trunk_attributes(
        self,
        head: str,
        previous: BranchMemory | None,
        base: str | None,
        in_progress: InProgressActivity,
        trigger: SnapshotTrigger,
    ) -> tuple[DevelopmentAttributes, str]:
        """Trunk activity for the current window, measured like any other work.

        Change size counts only commits made *directly* here: a merge brings in
        lines already measured on the branch they came from, and counting them
        again would inflate every total that spans both.

        Merges are counted separately rather than dropped — a merge into trunk
        is an integration, which is the closest local proxy for delivered work
        until the pull-request source exists.
        """
        root = self._ctx.root
        stats = git.direct_change_stats(base, root)
        merges = git.count_commits(base, root, merges_only=True) if base else 0
        fingerprint = self._fingerprint(
            head,
            self._ctx.window,
            stats.files_changed_count,
            stats.lines_added,
            stats.lines_deleted,
            merges,
            in_progress.dirty_files_count,
            in_progress.untracked_files_count,
        )
        attributes = DevelopmentAttributes(
            trigger=trigger,
            is_trunk=True,
            activity_window=self._ctx.window,
            trunk=self._ctx.trunk,
            trunk_resolved=self._ctx.trunk is not None,
            git_base_sha=base,
            git_head_sha=head,
            commits_count=stats.commits_count,
            merge_commits_count=merges,
            new_commits=self._new_commits(head, previous, stats.commits_count),
            files_changed_count=stats.files_changed_count,
            lines_added=stats.lines_added,
            lines_deleted=stats.lines_deleted,
            first_commit_at=git.first_commit_at(base, root) if base else None,
            last_commit_at=git.last_commit_at(root),
            in_progress_activity=in_progress,
            ai_instrumented=self._ctx.ai_instrumented,
            instrumentation=list(self._ctx.instrumentation),
        )
        return attributes, fingerprint
