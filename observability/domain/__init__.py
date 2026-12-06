"""Pure contract for the development-telemetry plane. stdlib + pydantic only.

This is the wire contract the emitter sends and a central Engineering
Delivery Observatory collector (not part of this repository) receives. Nothing here stores, folds or
projects anything: that is the backend's job.
"""

from observability.domain.events import (
    EMITTED_EVENT_TYPES,
    EMITTED_OBSERVATION_TYPES,
    FORBIDDEN_ATTRIBUTE_KEYS,
    FORBIDDEN_ATTRIBUTE_MARKERS,
    RESERVED_EVENT_TYPES,
    SCHEMA_VERSION,
    AiAttributes,
    AiObservation,
    AiObservationType,
    DevelopmentAttributes,
    DevelopmentEvent,
    DevelopmentEventType,
    InProgressActivity,
    SnapshotTrigger,
    TelemetryRecord,
    TelemetryScope,
    reject_sensitive_keys,
)
from observability.domain.work_unit import (
    AiObservationStatus,
    ChangeStats,
    CompletionSource,
    VerificationStatus,
    WorkUnitSource,
    derive_trunk_work_unit_id,
    derive_work_unit_id,
    trunk_window_label,
)

__all__ = [
    "EMITTED_EVENT_TYPES",
    "EMITTED_OBSERVATION_TYPES",
    "FORBIDDEN_ATTRIBUTE_KEYS",
    "FORBIDDEN_ATTRIBUTE_MARKERS",
    "RESERVED_EVENT_TYPES",
    "SCHEMA_VERSION",
    "AiAttributes",
    "AiObservation",
    "AiObservationStatus",
    "AiObservationType",
    "ChangeStats",
    "CompletionSource",
    "DevelopmentAttributes",
    "DevelopmentEvent",
    "DevelopmentEventType",
    "InProgressActivity",
    "SnapshotTrigger",
    "TelemetryRecord",
    "TelemetryScope",
    "VerificationStatus",
    "WorkUnitSource",
    "derive_trunk_work_unit_id",
    "derive_work_unit_id",
    "reject_sensitive_keys",
    "trunk_window_label",
]
