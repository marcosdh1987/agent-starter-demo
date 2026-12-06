"""Bootstrap a fresh clone of the template as a new project.

Renames the ``langchain_agent`` package to a new name, rewrites every
reference on an explicit allowlist, and prepares the working tree so the
``make init`` chain (install, sync-skills, template-remote-setup, ci) can
finish the job.

Stdlib-only on purpose: this script must run on a fresh clone before any
virtual environment or dev dependency exists (``python3 scripts/init_project.py``).

Lines pointing at the upstream template repository
(``git@github.com:...ml-python-base.git``) are never rewritten — the
template-sync workflow (docs/template-sync.md) depends on them.

Two distinct package names matter here, and conflating them breaks one of the
two flows this module serves:

- ``UPSTREAM_PACKAGE`` is the package name used by the governance template
  (``ml-python-base``). ``scripts/template_sync.py`` rewrites it to *this*
  repository's package in the governance files it pulls from an upstream tag.
- ``OLD_PACKAGE`` is what this repository ships today. ``make init NAME=x``
  rewrites it to the name a downstream project chooses.
"""

from __future__ import annotations

import argparse
import keyword
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Governance template identifiers — consumed by scripts/template_sync.py.
UPSTREAM_PACKAGE = "ml_python_base"
UPSTREAM_DIST = "ml-python-base"

# This repository's own identifiers — consumed by `make init NAME=x`.
OLD_PACKAGE = "langchain_agent"
OLD_DIST = "ml-langchain-agent"

# Lines that must keep pointing at the upstream template repo.
UPSTREAM_URL_PATTERN = re.compile(r"git@github\.com:\S*ml-python-base\.git")

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
RESERVED_NAMES = frozenset({"src", "tests", "scripts", OLD_PACKAGE, UPSTREAM_PACKAGE})

# Files rewritten on rename, relative to the repo root. Globs cover the
# package and test sources; missing entries are skipped (mini repos in tests
# do not reproduce the whole tree).
REWRITE_ALLOWLIST: tuple[str, ...] = (
    "pyproject.toml",
    "docs/building-your-agent.md",
    "docs/engineering-delivery-observatory.md",
    "blueprints/README.md",
    "Makefile",
    "README.md",
    "adapters/registry.toml",
    "langgraph.json",
    "Dockerfile.api",
    "docker-compose.yml",
    "docs/harness-architecture.md",
    "docs/skills-management.md",
    "docs/template-sync.md",
    "docs/architecture-migration.md",
    ".github/agents/README.md",
    ".github/portability.md",
    ".github/domain-boundaries.md",
    ".devcontainer/devcontainer.json",
)
REWRITE_GLOBS: tuple[str, ...] = (
    "src/**/*.py",
    "tests/**/*.py",
    # Runnable examples import the package by name; without this an
    # initialized project ships an example that cannot import anything.
    "examples/**/*.py",
    # Blueprints import the package too. Only the chosen one survives, and
    # it is copied into src/ before this runs -- but rewriting the directory
    # as well keeps a --dry-run preview honest about what would change.
    "blueprints/**/*.py",
    # Project-owned development skills name package paths and imports; a
    # skill that points at `langchain_agent` in a renamed project misleads
    # the assistant reading it.
    ".github/skills-project/**/*.md",
)

# Never rewritten: these test the init mechanism itself and reference the
# template's original package name on purpose.
REWRITE_EXCLUDE_PREFIXES: tuple[str, ...] = ("tests/init_project/",)

# The harness engine is tooling, not product code: it moves with the package
# rename like any other module, so it needs no special handling here. Listed
# only to make the intent explicit for readers of the template.
ENGINE_PACKAGE_PATH = "src/{package}/skills_sync"


class InitError(Exception):
    """Raised when initialization cannot proceed."""


def validate_name(name: str) -> str:
    """Validate the new package name and return it."""
    if not NAME_PATTERN.match(name):
        raise InitError(
            f"invalid name {name!r}: use lowercase letters, digits, and "
            "underscores, starting with a letter (e.g. my_project)"
        )
    if keyword.iskeyword(name):
        raise InitError(f"invalid name {name!r}: it is a Python keyword")
    if name in RESERVED_NAMES:
        raise InitError(f"invalid name {name!r}: reserved")
    return name


def ensure_clean_git_tree(root: Path, force: bool) -> None:
    """Refuse to run on a dirty git tree unless forced."""
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise InitError(f"not a git repository (or git failed): {root}")
    if result.stdout.strip() and not force:
        raise InitError(
            "git working tree is dirty — commit or stash first, or re-run with --force"
        )


def purge_pycache(root: Path, dry_run: bool) -> int:
    """Remove __pycache__ directories under src/ and tests/."""
    removed = 0
    for base in ("src", "tests"):
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for cache_dir in sorted(base_dir.rglob("__pycache__")):
            removed += 1
            print(f"  purge {cache_dir.relative_to(root)}")
            if not dry_run:
                shutil.rmtree(cache_dir)
    return removed


def rewrite_text(
    text: str,
    name: str,
    dist_name: str,
    *,
    old_package: str = OLD_PACKAGE,
    old_dist: str = OLD_DIST,
) -> tuple[str, int, int]:
    """Replace package tokens line by line, preserving upstream URLs.

    Defaults rewrite *this* repository's package (the `make init` flow).
    ``scripts/template_sync.py`` overrides the pair with the upstream template
    identifiers so governance files pulled from a tag end up referencing the
    local package instead.

    Returns the new text, the number of replacements, and the number of
    lines skipped because they reference the upstream template repository.
    """
    new_lines: list[str] = []
    replaced = 0
    skipped = 0
    for line in text.splitlines(keepends=True):
        if UPSTREAM_URL_PATTERN.search(line):
            skipped += 1
            new_lines.append(line)
            continue
        replaced += line.count(old_package) + line.count(old_dist)
        new_lines.append(line.replace(old_package, name).replace(old_dist, dist_name))
    return "".join(new_lines), replaced, skipped


def iter_rewrite_targets(root: Path) -> list[Path]:
    """Resolve allowlist entries and globs to existing files."""
    targets: list[Path] = []
    for rel in REWRITE_ALLOWLIST:
        path = root / rel
        if path.is_file():
            targets.append(path)
    for pattern in REWRITE_GLOBS:
        targets.extend(
            p
            for p in sorted(root.glob(pattern))
            if p.is_file()
            and not str(p.relative_to(root)).startswith(REWRITE_EXCLUDE_PREFIXES)
        )
    return targets


def rewrite_references(root: Path, name: str, dist_name: str, dry_run: bool) -> None:
    """Rewrite every allowlisted file that mentions the old name."""
    for path in iter_rewrite_targets(root):
        original = path.read_text(encoding="utf-8")
        updated, replaced, skipped = rewrite_text(original, name, dist_name)
        if replaced == 0 and skipped == 0:
            continue
        note = f" ({skipped} upstream URL line(s) preserved)" if skipped else ""
        print(f"  rewrite {path.relative_to(root)}: {replaced} replacement(s){note}")
        if not dry_run and updated != original:
            path.write_text(updated, encoding="utf-8")


def rename_package_dir(root: Path, name: str, dry_run: bool) -> None:
    """Rename src/langchain_agent to src/<name>."""
    old_dir = root / "src" / OLD_PACKAGE
    new_dir = root / "src" / name
    if not old_dir.is_dir():
        raise InitError(
            f"src/{OLD_PACKAGE} not found — this clone looks already initialized"
        )
    if new_dir.exists():
        raise InitError(f"src/{name} already exists")
    print(f"  rename src/{OLD_PACKAGE} -> src/{name}")
    if not dry_run:
        old_dir.rename(new_dir)


def create_env_file(root: Path, dry_run: bool) -> None:
    """Copy .env.example to .env when no .env exists yet."""
    env_file = root / ".env"
    example = root / ".env.example"
    if env_file.exists():
        print("  keep existing .env")
        return
    if not example.is_file():
        print("  skip .env (no .env.example found)")
        return
    print("  create .env from .env.example")
    if not dry_run:
        shutil.copyfile(example, env_file)


BLUEPRINTS_DIR = "blueprints"
DEFAULT_BLUEPRINT = "reflection"

# Everything here is study material for the Claude Certified Architect exam.
# A new project should not carry it: the template repository keeps it, and a
# fresh clone is one `git clone` away if you want to study later.
STUDY_MATERIAL = (
    "learning",
    "docs/certification-map.md",
    "notebooks/D1_AgentArchitecture_Orchestration.ipynb",
    "notebooks/D2_ToolDesign_MCP.ipynb",
    "notebooks/D3_ClaudeCodeConfiguration.ipynb",
    "notebooks/D4_PromptEngineering_StructuredOutput.ipynb",
    "notebooks/D5_ContextManagement_Reliability.ipynb",
    "tests/test_certification.py",
    "tests/test_certification_map.py",
    "tests/test_claude_rules.py",
    "tests/test_init_blueprints.py",
    "docs/superpowers",
)


# Optional capabilities a new project does not carry unless it asks for them
# with `make init ... WITH=inspector,skills,browser`. They are complete, tested and
# off by default at runtime either way; leaving them out is about how much
# code a small agent has to read and maintain, not about what it loads.
#
# Paths use the template's package name; `run` removes them before the rename.
INSPECTOR_PATHS = (
    "src/langchain_agent/infrastructure/inspector",
    "src/langchain_agent/interface/inspector",
    "examples/inspector_demo.py",
    "tests/test_inspector_app.py",
    "tests/test_inspector_demo_example.py",
    "tests/test_inspector_recorder.py",
    "tests/test_inspector_store.py",
    "docs/agent-inspector.md",
    # The recorder labels skill activations, so the skill vocabulary travels
    # with the inspector and is dropped only when both features are.
    "src/langchain_agent/domain/skills",
    "tests/test_skill_domain.py",
)
SKILLS_PATHS = (
    "src/langchain_agent/application/skill_registry.py",
    "src/langchain_agent/application/skill_service.py",
    "src/langchain_agent/infrastructure/skills",
    "src/langchain_agent/infrastructure/graph/skills.py",
    "examples/skills_agent.py",
    "examples/skills_eval.py",
    "examples/runtime_skills",
    "tests/test_skill_graph.py",
    "tests/test_skill_loader.py",
    "tests/test_skill_registry.py",
    "tests/test_skills_example.py",
    "docs/runtime-skills.md",
)
BROWSER_PATHS = (
    "src/langchain_agent/domain/browser",
    "src/langchain_agent/application/browser_service.py",
    "src/langchain_agent/infrastructure/browser",
    "src/langchain_agent/infrastructure/tools/browser.py",
    "src/langchain_agent/interface/cli/browser_login.py",
    "examples/browser_agent.py",
    "examples/browser_site",
    "tests/test_browser_domain.py",
    "tests/test_browser_service.py",
    "tests/test_browser_worker.py",
    "tests/test_browser_infrastructure.py",
    "tests/test_browser_tools.py",
    "tests/test_browser_example.py",
    "tests/test_browser_live.py",
    "docs/browser-automation.md",
)
OPTIONAL_FEATURES = {
    "inspector": INSPECTOR_PATHS,
    "skills": SKILLS_PATHS,
    "browser": BROWSER_PATHS,
}
# The skills demo and its tests record their runs through the inspector.
FEATURE_REQUIRES = {"skills": ("inspector",)}
# Paths that belong to a combination of features rather than to one. Each is
# kept only when every feature it names is kept: the browser tool behind a
# runtime skill means nothing in a project that has only one of the two.
COMBINED_FEATURE_PATHS: dict[tuple[str, ...], tuple[str, ...]] = {
    ("browser", "skills"): (
        "examples/browser_skills",
        "examples/browser_skills_agent.py",
        "tests/test_browser_skills.py",
    ),
}


def parse_features(raw: str) -> frozenset[str]:
    """Parse ``WITH=a,b`` into the set of features to keep, with what they need."""
    names = {part.strip().lower() for part in raw.replace(" ", ",").split(",")}
    names.discard("")
    names.discard("none")
    unknown = sorted(names - set(OPTIONAL_FEATURES))
    if unknown:
        raise InitError(
            f"unknown feature(s): {', '.join(unknown)} — "
            f"valid: {', '.join(sorted(OPTIONAL_FEATURES))}"
        )
    for name in list(names):
        names.update(FEATURE_REQUIRES.get(name, ()))
    return frozenset(names)


def _remove(root: Path, relative: str, reason: str, dry_run: bool) -> None:
    path = root / relative
    if not path.exists():
        return
    kind = "directory" if path.is_dir() else "file"
    print(f"  remove {relative} ({kind}, {reason})")
    if dry_run:
        return
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def remove_optional_features(root: Path, keep: frozenset[str], dry_run: bool) -> None:
    """Delete every optional feature the project did not ask for.

    Paths that serve a combination of features go unless every feature in the
    combination is kept.
    """
    for feature, paths in OPTIONAL_FEATURES.items():
        if feature in keep:
            print(f"  keep optional feature: {feature}")
            continue
        for relative in paths:
            _remove(root, relative, f"optional feature: {feature}", dry_run)
    for features, paths in COMBINED_FEATURE_PATHS.items():
        if set(features) <= keep:
            continue
        for relative in paths:
            _remove(root, relative, f"needs features: {'+'.join(features)}", dry_run)


def available_blueprints(root: Path) -> list[str]:
    """Blueprint names, sorted. Empty when the directory is already gone."""
    directory = root / BLUEPRINTS_DIR
    if not directory.is_dir():
        return []
    return sorted(
        entry.name
        for entry in directory.iterdir()
        if entry.is_dir() and (entry / "builder.py").is_file()
    )


def validate_blueprint(root: Path, blueprint: str) -> str:
    """Check the requested agent shape exists before anything is written."""
    names = available_blueprints(root)
    if not names:
        raise InitError(
            f"no {BLUEPRINTS_DIR}/ directory — this clone looks already initialized"
        )
    if blueprint not in names:
        raise InitError(
            f"unknown agent type {blueprint!r}. Available: {', '.join(names)}"
        )
    return blueprint


def apply_blueprint(root: Path, name: str, blueprint: str, dry_run: bool) -> None:
    """Install the chosen graph, then remove the blueprints directory.

    The blueprints are a menu, not a dependency: once one is chosen the rest are
    dead weight in a project that will never use them.
    """
    source = root / BLUEPRINTS_DIR / blueprint / "builder.py"
    target = root / "src" / name / "infrastructure" / "graph" / "builder.py"
    print(f"  apply blueprint {blueprint!r} -> {target.relative_to(root)}")
    if not dry_run:
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")

    directory = root / BLUEPRINTS_DIR
    others = [n for n in available_blueprints(root) if n != blueprint]
    print(f"  remove {BLUEPRINTS_DIR}/ ({len(others)} unused blueprint(s))")
    if not dry_run:
        shutil.rmtree(directory)


def remove_study_material(root: Path, dry_run: bool) -> None:
    """Delete the certification material so it does not travel into the project."""
    for relative in STUDY_MATERIAL:
        path = root / relative
        if not path.exists():
            continue
        kind = "directory" if path.is_dir() else "file"
        print(f"  remove {relative} ({kind}, exam study material)")
        if dry_run:
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def run(
    name: str,
    root: Path,
    dry_run: bool,
    force: bool,
    blueprint: str = DEFAULT_BLUEPRINT,
    features: str = "",
) -> None:
    """Execute the full initialization flow."""
    validate_name(name)
    keep = parse_features(features)
    dist_name = name.replace("_", "-")
    validate_blueprint(root, blueprint)
    ensure_clean_git_tree(root, force)
    # Validate the rename precondition before touching anything.
    if not (root / "src" / OLD_PACKAGE).is_dir():
        raise InitError(
            f"src/{OLD_PACKAGE} not found — this clone looks already initialized"
        )

    mode = "DRY RUN — no files will be written" if dry_run else "applying changes"
    print(
        f"Initializing project {name!r} (dist: {dist_name!r}, "
        f"agent type: {blueprint!r}) — {mode}"
    )
    purge_pycache(root, dry_run)
    # Before the rename: the feature paths are written with the template's
    # package name.
    remove_optional_features(root, keep, dry_run)
    rename_package_dir(root, name, dry_run)
    apply_blueprint(root, name, blueprint, dry_run)
    remove_study_material(root, dry_run)
    rewrite_references(root, name, dist_name, dry_run)
    create_env_file(root, dry_run)
    left_out = sorted(set(OPTIONAL_FEATURES) - keep)
    if left_out:
        print(
            f"Left out: {', '.join(left_out)}. To add one later, see "
            "docs/project-init.md → Optional features."
        )
    print("Done. Next steps (chained automatically by `make init`):")
    print("  make install && make sync-skills && make template-remote-setup && make ci")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--name", required=True, help="new package name (e.g. my_project)"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (defaults to this script's repo)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print every action without writing anything",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="proceed even if the git working tree is dirty",
    )
    parser.add_argument(
        "--type",
        dest="blueprint",
        default=DEFAULT_BLUEPRINT,
        help=(
            "agent shape to start from: reflection (default), tool_loop, "
            "or minimal. See blueprints/README.md."
        ),
    )
    parser.add_argument(
        "--with",
        dest="features",
        default="",
        help=(
            "optional features to keep, comma-separated: inspector, skills, "
            "browser (skills also keeps inspector). Default: none."
        ),
    )
    args = parser.parse_args(argv)
    try:
        run(
            args.name,
            args.root.resolve(),
            args.dry_run,
            args.force,
            args.blueprint,
            args.features,
        )
    except InitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
