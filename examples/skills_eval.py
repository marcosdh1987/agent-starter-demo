"""Compare four ways of giving an agent its tools, on the same cases.

Four arms, one graph:

- **traditional** — no skills at all. Every tool is bound from the first step
  and the prompt carries no skill instructions. The plain tool loop.
- **eager** — every skill pinned on. All instructions are in the prompt and all
  tools are bound from the first step: the agent with everything loaded.
- **explicit** — the caller names the skill the case belongs to, as
  ``run_with_skills`` does. Only that skill's instructions and tools are
  loaded, and the model does not have to choose.
- **progressive** — only the catalogue and the base tools at first; the model
  activates a skill to get its instructions and tools.

Every arm runs the evaluation cases the skills ship in ``evals/evals.json``,
through the same graph, tools, gate and store, so the only thing that differs
is what the model is shown. Every number is read off the run's execution
events, the same ones the inspector shows.

``--distractors N`` adds N irrelevant skills with two tools each, to see how
each arm holds up as the catalogue grows. The shipped catalogue is 2 skills
and 4 tools; ``--distractors 12`` makes it 14 skills and 28 tools.

What it measures, per case and per arm:

==================  ========================================================
task completion     the run did not escalate and the answer contains every
                    expected substring
tool selection      every expected tool was called and no forbidden one
tokens              as the provider reported them, or "not reported"
latency             the run's recorded duration
failure behaviour   tool errors, and whether the answer still says so
model / tool calls  counted from events
==================  ========================================================

Read the mode line of the report before reading the table. With the default
**scripted** model, completion and tool selection are properties of the script,
not of a model, and there are no tokens: that run only proves the harness and
shows the structural cost of each arm (prompt and tool-schema size, extra model
calls). Whether skills help a real model is answered only by::

    make skills-eval LIVE=1 REPEAT=5     # the provider configured in .env
    make skills-eval LIVE=1 DISTRACTORS=12
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from skills_agent import (
    ModelStats,
    build_skill_agent,
    demo_config,
    scripted_model,
)

from agent_starter_demo.application.skill_service import skill_requests
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.execution.events import EventStatus, EventType
from agent_starter_demo.domain.execution.projection import summarize
from agent_starter_demo.domain.skills.activation import ActivationSource
from agent_starter_demo.infrastructure.graph.skills import CONTROL_TOOLS

if TYPE_CHECKING:
    from agent_starter_demo.domain.execution.events import ExecutionEvent
    from agent_starter_demo.domain.skills.spec import SkillEvalCase

ARMS = ("traditional", "eager", "explicit", "progressive")
REAL_TOOLS = frozenset(
    {"workspace_summary", "search_records", "get_record", "update_record_status"}
)


class MemorySink:
    """An ``EventSink`` that keeps one run's events in memory."""

    def __init__(self) -> None:
        self.events: list[ExecutionEvent] = []

    def append(self, event: ExecutionEvent) -> None:
        self.events.append(event)

    def save_topology(self, topology: Any) -> None:
        """Nothing to keep: the comparison needs events, not the layout."""


def _disclosed_count(event: ExecutionEvent) -> int:
    """How many tools one model call was bound to, as the node recorded it."""
    update = event.attributes.get("state_update")
    tools = update.get("disclosed_tools") if isinstance(update, dict) else None
    return len(tools) if isinstance(tools, list) else 0


@dataclass(frozen=True)
class CaseResult:
    """One case in one arm, measured from its events."""

    arm: str
    skill: str
    case_id: str
    completed: bool
    tools_correct: bool
    tools_called: tuple[str, ...]
    skills_activated: tuple[str, ...]
    model_calls: int
    tool_calls: int
    tool_errors: int
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: float | None
    max_tools_disclosed: int
    system_chars: int | None
    tool_schema_chars: int | None
    answer: str


def run_case(
    arm: str,
    skill: str,
    case: SkillEvalCase,
    *,
    live: bool,
    distractors: int = 0,
) -> CaseResult:
    """Run one case in one arm on a fresh agent and store."""
    sink = MemorySink()
    stats = None if live else ModelStats()
    agent = build_skill_agent(
        AgentConfig() if live else demo_config(f"skills-eval-{arm}"),
        model=None if live else scripted_model(stats),
        sink=sink,
        disclosure="eager" if arm == "eager" else "progressive",
        use_skills=arm != "traditional",
        distractors=distractors,
    )
    extra_state = None
    if arm == "explicit":
        requests = skill_requests(agent.skills, [skill], ActivationSource.MANUAL)
        extra_state = {"skill_requests": requests}
    result = agent.service.run(case.prompt, extra_state=extra_state)
    answer = str(result)
    summary = summarize(sink.events)

    tool_events = [
        event
        for event in sink.events
        if event.event_type is EventType.TOOL_RESULT and event.tool not in CONTROL_TOOLS
    ]
    called = tuple(str(event.tool) for event in tool_events)
    disclosed = [
        _disclosed_count(event)
        for event in sink.events
        if event.event_type is EventType.NODE_COMPLETED and event.node_id == "llm_call"
    ]
    usage = summary.usage
    lowered = answer.lower()
    return CaseResult(
        arm=arm,
        skill=skill,
        case_id=case.case_id,
        completed=(
            summary.status is EventStatus.OK
            and not result.escalated
            and all(text.lower() in lowered for text in case.expected_output)
        ),
        tools_correct=(
            set(case.expected_tools) <= set(called)
            and not set(case.forbidden_tools) & set(called)
            # A distractor's tool is never right for a shipped case.
            and set(called) <= REAL_TOOLS
        ),
        tools_called=called,
        skills_activated=tuple(
            str(event.skill)
            for event in sink.events
            if event.event_type is EventType.SKILL_ACTIVATED
        ),
        model_calls=sum(
            event.event_type is EventType.MODEL_RESPONSE for event in sink.events
        ),
        tool_calls=len(tool_events),
        tool_errors=sum(event.status is EventStatus.ERROR for event in tool_events),
        input_tokens=usage.input_tokens if usage else None,
        output_tokens=usage.output_tokens if usage else None,
        latency_ms=summary.duration_ms,
        max_tools_disclosed=max(disclosed, default=0),
        system_chars=stats.system_chars if stats else None,
        tool_schema_chars=stats.tool_schema_chars if stats else None,
        answer=answer,
    )


def run_evaluation(
    *,
    live: bool = False,
    repeat: int = 1,
    distractors: int = 0,
    arms: tuple[str, ...] = ARMS,
) -> list[CaseResult]:
    """Run every shipped case in every arm, ``repeat`` times each."""
    unknown = sorted(set(arms) - set(ARMS))
    if unknown:
        raise ValueError(f"Unknown arm(s): {', '.join(unknown)}.")
    cases = [
        (spec.name, case)
        for spec in build_skill_agent(
            demo_config(), model=scripted_model()
        ).skills.specs()
        for case in spec.eval_cases
    ]
    return [
        run_case(arm, skill, case, live=live, distractors=distractors)
        for _ in range(repeat)
        for skill, case in cases
        for arm in arms
    ]


def _mean(values: list[Any]) -> float | None:
    reported = [value for value in values if value is not None]
    return statistics.fmean(reported) if reported else None


def _cell(value: float | None, digits: int = 0) -> str:
    return "not reported" if value is None else f"{value:.{digits}f}"


def aggregate(results: list[CaseResult]) -> dict[str, dict[str, Any]]:
    """Fold results into one row per arm."""
    table: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        rows = [result for result in results if result.arm == arm]
        if not rows:
            continue
        table[arm] = {
            "runs": len(rows),
            "completion_rate": statistics.fmean(row.completed for row in rows),
            "tool_selection_rate": statistics.fmean(row.tools_correct for row in rows),
            "mean_model_calls": statistics.fmean(row.model_calls for row in rows),
            "mean_tool_calls": statistics.fmean(row.tool_calls for row in rows),
            "tool_errors": sum(row.tool_errors for row in rows),
            "mean_input_tokens": _mean([row.input_tokens for row in rows]),
            "mean_output_tokens": _mean([row.output_tokens for row in rows]),
            "mean_latency_ms": _mean([row.latency_ms for row in rows]),
            "max_tools_disclosed": max(row.max_tools_disclosed for row in rows),
            "mean_system_chars": _mean([row.system_chars for row in rows]),
            "mean_tool_schema_chars": _mean([row.tool_schema_chars for row in rows]),
        }
    return table


def render(
    results: list[CaseResult], *, live: bool, repeat: int, distractors: int = 0
) -> str:
    """Render the report as Markdown."""
    mode = (
        "live provider"
        if live
        else "SCRIPTED model — completion and tool selection reflect the script, "
        "not a model; tokens are not reported. Structural columns only are "
        "meaningful."
    )
    lines = [
        "# Traditional tools vs eager, explicit and progressive skills",
        "",
        f"Mode: {mode}",
        f"Repeats per case: {repeat}",
        f"Catalogue: {2 + distractors} skills, {4 + 2 * distractors} tools",
        "",
        "| Arm | Runs | Completion | Tool selection | Model calls | Tool calls "
        "| Tool errors | Input tokens | Output tokens | Latency ms "
        "| Max tools shown | System chars/run | Tool-schema chars/run |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, row in aggregate(results).items():
        lines.append(
            f"| {arm} | {row['runs']} | {row['completion_rate']:.0%} "
            f"| {row['tool_selection_rate']:.0%} | {row['mean_model_calls']:.2f} "
            f"| {row['mean_tool_calls']:.2f} | {row['tool_errors']} "
            f"| {_cell(row['mean_input_tokens'])} | {_cell(row['mean_output_tokens'])} "
            f"| {_cell(row['mean_latency_ms'], 1)} | {row['max_tools_disclosed']} "
            f"| {_cell(row['mean_system_chars'])} "
            f"| {_cell(row['mean_tool_schema_chars'])} |"
        )
    lines += [
        "",
        "| Case | Arm | Completed | Tools correct | Tools called | Skills activated |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row.case_id} | {row.arm} | {'yes' if row.completed else 'NO'} "
        f"| {'yes' if row.tools_correct else 'NO'} | {', '.join(row.tools_called)} "
        f"| {', '.join(row.skills_activated)} |"
        for row in results
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="Use the provider in .env.")
    parser.add_argument("--repeat", type=int, default=1, help="Runs per case and arm.")
    parser.add_argument("--json", action="store_true", help="Emit raw results as JSON.")
    parser.add_argument(
        "--distractors",
        type=int,
        default=0,
        help="Irrelevant skills to add, with two tools each.",
    )
    parser.add_argument(
        "--arms", default=",".join(ARMS), help="Comma-separated arms to run."
    )
    args = parser.parse_args(argv)
    results = run_evaluation(
        live=args.live,
        repeat=args.repeat,
        distractors=args.distractors,
        arms=tuple(arm.strip() for arm in args.arms.split(",") if arm.strip()),
    )
    if args.json:
        json.dump([asdict(row) for row in results], sys.stdout, indent=2)
        print()
    else:
        print(
            render(
                results,
                live=args.live,
                repeat=args.repeat,
                distractors=args.distractors,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
