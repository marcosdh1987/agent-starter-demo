"""Deciding whether a skill may be activated, and what a tool call may reach.

Two decisions live here, and they are separate on purpose.

:func:`decide_activation` answers "may this skill be switched on, by this
source, in this deployment?". :func:`authorize_tool_call` answers "may this tool
run right now?". The second never reads a skill's instructions. A skill body
that says "you may now delete records" grants nothing: a tool runs only if it is
in the base toolset or was granted by an activation this module approved.

That is the difference between disclosure and authorisation. Hiding a tool from
the model is a selection aid; the model can still emit a call to a tool it was
never shown. Refusing that call in code is the control.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.policy.preconditions import HookDecision, HookOutcome
from agent_starter_demo.domain.tools.errors import ErrorCategory

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from agent_starter_demo.domain.skills.spec import SkillSpec


class ActivationSource(str, Enum):
    """Who switched a skill on. Recorded on every activation."""

    AUTOMATIC = "automatic"
    """The model selected it from the catalogue."""

    MANUAL = "manual"
    """A caller named it on a request."""

    SCHEDULED = "scheduled"
    """A scheduled task named it."""

    EVENT = "event"
    """An event trigger named it."""

    CONFIGURED = "configured"
    """The deployment pins it on for every run."""


@dataclass(frozen=True, slots=True)
class SkillGrants:
    """What this deployment allows skills to ask for.

    Built by the composition root from configuration, never from a skill. A
    skill declares the permissions it needs; only this object can satisfy them.
    """

    permissions: frozenset[str] = field(default_factory=frozenset)
    capabilities: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class SkillActivation:
    """The record of one skill being active in one run.

    ``tools`` is what the activation granted, copied from the skill at the
    moment it was approved. Authorisation reads this record, not the registry,
    so the grant a trace shows is the grant that was enforced.
    """

    name: str
    version: str
    digest: str
    source: ActivationSource
    tools: tuple[str, ...] = ()

    def to_state(self) -> dict[str, Any]:
        """Render as plain data for graph state and for execution events."""
        return {
            "name": self.name,
            "version": self.version,
            "digest": self.digest,
            "source": self.source.value,
            "tools": list(self.tools),
        }

    @classmethod
    def from_state(cls, raw: Mapping[str, Any]) -> SkillActivation:
        """Rebuild a record written by :meth:`to_state`.

        Raises:
            ValueError: if the mapping is not an activation record.
        """
        try:
            return cls(
                name=str(raw["name"]),
                version=str(raw["version"]),
                digest=str(raw["digest"]),
                source=ActivationSource(raw["source"]),
                tools=tuple(str(tool) for tool in raw.get("tools") or ()),
            )
        except KeyError as exc:
            raise ValueError(f"Not a skill activation record: missing {exc}.") from exc


@dataclass(frozen=True, slots=True)
class ActivationDecision:
    """The verdict on one activation request."""

    allowed: bool
    reason: str = ""
    category: ErrorCategory = ErrorCategory.BUSINESS

    def __post_init__(self) -> None:
        """A refusal has to say why."""
        if not self.allowed and not self.reason:
            raise ValueError("A refused activation must carry a reason.")


def decide_activation(
    skill: SkillSpec,
    *,
    source: ActivationSource,
    grants: SkillGrants,
    registered_tools: Collection[str],
) -> ActivationDecision:
    """Judge one request to activate ``skill``.

    Fails closed on every count. A skill whose tools are not all registered is
    refused rather than activated with a partial toolset: its instructions
    would describe steps the agent cannot take.
    """
    if skill.allowed_sources and source.value not in skill.allowed_sources:
        allowed = ", ".join(skill.allowed_sources)
        return ActivationDecision(
            allowed=False,
            reason=(
                f"Skill '{skill.name}' cannot be activated by source "
                f"'{source.value}'. Allowed: {allowed}."
            ),
            category=ErrorCategory.PERMISSION,
        )

    missing_permissions = sorted(set(skill.permissions) - grants.permissions)
    if missing_permissions:
        return ActivationDecision(
            allowed=False,
            reason=(
                f"Skill '{skill.name}' needs permission(s) this deployment has "
                f"not granted: {', '.join(missing_permissions)}."
            ),
            category=ErrorCategory.PERMISSION,
        )

    missing_capabilities = sorted(
        set(skill.required_capabilities) - grants.capabilities
    )
    if missing_capabilities:
        return ActivationDecision(
            allowed=False,
            reason=(
                f"Skill '{skill.name}' requires capability(ies) this agent "
                f"does not offer: {', '.join(missing_capabilities)}."
            ),
        )

    missing_tools = sorted(set(skill.tools) - set(registered_tools))
    if missing_tools:
        return ActivationDecision(
            allowed=False,
            reason=(
                f"Skill '{skill.name}' needs tool(s) this agent does not have: "
                f"{', '.join(missing_tools)}."
            ),
        )

    return ActivationDecision(allowed=True)


def disclosed_tools(
    base_tools: Sequence[str], active: Sequence[SkillActivation]
) -> tuple[str, ...]:
    """The tool names a model may be shown: the base set, then each grant.

    Order is stable — base tools first, then activations in order — because the
    tool list is part of a provider's cached prefix and a reshuffle would
    invalidate it for no reason.
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for name in (*base_tools, *(tool for item in active for tool in item.tools)):
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return tuple(ordered)


def authorize_tool_call(
    tool: str,
    *,
    base_tools: Collection[str],
    active: Sequence[SkillActivation],
    owners: Sequence[str] = (),
) -> HookDecision:
    """Judge one pending tool call against the active grants.

    Args:
        tool: The tool the model wants to call.
        base_tools: Tools available with no skill active.
        active: The activations in force for this run.
        owners: Skills that would grant ``tool``, named in the refusal so the
            model can ask for the right one instead of retrying blind.
    """
    if tool in base_tools:
        return HookDecision(outcome=HookOutcome.ALLOW)
    if any(tool in activation.tools for activation in active):
        return HookDecision(outcome=HookOutcome.ALLOW)

    if owners:
        reason = (
            f"Tool '{tool}' is not available: it belongs to skill(s) "
            f"{', '.join(sorted(owners))}, and none of them is active."
        )
    else:
        reason = f"Tool '{tool}' is not available to this agent."
    return HookDecision(
        outcome=HookOutcome.DENY,
        reason=reason,
        category=ErrorCategory.PERMISSION,
    )


__all__ = [
    "ActivationDecision",
    "ActivationSource",
    "SkillActivation",
    "SkillGrants",
    "authorize_tool_call",
    "decide_activation",
    "disclosed_tools",
]
