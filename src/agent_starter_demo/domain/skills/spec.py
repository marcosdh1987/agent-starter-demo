"""What a runtime skill is, as a value.

The first six fields mirror the Agent Skills specification's frontmatter. The
rest — version, digest, tool grants, permissions, required capabilities,
contracts, evaluation cases — are **not in that specification**. It defines no
version field, no digest and no permission model, and names ``metadata`` (a map
of string to string) as the extension point. The loader in
``infrastructure/skills/loader.py`` reads the extensions from there; this type
is what they become once parsed.

A frozen dataclass, by the rule in ``domain/service_contract.py``: a skill is a
value authored by the deployment, not a payload parsed from an untrusted wire.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

NAME_MAX_LENGTH: Final = 64
DESCRIPTION_MAX_LENGTH: Final = 1024
COMPATIBILITY_MAX_LENGTH: Final = 500

# The specification's rule for `name`: lowercase letters, digits and single
# hyphens, never leading, trailing or doubled.
_NAME_PATTERN: Final = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_DIGEST_PREFIX: Final = "sha256:"


def content_digest(parts: Iterable[tuple[str, bytes]]) -> str:
    """Return a stable digest over named byte strings.

    The parts are sorted by name and length-prefixed, so the digest does not
    depend on the order they were read in and two different splits of the same
    bytes cannot collide.

    The digest identifies *which content ran*; it is recorded on every
    activation so a trace can be tied to an exact skill revision. It is not a
    security boundary: it proves nothing about who wrote the content.
    """
    hasher = hashlib.sha256()
    for name, payload in sorted(parts):
        encoded = name.encode("utf-8")
        hasher.update(len(encoded).to_bytes(8, "big"))
        hasher.update(encoded)
        hasher.update(len(payload).to_bytes(8, "big"))
        hasher.update(payload)
    return f"{_DIGEST_PREFIX}{hasher.hexdigest()}"


@dataclass(frozen=True, slots=True)
class SkillResource:
    """One reference file a skill bundles, identified but not loaded.

    Only the name, size and digest live here. The content is read on demand
    through the registry, which is the third level of progressive disclosure:
    a reference the model never asks for costs no context at all.
    """

    name: str
    digest: str
    size: int = 0


@dataclass(frozen=True, slots=True)
class SkillEvalCase:
    """One evaluation case a skill ships with.

    ``expected_tools`` are the tools a correct run calls; ``forbidden_tools``
    are the ones it must not. ``expected_output`` is a list of substrings the
    answer should contain — crude on purpose, so a case can be checked without
    a judge model.
    """

    case_id: str
    prompt: str
    expected_output: tuple[str, ...] = ()
    expected_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """A runtime skill.

    ``tools`` are the tools the skill *asks* to have disclosed while it is
    active. Asking is not receiving: the deployment must also have those tools
    registered and must grant every entry in ``permissions``. See
    :func:`~agent_starter_demo.domain.skills.activation.decide_activation`.

    ``allowed_sources`` restricts how the skill may be activated. A skill that
    writes data can exclude ``automatic`` so the model cannot switch it on by
    itself; empty means any source.

    ``input_schema`` and ``output_schema`` are JSON Schema documents as text.
    They are carried, advertised and covered by the digest, and nothing
    validates against them yet — see ``docs/runtime-skills.md`` → Limitations.
    """

    name: str
    description: str
    instructions: str
    version: str = "0.0.0"
    license: str = ""
    compatibility: str = ""
    metadata: tuple[tuple[str, str], ...] = ()
    tools: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    allowed_sources: tuple[str, ...] = ()
    resources: tuple[SkillResource, ...] = ()
    input_schema: str = ""
    output_schema: str = ""
    eval_cases: tuple[SkillEvalCase, ...] = ()
    digest: str = field(default="")

    def __post_init__(self) -> None:
        """Enforce the specification's limits, then pin the digest."""
        if len(self.name) > NAME_MAX_LENGTH or not _NAME_PATTERN.match(self.name):
            raise ValueError(
                f"Invalid skill name {self.name!r}: use 1-{NAME_MAX_LENGTH} "
                "lowercase letters, digits and single hyphens."
            )
        description = self.description.strip()
        if not description or len(description) > DESCRIPTION_MAX_LENGTH:
            raise ValueError(
                f"Skill '{self.name}' needs a description of 1-"
                f"{DESCRIPTION_MAX_LENGTH} characters; it is what the model "
                "selects on."
            )
        if len(self.compatibility) > COMPATIBILITY_MAX_LENGTH:
            raise ValueError(
                f"Skill '{self.name}': compatibility exceeds "
                f"{COMPATIBILITY_MAX_LENGTH} characters."
            )
        if not self.instructions.strip():
            raise ValueError(f"Skill '{self.name}' has no instructions.")
        if len(set(self.tools)) != len(self.tools):
            raise ValueError(f"Skill '{self.name}' lists a tool more than once.")
        if not self.digest:
            # A skill authored in Python has no files to hash, so its digest
            # covers the fields that change what the model sees or may do.
            object.__setattr__(self, "digest", self._field_digest())

    def _field_digest(self) -> str:
        fields: dict[str, str] = {
            "name": self.name,
            "description": self.description,
            "instructions": self.instructions,
            "version": self.version,
            "tools": "\n".join(self.tools),
            "permissions": "\n".join(self.permissions),
            "required_capabilities": "\n".join(self.required_capabilities),
            "allowed_sources": "\n".join(self.allowed_sources),
            "resources": "\n".join(f"{r.name}={r.digest}" for r in self.resources),
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
        }
        return content_digest(
            (key, value.encode("utf-8")) for key, value in fields.items()
        )

    def resource_names(self) -> tuple[str, ...]:
        """The reference files this skill bundles, in declaration order."""
        return tuple(resource.name for resource in self.resources)

    def to_api_dict(self) -> dict[str, Any]:
        """The catalogue entry served to another program.

        The instructions are deliberately absent: a catalogue is level one of
        disclosure, and a caller listing skills has not activated any.
        """
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "digest": self.digest,
            "tools": list(self.tools),
            "permissions": list(self.permissions),
            "required_capabilities": list(self.required_capabilities),
            "allowed_sources": list(self.allowed_sources),
            "resources": list(self.resource_names()),
            "has_input_schema": bool(self.input_schema),
            "has_output_schema": bool(self.output_schema),
            "eval_cases": len(self.eval_cases),
        }


__all__ = [
    "COMPATIBILITY_MAX_LENGTH",
    "DESCRIPTION_MAX_LENGTH",
    "NAME_MAX_LENGTH",
    "SkillEvalCase",
    "SkillResource",
    "SkillSpec",
    "content_digest",
]
