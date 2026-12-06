"""The skill registry: what this deployment offers, and what it grants.

One object, built by the composition root and then only read. It follows
``CapabilityRegistry`` rather than a process-wide registry: an object you
construct and pass, so two agents in one process cannot share skills by
accident.

It is the *only* place a skill becomes active. Every path — the model selecting
one, a caller naming one on a request, a scheduled task, a pinned
configuration — ends in :meth:`SkillRegistry.activate`, so the permission check
cannot be skipped by choosing a different door.

Nothing here writes a skill back. There is no ``update`` and no ``remove``: a
running agent cannot edit the skills it runs on. A new revision arrives the way
code does, through a deployment.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.skills.activation import (
    ActivationSource,
    SkillActivation,
    SkillGrants,
    decide_activation,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from agent_starter_demo.domain.skills.spec import SkillSpec
    from agent_starter_demo.domain.tools.errors import ErrorCategory

ResourceReader = Callable[[str], str]
"""Reads one of a skill's reference files by name. Supplied by the loader."""


class UnknownSkillError(ValueError):
    """The named skill is not in this registry."""


class SkillActivationError(ValueError):
    """A skill exists but may not be activated here.

    Subclasses ``ValueError`` like the service contract's errors, and carries
    the failure category so a transport can tell a missing permission from a
    malformed request without parsing the message.
    """

    def __init__(self, message: str, *, category: ErrorCategory) -> None:
        super().__init__(message)
        self.category = category


class SkillRegistry:
    """Holds skills, and decides activations against the deployment's grants.

    Parameters
    ----------
    grants:
        The permissions and capabilities this deployment allows skills to ask
        for. Defaults to none, so a skill that needs a permission is refused
        until the composition root grants it explicitly.
    available_tools:
        The names of the tools the agent actually has. A skill needing a tool
        outside this set cannot be activated.
    """

    def __init__(
        self,
        *,
        grants: SkillGrants | None = None,
        available_tools: Collection[str] = (),
    ) -> None:
        self._grants = grants or SkillGrants()
        self._available_tools = frozenset(available_tools)
        # A dict, so the catalogue lists skills in registration order.
        self._skills: dict[str, tuple[SkillSpec, ResourceReader | None]] = {}

    @property
    def available_tools(self) -> frozenset[str]:
        """The tool names activations are checked against."""
        return self._available_tools

    def register(
        self, skill: SkillSpec, *, read_resource: ResourceReader | None = None
    ) -> None:
        """Add one skill.

        Raises:
            ValueError: if the name is taken. Two skills answering to one name
                would make a recorded activation ambiguous, so the second one
                is refused rather than silently shadowing the first.
        """
        if skill.name in self._skills:
            raise ValueError(f"Skill '{skill.name}' is already registered.")
        self._skills[skill.name] = (skill, read_resource)

    def names(self) -> tuple[str, ...]:
        """Registered skill names, in registration order."""
        return tuple(self._skills)

    def specs(self) -> tuple[SkillSpec, ...]:
        """Every registered skill."""
        return tuple(spec for spec, _ in self._skills.values())

    def get(self, name: str) -> SkillSpec:
        """Look up one skill.

        Raises:
            UnknownSkillError: naming what *is* offered, so a caller reading a
                log does not need a second request to find out.
        """
        entry = self._skills.get(name)
        if entry is None:
            offered = ", ".join(self._skills) or "none"
            raise UnknownSkillError(f"Unknown skill '{name}'. Offered: {offered}.")
        return entry[0]

    def owners_of(self, tool: str) -> tuple[str, ...]:
        """The skills that would grant ``tool``."""
        return tuple(
            spec.name for spec, _ in self._skills.values() if tool in spec.tools
        )

    def skill_tools(self) -> frozenset[str]:
        """Every tool some skill grants."""
        return frozenset(
            tool for spec, _ in self._skills.values() for tool in spec.tools
        )

    def activate(self, name: str, source: ActivationSource) -> SkillActivation:
        """Approve one activation and return its record.

        Raises:
            UnknownSkillError: the skill is not registered.
            SkillActivationError: the deployment does not allow it.
        """
        skill = self.get(name)
        decision = decide_activation(
            skill,
            source=source,
            grants=self._grants,
            registered_tools=self._available_tools,
        )
        if not decision.allowed:
            raise SkillActivationError(decision.reason, category=decision.category)
        return SkillActivation(
            name=skill.name,
            version=skill.version,
            digest=skill.digest,
            source=source,
            tools=skill.tools,
        )

    def read_resource(self, name: str, resource: str) -> str:
        """Return one reference file of a skill.

        Raises:
            UnknownSkillError: the skill is not registered.
            ValueError: the skill does not declare that resource. Only declared
                names are readable, so this cannot be turned into a file read.
        """
        skill = self.get(name)
        entry = self._skills[name]
        reader = entry[1]
        if resource not in skill.resource_names() or reader is None:
            declared = ", ".join(skill.resource_names()) or "none"
            raise ValueError(
                f"Skill '{name}' has no resource '{resource}'. Declared: {declared}."
            )
        return reader(resource)

    def catalog(self) -> list[dict[str, Any]]:
        """The catalogue as plain data, for a manifest or an event."""
        return [spec.to_api_dict() for spec, _ in self._skills.values()]


__all__ = [
    "ResourceReader",
    "SkillActivationError",
    "SkillRegistry",
    "UnknownSkillError",
]
