"""Graph entrypoint for the LangGraph Agent Server (``langgraph dev`` / Studio).

``langgraph.json`` names :func:`make_graph`, not :func:`build_graph`, and the
indirection is load-bearing for three reasons, each observed against
``langgraph-api`` 0.13 rather than assumed:

1. **The server classifies a factory by its parameters.** It accepts 0, 1
   (``config`` or a ``ServerRuntime``) or 2. ``build_graph`` has six, so the
   server refused to load it — ``GraphLoadError: Graph factory ... must take 0,
   1, or 2 arguments`` — and with fewer it would pass its own
   ``RunnableConfig`` where ``build_graph`` expects an ``AgentConfig``.
2. **The server calls the factory on every request**, on its event loop, and
   logs any generation slower than 100 ms. Building this graph constructs a
   provider client, may fetch prompts from Langfuse and may connect to MCP
   servers: blocking work that the dev server's ``blockbuster`` guard rejects
   on the loop. So the graph is built once, in a worker thread, and the
   compiled object is returned from then on.
3. **The server owns persistence.** It injects its own checkpointer and store,
   and refuses graphs that bring their own, so this graph is compiled without
   one whatever ``CHECKPOINTER`` says.

Everything else is shared with the FastAPI server and the CLI: the same
``AgentConfig`` (read from ``.env``), the same tool loader
(:func:`~agent_starter_demo.infrastructure.tools.dynamic.build_process_tools`) and
the same :func:`build_graph`. A derived agent that wires a ``policy`` or a
``tool_choice`` in ``agent.py`` should pass the same ones in
:func:`build_studio_graph`, or Studio will run a less-guarded graph than
production does.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.tools.dynamic import build_process_tools

logger = logging.getLogger(__name__)

_build_lock = threading.Lock()
_graph: Any = None


def build_studio_graph(config: AgentConfig | None = None) -> Any:
    """Build the graph the Agent Server serves.

    Blocking: it may construct network clients and load remote tools. Call it
    from a worker thread, never from a running event loop — ``asyncio.run``
    below would raise there, and that is the point.
    """
    config = config or AgentConfig()
    tools = asyncio.run(build_process_tools(config))
    graph = build_graph(config, tools, checkpointer=None)
    logger.info(
        "Studio graph built (provider=%s, tools=%d).",
        config.active_model_provider,
        len(tools),
    )
    return graph


def _cached_graph() -> Any:
    """Build on first use, under a lock so concurrent first requests build once."""
    global _graph
    with _build_lock:
        if _graph is None:
            _graph = build_studio_graph()
        return _graph


async def make_graph() -> Any:
    """Zero-argument graph factory named in ``langgraph.json``.

    The first call builds the graph off the event loop; every later call
    returns the same compiled object, which is what keeps per-request graph
    generation well under the server's 100 ms warning threshold.
    """
    if _graph is not None:
        return _graph
    return await asyncio.to_thread(_cached_graph)


def reset_studio_graph() -> None:
    """Forget the cached graph. For tests; the dev server reloads the process."""
    global _graph
    with _build_lock:
        _graph = None


__all__ = ["build_studio_graph", "make_graph", "reset_studio_graph"]
