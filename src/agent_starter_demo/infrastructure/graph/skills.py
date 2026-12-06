"""A tool loop whose instructions and tools arrive with the skill that needs them.

This is the opt-in, skill-aware variant of the default tool loop. It adds one
node and no new machinery: the model call, the routing on ``stop_reason``, the
safety valve, the policy guard and the escalation branch are the same nodes
every other shape uses, reached through the two hooks ``_build_nodes`` exposes.

Topology
--------
::

    START ─► begin_run ─► skills ─► llm_call ──[stop_reason]──┬─ tool_use ──► tools ──► llm_call
                            │                                 ├─ end_turn ──► END
                            └─ activation refused ──► END     └─ max_tokens / refusal ──► escalate ──► END

What each piece does:

- ``skills`` resolves who is active for this run — pinned, carried over on the
  thread, requested by the caller — through ``SkillRegistry.activate``, and
  writes the result to state.
- Before every model call, the prompt gains the catalogue of skills on offer
  and the full instructions of the active ones, and the model is bound to the
  base tools plus the tools those skills grant. Nothing else is shown.
- Before any tool runs, the call is checked against the same grants. This is
  the control. A model can emit a call to a tool it was never shown; hiding the
  tool does not stop that, and this does.

``disclosure="eager"`` pins every skill on, so every instruction and every tool
is loaded from the first step. It exists to be the baseline an evaluation
compares against: same graph, same tools, same gate, only the disclosure
differs.

Why the instructions go in the system prompt rather than in the tool result of
``activate_skill``: state is the single source of truth for what is active, so
a deactivated skill really leaves the context, and transcript trimming cannot
silently drop a skill that is still granting tools. The cost is that an
activation changes the cached prefix once. See ``docs/runtime-skills.md``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Final, Literal

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from agent_starter_demo.application.skill_registry import (
    SkillActivationError,
    UnknownSkillError,
)
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.policy.preconditions import HookOutcome
from agent_starter_demo.domain.skills.activation import (
    ActivationSource,
    SkillActivation,
    authorize_tool_call,
    disclosed_tools,
)
from agent_starter_demo.domain.skills.disclosure import (
    render_active_skills,
    render_catalog,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.graph.nodes import ModelRequest, _build_nodes
from agent_starter_demo.infrastructure.graph.state import AgentState
from agent_starter_demo.infrastructure.tools.providers import resolve_tools
from agent_starter_demo.infrastructure.tools.scoped import tool_name

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_starter_demo.application.skill_registry import SkillRegistry
    from agent_starter_demo.domain.policy.preconditions import PolicyEngine
    from agent_starter_demo.domain.tools.choice import ToolChoice
    from agent_starter_demo.infrastructure.graph.hooks import FactExtractor
    from agent_starter_demo.infrastructure.graph.nodes import ToolRunner

logger = logging.getLogger(__name__)

Disclosure = Literal["progressive", "eager"]

ACTIVATE_SKILL: Final = "activate_skill"
READ_SKILL_RESOURCE: Final = "read_skill_resource"
SKILL_REFUSED: Final = "skill_refused"
"""``stop_reason`` of a run that ended because an activation was refused."""
CONTROL_TOOLS: Final = frozenset({ACTIVATE_SKILL, READ_SKILL_RESOURCE})

# Sources a caller may put on a request. `automatic` and `configured` describe
# decisions made elsewhere and cannot be claimed from outside.
_REQUESTABLE: Final = frozenset(
    {ActivationSource.MANUAL, ActivationSource.SCHEDULED, ActivationSource.EVENT}
)


class SkillAgentState(AgentState, total=False):
    """``AgentState`` plus what a skill-aware run tracks.

    Attributes
    ----------
    active_skills:
        Activation records in force. Checkpointed, so a thread keeps its
        skills across turns until one is released.
    skill_requests:
        Input. Explicit activations for this run: ``{"name", "source"}``.
    skill_releases:
        Input. Names to deactivate at the start of this run.
    skill_events:
        What the last node did about skills, as plain records. The inspector's
        recorder turns each into an execution event; the durable history is
        the event store, not this key.
    disclosed_tools:
        The tool names bound for the most recent model call.
    """

    active_skills: list[dict[str, Any]]
    skill_requests: list[dict[str, Any]]
    skill_releases: list[str]
    skill_events: list[dict[str, Any]]
    disclosed_tools: list[str]


class activate_skill(BaseModel):
    """Activate one skill from <available_skills> so its instructions and tools become available on your next step. Use when a task matches a skill's description. Do not call it for a skill that is already active."""

    name: str = Field(description="The skill name, exactly as listed.")


class read_skill_resource(BaseModel):
    """Read one reference file of an active skill. Use only for a file the skill's instructions list, and only when the task needs its detail."""

    skill: str = Field(description="The active skill that owns the file.")
    resource: str = Field(description="The file name, as the skill lists it.")


def _recorded(state: Any) -> list[SkillActivation]:
    """Read the activation records out of state, dropping malformed ones.

    These are claims, not grants: state can be written by anything that can
    update a thread. ``SkillRuntime._resolve`` is what turns a claim into a
    grant, and nothing authorises from this function's result directly.
    """
    records: list[SkillActivation] = []
    for raw in state.get("active_skills") or []:
        try:
            records.append(SkillActivation.from_state(raw))
        except (ValueError, TypeError, AttributeError):
            logger.warning("Ignoring a malformed skill activation record.")
    return records


def _tool_message(call: dict[str, Any], envelope: ToolResultEnvelope) -> ToolMessage:
    failed = envelope.error_category is not None
    return ToolMessage(
        content=envelope.model_dump_json(),
        tool_call_id=call.get("id", ""),
        name=call["name"],
        status="error" if failed else "success",
    )


def _activation_event(activation: SkillActivation, **extra: Any) -> dict[str, Any]:
    return {"type": "skill_activated", **activation.to_state(), **extra}


class SkillRuntime:
    """The three behaviours a skill-aware graph adds, over one registry.

    Kept as one object so the node that resolves activations, the shaper that
    discloses and the gate that authorises all read the same base toolset and
    the same registry. A disagreement between them would be a hole.
    """

    def __init__(
        self,
        skills: SkillRegistry,
        *,
        tools: Sequence[Any],
        base_tools: Sequence[str] | None = None,
        pinned: Sequence[str] = (),
        disclosure: Disclosure = "progressive",
    ) -> None:
        if disclosure not in ("progressive", "eager"):
            raise ValueError(f"Unknown disclosure mode '{disclosure}'.")
        self._skills = skills
        self._disclosure = disclosure
        self._tools_by_name = {tool_name(tool): tool for tool in tools}

        reserved = CONTROL_TOOLS & set(self._tools_by_name)
        if reserved:
            raise ValueError(
                f"Tool name(s) reserved for skill control: {', '.join(reserved)}."
            )
        unknown = sorted(skills.available_tools - set(self._tools_by_name))
        if unknown:
            raise ValueError(
                "The skill registry expects tools this graph was not given: "
                f"{', '.join(unknown)}."
            )

        skill_tools = skills.skill_tools()
        if base_tools is None:
            # A tool some skill grants is not a base tool unless the caller
            # says so. Defaulting the other way would disclose everything.
            base_tools = [
                name for name in self._tools_by_name if name not in skill_tools
            ]
        missing = sorted(set(base_tools) - set(self._tools_by_name))
        if missing:
            raise ValueError(f"Unknown base tool(s): {', '.join(missing)}.")
        self._base_tools = tuple(base_tools)

        names = skills.names() if disclosure == "eager" else tuple(pinned)
        # Resolved now so a pinned skill the deployment cannot activate stops
        # the build, not the first run.
        self._pinned = tuple(
            skills.activate(name, ActivationSource.CONFIGURED) for name in names
        )
        self._offerable = tuple(
            spec.name for spec in skills.specs() if self._may_auto_activate(spec.name)
        )

    def _may_auto_activate(self, name: str) -> bool:
        try:
            self._skills.activate(name, ActivationSource.AUTOMATIC)
        except ValueError:
            return False
        return True

    @property
    def base_tools(self) -> tuple[str, ...]:
        """Tools available with no skill active."""
        return self._base_tools

    def _approve(self, claim: SkillActivation) -> SkillActivation:
        """Turn one recorded claim into a grant, or raise.

        The grant is rebuilt from the registry: the version, digest and tools
        a record carries are never used. A ``configured`` claim holds only for
        a skill this graph actually pins, so neither a forged record nor a
        thread left over from an older configuration can keep one alive.

        Raises:
            ValueError: the skill is unknown, no longer allowed, or claims a
                pin this graph does not have.
        """
        if claim.source is ActivationSource.CONFIGURED and all(
            claim.name != pinned.name for pinned in self._pinned
        ):
            raise ValueError(f"skill '{claim.name}' is not pinned by this agent")
        return self._skills.activate(claim.name, claim.source)

    def _resolve(self, state: Any) -> list[SkillActivation]:
        """The grants in force, re-derived from the registry on every use.

        State says which skills *claim* to be active. Every claim is
        re-approved here, so writing a record into state — with any tool list,
        for any skill — grants exactly what the registry would have granted
        anyway, and nothing for a skill it would refuse.
        """
        grants: dict[str, SkillActivation] = {}
        for claim in _recorded(state):
            try:
                grants.setdefault(claim.name, self._approve(claim))
            except ValueError:
                logger.warning("Ignoring an unapproved skill record: %s", claim.name)
        return list(grants.values())

    # ------------------------------------------------------------------
    # Node: skills
    # ------------------------------------------------------------------

    def begin(self, state: Any) -> dict[str, Any]:
        """Resolve the activations in force for this run.

        Order: pinned, then what the thread already had, then releases, then
        this run's requests. Every one goes through ``SkillRegistry.activate``,
        so a skill that stopped being allowed between turns stops being active.

        A request or release that cannot be honoured does not raise. It ends
        the run as escalated with ``stop_reason="skill_refused"``: the caller
        asked for a skill, so answering without it would be a different run
        than the one requested. Not raising also matters on a checkpointed
        thread, where an exception here would leave the bad input in the
        checkpoint and fail every later run the same way.
        """
        events: list[dict[str, Any]] = [
            {
                "type": "skills_available",
                "disclosure": self._disclosure,
                "skills": [
                    {
                        "name": spec.name,
                        "version": spec.version,
                        "digest": spec.digest,
                        "tools": list(spec.tools),
                    }
                    for spec in self._skills.specs()
                ],
                "base_tools": list(self._base_tools),
            }
        ]
        refusals: list[str] = []
        active: dict[str, SkillActivation] = {}
        for activation in self._pinned:
            active[activation.name] = activation
            events.append(_activation_event(activation))

        for previous in _recorded(state):
            if previous.name in active:
                continue
            try:
                # Re-approved, so a revoked permission or a new revision is
                # picked up; the original source is kept, because that is
                # still how the skill came to be active.
                current = self._approve(previous)
            except ValueError as exc:
                events.append(
                    {
                        "type": "skill_deactivated",
                        "name": previous.name,
                        "reason": f"no longer allowed: {exc}",
                    }
                )
                continue
            active[current.name] = current
            events.append(_activation_event(current, carried_over=True))

        for name in state.get("skill_releases") or []:
            if any(name == pinned.name for pinned in self._pinned):
                refusals.append(f"Skill '{name}' is pinned and cannot be released.")
                events.append(
                    {"type": "skill_denied", "name": name, "reason": refusals[-1]}
                )
            elif active.pop(name, None) is not None:
                events.append(
                    {"type": "skill_deactivated", "name": name, "reason": "released"}
                )

        for request in state.get("skill_requests") or []:
            name = str(request.get("name", "")) if isinstance(request, dict) else ""
            try:
                source = ActivationSource(request.get("source", "manual"))
                if source not in _REQUESTABLE:
                    raise SkillActivationError(
                        f"A request cannot declare activation source '{source.value}'.",
                        category=ErrorCategory.PERMISSION,
                    )
                activation = self._skills.activate(name, source)
            except (ValueError, AttributeError) as exc:
                refusals.append(str(exc))
                events.append(
                    {"type": "skill_denied", "name": name, "reason": str(exc)}
                )
                continue
            active[activation.name] = activation
            events.append(_activation_event(activation))

        update: dict[str, Any] = {
            "active_skills": [item.to_state() for item in active.values()],
            "skill_events": events,
            # Consumed. A checkpointed thread must not replay them next turn.
            "skill_requests": [],
            "skill_releases": [],
        }
        if refusals:
            update["escalated"] = True
            update["stop_reason"] = SKILL_REFUSED
            update["messages"] = [
                AIMessage(
                    "This request was not run: " + " ".join(refusals),
                    response_metadata={"finish_reason": "stop"},
                )
            ]
        return update

    @staticmethod
    def route_after_begin(state: Any) -> str:
        """End the run when an activation was refused; otherwise call the model."""
        return END if state.get("stop_reason") == SKILL_REFUSED else "llm_call"

    # ------------------------------------------------------------------
    # Hook: shape the model request
    # ------------------------------------------------------------------

    def shape(self, state: Any, system_prompt: str, _tools: list[Any]) -> ModelRequest:
        """Build the prompt and toolset for one model call from state."""
        active = self._resolve(state)
        active_names = {item.name for item in active}
        specs = [self._skills.get(item.name) for item in active]

        selected: list[Any] = [
            self._tools_by_name[name]
            for name in disclosed_tools(self._base_tools, active)
            if name in self._tools_by_name
        ]
        sections = [system_prompt]
        if self._disclosure == "progressive":
            on_offer = [
                self._skills.get(name)
                for name in self._offerable
                if name not in active_names
            ]
            if on_offer:
                sections.append(render_catalog(on_offer))
                selected.append(activate_skill)
        if specs:
            sections.append(render_active_skills(specs))
            if any(spec.resources for spec in specs):
                selected.append(read_skill_resource)

        return ModelRequest(
            system_prompt="\n\n".join(section for section in sections if section),
            tools=selected,
            state_update={"disclosed_tools": [tool_name(tool) for tool in selected]},
        )

    # ------------------------------------------------------------------
    # Hook: gate the tool runner
    # ------------------------------------------------------------------

    def wrap(self, runner: ToolRunner) -> ToolRunner:
        """Return ``runner`` behind the skill gate."""

        def gated(state: dict[str, Any]) -> Any:
            messages = state.get("messages", [])
            last = messages[-1] if messages else None
            calls = list(getattr(last, "tool_calls", []) or [])
            if not calls:
                # Fail closed. The runner would look further back for an
                # older message's tool calls and run those ungated.
                return {"messages": []}

            # Grants as they stood when the model made these calls. A skill
            # activated in this step grants nothing until the next one.
            # Re-derived from the registry, never read from state.
            active = self._resolve(state)
            now_active = {item.name: item for item in active}
            own: list[ToolMessage] = []
            events: list[dict[str, Any]] = []
            survivors: list[dict[str, Any]] = []

            for call in calls:
                name = call["name"]
                arguments = call.get("args") or {}
                if name == ACTIVATE_SKILL:
                    own.append(
                        _tool_message(
                            call, self._activate(arguments, now_active, events)
                        )
                    )
                elif name == READ_SKILL_RESOURCE:
                    own.append(_tool_message(call, self._read(arguments, active)))
                else:
                    decision = authorize_tool_call(
                        name,
                        base_tools=self._base_tools,
                        active=active,
                        owners=self._skills.owners_of(name),
                    )
                    if decision.outcome is HookOutcome.DENY:
                        logger.info(
                            "Skill gate blocked '%s': %s", name, decision.reason
                        )
                        own.append(
                            _tool_message(
                                call,
                                ToolResultEnvelope.failed(
                                    decision.reason,
                                    category=decision.category,
                                    attempted=name,
                                    detail={"blocked_by": "skill_gate"},
                                ),
                            )
                        )
                    else:
                        survivors.append(call)

            update: dict[str, Any] = {}
            ran: list[Any] = []
            if survivors:
                assert last is not None  # there were calls, so there is a message
                surviving = last.model_copy(update={"tool_calls": survivors})
                result = runner({**state, "messages": [*messages[:-1], surviving]})
                if isinstance(result, dict):
                    update = {k: v for k, v in result.items() if k != "messages"}
                    ran = list(result.get("messages") or [])
                else:
                    ran = list(result)
            update["messages"] = [*own, *ran]
            if events:
                update["skill_events"] = events
                update["active_skills"] = [
                    item.to_state() for item in now_active.values()
                ]
            return update

        return gated

    def _activate(
        self,
        arguments: dict[str, Any],
        now_active: dict[str, SkillActivation],
        events: list[dict[str, Any]],
    ) -> ToolResultEnvelope:
        name = str(arguments.get("name", ""))
        if name in now_active:
            return ToolResultEnvelope.ok(
                f"Skill '{name}' is already active.",
                {"skill": name, "already_active": True},
            )
        try:
            activation = self._skills.activate(name, ActivationSource.AUTOMATIC)
        except UnknownSkillError as exc:
            return ToolResultEnvelope.failed(
                str(exc), category=ErrorCategory.VALIDATION, attempted=ACTIVATE_SKILL
            )
        except SkillActivationError as exc:
            events.append({"type": "skill_denied", "name": name, "reason": str(exc)})
            return ToolResultEnvelope.failed(
                str(exc),
                category=exc.category,
                attempted=ACTIVATE_SKILL,
                detail={"blocked_by": "skill_gate"},
            )
        now_active[name] = activation
        events.append(_activation_event(activation))
        return ToolResultEnvelope.ok(
            f"Skill '{name}' is active. Its instructions are in your system "
            "context from your next step.",
            {
                "skill": name,
                "version": activation.version,
                "tools_now_available": list(activation.tools),
            },
        )

    def _read(
        self, arguments: dict[str, Any], active: list[SkillActivation]
    ) -> ToolResultEnvelope:
        skill = str(arguments.get("skill", ""))
        resource = str(arguments.get("resource", ""))
        attempted = f"{READ_SKILL_RESOURCE}({skill}/{resource})"
        if skill not in {item.name for item in active}:
            return ToolResultEnvelope.failed(
                f"Skill '{skill}' is not active, so its files cannot be read.",
                category=ErrorCategory.PERMISSION,
                attempted=attempted,
                detail={"blocked_by": "skill_gate"},
            )
        try:
            content = self._skills.read_resource(skill, resource)
        except ValueError as exc:
            return ToolResultEnvelope.failed(
                str(exc), category=ErrorCategory.VALIDATION, attempted=attempted
            )
        return ToolResultEnvelope.ok(
            f"Read {resource}.",
            {
                "content": (
                    f'<skill_resource skill="{skill}" name="{resource}">\n'
                    f"{content}\n</skill_resource>"
                )
            },
        )


def build_skill_graph(
    config: AgentConfig | None = None,
    tools: list[Any] | None = None,
    checkpointer: Any = None,
    *,
    skills: SkillRegistry,
    base_tools: Sequence[str] | None = None,
    pinned: Sequence[str] = (),
    disclosure: Disclosure = "progressive",
    policy: PolicyEngine | None = None,
    facts_from_state: FactExtractor | None = None,
    tool_choice: ToolChoice | None = None,
) -> Any:
    """Build and compile the skill-aware tool loop.

    Parameters
    ----------
    config, tools, checkpointer, policy, facts_from_state, tool_choice:
        As for ``build_graph``. ``tools`` must hold **every** tool, including
        the ones only a skill grants: the tool node needs them to execute a
        call once it is authorised.
    skills:
        The registry of skills on offer and the grants activations are checked
        against.
    base_tools:
        Names of the tools available with no skill active. Defaults to every
        tool no skill lists.
    pinned:
        Skills active on every run (source ``configured``).
    disclosure:
        ``"progressive"`` (default) or ``"eager"`` — see the module docstring.

    Raises:
        ValueError: on an inconsistent toolset, or a pinned skill the
            deployment cannot activate.
    """
    if config is None:
        config = AgentConfig()
    resolved = resolve_tools(tools, config)
    runtime = SkillRuntime(
        skills,
        tools=resolved,
        base_tools=base_tools,
        pinned=pinned,
        disclosure=disclosure,
    )

    (
        begin_run,
        llm_call,
        execute_tools,
        _reflect,
        escalate,
        route_after_llm,
        _route_after_reflect,
    ) = _build_nodes(
        config,
        resolved,
        policy=policy,
        facts_from_state=facts_from_state,
        tool_choice=tool_choice,
        shape_request=runtime.shape,
        wrap_tools=runtime.wrap,
    )

    graph = StateGraph(SkillAgentState)
    graph.add_node("begin_run", begin_run)
    graph.add_node("skills", runtime.begin)
    # `input_schema` is load-bearing. LangGraph gives a node only the keys of
    # the type its first parameter is annotated with, and the shared nodes are
    # annotated `AgentState` — so without this the shaper and the gate would be
    # handed a state with `active_skills` silently filtered out, and every
    # skill tool would be refused however many skills were active.
    graph.add_node("llm_call", llm_call, input_schema=SkillAgentState)
    graph.add_node("tools", execute_tools, input_schema=SkillAgentState)
    graph.add_node("escalate", escalate)

    graph.add_edge(START, "begin_run")
    graph.add_edge("begin_run", "skills")
    # A refused activation ends the run here, before any model call.
    graph.add_conditional_edges(
        "skills", runtime.route_after_begin, {"llm_call": "llm_call", END: END}
    )
    graph.add_conditional_edges(
        "llm_call",
        route_after_llm,
        {
            "tools": "tools",
            "reflect": END,
            "escalate": "escalate",
            "llm_call": "llm_call",
        },
    )
    graph.add_edge("tools", "llm_call")
    graph.add_edge("escalate", END)

    compiled = graph.compile(checkpointer=checkpointer)
    logger.debug(
        "Skill graph compiled (skills=%d, disclosure=%s).",
        len(skills.names()),
        disclosure,
    )
    return compiled


__all__ = [
    "ACTIVATE_SKILL",
    "CONTROL_TOOLS",
    "READ_SKILL_RESOURCE",
    "SKILL_REFUSED",
    "SkillAgentState",
    "SkillRuntime",
    "build_skill_graph",
]
