"""Ephemeral local state for the client.

``.observability/`` exists so that separate processes — a git hook now, a
Claude Code hook an hour later, a ``make work-end`` tomorrow — can refer to the
same work and avoid re-sending what they already sent. That is its entire
purpose. It is **not** the analytical store. Nothing reads it for metrics,
nothing aggregates it, and deleting it costs at most one duplicate snapshot and
the continuity of one explicitly declared work unit. The analytical store is
always behind the central Observatory.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from observability.domain.work_unit import AiObservationStatus

if TYPE_CHECKING:
    from pathlib import Path

STATE_DIR_NAME = ".observability"
STATE_FILE_NAME = "current-work-unit.json"
SNAPSHOT_FILE_NAME = "branches.json"

# Written into the state directory so it stays out of git even in a clone whose
# root .gitignore has drifted. Local state must never become a commit.
_SELF_IGNORE = "# Ephemeral local state. Never commit.\n*\n"


class ActiveWorkUnit(BaseModel):
    """An explicitly declared work unit — the manual override path."""

    model_config = ConfigDict(extra="forbid")

    work_unit_id: str
    organization: str
    project: str
    repository: str
    branch: str | None = None

    task_id: str | None = None
    issue_id: str | None = None

    declared_ai_status: AiObservationStatus = AiObservationStatus.UNKNOWN
    ai_tool: str | None = None
    model: str | None = None

    started_at: datetime
    git_base_sha: str | None = None

    verification_attempts: int = 0
    verification_failures: int = 0
    last_verification_passed: bool | None = None

    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def duration_seconds(self) -> float:
        return (datetime.now(UTC) - self.started_at).total_seconds()


class BranchMemory(BaseModel):
    """What the snapshotter last sent about one branch.

    ``window`` and ``window_base_sha`` are set for integration branches: trunk
    activity is measured per window, and the window needs a base to measure
    from that does not move when the window rolls.
    """

    model_config = ConfigDict(extra="forbid")

    fingerprint: str
    head_sha: str
    snapshot_at: datetime
    merged: bool = False
    window: str | None = None
    window_base_sha: str | None = None
    #: When activity on this branch was last reported — by a snapshot or by a
    #: heartbeat. Missing in state written by older clients; falls back to
    #: ``snapshot_at``.
    last_activity_at: datetime | None = None


class _StateFile:
    def __init__(self, root: Path, name: str) -> None:
        self.directory = root / STATE_DIR_NAME
        self.path = self.directory / name

    def read(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # A corrupt scratch file must not stop anyone from working.
            return None
        return loaded if isinstance(loaded, dict) else None

    def write(self, payload: str) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        ignore = self.directory / ".gitignore"
        if not ignore.exists():
            ignore.write_text(_SELF_IGNORE, encoding="utf-8")
        self.path.write_text(payload + "\n", encoding="utf-8")

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


class LocalState:
    """The explicitly declared work unit, if there is one."""

    def __init__(self, root: Path) -> None:
        self._file = _StateFile(root, STATE_FILE_NAME)
        self.directory = self._file.directory
        self.path = self._file.path

    def load(self) -> ActiveWorkUnit | None:
        raw = self._file.read()
        if raw is None:
            return None
        try:
            return ActiveWorkUnit.model_validate(raw)
        except ValueError:
            return None

    def save(self, work_unit: ActiveWorkUnit) -> None:
        self._file.write(work_unit.model_dump_json(indent=2))

    def clear(self) -> None:
        self._file.clear()


class SnapshotState:
    """Per-branch fingerprints, so a hook that fires every turn sends once."""

    def __init__(self, root: Path) -> None:
        self._file = _StateFile(root, SNAPSHOT_FILE_NAME)
        self.path = self._file.path

    def load(self) -> dict[str, BranchMemory]:
        raw = self._file.read() or {}
        branches: dict[str, BranchMemory] = {}
        for name, payload in raw.get("branches", {}).items():
            try:
                branches[name] = BranchMemory.model_validate(payload)
            except ValueError:
                continue
        return branches

    def save(self, branches: dict[str, BranchMemory]) -> None:
        payload = {
            "branches": {
                name: memory.model_dump(mode="json")
                for name, memory in branches.items()
            }
        }
        self._file.write(json.dumps(payload, indent=2))

    def clear(self) -> None:
        self._file.clear()
