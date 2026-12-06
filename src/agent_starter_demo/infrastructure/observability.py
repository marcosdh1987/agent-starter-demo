"""Observability helpers for Langfuse tracing.

Provides optional Langfuse callback wiring for LangChain/LangGraph runs.
If Langfuse is not configured or unavailable, all helpers degrade gracefully.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.config import AgentConfig

logger = logging.getLogger(__name__)

# Langfuse is optional, and it moved CallbackHandler between releases. Resolving
# each symbol inside a function keeps the fallback chain readable and gives the
# module-level name a single `Any` type instead of three incompatible ones.


def _load_callback_handler() -> Any:
    """Return the Langfuse LangChain callback handler class, or None."""
    try:
        from langfuse.callback import CallbackHandler
    except ImportError:  # pragma: no cover
        try:
            from langfuse.langchain import CallbackHandler
        except ImportError:  # pragma: no cover
            return None
    return CallbackHandler


def _load_client() -> Any:
    """Return the Langfuse client class, or None when not installed."""
    try:
        from langfuse import Langfuse
    except ImportError:  # pragma: no cover
        return None
    return Langfuse


# Resolved on first use, not at import: an agent with tracing off must not pay
# for the SDK (and the OpenTelemetry and numpy imports behind it) just because
# the composition root imports this module. The names stay module-level so a
# test can still patch either one, including to ``None`` for "not installed".
_UNRESOLVED: Any = object()
_LangfuseCallbackHandler: Any = _UNRESOLVED
_LangfuseClient: Any = _UNRESOLVED


def _resolve(name: str, loader: Any) -> Any:
    """Return a lazily loaded module-level symbol, loading it the first time."""
    value = globals()[name]
    if value is _UNRESOLVED:
        value = loader()
        globals()[name] = value
    return value


_LANGFUSE_CLIENTS: dict[str, Any] = {}


def build_langfuse_callbacks(config: AgentConfig) -> list[Any]:
    """Build Langfuse callback handlers for LangChain/LangGraph.

    Returns an empty list when Langfuse is not enabled or cannot be
    initialised.
    """
    if not config.langfuse_enabled:
        return []

    handler_class = _resolve("_LangfuseCallbackHandler", _load_callback_handler)
    client_class = _resolve("_LangfuseClient", _load_client)
    if handler_class is None:
        logger.warning("Langfuse callback handler is unavailable; tracing disabled.")
        return []

    os.environ["LANGFUSE_SECRET_KEY"] = config.langfuse_secret_key
    os.environ["LANGFUSE_PUBLIC_KEY"] = config.langfuse_public_key
    os.environ["LANGFUSE_HOST"] = config.langfuse_host

    init_variants = [
        {
            "secret_key": config.langfuse_secret_key,
            "public_key": config.langfuse_public_key,
            "host": config.langfuse_host,
        },
        {
            "public_key": config.langfuse_public_key,
        },
        {},
    ]

    if client_class is not None:
        try:
            client_key = f"{config.langfuse_host}|{config.langfuse_public_key}"
            if client_key not in _LANGFUSE_CLIENTS:
                _LANGFUSE_CLIENTS[client_key] = client_class(
                    public_key=config.langfuse_public_key,
                    secret_key=config.langfuse_secret_key,
                    host=config.langfuse_host,
                )
                logger.info(
                    "Langfuse client initialised for tracing (host=%s).",
                    config.langfuse_host,
                )
        except Exception as exc:
            logger.warning("Could not initialise Langfuse client: %s", exc)

    last_error: Exception | None = None
    for init_kwargs in init_variants:
        try:
            handler = handler_class(**init_kwargs)
            logger.info("Langfuse tracing enabled (host=%s).", config.langfuse_host)
            return [handler]
        except TypeError as exc:
            last_error = exc
            continue
        except Exception as exc:
            logger.warning("Could not initialise Langfuse callback handler: %s", exc)
            return []

    logger.warning(
        "Could not initialise Langfuse callback handler (unsupported signature): %s",
        last_error,
    )
    return []


def build_run_config(
    callbacks: Sequence[Any],
    *,
    agent_name: str,
    question: str,
    session_id: str,
) -> dict[str, Any]:
    """Build LangChain run config metadata for tracing.

    Parameters
    ----------
    callbacks:
        Callback handlers for the run.
    agent_name:
        Human-readable agent identifier.
    question:
        Current user question.
    session_id:
        Stable run/session identifier for grouping traces.
    """
    return {
        "callbacks": list(callbacks),
        "run_name": "langchain-agent-run",
        "tags": ["langchain-agent", "langgraph"],
        "metadata": {
            "agent_name": agent_name,
            "session_id": session_id,
            "langfuse_session_id": session_id,
            "question_preview": question[:120],
        },
        "configurable": {
            "thread_id": session_id,
        },
    }


class LangfuseTracer:
    """:class:`~agent_starter_demo.application.ports.Tracer` backed by Langfuse.

    Thin adapter over the two functions above so the application layer depends
    on a protocol instead of on module-level functions it would have to patch.
    """

    def __init__(self, config: AgentConfig) -> None:
        self._config = config
        self._callbacks: list[Any] | None = None

    def build_callbacks(self) -> list[Any]:
        """Build the callbacks once and reuse them for the tracer's lifetime."""
        if self._callbacks is None:
            self._callbacks = build_langfuse_callbacks(self._config)
        return list(self._callbacks)

    def build_run_config(
        self, *, agent_name: str, question: str, session_id: str
    ) -> dict[str, Any] | None:
        """Return a run config, or None when there is nothing to trace."""
        callbacks = self.build_callbacks()
        if not callbacks:
            return None
        return build_run_config(
            callbacks,
            agent_name=agent_name,
            question=question,
            session_id=session_id,
        )


class NullTracer:
    """A :class:`Tracer` that does nothing. Useful in tests and offline runs.

    The arguments are part of the protocol, not of this implementation, hence
    the ``noqa`` — silently dropping them is the whole point.
    """

    def build_callbacks(self) -> list[Any]:
        return []

    def build_run_config(
        self,
        *,
        agent_name: str,  # noqa: ARG002
        question: str,  # noqa: ARG002
        session_id: str,  # noqa: ARG002
    ) -> dict[str, Any] | None:
        return None
