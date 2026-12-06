"""The Anthropic ↔ LangChain vocabulary mapping, rendered as text.

The exam asks about `stop_reason`, `tool_choice: "any"`, MCP `isError`, and batch
`custom_id` by name. LangChain implements every one of those ideas and calls each
of them something else. A learner who has only ever seen the abstraction knows the
concept and fails the question.

This module keeps the mapping in one place, as data, so the notebooks render the
same table the docs do and neither can drift from the other.

``render_rosetta`` returns a string rather than printing: ``T20`` (flake8-print)
is enabled for ``src/``, and printing is the notebook's job anyway.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class RosettaEntry:
    """One concept, spelled two ways."""

    objective: str
    """The exam objective code, e.g. ``D1.1``."""

    concept: str
    anthropic_native: str
    langchain: str
    note: str = ""

    def __post_init__(self) -> None:
        """Every entry must be attributable to an objective."""
        if not self.objective.strip():
            raise ValueError(f"Rosetta entry '{self.concept}' has no objective code.")


ROSETTA: Final[tuple[RosettaEntry, ...]] = (
    RosettaEntry(
        objective="D1.1",
        concept="Loop termination signal",
        anthropic_native='stop_reason == "tool_use"',
        langchain="last_message.tool_calls != []",
        note="LangChain exposes the raw value in response_metadata.",
    ),
    RosettaEntry(
        objective="D1.1",
        concept="Turn finished",
        anthropic_native='stop_reason == "end_turn"',
        langchain='finish_reason == "stop"',
    ),
    RosettaEntry(
        objective="D1.2",
        concept="Spawn a subagent",
        anthropic_native="Task tool (allowedTools includes 'Task')",
        langchain="Send() to a subgraph node",
    ),
    RosettaEntry(
        objective="D1.6",
        concept="Intercept a tool result",
        anthropic_native="PostToolUse hook",
        langchain="A node wrapping ToolNode",
    ),
    RosettaEntry(
        objective="D1.9",
        concept="Resume a session",
        anthropic_native="--resume <session>",
        langchain="checkpointer + configurable.thread_id",
    ),
    RosettaEntry(
        objective="D1.9",
        concept="Fork a session",
        anthropic_native="fork_session",
        langchain="New thread_id seeded from a checkpoint",
    ),
    RosettaEntry(
        objective="D2.2",
        concept="Tool failure signal",
        anthropic_native="MCP isError + _meta.errorCategory",
        langchain='ToolMessage(status="error")',
        note="LangChain carries no category; the taxonomy is ours to add.",
    ),
    RosettaEntry(
        objective="D2.6",
        concept="Force a tool call",
        anthropic_native='tool_choice={"type": "any"}',
        langchain='bind_tools(tools, tool_choice="any")',
    ),
    RosettaEntry(
        objective="D2.6",
        concept="Force one named tool",
        anthropic_native='tool_choice={"type": "tool", "name": ...}',
        langchain="bind_tools(tools, tool_choice=<name>)",
    ),
    RosettaEntry(
        objective="D4.3",
        concept="Schema-conformant output",
        anthropic_native="tool_use with a strict JSON Schema",
        langchain="llm.with_structured_output(PydanticModel)",
    ),
    RosettaEntry(
        objective="D4.10",
        concept="Correlate batch results",
        anthropic_native="custom_id on each request",
        langchain="Positional order from .batch()",
        note="Order is not a safe key; batch results may arrive shuffled.",
    ),
    RosettaEntry(
        objective="D5.1",
        concept="Trim conversation context",
        anthropic_native="context editing / clear_tool_uses",
        langchain="trim_messages()",
    ),
    RosettaEntry(
        objective="D5.8",
        concept="Pause for a human",
        anthropic_native="Permission policy: always_ask",
        langchain="interrupt() + Command(resume=...)",
    ),
)


def entries_for(objective: str) -> tuple[RosettaEntry, ...]:
    """Return every mapping attached to one objective code."""
    return tuple(entry for entry in ROSETTA if entry.objective == objective)


def render_rosetta(entries: tuple[RosettaEntry, ...] = ROSETTA) -> str:
    """Render entries as an aligned two-column table.

    Returns an empty string for an empty selection, so a notebook cell that
    filters on an objective with no mappings prints nothing rather than a
    header with no rows.
    """
    if not entries:
        return ""

    left_header, right_header = "Anthropic-native", "LangChain / LangGraph"
    left_width = max(len(left_header), *(len(e.anthropic_native) for e in entries))
    right_width = max(len(right_header), *(len(e.langchain) for e in entries))
    concept_width = max(len("Concept"), *(len(e.concept) for e in entries))

    def row(concept: str, left: str, right: str) -> str:
        return (
            f"{concept:<{concept_width}}  {left:<{left_width}}  {right:<{right_width}}"
        ).rstrip()

    lines = [
        row("Concept", left_header, right_header),
        "-" * (concept_width + left_width + right_width + 4),
    ]
    for entry in entries:
        lines.append(row(entry.concept, entry.anthropic_native, entry.langchain))
        if entry.note:
            lines.append(f"{'':<{concept_width}}  note: {entry.note}")
    return "\n".join(lines)


__all__ = ["ROSETTA", "RosettaEntry", "entries_for", "render_rosetta"]
