"""Running coroutine-only tools from the synchronous tool node.

The graph's nodes are synchronous, and so is the ``ToolNode`` call inside
``execute_tools``. A tool that only has a coroutine — every tool
``langchain-mcp-adapters`` builds, and any ``StructuredTool(coroutine=...)`` —
then fails with ``StructuredTool does not support sync invocation``. The tool
was discovered, described to the model and bound; it just never ran.

:func:`ensure_sync_invocable` gives such a tool a synchronous entry point that
runs its coroutine on one long-lived event loop owned by this module.

Why a dedicated loop rather than ``asyncio.run`` per call:

- ``asyncio.run`` refuses to start inside a thread that already runs a loop,
  which is where a notebook cell executes.
- An MCP client that keeps a session open binds it to the loop that opened it;
  a fresh loop per call cannot reuse it.

The loop's thread is a daemon started on first use, so a process that never
calls a coroutine-only tool never starts it.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Coroutine

_THREAD_NAME = "langchain-agent-tool-loop"

_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None


def _bridge_loop() -> asyncio.AbstractEventLoop:
    """Return the shared loop, starting its thread the first time."""
    global _loop, _thread
    with _lock:
        if _loop is None or _thread is None or not _thread.is_alive():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=loop.run_forever, name=_THREAD_NAME, daemon=True
            )
            thread.start()
            _loop, _thread = loop, thread
        return _loop


def run_coroutine_sync(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """Run ``coroutine`` to completion on the bridge loop and return its result.

    The caller's context variables are carried across, so the tool still sees
    the run it belongs to. An exception raised by the coroutine is re-raised
    here, in the calling thread.

    Raises:
        RuntimeError: when called from the bridge loop's own thread. Waiting
            there for a task that needs the same thread would never return.
    """
    loop = _bridge_loop()
    if threading.current_thread() is _thread:
        coroutine.close()
        raise RuntimeError(
            "A coroutine-only tool was invoked synchronously from the tool "
            "loop's own thread; await it instead."
        )

    context = contextvars.copy_context()
    outcome: Future[Any] = Future()

    def _settle(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            outcome.cancel()
        elif (error := task.exception()) is not None:
            outcome.set_exception(error)
        else:
            outcome.set_result(task.result())

    def _start() -> None:
        loop.create_task(coroutine, context=context).add_done_callback(_settle)

    loop.call_soon_threadsafe(_start)
    return outcome.result()


def ensure_sync_invocable(tool: Any) -> Any:
    """Return ``tool``, given a synchronous entry point if it only had a coroutine.

    A tool that already runs synchronously, and anything that is not a
    ``StructuredTool``-shaped object, is returned untouched. The original tool
    is never mutated: a caller holding it keeps a coroutine-only tool.
    """
    coroutine = getattr(tool, "coroutine", None)
    if coroutine is None or getattr(tool, "func", None) is not None:
        return tool
    if not hasattr(tool, "model_copy"):
        return tool

    # `wraps` keeps the coroutine's signature visible: StructuredTool inspects
    # it to decide whether to pass `callbacks` and the run config.
    @functools.wraps(coroutine)
    def call(*args: Any, **kwargs: Any) -> Any:
        return run_coroutine_sync(coroutine(*args, **kwargs))

    return tool.model_copy(update={"func": call})


__all__ = ["ensure_sync_invocable", "run_coroutine_sync"]
