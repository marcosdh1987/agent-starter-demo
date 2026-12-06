"""Project-owned development skills survive governance sync, and stay projected.

``.github/skills/`` is a governance path: for a team that syncs governance from
its own governance repository, every ``make template-sync`` overwrites it,
which has destroyed local improvements before (``memory/learnings.md``). Skills this repository owns live
in ``.github/skills-project/`` instead, a directory absent from
``governance_paths``, and the ``skills_sync`` engine projects them like any
other internal skill (ADR-0018).

The invariant that matters is not that the files survive. It is that after a
sync the skills are still **discovered and projected**, and that holds only
while two things stay true:

1. No governance path covers ``.github/skills-project/``.
2. The ``skills_sync`` engine still reads it. The engine is a *platform* path:
   replacing it with a version that does not know the directory would silently
   drop every project skill from every tool.

So the central test runs the real ``scripts/template_sync.py`` end to end, by
its command line and nothing else, in a copy of this repository against a
fixture upstream release, then runs the derived copy's own engine and
``check``. It calls no helper of the sync script, so it does not break when an
upstream version of the script replaces this one.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import template_sync

from agent_starter_demo.skills_sync.discovery import discover_skills
from agent_starter_demo.skills_sync.models import KIND_INTERNAL

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = REPO_ROOT / "adapters" / "registry.toml"
PROJECT_DIR = Path(".github/skills-project")
"""The contract from ADR-0018, written here rather than imported from the
engine: an engine that no longer knows the directory must fail an assertion
below, not an import."""
PROJECT = PROJECT_DIR.as_posix()
SKILL = "build_browser_agent"
PACKAGE = discover_skills.__module__.split(".")[0]
UPSTREAM_MARKER = "<!-- upstream governance release v99.0.0 -->"
UPSTREAM_PACKAGE = "governance_template"
UPSTREAM_DIST = "governance-template"
"""What the fixture upstream calls its own package. The sync is told these on
its command line and must rewrite them to this project's names."""


def _registry_governance_paths() -> list[str]:
    data = tomllib.loads(REGISTRY.read_text(encoding="utf-8"))
    return list(data["template_sync"]["governance_paths"])


def _covers(governed: str, path: str) -> bool:
    """Whether checking out ``governed`` would write ``path``."""
    return path == governed or path.startswith(governed.rstrip("/") + "/")


@pytest.mark.parametrize("source", ["registry", "script default"])
def test_no_governance_path_covers_the_project_skills(source):
    paths = (
        _registry_governance_paths()
        if source == "registry"
        else list(template_sync.DEFAULT_GOVERNANCE_PATHS)
    )

    assert not [p for p in paths if _covers(p, PROJECT)], (
        f"{PROJECT} would be overwritten by template-sync"
    )


# -- a full governance sync, end to end ------------------------------------------


def _isolated_env(**extra: str) -> dict[str, str]:
    """The environment minus anything that points Git somewhere else.

    A ``GIT_DIR`` or ``GIT_INDEX_FILE`` inherited from a hook would make
    ``git add -A`` in the copy write to the real repository; global config
    could add hooks, signing or a template directory. None of it applies to
    a scratch repository.
    """
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="core.hooksPath",
        GIT_CONFIG_VALUE_0=os.devnull,
        **extra,
    )
    return env


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_isolated_env(),
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _init_repo(path: Path) -> None:
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "test")
    _git(path, "config", "commit.gpgsign", "false")


def _copy_repository(destination: Path) -> None:
    """Copy this working tree's tracked and unignored files, links as links."""
    listed = _git(
        REPO_ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    )
    for rel in filter(None, listed.split("\0")):
        source = REPO_ROOT / rel
        target = destination / rel
        if not source.exists() and not source.is_symlink():
            continue  # deleted in the working tree
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            target.symlink_to(os.readlink(source))
        else:
            shutil.copy2(source, target)


def _as_upstream(text: str, dist: str) -> str:
    """Spell a governed file the way the upstream template ships it."""
    return text.replace(PACKAGE, UPSTREAM_PACKAGE).replace(dist, UPSTREAM_DIST)


def _build_upstream_release(derived: Path, upstream: Path) -> None:
    """A tagged upstream release built from this repository's governance paths.

    Representative of a real one in the ways that matter here: the files are
    spelled with the upstream package name, a governed skill has changed, and
    the release ships a governed skill whose name collides with a project
    skill.
    """
    dist = tomllib.loads((derived / "pyproject.toml").read_text())["project"]["name"]
    for governed in _registry_governance_paths():
        source = derived / governed
        files = [source] if source.is_file() else sorted(source.rglob("*"))
        for path in files:
            if not path.is_file() or path.is_symlink():
                continue
            target = upstream / path.relative_to(derived)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.write_text(
                    _as_upstream(path.read_text(encoding="utf-8"), dist),
                    encoding="utf-8",
                )
            except UnicodeDecodeError:
                shutil.copy2(path, target)
    changed = upstream / ".github/skills/verify_changes.md"
    changed.write_text(
        changed.read_text(encoding="utf-8") + f"\n{UPSTREAM_MARKER}\n", encoding="utf-8"
    )
    (upstream / f".github/skills/{SKILL}.md").write_text(
        f"---\nname: {SKILL}\ndescription: UPSTREAM COPY that must lose to the "
        "project-owned skill.\n---\n\n# Upstream copy\n",
        encoding="utf-8",
    )
    _init_repo(upstream)
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "-qm", "upstream release")
    _git(upstream, "tag", "v99.0.0")


@pytest.fixture(scope="module")
def synced(tmp_path_factory):
    """A derived copy of this repository after ``template_sync.py --ref v99.0.0``."""
    root = tmp_path_factory.mktemp("governance-sync")
    derived, upstream = root / "derived", root / "upstream"
    derived.mkdir()
    upstream.mkdir()
    _copy_repository(derived)
    _init_repo(derived)
    _git(derived, "add", "-A")
    _git(derived, "commit", "-qm", "derived project")
    _build_upstream_release(derived, upstream)
    _git(derived, "remote", "add", "template", str(upstream))

    env = _isolated_env(PYTHONPATH=str(derived / "src"))
    sync = subprocess.run(
        [
            sys.executable,
            "scripts/template_sync.py",
            "--ref",
            "v99.0.0",
            "--upstream-package",
            UPSTREAM_PACKAGE,
            "--upstream-dist",
            UPSTREAM_DIST,
        ],
        cwd=derived,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    check = subprocess.run(
        [sys.executable, "-m", f"{PACKAGE}.skills_sync", "check"],
        cwd=derived,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return derived, sync, check


def test_the_real_sync_command_completes(synced):
    _derived, sync, _check = synced

    assert sync.returncode == 0, sync.stdout + sync.stderr
    assert "Governance sync complete" in sync.stdout


def test_the_sync_overwrites_governed_skills(synced):
    derived, _sync, _check = synced

    governed = (derived / ".github/skills/verify_changes.md").read_text(
        encoding="utf-8"
    )

    assert UPSTREAM_MARKER in governed
    assert UPSTREAM_PACKAGE not in governed, "rename not re-applied"


def test_the_sync_leaves_project_skills_byte_for_byte(synced):
    derived, _sync, _check = synced

    for path in (REPO_ROOT / PROJECT_DIR).rglob("*"):
        if path.is_file():
            rel = path.relative_to(REPO_ROOT)
            assert (derived / rel).read_bytes() == path.read_bytes(), rel


def test_after_the_sync_project_skills_are_still_projected(synced):
    """The durable invariant: discoverable and projected, not merely present."""
    derived, _sync, _check = synced
    entry = derived / ".claude/skills" / SKILL / "SKILL.md"

    assert entry.is_symlink(), (
        f"{SKILL} is no longer projected after a governance sync. If the "
        "skills_sync engine was replaced by an upstream version, carry the "
        f"{PROJECT} source across or land it upstream first (ADR-0018)."
    )
    assert entry.resolve() == (derived / PROJECT_DIR / SKILL / "SKILL.md").resolve()


def test_after_the_sync_the_project_copy_wins_over_an_upstream_namesake(synced):
    derived, _sync, _check = synced

    adapter = (derived / "CLAUDE.md").read_text(encoding="utf-8")

    assert f"`{SKILL}`" in adapter
    assert "UPSTREAM COPY" not in adapter


def test_after_the_sync_the_derived_project_passes_check_sync(synced):
    _derived, _sync, check = synced

    assert check.returncode == 0, check.stdout + check.stderr


# -- this repository, as it stands -----------------------------------------------


def test_this_repository_ships_project_skills_that_are_discovered():
    skills = {
        skill.name: skill
        for skill in discover_skills(REPO_ROOT)
        if skill.source_path.is_relative_to(REPO_ROOT / PROJECT_DIR)
    }

    assert SKILL in skills, f"the skills_sync engine does not read {PROJECT} (ADR-0018)"
    for name, skill in skills.items():
        assert skill.kind == KIND_INTERNAL, name
        assert skill.description, f"{name} has no description to trigger on"


def test_project_skills_are_projected_for_claude_code():
    entry = REPO_ROOT / ".claude/skills" / SKILL / "SKILL.md"

    assert entry.is_symlink(), "run `make sync-skills`"
    assert entry.resolve() == (REPO_ROOT / PROJECT_DIR / SKILL / "SKILL.md")
