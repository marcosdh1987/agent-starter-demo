"""Audit helpers for deterministic workflows."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def build_audit_event(
    event_type: str, *, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a serializable audit event for workflow traces."""
    return {
        "event_type": event_type,
        "timestamp": datetime.now(UTC).isoformat(),
        "details": details or {},
    }
