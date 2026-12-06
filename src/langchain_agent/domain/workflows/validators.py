"""Pydantic contracts for deterministic workflow inputs/outputs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class WorkflowInput(BaseModel):
    """Schema for deterministic workflow input payloads."""

    workflow_id: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class WorkflowResult(BaseModel):
    """Schema for deterministic workflow output payloads."""

    workflow_id: str
    status: str
    result_payload: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class WorkflowAuditEvent(BaseModel):
    """Schema for deterministic workflow audit events."""

    event_type: str
    timestamp: str
    details: dict[str, Any] = Field(default_factory=dict)
