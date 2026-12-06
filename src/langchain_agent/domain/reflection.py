"""The reflection policy.

This is the agent's one genuine business rule: given what the critic said and
how many turns have been spent, should the agent answer or try again?

It used to be inlined in the LangGraph node functions, mixed with message
construction and framework routing constants, which made it impossible to test
or reason about on its own. Here it is a pure function of two primitives —
a verdict string and a pair of integers — with no LangGraph, no LLM, no config
object. That is what makes the domain layer worth having rather than a folder.
"""

from __future__ import annotations

from enum import Enum

DONE_MARKER = "DONE"
FEEDBACK_TEMPLATE = "Please improve your answer based on this feedback: {feedback}"


class ReflectionVerdict(str, Enum):
    """The critic's decision about the last answer."""

    DONE = "DONE"
    CONTINUE = "CONTINUE"
    EMPTY = "EMPTY"
    """The critic said nothing at all. Distinct from ``DONE``: it is not a
    judgement that the answer is good, only the absence of one."""


def parse_verdict(raw: str) -> ReflectionVerdict:
    """Classify the critic's raw reply.

    The critic is asked to answer ``DONE`` or ``CONTINUE: <reason>``, but it is
    an LLM, so anything that is not recognisably ``DONE`` is treated as a
    request to continue. Erring towards another turn is the safe direction: the
    iteration cap bounds the cost, whereas stopping early returns a bad answer.

    That reasoning covers a critic who said the wrong thing. It does not extend
    to one who said *nothing*, and the difference is not hypothetical: a
    reasoning model asked to critique returns empty content often enough to
    matter (measured with ``qwen/qwen3.6-35b-a3b`` on LM Studio --
    ``finish_reason: stop``, one completion token, no text). Another turn cannot
    act on silence, so an empty reply is its own verdict rather than a
    ``CONTINUE`` carrying no feedback.
    """
    stripped = raw.strip()
    if not stripped:
        return ReflectionVerdict.EMPTY
    return (
        ReflectionVerdict.DONE
        if stripped.upper().startswith(DONE_MARKER)
        else ReflectionVerdict.CONTINUE
    )


def build_feedback(raw: str) -> str:
    """Turn the critic's reply into an instruction for the next turn.

    Raises:
        ValueError: if the critique is empty. Formatting the template around
            nothing yields "Please improve your answer based on this feedback:"
            with the sentence unfinished -- an instruction the next turn cannot
            follow and will spend itself asking about. Callers hold a
            :class:`ReflectionVerdict`; only ``CONTINUE`` has feedback to build.
    """
    stripped = raw.strip()
    if not stripped:
        raise ValueError(
            "An empty critique is not feedback; there is nothing to act on."
        )
    return FEEDBACK_TEMPLATE.format(feedback=stripped)


def should_stop(
    verdict: ReflectionVerdict | str,
    *,
    iteration: int,
    max_iterations: int,
) -> bool:
    """Decide whether the reflection loop is finished.

    Stops when the critic is satisfied, when it produced no critique to act on,
    or when the iteration budget is spent. Accepts a bare string so callers
    holding a serialized state value do not have to convert first -- ``""`` is
    the state's *initial* value, meaning the critic has not run, and must not
    stop the loop the way ``EMPTY`` does.
    """
    if verdict == ReflectionVerdict.DONE or verdict == ReflectionVerdict.EMPTY:
        return True
    return iteration >= max_iterations


__all__ = [
    "DONE_MARKER",
    "FEEDBACK_TEMPLATE",
    "ReflectionVerdict",
    "build_feedback",
    "parse_verdict",
    "should_stop",
]
