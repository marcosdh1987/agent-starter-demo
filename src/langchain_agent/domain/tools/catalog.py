"""Tool descriptions and toolset sizing.

A tool's description is not documentation — it is the mechanism the model uses to
choose. Two consequences follow, and both are measurable rather than stylistic:

- **Overlapping descriptions cause misrouting.** If two tools could plausibly
  answer the same request, the model picks between them on wording alone.
  ``find_confusable`` surfaces those pairs before the model does.
- **More tools means worse selection.** Selection reliability degrades as the
  toolset grows; a handful of relevant tools beats a large general-purpose set.
  ``assess_toolset_size`` puts a number on it so a scoped-toolset design can be
  asserted in a test rather than argued about.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Final

GOOD_TOOLSET_MAX: Final[int] = 5
"""At or below this, tool selection is reliable."""

DEGRADED_TOOLSET_MIN: Final[int] = 10
"""At or above this, selection reliability drops noticeably."""


class SelectionQuality(str, Enum):
    """How reliably a model can pick from a toolset of a given size."""

    GOOD = "good"
    STRAINED = "strained"
    DEGRADED = "degraded"


def assess_toolset_size(count: int) -> SelectionQuality:
    """Classify a toolset by size.

    Raises:
        ValueError: if ``count`` is negative.
    """
    if count < 0:
        raise ValueError(f"A toolset cannot have {count} tools.")
    if count <= GOOD_TOOLSET_MAX:
        return SelectionQuality.GOOD
    if count < DEGRADED_TOOLSET_MIN:
        return SelectionQuality.STRAINED
    return SelectionQuality.DEGRADED


@dataclass(frozen=True, slots=True)
class ToolDescriptor:
    """What the model is told about one tool.

    ``boundaries`` is the field most often left empty and most worth filling: it
    says when *not* to use the tool, which is what separates it from a
    near-neighbour.
    """

    name: str
    summary: str
    when_to_use: str
    boundaries: str = ""
    input_format: str = ""
    examples: tuple[str, ...] = field(default_factory=tuple)

    def render(self) -> str:
        """Render the description the model actually sees.

        Each section is terminated so the result reads as sentences rather than
        one run-on line — the model is reading this to choose, and a boundary
        that runs into the next clause is a boundary it can miss.
        """
        parts = [self.summary, f"Use this when: {self.when_to_use}"]
        if self.boundaries:
            parts.append(f"Do not use this for: {self.boundaries}")
        if self.input_format:
            parts.append(f"Input format: {self.input_format}")
        if self.examples:
            joined = "; ".join(self.examples)
            parts.append(f"Examples: {joined}")
        return " ".join(
            part if part.endswith((".", "!", "?")) else f"{part}." for part in parts
        )

    def vocabulary(self) -> frozenset[str]:
        """Lowercased words from the trigger text, for overlap comparison."""
        text = f"{self.summary} {self.when_to_use}".lower()
        words = (word.strip(".,;:()[]'\"") for word in text.split())
        return frozenset(word for word in words if len(word) > 3)


@dataclass(frozen=True, slots=True)
class ToolsetProfile:
    """A named agent's toolset, with its selection-quality assessment."""

    agent: str
    tools: tuple[ToolDescriptor, ...]

    @property
    def quality(self) -> SelectionQuality:
        """How reliable selection is at this toolset's size."""
        return assess_toolset_size(len(self.tools))


def find_confusable(
    tools: tuple[ToolDescriptor, ...],
    *,
    threshold: float = 0.5,
) -> tuple[tuple[str, str], ...]:
    """Return name pairs whose trigger vocabulary overlaps beyond ``threshold``.

    A crude Jaccard overlap is enough here: the point is to flag pairs a human
    should look at, not to decide anything automatically.

    Raises:
        ValueError: if ``threshold`` is outside ``(0, 1]``.
    """
    if not 0 < threshold <= 1:
        raise ValueError(f"threshold must be in (0, 1], got {threshold}.")

    pairs: list[tuple[str, str]] = []
    for index, first in enumerate(tools):
        for second in tools[index + 1 :]:
            left, right = first.vocabulary(), second.vocabulary()
            union = left | right
            if not union:
                continue
            if len(left & right) / len(union) >= threshold:
                pairs.append((first.name, second.name))
    return tuple(pairs)


__all__ = [
    "DEGRADED_TOOLSET_MIN",
    "GOOD_TOOLSET_MAX",
    "SelectionQuality",
    "ToolDescriptor",
    "ToolsetProfile",
    "assess_toolset_size",
    "find_confusable",
]
