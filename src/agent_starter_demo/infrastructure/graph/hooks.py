"""The enforcement half of the precondition pattern.

``domain/policy/preconditions.py`` decides; this executes. The decision is a pure
function that any test can call, and this node is what makes the decision
binding: on a denial the wrapped tool is **never invoked**, and the model gets a
`ToolMessage` explaining why instead of a result.

That distinction is the one that matters, and it is observable. A prompt saying
"verify the customer first" produces a tool call that usually does not happen.
A precondition produces a tool call that cannot happen — which is why the test
for this module asserts on the tool mock never being called, not on the text of
the refusal.

Normalisation rides the same seam. A ``PostToolUse``-style rewrite (unifying date
formats across tools, say) is a decision the policy returns and this node
applies before the arguments reach the tool.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from langchain_core.messages import ToolMessage

from agent_starter_demo.domain.policy.preconditions import HookOutcome
from agent_starter_demo.domain.tools.errors import ResultStatus, ToolResultEnvelope

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent_starter_demo.domain.policy.preconditions import (
        HookDecision,
        PolicyEngine,
    )

FactExtractor = Callable[[dict[str, Any]], Sequence[str]]


def _no_facts(_state: dict[str, Any]) -> Sequence[str]:
    """Default fact extractor: nothing has been established."""
    return ()


def envelope_facts(state: dict[str, Any]) -> Sequence[str]:
    """Derive established facts from the successful tool results in the state.

    The reference :data:`FactExtractor`: every ``ToolMessage`` whose content
    parses as an ``OK`` envelope establishes the fact ``"<tool_name>:succeeded"``.
    A precondition can then say ``requires_fact="get_customer:succeeded"`` and
    it starts holding the moment that tool returns data — no bespoke tracking
    code, because the envelope contract already carries the signal.

    Empty results deliberately do not establish the fact: a lookup that matched
    nothing has not verified anything.
    """
    facts: list[str] = []
    seen: set[str] = set()
    for message in state.get("messages", []):
        if not isinstance(message, ToolMessage) or not message.name:
            continue
        content = message.content
        if not isinstance(content, str):
            continue
        try:
            envelope = ToolResultEnvelope.model_validate_json(content)
        except ValueError:
            continue  # Not an envelope; establishes nothing.
        if envelope.status is not ResultStatus.OK:
            continue
        fact = f"{message.name}:succeeded"
        if fact not in seen:
            seen.add(fact)
            facts.append(fact)
    return tuple(facts)


class GuardedToolNode:
    """Wraps a LangGraph ``ToolNode`` with policy enforcement.

    Parameters
    ----------
    tool_node:
        The node that would run the tools. Anything callable on state works,
        which keeps this testable without LangGraph.
    policy:
        The pure decision engine from ``domain/policy/preconditions.py``.
    facts_from_state:
        Extracts the established-fact names from graph state. Defaults to
        "nothing established", which makes every precondition bite until a
        caller wires in real fact tracking.
    """

    def __init__(
        self,
        tool_node: Any,
        *,
        policy: PolicyEngine,
        facts_from_state: FactExtractor | None = None,
    ) -> None:
        self._tool_node = tool_node
        self._policy = policy
        self._facts_from_state = facts_from_state or _no_facts

    def __call__(self, state: dict[str, Any]) -> dict[str, Any]:
        """Judge every pending tool call, then run only what survives."""
        messages = state.get("messages", [])
        if not messages:
            return self._tool_node(state)

        last = messages[-1]
        tool_calls = list(getattr(last, "tool_calls", []) or [])
        if not tool_calls:
            return self._tool_node(state)

        facts = self._facts_from_state(state)
        refusals: list[ToolMessage] = []
        allowed: list[dict[str, Any]] = []

        for call in tool_calls:
            decision = self._policy.decide(call["name"], call.get("args", {}), facts)

            if decision.outcome is HookOutcome.DENY:
                logger.info("Blocked tool call '%s': %s", call["name"], decision.reason)
                refusals.append(self._refusal_message(call, decision))
                continue

            if decision.outcome is HookOutcome.NORMALIZE:
                assert decision.arguments is not None  # narrowed by the outcome
                allowed.append({**call, "args": dict(decision.arguments)})
                continue

            allowed.append(call)

        if not allowed:
            # Nothing survived, so the tool node is never reached at all.
            return {"messages": refusals}

        # Hand the node a copy carrying only the surviving calls. Mutating the
        # original would corrupt the transcript the checkpointer already holds.
        surviving = last.model_copy(update={"tool_calls": allowed})
        result = self._tool_node({**state, "messages": [*messages[:-1], surviving]})
        if refusals:
            result = {**result, "messages": [*refusals, *result.get("messages", [])]}
        return result

    @staticmethod
    def _refusal_message(call: dict[str, Any], decision: HookDecision) -> ToolMessage:
        """Render a denial as a structured tool result the model can act on.

        The category comes from the decision — a policy verdict is ``BUSINESS``,
        a malformed argument is ``VALIDATION`` — and a denial that names an
        escalation target carries it, both in the message (so the model reads
        the handoff) and in ``detail`` (so a client can act without parsing
        prose).
        """
        reason = decision.reason
        detail: dict[str, Any] = {"blocked_by": "precondition"}
        if decision.escalate_to:
            detail["escalate_to"] = decision.escalate_to
            reason = f"{reason} Escalate to '{decision.escalate_to}' instead."
        envelope = ToolResultEnvelope.failed(
            reason,
            category=decision.category,
            attempted=call["name"],
            detail=detail,
        )
        return ToolMessage(
            content=envelope.model_dump_json(),
            tool_call_id=call.get("id", ""),
            name=call["name"],
            status="error",
        )


__all__ = ["FactExtractor", "GuardedToolNode", "envelope_facts"]
