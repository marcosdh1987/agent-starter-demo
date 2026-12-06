# Extraction and selectors

## Extraction is code, not inference

The browser's job ends when it hands back the rendered HTML
(`page.content()`, the DOM after scripts ran). Everything after that is a pure
function **[proven: bot-notion-v1, `translation.py` there]**:

- Parse HTML into domain data with the standard library (`html.parser`) or a
  focused parser, in `domain/<site>/`, so it runs without a browser.
- Test it on sanitized HTML fixtures saved from the real site. This is where
  most of a driver's behaviour can be pinned offline.
- Send the model the **result** (a status, a table row, a list of hits), never
  the raw DOM. It is cheaper, deterministic, and gives a planted instruction
  less room.

The template's `domain/browser/extraction.py` does the generic part: visible
text in blocks, table rows on one line (`API | 99.98%`), absolute links,
size caps that say when they cut **[proven: template, `TestExtraction`]**. A
site-specific agent adds its own pure function on top of the same HTML.

- **Keep fragments.** In a hash-routed application (common in web monitoring
  UIs) `/#/dashboard` and `/#/alarms` are different screens; links are
  deduplicated on the full URL, fragment included **[proven: template,
  `test_hash_routes_are_distinct_links_relative_or_absolute`]**. Anchors to
  `#sections` of the current page go last, so a table of contents cannot
  crowd real links out of the cap **[proven: template,
  `test_a_long_table_of_contents_cannot_push_real_links_past_the_cap`]**.
- **A link is untrusted input too.** A malformed href (an unclosed IPv6
  bracket, a port out of range) is skipped, never allowed to fail the whole
  observation **[proven: template,
  `test_a_malformed_href_is_skipped_and_the_rest_survive`]**.

## Selectors, most durable first

Generated CSS class names change without notice, so they are never the
primary contract. Prefer, in order **[proven: bot-notion-v1]**:

1. ARIA role, e.g. `[role="button"][aria-label*="Search"]`.
2. Accessible label.
3. `data-testid`.
4. Structural attributes such as `contenteditable`, scoped to a stable ancestor.
5. Visible text, in every locale you support.

Playwright's locator API expresses the same order directly:
`page.get_by_role("button", name="Search")`, `get_by_label`,
`get_by_test_id`, `get_by_text` **[guidance: bot-notion-v1 used CSS
attribute selectors]**.

- Keep every selector in **one module** (`infrastructure/<site>/selectors.py`),
  as a tuple of candidates. The brittle part of the driver is then one file
  to repair when the site changes.
- Scope selectors to a stable ancestor. A bare `[contenteditable="true"]`
  matched Notion's page title instead of the body **[proven: bot-notion-v1]**.
- Find a marker unique to the thing you want. Notion search hits were the only
  anchors with a `qid=` query parameter; sidebar links never had one
  **[proven: bot-notion-v1]**.
- Hosts change too: Notion moved page links to `app.notion.com`, and a
  selector matching `notion.so` found nothing **[proven: bot-notion-v1]**.

## Waiting

- **Wait for the thing, not for time.** Results that stream in over the
  network race a fixed sleep. Wait for the first result element to be visible,
  and treat a timeout on a query with no hits as an empty answer, not an
  error **[proven: bot-notion-v1]**.
- `wait_until="load"` (the template's default) suits pages that render on
  `DOMContentLoaded`. It does not mean an asynchronously rendered dashboard
  has its values: give the origin a **ready selector**
  (`BROWSER_READY_SELECTORS`, or `observe(url, ready_selector=...)`), an
  element only the rendered page has **[proven: template, live,
  `test_a_late_rendering_page_needs_its_ready_selector`]**. Playwright
  discourages `networkidle`; prefer the element **[guidance]**.
- **Check the status.** `goto` returns normally for a 401, 404 or 503; the
  template turns 400 and above into a failure, never an observation
  **[proven: template, live,
  `test_an_http_error_page_is_a_failure_not_an_observation`]**.
- **A same-origin sign-in redirect looks like success**: allowed origin,
  status 200. Only a ready selector the sign-in page cannot have tells them
  apart **[proven: template, live,
  `test_a_same_origin_redirect_to_a_sign_in_page_is_not_ready`]**.
- **A fragment-only navigation loads nothing.** Going to the current URL with
  another `#/route`, or the same one, is a same-document navigation: `goto`
  returns no response, the old screen is read, and polling the same route
  never fetches fresh data. Chromium compares URLs after normalising them, so
  the template sends every URL with a fragment through `about:blank` first
  rather than guessing **[proven: template, live,
  `test_hash_routes_are_separate_screens_and_rereading_one_is_fresh`]**.
- A listing that returns an id does not mean the item can be rendered. A
  Notion database view never renders `.notion-page-content`, so `read` waited
  30 s and failed after `search` had found it **[proven: bot-notion-v1]**.

## Interactions that hang

- **Overlays intercept clicks.** Notion's search button often sat behind an
  overlay, so `click()` retried until the 30 s timeout. A keyboard shortcut
  (`page.keyboard.press("ControlOrMeta+k")`) was stable across locales; keep
  the click as a fallback **[proven: bot-notion-v1]**.
- **Ambiguous locators.** A selector that resolves to several elements makes
  `click()` wait. Use `.first` deliberately, or narrow the selector.
- **Close what you open.** Press `Escape` after reading an overlay, so the
  next job starts from a clean page.
- Deduplicate results by a stable id: the same page can match several rows
  **[proven: bot-notion-v1]**.

## Telling a selector bug from a policy result

"The browser shows results but the agent reports none" had two independent
causes in `bot-notion-v1` **[proven]**:

1. the result selector matched nothing (an extraction bug), and
2. the use case correctly filtered every hit through the allowlist (working as
   designed).

Check them separately: run the adapter alone and count what it extracted, then
check what the policy kept.
