"""Tests for checkpointing, the guarded tool node, conversation, and scoping."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent_starter_demo.application.ports import ConversationStore, StructuredExtractor
from agent_starter_demo.domain.orchestration.agents import AgentDefinition
from agent_starter_demo.domain.policy.preconditions import (
    PolicyEngine,
    Precondition,
    ThresholdRule,
)
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
)
from agent_starter_demo.infrastructure.conversation import (
    InMemoryConversationStore,
    LangGraphConversationStore,
)
from agent_starter_demo.infrastructure.graph.checkpointing import (
    build_checkpointer,
)
from agent_starter_demo.infrastructure.graph.hooks import (
    GuardedToolNode,
    envelope_facts,
)
from agent_starter_demo.infrastructure.model.structured import (
    LangChainStructuredExtractor,
)
from agent_starter_demo.infrastructure.tools.scoped import scope_tools, tool_name

# ----------------------------------------------------------------------
# Checkpointing
# ----------------------------------------------------------------------


def test_none_yields_a_stateless_graph():
    assert build_checkpointer("none") is None


def test_memory_is_available_without_extra_packages():
    """InMemorySaver ships with the already-locked langgraph-checkpoint."""
    saver = build_checkpointer("memory")

    assert saver is not None
    assert type(saver).__name__ == "InMemorySaver"


def test_the_backend_name_is_normalised():
    assert build_checkpointer("  MEMORY  ") is not None


def test_an_unknown_backend_is_rejected_by_name():
    with pytest.raises(ValueError, match="Unsupported checkpointer 'redis'"):
        build_checkpointer("redis")


# ----------------------------------------------------------------------
# GuardedToolNode -- the deterministic guarantee
# ----------------------------------------------------------------------

REFUND_POLICY = PolicyEngine(
    preconditions=(
        Precondition(
            tool="process_refund",
            requires_fact="customer_verified",
            reason="Verify the customer with get_customer first.",
        ),
    ),
    thresholds=(
        ThresholdRule(
            tool="process_refund",
            argument="amount",
            maximum=500.0,
            reason="Refunds above 500 need human approval.",
        ),
    ),
)


def _state_with_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    message = AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": "call-1", "type": "tool_call"}],
    )
    return {"messages": [HumanMessage(content="refund me"), message]}


def test_a_denied_call_never_reaches_the_tool():
    """The guarantee: not 'the policy said no', but 'the tool never ran'."""
    tool_node = MagicMock(return_value={"messages": []})
    guarded = GuardedToolNode(tool_node, policy=REFUND_POLICY)

    result = guarded(_state_with_call("process_refund", {"amount": 50.0}))

    tool_node.assert_not_called()
    assert len(result["messages"]) == 1


def test_the_refusal_is_structured_not_prose():
    tool_node = MagicMock(return_value={"messages": []})
    guarded = GuardedToolNode(tool_node, policy=REFUND_POLICY)

    result = guarded(_state_with_call("process_refund", {"amount": 50.0}))
    envelope = ToolResultEnvelope.model_validate_json(result["messages"][0].content)

    assert envelope.status is ResultStatus.ERROR
    assert envelope.error_category is ErrorCategory.BUSINESS
    assert envelope.is_retryable is False
    assert "get_customer" in envelope.message


def test_an_over_limit_call_is_blocked_once_the_fact_is_established():
    tool_node = MagicMock(return_value={"messages": []})
    guarded = GuardedToolNode(
        tool_node,
        policy=REFUND_POLICY,
        facts_from_state=lambda _s: ["customer_verified"],
    )

    guarded(_state_with_call("process_refund", {"amount": 750.0}))

    tool_node.assert_not_called()


def test_an_allowed_call_reaches_the_tool():
    tool_node = MagicMock(return_value={"messages": ["ran"]})
    guarded = GuardedToolNode(
        tool_node,
        policy=REFUND_POLICY,
        facts_from_state=lambda _s: ["customer_verified"],
    )

    result = guarded(_state_with_call("process_refund", {"amount": 50.0}))

    tool_node.assert_called_once()
    assert result["messages"] == ["ran"]


def test_normalised_arguments_reach_the_tool_rewritten():
    """PostToolUse-style rewriting rides the same seam as denial."""
    tool_node = MagicMock(return_value={"messages": []})
    policy = PolicyEngine(
        normalizers={"lookup": lambda args: {**args, "placed_on": "2026-07-30"}}
    )
    guarded = GuardedToolNode(tool_node, policy=policy)

    guarded(_state_with_call("lookup", {"placed_on": 1785369600}))

    passed = tool_node.call_args.args[0]["messages"][-1]
    assert passed.tool_calls[0]["args"]["placed_on"] == "2026-07-30"


def test_the_original_message_is_not_mutated():
    """The checkpointer already holds it; rewriting in place would corrupt it."""
    tool_node = MagicMock(return_value={"messages": []})
    policy = PolicyEngine(normalizers={"lookup": lambda args: {**args, "x": 1}})
    guarded = GuardedToolNode(tool_node, policy=policy)
    state = _state_with_call("lookup", {})
    original = state["messages"][-1]

    guarded(state)

    assert original.tool_calls[0]["args"] == {}


def test_a_mixed_batch_runs_the_survivors_and_reports_the_refusals():
    tool_node = MagicMock(return_value={"messages": ["ran"]})
    guarded = GuardedToolNode(tool_node, policy=REFUND_POLICY)
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "process_refund", "args": {}, "id": "a", "type": "tool_call"},
            {"name": "lookup_order", "args": {}, "id": "b", "type": "tool_call"},
        ],
    )

    result = guarded({"messages": [message]})

    tool_node.assert_called_once()
    assert len(result["messages"]) == 2
    assert tool_node.call_args.args[0]["messages"][-1].tool_calls[0]["name"] == (
        "lookup_order"
    )


def test_a_message_without_tool_calls_passes_straight_through():
    tool_node = MagicMock(return_value={"messages": []})
    guarded = GuardedToolNode(tool_node, policy=REFUND_POLICY)

    guarded({"messages": [AIMessage(content="just text")]})

    tool_node.assert_called_once()


def test_an_empty_state_passes_straight_through():
    tool_node = MagicMock(return_value={"messages": []})

    GuardedToolNode(tool_node, policy=REFUND_POLICY)({"messages": []})

    tool_node.assert_called_once()


def test_a_denial_names_its_escalation_target():
    """A denial that knows the handoff must say so, in prose and in detail."""
    tool_node = MagicMock(return_value={"messages": []})
    policy = PolicyEngine(
        preconditions=(
            Precondition(
                tool="process_refund",
                requires_fact="customer_verified",
                reason="Verify the customer first.",
                escalate_to="human_review",
            ),
        )
    )
    guarded = GuardedToolNode(tool_node, policy=policy)

    result = guarded(_state_with_call("process_refund", {"amount": 50.0}))
    envelope = ToolResultEnvelope.model_validate_json(result["messages"][0].content)

    assert "human_review" in envelope.message
    assert envelope.detail["escalate_to"] == "human_review"


def test_a_malformed_argument_is_a_validation_denial_not_a_business_one():
    """The model can fix bad input; a policy verdict it cannot. The category
    is what tells the two apart."""
    tool_node = MagicMock(return_value={"messages": []})
    guarded = GuardedToolNode(
        tool_node,
        policy=REFUND_POLICY,
        facts_from_state=lambda _s: ["customer_verified"],
    )

    result = guarded(_state_with_call("process_refund", {"amount": "a lot"}))
    envelope = ToolResultEnvelope.model_validate_json(result["messages"][0].content)

    tool_node.assert_not_called()
    assert envelope.error_category is ErrorCategory.VALIDATION


# ----------------------------------------------------------------------
# envelope_facts -- the reference fact extractor
# ----------------------------------------------------------------------


def _tool_message(name: str, envelope: ToolResultEnvelope) -> ToolMessage:
    return ToolMessage(
        content=envelope.model_dump_json(), tool_call_id=f"{name}-1", name=name
    )


def test_a_successful_tool_result_establishes_its_fact():
    state = {
        "messages": [
            _tool_message("get_customer", ToolResultEnvelope.ok("Found.", {"id": 7}))
        ]
    }

    assert envelope_facts(state) == ("get_customer:succeeded",)


def test_an_empty_result_establishes_nothing():
    """A lookup that matched nothing has verified nothing."""
    state = {
        "messages": [
            _tool_message(
                "get_customer",
                ToolResultEnvelope.empty("No match.", attempted="acme"),
            )
        ]
    }

    assert envelope_facts(state) == ()


def test_a_failed_result_establishes_nothing():
    state = {
        "messages": [
            _tool_message(
                "get_customer",
                ToolResultEnvelope.failed(
                    "Timed out.",
                    category=ErrorCategory.TRANSIENT,
                    attempted="acme",
                ),
            )
        ]
    }

    assert envelope_facts(state) == ()


def test_non_envelope_tool_output_is_ignored():
    """A tool returning prose establishes nothing rather than crashing."""
    state = {
        "messages": [
            ToolMessage(content="just prose", tool_call_id="x", name="legacy_tool")
        ]
    }

    assert envelope_facts(state) == ()


def test_facts_are_deduplicated_and_ordered():
    ok = ToolResultEnvelope.ok("Found.", {"id": 7})
    state = {
        "messages": [
            _tool_message("get_customer", ok),
            _tool_message("lookup_order", ok),
            _tool_message("get_customer", ok),
        ]
    }

    assert envelope_facts(state) == ("get_customer:succeeded", "lookup_order:succeeded")


def test_a_precondition_starts_holding_once_its_tool_succeeds():
    """End to end: the extractor and the engine agree on the fact's name."""
    tool_node = MagicMock(return_value={"messages": ["ran"]})
    policy = PolicyEngine(
        preconditions=(
            Precondition(
                tool="process_refund",
                requires_fact="get_customer:succeeded",
                reason="Verify the customer with get_customer first.",
            ),
        )
    )
    guarded = GuardedToolNode(tool_node, policy=policy, facts_from_state=envelope_facts)

    calling = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "process_refund",
                "args": {"amount": 50.0},
                "id": "call-1",
                "type": "tool_call",
            }
        ],
    )
    verified = _tool_message("get_customer", ToolResultEnvelope.ok("Found.", {"id": 7}))

    blocked = guarded({"messages": [calling]})
    assert tool_node.call_count == 0
    assert len(blocked["messages"]) == 1

    allowed = guarded({"messages": [verified, calling]})
    assert tool_node.call_count == 1
    assert allowed["messages"] == ["ran"]


# ----------------------------------------------------------------------
# Conversation stores
# ----------------------------------------------------------------------


class FakeCheckpointedGraph:
    """A graph whose state lives in a dict, addressed by thread_id."""

    def __init__(self) -> None:
        self.threads: dict[str, list[Any]] = {}

    def get_state(self, config: dict[str, Any]) -> Any:
        thread = config["configurable"]["thread_id"]
        snapshot = MagicMock()
        snapshot.values = {"messages": list(self.threads.get(thread, []))}
        return snapshot

    def update_state(self, config: dict[str, Any], values: dict[str, Any]) -> None:
        thread = config["configurable"]["thread_id"]
        self.threads.setdefault(thread, []).extend(values["messages"])


@pytest.mark.parametrize(
    "store_factory",
    [
        InMemoryConversationStore,
        lambda: LangGraphConversationStore(FakeCheckpointedGraph()),
    ],
)
def test_both_stores_satisfy_the_port(store_factory):
    assert isinstance(store_factory(), ConversationStore)


@pytest.mark.parametrize(
    "store_factory",
    [
        InMemoryConversationStore,
        lambda: LangGraphConversationStore(FakeCheckpointedGraph()),
    ],
)
def test_a_thread_round_trips(store_factory):
    store = store_factory()
    store.append("t-1", [HumanMessage(content="hello")])

    assert len(store.load("t-1")) == 1


@pytest.mark.parametrize(
    "store_factory",
    [
        InMemoryConversationStore,
        lambda: LangGraphConversationStore(FakeCheckpointedGraph()),
    ],
)
def test_an_unknown_thread_is_empty(store_factory):
    assert store_factory().load("never-seen") == []


@pytest.mark.parametrize(
    "store_factory",
    [
        InMemoryConversationStore,
        lambda: LangGraphConversationStore(FakeCheckpointedGraph()),
    ],
)
def test_forking_copies_the_prefix_without_touching_the_source(store_factory):
    store = store_factory()
    store.append("t-1", [HumanMessage(content="a"), AIMessage(content="b")])

    forked = store.fork("t-1")
    store.append(forked, [HumanMessage(content="c")])

    assert len(store.load("t-1")) == 2
    assert len(store.load(forked)) == 3


@pytest.mark.parametrize(
    "store_factory",
    [
        InMemoryConversationStore,
        lambda: LangGraphConversationStore(FakeCheckpointedGraph()),
    ],
)
def test_forking_from_a_checkpoint_truncates(store_factory):
    store = store_factory()
    store.append(
        "t-1",
        [HumanMessage(content="a"), AIMessage(content="b"), HumanMessage(content="c")],
    )

    assert len(store.load(store.fork("t-1", checkpoint_id="1"))) == 1


def test_appending_nothing_is_a_no_op():
    graph = FakeCheckpointedGraph()
    LangGraphConversationStore(graph).append("t-1", [])

    assert graph.threads == {}


def test_a_non_numeric_checkpoint_is_rejected():
    store = LangGraphConversationStore(FakeCheckpointedGraph())

    with pytest.raises(ValueError, match="must be a message count"):
        store.fork("t-1", checkpoint_id="abc")


def test_checkpoints_enumerate_the_fork_points():
    store = InMemoryConversationStore()
    store.append("t-1", [HumanMessage(content="a"), AIMessage(content="b")])

    assert store.checkpoints("t-1") == ["0", "1", "2"]


def test_langgraph_checkpoints_enumerate_the_fork_points():
    store = LangGraphConversationStore(FakeCheckpointedGraph())
    store.append("t-1", [HumanMessage(content="a")])

    assert store.checkpoints("t-1") == ["0", "1"]


# ----------------------------------------------------------------------
# Structured extraction adapter
# ----------------------------------------------------------------------


class FakeRunnable:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response

    def invoke(self, _prompt: str) -> dict[str, Any]:
        return self._response


class FakeLLM:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response
        self.include_raw: bool | None = None

    def with_structured_output(self, _schema, include_raw: bool = False):
        self.include_raw = include_raw
        return FakeRunnable(self._response)


def test_the_adapter_satisfies_the_port():
    assert isinstance(LangChainStructuredExtractor(FakeLLM({})), StructuredExtractor)


def test_a_parsing_error_comes_back_as_data_not_an_exception():
    """The payload is what the retry feedback has to name."""
    raw = MagicMock()
    raw.content = '{"broken": true}'
    llm = FakeLLM(
        {"raw": raw, "parsed": None, "parsing_error": "quantity: not a number"}
    )

    attempt = LangChainStructuredExtractor(llm).extract(
        instructions="Extract it.", document="doc", schema=MagicMock()
    )

    assert attempt.conforms is False
    assert attempt.schema_errors == ("quantity: not a number",)
    assert attempt.raw == {"content": '{"broken": true}'}


def test_include_raw_is_always_requested():
    """Without it a violation raises and the payload is lost."""
    llm = FakeLLM({"raw": None, "parsed": None, "parsing_error": "x"})

    LangChainStructuredExtractor(llm).extract(
        instructions="i", document="d", schema=MagicMock()
    )

    assert llm.include_raw is True


def test_a_missing_raw_response_is_tolerated():
    llm = FakeLLM({"raw": None, "parsed": None, "parsing_error": "x"})

    attempt = LangChainStructuredExtractor(llm).extract(
        instructions="i", document="d", schema=MagicMock()
    )

    assert attempt.raw is None


# ----------------------------------------------------------------------
# Toolset scoping
# ----------------------------------------------------------------------


def _tool(name: str) -> Any:
    tool = MagicMock()
    tool.name = name
    return tool


def test_an_allow_list_narrows_the_toolset():
    tools = [_tool("web_search"), _tool("process_refund"), _tool("load_document")]
    agent = AgentDefinition(
        name="researcher",
        description="Researches.",
        system_prompt="x",
        allowed_tools=("web_search", "load_document"),
    )

    scoped = scope_tools(tools, agent)

    assert [tool_name(t) for t in scoped] == ["web_search", "load_document"]


def test_an_empty_allow_list_keeps_everything():
    tools = [_tool("a"), _tool("b")]
    agent = AgentDefinition(name="all", description="Anything.", system_prompt="x")

    assert len(scope_tools(tools, agent)) == 2


def test_allowing_a_tool_that_does_not_exist_fails_loudly():
    agent = AgentDefinition(
        name="researcher",
        description="Researches.",
        system_prompt="x",
        allowed_tools=("nonexistent",),
    )

    with pytest.raises(ValueError, match="tools that do not exist: nonexistent"):
        scope_tools([_tool("web_search")], agent)


def test_an_oversized_toolset_is_warned_about(caplog):
    """Scoping that scopes nothing is worse than none, so it says so."""
    tools = [_tool(f"tool_{i}") for i in range(18)]
    agent = AgentDefinition(name="generalist", description="All.", system_prompt="x")

    with caplog.at_level("WARNING"):
        scope_tools(tools, agent)

    assert "Selection reliability drops" in caplog.text


def test_a_well_scoped_toolset_is_silent(caplog):
    tools = [_tool(f"tool_{i}") for i in range(4)]
    agent = AgentDefinition(name="focused", description="Some.", system_prompt="x")

    with caplog.at_level("WARNING"):
        scope_tools(tools, agent)

    assert caplog.text == ""


def test_the_sqlite_checkpointer_is_a_real_saver(tmp_path):
    """It used to be an un-entered context manager (backlog B-05)."""
    from langgraph.checkpoint.base import BaseCheckpointSaver

    saver = build_checkpointer("sqlite", sqlite_path=str(tmp_path / "c.sqlite"))

    assert isinstance(saver, BaseCheckpointSaver)
    assert (tmp_path / "c.sqlite").exists()


def test_the_sqlite_path_may_start_with_a_tilde(tmp_path, monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    monkeypatch.setenv("HOME", str(tmp_path))

    build_checkpointer("sqlite", sqlite_path="~/data/c.sqlite")

    assert (tmp_path / "data" / "c.sqlite").exists()


def test_a_missing_sqlite_package_says_what_to_install(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.sqlite", None)

    with pytest.raises(RuntimeError, match="uv sync --extra sqlite"):
        build_checkpointer("sqlite")
