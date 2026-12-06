"""The agentic loop's termination policy, driven by ``stop_reason``.

An agent loop ends because the model said it was finished, not because a counter
ran out. That distinction is the whole content of this module.

``domain/reflection.py`` implements the older policy: it stops when a critic
answers ``DONE`` *or* when ``iteration >= max_iterations``. The second clause is
the part worth replacing. An iteration cap cannot tell "the model is done" from
"the model was cut off mid-task", so a capped loop silently truncates work and
reports it as a finished answer. The real termination signal is the provider's
own ``stop_reason``, and every provider emits one — they just spell it
differently, which is what ``normalize_stop_reason`` is for.

A cap still has a job, but it is a circuit breaker, not control flow: see
``SafetyValve``. The difference is observable — a loop that ends on
``StopReason.END_TURN`` finished, a loop that trips the valve did not, and the
caller can tell which happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping


class StopReason(str, Enum):
    """Why the model stopped generating, in Anthropic's vocabulary.

    Other providers report the same underlying events under different names;
    ``normalize_stop_reason`` maps them onto these members.
    """

    TOOL_USE = "tool_use"
    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    STOP_SEQUENCE = "stop_sequence"
    PAUSE_TURN = "pause_turn"
    REFUSAL = "refusal"


class LoopAction(str, Enum):
    """What the loop should do next."""

    EXECUTE_TOOLS = "execute_tools"
    FINISH = "finish"
    RESUME = "resume"
    ESCALATE = "escalate"


ITERATION_CAP_ANTIPATTERN: Final[str] = (
    "Terminating an agentic loop on an iteration counter is an anti-pattern: it "
    "truncates work mid-task and hides the real termination signal. Drive the "
    "loop with stop_reason, and keep a wall-clock or tool-call SafetyValve as a "
    "circuit breaker -- never as control flow."
)

# The vocabulary mapping. Left column: what LangChain, OpenAI, and Anthropic each
# call the event. Right column: the single vocabulary the loop policy reasons in.
_STOP_REASON_ALIASES: Final[Mapping[str, StopReason]] = {
    # a tool call was requested
    "tool_calls": StopReason.TOOL_USE,
    "tool_use": StopReason.TOOL_USE,
    "function_call": StopReason.TOOL_USE,
    # the model finished its turn
    "stop": StopReason.END_TURN,
    "end_turn": StopReason.END_TURN,
    "complete": StopReason.END_TURN,
    # the output cap was hit mid-answer
    "length": StopReason.MAX_TOKENS,
    "max_tokens": StopReason.MAX_TOKENS,
    "model_context_window_exceeded": StopReason.MAX_TOKENS,
    # a caller-supplied stop sequence matched
    "stop_sequence": StopReason.STOP_SEQUENCE,
    # a long-running server tool paused the turn
    "pause_turn": StopReason.PAUSE_TURN,
    # the request was declined
    "content_filter": StopReason.REFUSAL,
    "refusal": StopReason.REFUSAL,
}

_ACTIONS: Final[Mapping[StopReason, LoopAction]] = {
    StopReason.TOOL_USE: LoopAction.EXECUTE_TOOLS,
    StopReason.END_TURN: LoopAction.FINISH,
    StopReason.STOP_SEQUENCE: LoopAction.FINISH,
    StopReason.PAUSE_TURN: LoopAction.RESUME,
    # Both of these end the turn without a usable answer, so neither may be
    # reported as success: a truncated response looks complete but is not, and a
    # refusal needs a human or a fallback model rather than a retry.
    StopReason.MAX_TOKENS: LoopAction.ESCALATE,
    StopReason.REFUSAL: LoopAction.ESCALATE,
}


def normalize_stop_reason(raw: str | None) -> StopReason:
    """Map any provider's stop-reason spelling onto :class:`StopReason`.

    An unknown or missing value is reported as ``END_TURN`` rather than raising.
    A loop that cannot classify why it stopped should stop, not spin: treating
    the unknown as "keep going" is how a runaway loop starts.
    """
    if not raw:
        return StopReason.END_TURN
    return _STOP_REASON_ALIASES.get(raw.strip().lower(), StopReason.END_TURN)


def next_action(stop_reason: StopReason) -> LoopAction:
    """Decide what the loop does next. Total over :class:`StopReason`."""
    return _ACTIONS[stop_reason]


MAX_RESUMES: Final[int] = 5
"""How many times a paused turn may be resumed before the run escalates.

``pause_turn`` means "unfinished but healthy", so the loop hands the turn back
to the model. A provider that reports it every time would otherwise loop until
the graph's recursion limit — thousands of model calls and then a crash. A
handful of resumes covers every legitimate case; past that, something is wrong.
"""


@dataclass(frozen=True, slots=True)
class SafetyValve:
    """A circuit breaker for an agentic loop -- not a termination condition.

    Use it to bound the blast radius of a loop that is misbehaving, and read
    ``tripped()`` as "something went wrong", never as "the work is finished".
    A run that ends here is incomplete by definition, and the caller should say
    so rather than presenting the partial result as an answer.
    """

    max_tool_calls: int = 50
    max_wall_clock_seconds: float = 300.0
    max_resumes: int = MAX_RESUMES

    def tripped(
        self,
        *,
        tool_calls: int,
        elapsed_seconds: float,
        resumes: int = 0,
    ) -> bool:
        """True when any bound has been reached."""
        return (
            tool_calls >= self.max_tool_calls
            or elapsed_seconds >= self.max_wall_clock_seconds
            or resumes >= self.max_resumes
        )


__all__ = [
    "ITERATION_CAP_ANTIPATTERN",
    "MAX_RESUMES",
    "LoopAction",
    "SafetyValve",
    "StopReason",
    "next_action",
    "normalize_stop_reason",
]
