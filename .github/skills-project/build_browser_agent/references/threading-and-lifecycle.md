# Threads, async code and browser lifecycle

## The failure

Sync Playwright objects belong to the thread that created them. Use a page
from any other thread and Playwright fails with
`greenlet.error: cannot switch to a different thread` **[proven: production]**.

A LangGraph agent calls tools from several places, and none of them is the
thread that opened the browser:

| Caller | Where the tool runs | Evidence |
|---|---|---|
| Stock `ToolNode` | an executor thread per call, even one call at a time | **[proven: production; template, `test_without_the_worker_a_thread_bound_page_breaks_in_the_tool_node`]** |
| FastAPI | the request's worker pool | **[proven: production]** |
| LangGraph Studio, any `async def` caller | inside a running event loop, where the sync API refuses to start: *"It looks like you are using Playwright Sync API inside the asyncio loop"* | **[proven: template, live, `test_sync_playwright_refuses_to_start_inside_an_event_loop`]** |

A production browser agent built from this template fixed each caller
separately: a `SequentialToolNode` that called tools on the graph's thread,
and a single-thread `AgentRuntime` actor for the API. Both fixes treated
symptoms of the same fact, so the template fixes it once, at the browser.

## The pattern: a thread that owns the browser

`infrastructure/browser/worker.py`, `BrowserWorker`:

- One dedicated thread opens the browser, runs every operation and closes it.
- Callers on any thread submit a **job**, a function of the owned session,
  and wait for its result. Jobs run one at a time, in order.
- A job returns plain data. A `Page` or `Locator` that escaped would be
  unusable on the caller's thread.
- The thread starts on the first call, so building an agent launches nothing
  **[proven: template, `test_nothing_is_launched_until_the_first_call`]**.
- A job that calls back into the worker runs inline instead of deadlocking.
- `acall()` lets async callers await without blocking their loop.

Because the fix lives in the browser layer, the graph keeps its stock tool
node and the graph builder stays unchanged. Many threads share one browser
**[proven: template, live, `test_many_threads_share_one_browser_thread`]**.

**Test thread identity, not call order.** That agent's first fix serialised
calls and still failed, because serial calls on different threads are still
on different threads. The template's fake resource raises when it is touched
off its own thread, as Playwright does.

## Sync or async Playwright

| Choose | When |
|---|---|
| **Sync API on a `BrowserWorker`** (default) | The agent's tool node is synchronous, as it is in the graph this repository ships. One page at a time is enough. |
| **Async API on a dedicated event-loop thread** **[guidance]** | The whole runtime is async (`ainvoke`, async tools) and you need several pages or contexts working concurrently. Run one loop in its own thread, submit coroutines with `asyncio.run_coroutine_threadsafe`, and keep the same rule: plain data out. |

Either way the browser has one owner. Never create async Playwright objects
on one loop and await them on another.

## Lifecycle ownership

- **Whoever builds the toolkit owns it.** `shared_browser_toolkit()` is the
  process's one toolkit, closed at exit or by `close_shared_browser_toolkit()`;
  `build_browser_toolkit()` builds a private one that its caller closes
  (`close()` or a `with` block). An `atexit` hook closes either at process
  exit, so a CLI run needs nothing.
- **One toolkit per process**, never one per request or per graph build.
  `build_local_tools` runs on every graph build, which is why it uses the
  shared toolkit. A toolkit per request leaks a browser per request, and with
  a persistent profile the second one fails on the profile lock.
- **Timeouts nest**, from inner to outer: Playwright's operation timeout
  (`BROWSER_OPERATION_TIMEOUT_SECONDS`), then the worker's call timeout
  (`BROWSER_CALL_TIMEOUT_SECONDS`), then the agent's `MAX_WALL_CLOCK_SECONDS`,
  then whoever calls the agent. A running job cannot be interrupted, so only
  the operation timeout stops a slow page; the call timeout only stops the
  caller from waiting. The operation timeout is one budget per read, shared
  by the navigation, the ready-selector wait and any settling (otherwise each
  step could spend it in full), and `BrowserSettings` refuses a call timeout
  that is not longer than twice it, for headroom **[proven: template,
  `test_every_wait_shares_one_deadline_for_the_read`]**.
  The production agent learned the outer edge: a peer that bounds its turn at
  90 s cannot call an agent allowed 300 s, or the agent keeps working on an
  answer nobody reads **[proven: production]**.

## Crashes and restarts

When a job fails because the browser, context or page is gone
(`TargetClosedError`, "has been closed"), the worker closes what is left, and
the **next** call launches a new browser. That failing call returns a
`TRANSIENT` envelope **[proven: template, live,
`test_a_dead_browser_is_replaced_on_the_next_call`]**.

Two races are handled, and are worth knowing if you write your own owner:

- The worker detaches its queue *before* reporting the fatal error. Otherwise
  a retry made the moment the error arrives queues on the dying thread.
- A relaunch waits for the old thread to finish closing. A persistent profile
  admits one Chromium at a time, so a relaunch racing the teardown fails on
  the profile lock.

A launch slower than `start_timeout` is reported as unavailable. That browser
closes as soon as it comes up instead of running with no owner, and the next
call waits for it rather than launching a second browser beside it
**[proven: template, `test_a_launcher_that_hangs_is_reported_unavailable_and_closed_later`,
`test_a_call_after_a_slow_launch_waits_instead_of_launching_beside_it`]**.
`acall` submits off the event loop too, so an async caller's loop keeps
running during a launch
(`test_async_callers_do_not_block_the_loop_while_the_browser_launches`).
