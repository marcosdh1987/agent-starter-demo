"""Unit tests for provider-aware model factories."""

import inspect
import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

from pydantic import SecretStr

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.model.embeddings import build_embeddings
from agent_starter_demo.infrastructure.model.llm import build_llm


def _module(name: str, **attrs) -> ModuleType:
    module = ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return module


def test_build_llm_uses_openai_factory():
    mock_chat_openai = MagicMock(return_value="openai-llm")
    fake_module = _module("langchain_openai", ChatOpenAI=mock_chat_openai)
    config = AgentConfig(_env_file=None, openai_api_key="test-key")

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        llm = build_llm(config)

    assert llm == "openai-llm"
    mock_chat_openai.assert_called_once_with(
        model="gpt-4o-mini",
        temperature=0.7,
        api_key=SecretStr("test-key"),
    )


def test_build_llm_uses_ollama_factory():
    mock_chat_ollama = MagicMock(return_value="ollama-llm")
    fake_module = _module("langchain_ollama", ChatOllama=mock_chat_ollama)
    config = AgentConfig(
        _env_file=None,
        model_provider="ollama",
        model_name="llama3.1",
        ollama_base_url="http://192.168.1.60:11434",
        temperature=0.1,
    )

    with patch.dict(sys.modules, {"langchain_ollama": fake_module}):
        llm = build_llm(config)

    assert llm == "ollama-llm"
    mock_chat_ollama.assert_called_once_with(
        model="llama3.1",
        base_url="http://192.168.1.60:11434",
        temperature=0.1,
    )


def test_build_llm_uses_anthropic_factory_without_temperature():
    """Claude's current generation rejects sampling params -- omit temperature."""
    mock_chat_anthropic = MagicMock(return_value="anthropic-llm")
    fake_module = _module("langchain_anthropic", ChatAnthropic=mock_chat_anthropic)
    config = AgentConfig(
        _env_file=None,
        model_provider="anthropic",
        model_name="claude-opus-5",
        anthropic_api_key="anthropic-test-key",
    )

    with patch.dict(sys.modules, {"langchain_anthropic": fake_module}):
        llm = build_llm(config)

    assert llm == "anthropic-llm"
    kwargs = mock_chat_anthropic.call_args.kwargs
    assert kwargs["model_name"] == "claude-opus-5"
    assert kwargs["api_key"] == SecretStr("anthropic-test-key")
    assert kwargs["max_tokens"] == 8192
    assert "temperature" not in kwargs


def test_build_llm_keeps_temperature_for_models_that_accept_it():
    """haiku-4-5 predates the sampling-parameter removal, so it keeps it."""
    mock_chat_anthropic = MagicMock(return_value="anthropic-llm")
    fake_module = _module("langchain_anthropic", ChatAnthropic=mock_chat_anthropic)
    config = AgentConfig(
        _env_file=None,
        model_provider="anthropic",
        model_name="claude-haiku-4-5",
        temperature=0.2,
    )

    with patch.dict(sys.modules, {"langchain_anthropic": fake_module}):
        build_llm(config)

    assert mock_chat_anthropic.call_args.kwargs["temperature"] == 0.2


def test_build_llm_forwards_max_tokens_and_retries_when_set():
    mock_chat_openai = MagicMock(return_value="openai-llm")
    fake_module = _module("langchain_openai", ChatOpenAI=mock_chat_openai)
    config = AgentConfig(_env_file=None, max_tokens=512, max_retries=5)

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        build_llm(config)

    kwargs = mock_chat_openai.call_args.kwargs
    assert kwargs["max_tokens"] == 512
    assert kwargs["max_retries"] == 5


def test_build_embeddings_uses_google_factory():
    mock_embeddings = MagicMock(return_value="google-embeddings")
    fake_module = _module(
        "langchain_google_genai",
        GoogleGenerativeAIEmbeddings=mock_embeddings,
    )
    config = AgentConfig(
        _env_file=None,
        embedding_provider="google",
        embedding_model="text-embedding-004",
        google_api_key="google-test-key",
    )

    with patch.dict(sys.modules, {"langchain_google_genai": fake_module}):
        embedder = build_embeddings(config)

    assert embedder == "google-embeddings"
    # `api_key` is the alias the constructor advertises for the field declared
    # as `google_api_key`; both work at runtime, only the alias type-checks.
    mock_embeddings.assert_called_once_with(
        model="text-embedding-004",
        api_key=SecretStr("google-test-key"),
    )


def test_build_embeddings_accepts_registered_override_without_provider_change():
    mock_embeddings = MagicMock(return_value="ollama-embeddings")
    fake_module = _module("langchain_ollama", OllamaEmbeddings=mock_embeddings)
    config = AgentConfig(_env_file=None)

    with patch.dict(sys.modules, {"langchain_ollama": fake_module}):
        embedder = build_embeddings(config, model_name="nomic-embed-text")

    assert embedder == "ollama-embeddings"
    mock_embeddings.assert_called_once_with(
        model="nomic-embed-text",
        base_url="http://localhost:11434",
    )


def test_build_llm_uses_the_openai_client_for_lmstudio():
    """LM Studio speaks OpenAI's wire format, so the OpenAI adapter is the client."""
    mock_chat_openai = MagicMock(return_value="lmstudio-llm")
    fake_module = _module("langchain_openai", ChatOpenAI=mock_chat_openai)
    config = AgentConfig(
        _env_file=None,
        model_provider="lmstudio",
        model_name="qwen/qwen3.6-35b-a3b",
        lmstudio_base_url="http://192.168.1.50:1234/v1",
        temperature=0.1,
    )

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        llm = build_llm(config)

    assert llm == "lmstudio-llm"
    mock_chat_openai.assert_called_once_with(
        model="qwen/qwen3.6-35b-a3b",
        base_url="http://192.168.1.50:1234/v1",
        api_key=SecretStr("lm-studio"),
        temperature=0.1,
    )


def test_build_llm_always_sends_a_key_to_lmstudio(monkeypatch):
    """A local server needs no key, but the OpenAI client will not start without one.

    ``ChatOpenAI(api_key=None)`` raises OpenAIError at construction when
    OPENAI_API_KEY is absent from the environment -- which is exactly the
    machine an LM Studio user is on. Copying the openai arm's
    ``... if config.openai_api_key else None`` would reintroduce that.
    """
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    mock_chat_openai = MagicMock(return_value="lmstudio-llm")
    fake_module = _module("langchain_openai", ChatOpenAI=mock_chat_openai)
    config = AgentConfig(
        _env_file=None,
        model_provider="lmstudio",
        model_name="qwen/qwen3.6-35b-a3b",
    )

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        build_llm(config)

    api_key = mock_chat_openai.call_args.kwargs["api_key"]
    assert api_key.get_secret_value() == "lm-studio"


def test_build_embeddings_uses_the_openai_client_for_lmstudio():
    mock_embeddings = MagicMock(return_value="lmstudio-embeddings")
    fake_module = _module("langchain_openai", OpenAIEmbeddings=mock_embeddings)
    config = AgentConfig(
        _env_file=None,
        embedding_provider="lmstudio",
        embedding_model="text-embedding-nomic-embed-text-v1.5",
        lmstudio_base_url="http://192.168.1.50:1234/v1",
    )

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        embedder = build_embeddings(config)

    assert embedder == "lmstudio-embeddings"
    mock_embeddings.assert_called_once_with(
        model="text-embedding-nomic-embed-text-v1.5",
        base_url="http://192.168.1.50:1234/v1",
        api_key=SecretStr("lm-studio"),
        check_embedding_ctx_length=False,
    )


def test_build_embeddings_falls_back_to_the_configured_provider_for_an_unknown_id():
    """POST /v1/embeddings names a model but no provider.

    Without the fallback a locally served id is unresolvable and the endpoint
    answers 500. The registered-alias test above is the guard that this stayed a
    fallback rather than becoming an override.
    """
    mock_embeddings = MagicMock(return_value="lmstudio-embeddings")
    fake_module = _module("langchain_openai", OpenAIEmbeddings=mock_embeddings)
    config = AgentConfig(
        _env_file=None,
        embedding_provider="lmstudio",
        embedding_model="text-embedding-nomic-embed-text-v1.5",
    )

    with patch.dict(sys.modules, {"langchain_openai": fake_module}):
        embedder = build_embeddings(
            config, model_name="text-embedding-nomic-embed-text-v1.5"
        )

    assert embedder == "lmstudio-embeddings"


def test_the_lmstudio_embedding_switch_still_exists_in_the_installed_adapter():
    """``check_embedding_ctx_length=False`` is load-bearing, not tuning.

    Left on, the client tokenises locally and posts an array of token ids, which
    LM Studio rejects with 400 "'input' field must be a string or an array of
    strings". Pin the kwarg against the installed adapter so an upstream rename
    fails here rather than at the first live embed call.
    """
    from langchain_openai import OpenAIEmbeddings

    assert "check_embedding_ctx_length" in OpenAIEmbeddings.model_fields


def test_structured_output_still_defaults_to_json_schema():
    """LM Studio supports exactly one of the three structured-output methods.

    Measured against a live server: ``json_schema`` works, ``function_calling``
    returns 400 (it forces a named tool_choice LM Studio rejects), and
    ``json_mode`` returns 400 ("'response_format.type' must be 'json_schema' or
    'text'"). ``structured.py`` passes no ``method=`` and so inherits the
    adapter default; this is the guard for when that default moves.
    """
    from langchain_openai import ChatOpenAI

    method = inspect.signature(ChatOpenAI.with_structured_output).parameters["method"]
    assert method.default == "json_schema"
