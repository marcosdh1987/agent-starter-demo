"""Prompt loader with Langfuse integration and local fallback.

Usage
-----
::

    from agent_starter_demo.config import AgentConfig
    from agent_starter_demo.infrastructure.prompts.loader import PromptLoader

    config = AgentConfig()
    loader = PromptLoader(config)

    system_prompt = loader.get_prompt("agent-system", fallback=SYSTEM_PROMPT)
    reflection_prompt = loader.get_prompt(
        "agent-reflection", fallback=REFLECTION_SYSTEM_PROMPT
    )

When Langfuse is properly configured (``LANGFUSE_SECRET_KEY`` and
``LANGFUSE_PUBLIC_KEY`` env vars are set), the loader will try to fetch the
named prompt from Langfuse first. If the fetch fails for any reason (network
error, prompt not found, invalid credentials), it silently falls back to the
locally-defined default so the agent keeps working in production.
"""

import logging
from typing import Any

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.prompts.defaults import (
    REFLECTION_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)

logger = logging.getLogger(__name__)


def _langfuse_class() -> Any:
    """Return the Langfuse client class, importing the SDK on first use.

    The import used to sit at module top, so every agent paid for the SDK and
    the OpenTelemetry and numpy imports behind it — about 40% of the time to
    import the package — whether or not Langfuse was enabled. It is now loaded
    only when prompt management is on.

    A ``Langfuse`` attribute set on this module wins, which is what keeps
    ``patch("...prompts.loader.Langfuse")`` working in tests.
    """
    if "Langfuse" in globals():
        return globals()["Langfuse"]
    try:
        from langfuse import Langfuse as client_class
    except ImportError:  # pragma: no cover
        return None
    return client_class


def __getattr__(name: str) -> Any:
    """Keep ``loader.Langfuse`` readable (and patchable) without importing it."""
    if name == "Langfuse":
        return _langfuse_class()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class PromptLoader:
    """Loads prompts from Langfuse with automatic local fallback.

    Parameters
    ----------
    config:
        The ``AgentConfig`` instance that controls whether Langfuse is enabled
        and provides the credentials.
    """

    def __init__(self, config: AgentConfig) -> None:
        self._config = config
        # Any, not Langfuse: the package is optional and its client type is not
        # importable when it is absent.
        self._client: Any = None
        self._try_init_langfuse()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_prompt(self, name: str, fallback: str) -> str:
        """Return a compiled prompt string.

        Tries Langfuse first; returns *fallback* on any error.

        Parameters
        ----------
        name:
            The Langfuse prompt name / slug.
        fallback:
            The local prompt string to return when Langfuse is unavailable
            or the prompt cannot be found.
        """
        if self._client is not None:
            try:
                prompt = self._client.get_prompt(name)
                compiled = prompt.compile()
                logger.debug("Loaded prompt '%s' from Langfuse.", name)
                return compiled
            except Exception as exc:
                logger.warning(
                    "Could not load prompt '%s' from Langfuse (%s). "
                    "Falling back to local default.",
                    name,
                    exc,
                )
        return fallback

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def get_system_prompt(self) -> str:
        """Return the agent system prompt."""
        return self.get_prompt("agent-system", SYSTEM_PROMPT)

    def get_reflection_prompt(self) -> str:
        """Return the reflection/critique system prompt."""
        return self.get_prompt("agent-reflection", REFLECTION_SYSTEM_PROMPT)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _try_init_langfuse(self) -> None:
        if not self._config.langfuse_prompts_enabled:
            logger.debug(
                "Langfuse prompt management disabled. Using local prompt defaults."
            )
            return
        client_class = _langfuse_class()
        if client_class is None:
            logger.warning("langfuse package not installed. Using local defaults.")
            return
        try:
            self._client = client_class(
                secret_key=self._config.langfuse_secret_key,
                public_key=self._config.langfuse_public_key,
                host=self._config.langfuse_host,
            )
            logger.info(
                "Langfuse client initialised (host=%s).", self._config.langfuse_host
            )
        except Exception as exc:
            logger.warning(
                "Failed to initialise Langfuse client: %s. Using local defaults.", exc
            )
