"""The skill registry and the capabilities that expose it."""

from __future__ import annotations

import pytest

from agent_starter_demo.application.agent_service import AgentRunResult
from agent_starter_demo.application.capability_service import CapabilityRegistry
from agent_starter_demo.application.skill_registry import (
    SkillActivationError,
    SkillRegistry,
    UnknownSkillError,
)
from agent_starter_demo.application.skill_service import (
    register_skill_capabilities,
    skill_requests,
)
from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilityRequest,
)
from agent_starter_demo.domain.skills import (
    ActivationSource,
    SkillGrants,
    SkillResource,
    SkillSpec,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory, ResultStatus

LOOKUP = SkillSpec(
    name="lookup",
    description="Find records.",
    instructions="Search.",
    tools=("search",),
    resources=(SkillResource(name="references/a.md", digest="sha256:1"),),
)
WRITER = SkillSpec(
    name="writer",
    description="Change records.",
    instructions="Update.",
    tools=("search", "update"),
    permissions=("records:write",),
)


def _registry(*permissions):
    registry = SkillRegistry(
        grants=SkillGrants(permissions=frozenset(permissions)),
        available_tools=("search", "update"),
    )
    registry.register(LOOKUP, read_resource=lambda name: f"content of {name}")
    registry.register(WRITER)
    return registry


def test_the_registry_lists_skills_and_who_grants_a_tool():
    registry = _registry()

    assert registry.names() == ("lookup", "writer")
    assert registry.owners_of("search") == ("lookup", "writer")
    assert registry.owners_of("update") == ("writer",)
    assert registry.skill_tools() == {"search", "update"}
    assert [entry["name"] for entry in registry.catalog()] == ["lookup", "writer"]


def test_a_name_cannot_be_registered_twice_or_looked_up_when_absent():
    registry = _registry()

    with pytest.raises(ValueError, match="already registered"):
        registry.register(LOOKUP)
    with pytest.raises(UnknownSkillError, match="Offered: lookup, writer"):
        registry.get("nope")


def test_activation_records_the_revision_and_the_source():
    activation = _registry().activate("lookup", ActivationSource.SCHEDULED)

    assert activation.version == LOOKUP.version
    assert activation.digest == LOOKUP.digest
    assert activation.source is ActivationSource.SCHEDULED
    assert activation.tools == ("search",)


def test_every_door_to_activation_checks_the_same_permission():
    for source in ActivationSource:
        with pytest.raises(SkillActivationError) as refused:
            _registry().activate("writer", source)
        assert refused.value.category is ErrorCategory.PERMISSION
    assert _registry("records:write").activate("writer", ActivationSource.MANUAL)


def test_only_a_declared_resource_can_be_read():
    registry = _registry()

    assert registry.read_resource("lookup", "references/a.md") == (
        "content of references/a.md"
    )
    for resource in ("references/b.md", "../../etc/passwd", "SKILL.md"):
        with pytest.raises(ValueError, match="has no resource"):
            registry.read_resource("lookup", resource)
    with pytest.raises(ValueError, match="has no resource"):
        registry.read_resource("writer", "references/a.md")


def test_a_request_is_validated_before_any_model_is_called():
    registry = _registry()

    assert skill_requests(registry, ["lookup", "lookup"], ActivationSource.MANUAL) == [
        {"name": "lookup", "source": "manual"}
    ]
    for bad in ("lookup", [], [""], None):
        with pytest.raises(CapabilityArgumentError):
            skill_requests(registry, bad, ActivationSource.MANUAL)
    with pytest.raises(SkillActivationError, match="cannot declare"):
        skill_requests(registry, ["lookup"], ActivationSource.AUTOMATIC)
    with pytest.raises(UnknownSkillError):
        skill_requests(registry, ["nope"], ActivationSource.MANUAL)


class _Service:
    def __init__(self):
        self.calls = []

    def run(self, question, *, thread_id=None, extra_state=None):
        self.calls.append((question, thread_id, extra_state))
        return AgentRunResult("answer")


def _capabilities(registry):
    service = _Service()
    capabilities = CapabilityRegistry(name="agent", version="1")
    register_skill_capabilities(capabilities, service, registry)
    return capabilities, service


def test_list_skills_serves_the_catalogue_or_says_there_is_none():
    capabilities, _ = _capabilities(_registry())
    listed = capabilities.invoke(CapabilityRequest(capability="list_skills"))
    assert [entry["name"] for entry in listed.data["skills"]] == ["lookup", "writer"]

    empty, _ = _capabilities(SkillRegistry())
    result = empty.invoke(CapabilityRequest(capability="list_skills"))
    assert result.status is ResultStatus.EMPTY


def test_run_with_skills_seeds_the_request_with_its_declared_source():
    capabilities, service = _capabilities(_registry())

    result = capabilities.invoke(
        CapabilityRequest(
            capability="run_with_skills",
            arguments={
                "question": "q",
                "skills": ["lookup"],
                "thread_id": "t",
                "activation_source": "scheduled",
            },
        )
    )

    assert result.data["activation_source"] == "scheduled"
    assert service.calls == [
        ("q", "t", {"skill_requests": [{"name": "lookup", "source": "scheduled"}]})
    ]


def test_a_refused_skill_fails_the_request_as_a_permission_error_and_never_runs():
    capabilities, service = _capabilities(_registry())

    def invoke(**arguments):
        return capabilities.invoke(
            CapabilityRequest(
                capability="run_with_skills", arguments={"question": "q", **arguments}
            )
        )

    refused = invoke(skills=["writer"])
    assert refused.error_category is ErrorCategory.PERMISSION
    assert invoke(skills=["lookup"], activation_source="automatic").error_category is (
        ErrorCategory.PERMISSION
    )
    assert invoke(skills=["lookup"], activation_source="bogus").error_category is (
        ErrorCategory.VALIDATION
    )
    assert invoke(skills=["nope"]).error_category is ErrorCategory.VALIDATION
    assert service.calls == []
