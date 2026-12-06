"""Deterministic workflow state models.

This package is intentionally independent from the LLM graph modules so it can
be used for structured, auditable, compliance-oriented flows.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

WorkflowStatus = Literal["pending", "running", "completed", "failed"]


class WorkflowState(TypedDict):
    """State container for deterministic workflow execution."""

    workflow_id: str
    input_payload: dict[str, Any]
    result_payload: dict[str, Any]
    status: WorkflowStatus
    steps: list[str]
    errors: list[str]
    audit_events: list[dict[str, Any]]
