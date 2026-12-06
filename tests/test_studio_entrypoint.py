"""Tests for the LangGraph Agent Server entrypoint, ``infrastructure/graph/studio.py``.

``langgraph dev`` refused the old target (``builder.py:build_graph``, six
parameters) and, had it accepted it, would have called it on every request,
on its event loop, where building the graph does blocking work. ``make_graph``
exists to satisfy three server rules at once: a zero-argument factory, a graph
built once off the loop, and no checkpointer of its own. Each test below pins
one of those rules.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from contextlib import ExitStack
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.graph import studio

# Every module that may hold a `build_llm` binding for the installed shape; the
# same list as `tests/test_graph.py::patched_llm`, so no build reaches a model.
_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


@pytest.fixture(autouse=True)
def _fresh_cache():
    """The cache is process-global; no test may see another's graph."""
    studio.reset_studio_graph()
    yield
    studio.reset_studio_graph()


@pytest.fixture
def no_llm():
    """Patch `build_llm` wherever the installed graph shape binds it."""
    mock_llm = MagicMock()
    mock_llm.bind_tools.return_value = mock_llm
    with ExitStack() as stack:
        patched = 0
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=mock_llm))
            except (AttributeError, ModuleNotFoundError):
                continue
            patched += 1
        assert patched, "no build_llm binding found — the graph would call out"
        yield mock_llm


@pytest.fixture
def counting_build(monkeypatch):
    """Replace the real build with a counter; returns the list of built graphs."""
    built: list[object] = []

    def fake_build(config: AgentConfig | None = None) -> object:
        time.sleep(0.02)  # wide enough for concurrent first calls to overlap
        graph = object()
        built.append(graph)
        return graph

    monkeypatch.setattr(studio, "build_studio_graph", fake_build)
    return built


def _config(**overrides: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "_env_file": None,
        "openai_api_key": "test-key",
        "langfuse_enabled_flag": False,
        "mcp_tools_enabled_flag": False,
        "peer_agents_json": "{}",
    }
    values.update(overrides)
    return AgentConfig(**values)


# ---------------------------------------------------------------------------
# The factory's shape, as the Agent Server classifies it
# ---------------------------------------------------------------------------


def test_make_graph_takes_no_parameters():
    """With one parameter the server would pass its RunnableConfig into it."""
    assert inspect.signature(studio.make_graph).parameters == {}


def test_make_graph_is_a_coroutine_function():
    """Async, so the first build can leave the server's event loop."""
    assert inspect.iscoroutinefunction(studio.make_graph)


# ---------------------------------------------------------------------------
# Built once, then cached
# ---------------------------------------------------------------------------


def test_the_graph_is_built_once_across_repeated_awaits(counting_build):
    """The server calls the factory per request; only the first may build."""
    graphs = [asyncio.run(studio.make_graph()) for _ in range(5)]

    assert len(counting_build) == 1
    assert all(graph is counting_build[0] for graph in graphs)


def test_concurrent_first_requests_build_once(counting_build):
    """Two requests racing on a cold cache must not build two graphs."""

    async def burst() -> list[Any]:
        return await asyncio.gather(*(studio.make_graph() for _ in range(8)))

    graphs = asyncio.run(burst())

    assert len(counting_build) == 1
    assert {id(graph) for graph in graphs} == {id(counting_build[0])}


def test_the_first_build_runs_off_the_event_loop(monkeypatch):
    """Blocking work on the loop is what the dev server's guard rejects."""
    seen: dict[str, Any] = {}

    def fake_build(config: AgentConfig | None = None) -> object:
        seen["thread"] = threading.current_thread()
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            seen["loop"] = None
        else:
            seen["loop"] = "running"
        return object()

    monkeypatch.setattr(studio, "build_studio_graph", fake_build)
    asyncio.run(studio.make_graph())

    assert seen["thread"] is not threading.main_thread()
    assert seen["loop"] is None


def test_a_cached_graph_is_returned_without_another_thread_hop(
    counting_build, monkeypatch
):
    """The warm path is a plain return, well under the 100 ms warning."""
    first = asyncio.run(studio.make_graph())

    def must_not_run() -> object:
        raise AssertionError("the warm path dispatched to the builder again")

    monkeypatch.setattr(studio, "_cached_graph", must_not_run)

    assert asyncio.run(studio.make_graph()) is first


def test_reset_forces_a_rebuild(counting_build):
    first = asyncio.run(studio.make_graph())
    studio.reset_studio_graph()
    second = asyncio.run(studio.make_graph())

    assert len(counting_build) == 2
    assert first is not second


# ---------------------------------------------------------------------------
# build_studio_graph
# ---------------------------------------------------------------------------


def test_the_compiled_graph_brings_no_checkpointer(monkeypatch, no_llm):
    """The Agent Server injects its own and refuses a graph that has one.

    ``CHECKPOINTER=memory`` is set on purpose: Studio ignores it.
    """

    async def no_tools(config: AgentConfig) -> list[Any]:
        return []

    monkeypatch.setattr(studio, "build_process_tools", no_tools)

    graph = studio.build_studio_graph(_config(checkpointer="memory"))

    assert graph.checkpointer is None
    assert hasattr(graph, "get_graph")


def test_process_tools_reach_build_graph(monkeypatch):
    """Studio binds the same toolset as the API and the CLI, unfiltered."""
    sentinel_tools = [object(), object()]
    received: dict[str, Any] = {}

    async def fake_process_tools(config: AgentConfig) -> list[Any]:
        received["tools_config"] = config
        return sentinel_tools

    def fake_build_graph(config: AgentConfig, tools: list[Any], **kwargs: Any):
        received.update(config=config, tools=tools, kwargs=kwargs)
        return MagicMock(name="compiled")

    monkeypatch.setattr(studio, "build_process_tools", fake_process_tools)
    monkeypatch.setattr(studio, "build_graph", fake_build_graph)
    config = _config()

    studio.build_studio_graph(config)

    assert received["tools_config"] is config
    assert received["config"] is config
    assert received["tools"] is sentinel_tools
    assert received["kwargs"] == {"checkpointer": None}


def test_without_a_config_the_environment_one_is_used(monkeypatch):
    """The server passes nothing, so the graph reads ``.env`` like the API does."""
    received: dict[str, Any] = {}

    async def no_tools(config: AgentConfig) -> list[Any]:
        return []

    def fake_build_graph(config: AgentConfig, tools: list[Any], **kwargs: Any):
        received["config"] = config
        return MagicMock()

    monkeypatch.setattr(studio, "build_process_tools", no_tools)
    monkeypatch.setattr(studio, "build_graph", fake_build_graph)

    studio.build_studio_graph()

    assert isinstance(received["config"], AgentConfig)


def test_building_from_inside_a_running_loop_raises(monkeypatch):
    """Blocking by design: calling it on the loop must fail loudly, not stall."""
    created: list[Any] = []

    async def no_tools(config: AgentConfig) -> list[Any]:
        return []

    def tracking_tools(config: AgentConfig):
        coroutine = no_tools(config)
        created.append(coroutine)
        return coroutine

    monkeypatch.setattr(studio, "build_process_tools", tracking_tools)

    async def on_the_loop() -> None:
        studio.build_studio_graph(_config())

    try:
        with pytest.raises(RuntimeError, match="running event loop"):
            asyncio.run(on_the_loop())
    finally:
        for coroutine in created:
            coroutine.close()  # never awaited by design; silence the warning
