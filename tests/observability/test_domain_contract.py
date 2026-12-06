"""The two evidence families, and the fields they must refuse to carry.

The privacy contract is tested two ways: by trying to send forbidden things
and watching them bounce, and by walking the schema itself so that a field
added irresponsibly fails here before it ever reaches a backend.
"""

from __future__ import annotations

import types
import typing

import pytest
from pydantic import BaseModel, ValidationError

from observability.domain.events import (
    EMITTED_EVENT_TYPES,
    EMITTED_OBSERVATION_TYPES,
    RESERVED_EVENT_TYPES,
    SCHEMA_VERSION,
    AiObservation,
    DevelopmentEvent,
    DevelopmentEventType,
    TelemetryScope,
    is_forbidden_key,
)
from observability.domain.work_unit import derive_work_unit_id
from tests.observability.conftest import event, observation


def test_delivery_evidence_defaults_to_the_development_scope():
    assert event("branch_snapshot").telemetry_scope is TelemetryScope.DEVELOPMENT


def test_the_two_families_are_distinct_types():
    assert isinstance(event("branch_snapshot"), DevelopmentEvent)
    assert isinstance(observation(), AiObservation)
    assert not isinstance(observation(), DevelopmentEvent)


def test_the_emitter_produces_nine_delivery_event_types():
    assert {kind.value for kind in EMITTED_EVENT_TYPES} == {
        "branch_snapshot",
        "activity_observed",
        "work_unit_declared",
        "work_unit_completed",
        "work_unit_abandoned",
        "verification_started",
        "verification_passed",
        "verification_failed",
        "branch_merged",
    }


def test_github_ci_and_deployment_types_are_reserved_but_not_emitted():
    reserved = {kind.value for kind in RESERVED_EVENT_TYPES}
    assert {
        "pull_request_merged",
        "ci_passed",
        "review_submitted",
        "deployment_succeeded",
    } <= reserved
    assert reserved.isdisjoint({kind.value for kind in EMITTED_EVENT_TYPES})


def test_ai_usage_is_reserved_for_a_gateway_source():
    emitted = {kind.value for kind in EMITTED_OBSERVATION_TYPES}
    assert emitted == {"ai_session_started", "ai_session_ended"}
    assert "ai_usage" not in emitted


def test_records_serialise_to_json_safe_primitives():
    wire = event("branch_snapshot", lines_added=3).to_wire()
    assert wire["event_type"] == "branch_snapshot"
    assert isinstance(wire["occurred_at"], str)
    assert observation().to_wire()["observation_type"] == "ai_session_started"


# -- correlation -------------------------------------------------------------


def test_the_work_unit_id_is_derived_from_repository_and_branch():
    first = derive_work_unit_id("checkout-api", "feat/x")
    assert first == derive_work_unit_id("checkout-api", "feat/x")
    assert first != derive_work_unit_id("checkout-api", "feat/y")
    assert first != derive_work_unit_id("other-api", "feat/x")


def test_git_evidence_and_ai_evidence_land_on_the_same_work_unit():
    """The correlation strategy: both emitters derive the same key."""
    assert event("branch_snapshot").work_unit_id == observation().work_unit_id


# -- privacy -----------------------------------------------------------------


def test_neither_family_has_a_developer_identity_field():
    for model in (DevelopmentEvent, AiObservation):
        assert set(model.model_fields).isdisjoint(
            {
                "developer",
                "developer_name",
                "email",
                "username",
                "employee_id",
                "author",
            }
        )


@pytest.mark.parametrize(
    "forbidden",
    [
        "developer_name",
        "email",
        "git_author_email",
        "username",
        "prompt",
        "completion",
        "transcript",
        "diff",
        "file_paths",
        "source_code",
        "commit_message",
        "api_key",
        "openai_api_key",
        "password",
        "access_token",
        "bearer",
    ],
)
def test_sensitive_attributes_are_rejected(forbidden: str):
    with pytest.raises(ValidationError, match="may not be sent as telemetry"):
        event("branch_snapshot", **{forbidden: "anything"})


def test_sensitive_attributes_are_rejected_on_ai_evidence_too():
    with pytest.raises(ValidationError, match="may not be sent as telemetry"):
        observation(prompt="hello")


def test_sensitive_keys_are_rejected_when_nested_in_a_sub_model():
    with pytest.raises(ValidationError, match="may not be sent as telemetry"):
        event("branch_snapshot", in_progress_activity={"developer_name": "x"})


def test_token_counts_are_legitimate_usage_data_not_credentials():
    """`input_tokens` must survive the guard that catches `access_token`."""
    usage = observation("ai_usage", input_tokens=1200, output_tokens=340, cost_usd=0.04)
    assert usage.input_tokens == 1200
    assert not is_forbidden_key("input_tokens")


def test_there_is_no_free_form_bag_left():
    """A closed schema: what is not declared cannot be sent."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        event("branch_snapshot", editor_uptime_seconds=12)
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        observation(turns=3)
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        event("branch_snapshot", in_progress_activity={"largest_file_bytes": 1})


def test_the_schema_version_reflects_the_closed_schema():
    assert SCHEMA_VERSION == 4
    assert event("branch_snapshot").to_wire()["schema_version"] == 4


def test_unknown_top_level_fields_are_rejected():
    with pytest.raises(ValidationError):
        DevelopmentEvent(
            event_type=DevelopmentEventType.BRANCH_SNAPSHOT,
            organization="acme",
            project="p",
            repository="r",
            work_unit_id="wu",
            developer_email="someone@example.com",
        )


def test_aggregate_metadata_is_allowed():
    ok = event(
        "branch_snapshot",
        files_changed_count=4,
        lines_added=120,
        lines_deleted=8,
        commits_count=2,
        ai_instrumented=True,
    )
    assert ok.attributes.lines_added == 120


# -- the schema itself is privacy-safe --------------------------------------------


def _nested_models(model: type[BaseModel]) -> set[type[BaseModel]]:
    """Every pydantic model reachable from ``model``'s fields, itself included."""
    found: set[type[BaseModel]] = {model}
    for info in model.model_fields.values():
        candidates = [info.annotation]
        for candidate in list(candidates):
            origin = typing.get_origin(candidate)
            if origin in (types.UnionType, typing.Union, list, dict, tuple):
                candidates.extend(typing.get_args(candidate))
        for candidate in candidates:
            if isinstance(candidate, type) and issubclass(candidate, BaseModel):
                found |= _nested_models(candidate)
    return found


WIRE_MODELS = _nested_models(DevelopmentEvent) | _nested_models(AiObservation)

ALWAYS_FORBIDDEN = (
    "prompt",
    "completion",
    "transcript",
    "source",
    "diff",
    "filename",
    "filepath",
    "email",
    "username",
    "secret",
    "api_key",
    "password",
    "commit_message",
    "stdout",
    "remote_url",
)


def test_every_wire_model_is_closed():
    assert {m.__name__ for m in WIRE_MODELS} >= {
        "DevelopmentEvent",
        "DevelopmentAttributes",
        "InProgressActivity",
        "AiObservation",
        "AiAttributes",
    }
    for model in WIRE_MODELS:
        assert model.model_config.get("extra") == "forbid", model.__name__


def test_no_declared_field_anywhere_in_the_schema_is_a_forbidden_key():
    """Fails the moment someone adds `commit_message: str` to any model."""
    offenders = [
        f"{model.__name__}.{name}"
        for model in WIRE_MODELS
        for name in model.model_fields
        if is_forbidden_key(name)
    ]
    assert offenders == []


def test_no_declared_field_carries_free_form_content():
    """No `dict[str, Any]`, no `Any`: every field is a scalar, enum, datetime,
    a list of names, or another closed model."""
    for model in WIRE_MODELS:
        for name, info in model.model_fields.items():
            annotation = info.annotation
            assert annotation is not typing.Any, f"{model.__name__}.{name}"
            assert typing.get_origin(annotation) is not dict, f"{model.__name__}.{name}"


@pytest.mark.parametrize("forbidden", ALWAYS_FORBIDDEN)
def test_forbidden_keys_bounce_at_every_level(forbidden: str):
    assert is_forbidden_key(forbidden)
    with pytest.raises(ValidationError):
        event("branch_snapshot", **{forbidden: "x"})
    with pytest.raises(ValidationError):
        event("branch_snapshot", in_progress_activity={forbidden: "x"})
    with pytest.raises(ValidationError):
        observation(**{forbidden: "x"})
    with pytest.raises(ValidationError):
        DevelopmentEvent(
            event_type=DevelopmentEventType.BRANCH_SNAPSHOT,
            organization="acme",
            project="p",
            repository="r",
            work_unit_id="wu",
            **{forbidden: "x"},
        )
