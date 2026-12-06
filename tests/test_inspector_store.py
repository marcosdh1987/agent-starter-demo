"""The inspector's JSON Lines run store.

Two processes share these files — the agent appending, the inspector reading —
so the tests that matter are the ones about partial writes, corrupt lines,
ids that could escape the directory, and a retention policy that must delete
the *oldest* runs, not arbitrary ones.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agent_starter_demo.domain.execution.events import EventType, ExecutionEvent
from agent_starter_demo.domain.execution.topology import GraphEdge, GraphTopology
from agent_starter_demo.infrastructure.inspector.store import (
    InvalidRunIdError,
    JsonlRunStore,
)


def _event(run_id: str, sequence: int, **fields: Any) -> ExecutionEvent:
    return ExecutionEvent(
        event_id=f"{run_id}-{sequence}",
        event_type=fields.pop("event_type", EventType.NODE_STARTED),
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        sequence=sequence,
        run_id=run_id,
        agent_id="agent",
        agent_version="1",
        **fields,
    )


def _topology() -> GraphTopology:
    return GraphTopology(
        nodes=("__start__", "a", "__end__"),
        edges=(
            GraphEdge(source="__start__", target="a"),
            GraphEdge(source="a", target="__end__", conditional=True),
        ),
    )


def _set_mtime(store: JsonlRunStore, run_id: str, when: float) -> None:
    path = store.root / "runs" / f"{run_id}.jsonl"
    os.utime(path, (when, when))


class TestWritingAndReading:
    def test_appended_events_are_read_back_in_order(self, tmp_path):
        store = JsonlRunStore(tmp_path)
        for sequence in range(3):
            store.append(_event("run-1", sequence))

        events = store.events("run-1")

        assert [e.sequence for e in events] == [0, 1, 2]
        assert events[0] == _event("run-1", 0)
        assert store.has_run("run-1")
        assert store.root == tmp_path

    def test_after_returns_only_later_events(self, tmp_path):
        """The SSE stream resumes from the last sequence the browser saw."""
        store = JsonlRunStore(tmp_path)
        for sequence in range(5):
            store.append(_event("run-1", sequence))

        assert [e.sequence for e in store.events("run-1", after=2)] == [3, 4]
        assert store.events("run-1", after=4) == []

    def test_an_unknown_run_reads_as_empty(self, tmp_path):
        store = JsonlRunStore(tmp_path)

        assert store.events("nope") == []
        assert store.has_run("nope") is False
        assert store.run_ids() == []

    def test_a_half_written_last_line_is_skipped_until_it_is_finished(self, tmp_path):
        """The writer may be mid-append when the reader polls."""
        store = JsonlRunStore(tmp_path)
        store.append(_event("run-1", 0))
        path = tmp_path / "runs" / "run-1.jsonl"
        complete_line = _event("run-1", 1).model_dump_json()
        with path.open("a", encoding="utf-8") as handle:
            handle.write(complete_line[:20])

        assert [e.sequence for e in store.events("run-1")] == [0]

        with path.open("a", encoding="utf-8") as handle:
            handle.write(complete_line[20:])
        # Valid JSON, but still no newline: the writer has not finished.
        assert [e.sequence for e in store.events("run-1")] == [0]

        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        assert [e.sequence for e in store.events("run-1")] == [0, 1]

    def test_an_unreadable_line_is_skipped_with_a_warning(self, tmp_path, caplog):
        """One corrupt line must not hide the rest of the run."""
        store = JsonlRunStore(tmp_path)
        store.append(_event("run-1", 0))
        path = tmp_path / "runs" / "run-1.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{not json at all\n")
            handle.write('{"valid_json": "but not an event"}\n')
        store.append(_event("run-1", 1))

        with caplog.at_level(logging.WARNING):
            events = store.events("run-1")

        assert [e.sequence for e in events] == [0, 1]
        warnings = [r for r in caplog.records if "unreadable" in r.getMessage()]
        assert len(warnings) == 2

    def test_concurrent_appends_do_not_interleave_lines(self, tmp_path):
        """The recorder may be driven from worker threads."""
        store = JsonlRunStore(tmp_path)

        def write(offset: int) -> None:
            for i in range(50):
                store.append(_event("run-1", offset * 50 + i))

        threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(e.sequence for e in store.events("run-1")) == list(range(200))


class TestRunIds:
    @pytest.mark.parametrize(
        "bad", ["../x", "a/b", "..", "", ".hidden", "a..b", "a\\b", "x" * 129]
    )
    def test_ids_that_could_escape_the_store_are_refused(self, tmp_path, bad):
        """A run id is a file name; it must never become a path."""
        store = JsonlRunStore(tmp_path)

        with pytest.raises(InvalidRunIdError):
            store.events(bad)
        with pytest.raises(InvalidRunIdError):
            store.has_run(bad)
        with pytest.raises(InvalidRunIdError):
            store.topology(bad)
        with pytest.raises(InvalidRunIdError):
            store.append(_event(bad, 0))
        assert not (tmp_path / "runs").exists() or not any(
            (tmp_path / "runs").iterdir()
        )

    def test_invalid_run_id_is_a_value_error(self):
        """Callers that already catch ValueError keep working."""
        assert issubclass(InvalidRunIdError, ValueError)

    def test_run_ids_are_newest_first(self, tmp_path):
        store = JsonlRunStore(tmp_path)
        for run_id, when in (("old", 1_000), ("newest", 3_000), ("middle", 2_000)):
            store.append(_event(run_id, 0))
            _set_mtime(store, run_id, when)

        assert store.run_ids() == ["newest", "middle", "old"]


class TestRetention:
    def test_max_runs_below_one_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match="at least 1"):
            JsonlRunStore(tmp_path, max_runs=0)

    def test_the_oldest_runs_beyond_the_limit_are_pruned(self, tmp_path):
        store = JsonlRunStore(tmp_path, max_runs=2)
        store.append(_event("a", 0))
        _set_mtime(store, "a", 1_000)
        store.append(_event("b", 0))
        _set_mtime(store, "b", 2_000)

        store.append(_event("c", 0))

        assert store.run_ids() == ["c", "b"]
        assert not store.has_run("a")

    def test_appending_to_an_existing_run_prunes_nothing(self, tmp_path):
        """Retention is enforced when a run starts, not on every event."""
        store = JsonlRunStore(tmp_path, max_runs=1)
        store.append(_event("a", 0))
        store.append(_event("a", 1))

        assert store.run_ids() == ["a"]
        assert len(store.events("a")) == 2

    def test_a_limit_of_one_keeps_only_the_newest_run(self, tmp_path):
        store = JsonlRunStore(tmp_path, max_runs=1)
        store.append(_event("a", 0))
        _set_mtime(store, "a", 1_000)
        store.append(_event("b", 0))

        assert store.run_ids() == ["b"]


class TestTopology:
    def test_a_saved_topology_round_trips(self, tmp_path):
        store = JsonlRunStore(tmp_path)
        topology = _topology()

        store.save_topology(topology)

        assert store.topology(topology.fingerprint) == topology

    def test_saving_the_same_shape_twice_is_a_no_op(self, tmp_path):
        """Every run saves its topology; only the first write may touch disk."""
        store = JsonlRunStore(tmp_path)
        topology = _topology()
        store.save_topology(topology)
        path: Path = tmp_path / "graphs" / f"{topology.fingerprint}.json"
        path.write_text("sentinel", encoding="utf-8")

        store.save_topology(topology)

        assert path.read_text(encoding="utf-8") == "sentinel"

    def test_an_unknown_fingerprint_reads_as_none(self, tmp_path):
        assert JsonlRunStore(tmp_path).topology("abcdef123456") is None


def test_a_run_pruned_mid_listing_is_skipped_not_an_error(tmp_path):
    from agent_starter_demo.infrastructure.inspector.store import _newest_first

    real = tmp_path / "a.jsonl"
    real.write_text("")

    assert _newest_first([real, tmp_path / "gone.jsonl"]) == [real]


def test_an_unreadable_topology_reads_as_absent(tmp_path):
    from agent_starter_demo.infrastructure.inspector.store import JsonlRunStore

    store = JsonlRunStore(tmp_path)
    (tmp_path / "graphs").mkdir()
    (tmp_path / "graphs" / "abc123.json").write_text("{half a fi")

    assert store.topology("abc123") is None


def test_topology_writes_leave_no_temporary_files(tmp_path):
    from agent_starter_demo.domain.execution.topology import GraphEdge, GraphTopology
    from agent_starter_demo.infrastructure.inspector.store import JsonlRunStore

    topology = GraphTopology(
        nodes=("a", "b"), edges=(GraphEdge(source="a", target="b"),)
    )
    store = JsonlRunStore(tmp_path)
    store.save_topology(topology)

    assert [p.name for p in (tmp_path / "graphs").iterdir()] == [
        f"{topology.fingerprint}.json"
    ]
    assert store.topology(topology.fingerprint) == topology
