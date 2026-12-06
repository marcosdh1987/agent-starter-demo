"""Unit tests for AgentConfig."""

import pytest

from langchain_agent.config import AgentConfig


@pytest.fixture(autouse=True)
def clear_sensitive_env(monkeypatch):
    """Ensure config tests run with a deterministic baseline environment."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.delenv("MODEL_CORE", raising=False)
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("LMSTUDIO_BASE_URL", raising=False)
    monkeypatch.delenv("LMSTUDIO_API_KEY", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("LANGFUSE_ENABLED", raising=False)
    monkeypatch.delenv("LANFUSE_ENABLED", raising=False)
    monkeypatch.delenv("LANGFUSE_PROMPT_ENABLE", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)


def test_defaults():
    """Config instantiates with sensible defaults."""
    cfg = AgentConfig(_env_file=None)
    assert cfg.openai_model == "gpt-4o-mini"
    assert cfg.active_model_provider == "openai"
    assert cfg.active_model_name == "gpt-4o-mini"
    assert cfg.active_embedding_provider == "openai"
    assert cfg.active_embedding_model == "text-embedding-3-small"
    assert cfg.temperature == 0.7
    assert cfg.max_iterations == 3
    assert cfg.api_port == 8008
    assert cfg.langfuse_enabled is False
    assert cfg.langfuse_prompts_enabled is False


def test_langfuse_enabled_when_keys_set(monkeypatch):
    """langfuse_enabled is True only when both keys are set."""
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    cfg = AgentConfig(_env_file=None)
    assert cfg.langfuse_enabled is True


def test_langfuse_disabled_when_only_one_key_set(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    cfg = AgentConfig(_env_file=None)
    assert cfg.langfuse_enabled is False


def test_langfuse_disabled_when_flag_false_even_if_keys_set(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    cfg = AgentConfig(_env_file=None)
    assert cfg.langfuse_enabled is False


def test_lanfuse_typo_alias_is_supported(monkeypatch):
    monkeypatch.setenv("LANFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    cfg = AgentConfig(_env_file=None)
    assert cfg.langfuse_enabled is True


def test_env_override(monkeypatch):
    """Environment variables override config defaults."""
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o")
    monkeypatch.setenv("TEMPERATURE", "0.0")
    monkeypatch.setenv("MAX_ITERATIONS", "5")
    cfg = AgentConfig(_env_file=None)
    assert cfg.openai_model == "gpt-4o"
    assert cfg.temperature == 0.0
    assert cfg.max_iterations == 5


def test_unified_model_env_override(monkeypatch):
    """Unified provider settings resolve the active runtime model."""
    monkeypatch.setenv("MODEL_PROVIDER", "ollama")
    monkeypatch.setenv("MODEL_NAME", "llama3.1")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "google")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-004")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://192.168.0.10:11434")

    cfg = AgentConfig(_env_file=None)

    assert cfg.active_model_provider == "ollama"
    assert cfg.active_model_name == "llama3.1"
    assert cfg.active_embedding_provider == "google"
    assert cfg.active_embedding_model == "text-embedding-004"
    assert cfg.ollama_base_url == "http://192.168.0.10:11434"


def test_model_core_alias_is_supported(monkeypatch):
    """MODEL_CORE remains usable as a compatibility alias for OpenAI model selection."""
    monkeypatch.setenv("MODEL_CORE", "gpt-4o")
    cfg = AgentConfig(_env_file=None)
    assert cfg.openai_model == "gpt-4o"
    assert cfg.active_model_name == "gpt-4o"


def test_invalid_provider_raises_validation_error(monkeypatch):
    """Unsupported providers fail fast during config parsing."""
    monkeypatch.setenv("MODEL_PROVIDER", "cohere")

    with pytest.raises(ValueError, match="Unsupported provider"):
        AgentConfig(_env_file=None)


def test_anthropic_is_a_supported_chat_provider(monkeypatch):
    """Direct Claude access is a first-class provider, not only Bedrock."""
    monkeypatch.setenv("MODEL_PROVIDER", "anthropic")
    cfg = AgentConfig(_env_file=None)

    assert cfg.active_model_provider == "anthropic"
    assert cfg.active_model_name == "claude-opus-5"


def test_anthropic_is_rejected_as_an_embedding_provider(monkeypatch):
    """Anthropic ships no embeddings API, so the two provider sets differ.

    Without the split this passes validation and then raises KeyError from
    DEFAULT_EMBEDDING_MODELS at first use.
    """
    monkeypatch.setenv("EMBEDDING_PROVIDER", "anthropic")

    with pytest.raises(ValueError, match="Unsupported provider"):
        AgentConfig(_env_file=None)


@pytest.mark.parametrize(
    "key",
    [
        "openai_api_key",
        "google_api_key",
        "langfuse_secret_key",
        "langfuse_public_key",
    ],
)
def test_sensitive_fields_default_empty(monkeypatch, key):
    """Sensitive fields default to empty string (not None)."""
    cfg = AgentConfig(_env_file=None)
    assert getattr(cfg, key) == ""


def test_blank_optional_settings_are_treated_as_unset(monkeypatch):
    """`.env` files carry `MAX_TOKENS=` to document a setting without choosing one.

    Parsing that empty string as an integer used to crash at import time, which
    turned a documentation habit into a broken project right after `make init`.
    """
    monkeypatch.setenv("MAX_TOKENS", "")
    monkeypatch.setenv("MAX_RETRIES", "   ")

    cfg = AgentConfig(_env_file=None)

    assert cfg.max_tokens is None
    assert cfg.max_retries is None


def test_populated_optional_settings_still_parse(monkeypatch):
    monkeypatch.setenv("MAX_TOKENS", "512")
    monkeypatch.setenv("MAX_RETRIES", "5")

    cfg = AgentConfig(_env_file=None)

    assert cfg.max_tokens == 512
    assert cfg.max_retries == 5


def test_the_safety_valve_ceilings_are_configurable(monkeypatch):
    monkeypatch.setenv("MAX_TOOL_CALLS", "7")
    monkeypatch.setenv("MAX_WALL_CLOCK_SECONDS", "12.5")

    cfg = AgentConfig(_env_file=None)

    assert cfg.max_tool_calls == 7
    assert cfg.max_wall_clock_seconds == 12.5


def test_the_safety_valve_defaults_are_generous(monkeypatch):
    """The valve bounds a runaway run; it must not bite a healthy one."""
    cfg = AgentConfig(_env_file=None)

    assert cfg.max_tool_calls == 50
    assert cfg.max_wall_clock_seconds == 300.0


def test_the_env_example_file_parses_into_a_config(monkeypatch):
    """`make init` copies this file; a setting it cannot parse breaks day one."""
    from pathlib import Path

    example = Path(__file__).resolve().parents[1] / ".env.example"
    for line in example.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        monkeypatch.setenv(key, value)

    AgentConfig(_env_file=None)  # must not raise


def test_the_service_identity_defaults_are_usable_without_configuration(monkeypatch):
    """A freshly cloned template must serve a valid manifest with no .env."""
    cfg = AgentConfig(_env_file=None)

    assert cfg.agent_slug == "langchain-agent"
    assert cfg.agent_version == "0.1.0"
    assert cfg.agent_description
    assert cfg.agent_metadata == {}
    assert cfg.peer_agents == {}


def test_the_service_identity_is_set_per_deployment(monkeypatch):
    """One image, N deployments: the identity comes from the environment."""
    monkeypatch.setenv("AGENT_SLUG", "trello-agent")
    monkeypatch.setenv("AGENT_VERSION", "1.2.0")
    monkeypatch.setenv("AGENT_DESCRIPTION", "Trello operations.")

    cfg = AgentConfig(_env_file=None)

    assert cfg.agent_slug == "trello-agent"
    assert cfg.agent_version == "1.2.0"
    assert cfg.agent_description == "Trello operations."


def test_the_display_name_and_the_service_slug_are_separate_fields(monkeypatch):
    """AGENT_NAME feeds Langfuse traces; AGENT_SLUG is what a program addresses."""
    monkeypatch.setenv("AGENT_NAME", "Trello Agent")
    monkeypatch.setenv("AGENT_SLUG", "trello-agent")

    cfg = AgentConfig(_env_file=None)

    assert cfg.agent_name == "Trello Agent"
    assert cfg.agent_slug == "trello-agent"


def test_metadata_and_peers_parse_from_json(monkeypatch):
    monkeypatch.setenv("AGENT_METADATA_JSON", '{"team": "platform"}')
    monkeypatch.setenv(
        "PEER_AGENTS_JSON", '{"trello-agent": "http://trello-agent:8008"}'
    )

    cfg = AgentConfig(_env_file=None)

    assert cfg.agent_metadata == {"team": "platform"}
    assert cfg.peer_agents == {"trello-agent": "http://trello-agent:8008"}


def test_a_json_array_is_rejected_where_an_object_is_required(monkeypatch):
    """A list of peers would parse and then fail obscurely at lookup time."""
    monkeypatch.setenv("PEER_AGENTS_JSON", '["trello-agent"]')

    cfg = AgentConfig(_env_file=None)

    with pytest.raises(ValueError, match="PEER_AGENTS_JSON"):
        _ = cfg.peer_agents


def test_lmstudio_is_a_supported_chat_provider(monkeypatch):
    """LM Studio's OpenAI-compatible server is a first-class runtime provider."""
    monkeypatch.setenv("MODEL_PROVIDER", "lmstudio")
    monkeypatch.setenv("MODEL_NAME", "qwen/qwen3.6-35b-a3b")
    cfg = AgentConfig(_env_file=None)

    assert cfg.active_model_provider == "lmstudio"
    assert cfg.active_model_name == "qwen/qwen3.6-35b-a3b"


def test_lmstudio_is_a_supported_embedding_provider(monkeypatch):
    """LM Studio serves embedding models too, so it joins both provider sets."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "lmstudio")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-nomic-embed-text-v1.5")
    cfg = AgentConfig(_env_file=None)

    assert cfg.active_embedding_provider == "lmstudio"
    assert cfg.active_embedding_model == "text-embedding-nomic-embed-text-v1.5"


def test_lmstudio_without_a_model_name_fails_at_config_parse(monkeypatch):
    """LM Studio ships no default model, and the gap must be named as such.

    Its served ids belong to whoever runs the server, so no default this
    template could ship would resolve elsewhere. Sending a placeholder returns
    "No models loaded", which reads like an outage rather than like an
    incomplete config -- hence a parse-time error naming the fix.
    """
    monkeypatch.setenv("MODEL_PROVIDER", "lmstudio")

    with pytest.raises(ValueError, match="ships no default model") as excinfo:
        AgentConfig(_env_file=None)

    message = str(excinfo.value)
    assert "MODEL_NAME" in message
    assert "$LMSTUDIO_BASE_URL/models" in message


def test_lmstudio_embeddings_without_a_model_name_fails_at_config_parse(monkeypatch):
    """The embeddings side has the same gap, and reports it the same way."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "lmstudio")

    with pytest.raises(ValueError, match="ships no default model") as excinfo:
        AgentConfig(_env_file=None)

    assert "EMBEDDING_MODEL" in str(excinfo.value)


def test_the_lmstudio_base_url_defaults_to_the_openai_compatible_path():
    """The default matches what scripts/toolbelt_doctor.py already probes."""
    cfg = AgentConfig(_env_file=None)

    assert cfg.lmstudio_base_url == "http://localhost:1234/v1"


def test_a_bare_lmstudio_host_gains_the_openai_compatible_prefix(monkeypatch):
    """LM Studio's server panel shows the bare host; the client needs /v1.

    Without the suffix the OpenAI client posts to /chat/completions and gets a
    404 whose message says nothing about the missing segment.
    """
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "http://192.168.0.223:1234")
    cfg = AgentConfig(_env_file=None)

    assert cfg.lmstudio_base_url == "http://192.168.0.223:1234/v1"


def test_an_lmstudio_url_that_already_has_a_path_is_left_alone(monkeypatch):
    """LM Studio also serves /api/v0, and a proxy can mount /v1 anywhere."""
    monkeypatch.setenv("LMSTUDIO_BASE_URL", "http://host:1234/api/v0")
    assert AgentConfig(_env_file=None).lmstudio_base_url == "http://host:1234/api/v0"

    monkeypatch.setenv("LMSTUDIO_BASE_URL", "http://host:1234/v1/")
    assert AgentConfig(_env_file=None).lmstudio_base_url == "http://host:1234/v1"


def test_a_blank_lmstudio_api_key_falls_back_to_the_local_placeholder(monkeypatch):
    """Blank is the honest value for a server that checks nothing.

    It is also the one value the OpenAI client refuses to start with: an empty
    key raises OpenAIError at construction, before any request is made.
    """
    monkeypatch.setenv("LMSTUDIO_API_KEY", "")

    assert AgentConfig(_env_file=None).lmstudio_api_key == "lm-studio"


# ---------------------------------------------------------------------------
# Local Agent Inspector settings
# ---------------------------------------------------------------------------


@pytest.fixture
def no_inspector_env(monkeypatch):
    for name in (
        "INSPECTOR_ENABLED",
        "INSPECTOR_DIR",
        "INSPECTOR_CAPTURE",
        "INSPECTOR_MAX_RUNS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_the_inspector_is_off_by_default(no_inspector_env):
    """Recording is opt-in: an agent that does not ask for it writes nothing."""
    cfg = AgentConfig(_env_file=None)

    assert cfg.inspector_enabled is False
    assert cfg.inspector_dir == ".inspector"
    assert cfg.inspector_capture == "preview"
    assert cfg.inspector_max_runs == 200


def test_the_inspector_settings_are_read_from_the_environment(
    no_inspector_env, monkeypatch
):
    monkeypatch.setenv("INSPECTOR_ENABLED", "true")
    monkeypatch.setenv("INSPECTOR_DIR", "/tmp/runs")
    monkeypatch.setenv("INSPECTOR_CAPTURE", "full")
    monkeypatch.setenv("INSPECTOR_MAX_RUNS", "7")

    cfg = AgentConfig(_env_file=None)

    assert cfg.inspector_enabled is True
    assert cfg.inspector_dir == "/tmp/runs"
    assert cfg.inspector_capture == "full"
    assert cfg.inspector_max_runs == 7


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("NONE", "none"), (" Preview ", "preview"), ("Full", "full")],
)
def test_the_capture_level_is_case_insensitive(no_inspector_env, raw, expected):
    assert AgentConfig(_env_file=None, inspector_capture=raw).inspector_capture == (
        expected
    )


def test_an_unknown_capture_level_fails_at_parse_time(no_inspector_env):
    """Refused when the config loads, not on the first recorded run."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="INSPECTOR_CAPTURE"):
        AgentConfig(_env_file=None, inspector_capture="verbose")


@pytest.mark.parametrize("bad", [0, -1])
def test_the_run_limit_must_keep_at_least_one_run(no_inspector_env, bad):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AgentConfig(_env_file=None, inspector_max_runs=bad)
