# ADR-0017: Offer browser automation as an opt-in capability whose browser owns its thread

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Marcos Soto
- **Related:** `docs/browser-automation.md`, ADR-0004 (tool contract), ADR-0013
  (proactive runtime), ADR-0014 (runtime skills), ADR-0016 (usage levels),
  ADR-0018 (project-owned skills), `bot-notion-v1` ADR-0004 and
  `memory/learnings.md` there

## Context

`bot-notion-v1`, an agent built from this template, operates a Notion guest
account through Playwright because the account is paywalled on the API. It
proved a set of practices worth keeping (zero stored credentials, manual
sign-in into a profile outside the repository, semantic selectors, typed
envelopes for every browser failure, approval-gated writes) and hit one
problem in three places: sync Playwright objects are bound to the thread that
created them, and LangGraph's stock `ToolNode`, the FastAPI worker pool and
LangGraph Studio's event loop all call tools from somewhere else. It fixed
each place separately, by replacing the graph's tool node and by adding a
single-thread actor to its API.

Other agents will need a browser. Most will not, and the template's contract
(ADR-0016) is that a capability a project did not choose is not installed,
not imported and not described to the model.

## Decision

1. **An opt-in feature.** `make init ... WITH=browser` keeps it; without it,
   every browser file is removed. Playwright is the `browser` extra, never a
   base dependency, and Chromium is a separate, explicit download
   (`make browser-install`).
2. **Fix thread affinity at the browser, once.** A `BrowserWorker` thread
   creates the browser, runs every operation as a job, and closes it. Callers
   on any thread submit jobs and receive plain data. The graph keeps its stock
   tool node and no blueprint changes, and the same object serves the CLI,
   the API, Studio and deterministic callers.
3. **Read-only by default, policy in code.** One tool, `read_web_page`. Every
   URL passes an exact-origin `OriginPolicy` before navigation, inside the
   browser (a request guard) and after navigation. Page text reaches the
   model fenced as untrusted. No write tool ships; the approval-gated write
   pipeline is documented as the proven shape.
4. **A read-only tool is not a read-only browser, and the docs say so.** An
   allowed page's scripts can send requests with any method, to any origin.
   The default `navigation` network policy judges only navigations, which
   suits public pages that load from CDNs, at a measured cost: with routing
   on, Playwright answers CORS preflights itself. An opt-in `strict` policy
   (`domain/browser/network.py`) judges every routed request: allowlisted
   origins only, `GET`/`HEAD` only unless an exact `METHOD URL` rule allows a
   read-only query API. It also refuses WebSockets from pages and frames and
   launches Chromium without `SharedWorker`, which routing never sees. A
   worker's WebSocket and WebRTC still get out. Neither mode is the boundary
   for a signed-in agent that must not change anything: that is a read-only
   account and constrained egress, which the docs require for
   safety-sensitive deployments. The default stays `navigation` because strict mode breaks any
   page that needs an unlisted CDN, and a default that breaks most public
   pages would be switched off rather than understood.
5. **A page that loaded is not yet an observation.** An HTTP status of 400 or
   above, or a configured ready selector that never appears, is a failure
   with no content and no digest. Ready selectors are configured per origin
   or passed per call, never guessed. Every read loads a fresh document, so a
   hash-routed screen re-read for polling shows fresh data.
6. **Composition wires it, not configuration.** A project adds
   `*shared_browser_toolkit().tools` to `build_local_tools`, one toolkit per
   process however often the graph is built. Settings
   (`BROWSER_*`) live in the feature, not in `config.py`, so a project without
   it has no browser vocabulary in its shared kernel.
7. **Sessions are ephemeral unless a profile directory is configured,** and a
   configured one must be outside every Git worktree and not an everyday
   browser's profile. Sign-in is manual and observed (`make browser-login`).
8. **Prove it twice.** Offline tests drive the worker, the driver's logic and
   the real `Agent` with fakes that refuse to be used off their own thread.
   An opt-in live smoke test (`make browser-smoke`) runs real Chromium
   against a local web application, with no credentials, and never in CI.

## Consequences

- A project without the feature is unchanged: the default-footprint test and
  `make footprint` show the same imports, startup time and memory, and
  Playwright is absent from the default install.
- One browser per toolkit, one job at a time. That is right for one page;
  agents needing concurrent pages need several workers or the async API on a
  loop thread of their own.
- A running browser job cannot be interrupted. The operation timeout is one
  budget per read, shared by every wait inside it; the worker's call timeout
  only bounds the caller and must exceed twice that budget.
- What a page's scripts send is measured in the live suite for both network
  modes, so the table in `docs/browser-automation.md` cannot drift from
  Playwright's behaviour unnoticed; the two gaps strict mode cannot close (a
  worker's WebSocket, the 302 hop) are pinned as tests that fail when
  Playwright starts covering them. WebRTC and other transports routing cannot
  see remain out of reach.
- **Measured limitation:** Playwright routing does not see HTTP redirect hops.
  A 302 from an allowed origin to a refused one is sent before the
  post-navigation check discards the result. Do not allowlist origins with
  open redirects. A live test pins this, so a change in Playwright's behaviour
  is noticed.
- Site-specific work (selectors, search boxes, extraction) belongs in the
  derived project, following the same shape: one job, plain data out, a use
  case in front.
- `make check` syncs the environment without extras, so it removes Playwright
  on every run. That is deliberate (the gate proves the project works without
  it) and the `browser-*` targets reinstall it for their own run.

## Alternatives considered

- **Port `bot-notion-v1`'s `SequentialToolNode`.** Fixes the graph only; the
  API and Studio still need their own fixes, and every blueprint would need
  the replacement node, which changes their behaviour.
- **A generic browser agent (click, type, navigate tools).** A model driving a
  browser step by step is slow, expensive, nondeterministic and hard to
  secure. The template ships observation; actions are site-specific tools a
  project writes behind its own policy.
- **Async Playwright on the event loop.** The graph's tool node is
  synchronous, so an async browser would still need a dedicated loop thread:
  the same complexity, with less of it proven.
- **Wire the browser from `BROWSER_ENABLED` in `config.py`.** Puts browser
  settings in every project's shared kernel and hides a resource with a
  lifecycle behind a flag; ADR-0016 reserves configuration for deployment
  choices and composition for objects.
