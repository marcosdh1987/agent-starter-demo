"""Agent definitions and the isolated-context rule.

The single most common multi-agent bug is assuming a subagent inherits the
coordinator's conversation. It does not. A subagent starts with exactly what its
prompt contains, so "summarise the findings above" reaches an agent that has
never seen anything above and produces confident nonsense.

``validate_task_is_self_contained`` turns that from a debugging session into a
failing check: it flags the phrases that only make sense to a reader who has the
parent's history.

Spawning is not here. Producing the tuple of tasks is pure; running them is
LangGraph's job.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from agent_starter_demo.domain.orchestration.failure import SubagentFailure

# Phrases that silently assume inherited context.
_CONTEXT_LEAK_PATTERNS: Final[tuple[tuple[str, str], ...]] = (
    (
        r"\bas (?:mentioned|discussed|noted) (?:above|earlier|before)\b",
        "back-reference",
    ),
    (r"\b(?:the|those|these) (?:findings|results|files|documents) above\b", "deixis"),
    (r"\bcontinue (?:from|where) (?:there|you left off)\b", "continuation"),
    (
        r"\bthe (?:previous|prior|last) (?:agent|step|response)\b",
        "prior-turn reference",
    ),
    (r"\bsame as before\b", "back-reference"),
    (r"\brecall that\b", "memory assumption"),
)


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """A subagent's identity: what it is for, and what it may touch.

    ``allowed_tools`` is the scoping lever. An agent given every tool in the
    system will reach for the wrong one; see ``domain/tools/catalog.py``.
    """

    name: str
    description: str
    system_prompt: str
    allowed_tools: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """A definition without a description cannot be selected sensibly."""
        if not self.name.strip():
            raise ValueError("An agent definition needs a name.")
        if not self.description.strip():
            raise ValueError(
                f"Agent '{self.name}' needs a description; it is what the "
                "coordinator selects on."
            )

    def may_use(self, tool: str) -> bool:
        """Whether this agent is allowed the named tool.

        An empty ``allowed_tools`` means unrestricted, matching the convention
        that an unset allow-list is not an empty one.
        """
        return not self.allowed_tools or tool in self.allowed_tools


@dataclass(frozen=True, slots=True)
class SubagentTask:
    """One unit of delegated work.

    ``payload`` is the context the subagent will *not* otherwise have. It is a
    separate field from ``instruction`` on purpose: keeping data apart from the
    directive is what stops a long document from being read as instructions.
    """

    agent: str
    instruction: str
    payload: str = ""

    def __post_init__(self) -> None:
        """A task needs an agent and something to do."""
        if not self.agent.strip():
            raise ValueError("A task must name the agent that will run it.")
        if not self.instruction.strip():
            raise ValueError(f"Task for '{self.agent}' has no instruction.")


@dataclass(frozen=True, slots=True)
class SubagentResult:
    """What one subagent returned.

    ``output`` and ``failure`` are not mutually exclusive: a subagent that timed
    out halfway can return both what it found and why it stopped. Forcing a
    choice between them is what turns a partial result into a total loss.
    """

    task: SubagentTask
    output: str = ""
    failure: SubagentFailure | None = None

    @property
    def succeeded(self) -> bool:
        """True when the subagent finished without propagating a failure."""
        return self.failure is None

    @property
    def has_partial_output(self) -> bool:
        """True when a failed subagent still returned something usable."""
        return self.failure is not None and bool(self.output)


def validate_task_is_self_contained(task: SubagentTask) -> tuple[str, ...]:
    """Return the context leaks found in a task's instruction.

    An empty tuple means the instruction stands on its own. Anything else names
    a phrase that assumes history the subagent will not have.
    """
    text = task.instruction.lower()
    found: list[str] = []
    for pattern, label in _CONTEXT_LEAK_PATTERNS:
        match = re.search(pattern, text)
        if match:
            found.append(f"{label}: '{match.group(0)}'")
    return tuple(found)


def build_isolated_prompt(task: SubagentTask) -> str:
    """Render the full prompt a subagent receives.

    The payload is fenced and labelled so the subagent can tell the data it was
    given from the instruction it was given.
    """
    if not task.payload:
        return task.instruction
    return (
        f"{task.instruction}\n\n"
        "<context>\n"
        "Everything you need is below. You have no other history.\n"
        f"{task.payload}\n"
        "</context>"
    )


def plan_parallel_batch(tasks: tuple[SubagentTask, ...]) -> tuple[SubagentTask, ...]:
    """Validate a fan-out before it is spawned.

    Two independent tasks for the same agent are fine. Two *identical* tasks are
    a duplicated unit of work paid for twice, so they are rejected.

    Raises:
        ValueError: if the batch is empty or contains a duplicate task.
    """
    if not tasks:
        raise ValueError("A parallel batch needs at least one task.")

    seen: set[tuple[str, str, str]] = set()
    for task in tasks:
        key = (task.agent, task.instruction, task.payload)
        if key in seen:
            raise ValueError(
                f"Duplicate task for agent '{task.agent}' in the same batch."
            )
        seen.add(key)
    return tasks


__all__ = [
    "AgentDefinition",
    "SubagentResult",
    "SubagentTask",
    "build_isolated_prompt",
    "plan_parallel_batch",
    "validate_task_is_self_contained",
]
