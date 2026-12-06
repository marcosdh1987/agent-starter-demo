"""The manual override: declare, verify, close.

In the original design this was the *only* way a work unit came to exist. It is
now the fallback. Work units are derived from branches by the snapshot; these
commands exist for three things the snapshot cannot know:

- a task or issue id for the branch you are on (``work-start TASK=…``);
- work that does not map to a branch, such as work on trunk;
- closing a unit explicitly, before a squash merge hides it from git.

Two rules shape every method here, as before. Local state is written before
the event is emitted, so the developer's command succeeds with the backend
down. And nothing fails the caller because telemetry failed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from observability.client import git
from observability.client.state import ActiveWorkUnit, LocalState
from observability.domain.events import (
    DevelopmentAttributes,
    DevelopmentEvent,
    DevelopmentEventType,
)
from observability.domain.work_unit import (
    AiObservationStatus,
    CompletionSource,
    WorkUnitSource,
)

if TYPE_CHECKING:
    from observability.client.config import ClientConfig
    from observability.client.context import RepoContext

# Values a developer can pass to say "no AI on this one" without us having to
# infer it. Anything else is taken as a tool name.
_NO_SIGNAL_ALIASES = frozenset({"none", "no", "off", "manual", "human"})


def resolve_observation(tool: str | None) -> tuple[AiObservationStatus, str | None]:
    """Map a declared tool to an observation status.

    Three outcomes, never two: an undeclared tool is ``unknown``, not "no AI".
    """
    if tool is None or not tool.strip():
        return AiObservationStatus.UNKNOWN, None
    normalised = tool.strip().lower()
    if normalised in _NO_SIGNAL_ALIASES:
        return AiObservationStatus.NO_OBSERVED_SIGNAL, None
    return AiObservationStatus.OBSERVED, normalised


@dataclass(frozen=True)
class LifecycleResult:
    """``ok`` is about the developer's command; ``delivered`` about telemetry."""

    ok: bool
    message: str
    work_unit: ActiveWorkUnit | None = None
    delivered: bool = False


class WorkUnitLifecycle:
    def __init__(
        self,
        *,
        context: RepoContext,
        config: ClientConfig,
        state: LocalState,
        sink: Any,
    ) -> None:
        self._ctx = context
        self._config = config
        self._state = state
        self._sink = sink

    # -- helpers ------------------------------------------------------------

    def _emit(
        self,
        event_type: DevelopmentEventType,
        *,
        work_unit_id: str,
        branch: str | None,
        attributes: DevelopmentAttributes | None = None,
    ) -> bool:
        return self._sink.emit(
            DevelopmentEvent(
                event_type=event_type,
                organization=self._config.organization,
                project=self._config.project,
                repository=self._config.repository,
                branch=branch,
                work_unit_id=work_unit_id,
                attributes=attributes or DevelopmentAttributes(),
            )
        )

    def _derived_target(self) -> tuple[str, str] | None:
        """(work_unit_id, branch) for the unit this branch is being measured as.

        Set on every branch, trunk included: a verification run or an AI session
        on `develop` belongs to that day's trunk activity, not to nothing.
        """
        if self._ctx.work_unit_id is None or self._ctx.branch is None:
            return None
        return self._ctx.work_unit_id, self._ctx.branch

    # -- commands -----------------------------------------------------------

    def start(
        self,
        *,
        tool: str | None = None,
        task_id: str | None = None,
        issue_id: str | None = None,
        model: str | None = None,
        force: bool = False,
    ) -> LifecycleResult:
        """Declare a work unit, enriching the branch's derived unit if there is one."""
        existing = self._state.load()
        if existing is not None and not force:
            return LifecycleResult(
                ok=False,
                work_unit=existing,
                message=(
                    f"A work unit is already declared ({existing.work_unit_id[:8]}, "
                    f"started {existing.started_at:%Y-%m-%d %H:%M} UTC). Close it with "
                    "`make work-end`, drop it with `make work-abandon`, or pass "
                    "FORCE=1 to replace it."
                ),
            )

        status, resolved_tool = resolve_observation(tool)
        derived = self._derived_target()
        # On a feature branch the declaration enriches the derived unit. On
        # trunk it gets one of its own: the derived unit there is a *window* of
        # everything that happened that day, and stamping one task id on it
        # would mislabel the rest.
        work_unit_id = (
            str(uuid.uuid4()) if derived is None or self._ctx.is_trunk else derived[0]
        )

        active = ActiveWorkUnit(
            work_unit_id=work_unit_id,
            organization=self._config.organization,
            project=self._config.project,
            repository=self._config.repository,
            branch=self._ctx.branch,
            task_id=task_id,
            issue_id=issue_id,
            declared_ai_status=status,
            ai_tool=resolved_tool,
            model=model,
            started_at=datetime.now(UTC),
            git_base_sha=(
                git.merge_base(self._ctx.trunk, self._ctx.root)
                if derived and not self._ctx.is_trunk and self._ctx.trunk
                else git.current_sha(self._ctx.root)
            ),
        )
        self._state.save(active)

        delivered = self._emit(
            DevelopmentEventType.WORK_UNIT_DECLARED,
            work_unit_id=active.work_unit_id,
            branch=active.branch,
            attributes=DevelopmentAttributes(
                work_unit_source=WorkUnitSource.MANUAL,
                is_trunk=self._ctx.is_trunk,
                activity_window=self._ctx.window,
                declared_ai_status=status,
                ai_tool=resolved_tool,
                ai_model=model,
                task_id=task_id,
                issue_id=issue_id,
                git_base_sha=active.git_base_sha,
            ),
        )
        how = (
            "explicit unit alongside this branch's activity window"
            if self._ctx.is_trunk
            else "enriching the branch's unit"
        )
        return LifecycleResult(
            ok=True,
            work_unit=active,
            delivered=delivered,
            message=f"Work unit {active.work_unit_id[:8]} declared ({how}).",
        )

    def status(self) -> LifecycleResult:
        active = self._state.load()
        if active is not None:
            return LifecycleResult(
                ok=True,
                work_unit=active,
                message=f"Declared work unit {active.work_unit_id[:8]} is open.",
            )
        derived = self._derived_target()
        if derived is None:
            return LifecycleResult(
                ok=False,
                message=(
                    "Nothing to observe here: this is not a git repository, or "
                    "HEAD is detached, so there is no branch to key a work unit on."
                ),
            )
        work_unit_id, branch = derived
        if self._ctx.is_trunk:
            return LifecycleResult(
                ok=True,
                message=(
                    f"Integration branch '{branch}' is observed automatically as "
                    f"activity window {self._ctx.window} (work unit "
                    f"{work_unit_id[:8]}). Commits, change size, verification and "
                    "AI sessions are all recorded; the window closes when the day "
                    "does, not when anything is merged."
                ),
            )
        return LifecycleResult(
            ok=True,
            message=(
                f"Branch '{branch}' is observed automatically as work unit "
                f"{work_unit_id[:8]}. No manual declaration is needed; "
                "`make work-start TASK=…` would attach a task id."
            ),
        )

    # -- verification ---------------------------------------------------------

    def _verification_target(
        self,
    ) -> tuple[str, str | None, ActiveWorkUnit | None] | None:
        active = self._state.load()
        if active is not None:
            return active.work_unit_id, active.branch, active
        derived = self._derived_target()
        if derived is None:
            return None
        return derived[0], derived[1], None

    def begin_verification(self) -> LifecycleResult:
        target = self._verification_target()
        if target is None:
            return LifecycleResult(
                ok=False, message="No work unit to verify against on this branch."
            )
        work_unit_id, branch, active = target
        attempt: int | None = None
        if active is not None:
            active.verification_attempts += 1
            attempt = active.verification_attempts
            self._state.save(active)
        delivered = self._emit(
            DevelopmentEventType.VERIFICATION_STARTED,
            work_unit_id=work_unit_id,
            branch=branch,
            attributes=DevelopmentAttributes(
                attempt=attempt,
                is_trunk=self._ctx.is_trunk,
                activity_window=self._ctx.window,
            ),
        )
        label = f"attempt {attempt}" if attempt else "attempt recorded"
        return LifecycleResult(
            ok=True,
            work_unit=active,
            delivered=delivered,
            message=f"Verification {label}.",
        )

    def finish_verification(
        self, *, passed: bool, duration_seconds: float | None = None
    ) -> LifecycleResult:
        """Record the outcome. ``duration_seconds`` is wall time of the wrapped
        command — never its output."""
        target = self._verification_target()
        if target is None:
            return LifecycleResult(ok=False, message="No work unit to verify against.")
        work_unit_id, branch, active = target
        if active is not None:
            active.last_verification_passed = passed
            if not passed:
                active.verification_failures += 1
            self._state.save(active)
        delivered = self._emit(
            DevelopmentEventType.VERIFICATION_PASSED
            if passed
            else DevelopmentEventType.VERIFICATION_FAILED,
            work_unit_id=work_unit_id,
            branch=branch,
            attributes=DevelopmentAttributes(
                attempt=active.verification_attempts if active else None,
                duration_seconds=duration_seconds,
                is_trunk=self._ctx.is_trunk,
                activity_window=self._ctx.window,
            ),
        )
        return LifecycleResult(
            ok=passed,
            work_unit=active,
            delivered=delivered,
            message=f"Verification {'passed' if passed else 'failed'}.",
        )

    # -- closing --------------------------------------------------------------

    def _close(self, event_type: DevelopmentEventType, verb: str) -> LifecycleResult:
        active = self._state.load()
        derived = self._derived_target()
        if active is None and derived is None:
            return LifecycleResult(ok=False, message=f"No work unit to {verb}.")
        if active is None and self._ctx.is_trunk:
            # A trunk window ends because time passed. Closing one by hand would
            # invent a completion, which is the one thing trunk must not have.
            return LifecycleResult(
                ok=False,
                message=(
                    f"Nothing to {verb} here: work on '{self._ctx.branch}' is "
                    "recorded as an activity window that closes on its own. "
                    "`make work-start` first if you want an explicit work unit."
                ),
            )

        if active is not None:
            work_unit_id, branch, base = (
                active.work_unit_id,
                active.branch,
                active.git_base_sha,
            )
        else:
            work_unit_id, branch = derived  # type: ignore[misc]
            base = (
                git.merge_base(self._ctx.trunk, self._ctx.root)
                if self._ctx.trunk
                else None
            )

        stats = git.change_stats(base, self._ctx.root)
        attributes = DevelopmentAttributes(
            completion_source=CompletionSource.MANUAL,
            work_unit_source=WorkUnitSource.MANUAL if active else None,
            git_base_sha=base,
            git_head_sha=git.current_sha(self._ctx.root),
            files_changed_count=stats.files_changed_count,
            lines_added=stats.lines_added,
            lines_deleted=stats.lines_deleted,
            commits_count=stats.commits_count,
            # The client is authoritative for its own local runs: events can
            # be dropped in flight, these counts cannot.
            verification_attempts=active.verification_attempts if active else None,
            verification_failures=active.verification_failures if active else None,
        )

        delivered = self._emit(
            event_type, work_unit_id=work_unit_id, branch=branch, attributes=attributes
        )
        # Cleared whether or not the event was delivered. The work really is
        # over; refusing to close it would punish the developer for an outage.
        self._state.clear()
        return LifecycleResult(
            ok=True,
            work_unit=active,
            delivered=delivered,
            message=(
                f"Work unit {work_unit_id[:8]} {verb}ed: {stats.files_changed_count} files, "
                f"+{stats.lines_added}/-{stats.lines_deleted}, {stats.commits_count} commits."
            ),
        )

    def end(self) -> LifecycleResult:
        return self._close(DevelopmentEventType.WORK_UNIT_COMPLETED, "complet")

    def abandon(self) -> LifecycleResult:
        return self._close(DevelopmentEventType.WORK_UNIT_ABANDONED, "abandon")
