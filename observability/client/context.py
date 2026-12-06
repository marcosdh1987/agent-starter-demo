"""Where am I, and which work unit is this?

Resolved once per command and shared by the snapshotter, the AI session
recorder and the manual lifecycle, so all three derive the same work-unit id
from the same repository and branch. That shared derivation *is* the
correlation strategy for this MVP: no timestamps need matching when every
emitter already agrees on the key.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from observability.client import git
from observability.domain.work_unit import (
    derive_trunk_work_unit_id,
    derive_work_unit_id,
    trunk_window_label,
)

if TYPE_CHECKING:
    from pathlib import Path

    from observability.client.config import ClientConfig

# The hook script's name is what the snapshot looks for in the repository's
# committed Claude Code settings. Its presence is what lets a silent branch be
# reported as "no observed signal" rather than "unknown".
CLAUDE_HOOK_MARKER = "observability_hook.sh"


@dataclass(frozen=True)
class RepoContext:
    root: Path
    repository: str
    branch: str | None
    #: The integration ref work is measured against, e.g. ``origin/develop``.
    trunk: str | None
    #: Every name that counts as an integration branch here.
    trunk_names: frozenset[str]
    #: True on an integration branch or in detached HEAD. This changes the
    #: *lifecycle* only — trunk work is measured like any other work; it simply
    #: has no completion to infer from merge ancestry.
    is_trunk: bool
    #: Derived correlation key. None only outside a repository or on a detached
    #: HEAD, where there is no branch to key on.
    work_unit_id: str | None
    #: Set on trunk: the activity window `work_unit_id` covers.
    window: str | None
    #: Which AI tools are wired to report sessions in this repository.
    instrumentation: tuple[str, ...]

    @property
    def ai_instrumented(self) -> bool:
        return bool(self.instrumentation)


def detect_ai_instrumentation(root: Path) -> tuple[str, ...]:
    """Which tools will report sessions here, judged from committed config.

    Only committed configuration is inspected — never transcripts, never the
    user's home directory. A repository either ships the hook or it does not.
    """
    found: list[str] = []
    settings = root / ".claude" / "settings.json"
    if settings.is_file():
        try:
            text = settings.read_text(encoding="utf-8")
            json.loads(text)
        except (OSError, ValueError):
            text = ""
        if CLAUDE_HOOK_MARKER in text:
            found.append("claude")
    return tuple(found)


def resolve_context(
    root: Path, config: ClientConfig, now: datetime | None = None
) -> RepoContext:
    if not git.is_repository(root):
        return RepoContext(
            root=root,
            repository=config.repository,
            branch=None,
            trunk=None,
            trunk_names=frozenset(config.trunk_branches),
            is_trunk=True,
            work_unit_id=None,
            window=None,
            instrumentation=(),
        )

    branch = git.current_branch(root)
    trunk = git.resolve_trunk(config.trunk_branches, root)
    trunk_names = set(config.trunk_branches)
    if trunk:
        trunk_names.add(git.short_branch_name(trunk))
    is_trunk = branch is None or branch == "HEAD" or branch in trunk_names
    resolved_branch = None if branch in (None, "HEAD") else branch

    # Trunk gets a *windowed* unit rather than no unit at all: its work is
    # measured like any other, it simply has no completion to wait for.
    window = (
        trunk_window_label(now or datetime.now(UTC))
        if is_trunk and resolved_branch
        else None
    )
    if resolved_branch is None:
        work_unit_id = None
    elif window is not None:
        work_unit_id = derive_trunk_work_unit_id(
            config.repository, resolved_branch, window
        )
    else:
        work_unit_id = derive_work_unit_id(config.repository, resolved_branch)

    return RepoContext(
        root=root,
        repository=config.repository,
        branch=resolved_branch,
        trunk=trunk,
        trunk_names=frozenset(trunk_names),
        is_trunk=is_trunk,
        work_unit_id=work_unit_id,
        window=window,
        instrumentation=detect_ai_instrumentation(root),
    )
