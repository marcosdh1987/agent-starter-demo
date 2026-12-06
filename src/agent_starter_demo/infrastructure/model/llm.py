"""LLM factory and model helpers.

Centralises provider-specific model creation so the rest of the codebase
never imports concrete LLM integrations directly.
"""

import logging
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import SecretStr

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.model_catalog import (
    ModelSpec,
    list_chat_models,
    resolve_chat_model,
)

logger = logging.getLogger(__name__)

# ChatAnthropic defaults max_tokens to 1024, which truncates most agent answers
# mid-sentence. Applied only when MAX_TOKENS is unset.
_ANTHROPIC_DEFAULT_MAX_TOKENS = 8192


def _tuning_kwargs(config: AgentConfig, spec: ModelSpec) -> dict[str, Any]:
    """Return the optional tuning kwargs that apply to this model.

    Every value is omitted when unset so the provider default stands, which is
    what keeps a default-configured call byte-identical to the pre-tuning one.
    ``temperature`` is additionally omitted for models that reject sampling
    parameters -- see ``ModelSpec.supports_sampling_params``.
    """
    kwargs: dict[str, Any] = {}
    if spec.supports_sampling_params:
        kwargs["temperature"] = config.temperature
    if config.max_tokens is not None:
        kwargs["max_tokens"] = config.max_tokens
    if config.max_retries is not None:
        kwargs["max_retries"] = config.max_retries
    return kwargs


def build_llm(config: AgentConfig) -> BaseChatModel:
    """Create and return a configured chat model instance.

    Parameters
    ----------
    config:
        Agent configuration. Provider and model resolution are read from
        this object.

    Returns
    -------
    BaseChatModel
        A ready-to-use LangChain chat model.
    """
    spec = resolve_chat_model(config.active_model_name, config.active_model_provider)
    tuning = _tuning_kwargs(config, spec)
    logger.debug(
        "Building LLM: provider=%s, model=%s, tuning=%s",
        spec.provider,
        spec.model_id,
        sorted(tuning),
    )

    if spec.provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        # ChatAnthropic types api_key as a required SecretStr, so an unset key
        # is expressed by omitting the kwarg -- the SDK then reads
        # ANTHROPIC_API_KEY from the environment itself.
        anthropic_kwargs: dict[str, Any] = {
            "max_tokens": _ANTHROPIC_DEFAULT_MAX_TOKENS,
            **tuning,
        }
        if config.anthropic_api_key:
            anthropic_kwargs["api_key"] = SecretStr(config.anthropic_api_key)

        return ChatAnthropic(
            model_name=spec.model_id,
            timeout=None,
            stop=None,
            **anthropic_kwargs,
        )

    if spec.provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=spec.model_id,
            api_key=SecretStr(config.openai_api_key) if config.openai_api_key else None,
            **tuning,
        )

    if spec.provider == "lmstudio":
        from langchain_openai import ChatOpenAI

        # LM Studio speaks OpenAI's wire format, so the OpenAI adapter is the
        # client and only the endpoint differs. It stays a separate arm rather
        # than folding into the one above because the two are *not*
        # interchangeable further downstream: LM Studio rejects a named
        # tool_choice that OpenAI accepts, and its model ids are local to
        # whoever runs the server. The key is always sent -- the server ignores
        # it, and the client will not construct without one.
        return ChatOpenAI(
            model=spec.model_id,
            base_url=config.lmstudio_base_url,
            api_key=SecretStr(config.lmstudio_api_key),
            **tuning,
        )

    if spec.provider == "bedrock":
        from langchain_aws import ChatBedrockConverse

        return ChatBedrockConverse(
            model=spec.inference_profile_id or spec.model_id,
            region_name=config.aws_region,
            **tuning,
        )

    if spec.provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=spec.model_id,
            google_api_key=config.google_api_key or None,
            **tuning,
        )

    if spec.provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=spec.model_id,
            base_url=config.ollama_base_url,
            **tuning,
        )

    raise ValueError(f"Unsupported chat model provider '{spec.provider}'.")


__all__ = ["build_llm", "list_chat_models"]
