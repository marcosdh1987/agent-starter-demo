"""The browser-owning thread: affinity, ordering, timeouts, restart, shutdown.

A production browser agent built from this template learned that call order is
not the property to test: the stock tool node ran browser calls one at a time
and still broke Playwright, because they ran on *different threads*. So the
central assertion here is thread identity: whoever calls, the resource is only
ever touched by the one thread that opened it.

The resource is a fake that refuses to be used from any thread but its own,
the same rule sync Playwright enforces.
"""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from agent_starter_demo.infrastructure.browser.worker import (
    BrowserCallTimeout,
    BrowserClosed,
    BrowserUnavailable,
    BrowserWorker,
)


class ThreadBoundResource:
    """Raises if touched from any thread other than the one that created it."""

    def __init__(self) -> None:
        self.owner = threading.get_ident()
        self.closed = False
        self.touched_by: list[int] = []

    def touch(self, value: object = None) -> object:
        here = threading.get_ident()
        if here != self.owner:
            raise RuntimeError("cannot switch to a different thread")
        if self.closed:
            raise RuntimeError("Target page, context or browser has been closed")
        self.touched_by.append(here)
        return value


class Launcher:
    """Counts launches and closes, and can be told to fail."""

    def __init__(self, *, fail: Exception | None = None) -> None:
        self.fail = fail
        self.opened: list[ThreadBoundResource] = []
        self.closed = 0

    @contextmanager
    def __call__(self):
        if self.fail is not None:
            raise self.fail
        resource = ThreadBoundResource()
        self.opened.append(resource)
        try:
            yield resource
        finally:
            resource.closed = True
            self.closed += 1


@pytest.fixture
def launcher() -> Launcher:
    return Launcher()


@pytest.fixture
def worker(launcher):
    instance = BrowserWorker(launcher, call_timeout=5, start_timeout=5)
    yield instance
    instance.close()


def test_nothing_is_launched_until_the_first_call(launcher, worker):
    assert launcher.opened == []
    assert not worker.running
    assert worker.owner_thread_id is None

    worker.call(lambda r: r.touch())

    assert len(launcher.opened) == 1
    assert worker.running
    assert worker.launches == 1


def test_calls_from_many_threads_all_run_on_the_owner_thread(launcher, worker):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: worker.call(lambda r: r.touch(i)), range(40)))

    resource = launcher.opened[0]
    assert results == list(range(40))
    assert set(resource.touched_by) == {resource.owner}
    assert worker.owner_thread_id == resource.owner
    assert resource.owner != threading.get_ident()


def test_jobs_run_one_at_a_time_in_submission_order(worker):
    seen: list[int] = []
    active = []

    def job(i):
        def run(resource):
            active.append(i)
            assert len(active) == 1, "two jobs overlapped"
            seen.append(i)
            time.sleep(0.001)
            active.pop()
            return i

        return run

    futures = [worker.submit(job(i)) for i in range(20)]

    assert [future.result(5) for future in futures] == list(range(20))
    assert seen == list(range(20))


def test_a_job_exception_reaches_the_caller_and_the_worker_survives(worker):
    with pytest.raises(KeyError, match="boom"):
        worker.call(lambda r: {}["boom"])

    assert worker.call(lambda r: r.touch("still alive")) == "still alive"
    assert worker.launches == 1


def test_a_slow_job_times_out_for_the_caller_only(worker):
    release = threading.Event()

    with pytest.raises(BrowserCallTimeout, match=r"0\.05s"):
        worker.call(lambda r: release.wait(5), timeout=0.05)

    release.set()
    assert worker.call(lambda r: "after") == "after"


def test_a_queued_job_whose_caller_gave_up_is_dropped(worker):
    release = threading.Event()
    ran: list[str] = []
    blocker = worker.submit(lambda r: release.wait(5))

    with pytest.raises(BrowserCallTimeout):
        worker.call(lambda r: ran.append("late"), timeout=0.05)
    release.set()
    blocker.result(5)
    worker.call(lambda r: None)

    assert ran == []


def test_a_launch_failure_is_reported_and_retried_on_the_next_call():
    launcher = Launcher(fail=FileNotFoundError("Executable doesn't exist"))
    worker = BrowserWorker(launcher, call_timeout=5, start_timeout=5)
    try:
        with pytest.raises(BrowserUnavailable, match="Executable doesn't exist"):
            worker.call(lambda r: None)

        launcher.fail = None
        assert worker.call(lambda r: r.touch("recovered")) == "recovered"
    finally:
        worker.close()


def test_a_launcher_that_hangs_is_reported_unavailable_and_closed_later():
    started = threading.Event()
    closed = threading.Event()

    @contextmanager
    def hanging():
        started.set()
        time.sleep(0.2)
        try:
            yield ThreadBoundResource()
        finally:
            closed.set()

    worker = BrowserWorker(hanging, call_timeout=5, start_timeout=0.05)

    with pytest.raises(BrowserUnavailable, match="did not start"):
        worker.call(lambda r: None)
    assert started.is_set()
    # The late launch must not leave a browser running with no owner.
    assert closed.wait(2)


def test_a_fatal_error_closes_the_resource_and_the_next_call_relaunches(launcher):
    worker = BrowserWorker(
        launcher,
        call_timeout=5,
        start_timeout=5,
        is_fatal=lambda exc: "has been closed" in str(exc),
    )
    try:
        worker.call(lambda r: r.touch())

        def crash(resource):
            resource.closed = True
            resource.touch()

        with pytest.raises(RuntimeError, match="has been closed"):
            worker.call(crash)

        assert worker.call(lambda r: r.touch("fresh")) == "fresh"
        assert worker.launches == 2
        assert launcher.closed == 1
        first, second = launcher.opened
        assert first is not second
    finally:
        worker.close()


def test_jobs_queued_behind_a_fatal_error_fail_as_closed(launcher):
    worker = BrowserWorker(
        launcher, call_timeout=5, start_timeout=5, is_fatal=lambda exc: True
    )
    try:
        release = threading.Event()

        def crash(resource):
            release.wait(5)
            raise RuntimeError("browser crashed")

        crashing = worker.submit(crash)
        queued = worker.submit(lambda r: "never")
        release.set()

        with pytest.raises(RuntimeError, match="crashed"):
            crashing.result(5)
        with pytest.raises(BrowserClosed):
            queued.result(5)
    finally:
        worker.close()


def test_a_job_that_calls_back_into_the_worker_runs_inline(worker):
    def outer(resource):
        return worker.call(lambda inner: inner is resource)

    assert worker.call(outer) is True


def test_close_finishes_queued_work_then_closes_the_resource(launcher, worker):
    futures = [worker.submit(lambda r, i=i: r.touch(i)) for i in range(5)]

    worker.close()

    assert [future.result(1) for future in futures] == list(range(5))
    assert launcher.closed == 1
    assert not worker.running


def test_close_is_idempotent_and_refuses_new_work(worker):
    worker.call(lambda r: None)
    worker.close()
    worker.close()

    with pytest.raises(RuntimeError, match="closed"):
        worker.call(lambda r: None)


def test_closing_a_worker_that_never_started_launches_nothing(launcher):
    BrowserWorker(launcher).close()

    assert launcher.opened == []


def test_the_worker_is_a_context_manager(launcher):
    with BrowserWorker(launcher, call_timeout=5) as worker:
        worker.call(lambda r: None)

    assert launcher.closed == 1


def test_async_callers_await_without_blocking_the_loop(worker):
    async def main():
        ticks = 0
        release = threading.Event()

        async def ticker():
            nonlocal ticks
            while not release.is_set():
                ticks += 1
                await asyncio.sleep(0.001)

        task = asyncio.create_task(ticker())
        result = await worker.acall(lambda r: (time.sleep(0.05), r.touch("done"))[1])
        release.set()
        await task
        return result, ticks

    result, ticks = asyncio.run(main())

    assert result == "done"
    assert ticks > 1


def test_async_callers_time_out_too(worker):
    release = threading.Event()

    async def main():
        await worker.acall(lambda r: release.wait(5), timeout=0.05)

    with pytest.raises(BrowserCallTimeout):
        asyncio.run(main())
    release.set()


@pytest.mark.parametrize(("call", "start"), [(0, 1), (1, 0)])
def test_timeouts_must_be_positive(launcher, call, start):
    with pytest.raises(ValueError, match="positive"):
        BrowserWorker(launcher, call_timeout=call, start_timeout=start)


def test_a_close_that_cannot_finish_in_time_is_logged(caplog, launcher):
    worker = BrowserWorker(launcher, call_timeout=5, start_timeout=5)
    release = threading.Event()
    worker.submit(lambda r: release.wait(5))

    worker.close(timeout=0.05)
    release.set()

    assert "did not stop" in caplog.text


def test_an_error_closing_the_resource_is_logged_not_raised(caplog):
    @contextmanager
    def faulty():
        yield ThreadBoundResource()
        raise OSError("close failed")

    worker = BrowserWorker(faulty, call_timeout=5, start_timeout=5)
    worker.call(lambda r: None)
    worker.close()

    assert "Closing the browser raised" in caplog.text


def test_a_call_after_a_slow_launch_waits_instead_of_launching_beside_it():
    """Two browsers on one persistent profile is a lock failure, so never two."""
    open_now = 0
    peak = 0
    launches = 0
    guard = threading.Lock()

    @contextmanager
    def slow_first_launch():
        nonlocal open_now, peak, launches
        with guard:
            launches += 1
            first = launches == 1
        if first:
            time.sleep(0.3)
        with guard:
            open_now += 1
            peak = max(peak, open_now)
        try:
            yield ThreadBoundResource()
        finally:
            with guard:
                open_now -= 1

    worker = BrowserWorker(slow_first_launch, call_timeout=5, start_timeout=0.2)
    try:
        with pytest.raises(BrowserUnavailable, match="did not start"):
            worker.call(lambda r: None)

        assert worker.call(lambda r: r.touch("second")) == "second"
    finally:
        worker.close()

    assert peak == 1
    assert launches == 2


def test_async_callers_do_not_block_the_loop_while_the_browser_launches():
    @contextmanager
    def slow():
        time.sleep(0.2)
        yield ThreadBoundResource()

    worker = BrowserWorker(slow, call_timeout=5, start_timeout=5)

    async def main():
        ticks = 0
        done = asyncio.Event()

        async def ticker():
            nonlocal ticks
            while not done.is_set():
                ticks += 1
                await asyncio.sleep(0.005)

        task = asyncio.create_task(ticker())
        result = await worker.acall(lambda r: r.touch("launched"))
        done.set()
        await task
        return result, ticks

    try:
        result, ticks = asyncio.run(main())
    finally:
        worker.close()

    assert result == "launched"
    assert ticks > 5
