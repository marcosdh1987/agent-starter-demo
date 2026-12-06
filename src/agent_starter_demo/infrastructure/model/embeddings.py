"""Embeddings factory and helpers."""

import logging
from collections.abc import Sequence

from langchain_core.embeddings import Embeddings
from pydantic import SecretStr

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.model_catalog import (
    embedding_model_is_registered,
    list_embedding_models,
    resolve_embedding_model,
)

logger = logging.getLogger(__name__)


def build_embeddings(
    config: AgentConfig,
    model_name: str | None = None,
    provider: str | None = None,
) -> Embeddings:
    """Create and return a configured embeddings client."""
    if model_name:
        # An id the registry never heard of still resolves, provided something
        # can name its provider -- falling back to the configured one is what
        # lets a deployment serve ids only its own server knows. A registered
        # alias still wins outright, so `nomic-embed-text` keeps routing to
        # Ollama even when EMBEDDING_PROVIDER=openai.
        fallback = (
            None
            if embedding_model_is_registered(model_name)
            else config.active_embedding_provider
        )
        spec = resolve_embedding_model(model_name, provider or fallback)
    else:
        spec = resolve_embedding_model(
            config.active_embedding_model,
            provider or config.active_embedding_provider,
        )

    logger.debug(
        "Building embeddings: provider=%s, model=%s",
        spec.provider,
        spec.model_id,
    )

    if spec.provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=spec.model_id,
            api_key=SecretStr(config.openai_api_key) if config.openai_api_key else None,
        )

    if spec.provider == "lmstudio":
        from langchain_openai import OpenAIEmbeddings

        # check_embedding_ctx_length=False is load-bearing, not tuning. Left on,
        # the client tokenises locally with tiktoken and posts an array of token
        # ids -- a shape OpenAI accepts and LM Studio rejects with 400
        # "'input' field must be a string or an array of strings". Turning it
        # off is what makes the client post the raw text instead.
        return OpenAIEmbeddings(
            model=spec.model_id,
            base_url=config.lmstudio_base_url,
            api_key=SecretStr(config.lmstudio_api_key),
            check_embedding_ctx_length=False,
        )

    if spec.provider == "bedrock":
        from langchain_aws import BedrockEmbeddings

        return BedrockEmbeddings(
            model_id=spec.model_id,
            region_name=config.aws_region,
        )

    if spec.provider == "google":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        # The field is declared `google_api_key` but aliased to `api_key`; the
        # alias is the name the constructor signature actually advertises.
        return GoogleGenerativeAIEmbeddings(
            model=spec.model_id,
            api_key=SecretStr(config.google_api_key) if config.google_api_key else None,
        )

    if spec.provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=spec.model_id,
            base_url=config.ollama_base_url,
        )

    raise ValueError(f"Unsupported embeddings provider '{spec.provider}'.")


def embed_input(
    embedder: Embeddings,
    value: str | Sequence[str],
) -> list[float] | list[list[float]]:
    """Embed a single input string or a batch of strings."""
    if isinstance(value, str):
        return embedder.embed_query(value)
    return embedder.embed_documents(list(value))


__all__ = ["build_embeddings", "embed_input", "list_embedding_models"]
