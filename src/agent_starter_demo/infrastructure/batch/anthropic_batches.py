"""The Message Batches API, behind the ``BatchClient`` port.

Half the token price, up to a 24-hour window, no latency guarantee, and no
multi-turn tool calling. Those constraints decide what belongs in a batch;
``domain/batch/requests.suits_batch_processing`` encodes them.

The client is injected rather than constructed here. That keeps the whole
translation layer testable with a fake — the only line that genuinely needs the
network is the one that builds the SDK client, and it is isolated in
:func:`build_anthropic_client` for exactly that reason.

Results are yielded as they arrive and are **not** ordered. Callers must key them
by ``custom_id``; ``application/batch_service.py`` does, and that is the point of
the port.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.batch.requests import (
    BatchResultItem,
    BatchResultStatus,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from agent_starter_demo.config import AgentConfig
    from agent_starter_demo.domain.batch.requests import BatchRequest

DEFAULT_MAX_TOKENS = 4096


def build_anthropic_client(config: AgentConfig) -> Any:
    """Construct an Anthropic SDK client from configuration.

    Raises:
        RuntimeError: if the SDK is not installed.
    """
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise RuntimeError(
            "The Batch API needs the `anthropic` package. Install it with `uv sync`."
        ) from exc

    if config.anthropic_api_key:  # pragma: no cover - constructs a real client
        return anthropic.Anthropic(api_key=config.anthropic_api_key)
    return anthropic.Anthropic()  # pragma: no cover - reads the environment


class AnthropicBatchClient:
    """Submits and collects Message Batches."""

    def __init__(
        self,
        client: Any,
        *,
        model: str = "claude-opus-5",
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    def submit(self, requests: Sequence[BatchRequest]) -> str:
        """Submit a batch and return its id."""
        payload = [
            {
                "custom_id": request.custom_id,
                "params": {
                    "model": self._model,
                    "max_tokens": self._max_tokens,
                    "messages": [{"role": "user", "content": request.prompt}],
                },
            }
            for request in requests
        ]
        batch = self._client.messages.batches.create(requests=payload)
        logger.info("Submitted %d requests as batch %s", len(payload), batch.id)
        return str(batch.id)

    def status(self, batch_id: str) -> str:
        """Return the batch's processing status."""
        return str(self._client.messages.batches.retrieve(batch_id).processing_status)

    def results(self, batch_id: str) -> Iterator[BatchResultItem]:
        """Yield each result, in whatever order the API returns them."""
        for entry in self._client.messages.batches.results(batch_id):
            yield self._to_item(entry)

    @staticmethod
    def _to_item(entry: Any) -> BatchResultItem:
        """Translate one SDK result into the domain's shape."""
        outcome = entry.result
        status = BatchResultStatus(outcome.type)

        if status is not BatchResultStatus.SUCCEEDED:
            return BatchResultItem(
                custom_id=entry.custom_id,
                status=status,
                error=str(getattr(outcome, "error", "") or ""),
            )

        text = "".join(
            block.text
            for block in outcome.message.content
            if getattr(block, "type", None) == "text"
        )
        return BatchResultItem(
            custom_id=entry.custom_id,
            status=status,
            content=text,
        )


__all__ = ["DEFAULT_MAX_TOKENS", "AnthropicBatchClient", "build_anthropic_client"]
