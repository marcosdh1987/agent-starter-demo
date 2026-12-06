"""The runtime-skills demo and its evaluation harness are real code.

Like the inspector demo, these do not depend on the default graph's shape. The
skill graph is its own builder, so they hold whatever ``build_graph`` compiles.
"""

from __future__ import annotations

from datetime import timedelta

# `examples/` is on sys.path via tests/conftest.py.
import pytest
import skills_eval
from skills_agent import (
    NIGHTLY_ARCHIVE,
    TaskRunner,
    build_skill_agent,
    demo_config,
    main,
    run_demo,
    scripted_model,
)

from agent_starter_demo.domain.execution.events import EventStatus, EventType
from agent_starter_demo.domain.execution.projection import summarize
from agent_starter_demo.infrastructure.inspector import JsonlRunStore


def _runs(directory):
    store = JsonlRunStore(directory)
    runs = [store.events(run_id) for run_id in store.run_ids()]
    return {summarize(events).question_preview: events for events in runs}


def test_the_demo_shows_every_activation_source_and_one_refusal(tmp_path):
    outcomes = dict(run_demo(str(tmp_path)))

    assert "Ana" in outcomes["automatic"]
    assert "closed" in outcomes["explicit"]
    assert "not available" in outcomes["refused"]
    assert "archived" in outcomes["scheduled"]
    assert outcomes["scheduled (same tick again)"] == "fired 0 task(s)"
    assert (
        outcomes["writes performed"] == "[('R-103', 'closed'), ('R-101', 'archived')]"
    )


def test_each_run_records_which_skill_revision_was_active_and_why(tmp_path):
    run_demo(str(tmp_path))
    runs = _runs(tmp_path)

    sources = {}
    for question, events in runs.items():
        summary = summarize(events)
        assert summary.skills_available == ("record-lookup", "record-maintenance")
        for name, active in summary.skills_active.items():
            assert active["digest"].startswith("sha256:")
            assert active["version"]
            sources[question] = (name, active["source"])

    assert sources == {
        "Who owns the record about the budget?": ("record-lookup", "automatic"),
        "Close the record about vendor onboarding.": ("record-maintenance", "manual"),
        "Force close a record right now.": ("record-lookup", "manual"),
        "Archive the record about the budget.": ("record-maintenance", "scheduled"),
        "What is the state of record R-103?": ("record-lookup", "event"),
    }


def test_the_refused_call_is_visible_as_blocked_by_the_skill_gate(tmp_path):
    run_demo(str(tmp_path))
    events = _runs(tmp_path)["Force close a record right now."]

    (blocked,) = [e for e in events if e.event_type is EventType.TOOL_RESULT]
    assert blocked.tool == "update_record_status"
    assert blocked.status is EventStatus.ERROR
    assert blocked.error_category == "permission"
    assert blocked.attributes["blocked_by"] == "skill_gate"


def test_an_activation_event_carries_the_tools_the_skill_made_available(tmp_path):
    run_demo(str(tmp_path))
    events = _runs(tmp_path)["Who owns the record about the budget?"]

    (activated,) = [e for e in events if e.event_type is EventType.SKILL_ACTIVATED]
    assert activated.skill == "record-lookup"
    assert activated.attributes["tools"] == ["search_records", "get_record"]
    assert activated.attributes["activation_source"] == "automatic"
    (available,) = [e for e in events if e.event_type is EventType.SKILLS_AVAILABLE]
    assert available.attributes["base_tools"] == ["workspace_summary"]
    disclosed = [
        e.attributes["state_update"]["disclosed_tools"]
        for e in events
        if e.event_type is EventType.NODE_COMPLETED and e.node_id == "llm_call"
    ]
    assert "search_records" not in disclosed[0]
    assert "search_records" in disclosed[1]


def test_a_denied_activation_is_recorded_and_counted(tmp_path):
    agent = build_skill_agent(
        demo_config(),
        model=scripted_model(),
        sink=JsonlRunStore(tmp_path),
        grant_write=False,
    )

    agent.invoke("answer_question", question="Close the record about the vendor.")

    (events,) = _runs(tmp_path).values()
    summary = summarize(events)
    assert summary.skills_denied == 1
    assert summary.skills_active == {}
    (denied,) = [e for e in events if e.event_type is EventType.SKILL_DENIED]
    assert denied.skill == "record-maintenance"
    assert denied.status is EventStatus.ERROR


def test_skill_and_tool_names_stay_readable_when_content_capture_is_off():
    """`capture=none` drops content. Which skill ran is not content."""
    from langchain_core.messages import HumanMessage

    from agent_starter_demo.domain.execution.redaction import CaptureMode
    from agent_starter_demo.infrastructure.inspector import RecordingGraphRunner

    sink = skills_eval.MemorySink()
    agent = build_skill_agent(demo_config(), model=scripted_model())
    runner = RecordingGraphRunner(
        agent.graph,
        sink,
        agent_id="a",
        agent_version="1",
        capture=CaptureMode.NONE,
    )

    runner.invoke({"messages": [HumanMessage("Who owns the record about the budget?")]})

    summary = summarize(sink.events)
    assert summary.skills_available == ("record-lookup", "record-maintenance")
    assert set(summary.skills_active) == {"record-lookup"}
    (available,) = [
        e for e in sink.events if e.event_type is EventType.SKILLS_AVAILABLE
    ]
    assert available.attributes["base_tools"] == ["workspace_summary"]
    assert available.attributes["skills"][0]["tools"] == [
        "search_records",
        "get_record",
    ]
    (activated,) = [e for e in sink.events if e.event_type is EventType.SKILL_ACTIVATED]
    assert activated.attributes["tools"] == ["search_records", "get_record"]
    disclosed = [
        e.attributes["state_update"]["disclosed_tools"]
        for e in sink.events
        if e.event_type is EventType.NODE_COMPLETED and e.node_id == "llm_call"
    ]
    assert disclosed[0] == ["workspace_summary", "activate_skill"]
    # Content is still withheld: the question and the answer are not recorded.
    assert all("budget" not in str(e.model_dump()) for e in sink.events)


def test_a_scheduled_task_fires_once_per_due_time():
    agent = build_skill_agent(demo_config(), model=scripted_model())
    runner = TaskRunner(agent.invoke)
    start = NIGHTLY_ARCHIVE.first_fire

    assert runner.tick([NIGHTLY_ARCHIVE], start - timedelta(seconds=1)) == []
    first = runner.tick([NIGHTLY_ARCHIVE], start)
    assert first == [f"nightly-archive@{start.isoformat()}"]
    assert runner.tick([NIGHTLY_ARCHIVE], start + timedelta(hours=5)) == []
    assert len(runner.tick([NIGHTLY_ARCHIVE], start + timedelta(days=1))) == 1
    assert runner.fired[first[0]].data["activation_source"] == "scheduled"


def test_the_command_line_entry_point_records_into_the_given_directory(
    tmp_path, capsys
):
    assert main(["--dir", str(tmp_path)]) == 0

    assert len(JsonlRunStore(tmp_path).run_ids()) == 5
    assert "make inspector" in capsys.readouterr().err


def test_the_evaluation_runs_identical_cases_in_every_arm():
    results = skills_eval.run_evaluation()

    by_arm = {
        arm: [r.case_id for r in results if r.arm == arm] for arm in skills_eval.ARMS
    }
    assert set(by_arm) == {"traditional", "eager", "explicit", "progressive"}
    assert len({tuple(cases) for cases in by_arm.values()}) == 1
    assert len(by_arm["eager"]) == 4
    assert all(r.completed and r.tools_correct for r in results)
    assert all(r.input_tokens is None for r in results)


def test_the_evaluation_reports_the_extra_model_call_progressive_costs():
    table = skills_eval.aggregate(skills_eval.run_evaluation())

    assert table["progressive"]["mean_model_calls"] == (
        table["eager"]["mean_model_calls"] + 1
    )
    assert table["eager"]["tool_errors"] == table["progressive"]["tool_errors"] == 1


def test_only_progressive_disclosure_pays_for_an_activation_call():
    """Naming the skill up front costs no extra model call; choosing it does."""
    table = skills_eval.aggregate(skills_eval.run_evaluation())

    assert (
        table["traditional"]["mean_model_calls"]
        == table["explicit"]["mean_model_calls"]
        == table["eager"]["mean_model_calls"]
    )


def test_the_traditional_arm_has_no_skill_text_and_binds_every_tool():
    results = skills_eval.run_evaluation(distractors=3)
    table = skills_eval.aggregate(results)

    assert table["traditional"]["max_tools_disclosed"] == 4 + 2 * 3
    assert (
        table["traditional"]["mean_system_chars"]
        < table["progressive"]["mean_system_chars"]
        < table["eager"]["mean_system_chars"]
    )
    assert not any(r.skills_activated for r in results if r.arm == "traditional")


def test_a_larger_catalogue_grows_the_eager_arms_and_not_the_explicit_one():
    small = skills_eval.aggregate(skills_eval.run_evaluation())
    large = skills_eval.aggregate(skills_eval.run_evaluation(distractors=6))

    for arm in ("traditional", "eager"):
        assert (
            large[arm]["mean_tool_schema_chars"] > small[arm]["mean_tool_schema_chars"]
        )
    assert (
        large["explicit"]["mean_tool_schema_chars"]
        == small["explicit"]["mean_tool_schema_chars"]
    )
    assert (
        large["explicit"]["max_tools_disclosed"]
        == small["explicit"]["max_tools_disclosed"]
    )
    assert all(
        r.completed and r.tools_correct
        for r in skills_eval.run_evaluation(distractors=6)
    )


def test_a_distractor_tool_call_counts_as_a_wrong_selection():
    assert "search_contacts" not in skills_eval.REAL_TOOLS


def test_an_unknown_arm_is_refused():
    with pytest.raises(ValueError, match="Unknown arm"):
        skills_eval.run_evaluation(arms=("lazy",))


def test_the_command_line_selects_arms_and_catalogue_size(capsys):
    assert skills_eval.main(["--arms", "explicit", "--distractors", "2"]) == 0
    report = capsys.readouterr().out

    assert "Catalogue: 4 skills, 8 tools" in report
    assert "| explicit |" in report
    assert "| eager |" not in report


def test_the_report_says_when_its_numbers_come_from_a_script(capsys):
    assert skills_eval.main([]) == 0
    report = capsys.readouterr().out
    assert "SCRIPTED model" in report
    assert "not reported" in report

    assert skills_eval.main(["--json"]) == 0
    assert '"case_id": "lookup-owner"' in capsys.readouterr().out
