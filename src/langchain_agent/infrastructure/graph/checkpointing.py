"""Checkpointers: the thing that makes a ``thread_id`` mean something.

Until now ``build_graph`` compiled with no arguments, so the graph kept nothing
between invocations. ``configurable.thread_id`` was already being set for trace
grouping, which made the gap easy to miss: the identifier existed, it just did
not identify anything durable.

``memory`` is the default because ``langgraph-checkpoint`` is already an
installed transitive dependency — it costs nothing. SQLite is the ``sqlite``
extra (``uv sync --extra sqlite``) with a graceful failure, mirroring how MCP
support is handled: a missing optional package should say what to install, not
raise ``ModuleNotFoundError`` at you.

The SQLite saver is built on a connection this module opens and the saver then
owns for the life of the process. ``SqliteSaver.from_conn_string`` is not used:
it is a context manager, and returning it un-entered handed ``compile`` an
object that is not a checkpointer at all.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CHECKPOINTER_NONE = "none"
CHECKPOINTER_MEMORY = "memory"
CHECKPOINTER_SQLITE = "sqlite"

SUPPORTED_CHECKPOINTERS = frozenset(
    {CHECKPOINTER_NONE, CHECKPOINTER_MEMORY, CHECKPOINTER_SQLITE}
)


def build_checkpointer(kind: str, *, sqlite_path: str = "checkpoints.sqlite") -> Any:
    """Return a checkpointer, or ``None`` for a stateless graph.

    Parameters
    ----------
    kind:
        ``"none"``, ``"memory"``, or ``"sqlite"``.
    sqlite_path:
        Database file, used only by the SQLite backend.

    Raises
    ------
    ValueError
        If ``kind`` is not a supported backend.
    RuntimeError
        If SQLite is requested but its optional package is not installed.
    """
    normalised = kind.strip().lower()
    if normalised not in SUPPORTED_CHECKPOINTERS:
        supported = ", ".join(sorted(SUPPORTED_CHECKPOINTERS))
        raise ValueError(
            f"Unsupported checkpointer '{kind}'. Expected one of: {supported}"
        )

    if normalised == CHECKPOINTER_NONE:
        logger.debug("Checkpointing disabled: the graph will keep no state.")
        return None

    if normalised == CHECKPOINTER_MEMORY:
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()

    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise RuntimeError(
            "The sqlite checkpointer needs an extra package. Install it with "
            "`uv sync --extra sqlite` (or `uv add langgraph-checkpoint-sqlite`), "
            "or set CHECKPOINTER=memory."
        ) from exc

    return SqliteSaver(_connect(sqlite_path))


def _connect(sqlite_path: str) -> sqlite3.Connection:
    """Open the checkpoint database, creating its directory if needed.

    ``check_same_thread=False`` because the connection is opened on the thread
    that builds the agent and used on whichever thread runs a request; the
    saver serialises access with its own lock. WAL keeps a reader (the
    inspector, a second process) from blocking the writer.
    """
    if sqlite_path != ":memory:":
        # Expand once and connect to the same path: sqlite3 does not expand
        # ``~`` and would fail to open a file under the directory made here.
        sqlite_path = str(Path(sqlite_path).expanduser())
        Path(sqlite_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(sqlite_path, check_same_thread=False)
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


__all__ = [
    "CHECKPOINTER_MEMORY",
    "CHECKPOINTER_NONE",
    "CHECKPOINTER_SQLITE",
    "SUPPORTED_CHECKPOINTERS",
    "build_checkpointer",
]
