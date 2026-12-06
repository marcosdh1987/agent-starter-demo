"""Work-unit vocabulary: the correlation key and the enums the wire uses.

A work unit is one span of development work with a delivery outcome. It is
*derived* from artifacts wherever possible, in this order of preference:

    pull request  →  branch  →  issue / task  →  explicit local declaration

The emitter derives from branches and accepts explicit declarations as an
override. The entity itself — the projection that folds every event into one
row per unit — lives in the central Observatory, not here. This module only
holds what every emitter and the backend must agree on: how the id is derived,
and the closed set of values a few fields may take.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

# Fixed namespace so every emitter — the git snapshot, the AI hook, the manual
# CLI, a future GitHub adapter — derives the same id for the same branch with
# no coordination. Changing it orphans every unit ever recorded.
WORK_UNIT_NAMESPACE = uuid.UUID("5f7c2a2e-6c1a-4b58-9f2e-3a9d4b2c1e01")


def derive_work_unit_id(repository: str, branch: str) -> str:
    """The correlation key: deterministic from repository and branch.

    Branch names get reused, and a reused name maps onto the same unit. That is
    accepted for now: the pull-request source resolves it later by carrying a
    PR number, which does not get reused.
    """
    return str(uuid.uuid5(WORK_UNIT_NAMESPACE, f"{repository}:{branch}"))


def trunk_window_label(when: datetime | date) -> str:
    """The window a piece of trunk activity belongs to. One calendar day (UTC).

    Trunk is never "finished", so a unit derived from it the way a feature
    branch is would stay open forever and make every duration meaningless.
    Windowing gives trunk activity a unit that closes on its own, without
    inventing a completion event that did not happen.
    """
    moment = when.date() if isinstance(when, datetime) else when
    return moment.isoformat()


def derive_trunk_work_unit_id(repository: str, branch: str, window: str) -> str:
    """Correlation key for one window of activity on an integration branch."""
    return str(uuid.uuid5(WORK_UNIT_NAMESPACE, f"{repository}:{branch}@{window}"))


class WorkUnitSource(StrEnum):
    """Which artifact produced the unit."""

    BRANCH = "branch"
    #: One window of activity on an integration branch. Real work, measured the
    #: same way as any other, but it is a span of time rather than a span of
    #: work: it has no completion to wait for.
    TRUNK = "trunk"
    MANUAL = "manual"
    #: Reserved for the GitHub adapter.
    PULL_REQUEST = "pull_request"


class CompletionSource(StrEnum):
    """How the unit was closed. Each carries a different confidence."""

    MANUAL = "manual"
    #: The branch became an ancestor of trunk. Misses squash merges, which the
    #: pull-request source will catch. Never inferred for trunk itself.
    MERGE_DETECTED = "merge_detected"
    #: A trunk activity window ended and a later one began.
    WINDOW_CLOSED = "window_closed"
    #: Reserved for the GitHub adapter.
    PULL_REQUEST_MERGED = "pull_request_merged"


class AiObservationStatus(StrEnum):
    """What was observed about AI involvement — not what actually happened.

    Three values, never two. Not observing a signal is not evidence of absence,
    and the only honest way to say so is to give "we saw nothing while
    instrumented" and "we were not looking" their own names.
    """

    OBSERVED = "observed"
    NO_OBSERVED_SIGNAL = "no_observed_signal"
    UNKNOWN = "unknown"


class VerificationStatus(StrEnum):
    """Outcome of *local* verification. Deliberately not called CI."""

    NOT_RUN = "not_run"
    PASSED = "passed"
    FAILED = "failed"


class ChangeStats(BaseModel):
    """Aggregate size of a change. Counts only — never names, never content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    files_changed_count: int = 0
    lines_added: int = 0
    lines_deleted: int = 0
    commits_count: int = 0
