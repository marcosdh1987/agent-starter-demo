"""Agent configuration using Pydantic Settings.

All settings can be overridden via environment variables or a .env file.
"""

import json
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SUPPORTED_CHAT_PROVIDERS = frozenset(
    {"anthropic", "bedrock", "google", "lmstudio", "ollama", "openai"}
)

# Anthropic ships no embeddings API, so the two provider sets are not the same.
# Validating both fields against a single set would let EMBEDDING_PROVIDER=anthropic
# pass validation and then raise KeyError from DEFAULT_EMBEDDING_MODELS below.
SUPPORTED_EMBEDDING_PROVIDERS = frozenset(
    {"bedrock", "google", "lmstudio", "ollama", "openai"}
)

# Kept as the historical public name for the chat provider set.
SUPPORTED_MODEL_PROVIDERS = SUPPORTED_CHAT_PROVIDERS

DEFAULT_CHAT_MODELS = {
    "anthropic": "claude-opus-5",
    "bedrock": "claude-3-5-sonnet",
    "google": "gemini-2.5-flash",
    "ollama": "llama3.1",
    "openai": "gpt-4o-mini",
}

DEFAULT_EMBEDDING_MODELS = {
    "bedrock": "amazon-titan-embed-text-v2:0",
    "google": "text-embedding-004",
    "ollama": "nomic-embed-text",
    "openai": "text-embedding-3-small",
}

# LM Studio is absent from both maps on purpose. Its served ids are whatever the
# operator loaded -- `qwen/qwen3.6-35b-a3b`, `openai/gpt-oss-20b` -- so no id this
# template could ship would resolve anywhere but the machine it was written on.
# Sending a placeholder gets back "No models loaded", which reads like the server
# is down rather than like the config is incomplete, so the missing entry becomes
# a named error instead of a KeyError.
MODEL_DISCOVERY_HINTS = {
    "lmstudio": "curl $LMSTUDIO_BASE_URL/models",
}

# LM Studio authenticates nothing, but the OpenAI client raises
# OpenAIError("The api_key client option must be set") at construction time --
# before any request -- when the key is empty. This is the placeholder LM Studio's
# own documentation uses.
_LMSTUDIO_PLACEHOLDER_API_KEY = "lm-studio"


def _default_model(defaults: dict[str, str], provider: str, variable: str) -> str:
    """Return the shipped default model for a provider, or explain its absence."""
    try:
        return defaults[provider]
    except KeyError:
        hint = MODEL_DISCOVERY_HINTS.get(provider, "the provider's model listing")
        raise ValueError(
            f"Provider '{provider}' ships no default model: the served model ids "
            f"are chosen by whoever runs the server. Set {variable} to an id that "
            f"server actually serves -- list them with `{hint}`."
        ) from None


def _parse_json_object(raw: str, variable: str) -> dict[str, object]:
    """Parse an environment variable holding a JSON object.

    An empty value means "not configured" rather than an error, matching how
    ``.env`` files document a setting without choosing a value.
    """
    stripped = raw.strip()
    if not stripped:
        return {}

    parsed = json.loads(stripped)
    if not isinstance(parsed, dict):
        raise ValueError(f"{variable} must decode to a JSON object")
    return parsed


def _normalize_provider(value: str, supported: frozenset[str]) -> str:
    """Lowercase and validate a provider name against a supported set."""
    normalized = value.strip().lower()
    if normalized not in supported:
        expected = ", ".join(sorted(supported))
        raise ValueError(f"Unsupported provider '{value}'. Expected one of: {expected}")
    return normalized


class AgentConfig(BaseSettings):
    """Central configuration for the LangChain agent.

    Settings are loaded from the environment or from a .env file in the
    working directory. Every field has a sensible default so the agent can
    start without a fully populated .env.

    LLM settings
    ------------
    model_provider   : Active LLM provider (anthropic, openai, ollama, lmstudio,
                       bedrock, google).
    model_name       : Active LLM model alias or provider-native identifier.
    openai_api_key   : OpenAI API key (required for OpenAI calls).
    anthropic_api_key: Anthropic API key (direct Claude access, not via Bedrock).
    openai_model     : Legacy OpenAI model identifier for backward compatibility.
    temperature      : Sampling temperature (0 = deterministic). Ignored for
                       models whose spec sets ``supports_sampling_params=False``
                       -- the current Claude generation rejects it outright.
    max_tokens       : Maximum output tokens; provider default when unset.
    max_retries      : Provider-level retry count; provider default when unset.

    Embeddings
    ----------
    embedding_provider : Active embeddings provider.
    embedding_model    : Active embeddings model alias or provider-native id.
    ollama_base_url    : Base URL for local or remote Ollama server.
    lmstudio_base_url  : Base URL of LM Studio's OpenAI-compatible server. Drives
                         both chat and embeddings when the provider is lmstudio.
    lmstudio_api_key   : Placeholder key sent to LM Studio, which ignores it.

    Agent behaviour
    ---------------
    max_iterations   : Circuit breaker on a reflection loop. The default graph
                       is a tool loop with no critic, so it has no effect
                       there; it bounds the loop once a `reflect` node is
                       wired. Termination is driven by the provider's
                       stop_reason either way.
    max_tool_calls   : Safety-valve ceiling on tool calls *requested* per run —
                       a call a policy refuses still counts, because a
                       refuse-and-retry spiral is exactly what the ceiling is
                       there to stop. A run that reaches it escalates.
    max_wall_clock_seconds : Safety-valve ceiling on a run's wall-clock time.
    checkpointer     : Conversation persistence backend (none, memory, sqlite).
                       Without one, thread_id groups traces but keeps no history.
    checkpointer_path : Database file used by CHECKPOINTER=sqlite.
    agent_name       : Human-readable name shown in API responses.

    Service identity
    ----------------
    agent_slug        : Machine-readable service id used as the manifest name.
                        ``agent_name`` is what a human reads; this is what a
                        program addresses. They are separate fields because
                        ``agent_name`` feeds Langfuse trace names.
    agent_version     : Version advertised on /capabilities and /health.
    agent_description : One-line description advertised on /capabilities.
    agent_metadata_json : JSON object of free-form metadata for the manifest.
    peer_agents_json  : JSON object mapping peer agent names to base URLs,
                        consumed by the agent-to-agent HTTP client.

    Langfuse (optional)
    -------------------
    langfuse_secret_key : Langfuse secret key.
    langfuse_public_key : Langfuse public key.
    langfuse_host       : Langfuse server URL.

    API
    ---
    api_host : Bind host for the FastAPI server.
    api_port : Bind port for the FastAPI server.

    MCP tools (optional)
    --------------------
    mcp_tools_enabled_flag : Enable async MCP tool loading at startup.
    mcp_server_config_json : JSON mapping consumed by MultiServerMCPClient.
    mcp_fail_fast          : Fail startup on MCP loading errors.
    mcp_tool_allowlist_raw : Comma-separated tool names to keep from MCP
                             servers. Server boundaries are invisible to the
                             model -- every server's tools arrive as one flat
                             list -- so this is the only place that list can be
                             kept to a size the model selects from reliably.
    mcp_load_timeout_seconds : Ceiling on MCP discovery, so an unreachable
                             server cannot hang startup indefinitely.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        populate_by_name=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # LLM
    # ------------------------------------------------------------------
    model_provider: str = Field(
        default="openai",
        validation_alias="MODEL_PROVIDER",
        description="Active chat model provider",
    )
    model_name: str = Field(
        default="",
        validation_alias="MODEL_NAME",
        description="Active chat model alias or provider model identifier",
    )
    openai_api_key: str = Field(default="", description="OpenAI API key")
    openai_model: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("OPENAI_MODEL", "MODEL_CORE"),
        description="Legacy OpenAI model name",
    )
    anthropic_api_key: str = Field(
        default="",
        validation_alias="ANTHROPIC_API_KEY",
        description="Anthropic API key (direct Claude access, not via Bedrock)",
    )
    google_api_key: str = Field(default="", description="Google API key")
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias="OLLAMA_BASE_URL",
        description="Base URL for Ollama-compatible inference server",
    )
    lmstudio_base_url: str = Field(
        default="http://localhost:1234/v1",
        validation_alias="LMSTUDIO_BASE_URL",
        description="Base URL of LM Studio's OpenAI-compatible server",
    )
    lmstudio_api_key: str = Field(
        default=_LMSTUDIO_PLACEHOLDER_API_KEY,
        validation_alias="LMSTUDIO_API_KEY",
        description=(
            "Key sent to LM Studio. The local server ignores it, but the OpenAI "
            "client refuses to construct without one; set a real value only when "
            "LM Studio sits behind an authenticating proxy."
        ),
    )
    aws_region: str = Field(
        default="us-east-1",
        validation_alias=AliasChoices("AWS_REGION", "BEDROCK_REGION"),
        description="AWS region used for Bedrock clients",
    )
    temperature: float = Field(default=0.7, description="LLM sampling temperature")
    max_tokens: int | None = Field(
        default=None,
        validation_alias="MAX_TOKENS",
        description="Maximum output tokens per response; provider default when unset",
    )
    max_retries: int | None = Field(
        default=None,
        validation_alias="MAX_RETRIES",
        description="Provider-level retry count; provider default when unset",
    )

    # ------------------------------------------------------------------
    # Embeddings
    # ------------------------------------------------------------------
    embedding_provider: str = Field(
        default="openai",
        validation_alias="EMBEDDING_PROVIDER",
        description="Active embeddings provider",
    )
    embedding_model: str = Field(
        default="",
        validation_alias="EMBEDDING_MODEL",
        description="Active embeddings model alias or provider model identifier",
    )

    # ------------------------------------------------------------------
    # Agent behaviour
    # ------------------------------------------------------------------
    max_iterations: int = Field(
        default=3,
        description=(
            "Reflection-loop circuit breaker, not the stop condition. Unused "
            "by the default tool loop, which has no critic"
        ),
    )
    max_tool_calls: int = Field(
        default=50,
        validation_alias="MAX_TOOL_CALLS",
        description="Safety-valve ceiling on tool calls requested per run",
    )
    max_wall_clock_seconds: float = Field(
        default=300.0,
        validation_alias="MAX_WALL_CLOCK_SECONDS",
        description="Safety-valve ceiling on wall-clock seconds per run",
    )
    checkpointer: str = Field(
        default="memory",
        validation_alias="CHECKPOINTER",
        description="Conversation persistence backend: none, memory, or sqlite",
    )
    checkpointer_path: str = Field(
        default="checkpoints.sqlite",
        validation_alias="CHECKPOINTER_PATH",
        description="Database file for CHECKPOINTER=sqlite; unused otherwise",
    )
    agent_name: str = Field(default="LangChain Agent", description="Agent display name")

    # ------------------------------------------------------------------
    # Service identity (the agent as a networked service)
    # ------------------------------------------------------------------
    # AGENT_NAME is what a human reads; AGENT_SLUG is what a program addresses.
    # Keeping them apart matters: agent_name feeds Langfuse trace names, so
    # redefining it as a slug would silently rename every historical trace.
    agent_slug: str = Field(
        default="langchain-agent",
        validation_alias="AGENT_SLUG",
        description="Machine-readable service identifier used in the manifest",
    )
    agent_version: str = Field(
        default="0.1.0",
        validation_alias="AGENT_VERSION",
        description="Service version advertised on /capabilities and /health",
    )
    agent_description: str = Field(
        default="LangChain/LangGraph agent.",
        validation_alias="AGENT_DESCRIPTION",
        description="One-line description advertised on /capabilities",
    )
    agent_metadata_json: str = Field(
        default="{}",
        validation_alias="AGENT_METADATA_JSON",
        description="JSON object of free-form service metadata for the manifest",
    )
    peer_agents_json: str = Field(
        default="{}",
        validation_alias="PEER_AGENTS_JSON",
        description="JSON object mapping peer agent names to their base URLs",
    )

    # ------------------------------------------------------------------
    # Langfuse (prompt management & observability) - all optional
    # ------------------------------------------------------------------
    langfuse_enabled_flag: bool = Field(
        default=False,
        validation_alias=AliasChoices("LANGFUSE_ENABLED", "LANFUSE_ENABLED"),
        description="Master switch to enable Langfuse integrations",
    )
    langfuse_prompt_enable: bool = Field(
        default=False,
        validation_alias="LANGFUSE_PROMPT_ENABLE",
        description="Enable prompt loading from Langfuse",
    )
    langfuse_secret_key: str = Field(default="", description="Langfuse secret key")
    langfuse_public_key: str = Field(default="", description="Langfuse public key")
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        description="Langfuse server URL",
    )

    # ------------------------------------------------------------------
    # Local Agent Inspector (optional, off by default)
    # ------------------------------------------------------------------
    # Records each run's execution events to a local, gitignored directory for
    # `make inspector`. Independent of Langfuse and LangSmith: nothing is sent
    # anywhere. Capture is redacted at every level; see
    # domain/execution/redaction.py.
    inspector_enabled: bool = Field(
        default=False,
        validation_alias="INSPECTOR_ENABLED",
        description="Record execution events for the local Agent Inspector",
    )
    inspector_dir: str = Field(
        default=".inspector",
        validation_alias="INSPECTOR_DIR",
        description="Directory of the local run store",
    )
    inspector_capture: str = Field(
        default="preview",
        validation_alias="INSPECTOR_CAPTURE",
        description="Payload capture: none, preview (redacted, truncated), or full",
    )
    inspector_max_runs: int = Field(
        default=200,
        ge=1,
        validation_alias="INSPECTOR_MAX_RUNS",
        description="Runs kept in the local store; older ones are deleted",
    )

    # ------------------------------------------------------------------
    # FastAPI server
    # ------------------------------------------------------------------
    # Binding to all interfaces is required for the container to be reachable
    # from outside it (Dockerfile.api / docker-compose). Restrict the exposure
    # at the network layer, not here.
    api_host: str = Field(default="0.0.0.0", description="API bind host")  # nosec B104
    api_port: int = Field(default=8008, description="API bind port")

    # ------------------------------------------------------------------
    # MCP tool loading (optional)
    # ------------------------------------------------------------------
    mcp_tools_enabled_flag: bool = Field(
        default=False,
        validation_alias="MCP_TOOLS_ENABLED",
        description="Enable MCP tool loading during startup",
    )
    mcp_server_config_json: str = Field(
        default="{}",
        validation_alias="MCP_SERVER_CONFIG_JSON",
        description="JSON mapping of MCP servers for MultiServerMCPClient",
    )
    mcp_fail_fast: bool = Field(
        default=False,
        validation_alias="MCP_FAIL_FAST",
        description="Fail startup when MCP tool loading errors occur",
    )
    mcp_tool_allowlist_raw: str = Field(
        default="",
        validation_alias="MCP_TOOL_ALLOWLIST",
        description="Comma-separated MCP tool names to keep; empty keeps all",
    )
    mcp_load_timeout_seconds: float = Field(
        default=30.0,
        validation_alias="MCP_LOAD_TIMEOUT_SECONDS",
        description="Ceiling on how long MCP tool discovery may take",
    )

    @field_validator("max_tokens", "max_retries", mode="before")
    @classmethod
    def empty_means_unset(cls, value: object) -> object:
        """Treat a blank environment variable as absent rather than as an error.

        ``.env`` files routinely carry ``MAX_TOKENS=`` to document a setting
        without choosing a value. Pydantic would try to parse that empty string
        as an integer and fail at import time, which turns a documentation habit
        into a crash.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("inspector_capture")
    @classmethod
    def validate_inspector_capture(cls, value: str) -> str:
        """Refuse an unknown capture level at parse time, not on the first run."""
        normalised = value.strip().lower()
        allowed = ("none", "preview", "full")
        if normalised not in allowed:
            raise ValueError(
                f"INSPECTOR_CAPTURE must be one of {', '.join(allowed)}; got {value!r}"
            )
        return normalised

    @field_validator("model_provider")
    @classmethod
    def validate_chat_provider(cls, value: str) -> str:
        """Ensure the chat provider stays within the supported registry."""
        return _normalize_provider(value, SUPPORTED_CHAT_PROVIDERS)

    @field_validator("embedding_provider")
    @classmethod
    def validate_embedding_provider(cls, value: str) -> str:
        """Ensure the embeddings provider stays within the supported registry.

        Narrower than the chat set: Anthropic exposes no embeddings API.
        """
        return _normalize_provider(value, SUPPORTED_EMBEDDING_PROVIDERS)

    @field_validator("lmstudio_base_url")
    @classmethod
    def ensure_the_openai_compatible_path(cls, value: str) -> str:
        """Append LM Studio's ``/v1`` prefix when the URL carries no path at all.

        LM Studio's server panel shows the bare ``http://host:1234``, and the
        OpenAI client appends only ``/chat/completions`` -- so a URL copied as
        shown 404s with nothing in the error naming the missing segment. A URL
        that already has a path is left alone: LM Studio also serves a native API
        under ``/api/v0``, and a reverse proxy can mount the OpenAI-compatible
        endpoint anywhere it likes.
        """
        trimmed = value.strip().rstrip("/")
        if not trimmed:
            return trimmed
        if urlparse(trimmed).path:
            return trimmed
        return f"{trimmed}/v1"

    @field_validator("lmstudio_api_key")
    @classmethod
    def blank_lmstudio_key_means_the_placeholder(cls, value: str) -> str:
        """A ``.env`` carrying ``LMSTUDIO_API_KEY=`` must stay usable.

        Blank is the honest thing to write for a server that checks nothing, and
        it is exactly the value the OpenAI client refuses to start with.
        """
        return value.strip() or _LMSTUDIO_PLACEHOLDER_API_KEY

    @model_validator(mode="after")
    def require_a_resolvable_active_model(self) -> "AgentConfig":
        """Resolve both active models now, so a gap fails at parse, not at call.

        Same reason the two provider sets above are split: a config that
        validates and then raises on first use reports the failure a long way
        from the setting that caused it.
        """
        _ = self.active_model_name
        _ = self.active_embedding_model
        return self

    @property
    def langfuse_enabled(self) -> bool:
        """True when Langfuse is enabled and both API keys are configured."""
        return self.langfuse_enabled_flag and bool(
            self.langfuse_secret_key and self.langfuse_public_key
        )

    @property
    def active_model_provider(self) -> str:
        """Return the normalized provider used for chat model instantiation."""
        return self.model_provider

    @property
    def active_model_name(self) -> str:
        """Return the resolved chat model name or alias."""
        if self.model_name:
            return self.model_name
        if self.model_provider == "openai":
            return self.openai_model
        return _default_model(DEFAULT_CHAT_MODELS, self.model_provider, "MODEL_NAME")

    @property
    def active_embedding_provider(self) -> str:
        """Return the normalized provider used for embedding instantiation."""
        return self.embedding_provider

    @property
    def active_embedding_model(self) -> str:
        """Return the resolved embeddings model name or alias."""
        if self.embedding_model:
            return self.embedding_model
        return _default_model(
            DEFAULT_EMBEDDING_MODELS, self.embedding_provider, "EMBEDDING_MODEL"
        )

    @property
    def langfuse_prompts_enabled(self) -> bool:
        """True when Langfuse prompt management is explicitly enabled."""
        return self.langfuse_enabled and self.langfuse_prompt_enable

    @property
    def mcp_tools_enabled(self) -> bool:
        """True when MCP tool loading is explicitly enabled."""
        return self.mcp_tools_enabled_flag

    @property
    def mcp_tool_allowlist(self) -> frozenset[str]:
        """Tool names to keep from MCP servers; empty means keep everything."""
        names = (name.strip() for name in self.mcp_tool_allowlist_raw.split(","))
        return frozenset(name for name in names if name)

    @property
    def mcp_server_config(self) -> dict[str, dict[str, object]]:
        """Parsed MCP server configuration mapping.

        Returns an empty dict when no config is provided.
        """
        raw = self.mcp_server_config_json.strip()
        if not raw:
            return {}

        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("MCP_SERVER_CONFIG_JSON must decode to a JSON object")
        return parsed

    @property
    def agent_metadata(self) -> dict[str, str]:
        """Free-form service metadata advertised on the manifest."""
        parsed = _parse_json_object(self.agent_metadata_json, "AGENT_METADATA_JSON")
        return {str(key): str(value) for key, value in parsed.items()}

    @property
    def peer_agents(self) -> dict[str, str]:
        """Peer agent name to base URL, for agent-to-agent HTTP calls."""
        parsed = _parse_json_object(self.peer_agents_json, "PEER_AGENTS_JSON")
        return {str(key): str(value) for key, value in parsed.items()}
