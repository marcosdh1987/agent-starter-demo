"""Load runtime skills from Agent Skills directories.

A skill directory follows https://agentskills.io/specification::

    record-lookup/
    ├── SKILL.md              frontmatter (the catalogue entry) + instructions
    ├── references/           text the model may read on demand
    ├── contracts/            input.schema.json / output.schema.json (optional)
    ├── evals/evals.json      evaluation cases (optional)
    └── scripts/              hashed, never read into context, never executed

What the specification defines is read from where it defines it. What it does
not define is read from ``metadata``, the extension point it names for exactly
that, under keys this loader owns:

==========================  ================================================
``allowed-tools``           tools the skill asks to have disclosed (spec
                            field, experimental; space-separated)
``metadata.version``        the skill's version
``metadata.permissions``    permissions the deployment must grant
``metadata.requires``       capabilities the agent must offer
``metadata.activation``     activation sources allowed (default: any)
==========================  ================================================

Three things this loader will not do, each deliberately:

- **Run anything.** ``scripts/`` contributes to the digest so a change to it is
  visible, and that is all. No file in a skill is imported or executed.
- **Follow a link out.** A symlink anywhere in a skill directory is an error.
- **Serve a file that changed.** A reference is re-hashed when it is read and
  refused if it no longer matches the digest taken at load, so content edited
  under a running agent cannot reach the model unnoticed.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import yaml

from agent_starter_demo.domain.skills.spec import (
    SkillEvalCase,
    SkillResource,
    SkillSpec,
    content_digest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_starter_demo.application.skill_registry import SkillRegistry

logger = logging.getLogger(__name__)

SKILL_FILE: Final = "SKILL.md"
REFERENCES_DIR: Final = "references"
MAX_SKILL_FILE_BYTES: Final = 1024 * 1024
MAX_RESOURCE_BYTES: Final = 256 * 1024
MAX_FILES: Final = 512
_FRONTMATTER_FENCE: Final = "---"


class SkillLoadError(ValueError):
    """A skill directory does not hold a loadable skill."""


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    """A parsed skill and the way to read its reference files."""

    spec: SkillSpec
    read_resource: Callable[[str], str]
    directory: Path


def _split_frontmatter(text: str, source: Path) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != _FRONTMATTER_FENCE:
        raise SkillLoadError(f"{source}: missing YAML frontmatter.")
    for index in range(1, len(lines)):
        if lines[index].strip() == _FRONTMATTER_FENCE:
            raw = "\n".join(lines[1:index])
            body = "\n".join(lines[index + 1 :])
            break
    else:
        raise SkillLoadError(f"{source}: frontmatter is never closed.")
    try:
        # `safe_load` only: a skill file must not be able to construct objects.
        parsed = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise SkillLoadError(f"{source}: frontmatter is not valid YAML.") from exc
    if not isinstance(parsed, dict):
        raise SkillLoadError(f"{source}: frontmatter must be a mapping.")
    return parsed, body


def _words(value: Any) -> tuple[str, ...]:
    """Split a space-separated field; tolerate a YAML list."""
    if value is None:
        return ()
    if isinstance(value, list | tuple):
        return tuple(str(item) for item in value)
    return tuple(str(value).split())


def _metadata_text(value: Any, where: str) -> str:
    """Render one ``metadata`` value as the string the specification asks for.

    The specification defines ``metadata`` as string to string, but a YAML
    list is the natural way to write several permissions, so a list of scalars
    is accepted and joined with spaces — the same form ``_words`` splits.
    ``str()`` on a list would instead produce ``"['a', 'b']"``, which splits
    into names no deployment grants: the skill would load and then be refused
    on every activation, with nothing pointing back at the file.

    Raises:
        SkillLoadError: for a mapping or a nested list, which have no
            unambiguous string form.
    """
    if isinstance(value, list | tuple):
        if any(isinstance(item, list | tuple | dict) for item in value):
            raise SkillLoadError(f"{where} must be a string or a flat list.")
        return " ".join(str(item) for item in value)
    if isinstance(value, dict):
        raise SkillLoadError(f"{where} must be a string or a flat list.")
    return "" if value is None else str(value)


def _files(directory: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise SkillLoadError(f"{path}: symlinks are not allowed in a skill.")
        if path.is_file():
            if path.stat().st_nlink > 1:
                # A hard link is a second name for a file that may live
                # outside the skill; it would be served as a reference.
                raise SkillLoadError(f"{path}: hard links are not allowed in a skill.")
            files.append(path)
    if len(files) > MAX_FILES:
        raise SkillLoadError(f"{directory}: more than {MAX_FILES} files.")
    return files


def _read_text(path: Path, limit: int) -> str:
    if path.stat().st_size > limit:
        raise SkillLoadError(f"{path}: larger than {limit} bytes.")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SkillLoadError(f"{path}: not UTF-8 text.") from exc


def _schema(directory: Path, name: str) -> str:
    path = directory / "contracts" / name
    if not path.is_file():
        return ""
    text = _read_text(path, MAX_RESOURCE_BYTES)
    try:
        # Canonical form, so formatting alone never changes what is advertised.
        return json.dumps(json.loads(text), sort_keys=True, separators=(",", ":"))
    except json.JSONDecodeError as exc:
        raise SkillLoadError(f"{path}: not valid JSON.") from exc


def _eval_cases(directory: Path) -> tuple[SkillEvalCase, ...]:
    path = directory / "evals" / "evals.json"
    if not path.is_file():
        return ()
    try:
        document = json.loads(_read_text(path, MAX_RESOURCE_BYTES))
        entries = document["evals"]
        return tuple(
            SkillEvalCase(
                case_id=str(entry["id"]),
                prompt=str(entry["prompt"]),
                expected_output=_words_list(entry.get("expected_substrings")),
                expected_tools=_words_list(entry.get("expected_tools")),
                forbidden_tools=_words_list(entry.get("forbidden_tools")),
            )
            for entry in entries
        )
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise SkillLoadError(f"{path}: not a valid evals file ({exc}).") from exc


def _words_list(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in value or ())


def load_skill(directory: str | Path) -> LoadedSkill:
    """Load one skill directory.

    Raises:
        SkillLoadError: naming the file and the problem. A skill that fails
            any check is not loaded at all; there is no partial skill.
    """
    if Path(directory).is_symlink():
        raise SkillLoadError(f"{directory}: a skill directory cannot be a symlink.")
    root = Path(directory).resolve()
    skill_file = root / SKILL_FILE
    if not skill_file.is_file():
        raise SkillLoadError(f"{root}: no {SKILL_FILE}.")

    files = _files(root)
    if skill_file.stat().st_size > MAX_SKILL_FILE_BYTES:
        raise SkillLoadError(f"{skill_file}: larger than {MAX_SKILL_FILE_BYTES} bytes.")
    # Every file is read exactly once. The digest and the parsed content then
    # describe the same bytes even if a file is edited while the load runs.
    contents = {path.relative_to(root).as_posix(): path.read_bytes() for path in files}
    try:
        skill_text = contents[SKILL_FILE].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillLoadError(f"{skill_file}: not UTF-8 text.") from exc
    frontmatter, body = _split_frontmatter(skill_text, skill_file)
    name = str(frontmatter.get("name", ""))
    if name != root.name:
        raise SkillLoadError(
            f"{skill_file}: name '{name}' must match its directory '{root.name}'."
        )

    raw_metadata = frontmatter.get("metadata") or {}
    if not isinstance(raw_metadata, dict):
        raise SkillLoadError(f"{skill_file}: metadata must be a mapping.")
    metadata = {
        str(key): _metadata_text(value, f"{skill_file}: metadata.{key}")
        for key, value in raw_metadata.items()
    }

    digests = {
        relative: content_digest([(relative, payload)])
        for relative, payload in contents.items()
    }
    resources = tuple(
        SkillResource(
            name=relative, digest=digests[relative], size=len(contents[relative])
        )
        for relative in digests
        if relative.startswith(f"{REFERENCES_DIR}/")
    )

    try:
        spec = SkillSpec(
            name=name,
            description=str(frontmatter.get("description", "")),
            instructions=body,
            version=metadata.get("version", "0.0.0"),
            license=str(frontmatter.get("license", "")),
            compatibility=str(frontmatter.get("compatibility", "")),
            metadata=tuple(sorted(metadata.items())),
            tools=_words(frontmatter.get("allowed-tools")),
            permissions=_words(metadata.get("permissions")),
            required_capabilities=_words(metadata.get("requires")),
            allowed_sources=_words(metadata.get("activation")),
            resources=resources,
            input_schema=_schema(root, "input.schema.json"),
            output_schema=_schema(root, "output.schema.json"),
            eval_cases=_eval_cases(root),
            # Every file in the directory, scripts included: a change to any
            # of them is a different skill revision.
            digest=content_digest(contents.items()),
        )
    except ValueError as exc:
        raise SkillLoadError(f"{skill_file}: {exc}") from exc

    declared = {resource.name: resource.digest for resource in resources}

    def read_resource(resource: str) -> str:
        expected = declared.get(resource)
        if expected is None:
            raise ValueError(f"Skill '{name}' has no resource '{resource}'.")
        path = root / resource
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Resource '{resource}' of skill '{name}' is gone.")
        if path.stat().st_size > MAX_RESOURCE_BYTES:
            raise ValueError(f"Resource '{resource}' exceeds {MAX_RESOURCE_BYTES}.")
        payload = path.read_bytes()
        if content_digest([(resource, payload)]) != expected:
            raise ValueError(
                f"Resource '{resource}' of skill '{name}' changed on disk since "
                "it was loaded; refusing to serve it."
            )
        return payload.decode("utf-8")

    return LoadedSkill(spec=spec, read_resource=read_resource, directory=root)


def load_skills(root: str | Path) -> list[LoadedSkill]:
    """Load every skill directory directly under ``root``, by name.

    Raises:
        SkillLoadError: if ``root`` is missing or any skill fails to load. One
            bad skill stops the load: an agent that silently starts with half
            its skills is harder to notice than one that does not start.
    """
    base = Path(root)
    if not base.is_dir():
        raise SkillLoadError(f"{base}: not a directory.")
    return [
        load_skill(entry)
        for entry in sorted(base.iterdir())
        if entry.is_dir() and (entry / SKILL_FILE).is_file()
    ]


def register_skills(registry: SkillRegistry, root: str | Path) -> list[str]:
    """Load ``root`` into ``registry`` and return the names registered."""
    loaded = load_skills(root)
    for skill in loaded:
        registry.register(skill.spec, read_resource=skill.read_resource)
    logger.info("Loaded %d runtime skill(s) from %s.", len(loaded), root)
    return [skill.spec.name for skill in loaded]


__all__ = [
    "LoadedSkill",
    "SkillLoadError",
    "load_skill",
    "load_skills",
    "register_skills",
]
