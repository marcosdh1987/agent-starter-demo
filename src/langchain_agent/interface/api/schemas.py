"""Request and response contracts for the HTTP API.

Transport shapes only. The OpenAI-compatible models are a deliberate subset —
just enough of the wire format for Open WebUI to talk to this agent — not a
faithful reproduction of the upstream schema.
"""

from pydantic import BaseModel


class QueryRequest(BaseModel):
    """Request body for the main chat endpoint."""

    question: str
    """The user's question or instruction."""


class QueryResponse(BaseModel):
    """Response body for the main chat endpoint."""

    answer: str
    """The agent's answer."""

    escalated: bool = False
    """True when the turn ended without a usable answer (truncated or refused).

    A client must not present such a response as complete; surface it as an
    incomplete answer or hand off to a human instead.
    """

    stop_reason: str | None = None
    """Why the model stopped, when the run escalated (e.g. ``max_tokens``)."""


class OpenAIMessage(BaseModel):
    """OpenAI-style chat message."""

    role: str
    content: str


class OpenAIChatCompletionsRequest(BaseModel):
    """Subset of OpenAI chat completions request used by Open WebUI."""

    model: str | None = None
    messages: list[OpenAIMessage]
    stream: bool = False


class OpenAIEmbeddingsRequest(BaseModel):
    """Subset of OpenAI embeddings request supported by this API."""

    model: str | None = None
    input: str | list[str]
    encoding_format: str = "float"


__all__ = [
    "OpenAIChatCompletionsRequest",
    "OpenAIEmbeddingsRequest",
    "OpenAIMessage",
    "QueryRequest",
    "QueryResponse",
]
