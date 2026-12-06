"""Coroutine-only tools must run through the synchronous tool node (B-04).

Every tool ``langchain-mcp-adapters`` builds has a coroutine and no ``func``.
The graph's tool node is synchronous, so those tools were discovered, bound
and described to the model, and then failed on every call with
``StructuredTool does not support sync invocation`` — reported to the model as
a *retryable* error, which invites it to call the same dead tool again.

The last test starts a real MCP server over stdio. Nothing here needs a
network or a model.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import sys
import textwrap
import threading
from contextlib import ExitStack
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool, tool

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.prompts.defaults import REFLECTION_SYSTEM_PROMPT
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.tools.mcp import build_mcp_tools
from agent_starter_demo.infrastructure.tools.sync_bridge import (
    ensure_sync_invocable,
    run_coroutine_sync,
)

_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


async def _add(a: int, b: int) -> str:
    """Add two integers."""
    await asyncio.sleep(0)
    return str(a + b)


def _coroutine_only_tool() -> StructuredTool:
    return StructuredTool.from_function(coroutine=_add, name="add", description="Add.")


class OneToolCallModel:
    """Calls one tool, then answers with whatever the tool returned."""

    def __init__(self, name: str, args: dict) -> None:
        self._name = name
        self._args = args

    def bind_tools(self, *_args, **_kwargs) -> OneToolCallModel:
        return self

    def invoke(self, messages, *_args, **_kwargs) -> AIMessage:
        first = messages[0]
        if (
            isinstance(first, SystemMessage)
            and first.content == REFLECTION_SYSTEM_PROMPT
        ):
            return AIMessage("DONE")
        results = [m for m in messages if isinstance(m, ToolMessage)]
        if results:
            return AIMessage(
                f"The tool said: {results[-1].content}",
                response_metadata={"finish_reason": "stop"},
            )
        return AIMessage(
            "",
            tool_calls=[{"name": self._name, "args": self._args, "id": "call-1"}],
            response_metadata={"finish_reason": "tool_calls"},
        )


def _run_graph(tools: list, model: OneToolCallModel) -> dict:
    config = AgentConfig(_env_file=None, openai_api_key="test-key", max_iterations=1)
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=model))
            except (AttributeError, ModuleNotFoundError):
                continue
        graph = build_graph(config, tools)
    return graph.invoke({"messages": [HumanMessage(content="go")]})


def _installed_graph_has_tools() -> bool:
    """Whether the graph ``build_graph`` compiles can call a tool at all."""
    config = AgentConfig(_env_file=None, openai_api_key="test-key")
    return "tools" in build_graph(config, []).get_graph().nodes


requires_tools = pytest.mark.skipif(
    not _installed_graph_has_tools(),
    reason="this graph shape has no tool node",
)


def _tool_messages(result: dict) -> list[ToolMessage]:
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


class TestTheBridge:
    def test_a_coroutine_only_tool_gains_a_sync_entry_point(self):
        bridged = ensure_sync_invocable(_coroutine_only_tool())

        assert bridged.invoke({"a": 2, "b": 3}) == "5"

    def test_the_original_tool_is_left_alone(self):
        original = _coroutine_only_tool()

        ensure_sync_invocable(original)

        assert original.func is None

    def test_the_async_path_still_works(self):
        bridged = ensure_sync_invocable(_coroutine_only_tool())

        assert asyncio.run(bridged.ainvoke({"a": 2, "b": 3})) == "5"

    def test_a_sync_tool_is_returned_untouched(self):
        @tool
        def shout(text: str) -> str:
            """Upper-case the text."""
            return text.upper()

        assert ensure_sync_invocable(shout) is shout

    def test_something_that_is_not_a_tool_is_returned_untouched(self):
        def plain(text: str) -> str:
            return text

        assert ensure_sync_invocable(plain) is plain

    def test_it_works_inside_a_thread_that_already_runs_a_loop(self):
        """A notebook cell: ``asyncio.run`` would refuse to start here."""
        bridged = ensure_sync_invocable(_coroutine_only_tool())

        async def cell() -> str:
            return bridged.invoke({"a": 1, "b": 1})

        assert asyncio.run(cell()) == "2"

    def test_an_exception_reaches_the_caller(self):
        async def explode() -> None:
            raise PermissionError("forbidden")

        with pytest.raises(PermissionError, match="forbidden"):
            run_coroutine_sync(explode())

    def test_the_callers_context_is_carried_across(self):
        marker: contextvars.ContextVar[str] = contextvars.ContextVar("marker")
        marker.set("this run")

        async def read() -> str:
            return marker.get()

        assert run_coroutine_sync(read()) == "this run"

    def test_calls_from_several_threads_share_one_loop(self):
        seen: list[int] = []

        async def loop_id() -> int:
            return id(asyncio.get_running_loop())

        def worker() -> None:
            seen.append(run_coroutine_sync(loop_id()))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(seen) == 4
        assert len(set(seen)) == 1

    def test_calling_from_the_loops_own_thread_fails_instead_of_hanging(self):
        async def nested() -> None:
            async def inner() -> None:
                return None

            run_coroutine_sync(inner())

        with pytest.raises(RuntimeError, match="own thread"):
            run_coroutine_sync(nested())


@requires_tools
class TestThroughTheCompiledGraph:
    def test_a_coroutine_only_tool_runs(self):
        result = _run_graph(
            [_coroutine_only_tool()], OneToolCallModel("add", {"a": 2, "b": 3})
        )

        (message,) = _tool_messages(result)
        assert message.content == "5"
        assert result["messages"][-1].content == "The tool said: 5"

    def test_a_failure_inside_the_coroutine_is_still_an_envelope(self):
        async def denied(path: str) -> str:
            """Read a file."""
            raise PermissionError(f"cannot read {path}")

        guarded = StructuredTool.from_function(
            coroutine=denied, name="read_file", description="Read a file."
        )

        result = _run_graph([guarded], OneToolCallModel("read_file", {"path": "/x"}))

        (message,) = _tool_messages(result)
        envelope = ToolResultEnvelope.model_validate_json(message.content)
        assert envelope.error_category is ErrorCategory.PERMISSION
        assert envelope.is_retryable is False


SERVER = textwrap.dedent(
    """
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("records")


    @server.tool()
    def lookup_record(record_id: str) -> str:
        \"\"\"Look up one record by id.\"\"\"
        return f"record {record_id}: open"


    if __name__ == "__main__":
        server.run("stdio")
    """
)


@requires_tools
def test_a_real_mcp_tool_runs_through_the_compiled_graph(tmp_path):
    """Discovery always worked; this is the half that did not."""
    pytest.importorskip("mcp.server.fastmcp")
    script = tmp_path / "records_server.py"
    script.write_text(SERVER)
    servers = {
        "records": {
            "command": sys.executable,
            "args": [str(script)],
            "transport": "stdio",
        }
    }
    config = AgentConfig(
        _env_file=None,
        mcp_tools_enabled=True,
        mcp_server_config_json=json.dumps(servers),
        mcp_load_timeout_seconds=30,
    )

    tools = asyncio.run(build_mcp_tools(config))
    assert [t.name for t in tools] == ["lookup_record"]

    result = _run_graph(tools, OneToolCallModel("lookup_record", {"record_id": "r-17"}))

    (message,) = _tool_messages(result)
    assert "record r-17: open" in str(message.content)
    assert "does not support sync invocation" not in str(message.content)
