"""The local Agent Inspector's recording side: a graph wrapper and a run store.

Off by default and imported only when ``INSPECTOR_ENABLED=true``, so an agent
that does not use it loads none of it. The viewing side lives in
``interface/inspector``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.execution.redaction import CaptureMode
from agent_starter_demo.infrastructure.inspector.recorder import (
    EventSink,
    RecordingGraphRunner,
    configuration_fingerprint,
)
from agent_starter_demo.infrastructure.inspector.store import (
    InvalidRunIdError,
    JsonlRunStore,
)

if TYPE_CHECKING:
    from agent_starter_demo.config import AgentConfig


def build_recording_runner(
    graph: Any, config: AgentConfig, *, session_id: str | None = None
) -> RecordingGraphRunner:
    """Wrap ``graph`` so every run is recorded under ``config.inspector_dir``."""
    return RecordingGraphRunner(
        graph,
        JsonlRunStore(config.inspector_dir, max_runs=config.inspector_max_runs),
        agent_id=config.agent_slug,
        agent_version=config.agent_version,
        session_id=session_id,
        configuration_version=configuration_fingerprint(config),
        capture=CaptureMode(config.inspector_capture),
    )


__all__ = [
    "EventSink",
    "InvalidRunIdError",
    "JsonlRunStore",
    "RecordingGraphRunner",
    "build_recording_runner",
    "configuration_fingerprint",
]
