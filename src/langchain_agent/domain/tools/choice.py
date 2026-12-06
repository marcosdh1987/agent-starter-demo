"""``tool_choice``: whether the model *may*, *must*, or *must not* call a tool.

Four modes, and the one that matters most in practice is ``ANY``. With ``AUTO``
the model is free to answer in prose, which is exactly what breaks a pipeline
that expects structured output — the schema was never violated, it was never
used. ``ANY`` guarantees a tool call and therefore a parseable result;
``REQUIRED`` names which tool, which additionally pins execution order.

Anthropic and OpenAI serialize the same four modes differently, so the mapping
lives here as pure dict-building rather than in either adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class ToolChoiceMode(str, Enum):
    """How free the model is to decide about calling a tool."""

    AUTO = "auto"
    """The model decides. It may answer in prose instead of calling anything."""

    ANY = "any"
    """The model must call some tool. Use this to guarantee structured output."""

    REQUIRED = "required"
    """The model must call one named tool. Pins both shape and ordering."""

    NONE = "none"
    """The model may not call tools at all."""


@dataclass(frozen=True, slots=True)
class ToolChoice:
    """A provider-agnostic ``tool_choice`` setting."""

    mode: ToolChoiceMode
    tool_name: str | None = None

    def __post_init__(self) -> None:
        """Keep ``mode`` and ``tool_name`` consistent."""
        if self.mode is ToolChoiceMode.REQUIRED and not self.tool_name:
            raise ValueError("ToolChoiceMode.REQUIRED needs a tool_name.")
        if self.mode is not ToolChoiceMode.REQUIRED and self.tool_name:
            raise ValueError(
                f"tool_name is only meaningful with REQUIRED, not {self.mode.value}."
            )

    @classmethod
    def auto(cls) -> ToolChoice:
        """The model decides."""
        return cls(ToolChoiceMode.AUTO)

    @classmethod
    def any_tool(cls) -> ToolChoice:
        """The model must call some tool."""
        return cls(ToolChoiceMode.ANY)

    @classmethod
    def forced(cls, tool_name: str) -> ToolChoice:
        """The model must call this specific tool."""
        if not tool_name.strip():
            raise ValueError("A forced tool choice needs a non-empty tool name.")
        return cls(ToolChoiceMode.REQUIRED, tool_name)

    @classmethod
    def none(cls) -> ToolChoice:
        """The model may not call tools."""
        return cls(ToolChoiceMode.NONE)

    def to_anthropic(self) -> dict[str, Any]:
        """Serialize for the Anthropic Messages API."""
        if self.mode is ToolChoiceMode.REQUIRED:
            return {"type": "tool", "name": self.tool_name}
        return {"type": self.mode.value}

    def to_openai(self) -> str | dict[str, Any]:
        """Serialize for the OpenAI chat-completions API.

        OpenAI spells "must call something" as ``required`` and takes the bare
        string for the other two open modes -- so the wire words do not line up
        with Anthropic's even where the meaning does.
        """
        if self.mode is ToolChoiceMode.REQUIRED:
            return {"type": "function", "function": {"name": self.tool_name}}
        if self.mode is ToolChoiceMode.ANY:
            return "required"
        return str(self.mode.value)


__all__ = ["ToolChoice", "ToolChoiceMode"]
