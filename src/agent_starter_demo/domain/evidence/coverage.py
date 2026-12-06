"""Coverage annotations: saying which parts of a report are thin.

When one research subagent times out, the coordinator has two options. It can
present the surviving findings as a complete report -- which is a lie of omission
the reader cannot detect -- or it can say which sections are fully covered and
which are partial, and why. The second is the only honest option, and it costs a
label per section.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Coverage(str, Enum):
    """How completely one section was researched."""

    FULL = "FULL COVERAGE"
    PARTIAL = "PARTIAL COVERAGE"
    NONE = "NO COVERAGE"


@dataclass(frozen=True, slots=True)
class SectionCoverage:
    """One report section and the state of its evidence."""

    section: str
    coverage: Coverage
    gap_reason: str = ""

    def __post_init__(self) -> None:
        """Anything short of full coverage has to say what is missing."""
        if self.coverage is not Coverage.FULL and not self.gap_reason:
            raise ValueError(
                f"Section '{self.section}' is {self.coverage.value} and must state why."
            )
        if self.coverage is Coverage.FULL and self.gap_reason:
            raise ValueError(
                f"Section '{self.section}' is fully covered; it has no gap."
            )

    def heading(self) -> str:
        """Render the section heading with its coverage label."""
        return f"{self.section} ({self.coverage.value})"


def aggregate_coverage(sections: tuple[SectionCoverage, ...]) -> Coverage:
    """Summarise a whole report from its sections.

    The result is the weakest link, not an average: a report is only fully
    covered when every section is.

    Raises:
        ValueError: if there are no sections to aggregate.
    """
    if not sections:
        raise ValueError("Cannot aggregate coverage over zero sections.")

    levels = {section.coverage for section in sections}
    if levels == {Coverage.FULL}:
        return Coverage.FULL
    if levels == {Coverage.NONE}:
        return Coverage.NONE
    return Coverage.PARTIAL


def gaps(sections: tuple[SectionCoverage, ...]) -> tuple[str, ...]:
    """Return one line per incomplete section, for the report's caveats."""
    return tuple(
        f"{section.section}: {section.gap_reason}"
        for section in sections
        if section.coverage is not Coverage.FULL
    )


__all__ = ["Coverage", "SectionCoverage", "aggregate_coverage", "gaps"]
