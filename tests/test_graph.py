"""Unit tests for the graph - state, builder, and routing logic.

The LLM calls are fully mocked so no OpenAI API key is required.

These tests are written against whatever graph `build_graph` compiles, not
against one fixed shape. Two consequences shape this file:

- **Not every test applies to every shape.** A test that drives tool calls is
  not failing on a graph without a tool node; it does not apply there. The
  markers below skip on capability, read from the graph that is actually
  installed, rather than assuming the shape this repository ships.
- **`build_llm` is not bound in one place.** A graph that builds its nodes
  through `graph.nodes` binds it there; a builder that makes its own model
  call imports `build_llm` into the builder module. Patching only one of those
  bindings passes on one shape and makes a real network call on the other —
  use `patched_llm`.
"""

from contextlib import ExitStack, contextmanager
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.graph.state import AgentState

# Every module that may hold a `build_llm` binding for the installed shape.
# Missing ones are skipped: a shape binds it in exactly one of these.
_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


@contextmanager
def patched_llm(mock_llm):
    """Patch `build_llm` wherever the installed graph shape binds it."""
    with ExitStack() as stack:
        patched = 0
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=mock_llm))
            except (AttributeError, ModuleNotFoundError):
                continue  # this shape does not bind build_llm there
            patched += 1
        assert patched, "no build_llm binding found — the graph would call out"
        yield


def _installed_graph_nodes() -> frozenset[str]:
    """Which nodes the graph `build_graph` compiles actually has."""
    config = AgentConfig(openai_api_key="test-key")
    return frozenset(build_graph(config, []).get_graph().nodes)


GRAPH_NODES = _installed_graph_nodes()

requires_tools = pytest.mark.skipif(
    "tools" not in GRAPH_NODES,
    reason="this graph shape has no tool node",
)
requires_resume_loop = pytest.mark.skipif(
    "llm_call" not in GRAPH_NODES,
    reason="this graph shape cannot loop back on itself",
)


@pytest.fixture
def base_config():
    return AgentConfig(openai_api_key="test-key", max_iterations=3)


# ---------------------------------------------------------------------------
# State structure tests
# ---------------------------------------------------------------------------


class TestAgentState:
    def test_state_keys(self):
        """AgentState TypedDict has the expected keys."""
        state = AgentState(
            messages=[],
            iteration=0,
            max_iterations=3,
            reflection_notes="",
        )
        assert state["iteration"] == 0
        assert state["max_iterations"] == 3
        assert state["reflection_notes"] == ""
        assert state["messages"] == []


# ---------------------------------------------------------------------------
# Graph builder tests
# ---------------------------------------------------------------------------


class TestBuildGraph:
    def test_graph_compiles(self, base_config):
        """build_graph returns a compiled graph without errors."""
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            from agent_starter_demo.infrastructure.graph.builder import build_graph

            graph = build_graph(base_config)
            # Compiled graph should be invokable
            assert hasattr(graph, "invoke")
            assert hasattr(graph, "stream")

    def test_a_truncated_turn_escalates_through_the_production_graph(self, base_config):
        """End to end on the *default* graph, not the example one.

        The routing unit tests prove the function; this proves the wiring — a
        ``max_tokens`` response must reach the ``escalate`` node and leave
        ``escalated=True`` in the final state.
        """
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.return_value = AIMessage(
                content="Half an ans",
                response_metadata={"stop_reason": "max_tokens"},
            )

            from langchain_core.messages import HumanMessage

            from agent_starter_demo.infrastructure.graph.builder import build_graph

            graph = build_graph(base_config)
            result = graph.invoke(
                {
                    "messages": [HumanMessage(content="q")],
                    "iteration": 0,
                    "max_iterations": 3,
                    "reflection_notes": "",
                    "stop_reason": "",
                    "escalated": False,
                }
            )

        assert result["escalated"] is True
        assert result["stop_reason"] == "max_tokens"

    @requires_tools
    def test_a_policy_denial_stops_the_tool_in_the_compiled_graph(self):
        """The precondition pattern, wired — not just available in a module.

        The tool must never run, and the model must receive a structured
        refusal in its place.
        """
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import tool as tool_decorator

        from agent_starter_demo.domain.policy.preconditions import (
            PolicyEngine,
            Precondition,
        )
        from agent_starter_demo.domain.tools.errors import (
            ErrorCategory,
            ToolResultEnvelope,
        )
        from agent_starter_demo.infrastructure.graph.builder import build_graph

        ran: list[str] = []

        @tool_decorator
        def process_refund(amount: float) -> str:
            """Issue a refund."""
            ran.append("called")
            return "refunded"

        policy = PolicyEngine(
            preconditions=(
                Precondition(
                    tool="process_refund",
                    requires_fact="get_customer:succeeded",
                    reason="Verify the customer with get_customer first.",
                ),
            )
        )

        config = AgentConfig(openai_api_key="test-key", max_iterations=1)
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.side_effect = [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "process_refund",
                            "args": {"amount": 50.0},
                            "id": "call-1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="I need to verify the customer first."),
                AIMessage(content="DONE"),
            ]

            graph = build_graph(config, [process_refund], policy=policy)
            result = graph.invoke(
                {
                    "messages": [HumanMessage(content="refund me")],
                    "iteration": 0,
                    "max_iterations": 1,
                    "reflection_notes": "",
                    "stop_reason": "",
                    "escalated": False,
                    "tool_call_count": 0,
                    "run_started_at": 0.0,
                }
            )

        assert ran == [], "the denied tool must never execute"
        refusals = [
            message
            for message in result["messages"]
            if getattr(message, "name", None) == "process_refund"
        ]
        envelope = ToolResultEnvelope.model_validate_json(refusals[0].content)
        assert envelope.error_category is ErrorCategory.BUSINESS
        assert envelope.is_retryable is False

    @requires_tools
    def test_the_graph_runs_unguarded_without_a_policy(self):
        """No policy is the default: every existing caller is unaffected."""
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import tool as tool_decorator

        from agent_starter_demo.infrastructure.graph.builder import build_graph

        ran: list[str] = []

        @tool_decorator
        def lookup(query: str) -> str:
            """Look something up."""
            ran.append(query)
            return "found"

        config = AgentConfig(openai_api_key="test-key", max_iterations=1)
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.side_effect = [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "lookup",
                            "args": {"query": "q"},
                            "id": "call-1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Found it."),
                AIMessage(content="DONE"),
            ]

            graph = build_graph(config, [lookup])
            result = graph.invoke(
                {
                    "messages": [HumanMessage(content="look it up")],
                    "iteration": 0,
                    "max_iterations": 1,
                    "reflection_notes": "",
                    "stop_reason": "",
                    "escalated": False,
                    "tool_call_count": 0,
                    "run_started_at": 0.0,
                }
            )

        assert ran == ["q"]
        assert result["tool_call_count"] == 1

    @requires_resume_loop
    def test_a_provider_stuck_on_pause_turn_is_bounded(self, base_config):
        """`llm_call` routing back to itself has no other stopping condition.

        Without the resume bound this loops until LangGraph's recursion limit —
        thousands of model calls and then a crash, rather than an escalation.
        """
        from langchain_core.messages import HumanMessage

        from agent_starter_demo.infrastructure.graph.builder import build_graph

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.return_value = AIMessage(
                content="still working",
                response_metadata={"stop_reason": "pause_turn"},
            )

            graph = build_graph(base_config)
            result = graph.invoke(
                {
                    "messages": [HumanMessage(content="q")],
                    "iteration": 0,
                    "max_iterations": 3,
                    "reflection_notes": "",
                    "stop_reason": "",
                    "escalated": False,
                    "tool_call_count": 0,
                    "run_started_at": 0.0,
                    "resume_count": 0,
                }
            )

        assert result["escalated"] is True
        assert result["stop_reason"] == "safety_valve"
        assert mock_llm.invoke.call_count <= 10, "the resume path must stay bounded"

    @requires_tools
    def test_the_valve_counters_reset_between_turns_on_one_thread(self):
        """The counters bound a run; the state they live in is per thread.

        Without a reset at run entry the second turn of a conversation
        inherits the first turn's tool budget, and a long-lived thread
        eventually escalates a question that did nothing wrong — permanently,
        since nothing brings the counters back down.
        """
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import tool as tool_decorator
        from langgraph.checkpoint.memory import MemorySaver

        from agent_starter_demo.infrastructure.graph.builder import build_graph

        @tool_decorator
        def look(query: str) -> str:
            """Look something up."""
            return "found"

        # One tool call, then an answer, then a verdict if the shape asks for
        # one. Scoped to the *turn* rather than to a modulo of the total call
        # count: a reflection loop spends three calls per turn and a plain tool
        # loop two, so a fixed period desynchronises on whichever shape it was
        # not written for. Fresh message objects each time: `add_messages` keys on
        # message id, so reusing one instance across turns replaces rather
        # than appends.
        calls_this_turn = 0

        def respond(*_args, **_kwargs):
            nonlocal calls_this_turn
            calls_this_turn += 1
            step = {1: "tool", 2: "answer"}.get(calls_this_turn, "verdict")
            if step == "tool":
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "look",
                            "args": {"query": "q"},
                            "id": f"call-{mock_llm.invoke.call_count}",
                            "type": "tool_call",
                        }
                    ],
                )
            return AIMessage(content="done" if step == "answer" else "DONE")

        config = AgentConfig(
            openai_api_key="test-key", max_iterations=1, max_tool_calls=3
        )
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.side_effect = respond

            graph = build_graph(config, [look], checkpointer=MemorySaver())
            run_config = {"configurable": {"thread_id": "one-thread"}}

            counts = []
            for turn in range(6):
                calls_this_turn = 0
                result = graph.invoke(
                    {
                        "messages": [HumanMessage(content=f"question {turn}")],
                        "iteration": 0,
                        "max_iterations": 1,
                        "reflection_notes": "",
                    },
                    config=run_config,
                )
                counts.append(result.get("tool_call_count"))
                assert not result.get("escalated"), (
                    f"turn {turn} escalated on a healthy question"
                )

        # Every turn spends its own budget; nothing accumulates.
        assert counts == [1] * 6

    def test_graph_uses_default_config_when_none(self):
        """build_graph creates a default config when none is passed."""
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            from agent_starter_demo.infrastructure.graph.builder import build_graph

            graph = build_graph(None)
            assert graph is not None


# ---------------------------------------------------------------------------
# tool_choice — guaranteeing a tool call rather than hoping for one
# ---------------------------------------------------------------------------


class TestToolChoice:
    def _bind_tools_kwargs(self, config, **build_kwargs):
        from agent_starter_demo.infrastructure.graph.nodes import _build_nodes

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            _build_nodes(config, **build_kwargs)
            return mock_llm.bind_tools.call_args

    def test_no_tool_choice_leaves_the_provider_default(self, base_config):
        call = self._bind_tools_kwargs(base_config)

        assert "tool_choice" not in call.kwargs

    def test_a_forced_choice_reaches_bind_tools_in_openai_format(self, base_config):
        from agent_starter_demo.domain.tools.choice import ToolChoice

        call = self._bind_tools_kwargs(
            base_config, tool_choice=ToolChoice.forced("wikipedia")
        )

        assert call.kwargs["tool_choice"] == {
            "type": "function",
            "function": {"name": "wikipedia"},
        }

    def test_anthropic_gets_the_anthropic_wire_format(self):
        from agent_starter_demo.domain.tools.choice import ToolChoice

        config = AgentConfig(model_provider="anthropic", anthropic_api_key="k")
        call = self._bind_tools_kwargs(config, tool_choice=ToolChoice.any_tool())

        assert call.kwargs["tool_choice"] == {"type": "any"}

    def test_google_gets_a_function_calling_config(self):
        """Gemini rejects OpenAI's shape outright rather than ignoring it."""
        from agent_starter_demo.domain.tools.choice import ToolChoice

        config = AgentConfig(model_provider="google", google_api_key="k")
        call = self._bind_tools_kwargs(
            config, tool_choice=ToolChoice.forced("wikipedia")
        )

        assert call.kwargs["tool_choice"] == {
            "function_calling_config": {
                "mode": "ANY",
                "allowed_function_names": ["wikipedia"],
            }
        }

    def test_the_google_format_is_one_the_adapter_accepts(self):
        """Pin the shape against the installed adapter, not against our guess."""
        from langchain_google_genai import _function_utils

        from agent_starter_demo.domain.tools.choice import ToolChoice
        from agent_starter_demo.infrastructure.graph.nodes import _serialize_tool_choice

        serialized = _serialize_tool_choice(ToolChoice.forced("wikipedia"), "google")

        # Raises ValueError("Unrecognized tool choice format") on a bad shape.
        _function_utils._tool_choice_to_tool_config(serialized, ["wikipedia"])

    def test_a_provider_that_ignores_tool_choice_is_refused_loudly(self):
        """Ollama's bind_tools discards tool_choice; silence would drop the guarantee."""
        from agent_starter_demo.domain.tools.choice import ToolChoice

        config = AgentConfig(model_provider="ollama")

        with pytest.raises(ValueError, match="ignores tool_choice"):
            self._bind_tools_kwargs(config, tool_choice=ToolChoice.any_tool())

    def _lmstudio_config(self):
        return AgentConfig(model_provider="lmstudio", model_name="qwen/qwen3.6-35b-a3b")

    def test_lmstudio_gets_the_openai_bare_string_for_any(self):
        """LM Studio honours the string forms; ANY is the one that guarantees a call."""
        from agent_starter_demo.domain.tools.choice import ToolChoice

        call = self._bind_tools_kwargs(
            self._lmstudio_config(), tool_choice=ToolChoice.any_tool()
        )

        assert call.kwargs["tool_choice"] == "required"

    def test_lmstudio_gets_the_openai_bare_string_for_auto(self):
        from agent_starter_demo.domain.tools.choice import ToolChoice

        call = self._bind_tools_kwargs(
            self._lmstudio_config(), tool_choice=ToolChoice.auto()
        )

        assert call.kwargs["tool_choice"] == "auto"

    def test_lmstudio_refuses_to_force_a_named_tool(self):
        """LM Studio rejects the named-function object OpenAI accepts.

        Measured against a live server: HTTP 400 "Invalid tool_choice type:
        'object'. Supported string values: none, auto, required". Downgrading to
        ANY would be tempting and wrong -- ANY guarantees *a* tool call, not
        *this* one -- so the refusal happens here, before the request.
        """
        from agent_starter_demo.domain.tools.choice import ToolChoice

        with pytest.raises(ValueError, match="only auto/required/none"):
            self._bind_tools_kwargs(
                self._lmstudio_config(), tool_choice=ToolChoice.forced("wikipedia")
            )


# ---------------------------------------------------------------------------
# Tool-node error contract
# ---------------------------------------------------------------------------


class TestToolNodeErrorContract:
    """An exception escaping a tool must reach the model as an envelope.

    Well-behaved tools return their own envelope; this safety net covers the
    ones that raise instead (an MCP-loaded tool, a future local tool), which
    LangGraph's default handling would render as free-text prose.
    """

    def test_an_escaped_exception_reaches_the_model_as_an_envelope(self):
        from langchain_core.tools import tool as tool_decorator
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode

        from agent_starter_demo.domain.tools.errors import (
            ErrorCategory,
            ResultStatus,
            ToolResultEnvelope,
        )
        from agent_starter_demo.infrastructure.graph.nodes import (
            _tool_exception_to_envelope,
        )

        @tool_decorator
        def flaky(query: str) -> str:
            """A tool that raises instead of returning an envelope."""
            raise TimeoutError("upstream timed out")

        # This langgraph version's ToolNode only runs inside a graph, so the
        # contract is exercised through a minimal one rather than standalone.
        node = ToolNode([flaky], handle_tool_errors=_tool_exception_to_envelope)
        graph = StateGraph(MessagesState)
        graph.add_node("tools", node)
        graph.add_edge(START, "tools")
        graph.add_edge("tools", END)

        calling = AIMessage(
            content="",
            tool_calls=[{"name": "flaky", "args": {"query": "q"}, "id": "call-1"}],
        )

        result = graph.compile().invoke({"messages": [calling]})

        tool_message = result["messages"][-1]
        envelope = ToolResultEnvelope.model_validate_json(tool_message.content)
        assert envelope.status is ResultStatus.ERROR
        assert envelope.error_category is ErrorCategory.TRANSIENT
        assert envelope.is_retryable is True
        assert "TimeoutError" in envelope.message

    def test_a_permission_error_is_not_marked_retryable(self):
        from agent_starter_demo.domain.tools.errors import (
            ErrorCategory,
            ToolResultEnvelope,
        )
        from agent_starter_demo.infrastructure.graph.nodes import (
            _tool_exception_to_envelope,
        )

        envelope = ToolResultEnvelope.model_validate_json(
            _tool_exception_to_envelope(PermissionError("forbidden"))
        )
        assert envelope.error_category is ErrorCategory.PERMISSION
        assert envelope.is_retryable is False


# ---------------------------------------------------------------------------
# Routing logic tests (isolated)
# ---------------------------------------------------------------------------


class TestRoutingFunctions:
    """Test the routing functions in isolation by calling _build_nodes."""

    @pytest.fixture(autouse=True)
    def patch_llm(self):
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            self.mock_llm = mock_llm
            yield

    def _get_routing_fns(self, config):
        from agent_starter_demo.infrastructure.graph.nodes import _build_nodes

        *_, route_after_llm, route_after_reflect = _build_nodes(config)
        return route_after_llm, route_after_reflect

    def test_route_after_llm_with_tool_calls(self, base_config):
        """Returns 'tools' when the last message has tool_calls."""
        route_after_llm, _ = self._get_routing_fns(base_config)

        ai_msg = AIMessage(
            content="", tool_calls=[{"name": "wikipedia", "args": {}, "id": "1"}]
        )
        state = AgentState(
            messages=[ai_msg], iteration=1, max_iterations=3, reflection_notes=""
        )
        assert route_after_llm(state) == "tools"

    def test_route_after_llm_without_tool_calls(self, base_config):
        """Returns 'reflect' when the last message has no tool_calls."""
        route_after_llm, _ = self._get_routing_fns(base_config)

        ai_msg = AIMessage(content="Paris is the capital.")
        state = AgentState(
            messages=[ai_msg], iteration=1, max_iterations=3, reflection_notes=""
        )
        assert route_after_llm(state) == "reflect"

    def test_route_after_llm_max_tokens_escalates(self, base_config):
        """A truncated turn routes to 'escalate', never to the critic."""
        route_after_llm, _ = self._get_routing_fns(base_config)

        truncated = AIMessage(
            content="Half an ans", response_metadata={"stop_reason": "max_tokens"}
        )
        state = AgentState(
            messages=[truncated], iteration=1, max_iterations=3, reflection_notes=""
        )
        assert route_after_llm(state) == "escalate"

    def test_route_after_llm_refusal_escalates(self, base_config):
        """A refusal is not a poor answer to improve; it escalates."""
        route_after_llm, _ = self._get_routing_fns(base_config)

        refused = AIMessage(
            content="I cannot help with that.",
            response_metadata={"stop_reason": "refusal"},
        )
        state = AgentState(
            messages=[refused], iteration=1, max_iterations=3, reflection_notes=""
        )
        assert route_after_llm(state) == "escalate"

    def test_route_after_llm_pause_turn_resumes_the_model(self, base_config):
        """An unfinished but healthy turn goes back to the model, not the critic."""
        route_after_llm, _ = self._get_routing_fns(base_config)

        paused = AIMessage(
            content="Working on it",
            response_metadata={"stop_reason": "pause_turn"},
        )
        state = AgentState(
            messages=[paused], iteration=1, max_iterations=3, reflection_notes=""
        )
        assert route_after_llm(state) == "llm_call"

    def test_a_refusal_keeps_its_reason_even_at_the_valve_ceiling(self):
        """The valve must not relabel a refusal it did not cause.

        A refusal reported as `safety_valve` reaches an OpenAI-format client as
        `finish_reason: "length"`, which clients treat as "ask it to continue" —
        so a well-behaved client retries a refusal instead of surfacing it.
        """
        from agent_starter_demo.infrastructure.graph.nodes import _build_nodes

        config = AgentConfig(openai_api_key="test-key", max_tool_calls=2)
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            _begin_run, _llm_call, _tools, _reflect, escalate, *_ = _build_nodes(config)

        refused = AIMessage(
            content="I cannot help with that.",
            response_metadata={"stop_reason": "refusal"},
        )
        # The run is already at its tool ceiling, but that is not why it stopped.
        state = AgentState(
            messages=[refused],
            iteration=1,
            max_iterations=3,
            reflection_notes="",
            tool_call_count=2,
        )

        assert escalate(state) == {"stop_reason": "refusal", "escalated": True}

    def test_the_safety_valve_stops_a_run_that_keeps_calling_tools(self):
        """The tool path had no circuit breaker; the reflection cap never runs on it."""
        config = AgentConfig(openai_api_key="test-key", max_tool_calls=2)
        route_after_llm, _ = self._get_routing_fns(config)

        calling = AIMessage(
            content="", tool_calls=[{"name": "wikipedia", "args": {}, "id": "1"}]
        )
        under = AgentState(
            messages=[calling],
            iteration=1,
            max_iterations=3,
            reflection_notes="",
            tool_call_count=1,
        )
        spent = AgentState(
            messages=[calling],
            iteration=1,
            max_iterations=3,
            reflection_notes="",
            tool_call_count=2,
        )

        assert route_after_llm(under) == "tools"
        assert route_after_llm(spent) == "escalate"

    def test_route_after_reflect_done(self, base_config):
        """Returns END when reflection_notes is 'DONE'."""
        from langgraph.graph import END

        _, route_after_reflect = self._get_routing_fns(base_config)
        state = AgentState(
            messages=[], iteration=1, max_iterations=3, reflection_notes="DONE"
        )
        assert route_after_reflect(state) == END

    def test_route_after_reflect_continue_under_max(self, base_config):
        """Returns 'llm_call' when CONTINUE and under max_iterations."""
        _, route_after_reflect = self._get_routing_fns(base_config)
        state = AgentState(
            messages=[], iteration=1, max_iterations=3, reflection_notes="CONTINUE"
        )
        assert route_after_reflect(state) == "llm_call"

    def test_route_after_reflect_empty(self, base_config):
        """A critic that said nothing ends the loop instead of costing a turn."""
        from langgraph.graph import END

        _, route_after_reflect = self._get_routing_fns(base_config)
        state = AgentState(
            messages=[], iteration=1, max_iterations=3, reflection_notes="EMPTY"
        )
        assert route_after_reflect(state) == END

    def test_a_silent_critic_appends_no_feedback_message(self, base_config):
        """The whole failure was a feedback message with no feedback in it.

        Measured against LM Studio: the critic answered `finish_reason: stop`
        with one completion token and empty content. Appending
        "improve your answer based on this feedback:" for that spends the
        remaining iterations and ends the run flagged as truncated, even though
        the first answer was complete.
        """
        from agent_starter_demo.infrastructure.graph.nodes import _build_nodes

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        with patched_llm(mock_llm):
            mock_llm.invoke.return_value = AIMessage(
                content="", response_metadata={"finish_reason": "stop"}
            )
            *_, reflect, _escalate, _r1, _r2 = _build_nodes(base_config)

            update = reflect(
                AgentState(
                    messages=[AIMessage(content="A complete answer.")],
                    iteration=1,
                    max_iterations=3,
                    reflection_notes="",
                )
            )

        assert update == {"reflection_notes": "EMPTY"}
        assert "messages" not in update

    def test_route_after_reflect_continue_at_max(self, base_config):
        """Returns END when CONTINUE but max_iterations reached."""
        from langgraph.graph import END

        _, route_after_reflect = self._get_routing_fns(base_config)
        state = AgentState(
            messages=[], iteration=3, max_iterations=3, reflection_notes="CONTINUE"
        )
        assert route_after_reflect(state) == END
