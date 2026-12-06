"""Trimming tool output down to the fields that matter.

A customer-lookup endpoint returns forty fields; the agent needs five. The other
thirty-five are not neutral — they consume context proportional to their size
rather than their relevance, and they push the useful fields further from the
model's attention.

Trimming is a projection, not a summary: the kept fields keep their exact values.
The dropped count is reported rather than hidden, so a reader can tell the
difference between "the endpoint returned five fields" and "we discarded
thirty-five".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

TRUNCATION_MARKER = "... [truncated]"


@dataclass(frozen=True, slots=True)
class TrimmedResult:
    """A projected tool result, with the size of what was dropped."""

    kept: Mapping[str, Any]
    dropped_count: int
    missing: tuple[str, ...] = ()
    """Requested fields the payload did not contain."""

    def render(self) -> str:
        """Render the kept fields, noting what was dropped."""
        if not self.kept:
            body = "  (no requested fields present)"
        else:
            width = max(len(key) for key in self.kept)
            body = "\n".join(
                f"  {key:<{width}} : {value}" for key, value in self.kept.items()
            )
        suffix = f"\n  ({self.dropped_count} other field(s) omitted)"
        return body + (suffix if self.dropped_count else "")


def trim_tool_output(
    payload: Mapping[str, Any],
    keep: Sequence[str],
) -> TrimmedResult:
    """Project ``payload`` onto ``keep``, preserving the requested order.

    A requested field that is absent is reported in ``missing`` rather than
    silently skipped: the difference between "the customer has no email" and
    "we forgot to ask for the email" matters.

    Raises:
        ValueError: if ``keep`` is empty.
    """
    if not keep:
        raise ValueError("Trimming requires at least one field to keep.")

    kept = {name: payload[name] for name in keep if name in payload}
    missing = tuple(name for name in keep if name not in payload)
    return TrimmedResult(
        kept=kept,
        dropped_count=len(payload) - len(kept),
        missing=missing,
    )


def truncate_text(text: str, *, max_chars: int) -> str:
    """Cut ``text`` to ``max_chars``, marking that it was cut.

    An unmarked truncation reads as a complete but oddly terse result, which is
    worse than a visibly incomplete one.

    Raises:
        ValueError: if ``max_chars`` is not positive.
    """
    if max_chars < 1:
        raise ValueError(f"max_chars must be at least 1, got {max_chars}.")
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + TRUNCATION_MARKER


__all__ = ["TRUNCATION_MARKER", "TrimmedResult", "trim_tool_output", "truncate_text"]
