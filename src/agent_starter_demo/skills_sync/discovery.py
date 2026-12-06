"""Enumerate skills and apply the project > internal > external precedence.

Three sources, one engine:

- ``.github/skills/`` — governed internal skills, overwritten by every
  ``make template-sync`` (the directory is in ``governance_paths``).
- ``.github/skills-project/`` — internal skills this repository owns. The
  directory is deliberately absent from ``governance_paths``, so a governance
  sync never touches it. Same formats as ``.github/skills/`` (a flat ``.md`` or
  a folder with ``SKILL.md``), projected and listed exactly like any other
  internal skill. On a name collision it wins over the governed copy, which
  is what "this repository owns it" means.
- ``.github/skills-external/`` — vendored skills, with the lowest precedence.
"""

from __future__ import annotations

from pathlib import Path

from agent_starter_demo.skills_sync.models import KIND_EXTERNAL, KIND_INTERNAL, Skill

INTERNAL_DIR = Path(".github/skills")
PROJECT_DIR = Path(".github/skills-project")
EXTERNAL_DIR = Path(".github/skills-external")
SKILL_FILE = "SKILL.md"
_EXCLUDED_STEMS = frozenset({"README"})


def discover_skills(
    root: Path,
    internal_dir: Path = INTERNAL_DIR,
    external_dir: Path = EXTERNAL_DIR,
    project_dir: Path = PROJECT_DIR,
) -> list[Skill]:
    """Return internal skills (sorted) followed by external skills (sorted).

    The ordering matches the legacy shell glob expansion, which is what keeps
    the generated manifest byte-identical. Project-owned skills join the
    internal list; a governed internal skill with the same name is dropped
    (project precedence), and so is a colliding external one (internal
    precedence).
    """
    project = _discover_internal(root / project_dir)
    owned = {skill.name for skill in project}
    governed = [
        skill
        for skill in _discover_internal(root / internal_dir)
        if skill.name not in owned
    ]
    internal = sorted([*governed, *project], key=lambda skill: skill.name)
    internal_names = {skill.name for skill in internal}
    external = _discover_external(root / external_dir, internal_names)
    return internal + external


def _discover_internal(internal_path: Path) -> list[Skill]:
    """Enumerate internal skills in either supported shape, sorted by name.

    A flat ``<name>.md`` is a prose-only skill. A ``<name>/`` directory is a
    bundle: ``SKILL.md`` is its entry point and the helper files it runs sit
    beside it. A directory without ``SKILL.md`` is not a skill and is skipped.
    """
    if not internal_path.is_dir():
        return []
    skills: list[Skill] = []
    for path in internal_path.iterdir():
        if path.name.startswith("."):
            continue
        if path.is_dir():
            skill_file = path / SKILL_FILE
            if not skill_file.is_file():
                continue
            name = path.name
        elif path.suffix == ".md" and path.stem not in _EXCLUDED_STEMS:
            skill_file = path
            name = path.stem
        else:
            continue
        skills.append(
            Skill(
                name=name,
                kind=KIND_INTERNAL,
                source_path=path,
                description=_read_description(skill_file),
            )
        )
    skills.sort(key=lambda skill: skill.name)
    return skills


def _discover_external(external_path: Path, internal_names: set[str]) -> list[Skill]:
    if not external_path.is_dir():
        return []
    skills: list[Skill] = []
    for directory in sorted(external_path.iterdir(), key=lambda p: p.name):
        if not directory.is_dir():
            continue
        if directory.name in internal_names:
            continue  # internal precedence
        skill_file = directory / SKILL_FILE
        if not skill_file.is_file():
            continue
        skills.append(
            Skill(
                name=directory.name,
                kind=KIND_EXTERNAL,
                source_path=directory,
                description=_read_description(skill_file),
            )
        )
    return skills


def _read_description(skill_file: Path) -> str:
    """Extract the ``description:`` value from the YAML frontmatter, if present.

    Kept dependency-free (no YAML parser): we only need the single-line
    description used to render adapter skill lists.
    """
    try:
        text = skill_file.read_text(encoding="utf-8")
    except OSError:
        return ""
    if not text.startswith("---"):
        return ""
    lines = text.splitlines()
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("description:"):
            value = line.split(":", 1)[1].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value
    return ""
