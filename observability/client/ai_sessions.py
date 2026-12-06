"""AI evidence from the tool itself: session started, session ended.

Emitted by the Claude Code hooks in ``.claude/hooks/``. An observation says a
tool was present on a branch at a time — nothing about what was said, asked or
generated. The work-unit id is derived exactly as the git snapshot derives it,
so the observation lands on the unit without any matching step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from observability.domain.events import AiAttributes, AiObservation, AiObservationType
from observability.domain.work_unit import derive_work_unit_id

if TYPE_CHECKING:
    from observability.client.context import RepoContext


@dataclass(frozen=True)
class ObservationResult:
    emitted: bool
    delivered: bool
    message: str


class AiSessionRecorder:
    def __init__(
        self, *, context: RepoContext, organization: str, project: str, sink: Any
    ) -> None:
        self._ctx = context
        self._organization = organization
        self._project = project
        self._sink = sink

    def _record(
        self,
        kind: AiObservationType,
        *,
        tool: str,
        session_id: str | None,
        model: str | None,
        provider: str | None,
    ) -> ObservationResult:
        branch = self._ctx.branch
        if branch is None:
            return ObservationResult(False, False, "not on a branch")
        observation = AiObservation(
            observation_type=kind,
            tool=tool.strip().lower(),
            session_id=session_id,
            model=model,
            provider=provider,
            organization=self._organization,
            project=self._project,
            repository=self._ctx.repository,
            branch=branch,
            work_unit_id=self._ctx.work_unit_id
            or derive_work_unit_id(self._ctx.repository, branch),
            attributes=AiAttributes(
                is_trunk=self._ctx.is_trunk, activity_window=self._ctx.window
            ),
        )
        delivered = self._sink.emit(observation)
        return ObservationResult(True, delivered, f"{kind.value} on {branch}")

    def started(
        self,
        *,
        tool: str,
        session_id: str | None = None,
        model: str | None = None,
        provider: str | None = None,
    ) -> ObservationResult:
        return self._record(
            AiObservationType.SESSION_STARTED,
            tool=tool,
            session_id=session_id,
            model=model,
            provider=provider,
        )

    def ended(self, *, tool: str, session_id: str | None = None) -> ObservationResult:
        return self._record(
            AiObservationType.SESSION_ENDED,
            tool=tool,
            session_id=session_id,
            model=None,
            provider=None,
        )
