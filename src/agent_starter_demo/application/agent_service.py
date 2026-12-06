"""The agent use case.

This module is the point of the whole layering exercise: it holds the logic for
running the agent and it imports no framework. It can be tested against a fake
:class:`~agent_starter_demo.application.ports.GraphRunner` with LangGraph absent
from the process entirely — see ``tests/test_agent_service.py``.

``langchain_core.messages`` is the one third-party import allowed here. Building
domain message value objects to avoid it would cost more code than it protects;
see ``agent_starter_demo/application/__init__.py``.
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator, Mapping

    from agent_starter_demo.application.ports import (
        ConversationStore,
        GraphRunner,
        Tracer,
    )

logger = logging.getLogger(__name__)

# Reflection feedback is injected into the transcript as a marked message; it is
# scaffolding for the model, never the answer the caller asked for.
_INTERNAL_MESSAGE_PREFIX = "[Self-"


class AgentRunResult(str):
    """The final answer, plus how the run ended.

    The graph records *why* a turn ended — ``escalated`` is True when the model
    was truncated at ``max_tokens`` or refused, and ``stop_reason`` carries the
    normalised reason. Returning only the text silently presented a truncated
    response as though it were complete, which is exactly what the escalation
    branch exists to prevent.

    A ``str`` subclass keeps every existing caller working unchanged
    (``print(agent.run(...))``, string comparisons, serialisation) while letting
    callers that care read the escalation signal off the same value.
    """

    __slots__ = ("escalated", "stop_reason")

    escalated: bool
    stop_reason: str

    def __new__(
        cls, answer: str, *, escalated: bool = False, stop_reason: str = ""
    ) -> AgentRunResult:
        result = super().__new__(cls, answer)
        result.escalated = escalated
        result.stop_reason = stop_reason
        return result


class AgentService:
    """Runs a compiled agent graph and extracts the answer.

    Parameters
    ----------
    graph:
        Anything satisfying :class:`GraphRunner`.
    tracer:
        Anything satisfying :class:`Tracer`.
    agent_name:
        Human-readable identifier, attached to traces.
    max_iterations:
        Reflection-loop cap seeded into the initial state.
    session_id:
        Stable identifier used to group a run's traces.
    """

    def __init__(
        self,
        graph: GraphRunner,
        *,
        tracer: Tracer,
        agent_name: str,
        max_iterations: int,
        session_id: str,
        conversation: ConversationStore | None = None,
    ) -> None:
        self._graph = graph
        self._tracer = tracer
        self._agent_name = agent_name
        self._max_iterations = max_iterations
        self._session_id = session_id
        self._conversation = conversation
        # One lock per conversation with a run in flight, and how many runs
        # hold or wait for it. See ``_exclusive``.
        self._thread_locks: dict[str, tuple[threading.Lock, list[int]]] = {}
        self._thread_locks_guard = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(
        self,
        question: str,
        *,
        thread_id: str | None = None,
        extra_state: Mapping[str, Any] | None = None,
    ) -> AgentRunResult:
        """Run the agent synchronously and return the final answer.

        Passing ``thread_id`` continues an existing conversation: the run sees
        the prior turns and the exchange is stored exactly once. Without it the
        run is isolated: it starts from an empty transcript, on a thread of its
        own that no other run can read, and leaves nothing behind.

        Runs on the same ``thread_id`` take turns: a second one waits for the
        first to finish and then sees its turn. Runs on different threads, and
        runs without one, do not wait for each other.

        The return value is a plain string carrying the escalation signal:
        ``result.escalated`` is True when the turn ended without a usable
        answer (truncated or refused) and ``result.stop_reason`` says why.

        ``extra_state`` seeds state keys a custom graph declares beyond the
        default ones — a skill-aware graph's ``skill_requests``, say. It cannot
        replace a key this method owns: the transcript and the run counters are
        the service's to seed, and a caller overriding them would be able to
        hand a run someone else's history or a spent budget.

        Raises:
            ValueError: if ``extra_state`` names a key the service seeds.
        """
        run_thread = thread_id or self._ephemeral_thread_id()
        config = self._graph_config(question, thread_id=run_thread)
        with self._exclusive(thread_id):
            # Reading the history, running and storing the turn are one step:
            # a second run let in between them would start from the same
            # history and one of the two turns would be lost.
            state = self._initial_state(question, thread_id=thread_id)
            if extra_state:
                reserved = sorted(set(extra_state) & set(state))
                if reserved:
                    raise ValueError(
                        f"extra_state cannot override: {', '.join(reserved)}."
                    )
                state.update(extra_state)
            try:
                result = self._graph.invoke(state, config=config)
            finally:
                if not thread_id:
                    self._discard(run_thread)
            answer = self._extract_answer(result)
            self._remember(thread_id, question, answer)
        return AgentRunResult(
            answer,
            escalated=bool(result.get("escalated", False)),
            stop_reason=str(result.get("stop_reason", "") or ""),
        )

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        """Branch a conversation, returning the new thread id.

        This is what lets two approaches be explored from a shared prefix
        without either disturbing the other.

        Raises:
            RuntimeError: if no conversation store was wired in.
        """
        if self._conversation is None:
            raise RuntimeError(
                "Forking needs a ConversationStore; this service was built without one."
            )
        return self._conversation.fork(thread_id, checkpoint_id=checkpoint_id)

    def history(self, thread_id: str) -> list[Any]:
        """Return a thread's messages, or nothing when there is no store."""
        if self._conversation is None:
            return []
        return self._conversation.load(thread_id)

    def stream(self, question: str) -> Generator[str, None, None]:
        """Stream agent output chunk by chunk.

        A stream is a sequence of text, so it has no field to carry the
        escalation flag that :meth:`run` returns. When the graph escalates —
        truncated, refused, or stopped by the safety valve — a final marked
        chunk says so, because a consumer that concatenates the chunks would
        otherwise be handed an incomplete answer indistinguishable from a whole
        one.
        """
        run_thread = self._ephemeral_thread_id()
        config = self._graph_config(question, thread_id=run_thread)
        state = self._initial_state(question)

        escalation = ""
        try:
            for event in self._graph.stream(state, config=config):
                for node_output in event.values():
                    if node_output.get("escalated"):
                        reason = node_output.get("stop_reason") or "unknown"
                        escalation = f"\n\n[incomplete answer: stop_reason={reason}]"
                    for message in node_output.get("messages", []):
                        content = getattr(message, "content", "")
                        if content:
                            yield content
        finally:
            # Also runs when the consumer abandons the stream half-way.
            self._discard(run_thread)

        if escalation:
            yield escalation

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _initial_state(
        self, question: str, *, thread_id: str | None = None
    ) -> dict[str, Any]:
        history: list[Any] = []
        if thread_id and self._conversation is not None and not self._graph_persists:
            history = list(self._conversation.load(thread_id))
        return {
            "messages": [*history, HumanMessage(content=question)],
            "iteration": 0,
            "max_iterations": self._max_iterations,
            "reflection_notes": "",
            "stop_reason": "",
            "escalated": False,
            "tool_call_count": 0,
            "run_started_at": 0.0,
            "resume_count": 0,
        }

    def _remember(self, thread_id: str | None, question: str, answer: str) -> None:
        """Append the exchange so the next turn can see it.

        Skipped when the graph checkpoints its own runs: the turn is already in
        the thread, and appending it again is how every threaded turn used to
        be stored twice.
        """
        if not thread_id or self._conversation is None or self._graph_persists:
            return
        self._conversation.append(
            thread_id,
            [HumanMessage(content=question), AIMessage(content=answer)],
        )

    @property
    def _graph_persists(self) -> bool:
        """Whether the graph writes each run to the thread by itself.

        Asked of the store, because only the adapter knows: one backed by the
        graph's checkpointer says yes, and then history must be neither
        prepended to the input nor appended after the run. A plain store says
        nothing, and the service keeps doing both.
        """
        return bool(getattr(self._conversation, "persists_runs", False))

    @contextmanager
    def _exclusive(self, thread_id: str | None) -> Iterator[None]:
        """Let one run at a time onto a conversation.

        A checkpointer does not lock a thread. Two runs that overlap on one
        both start from the same checkpoint, and the turn of whichever
        finishes first is dropped from the transcript. Callers on a worker
        pool, such as the HTTP API, do overlap.

        The lock lives in this process: several server processes over one
        SQLite file or one database are not serialised by it. It is not
        re-entrant, so a tool must not run this agent on the thread it is
        running on. An entry is removed when its last run leaves, so the table
        holds only conversations in flight.
        """
        if not thread_id:
            yield
            return
        with self._thread_locks_guard:
            lock, users = self._thread_locks.setdefault(
                thread_id, (threading.Lock(), [0])
            )
            users[0] += 1
        try:
            with lock:
                yield
        finally:
            with self._thread_locks_guard:
                users[0] -= 1
                if not users[0]:
                    del self._thread_locks[thread_id]

    @staticmethod
    def _ephemeral_thread_id() -> str:
        """A thread for one run without a ``thread_id``, shared with nobody."""
        return f"run-{uuid4().hex}"

    def _discard(self, thread_id: str) -> None:
        """Drop what a thread-less run checkpointed, if the store can.

        Without this an in-memory checkpointer keeps one dead thread per
        request for the life of the process.
        """
        discard = getattr(self._conversation, "discard", None)
        if not callable(discard):
            return
        try:
            discard(thread_id)
        except Exception:
            # Housekeeping must not turn an answered run into a failed one, or
            # replace the error a failed run was about to raise.
            logger.warning(
                "Could not discard the private thread %s.", thread_id, exc_info=True
            )

    def _run_config(self, question: str) -> dict[str, Any] | None:
        return self._tracer.build_run_config(
            agent_name=self._agent_name,
            question=question,
            session_id=self._session_id,
        )

    def _graph_config(self, question: str, *, thread_id: str) -> dict[str, Any]:
        """Build the config the graph is invoked with.

        A compiled graph carrying a checkpointer *requires* a
        ``configurable.thread_id`` and raises without one. That key used to
        exist only inside the tracer's config, which had two consequences: with
        Langfuse disabled — the default — every run against the default
        in-memory checkpointer failed outright, and with Langfuse enabled an
        explicit ``thread_id`` never reached the checkpointer, because the
        tracer writes the *session* id there.

        So the key is set here, where the caller's intent is known, and merged
        over whatever the tracer produced. Tracing stays a side concern that can
        be absent; the thread identity cannot be.

        A run with no ``thread_id`` arrives here with a thread minted for it
        alone. It used to get the session id, which every such run shares: the
        checkpointer then merged each "stateless" question into one transcript
        that the next caller's model was shown.
        """
        config = dict(self._run_config(question) or {})
        configurable = dict(config.get("configurable", {}))
        configurable["thread_id"] = thread_id
        config["configurable"] = configurable
        return config

    @staticmethod
    def _extract_answer(result: dict[str, Any]) -> str:
        """Return the last genuine assistant message, skipping reflection notes."""
        for message in reversed(result.get("messages", [])):
            if not isinstance(message, AIMessage):
                continue
            content = getattr(message, "content", "")
            if content and not str(content).startswith(_INTERNAL_MESSAGE_PREFIX):
                return str(content)
        return ""


__all__ = ["AgentRunResult", "AgentService"]
