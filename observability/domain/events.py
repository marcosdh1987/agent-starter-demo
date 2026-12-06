"""The telemetry contract: delivery evidence and AI evidence, kept apart.

Two families share one envelope but never one table:

- ``DevelopmentEvent`` is *delivery evidence* — what git, a local verification
  run, and later GitHub and CI say happened to a unit of work.
- ``AiObservation`` is *AI evidence* — a tool reporting that it was present
  while that work happened, and later how many tokens it spent doing so.

They are separated because the questions they answer are separated: the first
family measures how software is delivered; the second is an explanatory
dimension laid over it. Nothing about the first depends on the second.

The schema is **closed**. Every field an event may carry is declared here with
a type; there is no free-form bag. That is the strongest privacy guarantee this
module can give: a caller cannot send what the contract has no field for, and
adding a field is a visible change to this file that the privacy tests inspect.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from observability.domain.work_unit import (
    AiObservationStatus,
    CompletionSource,
    WorkUnitSource,
)

# Bumped when a change to this module would break an already-deployed
# collector. v2: delivery evidence and AI evidence became separate families;
# work units became derivable from branches rather than declared. v3:
# integration branches carry work units too, windowed by day. v4: the free-form
# ``attributes`` bag became a closed, typed schema; ``activity_observed`` and
# ``in_progress_activity`` were added so the backend can reconstruct active
# engineering time.
SCHEMA_VERSION = 4


class TelemetryScope(StrEnum):
    """Which plane an event describes."""

    DEVELOPMENT = "development"
    #: Reserved. No code in this repository emits it; Langfuse owns that plane.
    AGENT_RUNTIME = "agent_runtime"


class DevelopmentEventType(StrEnum):
    """Delivery evidence. Only the first nine are emitted by this repository."""

    #: Aggregate git state of a branch: the automatic source of work units.
    BRANCH_SNAPSHOT = "branch_snapshot"
    #: A heartbeat: the branch did not change, but someone was working on it.
    #: What the backend uses to reconstruct active engineering time.
    ACTIVITY_OBSERVED = "activity_observed"
    #: A developer explicitly declared a work unit (manual override).
    WORK_UNIT_DECLARED = "work_unit_declared"
    WORK_UNIT_COMPLETED = "work_unit_completed"
    WORK_UNIT_ABANDONED = "work_unit_abandoned"
    #: Local verification — tests, lint, ``make check``. Not CI.
    VERIFICATION_STARTED = "verification_started"
    VERIFICATION_PASSED = "verification_passed"
    VERIFICATION_FAILED = "verification_failed"
    #: Emitted by the snapshot when a previously seen branch is merged.
    BRANCH_MERGED = "branch_merged"

    # --- Reserved for the GitHub / CI / deployment sources. Not emitted. ---
    PULL_REQUEST_OPENED = "pull_request_opened"
    PULL_REQUEST_MERGED = "pull_request_merged"
    PULL_REQUEST_CLOSED = "pull_request_closed"
    REVIEW_REQUESTED = "review_requested"
    REVIEW_SUBMITTED = "review_submitted"
    CI_STARTED = "ci_started"
    CI_PASSED = "ci_passed"
    CI_FAILED = "ci_failed"
    DEPLOYMENT_STARTED = "deployment_started"
    DEPLOYMENT_SUCCEEDED = "deployment_succeeded"
    DEPLOYMENT_FAILED = "deployment_failed"


EMITTED_EVENT_TYPES = frozenset(
    {
        DevelopmentEventType.BRANCH_SNAPSHOT,
        DevelopmentEventType.ACTIVITY_OBSERVED,
        DevelopmentEventType.WORK_UNIT_DECLARED,
        DevelopmentEventType.WORK_UNIT_COMPLETED,
        DevelopmentEventType.WORK_UNIT_ABANDONED,
        DevelopmentEventType.VERIFICATION_STARTED,
        DevelopmentEventType.VERIFICATION_PASSED,
        DevelopmentEventType.VERIFICATION_FAILED,
        DevelopmentEventType.BRANCH_MERGED,
    }
)

#: Accepted by the backend, never produced by anything in this repository.
RESERVED_EVENT_TYPES = frozenset(DevelopmentEventType) - EMITTED_EVENT_TYPES


class SnapshotTrigger(StrEnum):
    """What caused a snapshot or heartbeat. A dimension for activity windows."""

    COMMIT = "commit"
    CHECKOUT = "checkout"
    AI_SESSION_START = "ai_session_start"
    AI_TURN = "ai_turn"
    AI_SESSION_END = "ai_session_end"
    MANUAL = "manual"


class AiObservationType(StrEnum):
    """AI evidence. A tool saying "I was here", and later "this is what I cost"."""

    SESSION_STARTED = "ai_session_started"
    SESSION_ENDED = "ai_session_ended"
    #: Reserved for a gateway source such as LiteLLM: tokens and cost. Not emitted.
    USAGE = "ai_usage"


EMITTED_OBSERVATION_TYPES = frozenset(
    {AiObservationType.SESSION_STARTED, AiObservationType.SESSION_ENDED}
)


# Privacy is a property of the contract, not of the caller's good intentions.
# With a closed schema these lists are the second line of defence: they refuse
# a forbidden key *by name* before pydantic refuses it as unknown, so the error
# says "this is not allowed" rather than "this is not a field", and the tests
# check every declared field name against them.
FORBIDDEN_ATTRIBUTE_KEYS = frozenset(
    {
        # Identity — the contract must stay unattributable.
        "author",
        "committer",
        "developer",
        "developer_name",
        "email",
        "employee_id",
        "login",
        "user",
        "user_id",
        "username",
        # Model interaction content.
        "completion",
        "completions",
        "messages",
        "prompt",
        "prompts",
        "transcript",
        # Code and change content.
        "commit_message",
        "commit_messages",
        "content",
        "diff",
        "file_contents",
        "file_names",
        "file_paths",
        "filename",
        "filepath",
        "files",
        "path",
        "paths",
        "patch",
        "source",
        "source_code",
        # Environment and terminal.
        "env",
        "environ",
        "remote_url",
        "stderr",
        "stdout",
    }
)

# Substring guards catch the variants an allowlist of exact names never will —
# ``git_author_email``, ``openai_api_key``, ``bearer_token``.
# ``token`` alone is deliberately absent: ``input_tokens`` is legitimate
# usage data, and the credential shapes are named precisely below instead.
FORBIDDEN_ATTRIBUTE_MARKERS = (
    "access_token",
    "api_key",
    "auth_token",
    "bearer",
    "credential",
    "email",
    "password",
    "refresh_token",
    "secret",
)


def is_forbidden_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in FORBIDDEN_ATTRIBUTE_KEYS or any(
        marker in lowered for marker in FORBIDDEN_ATTRIBUTE_MARKERS
    )


def reject_sensitive_keys(attributes: dict[str, Any]) -> dict[str, Any]:
    """Return ``attributes`` unchanged, or raise if a key is forbidden.

    Nested dictionaries are checked too, so the guard holds for any typed
    sub-model that is fed from a dict.
    """
    for key, value in attributes.items():
        if is_forbidden_key(key):
            raise ValueError(
                f"'{key}' may not be sent as telemetry: the Engineering Delivery "
                "Observatory collects aggregate operational metadata only. See "
                "docs/engineering-delivery-observatory.md → Privacy & Data "
                "Collection."
            )
        if isinstance(value, dict):
            reject_sensitive_keys(value)
    return attributes


class _Closed(BaseModel):
    """A typed, frozen record that refuses unknown and forbidden keys."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _no_sensitive_keys(cls, value: Any) -> Any:
        if isinstance(value, dict):
            reject_sensitive_keys(value)
        return value


class InProgressActivity(_Closed):
    """The working tree relative to HEAD: work in flight, not delivered work.

    Counts only. ``dirty_files_count`` is tracked files with staged or unstaged
    changes; ``untracked_files_count`` is new files git does not track yet.
    Neither says which files, and the line counts come from ``--shortstat``,
    which never prints a path.
    """

    dirty_files_count: int = 0
    untracked_files_count: int = 0
    lines_added: int = 0
    lines_deleted: int = 0

    @property
    def is_dirty(self) -> bool:
        return self.dirty_files_count > 0 or self.untracked_files_count > 0


class DevelopmentAttributes(_Closed):
    """Everything a delivery event may say. Every field is a count, a SHA, a
    timestamp, a closed enum, or a name of a branch or tool.

    Which fields are set depends on the event type — a snapshot carries the git
    counts, a verification event carries ``attempt`` and ``duration_seconds`` —
    but they live on one model so the backend has one column set to land.
    """

    # -- provenance ---------------------------------------------------------
    trigger: SnapshotTrigger | None = None
    work_unit_source: WorkUnitSource | None = None
    is_trunk: bool | None = None
    activity_window: str | None = None
    trunk: str | None = None
    trunk_resolved: bool | None = None

    # -- git evidence -------------------------------------------------------
    git_base_sha: str | None = None
    git_head_sha: str | None = None
    commits_count: int | None = None
    merge_commits_count: int | None = None
    new_commits: int | None = None
    files_changed_count: int | None = None
    lines_added: int | None = None
    lines_deleted: int | None = None
    first_commit_at: datetime | None = None
    last_commit_at: datetime | None = None
    #: Lower bound of the activity interval a heartbeat closes; ``occurred_at``
    #: is its upper bound.
    previous_activity_at: datetime | None = None
    in_progress_activity: InProgressActivity | None = None

    # -- AI instrumentation -------------------------------------------------
    ai_instrumented: bool | None = None
    instrumentation: list[str] = Field(default_factory=list)

    # -- lifecycle ----------------------------------------------------------
    completion_source: CompletionSource | None = None
    declared_ai_status: AiObservationStatus | None = None
    ai_tool: str | None = None
    ai_model: str | None = None
    task_id: str | None = None
    issue_id: str | None = None

    # -- local verification -------------------------------------------------
    attempt: int | None = None
    duration_seconds: float | None = None
    verification_attempts: int | None = None
    verification_failures: int | None = None


class AiAttributes(_Closed):
    """Where an AI session was observed. Nothing about what happened in it."""

    is_trunk: bool | None = None
    activity_window: str | None = None


class _Envelope(_Closed):
    """What every piece of evidence carries: when, about which work, and where.

    ``extra="forbid"`` is load-bearing: it is what stops a future caller from
    quietly adding ``developer_email`` at the top level and turning a delivery
    dashboard into a personnel report.
    """

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    schema_version: int = SCHEMA_VERSION
    telemetry_scope: TelemetryScope = TelemetryScope.DEVELOPMENT
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    # The aggregation dimensions the backend is allowed to use.
    organization: str
    project: str
    repository: str
    branch: str | None = None

    #: Correlation key. Derived from repository + branch by both the git
    #: snapshot and the AI hook, so the two converge without coordination.
    work_unit_id: str

    def to_wire(self) -> dict[str, Any]:
        """Serialise for the HTTP sink, with timestamps as ISO-8601 strings.

        Unset fields are sent as ``null`` rather than omitted, so the backend
        sees one stable shape per family.
        """
        return self.model_dump(mode="json")


class DevelopmentEvent(_Envelope):
    """Delivery evidence about one unit of work."""

    event_type: DevelopmentEventType
    attributes: DevelopmentAttributes = Field(default_factory=DevelopmentAttributes)


class AiObservation(_Envelope):
    """AI evidence: a tool was present, or a gateway reports what it spent.

    ``session_id`` is the tool's own opaque identifier for a session. It pairs
    a start with an end and lets sessions be counted; it identifies nobody.
    """

    observation_type: AiObservationType
    tool: str
    session_id: str | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    attributes: AiAttributes = Field(default_factory=AiAttributes)


TelemetryRecord = DevelopmentEvent | AiObservation
