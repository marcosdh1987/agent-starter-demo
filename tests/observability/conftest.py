"""Fixtures for the Engineering Delivery Observatory suite."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from observability.client.config import ClientConfig, ObservabilityMode
from observability.client.context import resolve_context
from observability.domain.events import (
    AiObservation,
    AiObservationType,
    DevelopmentEvent,
    DevelopmentEventType,
    TelemetryRecord,
)
from observability.domain.work_unit import derive_work_unit_id

TRUNK = "develop"
FEATURE = "feat/checkout"


class RecordingSink:
    """Captures records instead of sending them. Never fails."""

    def __init__(self, *, delivers: bool = True) -> None:
        self.records: list[TelemetryRecord] = []
        self.delivers = delivers

    def emit(self, record: TelemetryRecord) -> bool:
        self.records.append(record)
        return self.delivers

    @property
    def kinds(self) -> list[str]:
        return [
            r.event_type.value
            if isinstance(r, DevelopmentEvent)
            else r.observation_type.value
            for r in self.records
        ]

    def of_type(self, kind: str) -> list[TelemetryRecord]:
        return [r for r, k in zip(self.records, self.kinds, strict=True) if k == kind]


class ExplodingSink:
    """A sink whose transport is broken, standing in for a downed collector."""

    def emit(self, record: TelemetryRecord) -> bool:
        return False


@pytest.fixture
def config() -> ClientConfig:
    return ClientConfig(
        mode=ObservabilityMode.LOCAL,
        endpoint="http://localhost:8095",
        organization="acme",
        project="checkout",
        repository="checkout-api",
        timeout_seconds=0.5,
        trunk_branches=(TRUNK,),
    )


def git_run(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def commit(repo: Path, name: str, body: str) -> None:
    (repo / name).write_text(body)
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-m", "change")


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A throwaway repository on ``develop`` with one commit.

    Real git rather than a mock: the whole point of the snapshot is that it
    speaks to git correctly, and a mocked ``subprocess.run`` would prove nothing.
    """
    git_run(tmp_path, "init", "-b", TRUNK)
    git_run(tmp_path, "config", "user.email", "test@example.invalid")
    git_run(tmp_path, "config", "user.name", "Test")
    git_run(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / "seed.txt").write_text("one\n")
    git_run(tmp_path, "add", ".")
    git_run(tmp_path, "commit", "-m", "seed")
    return tmp_path


@pytest.fixture
def feature_repo(git_repo: Path) -> Path:
    """The same repository, checked out on a feature branch."""
    git_run(git_repo, "checkout", "-q", "-b", FEATURE)
    return git_repo


def context_for(repo: Path, config: ClientConfig):
    return resolve_context(repo, config)


# -- record builders ---------------------------------------------------------


def _envelope(
    work_unit_id: str | None, branch: str | None, **kw: Any
) -> dict[str, Any]:
    branch_name = branch if branch is not None else FEATURE
    return {
        "organization": "acme",
        "project": "checkout",
        "repository": "checkout-api",
        "branch": branch_name,
        "work_unit_id": work_unit_id
        or derive_work_unit_id("checkout-api", branch_name),
        "occurred_at": kw.pop("occurred_at", datetime.now(UTC)),
        "attributes": kw,
    }


def event(
    kind: str,
    *,
    work_unit_id: str | None = None,
    branch: str | None = None,
    **attributes: Any,
) -> DevelopmentEvent:
    """Build a DevelopmentEvent with the boring dimensions filled in."""
    return DevelopmentEvent(
        event_type=DevelopmentEventType(kind),
        **_envelope(work_unit_id, branch, **attributes),
    )


def observation(
    kind: str = "ai_session_started",
    *,
    tool: str = "claude",
    work_unit_id: str | None = None,
    branch: str | None = None,
    session_id: str | None = "sess-1",
    model: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_usd: float | None = None,
    **attributes: Any,
) -> AiObservation:
    return AiObservation(
        observation_type=AiObservationType(kind),
        tool=tool,
        session_id=session_id,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        **_envelope(work_unit_id, branch, **attributes),
    )
