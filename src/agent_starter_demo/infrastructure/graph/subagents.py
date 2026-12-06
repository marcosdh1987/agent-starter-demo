"""Running subagents, in parallel, with isolated context.

Two things make this an adapter rather than a loop.

**Context isolation is enforced here, not hoped for.** Each task is rendered
through ``build_isolated_prompt``, which fences the payload and states plainly
that the subagent has no other history. A subagent does not inherit the
coordinator's conversation, and pretending otherwise is the most common
multi-agent bug.

**Parallel means parallel.** ``run_parallel`` dispatches every task at once via a
thread pool rather than iterating. The results are identical either way, which is
what makes the mistake so easy to ship — the only visible difference is wall
clock, and only under load.

A subagent that raises does not take the batch down with it. The exception
becomes a :class:`SubagentFailure` on that task's result, so the coordinator sees
a gap it can report rather than losing the four siblings that succeeded.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.orchestration.agents import (
    SubagentResult,
    build_isolated_prompt,
)
from agent_starter_demo.domain.orchestration.failure import SubagentFailure
from agent_starter_demo.domain.tools.errors import ErrorCategory, categorise_exception

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.domain.orchestration.agents import SubagentTask

Invoker = Callable[[str], str]
"""Runs one isolated prompt and returns the subagent's text."""

MAX_WORKERS = 8


class ThreadedSubagentRunner:
    """Runs subagents concurrently through an injected invoker.

    The invoker is a plain ``str -> str`` callable, so this class is testable
    without a model and reusable with any of them. Binding it to a compiled
    graph, a chat model, or the Anthropic SDK is the caller's choice.
    """

    def __init__(self, invoke: Invoker, *, max_workers: int = MAX_WORKERS) -> None:
        if max_workers < 1:
            raise ValueError(f"max_workers must be at least 1, got {max_workers}.")
        self._invoke = invoke
        self._max_workers = max_workers

    def run(self, task: SubagentTask) -> SubagentResult:
        """Run one subagent, converting a raised exception into a failure."""
        prompt = build_isolated_prompt(task)
        try:
            output = self._invoke(prompt)
        except Exception as exc:
            logger.info("Subagent '%s' failed: %s", task.agent, exc)
            return SubagentResult(
                task=task,
                failure=SubagentFailure(
                    agent=task.agent,
                    category=_categorise(exc),
                    attempted=task.instruction,
                    message=f"{type(exc).__name__}: {exc}",
                ),
            )
        return SubagentResult(task=task, output=output)

    def run_parallel(self, tasks: Sequence[SubagentTask]) -> list[SubagentResult]:
        """Dispatch every task at once and return results in task order.

        Order is preserved so a caller can zip results back against the tasks
        that produced them; the *execution* is concurrent regardless.
        """
        batch = list(tasks)
        if not batch:
            return []
        if len(batch) == 1:
            return [self.run(batch[0])]

        workers = min(self._max_workers, len(batch))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(self.run, batch))


def _categorise(exc: BaseException) -> ErrorCategory:
    """Classify a subagent exception so the coordinator can decide about retry.

    Delegates to the shared domain mapper. The ``BUSINESS`` default is
    deliberate: an unknown subagent failure retried identically is the costlier
    mistake, so it is not marked retryable.
    """
    return categorise_exception(exc, default=ErrorCategory.BUSINESS)


def graph_invoker(graph: Any, *, max_iterations: int = 3) -> Invoker:
    """Adapt a compiled graph into an :data:`Invoker`.

    Each call starts from an empty transcript, which is the isolation the
    subagent contract promises.
    """
    from langchain_core.messages import AIMessage, HumanMessage

    def invoke(prompt: str) -> str:
        result = graph.invoke(
            {
                "messages": [HumanMessage(content=prompt)],
                "iteration": 0,
                "max_iterations": max_iterations,
                "reflection_notes": "",
            }
        )
        for message in reversed(result.get("messages", [])):
            if isinstance(message, AIMessage) and message.content:
                return str(message.content)
        return ""

    return invoke


__all__ = ["MAX_WORKERS", "Invoker", "ThreadedSubagentRunner", "graph_invoker"]
