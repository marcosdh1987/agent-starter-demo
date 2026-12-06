"""Skills on the service contract: list them, and run with named ones.

Explicit activation is not a second execution path. A caller that wants a
skill active names it on a capability request, and the request goes where every
request goes — ``Agent.invoke`` → ``CapabilityRegistry`` → ``AgentService``.
That is what lets a scheduled task or a webhook activate a skill later without
anything here changing: ADR-0013 turns both into a ``CapabilityRequest``.

The activation *source* is a label the caller supplies, and the handler accepts
only the sources a caller can truthfully be. ``automatic`` means "the model
chose it" and ``configured`` means "the deployment pinned it"; neither can
arrive on a request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from agent_starter_demo.application.skill_registry import SkillActivationError
from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilitySpec,
)
from agent_starter_demo.domain.skills.activation import ActivationSource
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_starter_demo.application.agent_service import AgentService
    from agent_starter_demo.application.capability_service import (
        CapabilityHandler,
        CapabilityRegistry,
    )
    from agent_starter_demo.application.skill_registry import SkillRegistry

REQUESTABLE_SOURCES: Final = frozenset(
    {ActivationSource.MANUAL, ActivationSource.SCHEDULED, ActivationSource.EVENT}
)
"""The sources a request may declare."""

LIST_SKILLS = CapabilitySpec(
    name="list_skills",
    summary="List the runtime skills this agent offers, with version and digest.",
)

RUN_WITH_SKILLS = CapabilitySpec(
    name="run_with_skills",
    summary=(
        "Answer a question with the named runtime skills active from the first step."
    ),
    required_arguments=("question", "skills"),
    optional_arguments=("thread_id", "activation_source"),
)


def skill_requests(
    skills: SkillRegistry, names: Any, source: ActivationSource
) -> list[dict[str, str]]:
    """Validate an explicit activation request and render it for graph state.

    Every named skill is checked here, before a model is called: a request for
    a skill this deployment cannot activate should fail as a request, not
    succeed as a run that quietly did something else.

    Raises:
        CapabilityArgumentError: ``names`` is not a list of skill names.
        UnknownSkillError: a named skill is not registered.
        SkillActivationError: a named skill may not be activated here.
    """
    if isinstance(names, str) or not isinstance(names, list | tuple):
        raise CapabilityArgumentError("'skills' must be a list of skill names.")
    if not names or not all(isinstance(name, str) and name for name in names):
        raise CapabilityArgumentError("'skills' must name at least one skill.")
    if source not in REQUESTABLE_SOURCES:
        allowed = ", ".join(sorted(item.value for item in REQUESTABLE_SOURCES))
        raise SkillActivationError(
            f"A request cannot declare activation source '{source.value}'. "
            f"Allowed: {allowed}.",
            category=ErrorCategory.PERMISSION,
        )
    requests: list[dict[str, str]] = []
    for name in dict.fromkeys(names):
        skills.activate(name, source)
        requests.append({"name": name, "source": source.value})
    return requests


def _list_skills_handler(skills: SkillRegistry) -> CapabilityHandler:
    def handle(_arguments: Mapping[str, Any]) -> ToolResultEnvelope:
        catalog = skills.catalog()
        if not catalog:
            return ToolResultEnvelope.empty(
                "This agent offers no runtime skills.", attempted="list_skills"
            )
        return ToolResultEnvelope.ok(
            f"{len(catalog)} skill(s) offered.", {"skills": catalog}
        )

    return handle


def _run_with_skills_handler(
    service: AgentService, skills: SkillRegistry
) -> CapabilityHandler:
    def handle(arguments: Mapping[str, Any]) -> ToolResultEnvelope:
        raw_source = arguments.get("activation_source", ActivationSource.MANUAL.value)
        try:
            source = ActivationSource(raw_source)
        except ValueError as exc:
            raise CapabilityArgumentError(
                f"Unknown activation_source '{raw_source}'."
            ) from exc
        try:
            requests = skill_requests(skills, arguments["skills"], source)
        except SkillActivationError as exc:
            # Returned, not raised: the registry's generic mapping would call
            # this a validation error, and "you lack the permission" is the
            # one thing the caller needs to be told accurately.
            return ToolResultEnvelope.failed(
                str(exc), category=exc.category, attempted="run_with_skills"
            )
        result = service.run(
            str(arguments["question"]),
            thread_id=arguments.get("thread_id"),
            extra_state={"skill_requests": requests},
        )
        return ToolResultEnvelope.ok(
            str(result),
            {
                "answer": str(result),
                "escalated": bool(result.escalated),
                "stop_reason": result.stop_reason or None,
                "skills": [request["name"] for request in requests],
                "activation_source": source.value,
            },
        )

    return handle


def register_skill_capabilities(
    registry: CapabilityRegistry, service: AgentService, skills: SkillRegistry
) -> None:
    """Add ``list_skills`` and ``run_with_skills`` to a capability registry.

    Call it from ``build_capability_registry`` in the composition root. The
    ``service`` must run a skill-aware graph: ``run_with_skills`` seeds a state
    key only that graph reads.
    """
    registry.register(LIST_SKILLS, _list_skills_handler(skills))
    registry.register(RUN_WITH_SKILLS, _run_with_skills_handler(service, skills))


__all__ = [
    "LIST_SKILLS",
    "REQUESTABLE_SOURCES",
    "RUN_WITH_SKILLS",
    "register_skill_capabilities",
    "skill_requests",
]
