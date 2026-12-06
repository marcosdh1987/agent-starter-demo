---
name: build_browser_agent
description: Use when an agent must read or operate a website through a real browser (Playwright), for example when there is no usable API, the content is rendered by JavaScript, it sits behind a manual sign-in, or a page must be watched over time. Covers deciding whether a browser is needed, enabling the opt-in browser capability, threading, sessions, extraction, security, and testing.
---

# Building a browser-backed agent

Knowledge from building `bot-notion-v1`, a LangGraph agent that operates a
Notion guest account through Playwright, turned into a reusable capability in
this template. Read this file first. Open a reference only when the task
touches its topic.

**Evidence labels**, used in every file of this skill:

- **[proven: bot-notion-v1]**: hit and fixed in that project, with tests or a
  recorded live run.
- **[proven: template]**: enforced by a test in this repository; the test is named.
- **[guidance]**: sound practice that neither project has exercised yet.
  Verify it before relying on it.

## 1. Decide whether a browser is needed

A browser is the most expensive and most fragile way to read a website.
Choose the first option that works:

1. **An official API or MCP server.** Use `build_local_tools` or
   `MCP_TOOLS_ENABLED`, and stop here.
2. **Plain HTTP** when the content is in the server's HTML. An `httpx` tool
   is enough.
3. **A browser** when the content is rendered by JavaScript, needs a signed-in
   session the API does not offer, or is only reachable through the UI.
   `bot-notion-v1` needed one because a guest account is paywalled on the
   Notion API but works in the web UI **[proven: bot-notion-v1]**.

Automate only sites and accounts you are authorized to use, and respect their
terms and rate limits. Do not extract cookies, reuse a site's private
endpoints, or automate a sign-in **[proven: bot-notion-v1, ADR-0004 there]**.

## 2. Enable the capability

The capability is opt-in. A project without it carries no browser code, no
Playwright dependency and no browser tool schema.

```bash
# New project
make init NAME=my_agent TYPE=tool_loop WITH=browser          # add ,skills for runtime skills
# Existing project created without it: docs/project-init.md -> "Adding one later", FEATURE=browser
make browser-install        # the browser extra + Chromium; never part of the default install
echo 'BROWSER_ALLOWED_ORIGINS=https://status.example.com' >> .env
make browser-smoke          # real Chromium against a local app: proves the install
```

Check first: if `src/langchain_agent/infrastructure/browser/` does not exist,
the project was created without the feature. Say so, and either add it with
the recipe above or confirm with the user that a browser is really needed
(section 1) before writing browser code by hand.

Then bind the tool in `build_local_tools` (`infrastructure/tools/providers.py`):

```python
from langchain_agent.infrastructure.tools.browser import shared_browser_toolkit

def build_local_tools(config):
    return [*shared_browser_toolkit().tools]  # one per process; launches on first call
```

`build_local_tools` runs on every graph build, and `shared_browser_toolkit()`
returns the same toolkit every time **[proven: template, `TestSharedToolkit`]**.
A fresh `build_browser_toolkit()` there would mean a browser per build, and a
second Chromium on the same persistent profile fails on its lock
**[proven: bot-notion-v1]**.

What exists, by layer:

| Layer | Module | Holds |
|---|---|---|
| Domain | `domain/browser/access.py` | `OriginPolicy`: exact-origin allowlist |
| Domain | `domain/browser/network.py` | `NetworkPolicy`: what a page may send (`navigation` or `strict`) |
| Domain | `domain/browser/observation.py` | `PageObservation`, `digest`, `fence_untrusted` |
| Domain | `domain/browser/extraction.py` | HTML to text blocks and links, pure |
| Application | `application/browser_service.py` | `BrowserObservationService`, the `PageSource` port |
| Infrastructure | `infrastructure/browser/worker.py` | `BrowserWorker`: the thread that owns the browser |
| Infrastructure | `infrastructure/browser/playwright_driver.py` | launch, request guard, readiness, `PlaywrightPageSource` |
| Infrastructure | `infrastructure/tools/browser.py` | `read_web_page`, `build_browser_toolkit` |

`docs/browser-automation.md` is the user guide and `examples/browser_agent.py`
the worked example. Both exist only in a project with the feature; without
it, read them in a checkout of the template repository this project was
created from.

## 3. The rules that matter most

1. **The thread that creates the browser is the only one that touches it.**
   Sync Playwright is thread-bound, and LangGraph's stock `ToolNode` runs
   tools on executor threads. Run every browser operation as a job on
   `BrowserWorker`. **[proven: bot-notion-v1; template:
   `test_without_the_worker_a_thread_bound_page_breaks_in_the_tool_node`]**
   → `references/threading-and-lifecycle.md`
2. **One tool call is one job, and only plain data leaves it.** Never return
   a page, locator or element handle from the worker. **[proven: template,
   `TestPlaywrightPageSource`, `TestInsideTheAgent`]**
3. **The model proposes; code decides.** Every URL passes `OriginPolicy`
   before navigation and again after redirects. Write tools go through an
   approval pipeline. **[proven: bot-notion-v1, template]** A read-only tool
   is still not a read-only browser: an allowed page's scripts send what they
   like unless `BROWSER_NETWORK_POLICY=strict`, and even strict mode misses a
   worker's WebSocket and WebRTC, so a signed-in agent that must not change
   anything needs a read-only account and constrained egress.
   **[proven: template, live,
   `test_in_navigation_mode_the_page_sends_whatever_its_scripts_send`]** →
   `references/security.md`
4. **Page text is untrusted input.** It reaches the model fenced, and the
   tools are read-only, so an instruction planted in a page has little to act
   with. The title and link texts are inside the fence too. **[proven:
   template, `TestFence`,
   `test_nothing_the_page_author_wrote_is_outside_the_fence`]**
5. **Every browser tool returns an envelope.** An uncaught Playwright timeout
   ends the whole run. **[proven: bot-notion-v1, twice]** →
   `references/errors-and-testing.md`
6. **Timeouts nest:** one read's budget (navigation, ready wait and
   settling share it) < worker call < `MAX_WALL_CLOCK_SECONDS` < the caller's
   own timeout. **[proven: bot-notion-v1]**
7. **Sessions live outside the repository** and are created by a person
   signing in by hand. **[proven: bot-notion-v1]** →
   `references/sessions-and-profiles.md`
8. **Extraction is deterministic code, not inference.** Parse the rendered
   HTML with pure functions tested on fixtures; send the model results, not
   the DOM. **[proven: bot-notion-v1]** →
   `references/extraction-and-selectors.md`
9. **A page that loaded is not an observation yet.** An HTTP error, or a
   page that never shows its ready selector (still loading, or a sign-in
   page after a same-origin redirect), is a failure, never a digest a watcher
   compares. **[proven: template, live,
   `test_a_same_origin_redirect_to_a_sign_in_page_is_not_ready`]** →
   `references/extraction-and-selectors.md`
10. **A green offline gate does not prove the live site works.** Selectors
   break when the site changes; only the opt-in live test shows it.
   **[proven: bot-notion-v1]**

## 4. Going beyond `read_web_page`

Most agents need a site-specific step: a search box, a filter, a table. Keep
the same shape as the shipped capability:

```python
# infrastructure/<site>/selectors.py: every selector in one module, most durable first
SEARCH_INPUT = ('input[aria-label="Search"]', '[data-testid="search"] input')

# infrastructure/<site>/adapter.py: one job, plain data out, runs on the worker
def search(session: BrowserSession, query: str) -> list[SearchHit]:
    session.page.keyboard.press("ControlOrMeta+k")
    session.page.locator(", ".join(SEARCH_INPUT)).first.fill(query)
    return parse_hits(session.page.content())        # pure, in domain/<site>/

# application/<site>_service.py: the policy check lives in the use case
hits = worker.call(partial(search, query=query))
```

Expose each operation as a typed tool that returns a `ToolResultEnvelope`.
Mutations get their own tools, behind the approval pipeline in
`references/security.md`.

## 5. References

| Read when | File |
|---|---|
| Threads, async code, FastAPI, Studio, shutdown or restarts | `references/threading-and-lifecycle.md` |
| Signing in, persistent profiles, Docker volumes, expired sessions | `references/sessions-and-profiles.md` |
| Selectors, waiting, reading the DOM, flaky interactions | `references/extraction-and-selectors.md` |
| Reading API responses or WebSocket frames the page receives | `references/network-observation.md` |
| Allowlists, redirects, prompt injection, write approval | `references/security.md` |
| Error categories, retries, offline tests, live tests | `references/errors-and-testing.md` |
| Watching a page on a schedule, calling the model only on change | `references/proactive-observation.md` |
