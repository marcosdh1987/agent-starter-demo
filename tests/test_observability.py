"""Unit tests for optional Langfuse tracing wiring.

The contract this module has to honour is *graceful degradation*: tracing is a
side concern, so every failure path must return an empty callback list rather
than propagate. Nothing exercised that before this file existed.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure import observability
from agent_starter_demo.infrastructure.observability import (
    build_langfuse_callbacks,
    build_run_config,
)


def _enabled_config() -> AgentConfig:
    # `langfuse_enabled` is a derived property (flag AND both keys present);
    # the settable field is `langfuse_enabled_flag`.
    return AgentConfig(
        _env_file=None,
        langfuse_enabled_flag=True,
        langfuse_secret_key="sk-test",
        langfuse_public_key="pk-test",
        langfuse_host="https://langfuse.example",
    )


class TestBuildLangfuseCallbacks:
    def test_returns_empty_when_disabled(self):
        config = AgentConfig(_env_file=None, langfuse_enabled_flag=False)

        assert build_langfuse_callbacks(config) == []

    def test_returns_empty_when_the_flag_is_on_but_keys_are_missing(self):
        config = AgentConfig(
            _env_file=None,
            langfuse_enabled_flag=True,
            langfuse_secret_key="",
            langfuse_public_key="",
        )

        assert build_langfuse_callbacks(config) == []

    def test_returns_empty_when_the_handler_class_is_unavailable(self):
        with patch.object(observability, "_LangfuseCallbackHandler", None):
            assert build_langfuse_callbacks(_enabled_config()) == []

    def test_returns_the_handler_when_construction_succeeds(self):
        handler = object()
        handler_cls = MagicMock(return_value=handler)

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", None),
        ):
            callbacks = build_langfuse_callbacks(_enabled_config())

        assert callbacks == [handler]
        handler_cls.assert_called_once_with(
            secret_key="sk-test",
            public_key="pk-test",
            host="https://langfuse.example",
        )

    def test_falls_back_to_a_narrower_signature_on_type_error(self):
        handler = object()
        handler_cls = MagicMock(side_effect=[TypeError("unexpected kwarg"), handler])

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", None),
        ):
            callbacks = build_langfuse_callbacks(_enabled_config())

        assert callbacks == [handler]
        assert handler_cls.call_count == 2
        assert handler_cls.call_args_list[1].kwargs == {"public_key": "pk-test"}

    def test_returns_empty_when_every_signature_variant_is_rejected(self):
        handler_cls = MagicMock(side_effect=TypeError("nope"))

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", None),
        ):
            assert build_langfuse_callbacks(_enabled_config()) == []

    def test_swallows_non_type_errors_from_the_handler(self):
        handler_cls = MagicMock(side_effect=RuntimeError("network down"))

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", None),
        ):
            assert build_langfuse_callbacks(_enabled_config()) == []

    def test_a_failing_client_does_not_prevent_callbacks(self):
        handler = object()
        handler_cls = MagicMock(return_value=handler)
        client_cls = MagicMock(side_effect=RuntimeError("bad credentials"))

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", client_cls),
            patch.dict(observability._LANGFUSE_CLIENTS, {}, clear=True),
        ):
            assert build_langfuse_callbacks(_enabled_config()) == [handler]

    def test_the_client_is_cached_per_host_and_public_key(self):
        handler_cls = MagicMock(return_value=object())
        client_cls = MagicMock(return_value=object())

        with (
            patch.object(observability, "_LangfuseCallbackHandler", handler_cls),
            patch.object(observability, "_LangfuseClient", client_cls),
            patch.dict(observability._LANGFUSE_CLIENTS, {}, clear=True),
        ):
            build_langfuse_callbacks(_enabled_config())
            build_langfuse_callbacks(_enabled_config())

        assert client_cls.call_count == 1

    def test_credentials_are_exported_to_the_environment(self, monkeypatch):
        for name in ("LANGFUSE_SECRET_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_HOST"):
            monkeypatch.delenv(name, raising=False)

        with (
            patch.object(observability, "_LangfuseCallbackHandler", MagicMock()),
            patch.object(observability, "_LangfuseClient", None),
        ):
            build_langfuse_callbacks(_enabled_config())

        import os

        assert os.environ["LANGFUSE_SECRET_KEY"] == "sk-test"
        assert os.environ["LANGFUSE_PUBLIC_KEY"] == "pk-test"
        assert os.environ["LANGFUSE_HOST"] == "https://langfuse.example"


class TestBuildRunConfig:
    def test_carries_callbacks_metadata_and_the_thread_id(self):
        callback = object()

        config = build_run_config(
            [callback],
            agent_name="test-agent",
            question="What is the Eiffel Tower?",
            session_id="session-123",
        )

        assert config["callbacks"] == [callback]
        assert config["run_name"] == "langchain-agent-run"
        assert config["tags"] == ["langchain-agent", "langgraph"]
        assert config["metadata"]["agent_name"] == "test-agent"
        assert config["metadata"]["session_id"] == "session-123"
        assert config["metadata"]["langfuse_session_id"] == "session-123"
        # thread_id is what makes LangGraph group the run into one trace.
        assert config["configurable"]["thread_id"] == "session-123"

    def test_the_question_preview_is_truncated(self):
        config = build_run_config(
            [],
            agent_name="a",
            question="x" * 500,
            session_id="s",
        )

        assert len(config["metadata"]["question_preview"]) == 120

    def test_the_callbacks_sequence_is_copied_not_aliased(self):
        callbacks: list[object] = []

        config = build_run_config(
            callbacks, agent_name="a", question="q", session_id="s"
        )
        callbacks.append(object())

        assert config["callbacks"] == []
