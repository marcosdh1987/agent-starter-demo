"""Subagent failure, and what the coordinator is told about it.

Two anti-patterns bracket this module. Swallowing a subagent failure produces a
report with a silent hole in it. Aborting the whole run on one failure throws away
the four subagents that succeeded. The correct behaviour is between them: recover
locally where recovery is possible, and propagate what is left *with enough
context that the coordinator can act*.

"Search unavailable" is not enough context. What was attempted, what partial
results exist, and what alternatives remain are what let a coordinator re-route
instead of giving up.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent_starter_demo.domain.tools.errors import ErrorCategory, is_retryable_for


@dataclass(frozen=True, slots=True)
class SubagentFailure:
    """A failure a subagent could not resolve on its own."""

    agent: str
    category: ErrorCategory
    attempted: str
    message: str
    partial_results: tuple[str, ...] = field(default_factory=tuple)
    alternatives: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """A propagated failure has to say what was attempted."""
        if not self.attempted.strip():
            raise ValueError(
                f"Failure from '{self.agent}' must record what was attempted."
            )

    @property
    def is_retryable(self) -> bool:
        """Whether the category makes another attempt worthwhile."""
        return is_retryable_for(self.category)

    def render_for_coordinator(self) -> str:
        """Render the four things a coordinator needs to route around this."""
        lines = [
            f"Subagent '{self.agent}' failed.",
            f"  Failure type : {self.category.value}",
            f"  Attempted    : {self.attempted}",
            f"  Detail       : {self.message}",
        ]
        if self.partial_results:
            lines.append("  Partial results:")
            lines.extend(f"    - {item}" for item in self.partial_results)
        else:
            lines.append("  Partial results: none")
        if self.alternatives:
            lines.append("  Alternatives:")
            lines.extend(f"    - {item}" for item in self.alternatives)
        return "\n".join(lines)


def should_recover_locally(category: ErrorCategory) -> bool:
    """Whether the subagent should retry rather than escalate.

    Transient failures are the subagent's own problem: a timeout it retries
    itself never reaches the coordinator's context. Everything else propagates,
    because the coordinator is the only one that can re-route the work.
    """
    return is_retryable_for(category)


def partition_failures(
    failures: tuple[SubagentFailure, ...],
) -> tuple[tuple[SubagentFailure, ...], tuple[SubagentFailure, ...]]:
    """Split failures into (recover locally, propagate to the coordinator)."""
    local = tuple(f for f in failures if should_recover_locally(f.category))
    propagate = tuple(f for f in failures if not should_recover_locally(f.category))
    return local, propagate


__all__ = [
    "SubagentFailure",
    "partition_failures",
    "should_recover_locally",
]
