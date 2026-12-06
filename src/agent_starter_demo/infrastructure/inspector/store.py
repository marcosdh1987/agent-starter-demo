"""A local, bounded, append-only store of recorded runs.

Layout under the store root (``INSPECTOR_DIR``, default ``.inspector/``)::

    runs/<run_id>.jsonl          one ExecutionEvent per line, in order
    graphs/<fingerprint>.json    the topology each run executed against

JSON Lines because two processes share it — the agent writing, the inspector
reading — and an append of one line is the unit both can rely on without a
database. A reader that meets a half-written last line skips it and picks it up
on the next poll.

Retention is a count, not a time: the newest ``max_runs`` runs are kept and the
rest are deleted as new runs start. The store is local developer state and is
gitignored; it may hold redacted prompts and tool output, so it is never meant
to be committed or shared.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from pathlib import Path

from pydantic import ValidationError

from agent_starter_demo.domain.execution.events import ExecutionEvent
from agent_starter_demo.domain.execution.topology import GraphTopology

logger = logging.getLogger(__name__)

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class InvalidRunIdError(ValueError):
    """A run id that could escape the store directory."""


def _newest_first(paths: list[Path]) -> list[Path]:
    """Sort by modification time, skipping files deleted mid-listing.

    Another process (an agent pruning its own store) can remove a file between
    the directory listing and the ``stat``; that file is simply gone, not an
    error.
    """
    stamped: list[tuple[float, Path]] = []
    for path in paths:
        try:
            stamped.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            continue
    return [path for _, path in sorted(stamped, key=lambda item: item[0], reverse=True)]


def _check_id(value: str) -> str:
    if not _SAFE_ID.match(value) or ".." in value:
        raise InvalidRunIdError(f"invalid id: {value!r}")
    return value


class JsonlRunStore:
    """Append-only run store on the local filesystem."""

    def __init__(self, root: Path | str, *, max_runs: int = 200) -> None:
        if max_runs < 1:
            raise ValueError("max_runs must be at least 1")
        self._root = Path(root)
        self._runs = self._root / "runs"
        self._graphs = self._root / "graphs"
        self._max_runs = max_runs
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    # -- writing -----------------------------------------------------------

    def append(self, event: ExecutionEvent) -> None:
        """Append one event to its run's file, creating the run if new."""
        path = self._runs / f"{_check_id(event.run_id)}.jsonl"
        line = event.model_dump_json() + "\n"
        with self._lock:
            is_new = not path.exists()
            self._runs.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
            if is_new:
                self._prune_locked()

    def save_topology(self, topology: GraphTopology) -> None:
        """Record a graph shape once; later saves of the same shape are no-ops."""
        path = self._graphs / f"{topology.fingerprint}.json"
        if path.exists():
            return
        with self._lock:
            self._graphs.mkdir(parents=True, exist_ok=True)
            # Write-then-rename, so a reader never sees a half-written file.
            fd, temp = tempfile.mkstemp(dir=self._graphs, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(topology.model_dump_json())
                os.replace(temp, path)
            except BaseException:
                Path(temp).unlink(missing_ok=True)
                raise

    def _prune_locked(self) -> int:
        files = _newest_first(list(self._runs.glob("*.jsonl")))
        removed = 0
        for stale in files[self._max_runs :]:
            stale.unlink(missing_ok=True)
            removed += 1
        return removed

    # -- reading -----------------------------------------------------------

    def run_ids(self) -> list[str]:
        """Every stored run, most recently written first."""
        if not self._runs.is_dir():
            return []
        return [path.stem for path in _newest_first(list(self._runs.glob("*.jsonl")))]

    def has_run(self, run_id: str) -> bool:
        return (self._runs / f"{_check_id(run_id)}.jsonl").is_file()

    def events(self, run_id: str, *, after: int = -1) -> list[ExecutionEvent]:
        """A run's events with ``sequence > after``, in order."""
        path = self._runs / f"{_check_id(run_id)}.jsonl"
        events: list[ExecutionEvent] = []
        try:
            handle = path.open(encoding="utf-8")
        except FileNotFoundError:
            return []  # never written, or pruned since it was listed
        with handle:
            for raw in handle:
                if not raw.endswith("\n"):
                    break  # a line still being written; read it next time
                try:
                    event = ExecutionEvent.model_validate_json(raw)
                except ValidationError:
                    logger.warning("Skipping an unreadable event in %s", path.name)
                    continue
                if event.sequence > after:
                    events.append(event)
        return events

    def topology(self, fingerprint: str) -> GraphTopology | None:
        path = self._graphs / f"{_check_id(fingerprint)}.json"
        try:
            return GraphTopology.model_validate(json.loads(path.read_text("utf-8")))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, ValidationError):
            logger.warning("Ignoring an unreadable topology file %s", path.name)
            return None


__all__ = ["InvalidRunIdError", "JsonlRunStore"]
