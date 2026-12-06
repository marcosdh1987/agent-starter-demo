"""A dedicated thread that owns a browser for its whole life.

Synchronous Playwright objects are bound to the thread that created them. Use
a page from another thread and Playwright fails with a greenlet
thread-switch error. A LangGraph agent calls tools from wherever it happens to
be: the stock ``ToolNode`` runs each call on an executor thread, the API runs
each request on a worker pool, and LangGraph Studio runs inside an event loop,
where the sync API refuses to start at all.

A production browser agent built from this template met all three and patched
each one where it surfaced: a sequential tool node for the graph, a
single-thread actor for the API. Both were symptoms of one fact, so here it is
fixed once, at the browser:

- One thread creates the browser, runs every operation on it, and closes it.
- A caller on any thread submits a *job* (a function of the browser) and waits
  for its result. Jobs run one at a time, in submission order.
- A job returns plain data. A page or locator that escaped the worker would be
  unusable on the caller's thread, so the rule is: **one tool call, one job,
  plain data out.**

Because the fix lives here, the graph keeps its stock tool node and the graph
builder does not change.

The worker is generic over what it owns, so its threading, timeout, restart
and shutdown behaviour is tested with a fake resource, without Playwright.
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import queue
import threading
from collections.abc import Callable
from concurrent.futures import (
    Future,
    TimeoutError as FutureTimeoutError,
)
from contextlib import AbstractContextManager
from typing import Any, Generic, TypeVar

logger = logging.getLogger(__name__)

ResourceT = TypeVar("ResourceT")
ResultT = TypeVar("ResultT")

Launcher = Callable[[], AbstractContextManager[ResourceT]]
"""Opens the owned resource. Called on the worker thread, never elsewhere."""


class BrowserUnavailable(RuntimeError):
    """The browser could not be started. Usually needs an operator, not a retry."""


class BrowserClosed(RuntimeError):
    """The browser went away while work was queued. A retry starts a new one."""


class BrowserCallTimeout(TimeoutError):
    """The caller stopped waiting. The job may still be running on the worker."""


_STOP = object()


class BrowserWorker(Generic[ResourceT]):
    """Run jobs against a resource that must stay on one thread.

    Parameters
    ----------
    launcher:
        Returns a context manager that opens the resource on entry and closes
        it on exit. Entered and exited on the worker thread.
    call_timeout:
        Default seconds :meth:`call` waits for a job. It bounds the *caller*;
        a running job cannot be interrupted, so whatever the job does must
        carry its own timeout (Playwright's default operation timeout).
    start_timeout:
        Seconds to wait for the launcher before reporting the browser
        unavailable.
    is_fatal:
        Decides whether an exception raised by a job means the resource is
        gone (a crashed or closed browser). A fatal error closes the resource;
        the next call launches a new one.
    name:
        Thread name, visible in thread dumps and logs.

    The thread starts on the first call, not on construction: building an
    agent that *could* use a browser launches nothing. ``close()`` stops it,
    and a process exit closes it too.
    """

    def __init__(
        self,
        launcher: Launcher[ResourceT],
        *,
        call_timeout: float = 45.0,
        start_timeout: float = 60.0,
        is_fatal: Callable[[BaseException], bool] | None = None,
        name: str = "browser-worker",
    ) -> None:
        if call_timeout <= 0 or start_timeout <= 0:
            raise ValueError("call_timeout and start_timeout must be positive")
        self._launcher = launcher
        self._call_timeout = call_timeout
        self._start_timeout = start_timeout
        self._is_fatal = is_fatal or (lambda _exc: False)
        self._name = name
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._jobs: queue.Queue[Any] | None = None
        self._resource: ResourceT | None = None
        self._owner: int | None = None
        self._closed = False
        self._launches = 0
        self._atexit_registered = False

    # -- introspection -----------------------------------------------------

    @property
    def running(self) -> bool:
        """True while the worker thread is alive and holds the resource."""
        thread = self._thread
        return thread is not None and thread.is_alive() and self._owner is not None

    @property
    def owner_thread_id(self) -> int | None:
        """``threading.get_ident()`` of the thread that owns the resource."""
        return self._owner

    @property
    def launches(self) -> int:
        """How many times the resource has been opened. Restarts add one."""
        return self._launches

    # -- calling -----------------------------------------------------------

    def call(
        self,
        job: Callable[[ResourceT], ResultT],
        *,
        timeout: float | None = None,
    ) -> ResultT:
        """Run ``job`` on the worker thread and return its result.

        Safe from any thread. A call made *from* the worker thread (a job that
        calls back into the worker) runs inline instead of deadlocking.

        Raises:
            BrowserUnavailable: if the resource could not be opened.
            BrowserClosed: if the resource went away before the job ran.
            BrowserCallTimeout: if the job did not finish within ``timeout``.
            Exception: whatever ``job`` raised, unchanged.
        """
        if self._owner is not None and threading.get_ident() == self._owner:
            assert self._resource is not None  # set before _owner, cleared after
            return job(self._resource)
        future = self.submit(job)
        wait = self._call_timeout if timeout is None else timeout
        try:
            return future.result(timeout=wait)
        except FutureTimeoutError as exc:
            # A job still waiting in the queue is dropped; one already running
            # cannot be stopped and finishes on its own operation timeout.
            future.cancel()
            raise BrowserCallTimeout(
                f"The browser did not answer within {wait:g}s."
            ) from exc

    async def acall(
        self,
        job: Callable[[ResourceT], ResultT],
        *,
        timeout: float | None = None,
    ) -> ResultT:
        """:meth:`call` for async callers: awaits without blocking the loop.

        ``submit`` can wait for a launch, so it runs off the loop too.
        """
        future = await asyncio.to_thread(self.submit, job)
        wait = self._call_timeout if timeout is None else timeout
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout=wait)
        except TimeoutError as exc:
            future.cancel()
            raise BrowserCallTimeout(
                f"The browser did not answer within {wait:g}s."
            ) from exc

    def submit(self, job: Callable[[ResourceT], ResultT]) -> Future[ResultT]:
        """Queue ``job`` and return a future for its result."""
        future: Future[ResultT] = Future()
        with self._lock:
            if self._closed:
                raise RuntimeError("This browser worker has been closed.")
            jobs = self._ensure_running()
            jobs.put((job, future))
        return future

    # -- lifecycle ---------------------------------------------------------

    def close(self, timeout: float = 10.0) -> None:
        """Finish queued jobs, close the resource and stop the thread.

        Idempotent. After ``close()`` the worker accepts no more jobs.
        """
        with self._lock:
            self._closed = True
            thread, jobs = self._thread, self._jobs
            if self._atexit_registered:
                atexit.unregister(self.close)
                self._atexit_registered = False
        if thread is not None and thread.is_alive() and jobs is not None:
            jobs.put(_STOP)
            thread.join(timeout)
            if thread.is_alive():
                logger.warning(
                    "Browser worker %r did not stop within %gs.", self._name, timeout
                )

    def __enter__(self) -> BrowserWorker[ResourceT]:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- internals ---------------------------------------------------------

    def _ensure_running(self) -> queue.Queue[Any]:
        """Start the worker thread if it is not running. Called under the lock."""
        previous, current = self._thread, self._jobs
        if previous is not None and previous.is_alive() and current is not None:
            return current
        if previous is not None and previous.is_alive():
            # The previous browser lost its resource and is still closing it,
            # or is still finishing a launch its caller gave up on. Wait: a
            # persistent profile admits one Chromium at a time, so a launch
            # racing it would fail on the profile lock.
            previous.join(self._start_timeout)
            if previous.is_alive():
                raise BrowserUnavailable(
                    "The previous browser is still closing; try again shortly."
                )

        jobs: queue.Queue[Any] = queue.Queue()
        ready = threading.Event()
        failure: list[BaseException] = []
        opened: list[Any] = []
        thread = threading.Thread(
            target=self._run,
            args=(jobs, ready, failure, opened),
            name=self._name,
            # A forgotten close() must not hang interpreter exit; the atexit
            # hook below still closes the browser cleanly first.
            daemon=True,
        )
        thread.start()
        if not ready.wait(self._start_timeout):
            # The launch may still succeed later. Queue a stop so that browser
            # closes the moment it comes up instead of running unowned, and
            # record the thread with no queue: the next call then waits for it
            # to finish (the join above) instead of launching a second browser
            # beside it, which a persistent profile would refuse.
            jobs.put(_STOP)
            self._thread, self._jobs = thread, None
            raise BrowserUnavailable(
                f"The browser did not start within {self._start_timeout:g}s."
            )
        if failure:
            raise BrowserUnavailable(
                f"The browser could not be started: {failure[0]}"
            ) from failure[0]

        # Registered here, under the lock and only after a successful start,
        # never by the thread itself: a launch that finished after its caller
        # gave up must not overwrite the state of the worker that replaced it.
        self._thread, self._jobs = thread, jobs
        self._resource, self._owner = opened[0], thread.ident
        self._launches += 1
        if not self._atexit_registered:
            atexit.register(self.close)
            self._atexit_registered = True
        return jobs

    def _run(
        self,
        jobs: queue.Queue[Any],
        ready: threading.Event,
        failure: list[BaseException],
        opened: list[Any],
    ) -> None:
        try:
            manager = self._launcher()
            resource = manager.__enter__()
        except BaseException as exc:  # reported to the caller, not swallowed
            failure.append(exc)
            ready.set()
            return

        opened.append(resource)
        ready.set()
        try:
            self._serve(jobs, resource)
        finally:
            # Normally already detached: `close()` refuses new work and a fatal
            # error detaches before reporting. Not under the lock, because
            # `_ensure_running` may hold it while joining this very thread.
            if self._jobs is jobs:
                self._jobs = None
            if self._owner == threading.get_ident():
                self._owner = None
                self._resource = None
            try:
                manager.__exit__(None, None, None)
            except Exception:
                logger.warning("Closing the browser raised.", exc_info=True)
            self._fail_pending(jobs)

    def _serve(self, jobs: queue.Queue[Any], resource: ResourceT) -> None:
        while True:
            item = jobs.get()
            if item is _STOP:
                return
            job, future = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(job(resource))
            except BaseException as exc:
                if self._is_fatal(exc):
                    # Detach before the caller hears about it, so a retry made
                    # the moment it does starts a new browser instead of
                    # queueing on this dying one.
                    with self._lock:
                        if self._jobs is jobs:
                            self._jobs = None
                    logger.warning(
                        "Browser worker %r lost its browser (%s); the next call "
                        "starts a new one.",
                        self._name,
                        type(exc).__name__,
                    )
                    future.set_exception(exc)
                    return
                future.set_exception(exc)

    @staticmethod
    def _fail_pending(jobs: queue.Queue[Any]) -> None:
        """Fail every job still queued when the thread stops."""
        while True:
            try:
                item = jobs.get_nowait()
            except queue.Empty:
                return
            if item is _STOP:
                continue
            _job, future = item
            if future.set_running_or_notify_cancel():
                future.set_exception(
                    BrowserClosed("The browser closed before this call ran.")
                )


__all__ = [
    "BrowserCallTimeout",
    "BrowserClosed",
    "BrowserUnavailable",
    "BrowserWorker",
    "Launcher",
]
