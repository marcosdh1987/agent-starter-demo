"""The case-facts block: values that must not be summarised away.

Progressive summarisation is lossy in a specific, predictable direction. Numbers,
dates, identifiers and percentages become "the customer's recent order" and "a
partial refund". The prose stays fluent and the transaction becomes unusable.

The fix is not a better summariser. It is to keep the transactional facts *out*
of the summarised history entirely, in a block that is re-rendered verbatim on
every turn. Summarise the conversation; never summarise the account number.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class CaseFacts:
    """An ordered, append-only record of established facts.

    Insertion order is preserved so the block reads as the case developed, and
    ``upsert`` is idempotent so re-establishing a fact with the same value does
    not churn the block or duplicate the entry.
    """

    entries: Mapping[str, str] = field(default_factory=dict)

    def upsert(self, key: str, value: str) -> CaseFacts:
        """Return a new block with ``key`` set to ``value``.

        Re-setting a key to the value it already holds returns ``self``, so
        callers can upsert freely without invalidating a cached rendering.

        Raises:
            ValueError: if the key is blank.
        """
        if not key.strip():
            raise ValueError("A fact needs a non-empty key.")
        if self.entries.get(key) == value:
            return self
        updated = dict(self.entries)
        updated[key] = value
        return replace(self, entries=updated)

    def get(self, key: str) -> str | None:
        """Return one fact, or ``None`` if it was never established."""
        return self.entries.get(key)

    @property
    def keys(self) -> tuple[str, ...]:
        """Established fact names, in the order they were established."""
        return tuple(self.entries)

    def render(self, *, title: str = "CASE FACTS") -> str:
        """Render the block for injection ahead of the summarised history."""
        if not self.entries:
            return f"{title}\n(none established)"
        lines = [title]
        width = max(len(key) for key in self.entries)
        lines.extend(
            f"  {key:<{width}} : {value}" for key, value in self.entries.items()
        )
        return "\n".join(lines)


def order_findings_first(
    findings: tuple[str, ...],
    context: tuple[str, ...],
    *,
    findings_heading: str = "KEY FINDINGS",
    context_heading: str = "SUPPORTING CONTEXT",
) -> str:
    """Put the conclusions where a long-context model will actually read them.

    Models process the beginning and end of a long input reliably and the middle
    less so. Burying the findings after the raw material puts them exactly where
    attention is thinnest, so this inverts the natural narrative order and adds
    explicit headings to mark the boundary.
    """
    sections: list[str] = []
    if findings:
        sections.append(findings_heading)
        sections.extend(f"  - {item}" for item in findings)
    if context:
        if sections:
            sections.append("")
        sections.append(context_heading)
        sections.extend(f"  - {item}" for item in context)
    return "\n".join(sections)


__all__ = ["CaseFacts", "order_findings_first"]
