"""Graph nodes: llm_call, execute_tools, reflect, and routing functions.

Graph topology
--------------
::

    START
      │
      ▼
    llm_call ──── route_after_llm ──► execute_tools ──► llm_call (loop)
                         │
                         ▼
                       reflect ──── route_after_reflect ──► llm_call (loop)
                                            │
                                            ▼
                                           END

- ``llm_call``       : Calls the LLM with the current messages + system prompt.
                       Increments the iteration counter.
- ``execute_tools``  : Runs any tool calls requested by the LLM.
- ``reflect``        : Asks the LLM to evaluate its own last answer.
- ``route_after_llm``: If the LLM requested tool calls → "tools".
                       Otherwise → "reflect".
- ``route_after_reflect``: If satisfied (DONE) or max iterations reached → END.
                            Otherwise → "llm_call" with feedback appended.

Nodes are plain functions - they receive the current :class:`AgentState` dict
and return a partial update dict.  LangGraph merges the update with the
existing state using the registered reducers.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, cast

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END
from langgraph.prebuilt import ToolNode

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.orchestration.loop import (
    LoopAction,
    SafetyValve,
    StopReason,
    next_action,
    normalize_stop_reason,
)
from agent_starter_demo.domain.reflection import (
    ReflectionVerdict,
    build_feedback,
    parse_verdict,
    should_stop,
)
from agent_starter_demo.domain.tools.catalog import (
    SelectionQuality,
    assess_toolset_size,
)
from agent_starter_demo.domain.tools.choice import ToolChoice, ToolChoiceMode
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ToolResultEnvelope,
    categorise_exception,
)
from agent_starter_demo.infrastructure.graph.hooks import (
    FactExtractor,
    GuardedToolNode,
    envelope_facts,
)
from agent_starter_demo.infrastructure.graph.state import AgentState
from agent_starter_demo.infrastructure.model.llm import build_llm
from agent_starter_demo.infrastructure.prompts.loader import PromptLoader
from agent_starter_demo.infrastructure.tools.providers import resolve_tools
from agent_starter_demo.infrastructure.tools.sync_bridge import ensure_sync_invocable

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent_starter_demo.domain.policy.preconditions import PolicyEngine


def message_text(message: BaseMessage) -> str:
    """Return a message's textual content, whatever shape the provider used.

    OpenAI-style providers return a plain string, while Bedrock and Gemini
    return a list of content blocks. Reading ``.content`` directly and calling a
    string method on it therefore crashes for half of the supported providers.
    """
    content = message.content
    if isinstance(content, str):
        return content

    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "".join(parts)


def read_stop_reason(message: BaseMessage) -> str | None:
    """Pull the provider's stop reason out of a response message.

    Every provider reports one and every provider puts it somewhere slightly
    different: Anthropic under ``stop_reason``, OpenAI under ``finish_reason``,
    and LangChain surfaces whichever it received in ``response_metadata``.
    Returning ``None`` when nothing is found lets the caller fall back to the
    tool calls, which is what the graph did before stop reasons existed.
    """
    metadata = getattr(message, "response_metadata", None) or {}
    for key in ("stop_reason", "finish_reason"):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            return value
    return None


_GOOGLE_MODES: Final[dict[ToolChoiceMode, str]] = {
    ToolChoiceMode.AUTO: "AUTO",
    ToolChoiceMode.ANY: "ANY",
    ToolChoiceMode.REQUIRED: "ANY",
    ToolChoiceMode.NONE: "NONE",
}

# Providers whose adapter accepts no usable tool_choice. Ollama's `bind_tools`
# declares the parameter and discards it, so passing one would silently drop a
# guarantee the caller asked for -- worse than refusing it.
_TOOL_CHOICE_UNSUPPORTED: Final[frozenset[str]] = frozenset({"ollama"})

# Providers whose OpenAI-compatible endpoint takes only the bare *string* forms
# of tool_choice. LM Studio answers the named-function object with HTTP 400
# ("Invalid tool_choice type: 'object'. Supported string values: none, auto,
# required"), so REQUIRED -- the one mode that names a tool -- has no wire form
# there. AUTO, ANY and NONE all serialize to strings and work unchanged.
_NAMED_TOOL_CHOICE_UNSUPPORTED: Final[frozenset[str]] = frozenset({"lmstudio"})


def _serialize_tool_choice(tool_choice: ToolChoice, provider: str) -> Any:
    """Render a :class:`ToolChoice` in the active provider's wire format.

    Typed ``Any`` because the return is provider-shaped -- a dict for Anthropic
    and Google, a dict or a bare string for OpenAI -- and ``bind_tools``
    declares a narrower type than the providers accept.

    Raises:
        ValueError: if the active provider cannot honour a tool choice. A
            caller asking for "a tool call is mandatory" must not be told yes
            and then given a free-form answer. The refusal is sometimes
            mode-specific rather than provider-wide: a provider can accept the
            open modes and still have no wire form for a named tool.
    """
    if provider in _TOOL_CHOICE_UNSUPPORTED:
        raise ValueError(
            f"Provider '{provider}' ignores tool_choice, so the guarantee "
            "cannot be honoured. Drop tool_choice or switch provider."
        )
    if (
        tool_choice.mode is ToolChoiceMode.REQUIRED
        and provider in _NAMED_TOOL_CHOICE_UNSUPPORTED
    ):
        # Downgrading to ANY would be tempting and wrong: ANY guarantees *a*
        # tool call, not *this* tool, so it weakens the guarantee in silence.
        raise ValueError(
            f"Provider '{provider}' accepts only auto/required/none for "
            "tool_choice, so no named tool can be forced. Use "
            "ToolChoice.any_tool() and check the tool name in the handler, "
            "or switch provider."
        )
    if provider in {"anthropic", "bedrock"}:
        return tool_choice.to_anthropic()
    if provider == "google":
        # Gemini takes a function-calling config, and rejects OpenAI's shape
        # outright rather than ignoring it.
        config: dict[str, Any] = {"mode": _GOOGLE_MODES[tool_choice.mode]}
        if tool_choice.tool_name:
            config["allowed_function_names"] = [tool_choice.tool_name]
        return {"function_calling_config": config}
    return tool_choice.to_openai()


def _tool_exception_to_envelope(exc: Exception) -> str:
    """Render an exception that escaped a tool as a structured envelope.

    ``ToolNode``'s default error handling turns an exception into free-text
    prose — the exact failure mode ``ToolResultEnvelope`` exists to prevent. A
    well-behaved tool returns its own envelope and never reaches this handler;
    this is the safety net for tools (an MCP-loaded one, a future local one)
    that raise instead. Unrecognised exceptions default to ``TRANSIENT``
    because a tool boundary is usually a network boundary.
    """
    envelope = ToolResultEnvelope.failed(
        f"{type(exc).__name__}: {exc}",
        category=categorise_exception(exc, default=ErrorCategory.TRANSIENT),
        attempted="tool execution",
        detail={"exception": type(exc).__name__, "handled_by": "tool_node"},
    )
    return envelope.model_dump_json()


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """What one model call is sent, when a graph shapes it per step.

    ``tools`` may hold anything ``bind_tools`` accepts, including a schema with
    no executable behind it. ``state_update`` is merged into the node's own
    update, so a shaper can record what it disclosed.
    """

    system_prompt: str
    tools: list[Any]
    state_update: dict[str, Any] = field(default_factory=dict)


ModelRequestShaper = Callable[[AgentState, str, list[Any]], ModelRequest]
"""Decides the system prompt and tools for one model call, from state.

Receives the state, the agent's system prompt and the full tool list. Called
once per ``llm_call``; it must be cheap and must not call a model.
"""

ToolRunner = Callable[[dict[str, Any]], Any]
"""Runs the pending tool calls in a state and returns the node's update."""

ToolRunnerWrapper = Callable[[ToolRunner], ToolRunner]
"""Wraps the tool runner — after any policy guard — with another gate."""


def _binding_key(tool: Any) -> str:
    return str(getattr(tool, "name", "") or getattr(tool, "__name__", repr(tool)))


# ---------------------------------------------------------------------------
# Module-level singletons - built once per process.
# ---------------------------------------------------------------------------


def _build_nodes(
    config: AgentConfig,
    tools: list | None = None,
    *,
    policy: "PolicyEngine | None" = None,
    facts_from_state: FactExtractor | None = None,
    tool_choice: ToolChoice | None = None,
    shape_request: ModelRequestShaper | None = None,
    wrap_tools: ToolRunnerWrapper | None = None,
):
    """Factory that returns the three main nodes and the routing functions.

    Keeping construction inside a factory function lets callers inject a
    custom config or tool list without module-level side effects.

    Parameters
    ----------
    config:
        Agent configuration.
    tools:
        List of LangChain tools. Defaults to the runtime tools resolver.
    policy:
        Optional :class:`~agent_starter_demo.domain.policy.preconditions.PolicyEngine`.
        When given, every pending tool call is judged before execution and a
        denial reaches the model as a structured refusal — the tool itself is
        never invoked.
    facts_from_state:
        How established facts are read from graph state when a policy is
        wired. Defaults to :func:`~agent_starter_demo.infrastructure.graph.hooks.envelope_facts`,
        which derives ``"<tool>:succeeded"`` facts from successful envelopes.
    tool_choice:
        Optional :class:`~agent_starter_demo.domain.tools.choice.ToolChoice`,
        serialised in the active provider's wire format. ``None`` keeps the
        provider default (the model decides).
    shape_request:
        Optional :data:`ModelRequestShaper`. When given, every model call asks
        it for the system prompt and the tools to bind, instead of using the
        ones fixed at build time. ``None`` keeps the fixed binding, which is
        what the default graph uses. The tool node still holds every tool:
        showing the model fewer is a selection aid, not a restriction, so pair
        it with ``wrap_tools`` when a hidden tool must also be refused.
    wrap_tools:
        Optional :data:`ToolRunnerWrapper`, applied outside the policy guard.
        The seam a skill-aware graph uses to refuse calls to tools no active
        skill granted.

    Returns
    -------
    tuple
        ``(begin_run, llm_call, execute_tools, reflect, escalate,
        route_after_llm, route_after_reflect)``
    """
    tools = resolve_tools(tools, config)

    # Selection reliability is a function of toolset size, and a graph built
    # from a registry plus every MCP server's tools can grow past the point of
    # reliable selection without anyone noticing. Say so at build time.
    quality = assess_toolset_size(len(tools))
    if quality is not SelectionQuality.GOOD:
        logger.warning(
            "This agent is bound to %d tools (%s). Selection reliability drops "
            "as the toolset grows; scope the toolset to the agent's role.",
            len(tools),
            quality.value,
        )

    llm = build_llm(config)

    def _bind(selected: list[Any]) -> Any:
        if tool_choice is None:
            return llm.bind_tools(selected)
        return llm.bind_tools(
            selected,
            tool_choice=_serialize_tool_choice(
                tool_choice, config.active_model_provider
            ),
        )

    llm_with_tools = _bind(tools)
    # One binding per distinct toolset: a shaper returns the same few subsets
    # over and over, and re-binding on every model call would be pure waste.
    bindings: dict[tuple[str, ...], Any] = {}

    def _bound_for(selected: list[Any]) -> Any:
        key = tuple(_binding_key(tool) for tool in selected)
        if key not in bindings:
            bindings[key] = _bind(selected)
        return bindings[key]

    # The node below is called synchronously, so a tool that only has a
    # coroutine (every MCP adapter tool) needs a sync entry point to run at
    # all. The model is still bound to the originals: the schema is the same.
    tool_node = ToolNode(
        [ensure_sync_invocable(tool) for tool in tools],
        handle_tool_errors=_tool_exception_to_envelope,
    )

    def _run_tools(state: dict[str, Any]) -> dict:
        """Adapter so the guard and the counter can call the node plainly.

        Takes the widened ``dict`` rather than ``AgentState`` so it and
        ``GuardedToolNode`` share one signature; either can stand in for the
        other at the call site.
        """
        return tool_node.invoke(state)

    guarded: ToolRunner = (
        GuardedToolNode(
            _run_tools,
            policy=policy,
            facts_from_state=facts_from_state or envelope_facts,
        )
        if policy is not None
        else _run_tools
    )
    if wrap_tools is not None:
        # Outermost on purpose: a call the wrapper refuses never reaches the
        # policy guard, let alone the tool.
        guarded = wrap_tools(guarded)

    # The safety valve is the circuit breaker the loop-policy module defines
    # but nothing used to instantiate: a run that keeps calling tools past the
    # ceiling, or outlives its wall-clock budget, escalates instead of looping.
    valve = SafetyValve(
        max_tool_calls=config.max_tool_calls,
        max_wall_clock_seconds=config.max_wall_clock_seconds,
    )

    def _valve_tripped(state: AgentState) -> bool:
        started = state.get("run_started_at", 0.0)
        elapsed = time.monotonic() - started if started else 0.0
        return valve.tripped(
            tool_calls=state.get("tool_call_count", 0),
            elapsed_seconds=elapsed,
            resumes=state.get("resume_count", 0),
        )

    prompt_loader = PromptLoader(config)
    system_prompt = prompt_loader.get_system_prompt()
    reflection_prompt = prompt_loader.get_reflection_prompt()

    # ------------------------------------------------------------------
    # Node: llm_call
    # ------------------------------------------------------------------

    def llm_call(state: AgentState) -> dict:
        """Invoke the LLM with the current conversation history.

        Prepends the system prompt so it is always the first message sent
        to the model (even after reflection loops add extra messages).

        Returns
        -------
        dict
            Partial state update with the new AIMessage and incremented
            iteration counter.
        """
        model = llm_with_tools
        prompt = system_prompt
        shaped: dict[str, Any] = {}
        if shape_request is not None:
            request = shape_request(state, system_prompt, tools)
            model = _bound_for(request.tools)
            prompt = request.system_prompt
            shaped = request.state_update
        system_msg = SystemMessage(content=prompt)
        messages = [system_msg, *state["messages"]]
        # The counters default here rather than being required: a caller that
        # sends only `messages` -- LangGraph Studio's input form, any raw
        # `graph.invoke` -- must not crash with KeyError before the first call.
        iteration = state.get("iteration", 0)
        logger.debug(
            "llm_call: iteration=%d/%d",
            iteration,
            state.get("max_iterations", config.max_iterations),
        )

        # A turn that arrives here still marked `pause_turn` is one this node is
        # resuming. Counting it in the node is what makes the count writable;
        # routing functions read state, they cannot update it.
        incoming = state["messages"][-1] if state["messages"] else None
        resuming = (
            incoming is not None
            and normalize_stop_reason(read_stop_reason(incoming))
            is StopReason.PAUSE_TURN
        )

        response = model.invoke(messages)
        update: dict = {
            **shaped,
            "messages": [response],
            "iteration": iteration + 1,
        }
        if resuming:
            update["resume_count"] = state.get("resume_count", 0) + 1
        return update

    # ------------------------------------------------------------------
    # Node: begin_run
    # ------------------------------------------------------------------

    def begin_run(_state: AgentState) -> dict:
        """Zero the safety-valve counters at the start of every run.

        The counters bound *a run*, and `AgentState` is checkpointed *per
        thread*. Without this node the second turn of a conversation inherits
        the first turn's tool count and start time, so a long-lived thread
        escalates on a question that did nothing wrong — and stays escalated
        for good, since nothing ever brings the counters back down.

        Stamping the clock here rather than in `llm_call` also keeps it
        meaningful: `time.monotonic()` is process-relative, so a value restored
        from a checkpointer written by an earlier process measures nothing. It
        is overwritten at run entry, before anything reads it.
        """
        # The run-scoped outcome fields reset too. `AgentService` seeds them on
        # every call, but a caller that sends only `messages` -- Studio, whose
        # server checkpoints each thread -- would otherwise start turn two at
        # the previous turn's iteration count, with its verdict and escalation
        # still set. Resetting here makes both kinds of caller start equal.
        return {
            "tool_call_count": 0,
            "resume_count": 0,
            "run_started_at": time.monotonic(),
            "iteration": 0,
            "reflection_notes": "",
            "escalated": False,
            "stop_reason": "",
        }

    # ------------------------------------------------------------------
    # Node: execute_tools
    # ------------------------------------------------------------------

    def execute_tools(state: AgentState) -> dict:
        """Run the pending tool calls and count them.

        The count is what the safety valve reads. Without it the only brake on
        a model that calls tools forever is the reflection cap, which does not
        run on the tool path at all.
        """
        last = state["messages"][-1] if state["messages"] else None
        pending = len(getattr(last, "tool_calls", []) or [])
        # `AgentState` is a TypedDict, so it satisfies the guard's `dict[str,
        # Any]` structurally; mypy will not narrow the two on its own.
        result = guarded(cast("dict[str, Any]", state))
        count = {"tool_call_count": state.get("tool_call_count", 0) + pending}
        if not isinstance(result, dict):
            # `ToolNode` returns a list when a tool returns a `Command`. No
            # tool here does, but merging a list as a mapping would raise.
            return {"messages": result, **count}
        return {**result, **count}

    # ------------------------------------------------------------------
    # Node: reflect
    # ------------------------------------------------------------------

    def reflect(state: AgentState) -> dict:
        """Evaluate the agent's last answer and decide whether to continue.

        Calls the LLM with a special reflection/critique system prompt that
        asks it to respond with either:

        - ``DONE``               - the answer is satisfactory.
        - ``CONTINUE: <reason>`` - the answer needs improvement.

        Side effects
        ------------
        When the verdict is ``CONTINUE``, a :class:`HumanMessage` carrying
        the critique is appended so the next ``llm_call`` sees the feedback.

        Returns
        -------
        dict
            Partial state update with ``reflection_notes`` set, and
            optionally a new feedback ``HumanMessage`` in ``messages``.
        """
        reflection_sys = SystemMessage(content=reflection_prompt)
        messages = [reflection_sys, *state["messages"]]
        logger.debug(
            "reflect: evaluating answer at iteration=%d", state.get("iteration", 0)
        )
        response = llm.invoke(messages)
        raw_verdict = message_text(response)
        verdict = parse_verdict(raw_verdict)

        if verdict is ReflectionVerdict.DONE:
            logger.debug("reflect: verdict=DONE")
            return {"reflection_notes": verdict.value}

        if verdict is ReflectionVerdict.EMPTY:
            # Logged at info, not debug: the critic was asked a question and
            # answered nothing, so this turn's reflection did not happen. The
            # answer being returned is the one the model already produced.
            logger.info(
                "reflect: the critic returned no text; ending the loop rather "
                "than spending a turn on an empty critique."
            )
            return {"reflection_notes": verdict.value}

        logger.debug("reflect: verdict=CONTINUE → %s", raw_verdict.strip()[:80])
        return {
            "reflection_notes": verdict.value,
            "messages": [HumanMessage(content=build_feedback(raw_verdict))],
        }

    # ------------------------------------------------------------------
    # Routing functions
    # ------------------------------------------------------------------

    def route_after_llm(state: AgentState) -> str:
        """Route after ``llm_call``, driven by the provider's stop reason.

        The stop reason is the model's own statement about why it stopped, and
        it distinguishes cases that all look alike from the outside. A response
        truncated at ``max_tokens`` has no tool calls and is not finished
        either; routing it to ``reflect`` would ask a critic to judge half a
        sentence. A refusal is not a poor answer to improve.

        Both of those route to ``escalate`` instead. Tool calls remain the
        fallback signal when a provider reports nothing usable, which keeps the
        graph working against providers that omit the field.

        ``PAUSE_TURN`` maps to ``RESUME``: the turn is unfinished but healthy,
        so it goes back to the model rather than to the critic, which would
        otherwise be asked to judge a half-finished turn.
        """
        last = state["messages"][-1]
        stop_reason = normalize_stop_reason(read_stop_reason(last))

        # A provider that reported nothing usable falls back to the tool calls
        # themselves, which is what the graph did before stop reasons existed.
        if stop_reason is StopReason.END_TURN and getattr(last, "tool_calls", None):
            stop_reason = StopReason.TOOL_USE

        action = next_action(stop_reason)
        logger.debug("route_after_llm: stop_reason=%s → %s", stop_reason, action)

        # Both continuing actions are bounded by the valve. A run that has spent
        # its budget stops, whatever the model asked for -- and the resume path
        # needs the bound most, since `llm_call` routing back to itself has no
        # other stopping condition at all.
        if action in (LoopAction.EXECUTE_TOOLS, LoopAction.RESUME):
            if _valve_tripped(state):
                logger.warning(
                    "Safety valve tripped (tool_calls=%d, resumes=%d); escalating.",
                    state.get("tool_call_count", 0),
                    state.get("resume_count", 0),
                )
                return "escalate"
            return "tools" if action is LoopAction.EXECUTE_TOOLS else "llm_call"
        if action is LoopAction.ESCALATE:
            return "escalate"
        return "reflect"

    def escalate(state: AgentState) -> dict:
        """Terminal node for a turn that ended without a usable answer.

        Reaching here means the model was cut off, declined, or exhausted the
        safety valve. None is an answer, and none should be presented as one,
        so the state records why rather than letting the response pass as
        complete.
        """
        last = state["messages"][-1]
        stop_reason = normalize_stop_reason(read_stop_reason(last))
        # This node is reachable two ways: the action was ESCALATE (max_tokens
        # or refusal), or the valve stopped a continuing action. Only the
        # second is the valve's doing, and it is exactly the case where the
        # model wanted to keep going -- so that test alone decides. Consulting
        # the valve here as well would relabel a genuine refusal as
        # "safety_valve" whenever the run happened to be near its ceiling.
        if next_action(stop_reason) in (LoopAction.EXECUTE_TOOLS, LoopAction.RESUME):
            logger.info("Escalating: the safety valve stopped the run.")
            return {"stop_reason": "safety_valve", "escalated": True}
        logger.info("Escalating: the turn ended with stop_reason=%s", stop_reason)
        return {"stop_reason": stop_reason.value, "escalated": True}

    def route_after_reflect(state: AgentState) -> str:
        """Route after ``reflect``.

        The decision itself lives in :mod:`agent_starter_demo.domain.reflection`;
        this function only maps it onto LangGraph's routing vocabulary.

        - Loop finished → :data:`~langgraph.graph.END`
        - Otherwise → ``"llm_call"``
        """
        if should_stop(
            state.get("reflection_notes", ""),
            iteration=state.get("iteration", 0),
            max_iterations=state.get("max_iterations", config.max_iterations),
        ):
            return END
        return "llm_call"

    # Nodes first, routing functions last: callers unpack the tail positionally.
    return (
        begin_run,
        llm_call,
        execute_tools,
        reflect,
        escalate,
        route_after_llm,
        route_after_reflect,
    )
