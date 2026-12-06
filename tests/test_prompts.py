"""Unit tests for the PromptLoader."""

from unittest.mock import MagicMock, patch

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.prompts.defaults import (
    REFLECTION_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)
from agent_starter_demo.infrastructure.prompts.loader import PromptLoader


@pytest.fixture
def config_no_langfuse():
    return AgentConfig(langfuse_secret_key="", langfuse_public_key="")


@pytest.fixture
def config_with_langfuse():
    return AgentConfig(
        langfuse_enabled_flag=True,
        langfuse_prompt_enable=True,
        langfuse_secret_key="sk-test",
        langfuse_public_key="pk-test",
    )


class TestPromptLoaderWithoutLangfuse:
    def test_get_system_prompt_returns_default(self, config_no_langfuse):
        loader = PromptLoader(config_no_langfuse)
        assert loader.get_system_prompt() == SYSTEM_PROMPT

    def test_get_reflection_prompt_returns_default(self, config_no_langfuse):
        loader = PromptLoader(config_no_langfuse)
        assert loader.get_reflection_prompt() == REFLECTION_SYSTEM_PROMPT

    def test_get_prompt_returns_fallback(self, config_no_langfuse):
        loader = PromptLoader(config_no_langfuse)
        fallback = "my fallback"
        assert loader.get_prompt("some-prompt", fallback) == fallback


class TestPromptLoaderWithLangfuse:
    def test_get_prompt_uses_langfuse_when_available(self, config_with_langfuse):
        with patch(
            "agent_starter_demo.infrastructure.prompts.loader.Langfuse"
        ) as MockLangfuse:
            mock_client = MagicMock()
            MockLangfuse.return_value = mock_client

            mock_prompt = MagicMock()
            mock_prompt.compile.return_value = "langfuse-prompt-text"
            mock_client.get_prompt.return_value = mock_prompt

            loader = PromptLoader(config_with_langfuse)
            result = loader.get_prompt("my-prompt", fallback="fallback")

        assert result == "langfuse-prompt-text"

    def test_get_prompt_falls_back_on_langfuse_error(self, config_with_langfuse):
        with patch(
            "agent_starter_demo.infrastructure.prompts.loader.Langfuse"
        ) as MockLangfuse:
            mock_client = MagicMock()
            MockLangfuse.return_value = mock_client
            mock_client.get_prompt.side_effect = KeyError("not found")

            loader = PromptLoader(config_with_langfuse)
            result = loader.get_prompt("missing-prompt", fallback="my-fallback")

        assert result == "my-fallback"

    def test_init_falls_back_when_langfuse_init_fails(self, config_with_langfuse):
        with patch(
            "agent_starter_demo.infrastructure.prompts.loader.Langfuse",
            side_effect=Exception("conn refused"),
        ):
            loader = PromptLoader(config_with_langfuse)
            # Should not raise; _client remains None
            assert loader._client is None
