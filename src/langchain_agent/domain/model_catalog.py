"""Declarative model registry for chat models and embeddings."""

from dataclasses import dataclass
from typing import Any

PROVIDER_DISPLAY_NAMES = {
    "anthropic": "Anthropic",
    "bedrock": "AWS Bedrock",
    "google": "Google",
    "lmstudio": "LM Studio",
    "ollama": "Ollama",
    "openai": "OpenAI",
}


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Provider-agnostic description of a model entry."""

    alias: str
    provider: str
    model_id: str
    description: str
    capabilities: tuple[str, ...]
    recommended: bool = False
    inference_profile_id: str | None = None
    # The current Claude generation removed the sampling parameters: sending
    # temperature / top_p / top_k returns HTTP 400. Model factories must consult
    # this flag rather than passing temperature unconditionally.
    supports_sampling_params: bool = True

    def to_api_dict(self) -> dict[str, Any]:
        """Return a stable API-facing representation of the model."""
        return {
            "id": self.alias,
            "object": "model",
            "provider": self.provider,
            "provider_display_name": PROVIDER_DISPLAY_NAMES.get(
                self.provider, self.provider.title()
            ),
            "model_id": self.model_id,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "recommended": self.recommended,
        }


CHAT_MODEL_SPECS = (
    ModelSpec(
        alias="claude-opus-5",
        provider="anthropic",
        model_id="claude-opus-5",
        description="Anthropic's Opus tier: deep reasoning and long-horizon agents.",
        capabilities=("chat", "tools", "thinking"),
        recommended=True,
        supports_sampling_params=False,
    ),
    ModelSpec(
        alias="claude-sonnet-5",
        provider="anthropic",
        model_id="claude-sonnet-5",
        description="Balanced Claude tier: near-Opus quality at Sonnet cost.",
        capabilities=("chat", "tools", "thinking"),
        supports_sampling_params=False,
    ),
    ModelSpec(
        alias="claude-haiku-4-5",
        provider="anthropic",
        model_id="claude-haiku-4-5",
        description="Fastest, cheapest Claude tier for simple, high-volume tasks.",
        capabilities=("chat", "tools"),
    ),
    ModelSpec(
        alias="gpt-4o-mini",
        provider="openai",
        model_id="gpt-4o-mini",
        description="Fast and cost-efficient OpenAI chat model.",
        capabilities=("chat", "tools"),
        recommended=True,
    ),
    ModelSpec(
        alias="gpt-4o",
        provider="openai",
        model_id="gpt-4o",
        description="Balanced OpenAI multimodal chat model.",
        capabilities=("chat", "tools"),
    ),
    ModelSpec(
        alias="claude-3-5-sonnet",
        provider="bedrock",
        model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
        inference_profile_id="us.anthropic.claude-3-5-sonnet-20241022-v2:0",
        description="Claude Sonnet via Bedrock cross-region inference.",
        capabilities=("chat", "tools"),
        recommended=True,
    ),
    ModelSpec(
        alias="claude-3-haiku",
        provider="bedrock",
        model_id="anthropic.claude-3-haiku-20240307-v1:0",
        description="Fast Claude model served through Bedrock.",
        capabilities=("chat",),
    ),
    ModelSpec(
        alias="gemini-2.5-flash",
        provider="google",
        model_id="gemini-2.5-flash",
        description="Fast Gemini model for interactive workloads.",
        capabilities=("chat", "tools"),
        recommended=True,
    ),
    ModelSpec(
        alias="gemini-2.5-pro",
        provider="google",
        model_id="gemini-2.5-pro",
        description="High-capability Gemini model for advanced reasoning.",
        capabilities=("chat", "tools"),
    ),
    ModelSpec(
        alias="llama3.1",
        provider="ollama",
        model_id="llama3.1",
        description="Self-hosted Llama 3.1 served by Ollama.",
        capabilities=("chat", "tools"),
        recommended=True,
    ),
    ModelSpec(
        alias="qwen3",
        provider="ollama",
        model_id="qwen3",
        description="Self-hosted Qwen chat model served by Ollama.",
        capabilities=("chat", "tools"),
    ),
    ModelSpec(
        alias="qwen3:8b",
        provider="ollama",
        model_id="qwen3:8b",
        description="Smaller, faster variant of the Qwen model.",
        capabilities=("chat", "tools"),
    ),
)

EMBEDDING_MODEL_SPECS = (
    ModelSpec(
        alias="text-embedding-3-small",
        provider="openai",
        model_id="text-embedding-3-small",
        description="Default OpenAI embedding model.",
        capabilities=("embeddings",),
        recommended=True,
    ),
    ModelSpec(
        alias="text-embedding-3-large",
        provider="openai",
        model_id="text-embedding-3-large",
        description="Higher-capacity OpenAI embedding model.",
        capabilities=("embeddings",),
    ),
    ModelSpec(
        alias="amazon-titan-embed-text-v2:0",
        provider="bedrock",
        model_id="amazon.titan-embed-text-v2:0",
        description="Amazon Titan text embeddings via Bedrock.",
        capabilities=("embeddings",),
        recommended=True,
    ),
    ModelSpec(
        alias="text-embedding-004",
        provider="google",
        model_id="text-embedding-004",
        description="Google text embedding model.",
        capabilities=("embeddings",),
        recommended=True,
    ),
    ModelSpec(
        alias="nomic-embed-text",
        provider="ollama",
        model_id="nomic-embed-text",
        description="Self-hosted Nomic embeddings served by Ollama.",
        capabilities=("embeddings",),
        recommended=True,
    ),
)

CHAT_MODEL_REGISTRY = {spec.alias: spec for spec in CHAT_MODEL_SPECS}
EMBEDDING_MODEL_REGISTRY = {spec.alias: spec for spec in EMBEDDING_MODEL_SPECS}


def _resolve_model(
    registry: dict[str, ModelSpec],
    model_name: str,
    provider: str | None,
    capability: str,
) -> ModelSpec:
    """Resolve a registry alias, or accept a provider-native model identifier."""
    if model_name in registry:
        spec = registry[model_name]
        if provider and spec.provider != provider:
            raise ValueError(
                f"Model '{model_name}' is registered for provider "
                f"'{spec.provider}', not '{provider}'."
            )
        return spec

    if not provider:
        raise ValueError(
            f"Unknown {capability} model '{model_name}'. Provide an explicit provider "
            "or use a registered alias."
        )

    return ModelSpec(
        alias=model_name,
        provider=provider,
        model_id=model_name,
        description=f"Custom {provider.title()} {capability} model.",
        capabilities=(capability,),
        # Unregistered Anthropic ids default to the safe side: omitting
        # temperature never fails, while sending it to a current Claude model
        # returns HTTP 400. Register the alias above to opt back in.
        supports_sampling_params=provider != "anthropic",
    )


def embedding_model_is_registered(alias: str) -> bool:
    """True when the alias resolves on its own, with no provider to disambiguate."""
    return alias in EMBEDDING_MODEL_REGISTRY


def resolve_chat_model(model_name: str, provider: str | None = None) -> ModelSpec:
    """Resolve a chat model alias into provider metadata."""
    return _resolve_model(CHAT_MODEL_REGISTRY, model_name, provider, "chat")


def resolve_embedding_model(model_name: str, provider: str | None = None) -> ModelSpec:
    """Resolve an embedding model alias into provider metadata."""
    return _resolve_model(
        EMBEDDING_MODEL_REGISTRY,
        model_name,
        provider,
        "embeddings",
    )


def list_chat_models() -> list[dict[str, Any]]:
    """Return all registered chat models as API-friendly dictionaries."""
    return [spec.to_api_dict() for spec in CHAT_MODEL_SPECS]


def list_embedding_models() -> list[dict[str, Any]]:
    """Return all registered embedding models as API-friendly dictionaries."""
    return [spec.to_api_dict() for spec in EMBEDDING_MODEL_SPECS]
