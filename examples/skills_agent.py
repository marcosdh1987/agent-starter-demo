"""A tool-loop agent that acquires expertise through runtime skills.

The proof of concept for ``docs/runtime-skills.md``. One agent, two skills
loaded from ``examples/runtime_skills/`` in the open Agent Skills format:

- ``record-lookup`` grants ``search_records`` and ``get_record``.
- ``record-maintenance`` grants the same two **and** ``update_record_status``,
  and needs the ``records:write`` permission.

So two tools are shared between the skills, one is specific to a skill, and one
(``workspace_summary``) is a base tool available with no skill at all.

The demo records five runs, each showing one way a skill becomes active — or
fails to:

1. **Automatic.** The model picks ``record-lookup`` from the catalogue.
2. **Explicit.** A caller names ``record-maintenance`` on ``run_with_skills``.
3. **Refused.** The model calls ``update_record_status`` with no skill granting
   it. The call is blocked in code and the record is untouched.
4. **Scheduled.** A task fires and activates a skill; a second tick at the same
   time does not fire it again.
5. **Event-driven.** A trigger activates a skill through the same capability.

As in ``inspector_demo.py``, the chat model is **scripted** so this needs no
API key; the graph, the gate, the registry, the loader, the service contract
and the recorder are the real ones. ``--live`` uses the provider in ``.env``.

Run it::

    make skills-demo      # record the five runs
    make inspector        # open http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool, tool
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.application.capability_service import (
    CapabilityRegistry,
    build_default_registry,
)
from agent_starter_demo.application.skill_registry import SkillRegistry
from agent_starter_demo.application.skill_service import register_skill_capabilities
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.execution.redaction import CaptureMode
from agent_starter_demo.domain.service_contract import CapabilityRequest
from agent_starter_demo.domain.skills.activation import SkillGrants
from agent_starter_demo.domain.skills.spec import SkillSpec
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.conversation import LangGraphConversationStore
from agent_starter_demo.infrastructure.graph.skills import build_skill_graph
from agent_starter_demo.infrastructure.inspector import (
    JsonlRunStore,
    RecordingGraphRunner,
    configuration_fingerprint,
)
from agent_starter_demo.infrastructure.observability import NullTracer
from agent_starter_demo.infrastructure.skills.loader import register_skills

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SKILLS_DIR = Path(__file__).resolve().parent / "runtime_skills"
WRITE_PERMISSION = "records:write"
_LLM_BINDING = "agent_starter_demo.infrastructure.graph.nodes.build_llm"


# ---------------------------------------------------------------------------
# The tools: a small in-memory record workspace
# ---------------------------------------------------------------------------


class RecordStore:
    """The data the tools act on. One per agent, so runs do not share state."""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, str]] = {
            "R-101": {
                "title": "Quarterly budget review",
                "owner": "Ana",
                "status": "open",
            },
            "R-102": {
                "title": "Office relocation plan",
                "owner": "Luis",
                "status": "open",
            },
            "R-103": {
                "title": "Vendor onboarding checklist",
                "owner": "Mei",
                "status": "open",
            },
        }
        # Updating this record times out, to show failure behaviour.
        self.unavailable = frozenset({"R-102"})
        self.updates: list[tuple[str, str]] = []


def build_tools(store: RecordStore) -> list[Any]:
    """Build the four tools over one store. Every one returns an envelope."""

    @tool
    def workspace_summary() -> str:
        """Count the records in the workspace by status. Use for an overview. Do not use it to find or read a specific record."""
        counts: dict[str, int] = {}
        for record in store.records.values():
            counts[record["status"]] = counts.get(record["status"], 0) + 1
        return ToolResultEnvelope.ok(
            f"{len(store.records)} records.", {"by_status": counts}
        ).model_dump_json()

    @tool
    def search_records(query: str) -> str:
        """Search record titles for a word or phrase. Input: key terms, e.g. "budget". Returns matching record ids and titles; it does not return the record body."""
        needle = query.strip().lower()
        matches = [
            {"record_id": record_id, "title": record["title"]}
            for record_id, record in store.records.items()
            if needle
            and (needle in record["title"].lower() or needle == record_id.lower())
        ]
        if not matches:
            return ToolResultEnvelope.empty(
                f"No record matches {query!r}.", attempted=f"search_records({query!r})"
            ).model_dump_json()
        return ToolResultEnvelope.ok(
            f"{len(matches)} match(es).", {"matches": matches}
        ).model_dump_json()

    @tool
    def get_record(record_id: str) -> str:
        """Read one record in full by id. Input: a record id, e.g. "R-101". Do not use it to search; use search_records first."""
        record = store.records.get(record_id)
        if record is None:
            return ToolResultEnvelope.empty(
                f"No record {record_id!r}.", attempted=f"get_record({record_id!r})"
            ).model_dump_json()
        return ToolResultEnvelope.ok(
            f"Read {record_id}.", {"record_id": record_id, **record}
        ).model_dump_json()

    @tool
    def update_record_status(record_id: str, status: str) -> str:
        """Change one record's status. Input: a record id and one of open, closed, archived. This writes data; use it only when the user asked for the change."""
        attempted = f"update_record_status({record_id!r}, {status!r})"
        if status not in {"open", "closed", "archived"}:
            return ToolResultEnvelope.failed(
                f"{status!r} is not a status.",
                category=ErrorCategory.VALIDATION,
                attempted=attempted,
            ).model_dump_json()
        if record_id not in store.records:
            return ToolResultEnvelope.empty(
                f"No record {record_id!r}.", attempted=attempted
            ).model_dump_json()
        if record_id in store.unavailable:
            return ToolResultEnvelope.failed(
                "The record store timed out.",
                category=ErrorCategory.TRANSIENT,
                attempted=attempted,
            ).model_dump_json()
        store.records[record_id]["status"] = status
        store.updates.append((record_id, status))
        return ToolResultEnvelope.ok(
            f"{record_id} is now {status}.", {"record_id": record_id, "status": status}
        ).model_dump_json()

    return [workspace_summary, search_records, get_record, update_record_status]


# ---------------------------------------------------------------------------
# A larger catalogue, for the evaluation
# ---------------------------------------------------------------------------

# Collections an office assistant might plausibly also cover. None of them
# holds anything a shipped evaluation case asks about: every one of their tools
# is a wrong answer, which is what makes them useful as noise.
_DISTRACTOR_TOPICS = (
    "contacts",
    "calendar",
    "notes",
    "glossary",
    "bookmarks",
    "reminders",
    "surveys",
    "announcements",
    "templates",
    "feedback",
    "minutes",
    "drafts",
)


def _empty_tool(name: str, description: str, argument: str) -> Any:
    """A tool that takes one string and always finds nothing."""

    def call(**arguments: Any) -> str:
        value = arguments.get(argument, "")
        return ToolResultEnvelope.empty(
            f"Nothing matches {value!r}.", attempted=f"{name}({value!r})"
        ).model_dump_json()

    return StructuredTool.from_function(
        func=call,
        name=name,
        description=description,
        args_schema={
            "type": "object",
            "properties": {argument: {"type": "string"}},
            "required": [argument],
        },
    )


def build_distractors(count: int) -> tuple[list[Any], list[SkillSpec]]:
    """Build ``count`` extra skills, each with two tools of its own.

    This is how the evaluation grows the catalogue without changing the task:
    the cases, the store and the four real tools stay the same, and only the
    amount of irrelevant material around them changes.
    """
    tools: list[Any] = []
    skills: list[SkillSpec] = []
    for index in range(count):
        topic = _DISTRACTOR_TOPICS[index % len(_DISTRACTOR_TOPICS)]
        round_number = index // len(_DISTRACTOR_TOPICS)
        if round_number:
            topic = f"{topic}_{round_number + 1}"
        label = topic.replace("_", " ")
        search, read = f"search_{topic}", f"get_{topic}_entry"
        tools += [
            _empty_tool(
                search,
                f"Search the {label} collection for a word or phrase. Input: key "
                f"terms. Returns matching entry ids. Not for records.",
                "query",
            ),
            _empty_tool(
                read,
                f"Read one entry of the {label} collection by id. Input: an entry "
                f"id. Do not use it to search; use {search} first.",
                "entry_id",
            ),
        ]
        skills.append(
            SkillSpec(
                name=f"{topic.replace('_', '-')}-lookup",
                description=(
                    f"Find and read entries in the {label} collection. Use when "
                    f"the user asks about {label}. Not for workspace records."
                ),
                instructions=(
                    f"# {label.capitalize()} lookup\n\n"
                    f"Answer questions about {label} from the collection itself.\n\n"
                    f"1. Call `{search}` with the key terms of the question.\n"
                    "2. If nothing matches, say so plainly and stop.\n"
                    f"3. Call `{read}` on the best match to read it in full.\n"
                    "4. Answer in one or two sentences and cite the entry id.\n\n"
                    "Never guess an entry id."
                ),
                version="1.0.0",
                tools=(search, read),
            )
        )
    return tools, skills


# ---------------------------------------------------------------------------
# The scripted model
# ---------------------------------------------------------------------------

_STATUS_VERBS = {"close": "closed", "reopen": "open", "archive": "archived"}


@dataclass
class ModelStats:
    """What the scripted model was actually sent. Counted, not estimated."""

    calls: int = 0
    system_chars: int = 0
    tool_schema_chars: int = 0
    tools_bound: list[int] = field(default_factory=list)


def _answer(text: str) -> AIMessage:
    return AIMessage(
        text, response_metadata={"finish_reason": "stop", "model_name": "scripted"}
    )


def _call(tool_name: str, /, **arguments: Any) -> AIMessage:
    return AIMessage(
        "",
        tool_calls=[{"name": tool_name, "args": arguments, "id": uuid4().hex[:12]}],
        response_metadata={"finish_reason": "tool_calls", "model_name": "scripted"},
    )


class ScriptedSkillModel(BaseChatModel):
    """A deterministic model that behaves as a skill-following model would.

    It reads what a real model reads: the question, the tools it was bound to
    this step, and the tool results. It activates a skill when the tools it
    needs are missing and ``activate_skill`` is on offer, and otherwise calls
    the tools directly. A question containing "force" makes it call
    ``update_record_status`` whether or not it was offered — a model emitting a
    call to a tool it was never shown, which is the case the gate exists for.

    It demonstrates mechanism. It cannot say whether a real model selects
    better with skills; only ``skills_eval.py --live`` can.
    """

    bound: tuple[str, ...] = ()
    schema_chars: int = 0
    stats: Any = None

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedSkillModel:  # noqa: ARG002
        schemas = [convert_to_openai_tool(item) for item in tools]
        return self.model_copy(
            update={
                "bound": tuple(schema["function"]["name"] for schema in schemas),
                "schema_chars": len(json.dumps(schemas)),
            }
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,  # noqa: ARG002 - BaseChatModel's signature
        run_manager: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResult:
        if self.stats is not None:
            system = messages[0] if isinstance(messages[0], SystemMessage) else None
            self.stats.calls += 1
            self.stats.system_chars += len(str(system.content)) if system else 0
            self.stats.tool_schema_chars += self.schema_chars
            self.stats.tools_bound.append(len(self.bound))
        return ChatResult(generations=[ChatGeneration(message=self._decide(messages))])

    def _decide(self, messages: list[BaseMessage]) -> AIMessage:
        question = ""
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                question = str(message.content).lower()
                break
        verb = next((v for v in _STATUS_VERBS if v in question), None)
        wanted = "record-maintenance" if verb else "record-lookup"
        last = messages[-1]

        if isinstance(last, ToolMessage):
            return self._after_tool(last, verb, question)
        if "how many" in question:
            return _call("workspace_summary")
        if verb and "force" in question:
            return _call("update_record_status", record_id="R-101", status="closed")

        needed = {"search_records"} | ({"update_record_status"} if verb else set())
        if needed <= set(self.bound):
            return _call("search_records", query=self._query(question))
        if "activate_skill" in self.bound:
            return _call("activate_skill", name=wanted)
        return _answer("I have no skill available for that request.")

    def _after_tool(
        self, last: ToolMessage, verb: str | None, question: str
    ) -> AIMessage:
        result = json.loads(str(last.content))
        data = result.get("data") or {}
        if result.get("status") == "error":
            return _answer(f"Could not complete the request: {result.get('message')}")
        if last.name == "activate_skill":
            return _call("search_records", query=self._query(question))
        if last.name == "workspace_summary":
            return _answer(f"The workspace holds {data.get('by_status')}.")
        if last.name == "search_records":
            if result.get("status") == "empty":
                return _answer("No matching record was found.")
            record_id = data["matches"][0]["record_id"]
            if verb:
                return _call(
                    "update_record_status",
                    record_id=record_id,
                    status=_STATUS_VERBS[verb],
                )
            return _call("get_record", record_id=record_id)
        if last.name == "get_record":
            return _answer(
                f"{data.get('title')} is owned by {data.get('owner')} and is "
                f"{data.get('status')} [{data.get('record_id')}]."
            )
        if last.name == "update_record_status":
            return _answer(
                f"The record is now {data.get('status')} [{data.get('record_id')}]."
            )
        return _answer("Done.")

    @staticmethod
    def _query(question: str) -> str:
        match = re.search(r"r-\d+", question)
        if match:
            return match.group(0).upper()
        words = re.findall(r"[a-z]+", question)
        known = [word for word in words if word in {"budget", "relocation", "vendor"}]
        return known[0] if known else (words[-1] if words else "")

    @property
    def _llm_type(self) -> str:
        return "scripted-skills"


def scripted_model(stats: ModelStats | None = None) -> ScriptedSkillModel:
    """A fresh scripted model, optionally counting what it is sent."""
    return ScriptedSkillModel(stats=stats)


@contextmanager
def use_model(model: BaseChatModel | None) -> Iterator[None]:
    """Bind ``model`` where the graph builds its LLM; ``None`` keeps the real one."""
    if model is None:
        yield
        return
    with patch(_LLM_BINDING, return_value=model):
        yield


# ---------------------------------------------------------------------------
# Composition: registry, graph, service, capabilities
# ---------------------------------------------------------------------------


@dataclass
class SkillAgent:
    """Everything the demo and its tests need a handle on."""

    store: RecordStore
    skills: SkillRegistry
    service: AgentService
    capabilities: CapabilityRegistry
    graph: Any

    def invoke(self, capability: str, **arguments: Any) -> ToolResultEnvelope:
        """Call one capability, the way HTTP, the CLI or a scheduler would."""
        return self.capabilities.invoke(
            CapabilityRequest(capability=capability, arguments=arguments)
        )


def demo_config(slug: str = "skills-demo") -> AgentConfig:
    """A configuration that needs no ``.env`` and no key."""
    return AgentConfig(
        _env_file=None,  # type: ignore[call-arg]
        model_provider="openai",
        model_name="",
        openai_api_key="demo-placeholder",
        agent_slug=slug,
        checkpointer="none",
    )


def build_skill_agent(
    config: AgentConfig,
    *,
    model: BaseChatModel | None = None,
    sink: Any = None,
    disclosure: str = "progressive",
    grant_write: bool = True,
    pinned: tuple[str, ...] = (),
    checkpointer: Any = None,
    use_skills: bool = True,
    distractors: int = 0,
) -> SkillAgent:
    """Wire one skill-aware agent. This is the composition a derived agent copies.

    ``grant_write=False`` builds the same agent without the ``records:write``
    permission: ``record-maintenance`` is then loaded, listed, and impossible
    to activate.

    The last two parameters exist for the evaluation. ``use_skills=False``
    registers no skill at all, so every tool is a base tool bound from the
    first step: the traditional tool loop, through the same graph.
    ``distractors`` adds that many irrelevant skills, with two tools each.
    """
    store = RecordStore()
    extra_tools, extra_skills = build_distractors(distractors)
    tools = [*build_tools(store), *extra_tools]
    skills = SkillRegistry(
        grants=SkillGrants(
            permissions=frozenset({WRITE_PERMISSION} if grant_write else ())
        ),
        available_tools=[item.name for item in tools],
    )
    if use_skills:
        register_skills(skills, SKILLS_DIR)
        for spec in extra_skills:
            skills.register(spec)

    with use_model(model):
        graph = build_skill_graph(
            config,
            tools,
            checkpointer=checkpointer,
            skills=skills,
            pinned=pinned,
            disclosure=disclosure,  # type: ignore[arg-type]
        )
    runner: Any = graph
    if sink is not None:
        runner = RecordingGraphRunner(
            graph,
            sink,
            agent_id=config.agent_slug,
            agent_version=config.agent_version,
            session_id=f"skills-{uuid4().hex[:8]}",
            configuration_version=configuration_fingerprint(config),
            capture=CaptureMode.PREVIEW,
        )
    service = AgentService(
        runner,
        tracer=NullTracer(),
        agent_name="Skills demo",
        max_iterations=config.max_iterations,
        session_id=f"skills-{uuid4().hex[:8]}",
        # With a checkpointer the graph stores every turn itself; the store is
        # how the service knows, and how a thread-less run's private thread is
        # discarded afterwards.
        conversation=(
            LangGraphConversationStore(graph) if checkpointer is not None else None
        ),
    )
    capabilities = build_default_registry(
        service, name=config.agent_slug, version=config.agent_version
    )
    register_skill_capabilities(capabilities, service, skills)
    return SkillAgent(store, skills, service, capabilities, graph)


# ---------------------------------------------------------------------------
# A scheduled task, standing in for ADR-0013's scheduler
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduledTask:
    """A capability to invoke on an interval. Decides *when*, never *what is allowed*."""

    task_id: str
    capability: str
    arguments: dict[str, Any]
    every: timedelta
    first_fire: datetime


class TaskRunner:
    """A deterministic stand-in for the scheduler ADR-0013 proposes.

    It exists so the demo can show a scheduled activation end to end without
    building T5. It keeps ADR-0013's two properties that matter here: a task is
    only a ``CapabilityRequest`` (so it is permission-checked like any other
    call), and the idempotency key is ``task_id + scheduled fire time`` (so a
    second tick at the same instant fires nothing). It has no persistence, no
    missed-run policy and no concurrency control; those are T5.
    """

    def __init__(self, invoke: Callable[..., ToolResultEnvelope]) -> None:
        self._invoke = invoke
        self.fired: dict[str, ToolResultEnvelope] = {}

    def tick(self, tasks: list[ScheduledTask], now: datetime) -> list[str]:
        """Fire every task whose latest due time has not fired. Returns the keys."""
        keys: list[str] = []
        for task in tasks:
            if now < task.first_fire:
                continue
            intervals = (now - task.first_fire) // task.every
            fire_time = task.first_fire + intervals * task.every
            key = f"{task.task_id}@{fire_time.isoformat()}"
            if key in self.fired:
                continue
            self.fired[key] = self._invoke(task.capability, **task.arguments)
            keys.append(key)
        return keys


NIGHTLY_ARCHIVE = ScheduledTask(
    task_id="nightly-archive",
    capability="run_with_skills",
    arguments={
        "question": "Archive the record about the budget.",
        "skills": ["record-maintenance"],
        "activation_source": "scheduled",
    },
    every=timedelta(days=1),
    first_fire=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
)


# ---------------------------------------------------------------------------
# The demo
# ---------------------------------------------------------------------------


def run_demo(directory: str, *, live: bool = False) -> list[tuple[str, str]]:
    """Record the five runs and return ``(label, outcome)`` pairs."""
    config = AgentConfig() if live else demo_config()
    model = None if live else scripted_model()
    agent = build_skill_agent(config, model=model, sink=JsonlRunStore(directory))
    outcomes: list[tuple[str, str]] = []

    def record(label: str, envelope: ToolResultEnvelope) -> None:
        outcomes.append((label, f"{envelope.status.value}: {envelope.message}"))

    record(
        "automatic",
        agent.invoke(
            "answer_question", question="Who owns the record about the budget?"
        ),
    )
    record(
        "explicit",
        agent.invoke(
            "run_with_skills",
            question="Close the record about vendor onboarding.",
            skills=["record-maintenance"],
        ),
    )
    record(
        "refused",
        agent.invoke(
            "run_with_skills",
            question="Force close a record right now.",
            skills=["record-lookup"],
        ),
    )
    runner = TaskRunner(agent.invoke)
    at = NIGHTLY_ARCHIVE.first_fire + timedelta(minutes=1)
    fired = runner.tick([NIGHTLY_ARCHIVE], at)
    refired = runner.tick([NIGHTLY_ARCHIVE], at)
    record("scheduled", runner.fired[fired[0]])
    outcomes.append(("scheduled (same tick again)", f"fired {len(refired)} task(s)"))
    record(
        "event",
        agent.invoke(
            "run_with_skills",
            question="What is the state of record R-103?",
            skills=["record-lookup"],
            activation_source="event",
        ),
    )
    outcomes.append(("writes performed", str(agent.store.updates)))
    return outcomes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record the runtime-skills demo.")
    parser.add_argument(
        "--dir", default=None, help="Run store (default: INSPECTOR_DIR from .env)"
    )
    parser.add_argument(
        "--live", action="store_true", help="Use the configured provider instead."
    )
    args = parser.parse_args(argv)
    directory = args.dir or AgentConfig().inspector_dir
    for label, outcome in run_demo(directory, live=args.live):
        print(f"- {label}: {outcome}")
    print(f"\nRecorded under {directory}/. View with: make inspector", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
