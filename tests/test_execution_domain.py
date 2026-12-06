"""The execution-observability domain: topology, redaction, events, projection.

Everything under test here is pure, so this file imports nothing from
``infrastructure`` or ``interface``. Events are built by hand: the projection
must be a function of recorded events alone, and a test that needed LangGraph
to produce them would hide whether that is true.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.execution import (
    END_NODE,
    SCHEMA_VERSION,
    START_NODE,
    CaptureMode,
    EventStatus,
    EventType,
    ExecutionEvent,
    GraphEdge,
    GraphTopology,
    TokenUsage,
    redact_text,
    redact_value,
    summarize,
)
from agent_starter_demo.domain.execution.redaction import REDACTED

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _event(sequence: int, kind: EventType, **fields: Any) -> ExecutionEvent:
    """One event of run ``r1``; timestamps advance with the sequence."""
    defaults: dict[str, Any] = {
        "event_id": f"e{sequence}",
        "event_type": kind,
        "timestamp": _T0 + timedelta(seconds=sequence),
        "sequence": sequence,
        "run_id": "r1",
        "agent_id": "agent",
        "agent_version": "1.0",
    }
    return ExecutionEvent(**{**defaults, **fields})


def _node(
    sequence: int, node: str, step: int, *, done: bool = True
) -> list[ExecutionEvent]:
    """A node that started (and, unless ``done=False``, completed) in ``step``."""
    started = _event(
        sequence,
        EventType.NODE_STARTED,
        node_id=node,
        task_id=f"t{sequence}",
        step=step,
        status=EventStatus.RUNNING,
    )
    if not done:
        return [started]
    completed = _event(
        sequence + 1,
        EventType.NODE_COMPLETED,
        node_id=node,
        task_id=f"t{sequence}",
        step=step,
        status=EventStatus.OK,
    )
    return [started, completed]


def _linear_topology() -> GraphTopology:
    return GraphTopology(
        nodes=(START_NODE, "begin_run", "llm_call", "tools", "escalate", END_NODE),
        edges=(
            GraphEdge(source=START_NODE, target="begin_run"),
            GraphEdge(source="begin_run", target="llm_call"),
            GraphEdge(source="llm_call", target="tools", conditional=True),
            GraphEdge(source="tools", target="llm_call"),
            GraphEdge(source="llm_call", target="escalate", conditional=True),
            GraphEdge(source="llm_call", target=END_NODE, conditional=True),
            GraphEdge(source="escalate", target=END_NODE),
        ),
    )


def _tool_loop_run(*, terminal: ExecutionEvent | None) -> list[ExecutionEvent]:
    """begin_run -> llm_call -> tools -> llm_call, optionally terminated."""
    events = [_event(0, EventType.RUN_STARTED, input_preview="what is 2+2?")]
    events += _node(1, "begin_run", 1)
    events += _node(3, "llm_call", 2)
    events += _node(5, "tools", 3)
    events += _node(7, "llm_call", 4)
    if terminal is not None:
        events.append(terminal)
    return events


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------


class TestGraphTopology:
    def test_the_fingerprint_ignores_the_order_nodes_and_edges_are_listed_in(self):
        """A framework listing nodes differently must not mint a new graph version."""
        topology = _linear_topology()
        shuffled = GraphTopology(
            nodes=tuple(reversed(topology.nodes)),
            edges=tuple(reversed(topology.edges)),
        )

        assert shuffled.fingerprint == topology.fingerprint
        assert len(topology.fingerprint) == 12

    def test_the_fingerprint_changes_when_the_shape_changes(self):
        """Otherwise two runs on different graphs would claim the same version."""
        topology = _linear_topology()
        extra_node = GraphTopology(
            nodes=(*topology.nodes, "reflect"), edges=topology.edges
        )
        conditional_flipped = GraphTopology(
            nodes=topology.nodes,
            edges=(
                GraphEdge(source=START_NODE, target="begin_run", conditional=True),
                *topology.edges[1:],
            ),
        )

        assert extra_node.fingerprint != topology.fingerprint
        assert conditional_flipped.fingerprint != topology.fingerprint

    def test_has_edge_is_directional(self):
        topology = _linear_topology()

        assert topology.has_edge("begin_run", "llm_call")
        assert not topology.has_edge("llm_call", "begin_run")
        assert not topology.has_edge("begin_run", "tools")

    def test_a_topology_is_immutable(self):
        """It is a recorded fact about a compiled graph, not a working copy."""
        topology = _linear_topology()
        with pytest.raises(ValidationError):
            topology.nodes = ()  # type: ignore[misc]

    def test_the_mermaid_rendering_is_deterministic(self):
        """A generated diagram must change only when the graph changes."""
        assert _linear_topology().to_mermaid() == _linear_topology().to_mermaid()

    def test_the_mermaid_rendering_names_terminals_and_dots_conditional_edges(self):
        rendered = _linear_topology().to_mermaid()
        lines = rendered.splitlines()

        assert lines[0] == "flowchart TD"
        assert rendered.endswith("\n")
        assert "    START((START))" in lines
        assert "    END((END))" in lines
        assert "    begin_run[begin_run]" in lines
        assert "    START --> begin_run" in lines
        assert "    llm_call -.-> tools" in lines
        assert "    escalate --> END" in lines

    def test_mermaid_reserved_words_are_prefixed(self):
        """A node literally named ``end`` breaks the whole Mermaid diagram."""
        topology = GraphTopology(
            nodes=(START_NODE, "end", "Graph", "__subgraph__", END_NODE),
            edges=(
                GraphEdge(source=START_NODE, target="end"),
                GraphEdge(source="end", target="Graph"),
                GraphEdge(source="Graph", target="__subgraph__"),
                GraphEdge(source="__subgraph__", target=END_NODE),
            ),
        )
        lines = topology.to_mermaid().splitlines()

        assert "    node_end[end]" in lines
        assert "    node_Graph[Graph]" in lines
        assert "    node_subgraph[__subgraph__]" in lines
        assert "    START --> node_end" in lines
        assert "    node_subgraph --> END" in lines

    def test_underscores_are_stripped_from_ids_but_not_to_nothing(self):
        """``__x__`` becomes ``x``; an all-underscore name keeps its spelling."""
        topology = GraphTopology(nodes=("__x__", "___"), edges=())
        lines = topology.to_mermaid().splitlines()

        assert "    x[__x__]" in lines
        assert "    ___[___]" in lines


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------


class TestRedactText:
    def test_capture_none_records_no_content_at_all(self):
        assert redact_text("anything", CaptureMode.NONE) is None

    @pytest.mark.parametrize(
        "secret",
        [
            "sk-abcdefgh12345678",
            "sk-ant-api03-abcdefghij",
            "pk-lf-0123abcd-4567",
            "sk-lf-0123abcd-4567",
            "AKIAABCDEFGHIJKLMNOP",
            "ghp_abcdefghijklmnopqrstuvwxyz",
            "Bearer abc.def-ghi_123",
            "bearer abcdefgh12345",
        ],
    )
    def test_token_shaped_strings_are_masked_in_free_text(self, secret):
        """A credential pasted into a prompt must not land in the run store."""
        for mode in (CaptureMode.PREVIEW, CaptureMode.FULL):
            result = redact_text(f"my key is {secret} thanks", mode)
            assert result is not None
            assert secret not in result
            assert REDACTED in result
            assert result.startswith("my key is ")

    def test_ordinary_text_is_left_alone(self):
        text = "The skeleton key is a sketch of AKIA and ghp_short."
        assert redact_text(text, CaptureMode.FULL) == text

    def test_preview_truncates_long_text_and_says_how_much_was_hidden(self):
        result = redact_text("a" * 25, CaptureMode.PREVIEW, limit=10)
        assert result == "a" * 10 + "… (+15 chars)"

    def test_preview_leaves_text_within_the_limit_untouched(self):
        assert redact_text("short", CaptureMode.PREVIEW, limit=10) == "short"

    def test_full_capture_never_truncates(self):
        text = "b" * 1000
        assert redact_text(text, CaptureMode.FULL, limit=10) == text

    def test_a_secret_straddling_the_preview_cut_is_never_half_shown(self):
        """Masking happens before truncation, so the cut cannot expose a prefix."""
        text = "x" * 275 + " sk-abcdefghijklmnopqrstuvwxyz"
        result = redact_text(text, CaptureMode.PREVIEW)

        assert result is not None
        assert "sk-" not in result
        assert "abcdefgh" not in result


class TestRedactValue:
    def test_secret_looking_keys_are_redacted_at_every_level(self):
        """Key-based redaction is the part of the denylist that does not guess."""
        value = {
            "user": "bob",
            "password": "hunter2",
            "nested": {
                "apiKey": "abc",
                "inner": [{"Authorization": "Basic Zm9v", "ok": "fine"}],
                "deeper": {"session_key": 42, "cookie": ["a", "b"]},
            },
            "access_token": None,
            "client_secret": "s",
            "private-key": "k",
            "credentials": {"anything": "at all"},
            "passwd": "p",
        }
        result = redact_value(value, CaptureMode.FULL)

        assert isinstance(result, dict)
        assert result["user"] == "bob"
        for key in (
            "password",
            "access_token",
            "client_secret",
            "private-key",
            "credentials",
            "passwd",
        ):
            assert result[key] == REDACTED, key
        nested = result["nested"]
        assert nested["apiKey"] == REDACTED
        assert nested["inner"] == [{"Authorization": REDACTED, "ok": "fine"}]
        assert nested["deeper"] == {"session_key": REDACTED, "cookie": REDACTED}

    def test_secret_keys_are_redacted_even_under_capture_none(self):
        result = redact_value({"token": "t", "q": "x"}, CaptureMode.NONE)
        assert result == {"token": REDACTED, "q": "<str, 1 chars>"}

    def test_capture_none_describes_leaves_by_type_and_size(self):
        """The shape of a tool call stays inspectable while its content does not."""
        value = {"q": "hello", "n": 3, "flag": True, "nothing": None, "f": 1.5}
        result = redact_value(value, CaptureMode.NONE)

        assert result == {
            "q": "<str, 5 chars>",
            "n": "int",
            "flag": "bool",
            "nothing": "NoneType",
            "f": "float",
        }

    def test_scalars_pass_through_when_content_is_captured(self):
        value = {"n": 3, "flag": False, "nothing": None, "f": 1.5}
        assert redact_value(value, CaptureMode.PREVIEW) == value

    def test_string_leaves_are_masked_and_truncated_like_free_text(self):
        result = redact_value(
            {"note": "key sk-abcdefgh12345678 " + "z" * 50},
            CaptureMode.PREVIEW,
            limit=20,
        )
        assert isinstance(result, dict)
        assert "sk-" not in str(result["note"])
        assert str(result["note"]).endswith("chars)")

    def test_arbitrary_objects_become_redacted_strings(self):
        """The result must be JSON-safe whatever the tool was handed."""

        class Opaque:
            def __repr__(self) -> str:
                return "Opaque(sk-abcdefgh12345678)"

        value = {"obj": Opaque(), "when": _T0, "tags": {"a"}, "pair": (1, "x")}
        result = redact_value(value, CaptureMode.FULL)

        json.dumps(result)  # must not raise
        assert isinstance(result, dict)
        assert result["obj"] == f"Opaque({REDACTED})"
        assert result["pair"] == [1, "x"]
        assert redact_value(Opaque(), CaptureMode.NONE) == "<Opaque, 27 chars>"

    def test_depth_is_capped(self):
        """A self-similar payload must not produce an unbounded record."""
        value: Any = "leaf"
        for _ in range(10):
            value = {"k": value}
        result = redact_value(value, CaptureMode.FULL)

        for _ in range(6):
            assert isinstance(result, dict)
            result = result["k"]
        assert result == "…"

    def test_long_lists_are_capped_with_a_count_of_what_was_left_out(self):
        result = redact_value(list(range(60)), CaptureMode.FULL)

        assert isinstance(result, list)
        assert len(result) == 51
        assert result[:50] == list(range(50))
        assert result[-1] == "+10 items"

    def test_wide_dicts_are_capped_with_a_count_of_what_was_left_out(self):
        result = redact_value({f"k{i}": i for i in range(60)}, CaptureMode.FULL)

        assert isinstance(result, dict)
        assert len(result) == 51
        assert result["…"] == "+10 keys"
        assert "k49" in result
        assert "k50" not in result


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


class TestExecutionEvent:
    def test_defaults_report_nothing_rather_than_zero(self):
        """Unreported usage and cost are ``None``: "not reported", never "0"."""
        event = _event(0, EventType.RUN_STARTED)

        assert event.schema_version == SCHEMA_VERSION
        assert event.usage is None
        assert event.cost_usd is None
        assert event.attributes == {}
        assert event.evidence_refs == ()
        assert TokenUsage() == TokenUsage(
            input_tokens=None, output_tokens=None, total_tokens=None
        )

    def test_an_event_is_immutable(self):
        event = _event(0, EventType.RUN_STARTED)
        with pytest.raises(ValidationError):
            event.status = EventStatus.OK  # type: ignore[misc]

    def test_unknown_fields_are_rejected(self):
        """``extra="forbid"`` keeps the contract from growing by accident."""
        with pytest.raises(ValidationError):
            _event(0, EventType.RUN_STARTED, reasoning="private chain of thought")

    def test_a_negative_sequence_is_rejected(self):
        with pytest.raises(ValidationError):
            _event(-1, EventType.RUN_STARTED)

    def test_an_event_round_trips_through_json(self):
        """The run store persists events as JSON Lines and reads them back."""
        event = _event(
            3,
            EventType.MODEL_RESPONSE,
            status=EventStatus.OK,
            model="m",
            usage=TokenUsage(input_tokens=1, output_tokens=2, total_tokens=3),
            attributes={"tool_calls": [{"name": "t", "args": {"q": 1}}]},
            evidence_refs=("call-1",),
        )
        restored = ExecutionEvent.model_validate_json(event.model_dump_json())

        assert restored == event
        assert json.loads(event.model_dump_json())["event_type"] == "model_response"


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------


class TestSummarize:
    def test_an_empty_run_cannot_be_summarised(self):
        with pytest.raises(ValueError, match="no events"):
            summarize([])

    def test_events_are_ordered_by_sequence_not_by_arrival(self):
        terminal = _event(9, EventType.RUN_COMPLETED, status=EventStatus.OK)
        events = _tool_loop_run(terminal=terminal)
        shuffled = list(events)
        random.Random(7).shuffle(shuffled)

        assert summarize(shuffled) == summarize(events)

    def test_identity_and_timing_come_from_the_first_and_terminal_events(self):
        first = _event(
            0,
            EventType.RUN_STARTED,
            thread_id="th",
            session_id="se",
            graph_version="abc",
            input_preview="the question",
        )
        terminal = _event(
            1, EventType.RUN_COMPLETED, status=EventStatus.OK, duration_ms=12.5
        )
        summary = summarize([first, terminal])

        assert summary.run_id == "r1"
        assert summary.agent_id == "agent"
        assert summary.agent_version == "1.0"
        assert summary.thread_id == "th"
        assert summary.session_id == "se"
        assert summary.graph_version == "abc"
        assert summary.started_at == first.timestamp
        assert summary.ended_at == terminal.timestamp
        assert summary.duration_ms == 12.5
        assert summary.question_preview == "the question"
        assert summary.events == 2

    def test_a_run_with_no_recorded_context_reports_none_not_zero(self):
        """A store written before these attributes existed still loads."""
        summary = summarize([_event(0, EventType.RUN_STARTED)])

        assert summary.input_messages is None
        assert summary.input_prior_messages is None
        assert summary.thread_messages_restored is None
        assert summary.prior_messages is None

    def test_the_restored_thread_comes_from_the_input_checkpoint(self):
        events = [
            _event(
                0,
                EventType.RUN_STARTED,
                attributes={
                    "input_messages": 1,
                    "input_prior_messages": 0,
                    "checkpointer": True,
                },
            ),
            _event(
                1,
                EventType.CHECKPOINT_SAVED,
                attributes={"source": "input", "thread_messages_restored": 4},
            ),
            _event(2, EventType.CHECKPOINT_SAVED, attributes={"source": "loop"}),
        ]
        summary = summarize(events)

        assert summary.input_messages == 1
        assert summary.thread_messages_restored == 4
        assert summary.prior_messages == 4

    @pytest.mark.parametrize("checkpointer", [True, None])
    def test_a_missing_input_checkpoint_is_not_a_run_that_restored_nothing(
        self, checkpointer
    ):
        """Replayed to before it, or the event dropped: unknown, not "new"."""
        started = _event(
            0,
            EventType.RUN_STARTED,
            attributes={
                "input_messages": 1,
                "input_prior_messages": 0,
                "checkpointer": checkpointer,
            },
        )
        summary = summarize([started])

        assert summary.thread_messages_restored is None
        assert summary.prior_messages is None

    @pytest.mark.parametrize(("prior", "expected"), [(0, 0), (2, 2)])
    def test_without_a_checkpointer_only_the_input_can_carry_history(
        self, prior, expected
    ):
        started = _event(
            0,
            EventType.RUN_STARTED,
            attributes={
                "input_messages": prior + 1,
                "input_prior_messages": prior,
                "checkpointer": False,
            },
        )
        summary = summarize([started])

        assert summary.checkpointer is False
        assert summary.thread_messages_restored is None
        assert summary.prior_messages == expected

    def test_history_in_the_input_is_added_to_what_was_restored(self):
        events = [
            _event(
                0,
                EventType.RUN_STARTED,
                attributes={
                    "input_messages": 3,
                    "input_prior_messages": 2,
                    "checkpointer": True,
                },
            ),
            _event(
                1,
                EventType.CHECKPOINT_SAVED,
                attributes={"source": "input", "thread_messages_restored": 4},
            ),
        ]

        assert summarize(events).prior_messages == 6

    @pytest.mark.parametrize("junk", [None, "3", True, 2.5, [1]])
    def test_a_count_that_is_not_a_number_is_not_reported(self, junk):
        events = [
            _event(
                0,
                EventType.RUN_STARTED,
                attributes={
                    "input_messages": junk,
                    "input_prior_messages": junk,
                    "checkpointer": "yes",
                },
            ),
            _event(
                1,
                EventType.CHECKPOINT_SAVED,
                attributes={"thread_messages_restored": junk},
            ),
        ]
        summary = summarize(events)

        assert summary.input_messages is None
        assert summary.thread_messages_restored is None
        assert summary.checkpointer is None
        assert summary.prior_messages is None

    def test_node_visits_and_loops_are_counted_from_node_started_events(self):
        terminal = _event(9, EventType.RUN_COMPLETED, status=EventStatus.OK)
        summary = summarize(_tool_loop_run(terminal=terminal))

        assert summary.node_visits == {"begin_run": 1, "llm_call": 2, "tools": 1}
        assert summary.loops == {"llm_call": 1}

    def test_a_node_event_without_a_node_id_or_step_counts_no_transition(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.NODE_STARTED, task_id="x"),
            _event(2, EventType.NODE_STARTED, node_id="a", task_id="y"),
            _event(3, EventType.RUN_COMPLETED, status=EventStatus.OK),
        ]
        summary = summarize(events)

        assert summary.node_visits == {"a": 1}
        assert summary.transitions == {}

    def test_transitions_without_a_topology_link_consecutive_steps_only(self):
        """No topology: no invented START/END edges, nothing filtered."""
        terminal = _event(9, EventType.RUN_COMPLETED, status=EventStatus.OK)
        summary = summarize(_tool_loop_run(terminal=terminal))

        assert summary.transitions == {
            "begin_run->llm_call": 1,
            "llm_call->tools": 1,
            "tools->llm_call": 1,
        }

    @pytest.mark.parametrize("status", [EventStatus.OK, EventStatus.ESCALATED])
    def test_a_topology_adds_the_entry_and_exit_edges_of_a_finished_run(self, status):
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "begin_run", 1)
        events += _node(3, "llm_call", 2)
        events += _node(5, "escalate", 3)
        events.append(_event(7, EventType.RUN_COMPLETED, status=status))

        summary = summarize(events, _linear_topology())

        assert summary.transitions == {
            f"{START_NODE}->begin_run": 1,
            "begin_run->llm_call": 1,
            "llm_call->escalate": 1,
            f"escalate->{END_NODE}": 1,
        }

    def test_a_running_run_has_an_entry_edge_but_no_exit_edge(self):
        summary = summarize(_tool_loop_run(terminal=None), _linear_topology())

        assert f"{START_NODE}->begin_run" in summary.transitions
        assert not any(key.endswith(END_NODE) for key in summary.transitions)

    def test_a_failed_run_has_no_exit_edge(self):
        """A run that crashed did not leave its last node for END."""
        terminal = _event(9, EventType.RUN_FAILED, status=EventStatus.ERROR)
        summary = summarize(_tool_loop_run(terminal=terminal), _linear_topology())

        assert not any(key.endswith(END_NODE) for key in summary.transitions)

    def test_an_exit_edge_the_graph_does_not_have_is_not_counted(self):
        """``tools`` cannot reach END, so a run cut after it shows no such edge."""
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "begin_run", 1)
        events += _node(3, "llm_call", 2)
        events += _node(5, "tools", 3)
        events.append(_event(7, EventType.RUN_COMPLETED, status=EventStatus.OK))

        summary = summarize(events, _linear_topology())

        assert f"tools->{END_NODE}" not in summary.transitions

    def test_a_topology_filters_out_edges_between_parallel_siblings(self):
        """Two nodes in one superstep must not invent an edge from each."""
        topology = GraphTopology(
            nodes=(START_NODE, "a", "b", "c", END_NODE),
            edges=(
                GraphEdge(source=START_NODE, target="a"),
                GraphEdge(source=START_NODE, target="b"),
                GraphEdge(source="a", target="c"),
                GraphEdge(source="c", target=END_NODE),
            ),
        )
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "a", 1)
        events += _node(3, "b", 1)
        events += _node(5, "c", 2)
        events.append(_event(7, EventType.RUN_COMPLETED, status=EventStatus.OK))

        with_topology = summarize(events, topology)
        without = summarize(events)

        assert with_topology.transitions == {
            f"{START_NODE}->a": 1,
            f"{START_NODE}->b": 1,
            "a->c": 1,
            f"c->{END_NODE}": 1,
        }
        assert without.transitions == {"a->c": 1, "b->c": 1}

    def test_a_finished_run_with_no_node_events_has_no_transitions(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.RUN_COMPLETED, status=EventStatus.OK),
        ]
        assert summarize(events, _linear_topology()).transitions == {}

    def test_the_current_node_is_the_open_task_while_running(self):
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "begin_run", 1)
        events += _node(3, "llm_call", 2, done=False)

        summary = summarize(events)

        assert summary.status is EventStatus.RUNNING
        assert summary.current_node == "llm_call"

    def test_a_running_run_between_nodes_has_no_current_node(self):
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "begin_run", 1)

        assert summarize(events).current_node is None

    def test_a_finished_run_has_no_current_node(self):
        """A node left open by a crash is not "current" once the run is over."""
        events = [_event(0, EventType.RUN_STARTED)]
        events += _node(1, "llm_call", 1, done=False)
        events.append(_event(2, EventType.RUN_FAILED, status=EventStatus.ERROR))

        assert summarize(events).current_node is None

    def test_usage_is_summed_and_none_stays_none(self):
        """A count no response reported must not become zero."""
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(
                1,
                EventType.MODEL_RESPONSE,
                usage=TokenUsage(input_tokens=3, output_tokens=4, total_tokens=7),
            ),
            _event(2, EventType.MODEL_RESPONSE),  # nothing reported
            _event(3, EventType.MODEL_RESPONSE, usage=TokenUsage(output_tokens=5)),
        ]
        summary = summarize(events)

        assert summary.usage == TokenUsage(
            input_tokens=3, output_tokens=9, total_tokens=7
        )

    def test_usage_is_none_when_no_response_reported_any(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.MODEL_RESPONSE),
        ]
        assert summarize(events).usage is None

    def test_usage_first_reported_late_is_not_shifted(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.MODEL_RESPONSE, usage=TokenUsage(input_tokens=2)),
            _event(2, EventType.MODEL_RESPONSE, usage=TokenUsage(total_tokens=9)),
        ]
        assert summarize(events).usage == TokenUsage(input_tokens=2, total_tokens=9)

    def test_tool_calls_are_counted_from_model_responses(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(
                1,
                EventType.MODEL_RESPONSE,
                attributes={"tool_calls": [{"name": "a"}, {"name": "b"}]},
            ),
            _event(2, EventType.MODEL_RESPONSE, attributes={"tool_calls": "bogus"}),
            _event(3, EventType.MODEL_RESPONSE, attributes={"tool_calls": [{}]}),
        ]
        assert summarize(events).tool_calls == 3

    def test_the_terminal_stop_reason_wins_over_the_model_one(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.MODEL_RESPONSE, attributes={"stop_reason": "end_turn"}),
            _event(
                2,
                EventType.RUN_COMPLETED,
                status=EventStatus.ESCALATED,
                attributes={"stop_reason": "max_tokens", "escalated": True},
            ),
        ]
        summary = summarize(events)

        assert summary.stop_reason == "max_tokens"
        assert summary.escalated is True
        assert summary.status is EventStatus.ESCALATED

    def test_a_normal_completion_falls_back_to_the_last_model_stop_reason(self):
        """The final state only carries a stop reason when the turn escalated."""
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.MODEL_RESPONSE, attributes={"stop_reason": "tool_use"}),
            _event(2, EventType.MODEL_RESPONSE, attributes={"stop_reason": "end_turn"}),
            _event(3, EventType.MODEL_RESPONSE, attributes={"stop_reason": ""}),
            _event(
                4,
                EventType.RUN_COMPLETED,
                status=EventStatus.OK,
                attributes={"stop_reason": None, "escalated": False},
            ),
        ]
        summary = summarize(events)

        assert summary.stop_reason == "end_turn"
        assert summary.escalated is False

    def test_a_running_run_reports_no_stop_reason_yet(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.MODEL_RESPONSE, attributes={"stop_reason": "end_turn"}),
        ]
        assert summarize(events).stop_reason is None

    def test_escalated_requires_a_literal_true(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(
                1,
                EventType.RUN_COMPLETED,
                status=EventStatus.OK,
                attributes={"escalated": "yes"},
            ),
        ]
        assert summarize(events).escalated is False

    def test_dropped_events_are_read_from_the_terminal_event(self):
        """A gap in the record must be visible, not silently absorbed."""
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(
                1,
                EventType.RUN_COMPLETED,
                status=EventStatus.OK,
                attributes={"events_dropped": 4},
            ),
        ]
        assert summarize(events).events_dropped == 4

    def test_a_malformed_drop_count_reads_as_zero(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(
                1,
                EventType.RUN_COMPLETED,
                status=EventStatus.OK,
                attributes={"events_dropped": "four"},
            ),
        ]
        assert summarize(events).events_dropped == 0

    def test_errors_count_failed_nodes_failed_tools_and_failed_runs(self):
        events = [
            _event(0, EventType.RUN_STARTED),
            _event(1, EventType.NODE_STARTED, node_id="a", task_id="t", step=1),
            _event(2, EventType.NODE_FAILED, node_id="a", task_id="t", step=1),
            _event(3, EventType.TOOL_RESULT, tool="x", status=EventStatus.ERROR),
            _event(4, EventType.TOOL_RESULT, tool="y", status=EventStatus.OK),
            _event(5, EventType.RUN_FAILED, status=EventStatus.ERROR),
        ]
        summary = summarize(events)

        assert summary.errors == 3
        assert summary.status is EventStatus.ERROR

    def test_a_terminal_event_without_a_status_gets_the_obvious_one(self):
        started = _event(0, EventType.RUN_STARTED)
        failed = summarize([started, _event(1, EventType.RUN_FAILED)])
        completed = summarize([started, _event(1, EventType.RUN_COMPLETED)])

        assert failed.status is EventStatus.ERROR
        assert completed.status is EventStatus.OK

    def test_an_interrupted_run_is_finished_but_has_no_exit_edge(self):
        events = _tool_loop_run(
            terminal=_event(9, EventType.RUN_COMPLETED, status=EventStatus.INTERRUPTED)
        )
        summary = summarize(events, _linear_topology())

        assert summary.status is EventStatus.INTERRUPTED
        assert summary.current_node is None
        assert not any(key.endswith(END_NODE) for key in summary.transitions)


class TestFreeTextSecrets:
    """Serialised payloads hide secret keys from the dict rule; text rules catch them."""

    @pytest.mark.parametrize(
        ("text", "secret"),
        [
            ('{"api_key": "abc123", "city": "Paris"}', "abc123"),
            ("password=hunter2 user=bob", "hunter2"),
            ("token: zzz999", "zzz999"),
            ("postgres://admin:s3cret@db:5432/x", "s3cret"),
            (
                "AIzaSyA1234567890abcdefghijklmnopqrstuv",
                "AIzaSyA1234567890abcdefghijklmnopqrstuv",
            ),
            ("xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij"),
            (
                "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcdefghijklmnop",
                "eyJhbGciOiJIUzI1NiJ9",
            ),
            ("-----BEGIN PRIVATE KEY-----\nMIIEv\n-----END PRIVATE KEY-----", "MIIEv"),
        ],
    )
    def test_the_secret_does_not_survive_full_capture(self, text, secret):
        rendered = redact_text(text, CaptureMode.FULL)
        assert rendered is not None
        assert secret not in rendered

    def test_ordinary_text_is_untouched(self):
        text = "Paris has about 2.1 million residents."
        assert redact_text(text, CaptureMode.FULL) == text
