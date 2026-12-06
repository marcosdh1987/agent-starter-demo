# Errors, retries and testing

## Every browser tool returns an envelope

An exception that escapes a tool aborts the tool node and leaves an untyped
error in the trace. A production browser agent built from this template hit
this in `search`, then again in `read` on a page that never rendered, each
time ending a whole run mid-loop **[proven: production]**. The template's
`browser_failure` (`infrastructure/browser/errors.py`) maps every failure to
a category **[proven: template, `TestErrors`]**:

| Failure | Category | The model should |
|---|---|---|
| URL refused by the origin policy, before or after navigation | `PERMISSION` | stop; do not retry that URL |
| Browser cannot start (no Chromium, unsafe profile) | `PERMISSION` | stop; an operator must act |
| HTTP 401, 403 or 407 | `PERMISSION` | stop; an operator signs in again |
| HTTP 404, 410 or another 4xx | `VALIDATION` | fix the URL |
| HTTP 408, 425, 429 or 5xx; ready selector never appeared | `TRANSIENT` | retry once, or report |
| Playwright timeout or error; browser closed mid-call; worker call timed out | `TRANSIENT` | retry once, or answer with what it has |
| Malformed argument | `VALIDATION` | fix the argument |

- Trim Playwright messages to their **first line**. The call log after it
  costs context and tells the model nothing it can act on
  **[proven: production]**.
- A valid page with no visible text is `EMPTY`, a success, not an error.
- Recognise Playwright errors by module name, so the classification is
  importable and testable without the extra installed.

## Retries

- Let the model retry `TRANSIENT` failures. Do not loop on retries inside a
  tool: a page that times out twice in 15 s inside a tool turns into a run
  that outlives its caller.
- The worker replaces a dead browser on the next call, so one retry after a
  crash usually works **[proven: template, live,
  `test_a_dead_browser_is_replaced_on_the_next_call`]**.
- The safety valve (`MAX_TOOL_CALLS`, `MAX_WALL_CLOCK_SECONDS`) bounds a model
  that keeps retrying.

## Offline tests: what they can prove

The offline gate runs with no browser, no network and no credentials
**[proven: both projects]**.

- **Fakes, not mocks of the world.** A fake `PageSource` serves canned
  `RenderedPage`s; use cases and tools run end to end against it.
- **Pure extraction on fixtures.** Save sanitized HTML from the real site and
  test the parser on it.
- **Thread identity.** A fake resource that raises when touched off its
  thread, as Playwright does, driven through the real `Agent` and its stock
  tool node (`TestInsideTheAgent`).
- **Assert what did not happen.** A refused URL never reached the source;
  a write the guard denied never reached the tool.
- **Driver logic with fake page objects.** `render_page`, `guard_request` and
  `refuse_web_socket` take the page, route, request or socket as arguments,
  so they are tested offline. Only the construction step (`open_browser`) is excluded
  from coverage, and nothing else.
- The default-footprint test proves an agent that does not use the capability
  never imports Playwright, and that Playwright is not a base dependency.

## Live tests: what only a browser can prove

`tests/test_browser_live.py` (`make browser-smoke`) runs real Chromium against
a local web application on `127.0.0.1`. It needs no account and no outside
network, and it never runs in CI **[proven: template, `tests/test_browser_live.py`]**.
It proves that scripts ran, that the stock tool node works with real
Playwright, that threads share one browser, that a dead browser is replaced,
that client-side redirects are followed within the allowlist and blocked
outside it, that a 302 off the allowlist is sent and then discarded, what a
page's scripts can send in each network mode (measured by what the server
received), that a 503, a late-rendering page and a same-origin sign-in
redirect are failures, and that hash routes are read fresh.

For a site behind a sign-in, follow the production agent's gates
**[proven: production]**:

- Skip unless an explicit variable is set (`RUN_<SITE>_E2E=1`), and skip if
  the target URL is not configured.
- Point the test at a **throwaway** page or account you own, never real data.
- Make writes **doubly** opt-in (`RUN_<SITE>_E2E_WRITE=1`), and drive them
  through the same approval pipeline as production with an auto-approving
  port.
- Register a pytest marker and keep it out of the CI gate.
- Treat a site redesign as a maintenance event: rerun the live suite, fix the
  selectors module, and keep writes disabled until it passes.

## The environment trap

`make check` syncs the environment exactly to the lock without extras
(`uv sync --locked --exact`), so it removes Playwright. That is deliberate:
the gate proves the project works without it. Run browser tasks through
`uv run --extra browser ...`, which the `browser-*` Make targets do.
