"""The inspector demo is real code, so it is tested like real code.

The demo records whatever graph ``build_graph`` compiles, and that graph's
shape may change. So this test asserts only what holds in every graph shape:
three runs are recorded, and the essay question escalates on ``max_tokens``.
Node names, tool calls and reflection loops differ by shape and are
deliberately not asserted.
"""

from __future__ import annotations

# `examples/` is on sys.path via tests/conftest.py.
from inspector_demo import QUESTIONS, main, record_scripted

from agent_starter_demo.domain.execution.events import EventStatus
from agent_starter_demo.domain.execution.projection import summarize
from agent_starter_demo.infrastructure.inspector import JsonlRunStore


def _summaries(directory):
    store = JsonlRunStore(directory)
    return [summarize(store.events(run_id)) for run_id in store.run_ids()]


def test_the_scripted_demo_records_one_run_per_question(tmp_path):
    answers = record_scripted(str(tmp_path))

    assert len(answers) == len(QUESTIONS) == 3
    summaries = _summaries(tmp_path)
    assert len(summaries) == 3
    assert {s.agent_id for s in summaries} == {"inspector-demo"}
    assert all(s.status is not EventStatus.RUNNING for s in summaries)


def test_the_essay_run_escalates_on_max_tokens_in_every_shape(tmp_path):
    """The demo's point: a truncated answer is visibly not a complete one."""
    record_scripted(str(tmp_path))

    (essay,) = [s for s in _summaries(tmp_path) if s.thread_id == "demo-escalation"]
    assert essay.status is EventStatus.ESCALATED
    assert essay.escalated is True
    assert essay.stop_reason == "max_tokens"


def test_the_command_line_entry_point_records_into_the_given_directory(
    tmp_path, capsys
):
    assert main(["--dir", str(tmp_path)]) == 0

    assert len(JsonlRunStore(tmp_path).run_ids()) == 3
    assert "make inspector" in capsys.readouterr().err
