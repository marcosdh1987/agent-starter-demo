"""Where a persistent browser session may live.

A persistent profile holds a signed-in session: cookies and local storage that
are as good as a password for whatever site they belong to. Two rules follow,
both proven in a production browser agent built from this template:

- **Never inside a Git worktree.** A profile in the repository is one
  ``git add .`` away from being published. Resolution refuses any path with a
  ``.git`` in itself or an ancestor.
- **Never a person's everyday browser profile.** Pointing the agent at the
  Chrome or Firefox profile someone browses with hands it every session they
  have. The agent gets its own profile, signed into by hand once.

No default location: an empty setting means an ephemeral session, and
persistence is a decision someone writes down.
"""

from __future__ import annotations

from pathlib import Path

# Lower-cased path fragments of the profile directories everyday browsers use
# on macOS, Linux and Windows. Not exhaustive; a guard against the obvious
# mistake, not a sandbox.
_EVERYDAY_PROFILE_MARKERS = (
    "/google/chrome",
    "/google-chrome",
    "/bravesoftware/",
    "/microsoft/edge",
    "/microsoft edge",
    "/.config/chromium",
    "/application support/chromium",
    "/mozilla/firefox",
    "/.mozilla/firefox",
    "/library/safari",
)


class UnsafeProfileDirError(ValueError):
    """The configured profile directory would expose a session."""


def resolve_profile_dir(configured: str) -> Path | None:
    """Return the absolute profile directory, or ``None`` for an ephemeral session.

    Raises:
        UnsafeProfileDirError: if the path is inside a Git worktree or looks
            like an everyday browser's profile.
    """
    if not configured.strip():
        return None
    path = Path(configured.strip()).expanduser().resolve()
    if any((candidate / ".git").exists() for candidate in (path, *path.parents)):
        raise UnsafeProfileDirError(
            f"BROWSER_PROFILE_DIR={path} is inside a Git worktree. A browser "
            "profile holds a signed-in session; keep it outside any repository."
        )
    lowered = path.as_posix().lower() + "/"
    if any(marker in lowered for marker in _EVERYDAY_PROFILE_MARKERS):
        raise UnsafeProfileDirError(
            f"BROWSER_PROFILE_DIR={path} looks like an everyday browser's "
            "profile. Give the agent its own directory and sign in by hand once."
        )
    return path


def ensure_profile_dir(path: Path) -> Path:
    """Create ``path`` if needed and make it private to the current user."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


__all__ = ["UnsafeProfileDirError", "ensure_profile_dir", "resolve_profile_dir"]
