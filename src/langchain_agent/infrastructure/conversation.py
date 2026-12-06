"""A ``ConversationStore`` backed by a LangGraph checkpointer.

The port speaks in threads and messages; LangGraph speaks in checkpoints and
state snapshots. This adapter is the translation, and it is deliberately the only
place that knows the second vocabulary exists.

``fork`` is the interesting one. LangGraph has no "copy this thread" call, so a
fork is a new ``thread_id`` seeded with the source thread's messages up to a
chosen checkpoint. That is exactly what ``fork_session`` buys on the Claude Code
side: two branches from a shared prefix, neither disturbing the other.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from uuid import uuid4

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Sequence


def _thread_config(thread_id: str) -> dict[str, Any]:
    """The config shape LangGraph uses to address one thread."""
    return {"configurable": {"thread_id": thread_id}}


class LangGraphConversationStore:
    """Reads and writes conversation history through a compiled graph.

    The graph must have been compiled with a checkpointer; without one,
    ``get_state`` returns an empty snapshot and every thread looks new. That
    failure is silent by nature, so :meth:`load` logs it once rather than
    pretending the history is simply empty.
    """

    def __init__(self, graph: Any) -> None:
        self._graph = graph
        self._warned_about_missing_checkpointer = False

    @property
    def persists_runs(self) -> bool:
        """True when the graph checkpoints every run on its thread itself.

        The service reads this to know it must not also prepend the history to
        a run's input or append the exchange afterwards.
        """
        return getattr(self._graph, "checkpointer", None) is not None

    def discard(self, thread_id: str) -> None:
        """Delete everything checkpointed for ``thread_id``."""
        checkpointer = getattr(self._graph, "checkpointer", None)
        if checkpointer is not None:
            checkpointer.delete_thread(thread_id)

    def load(self, thread_id: str) -> list[Any]:
        """Return the messages recorded for ``thread_id``."""
        snapshot = self._graph.get_state(_thread_config(thread_id))
        values = getattr(snapshot, "values", None) or {}
        messages = values.get("messages", [])
        if not messages:
            self._warn_if_stateless()
        return list(messages)

    def append(self, thread_id: str, messages: Sequence[Any]) -> None:
        """Append messages to a thread.

        The graph's ``add_messages`` reducer does the appending, so this writes
        only the new messages rather than the whole transcript.
        """
        if not messages:
            return
        self._graph.update_state(
            _thread_config(thread_id), {"messages": list(messages)}
        )

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        """Branch a thread and return the new thread's id.

        ``checkpoint_id`` selects how much of the source thread the branch
        inherits, counted in messages. Omit it to fork from the current tip.

        Raises:
            ValueError: if ``checkpoint_id`` is not a message count.
        """
        source = self.load(thread_id)
        if checkpoint_id is None:
            prefix = source
        else:
            try:
                cut = int(checkpoint_id)
            except ValueError as exc:
                raise ValueError(
                    f"checkpoint_id must be a message count, got '{checkpoint_id}'."
                ) from exc
            prefix = source[:cut]

        new_thread_id = f"{thread_id}-fork-{uuid4().hex[:8]}"
        if prefix:
            self.append(new_thread_id, prefix)
        return new_thread_id

    def checkpoints(self, thread_id: str) -> list[str]:
        """Return the fork points available on a thread, as message counts."""
        return [str(index) for index in range(len(self.load(thread_id)) + 1)]

    def _warn_if_stateless(self) -> None:
        """Say once that the graph may have been compiled without a checkpointer."""
        if self._warned_about_missing_checkpointer:
            return
        self._warned_about_missing_checkpointer = True
        logger.debug(
            "No conversation history found. If threads never persist, the graph "
            "was probably compiled without a checkpointer -- see "
            "infrastructure.graph.checkpointing.build_checkpointer."
        )


class InMemoryConversationStore:
    """A checkpointer-free store, for tests and single-process use."""

    def __init__(self) -> None:
        self._threads: dict[str, list[Any]] = {}

    def load(self, thread_id: str) -> list[Any]:
        """Return a copy of the thread's messages."""
        return list(self._threads.get(thread_id, []))

    def append(self, thread_id: str, messages: Sequence[Any]) -> None:
        """Append messages to the thread."""
        self._threads.setdefault(thread_id, []).extend(messages)

    def discard(self, thread_id: str) -> None:
        """Forget a thread."""
        self._threads.pop(thread_id, None)

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        """Branch a thread, optionally truncating at a message count."""
        source = self._threads.get(thread_id, [])
        cut = len(source) if checkpoint_id is None else int(checkpoint_id)
        new_thread_id = f"{thread_id}-fork-{uuid4().hex[:8]}"
        self._threads[new_thread_id] = list(source[:cut])
        return new_thread_id

    def checkpoints(self, thread_id: str) -> list[str]:
        """Return the fork points available on a thread."""
        return [str(i) for i in range(len(self._threads.get(thread_id, [])) + 1)]


__all__ = ["InMemoryConversationStore", "LangGraphConversationStore"]
