"""Graph state definition.

All nodes in the LangGraph graph read from and write to :class:`AgentState`.

Design notes
------------
- ``messages`` uses :func:`langgraph.graph.add_messages` as its reducer so
  that every node can append messages without overwriting the full history.
- ``iteration`` tracks how many times the agent has called the LLM.  The
  graph uses this to enforce ``max_iterations`` and prevent infinite loops.
- ``reflection_notes`` is written by the reflection node and read by the
  routing function that follows it.
"""

from typing import Annotated

from langgraph.graph import add_messages
from typing_extensions import TypedDict


class AgentState(TypedDict):
    """Shared mutable state passed between all graph nodes.

    Attributes
    ----------
    messages:
        Full conversation history.  The ``add_messages`` reducer appends
        new messages rather than replacing the list.
    iteration:
        Number of completed ``llm_call`` executions in the current run.
    max_iterations:
        Upper bound on iterations; set once at graph invocation time.
    reflection_notes:
        Set by the :func:`~agent_starter_demo.infrastructure.graph.nodes.reflect` node.
        Either ``"DONE"`` (answer is satisfactory) or ``"CONTINUE"``
        (the agent should revise its answer).
    stop_reason:
        The provider's own reason for stopping, normalised onto
        :class:`~agent_starter_demo.domain.orchestration.loop.StopReason`. This is
        what drives routing; the iteration counter is a circuit breaker only.
    escalated:
        True when the turn ended without a usable answer -- truncated or
        refused. A caller must not present such a run as a complete response.
    tool_call_count:
        Tool calls requested so far this run. One input to the safety valve,
        which escalates a run that keeps calling tools past the ceiling.
    run_started_at:
        ``time.monotonic()`` at the first ``llm_call`` of the run; the wall
        clock input to the safety valve. Written once, by ``llm_call``.
    resume_count:
        How many times a ``pause_turn`` has been handed back to the model. A
        provider stuck on ``pause_turn`` would otherwise loop until the graph's
        recursion limit, so this is the bound on that path.

    A note on defaults: ``TypedDict`` provides none, so every reader uses
    ``state.get(...)``. Seeding the non-message fields in the initial state is
    the caller's job; routing tolerates their absence so an older caller keeps
    working.
    """

    messages: Annotated[list, add_messages]
    iteration: int
    max_iterations: int
    reflection_notes: str
    stop_reason: str
    escalated: bool
    tool_call_count: int
    run_started_at: float
    resume_count: int
