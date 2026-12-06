"""Unit tests for the deterministic workflow pattern.

These modules are pure by governance (`.github/domain-boundaries.md`): no LLM,
no network, no database. The tests below pin that purity — every action must be
a total function of its input state.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.workflows import (
    WorkflowAuditEvent,
    WorkflowInput,
    WorkflowResult,
    WorkflowState,
    build_audit_event,
    complete_workflow,
    start_workflow,
    validate_required_fields,
)


def _state(**overrides) -> WorkflowState:
    base: WorkflowState = {
        "workflow_id": "wf-1",
        "input_payload": {"patient_id": "p-1"},
        "result_payload": {},
        "status": "pending",
        "steps": [],
        "errors": [],
        "audit_events": [],
    }
    base.update(overrides)  # type: ignore[typeddict-item]
    return base


class TestActions:
    def test_start_workflow_transitions_to_running(self):
        result = start_workflow(_state())

        assert result["status"] == "running"
        assert result["steps"] == ["start_workflow"]
        assert result["audit_events"][0]["event_type"] == "workflow_started"
        assert result["audit_events"][0]["details"] == {"workflow_id": "wf-1"}

    def test_start_workflow_does_not_mutate_its_input(self):
        original = _state()
        start_workflow(original)

        assert original["status"] == "pending"
        assert original["steps"] == []
        assert original["audit_events"] == []

    def test_validate_required_fields_passes_when_all_present(self):
        result = validate_required_fields(_state(), ["patient_id"])

        assert result["status"] == "pending"
        assert result["errors"] == []
        assert result["audit_events"][-1]["event_type"] == "validation_passed"

    def test_validate_required_fields_fails_and_names_the_missing_ones(self):
        result = validate_required_fields(_state(), ["patient_id", "encounter_id"])

        assert result["status"] == "failed"
        assert result["errors"] == ["Missing required fields: encounter_id"]
        event = result["audit_events"][-1]
        assert event["event_type"] == "validation_failed"
        assert event["details"] == {"missing_fields": ["encounter_id"]}

    def test_complete_workflow_stores_the_result_payload(self):
        result = complete_workflow(_state(status="running"), {"score": 42})

        assert result["status"] == "completed"
        assert result["result_payload"] == {"score": 42}
        assert result["steps"] == ["complete_workflow"]
        assert result["audit_events"][-1]["event_type"] == "workflow_completed"

    def test_actions_compose_and_accumulate_steps(self):
        state = start_workflow(_state())
        state = validate_required_fields(state, ["patient_id"])
        state = complete_workflow(state, {"ok": True})

        assert state["steps"] == [
            "start_workflow",
            "validate_required_fields",
            "complete_workflow",
        ]
        assert [event["event_type"] for event in state["audit_events"]] == [
            "workflow_started",
            "validation_passed",
            "workflow_completed",
        ]


class TestAudit:
    def test_build_audit_event_defaults_details_to_an_empty_dict(self):
        event = build_audit_event("something_happened")

        assert event["event_type"] == "something_happened"
        assert event["details"] == {}

    def test_timestamp_is_timezone_aware_utc_iso8601(self):
        parsed = datetime.fromisoformat(build_audit_event("x")["timestamp"])

        assert parsed.tzinfo is not None
        assert parsed.utcoffset().total_seconds() == 0


class TestValidators:
    def test_workflow_input_rejects_an_empty_id(self):
        with pytest.raises(ValidationError):
            WorkflowInput(workflow_id="")

    def test_workflow_input_defaults_payload_to_an_empty_dict(self):
        assert WorkflowInput(workflow_id="wf-1").payload == {}

    def test_workflow_result_defaults_collections(self):
        result = WorkflowResult(workflow_id="wf-1", status="completed")

        assert result.result_payload == {}
        assert result.errors == []

    def test_audit_event_round_trips_a_built_event(self):
        event = WorkflowAuditEvent(**build_audit_event("x", details={"a": 1}))

        assert event.event_type == "x"
        assert event.details == {"a": 1}
