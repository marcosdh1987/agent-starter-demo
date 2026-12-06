"""A :class:`PromptRepository` backed by the local defaults.

Exists so tests and offline runs can satisfy the port without patching the
Langfuse SDK, and so the port has more than one implementation — a port with a
single implementation is usually a sign it should not be a port.
"""

from __future__ import annotations

from agent_starter_demo.domain.prompts.defaults import (
    REFLECTION_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)


class StaticPromptRepository:
    """Serves prompt content from memory, never over the network."""

    def __init__(self, prompts: dict[str, str] | None = None) -> None:
        self._prompts = dict(prompts or {})

    def get_prompt(self, name: str, fallback: str) -> str:
        return self._prompts.get(name, fallback)

    def get_system_prompt(self) -> str:
        return self.get_prompt("agent-system", SYSTEM_PROMPT)

    def get_reflection_prompt(self) -> str:
        return self.get_prompt("agent-reflection", REFLECTION_SYSTEM_PROMPT)


__all__ = ["StaticPromptRepository"]
