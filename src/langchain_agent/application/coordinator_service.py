"""Hub-and-spoke coordination: delegate, aggregate, and be honest about gaps.

Three behaviours here are the ones the exam asks about, and all three are
checkable without a model:

- **Fan out in one turn.** Every task in a batch is handed to the runner in a
  single ``run_parallel`` call. Looping over ``run`` would produce identical
  results at several times the wall clock, which is why the test asserts on the
  call rather than the output.
- **Refuse tasks that assume inherited context.** A subagent starts with only
  what its prompt contains, so a task saying "summarise the findings above" is
  rejected before it is spawned rather than debugged afterwards.
- **Report coverage, not just results.** One subagent failing does not abort the
  run and does not silently vanish from the report — it becomes a PARTIAL
  section with a stated reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from langchain_agent.domain.evidence.coverage import (
    Coverage,
    SectionCoverage,
    aggregate_coverage,
    gaps,
)
from langchain_agent.domain.orchestration.agents import (
    plan_parallel_batch,
    validate_task_is_self_contained,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from langchain_agent.application.ports import SubagentRunner
    from langchain_agent.domain.orchestration.agents import (
        SubagentResult,
        SubagentTask,
    )


class ContextLeakError(ValueError):
    """Raised when a task assumes history its subagent will not have."""


@dataclass(frozen=True, slots=True)
class SynthesisReport:
    """What the coordinator produced, and how well supported it is."""

    results: tuple[SubagentResult, ...] = field(default_factory=tuple)
    sections: tuple[SectionCoverage, ...] = field(default_factory=tuple)

    @property
    def coverage(self) -> Coverage:
        """The report's overall coverage: the weakest section, not an average."""
        if not self.sections:
            return Coverage.NONE
        return aggregate_coverage(self.sections)

    def render(self) -> str:
        """Render the report with its coverage labels and caveats."""
        lines = [f"Overall: {self.coverage.value}", ""]
        for section, result in zip(self.sections, self.results, strict=True):
            lines.append(section.heading())
            lines.append(f"  {result.output or '(nothing returned)'}")
            if result.failure is not None:
                lines.append(f"  {result.failure.render_for_coordinator()}")
            lines.append("")
        caveats = gaps(self.sections)
        if caveats:
            lines.append("Gaps:")
            lines.extend(f"  - {caveat}" for caveat in caveats)
        return "\n".join(lines).rstrip()


class CoordinatorService:
    """Delegates a batch of work and synthesises what comes back."""

    def __init__(self, runner: SubagentRunner) -> None:
        self._runner = runner

    def delegate(self, tasks: Sequence[SubagentTask]) -> SynthesisReport:
        """Validate, fan out in one turn, and synthesise with coverage.

        Raises:
            ContextLeakError: if any task assumes inherited context.
            ValueError: if the batch is empty or contains duplicate work.
        """
        batch = plan_parallel_batch(tuple(tasks))
        self._reject_context_leaks(batch)

        results = self._runner.run_parallel(batch)
        sections = tuple(self._section_for(result) for result in results)
        return SynthesisReport(results=tuple(results), sections=sections)

    @staticmethod
    def _reject_context_leaks(tasks: tuple[SubagentTask, ...]) -> None:
        for task in tasks:
            leaks = validate_task_is_self_contained(task)
            if leaks:
                raise ContextLeakError(
                    f"Task for '{task.agent}' assumes context the subagent will "
                    f"not have: {'; '.join(leaks)}. Put it in the payload."
                )

    @staticmethod
    def _section_for(result: SubagentResult) -> SectionCoverage:
        """Classify one subagent's contribution to the report."""
        if result.succeeded:
            return SectionCoverage(section=result.task.agent, coverage=Coverage.FULL)
        # Narrowed by .succeeded above; the assert is for the type checker.
        assert result.failure is not None
        coverage = Coverage.PARTIAL if result.output else Coverage.NONE
        return SectionCoverage(
            section=result.task.agent,
            coverage=coverage,
            gap_reason=result.failure.message,
        )


__all__ = ["ContextLeakError", "CoordinatorService", "SynthesisReport"]
