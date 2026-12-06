# Browser automation

An opt-in capability that lets an agent read web pages in a real browser
(Chromium, driven by Playwright): pages rendered by JavaScript, pages behind a
manual sign-in, pages to watch over time. It gives the model one read-only
tool and keeps every decision about where the browser may go in code.

Status: **opt-in, read-only.** This repository includes the capability; it
stays inert (and Playwright stays uninstalled) until you enable it below. Decision
record: [ADR-0017](adr/0017-opt-in-browser-capability-on-a-browser-owned-thread.md).

The knowledge behind it, earned in a production browser agent built from this
template, is in the development skill `build_browser_agent`
(`.github/skills-project/`), which a coding assistant loads when a task needs
a browser. This page is the user guide; the skill is the engineering
background.

## Do you need a browser?

Use the cheapest thing that works: an official API or MCP server first, then
plain HTTP when the content is in the server's HTML, and a browser only when
the content is rendered by JavaScript, needs a signed-in session the API does
not offer, or is reachable only through the UI.

## Enable it

```bash
make browser-install                                     # browser extra + Chromium
echo 'BROWSER_ALLOWED_ORIGINS=https://status.example.com' >> .env
make browser-smoke                                       # real Chromium, local app, no credentials
```

Then give the agent the tool. `build_local_tools` in
`infrastructure/tools/providers.py` is the one function every entry point
reads:

```python
from agent_starter_demo.infrastructure.tools.browser import shared_browser_toolkit

def build_local_tools(config):
    return [*shared_browser_toolkit().tools]
```

`build_local_tools` runs on every graph build, so it takes the process's one
shared toolkit: one browser per process, however many agents are built. It
launches nothing; Chromium starts on the first tool call, on the browser's own
thread. `build_browser_toolkit()` builds a private one, for tests or for a
composition root that manages its own lifecycle.

## Configure it

All settings use the `BROWSER_` prefix and live in
`infrastructure/browser/settings.py`, not in `config.py`, so an agent that does
not use the capability reads none of them.

| Setting | Default | Meaning |
|---|---|---|
| `BROWSER_ALLOWED_ORIGINS` | empty, which refuses everything | Comma-separated exact origins, e.g. `https://a.com,http://127.0.0.1:8000` |
| `BROWSER_PROFILE_DIR` | empty, meaning a fresh session per process | Persistent profile for a signed-in session; must be outside any Git worktree |
| `BROWSER_HEADLESS` | `true` | Run without a window |
| `BROWSER_LOCALE` | `en-US` | Browser locale |
| `BROWSER_WAIT_UNTIL` | `load` | Navigation event after which the page is read; see [Readiness](#readiness-and-http-errors) |
| `BROWSER_READY_SELECTORS` | `{}` | JSON object from origin to the CSS selector that marks a page of that origin as rendered, e.g. `{"https://app.example.com": "#alarm-table"}` |
| `BROWSER_NETWORK_POLICY` | `navigation` | `navigation` judges where the browser goes; `strict` judges every request Playwright routes. See [Network confinement](#network-confinement-a-read-only-tool-is-not-a-read-only-browser) |
| `BROWSER_ALLOWED_REQUESTS` | empty | Strict mode only: comma-separated `METHOD URL` exceptions, exact path, query ignored, e.g. `POST https://grafana.example.com/api/ds/query` |
| `BROWSER_OPERATION_TIMEOUT_SECONDS` | `15` | One budget per read, shared by the navigation, the ready wait and any settling; the one that stops a slow page |
| `BROWSER_CALL_TIMEOUT_SECONDS` | `45` | How long a caller waits for the browser; must exceed twice the operation timeout, for headroom over one read |
| `BROWSER_MAX_CHARS` | `20000` | Text one observation may return |
| `BROWSER_MAX_LINKS` | `50` | Links one observation may return |

Keep `BROWSER_CALL_TIMEOUT_SECONDS` below the agent's `MAX_WALL_CLOCK_SECONDS`,
and that below whatever calls the agent.

## What the model gets

One tool, `read_web_page(url)`. It returns a `ToolResultEnvelope` whose
`content` holds everything the page's author wrote (the title, the visible
text and each link's text) **fenced as untrusted**. Outside the fence are only
the final URL, the links' URLs (each marked `allowed` or not), a `truncated`
flag and a content `digest`. It cannot click, type, submit, sign in or
download. Links keep their fragment: in a hash-routed application `/#/dashboard`
and `/#/alarms` are different screens, so both are returned, and a bare `#`, a
`javascript:` link or a malformed href is skipped without failing the read.
Every failure is a categorised envelope, and carries no page content:

| Failure | Category |
|---|---|
| URL outside the allowlist, before or after a redirect | `permission` (do not retry) |
| HTTP 401, 403 or 407 | `permission` (sign in again with `make browser-login`) |
| Browser cannot start | `permission` (an operator must act) |
| HTTP 404, 410 or another 4xx | `validation` (the URL is wrong) |
| HTTP 408, 425, 429 or 5xx | `transient` (retry once at most) |
| Ready selector never appeared | `transient` (still loading, or a sign-in page) |
| Timeout, page error, browser crashed | `transient` (retry may work) |
| Blank URL | `validation` |

## Readiness and HTTP errors

A page that loaded is not yet an observation, and treating it as one is how a
watcher reports an event that did not happen.

- **HTTP errors.** Playwright's `goto` returns normally for a 401, 404 or 503.
  The status of the document it loaded is checked, and 400 or above is a
  failure (`PageStatusError`), never an observation with a digest. A
  client-side redirect after that document is not covered by the status; a
  ready selector covers it.
- **Readiness.** `load` means the document and its resources arrived, not that
  an asynchronously rendered dashboard filled in its values; measured on a
  page that renders 1.5 s after `load`
  (`test_a_late_rendering_page_needs_its_ready_selector`). Give each origin a
  selector that only a rendered page has, in `BROWSER_READY_SELECTORS`, or per
  call with `service.observe(url, ready_selector=...)`. The browser waits for
  it, within the operation timeout; a page that never shows it is
  `PageNotReady`, not an observation.
- **Same-origin sign-in redirects.** An expired session usually sends
  `/dashboard` to `/login` on the same origin, with a 200. The origin policy
  allows it and the status is fine; only the ready selector tells the
  difference (`test_a_same_origin_redirect_to_a_sign_in_page_is_not_ready`).
  Choose a selector the sign-in page cannot have.
- **Hash routes.** A URL that differs from the current page only by its
  fragment does not load a new document: `goto` returns no response, the old
  screen is still rendered, and re-reading the same `#/route` never fetches
  fresh data. Measured with Playwright 1.65. Chromium decides "the same
  document" after normalising the URL (host case, default port, a missing
  `/`), so every read of a URL with a fragment goes through `about:blank`
  first and renders from scratch
  (`test_hash_routes_are_separate_screens_and_rereading_one_is_fresh`).
  Links to `#sections` of the current page are listed after every other link,
  so a long table of contents cannot push the real links past
  `BROWSER_MAX_LINKS`.

There is no generic readiness detection: what "rendered" means is
site-specific, and a guess would be wrong in the cases that matter.

## How it works

```mermaid
flowchart LR
    model["model"] -->|"read_web_page(url)"| tool["tool<br/>(infrastructure/tools/browser.py)"]
    tool --> service["BrowserObservationService<br/>(application)"]
    service -->|"1. OriginPolicy.check(url)"| policy["OriginPolicy<br/>(domain)"]
    service -->|"render(url)"| source["PlaywrightPageSource"]
    source -->|"one job"| worker["BrowserWorker thread<br/>owns Chromium"]
    worker -->|"2. request guard"| chromium["Chromium"]
    worker -->|"RenderedPage: url, title, html, status, ready"| service
    service -->|"3. check final URL, status, readiness"| policy
    service -->|"build_observation (pure)"| tool
    tool -->|"envelope, text fenced"| model
```

**Thread affinity is handled at the browser.** Sync Playwright objects belong
to the thread that created them, and LangGraph's stock tool node runs tools on
executor threads (`tests/test_browser_tools.py` keeps that hazard as a test).
`BrowserWorker` gives the browser a thread of its own: callers on any thread
submit a job and get plain data back. The graph keeps its stock tool node, the
graph builder is unchanged, and the CLI, the API, Studio and deterministic code
all use the same object.

**Lifecycle.** Whoever builds the toolkit owns it. The shared one stops at
process exit or at `close_shared_browser_toolkit()`; a private one at
`toolkit.close()` or the end of a `with` block. Never build one per request:
two browsers on one persistent profile fail on its lock. A browser that
crashes is replaced on the next call.

## Security model

- **The model proposes; code decides.** Playwright is a forbidden import in
  `domain/` and `application/` (`tests/test_architecture_boundaries.py`).
- **Exact-origin allowlist.** No suffix matching, no userinfo, no default
  "allow all". Malformed entries fail at startup.
- **Three navigation checks:** before navigation (the browser is never
  asked); inside the browser, a guard that aborts navigation requests to
  refused origins (a script setting `location`, a meta refresh, an iframe);
  and after navigation, on the final URL. A page that tries to leave for a
  refused origin makes the read a refusal; a blocked iframe on an allowed page
  does not. A client-side redirect within the allowlist is followed. All of
  this is checked by the live smoke test.
- **Measured limitation:** Playwright's routing does not see HTTP redirect
  hops. A 302 from an allowed origin to a refused one **is sent**, and the
  post-navigation check then discards the content
  (`test_an_http_redirect_off_the_allowlist_is_sent_but_its_content_discarded`).
  Do not allowlist an origin that has an open redirect.
- **Untrusted content.** The title, the text and the link texts are fenced,
  page text cannot close the fence, and the envelope says
  `untrusted_content: true`. Fencing lowers the chance a model obeys a planted
  instruction; the read-only tool, the allowlist and, where it matters, the
  network policy and the account limit the damage if it does.
- **Read-only.** No write tool ships. For writes, follow the
  Preview → Confirm → Revalidate → Execute → Verify pipeline described in the
  skill's `references/security.md`, and keep HTTP transports read-only.
- **Sessions.** Ephemeral by default. A persistent profile must be outside
  every Git worktree and not an everyday browser's profile, and is created
  with mode `0700`. `.gitignore` covers `browser-profile/`, HAR files and
  traces.

### Network confinement: a read-only tool is not a read-only browser

The model cannot click or type. The page it opens can still run scripts, and
those scripts send requests with the agent's cookies. The navigation checks
above judge where the browser **goes**; they do not judge what an allowed page
**sends**. Measured with Playwright 1.65 against the local web application
(`tests/test_browser_live.py`):

| A script on an allowed page… | `navigation` (default) | `strict` |
|---|---|---|
| navigates the page, or loads an iframe, to a refused origin | blocked | blocked |
| `fetch`es with `POST`/`PUT`/`DELETE` on the same origin | **sent** | blocked, unless a `BROWSER_ALLOWED_REQUESTS` rule names it |
| `fetch`es a refused origin, even with `GET` | **sent** | blocked |
| sends a cross-origin `PUT` or JSON `POST` that the target's CORS policy would refuse | **sent**: once any route is installed, Playwright answers CORS preflights itself, so this mode is *more* permissive than a plain browser, which would not send it | blocked |
| calls `navigator.sendBeacon` | **sent** | blocked (it is a `POST`) |
| opens a WebSocket from the page or a frame | **sent** | refused before it reaches the server |
| opens a WebSocket from a dedicated worker | **sent** | **sent**: Playwright applies WebSocket routing to pages and frames, not workers |
| `POST`s from a dedicated worker | **sent** | blocked (worker requests are routed) |
| `fetch`es from a `SharedWorker` | **sent**: shared workers are never routed | impossible: strict mode launches Chromium without `SharedWorker` |
| loads scripts, styles and images from a CDN | sent | blocked unless the CDN's origin is allowlisted |
| `GET`s a URL on an allowed origin that has a side effect | sent | **sent**: `GET` is assumed safe |
| follows an HTTP 302 to a refused origin | **sent**, content discarded | **sent**, content discarded |
| has a `POST` a rule allows redirected with 307/308 | re-sent unjudged | re-sent unjudged |
| uses WebRTC, DNS prefetch or preconnect | not seen | not seen |

`navigation` is right for public pages. **`strict`** is for an agent that is
signed in somewhere it must not change anything. It lets a page reach only the
allowlisted origins, only with `GET` and `HEAD`, refuses WebSockets that pages
and frames open, and removes `SharedWorker`. When a dashboard reads through a
`POST` query API, name that exact method and path in
`BROWSER_ALLOWED_REQUESTS`; a rule allows whatever its endpoint does, so a
GraphQL or SQL endpoint that can also write is not made read-only by listing
it. A rule outside strict mode, or for an origin off the allowlist, fails at
startup rather than promising a confinement that is not there. Pages that
need a CDN fail to render in strict mode until its origin is allowlisted; a
ready selector turns that into a clear failure instead of a half-rendered
observation.

**What neither mode can guarantee, and what a safety-sensitive deployment
must add.** The browser policy is defence in depth, not the boundary. For a
signed-in agent watching anything that matters (industrial monitoring, a
production console, finance):

1. **A genuinely read-only account or backend.** The one control that holds
   whatever a page's scripts do, whatever `GET` means on that site, and
   whatever a future Playwright version routes or not.
2. **Constrained egress.** A firewall or proxy that lets the agent's host
   reach only the systems it observes. It covers the 302 hop, a worker's
   WebSocket, WebRTC and anything else the browser does outside routing.
3. **`BROWSER_NETWORK_POLICY=strict`**, with request rules only for read-only
   query APIs.

## Signing in

```bash
echo 'BROWSER_PROFILE_DIR=~/.local/share/agent_starter_demo/browser-profile' >> .env
make browser-login URL=https://app.example.com READY='nav[aria-label="Account"]'
```

A visible Chromium opens on the agent's profile. You sign in by hand,
including any MFA, and the command waits for the `READY` selector, which only
a signed-in page shows. Nothing is typed for you and no credential is stored
anywhere but the browser profile.

## Deterministic observation and proactive agents

`toolkit.service.observe(url)` returns the same `PageObservation` with no
model involved, and `observation.digest` changes only when the URL, title or
text does. A failed read (an HTTP error, a page that never showed its ready
selector) raises instead of returning an observation, so a watcher never
compares the digest of an error or sign-in page; pass the page's
`ready_selector` to `observe` for deterministic polling. That supports the
shape ADR-0013 designs for proactive agents:
observe on a schedule in plain code, detect change with rules, and invoke the
agent through a `CapabilityRequest` only when something happened. The
scheduler itself is not built. See the skill's
`references/proactive-observation.md`.

## With runtime skills

With both features present, as here, `examples/browser_skills_agent.py` puts
`read_web_page` behind a `web-research` skill that needs the `web:read`
permission. The model sees the browser tool only after activating the skill,
a call made without it is refused by the skill gate before the browser is
asked, and without the permission grant the skill is not offered
(`tests/test_browser_skills.py`). It is the existing runtime-skills machinery;
the browser only contributes a tool.

## Testing

| Suite | Runs | Proves |
|---|---|---|
| `tests/test_browser_{domain,service,worker,infrastructure,tools,example}.py` | in `make check`, offline | policy, extraction, fencing, worker threading, restarts and timeouts, error categories, the driver's logic, the tool inside the real `Agent` |
| `tests/test_browser_live.py` (`make browser-smoke`) | opt-in, `RUN_BROWSER_LIVE=1` | real Chromium against a local web app: scripts ran, the stock tool node works, threads share one browser, a dead browser is replaced, script and meta-refresh redirects and iframes to refused origins are blocked, an allowed meta refresh is followed, a 302 off the allowlist is sent then discarded, the sync API refuses to start inside an event loop; what a page's scripts send in each network mode, including the preflight Playwright answers and the worker WebSocket strict mode does not catch; a 503, a late-rendering page and a same-origin sign-in redirect are failures; hash routes are separate screens and re-reading one is fresh |

The live suite needs no account and no network beyond `127.0.0.1`, and never
runs in CI. `make check` syncs the environment without extras, so it removes
Playwright each time it runs; that is deliberate, and the `browser-*` targets
reinstall the extra for their own run.

`make browser-demo` runs `examples/browser_agent.py`: an agent answering a
question from a local status page whose status line only a browser can see,
the same observation taken without a model, and two refused URLs.

## What it costs

Measured on macOS arm64 with Playwright 1.65:

| | Not installed (the default) | Installed, unused | Installed, in use |
|---|---|---|---|
| Default agent import and build | unchanged (`make footprint`) | unchanged: nothing browser-related is imported by default | — |
| Building the toolkit | — | about 0.5 s, Playwright not imported | — |
| `browser` extra in site-packages | 0 | 164 MB (Playwright, bundled driver) | |
| Chromium download | 0 | about 586 MB (Chromium, headless shell, ffmpeg) | |
| First call (launch Chromium and render) | — | — | about 0.7 s |
| Later calls on a local page | — | — | about 12 ms |

## What was learned in production, and where it lives now

| Learned there | Here |
|---|---|
| The stock `ToolNode` moves sync tools across threads; Playwright breaks | `BrowserWorker`, plus a test that keeps the hazard visible |
| FastAPI needs a single-thread owner for the browser | the same worker; no transport-specific fix |
| Every browser tool must catch Playwright errors and return an envelope | `browser_failure`, first-line messages |
| Zero secrets: manual sign-in, profile outside the repository | `make browser-login`, `resolve_profile_dir` |
| Exact allowlist; reject look-alike hosts; redirects fail closed | `OriginPolicy`, three navigation checks, an opt-in strict `NetworkPolicy` |
| DOM to domain as a pure, fixture-tested translation | `domain/browser/extraction.py` |
| Semantic selectors in one module; keyboard over intercepted clicks; wait for results, not time | the skill's `references/extraction-and-selectors.md` |
| Approval-gated writes; HTTP stays read-only | the skill's `references/security.md` (no write tool ships) |
| Liveness is not readiness for an expired session | the skill's `references/sessions-and-profiles.md` |
| Timeouts must nest under the caller's | `BrowserSettings` validation and the docs |
| Offline fakes prove contracts; only a live run proves selectors | offline suite plus `make browser-smoke` |

Not carried over: everything Notion-specific (selectors, page-id policy,
mutations, models) and the `SequentialToolNode` and API actor, both replaced
by the worker.

## What an agent that does not use it pays

Nothing at runtime. Until you run `make browser-install` and bind the tool,
there is no Playwright in the install, no Chromium download, no browser module
imported, no browser settings in `config.py`, no browser tool schema and no
browser text in the runtime prompt. `tests/test_default_footprint.py` checks
that a default agent never imports Playwright or a browser module, and that
Playwright is not a base dependency. What the repository carries either way:
the source and tests of the capability, the `browser` extra declared in
`pyproject.toml` (installs nothing unless asked), the `browser-*` Make
targets, the `.gitignore` entries for profiles, HAR files and traces, and the
development skill, which costs one line in each coding assistant's skill list.

To remove the capability altogether, delete its files together: `domain/browser/`,
`application/browser_service.py`, `infrastructure/browser/`,
`infrastructure/tools/browser.py`, `interface/cli/browser_login.py`, the
`tests/test_browser_*.py` files and the `examples/browser_*` files. Then run
`make check`, which reports anything that still refers to them
(`docs/building-your-agent.md` → What to delete if you want less).

## Limitations

- One browser and one page per toolkit, one job at a time.
- A running job cannot be interrupted; Playwright's operation timeout is the
  bound.
- HTTP redirects to refused origins are sent before they are refused (see
  above).
- In the default `navigation` mode a page's own requests are not judged, and
  Playwright's own preflight answers make cross-origin requests easier than
  in a plain browser. `strict` judges what Playwright routes; nothing judges
  a worker's WebSocket, WebRTC, DNS prefetch or what `GET` does on a given
  site. See [Network confinement](#network-confinement-a-read-only-tool-is-not-a-read-only-browser).
- Readiness is a configured selector per origin or per call; nothing detects
  it automatically.
- Read-only. Mutations and site-specific interactions are written per project.
- Recording a page's own HTTP and WebSocket traffic as data is documented as
  guidance in the skill but not implemented or tested.
- Chromium only. Firefox and WebKit would need a launcher change and their
  own smoke run.
