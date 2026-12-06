"""Pure action functions for deterministic workflows.

These functions avoid network, database, and LLM calls by design.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.workflows.audit import build_audit_event

if TYPE_CHECKING:
    from agent_starter_demo.domain.workflows.state import WorkflowState


def start_workflow(state: WorkflowState) -> WorkflowState:
    """Transition workflow state to running."""
    return {
        **state,
        "status": "running",
        "steps": [*state["steps"], "start_workflow"],
        "audit_events": [
            *state["audit_events"],
            build_audit_event(
                "workflow_started", details={"workflow_id": state["workflow_id"]}
            ),
        ],
    }


def validate_required_fields(
    state: WorkflowState, required_fields: list[str]
) -> WorkflowState:
    """Validate required input fields deterministically."""
    missing = [
        field for field in required_fields if field not in state["input_payload"]
    ]

    if not missing:
        return {
            **state,
            "steps": [*state["steps"], "validate_required_fields"],
            "audit_events": [
                *state["audit_events"],
                build_audit_event(
                    "validation_passed", details={"required_fields": required_fields}
                ),
            ],
        }

    return {
        **state,
        "status": "failed",
        "steps": [*state["steps"], "validate_required_fields"],
        "errors": [*state["errors"], f"Missing required fields: {', '.join(missing)}"],
        "audit_events": [
            *state["audit_events"],
            build_audit_event("validation_failed", details={"missing_fields": missing}),
        ],
    }


def complete_workflow(
    state: WorkflowState, result_payload: dict[str, Any]
) -> WorkflowState:
    """Mark workflow as completed and store deterministic output."""
    return {
        **state,
        "status": "completed",
        "result_payload": result_payload,
        "steps": [*state["steps"], "complete_workflow"],
        "audit_events": [
            *state["audit_events"],
            build_audit_event("workflow_completed"),
        ],
    }
