# Security: allowlists, redirects, injection and writes

## The model proposes; code decides

The model never touches the browser. It emits a typed tool call, the tool
calls a use case, and the use case checks policy before anything reaches
Playwright **[proven: production]**. `playwright` is a forbidden import in
`domain/` and `application/`; `tests/test_architecture_boundaries.py`
enforces it **[proven: template, `test_architecture_boundaries.py`]**.

## The origin allowlist

`OriginPolicy` (`domain/browser/access.py`) is an exact-origin allowlist
**[proven: template, `TestOriginPolicy`]**:

- `https://example.com` allows that scheme, host and port only. Subdomains,
  other ports and `http://` are different origins.
- Suffix and substring look-alikes are refused:
  `https://example.com.attacker.net`, `https://attacker.net/https://example.com`.
  A production browser agent built from this template met the same trap with
  Notion hosts **[proven: production]**.
- A URL with userinfo (`https://example.com@attacker.net`) is refused. It
  points at `attacker.net`.
- An empty allowlist refuses everything, and the toolkit refuses to build with
  one.
- A malformed entry fails at startup instead of silently widening or
  narrowing access.

That agent confined by exact page id and learned that an id carries no
ancestry: allowing a root page does not allow its children, and claiming
otherwise was both a bug and a false security promise **[proven:
production]**. State exactly what your allowlist guarantees.

## Where navigation is checked

| Check | Catches | Evidence |
|---|---|---|
| Before navigation, in the use case | the URL the model asked for | **[proven: template, `test_a_refused_url_never_reaches_the_browser`, live `test_a_refused_origin_is_never_requested`]** the browser is never asked |
| Inside the browser, a `context.route` guard on navigation requests | a script or meta refresh sending the page to a refused origin, and iframes to one | **[proven: template, live, `test_a_script_redirect_off_the_allowlist_is_blocked_in_the_browser`, `test_a_meta_refresh_off_the_allowlist_is_blocked_in_the_browser`, `test_an_iframe_to_a_refused_origin_is_blocked_without_refusing_the_page`]** the request is never sent; a blocked main-frame navigation makes the read a refusal, a blocked iframe does not |
| After navigation, in the use case | an HTTP redirect to a refused origin | **[proven: template, live, `test_an_http_redirect_off_the_allowlist_is_sent_but_its_content_discarded`]** the content is discarded |

**Known gap, measured with Playwright 1.65:** routing does not see the hops of
an HTTP redirect. A 302 from an allowed origin to a refused one **is sent**
by the browser before the post-navigation check discards the result
(`test_an_http_redirect_off_the_allowlist_is_sent_but_its_content_discarded`).
So **do not allowlist an origin that has an open redirect**: a planted
instruction could otherwise make the agent send data in a query string through
it. Service workers are blocked, because routing cannot see their requests.

## What a page sends: navigation checks are not network confinement

The checks above judge where the browser **goes**. An allowed page is a
program running with the agent's cookies, and in the default `navigation`
mode nothing judges what it **sends**. Measured with Playwright 1.65 against
the local web application **[proven: template, live,
`test_in_navigation_mode_the_page_sends_whatever_its_scripts_send`]**: a
same-origin `fetch` POST, a `GET` to a refused origin, `sendBeacon`, a
WebSocket and a `POST` from a dedicated worker all reach their server.

Routing itself has a cost: once any route is installed, Playwright answers
CORS preflights itself, so a cross-origin `PUT` the target's CORS policy
would refuse is sent anyway; a plain browser would not send it **[proven:
template, live, `test_with_routing_on_playwright_answers_cors_preflights_itself`]**.

`BROWSER_NETWORK_POLICY=strict` (`domain/browser/network.py`) judges every
routed request: allowed origins only, `GET` and `HEAD` only, unless an exact
`METHOD URL` rule in `BROWSER_ALLOWED_REQUESTS` allows a read-only query API.
Dedicated workers' requests are routed and judged too. WebSockets that pages
and frames open are refused before they reach the server, and Chromium is
launched without `SharedWorker`, whose requests Playwright never routes
**[proven: template, live,
`test_in_strict_mode_only_safe_requests_to_allowed_origins_leave`,
`test_in_strict_mode_a_listed_query_api_is_the_only_post_that_leaves`]**.

Still out of reach in every mode **[proven: template, live,
`test_in_strict_mode_a_websocket_from_a_worker_still_connects`, for the
first]**:

- a WebSocket opened by a dedicated worker, since Playwright's WebSocket
  routing patches pages and frames only;
- a `GET` with side effects on a badly designed site;
- the HTTP redirect hop above, and a 307/308 that re-sends an allowed `POST`;
- what a listed endpoint does: a GraphQL or SQL-query endpoint that can write
  is not made read-only by listing its method;
- transports Playwright cannot route: WebRTC, DNS prefetch, preconnect.

So for a signed-in agent that must not change anything (monitoring an
industrial or production system), the boundaries are, in this order
**[guidance]**:

1. a genuinely **read-only account or backend**;
2. **constrained egress**: a firewall or proxy that lets the host reach only
   the observed systems;
3. strict mode, with rules only for read-only query APIs.

Do not describe the read-only tool, or the allowlist, as a guarantee that
nothing is changed or sent; they are defence in depth.

## Untrusted page content and prompt injection

Text on a page was written by whoever controls the page, and a page can be
written to address the model directly. The template's defences, in the order
they matter:

1. **The tools are read-only.** A planted instruction gives the model nothing
   to change anything with. The page's own scripts are another matter; see
   above.
2. **The allowlist blocks the classic exfiltration move,** "open
   `https://attacker/?data=...`" **[proven: template,
   `test_a_refused_url_never_reaches_the_browser`]**.
3. **Fencing.** Everything the page's author wrote (title, text, link texts)
   reaches the model inside `<untrusted_web_content source="...">`, with a
   statement that it grants nothing, and page text cannot close the fence
   **[proven: template, `TestFence`]**. Fencing lowers the chance a model
   obeys; it does not remove it.
4. **`untrusted_content: true`** in the envelope lets code, not only the
   model, know the result came from the web.

Also: extract the facts you need instead of returning whole pages, cap what
one observation can return (`BROWSER_MAX_CHARS`), and never let page text
choose a tool, a URL or an argument without the model's own reasoning step
and the policy in between.

## Writes: approval-gated, verified, and never over HTTP

The template ships no write tool. When an agent needs one, the production
agent's pipeline is the proven shape **[proven: production, offline; the live
write lifecycle never ran there]**:

```
Mutation -> Preview -> Confirm -> Revalidate -> Execute -> Verify
```

- **Preview**: a human-readable diff of exactly what will change.
- **Confirm**: an approval port that blocks on a person. No global `--yes`,
  no pre-approved batches.
- **Revalidate** the target immediately before executing; reject a redirect
  to a different target.
- **Execute** exactly once.
- **Verify** by reading the result back before reporting success.
- Exact-text replace only on a **single unique match**; zero or several
  matches are refused.
- Enforce the policy twice: in the use case, and in the graph with a guard
  that refuses the tool call before it runs (`Agent(policy=PolicyEngine(...))`
  here; a test asserts the inner tool is never invoked).
- **HTTP transports are read-only.** A blocking terminal prompt cannot be
  reproduced inside an HTTP request, so the production agent hard-codes
  writes off in its API whatever `.env` says. A web write flow needs
  authenticated proposal, approval and execution resources of its own
  **[proven: production]**.
- Leave out deletion, sharing, permission changes and bulk writes until each
  is a reviewed decision of its own.
- Log metadata only (target id, operation, outcome), never page content or
  anything credential-like.
- Never call a write driver production-ready until a live, doubly opt-in
  test has run it on a throwaway target. Fakes prove the pipeline, not the
  selectors **[proven: production]**.

## Sensitive content and the model provider

Whatever a tool returns is sent to the model provider. The production agent
defaulted to a local model (Ollama) because the pages held corporate content,
and made an external provider an explicit choice **[proven: production]**.
Make the same decision deliberately for your data.
