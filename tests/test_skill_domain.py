"""Runtime skills, the pure half: what a skill is and what it may reach."""

from __future__ import annotations

import pytest

from agent_starter_demo.domain.policy.preconditions import HookOutcome
from agent_starter_demo.domain.skills import (
    ActivationSource,
    SkillActivation,
    SkillGrants,
    SkillResource,
    SkillSpec,
    authorize_tool_call,
    content_digest,
    decide_activation,
    disclosed_tools,
    render_active_skills,
    render_catalog,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory


def _skill(**overrides):
    fields = {
        "name": "record-lookup",
        "description": "Find records. Use when asked about a record.",
        "instructions": "Search, then read.",
        "tools": ("search_records", "get_record"),
    }
    return SkillSpec(**{**fields, **overrides})


@pytest.mark.parametrize(
    "name", ["", "Upper", "-lead", "trail-", "dou--ble", "has space", "a" * 65]
)
def test_a_name_outside_the_agent_skills_rule_is_rejected(name):
    with pytest.raises(ValueError, match="Invalid skill name"):
        _skill(name=name)


@pytest.mark.parametrize("description", ["", "   ", "x" * 1025])
def test_a_skill_needs_a_description_within_the_limit(description):
    with pytest.raises(ValueError, match="description"):
        _skill(description=description)


def test_a_skill_needs_instructions_and_distinct_tools():
    with pytest.raises(ValueError, match="no instructions"):
        _skill(instructions="  ")
    with pytest.raises(ValueError, match="more than once"):
        _skill(tools=("a", "a"))
    with pytest.raises(ValueError, match="compatibility"):
        _skill(compatibility="x" * 501)


def test_the_digest_changes_with_anything_the_model_would_see_or_may_do():
    base = _skill()
    assert base.digest.startswith("sha256:")
    assert _skill().digest == base.digest
    for change in (
        {"instructions": "Search, then read. Then delete."},
        {"tools": ("search_records",)},
        {"permissions": ("records:write",)},
        {"version": "2.0.0"},
        {"resources": (SkillResource(name="references/a.md", digest="sha256:1"),)},
    ):
        assert _skill(**change).digest != base.digest


def test_content_digest_ignores_order_and_cannot_be_confused_by_a_split():
    assert content_digest([("a", b"1"), ("b", b"2")]) == content_digest(
        [("b", b"2"), ("a", b"1")]
    )
    assert content_digest([("a", b"12")]) != content_digest([("a1", b"2")])


def test_the_catalogue_entry_never_carries_the_instructions():
    entry = _skill().to_api_dict()

    assert entry["name"] == "record-lookup"
    assert "instructions" not in entry
    assert "Search, then read." not in str(entry)


def _decide(skill, *, source=ActivationSource.AUTOMATIC, permissions=(), tools=None):
    return decide_activation(
        skill,
        source=source,
        grants=SkillGrants(permissions=frozenset(permissions)),
        registered_tools=skill.tools if tools is None else tools,
    )


def test_a_skill_is_refused_until_its_permissions_are_granted():
    writer = _skill(permissions=("records:write",))

    refused = _decide(writer)
    assert refused.allowed is False
    assert refused.category is ErrorCategory.PERMISSION
    assert "records:write" in refused.reason
    assert _decide(writer, permissions=("records:write",)).allowed is True


def test_a_skill_can_exclude_an_activation_source():
    manual_only = _skill(allowed_sources=("manual",))

    assert _decide(manual_only, source=ActivationSource.AUTOMATIC).allowed is False
    assert _decide(manual_only, source=ActivationSource.MANUAL).allowed is True


def test_a_skill_missing_a_tool_or_a_capability_fails_closed():
    assert "does not have" in _decide(_skill(), tools=("search_records",)).reason
    needs = _skill(required_capabilities=("checkpointer",))
    assert "checkpointer" in _decide(needs).reason
    granted = decide_activation(
        needs,
        source=ActivationSource.MANUAL,
        grants=SkillGrants(capabilities=frozenset({"checkpointer"})),
        registered_tools=needs.tools,
    )
    assert granted.allowed is True


def _activation(*tools, name="record-lookup"):
    return SkillActivation(
        name=name,
        version="1.0.0",
        digest="sha256:x",
        source=ActivationSource.MANUAL,
        tools=tools,
    )


def test_a_tool_runs_only_from_the_base_set_or_an_active_grant():
    active = [_activation("search_records")]

    def verdict(tool):
        return authorize_tool_call(
            tool, base_tools=("summary",), active=active, owners=("record-maintenance",)
        )

    assert verdict("summary").outcome is HookOutcome.ALLOW
    assert verdict("search_records").outcome is HookOutcome.ALLOW
    denied = verdict("update_record_status")
    assert denied.outcome is HookOutcome.DENY
    assert denied.category is ErrorCategory.PERMISSION
    assert "record-maintenance" in denied.reason


def test_an_unknown_tool_is_refused_without_naming_an_owner():
    denied = authorize_tool_call("rm_rf", base_tools=(), active=[])

    assert denied.outcome is HookOutcome.DENY
    assert "not available to this agent" in denied.reason


def test_disclosed_tools_are_base_first_then_grants_without_duplicates():
    active = [_activation("search", "get"), _activation("search", "update", name="m")]

    assert disclosed_tools(("summary",), active) == (
        "summary",
        "search",
        "get",
        "update",
    )


def test_an_activation_record_round_trips_through_state():
    record = _activation("search")

    assert SkillActivation.from_state(record.to_state()) == record
    with pytest.raises(ValueError, match="Not a skill activation"):
        SkillActivation.from_state({"name": "x"})


def test_rendering_discloses_descriptions_first_and_bodies_only_when_active():
    skill = _skill(
        resources=(SkillResource(name="references/codes.md", digest="sha256:1"),)
    )

    catalog = render_catalog([skill])
    assert 'name="record-lookup"' in catalog
    assert "Search, then read." not in catalog

    body = render_active_skills([skill])
    assert "Search, then read." in body
    assert "references/codes.md" in body
    assert "do not grant permissions" in body
    assert render_catalog([]) == render_active_skills([]) == ""
