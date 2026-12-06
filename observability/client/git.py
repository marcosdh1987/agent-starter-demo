"""Read-only git metadata, aggregate only.

Every command here is a read. Nothing in this module can mutate a repository,
and nothing in it returns file names, file paths, diffs, commit messages or
source content — only counts and SHAs.

``git diff --shortstat`` is used deliberately in place of ``--numstat``: the
latter would put every changed path in this process's memory, and the safest
way to avoid leaking a path is never to read one.
"""

from __future__ import annotations

import logging
import re
import subprocess
from datetime import datetime
from pathlib import Path

from observability.domain.events import InProgressActivity
from observability.domain.work_unit import ChangeStats

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 10

# " 3 files changed, 42 insertions(+), 7 deletions(-)" — each clause optional.
_SHORTSTAT = re.compile(
    r"(?:(\d+) files? changed)?"
    r"(?:, (\d+) insertions?\(\+\))?"
    r"(?:, (\d+) deletions?\(-\))?"
)

# git@host:org/repo.git | https://host/org/repo.git — we keep org and repo and
# discard the host, so a private remote's address never leaves the machine.
_REMOTE = re.compile(r"[:/](?P<org>[^/:]+)/(?P<repo>[^/]+?)(?:\.git)?/?$")


def _run(args: list[str], cwd: Path) -> str | None:
    """Run a read-only git command, returning stdout or None on any failure."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s failed: %s", " ".join(args), exc)
        return None
    if result.returncode != 0:
        logger.debug("git %s exited %s", " ".join(args), result.returncode)
        return None
    return result.stdout.strip()


def _succeeds(args: list[str], cwd: Path) -> bool:
    """Run a read-only git command and report only whether it exited 0.

    Used where the answer *is* the exit code (``merge-base --is-ancestor``,
    ``diff --quiet``) so nothing is read into memory that need not be.
    """
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _parse_timestamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError:
        return None


def is_repository(cwd: Path) -> bool:
    return _run(["rev-parse", "--is-inside-work-tree"], cwd) == "true"


def hooks_dir(cwd: Path) -> Path | None:
    """Where git looks for hooks here — right inside a worktree too, where
    ``.git`` is a file and ``.git/hooks`` does not exist."""
    raw = _run(["rev-parse", "--git-path", "hooks"], cwd)
    if raw is None:
        return None
    path = Path(raw)
    return path if path.is_absolute() else cwd / path


def current_sha(cwd: Path) -> str | None:
    """HEAD's SHA, or None in a repository with no commits yet."""
    return _run(["rev-parse", "HEAD"], cwd)


def current_branch(cwd: Path) -> str | None:
    branch = _run(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    return branch or None


def repository_name(cwd: Path) -> str:
    """The repository's short name — never its remote URL."""
    remote = _run(["config", "--get", "remote.origin.url"], cwd)
    if remote:
        match = _REMOTE.search(remote)
        if match:
            return match.group("repo")
    toplevel = _run(["rev-parse", "--show-toplevel"], cwd)
    return Path(toplevel).name if toplevel else cwd.name


def organization_hint(cwd: Path) -> str | None:
    """The owner segment of the origin remote, if there is one."""
    remote = _run(["config", "--get", "remote.origin.url"], cwd)
    if not remote:
        return None
    match = _REMOTE.search(remote)
    return match.group("org") if match else None


def count_commits(
    base_sha: str,
    cwd: Path,
    *,
    first_parent: bool = False,
    no_merges: bool = False,
    merges_only: bool = False,
) -> int:
    """Commits in ``base_sha..HEAD``, optionally narrowed."""
    args = ["rev-list", "--count"]
    if first_parent:
        args.append("--first-parent")
    if no_merges:
        args.append("--no-merges")
    if merges_only:
        args.append("--merges")
    count = _run([*args, f"{base_sha}..HEAD"], cwd)
    try:
        return int(count) if count else 0
    except ValueError:
        return 0


def direct_change_stats(base_sha: str | None, cwd: Path) -> ChangeStats:
    """Change made *directly* on this branch, excluding anything merged in.

    On an integration branch, ``git diff base..HEAD`` counts every line a merge
    brought with it — work already measured on the branch it came from. Summing
    the per-commit shortstats of ``--first-parent --no-merges`` counts only the
    commits actually made here, so trunk activity and feature-branch work can be
    added up without counting the same lines twice.

    The counts are *activity*: a file touched by three commits counts three
    times, because that is what "how much changing happened here" means. Still
    aggregate-only — ``--shortstat`` never emits a path.
    """
    if not base_sha:
        return ChangeStats()

    raw = _run(
        [
            "log",
            "--first-parent",
            "--no-merges",
            "--shortstat",
            "--format=",
            f"{base_sha}..HEAD",
        ],
        cwd,
    )
    if raw is None:
        return ChangeStats()

    files = added = deleted = 0
    for line in raw.splitlines():
        match = _SHORTSTAT.match(line.strip())
        if not match:
            continue
        counts = match.groups()
        files += int(counts[0] or 0)
        added += int(counts[1] or 0)
        deleted += int(counts[2] or 0)

    return ChangeStats(
        files_changed_count=files,
        lines_added=added,
        lines_deleted=deleted,
        commits_count=count_commits(base_sha, cwd, first_parent=True, no_merges=True),
    )


def commits_since(base_sha: str, cwd: Path) -> int:
    """Number of commits made on top of ``base_sha``."""
    return count_commits(base_sha, cwd)


def change_stats(base_sha: str | None, cwd: Path) -> ChangeStats:
    """Aggregate change size between ``base_sha`` and the working tree.

    The comparison target is the working tree rather than HEAD on purpose: a
    work unit closed before its last commit is a normal thing, and reporting
    zero for it would be wrong. Untracked files are not counted — git does not
    diff what it does not track, and enumerating them would mean reading paths.
    """
    if not base_sha:
        return ChangeStats()

    raw = _run(["diff", "--shortstat", base_sha], cwd)
    if raw is None:
        # A base SHA git can no longer resolve (rebased, or a shallow clone).
        # Missing size data is better than invented size data.
        return ChangeStats(commits_count=commits_since(base_sha, cwd))

    match = _SHORTSTAT.match(raw)
    files, added, deleted = match.groups() if match else (None, None, None)
    return ChangeStats(
        files_changed_count=int(files or 0),
        lines_added=int(added or 0),
        lines_deleted=int(deleted or 0),
        commits_count=commits_since(base_sha, cwd),
    )


# -- branch topology, for deriving work units --------------------------------


def resolve_trunk(candidates: tuple[str, ...], cwd: Path) -> str | None:
    """Pick the integration branch work is measured against.

    ``origin/HEAD`` is asked first because it is what the remote says the
    default branch is; the configured names are the fallback for a clone with
    no remote. Returns a ref git can resolve, or None.
    """
    symbolic = _run(
        ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], cwd
    )
    if symbolic:
        return symbolic
    for name in candidates:
        if _run(["rev-parse", "--verify", "--quiet", name], cwd):
            return name
    return None


def short_branch_name(ref: str) -> str:
    """``origin/develop`` → ``develop``; ``develop`` → ``develop``."""
    return ref.split("/", 1)[1] if ref.startswith("origin/") else ref


def merge_base(trunk: str, cwd: Path) -> str | None:
    """Where the current branch diverged from trunk — the unit's base SHA."""
    return _run(["merge-base", trunk, "HEAD"], cwd)


def first_commit_at(base_sha: str, cwd: Path) -> datetime | None:
    """Committer timestamp of the first commit after ``base_sha``, if any."""
    log = _run(["log", "--reverse", "--format=%cI", f"{base_sha}..HEAD"], cwd)
    if not log:
        return None
    return _parse_timestamp(log.splitlines()[0])


def last_commit_at(cwd: Path) -> datetime | None:
    return _parse_timestamp(_run(["log", "-1", "--format=%cI"], cwd))


def commits_between(older_sha: str, cwd: Path) -> int | None:
    """Commits from ``older_sha`` to HEAD, or None when it is not an ancestor.

    None rather than a number after a rebase: the caller must decide what a
    rewritten history means, and this module must not guess for it.
    """
    if not _succeeds(["merge-base", "--is-ancestor", older_sha, "HEAD"], cwd):
        return None
    count = _run(["rev-list", "--count", f"{older_sha}..HEAD"], cwd)
    try:
        return int(count) if count else 0
    except ValueError:
        return None


def is_ancestor(sha: str, ref: str, cwd: Path) -> bool:
    """True when ``sha`` is reachable from ``ref`` — i.e. it has been merged.

    Works after the branch is deleted, as long as the commit objects exist,
    which is what makes it a better merge detector than ``branch --merged``.
    """
    return _succeeds(["merge-base", "--is-ancestor", sha, ref], cwd)


def working_tree_stats(cwd: Path) -> InProgressActivity:
    """Work in flight: how much the working tree differs from HEAD, in counts.

    ``git diff --shortstat HEAD`` covers tracked files, staged or not, without
    ever printing a path. Untracked files are *counted* from ``ls-files
    --others`` — the names pass through this process and are discarded; only
    the number leaves it. A repository with no commits yet has no HEAD to diff
    against and reports zeros rather than failing.
    """
    raw = _run(["diff", "--shortstat", "HEAD"], cwd)
    files = added = deleted = 0
    if raw:
        match = _SHORTSTAT.match(raw)
        if match:
            counts = match.groups()
            files = int(counts[0] or 0)
            added = int(counts[1] or 0)
            deleted = int(counts[2] or 0)
    untracked_raw = _run(["ls-files", "--others", "--exclude-standard"], cwd)
    untracked = len(untracked_raw.splitlines()) if untracked_raw else 0
    return InProgressActivity(
        dirty_files_count=files,
        untracked_files_count=untracked,
        lines_added=added,
        lines_deleted=deleted,
    )
