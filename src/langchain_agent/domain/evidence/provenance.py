"""Claim-to-source mappings, and what to do when sources disagree.

Summarisation loses attribution first. Three subagents return sourced findings,
the coordinator condenses them, and the result is a fluent paragraph nobody can
check. Keeping the claim and its sources in one object survives that step.

The harder case is conflict. When two credible sources report different numbers,
the tempting move is to pick one — which silently discards the disagreement the
reader most needs to see. ``AttributedFact`` keeps every value with its source
and exposes ``has_conflict`` so a report can separate settled findings from
disputed ones.

Publication dates matter for the same reason: two figures that look
contradictory are often the same measure a year apart, and a report without
dates cannot tell the difference.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class Source(BaseModel):
    """Where a claim came from."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    url: str | None = None
    quote: str | None = None
    """The supporting text, verbatim. What makes the claim checkable."""

    published_on: date | None = None

    def cite(self) -> str:
        """Render a compact citation."""
        parts = [self.name]
        if self.published_on:
            parts.append(f"({self.published_on.isoformat()})")
        if self.url:
            parts.append(f"<{self.url}>")
        return " ".join(parts)


class Claim(BaseModel):
    """One assertion together with the sources that support it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    statement: str
    sources: tuple[Source, ...] = Field(default_factory=tuple)

    @property
    def supported(self) -> bool:
        """False when nothing backs the statement."""
        return bool(self.sources)

    def render(self) -> str:
        """Render the claim with its citations, or mark it unsupported."""
        if not self.sources:
            return f"{self.statement} [UNSUPPORTED]"
        citations = "; ".join(source.cite() for source in self.sources)
        return f"{self.statement} [{citations}]"


class AttributedValue(BaseModel):
    """One reported value for a measure, and who reported it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str
    source: Source


class AttributedFact(BaseModel):
    """A measure that one or more sources reported on.

    When reports disagree, every value is kept. Reconciling them is the
    coordinator's job -- and it needs to see the disagreement to do it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    measure: str
    values: tuple[AttributedValue, ...]

    @property
    def has_conflict(self) -> bool:
        """True when sources report different values for the same measure."""
        return len({entry.value for entry in self.values}) > 1

    @property
    def spans_multiple_dates(self) -> bool:
        """True when the reports carry more than one publication date.

        A conflict that spans dates is often a time series, not a contradiction.
        """
        dates = {
            entry.source.published_on
            for entry in self.values
            if entry.source.published_on is not None
        }
        return len(dates) > 1

    def render(self) -> str:
        """Render the fact, annotating a conflict rather than resolving it."""
        if not self.has_conflict:
            single = self.values[0]
            return f"{self.measure}: {single.value} [{single.source.cite()}]"

        lines = [f"{self.measure}: DISPUTED"]
        lines.extend(
            f"  - {entry.value} [{entry.source.cite()}]" for entry in self.values
        )
        if self.spans_multiple_dates:
            lines.append(
                "  note: reports carry different publication dates; this may be a "
                "change over time rather than a contradiction."
            )
        return "\n".join(lines)


def unsupported_claims(claims: tuple[Claim, ...]) -> tuple[Claim, ...]:
    """Return the claims nothing backs."""
    return tuple(claim for claim in claims if not claim.supported)


def disputed_facts(facts: tuple[AttributedFact, ...]) -> tuple[AttributedFact, ...]:
    """Return the facts whose sources disagree."""
    return tuple(fact for fact in facts if fact.has_conflict)


__all__ = [
    "AttributedFact",
    "AttributedValue",
    "Claim",
    "Source",
    "disputed_facts",
    "unsupported_claims",
]
