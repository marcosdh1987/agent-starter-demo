"""Where a piece of evidence goes once it has been built.

Telemetry is best-effort. A sink returns a boolean and never raises: an
unreachable backend is an inconvenience for the dashboard and must not be an
outage for the person trying to work. Every failure path in this module ends in
a log line and ``False``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import httpx

from observability.client.config import ClientConfig, ObservabilityMode
from observability.domain.events import AiObservation

if TYPE_CHECKING:
    from observability.domain.events import TelemetryRecord

logger = logging.getLogger(__name__)

EVENTS_PATH = "/events"
OBSERVATIONS_PATH = "/ai-observations"


@runtime_checkable
class TelemetrySink(Protocol):
    """Accepts a record. Returns whether it was delivered. Never raises."""

    def emit(self, record: TelemetryRecord) -> bool: ...


class NullSink:
    """Drops everything. Used when telemetry is disabled or not configured."""

    def emit(self, record: TelemetryRecord) -> bool:
        logger.debug("telemetry disabled, dropping %s", type(record).__name__)
        return False


def route(record: TelemetryRecord) -> str:
    """Delivery evidence and AI evidence go to different endpoints."""
    return OBSERVATIONS_PATH if isinstance(record, AiObservation) else EVENTS_PATH


class HttpSink:
    """Posts one record to the central Observatory.

    The same sink serves a pilot endpoint on ``localhost`` and the central
    Observatory behind the AI gateway; only ``endpoint`` differs.
    """

    def __init__(self, config: ClientConfig) -> None:
        self._config = config

    def url_for(self, record: TelemetryRecord) -> str:
        return f"{self._config.endpoint}{route(record)}"

    def emit(self, record: TelemetryRecord) -> bool:
        url = self.url_for(record)
        headers = {"content-type": "application/json"}
        if self._config.api_key:
            headers["authorization"] = f"Bearer {self._config.api_key}"
        try:
            response = httpx.post(
                url,
                json=record.to_wire(),
                headers=headers,
                timeout=self._config.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            # Discreet by design: one line, no traceback, no interruption.
            logger.warning(
                "observability: telemetry endpoint unreachable at %s (%s) — continuing",
                url,
                exc.__class__.__name__,
            )
            return False
        if response.status_code >= 400:
            logger.warning(
                "observability: telemetry endpoint rejected %s with HTTP %s — continuing",
                type(record).__name__,
                response.status_code,
            )
            return False
        return True


def build_sink(config: ClientConfig) -> TelemetrySink:
    """Pick a sink from configuration. Local and remote share one implementation."""
    if config.mode is ObservabilityMode.DISABLED:
        return NullSink()
    return HttpSink(config)
