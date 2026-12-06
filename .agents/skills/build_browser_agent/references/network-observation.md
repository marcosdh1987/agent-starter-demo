# Observing the page's own HTTP and WebSocket traffic

**Everything in this file is [guidance].** Neither the template nor the
production browser agent built from it reads network traffic: that agent
waited for rendered elements instead. The network controls the template does use, the request guard and
its opt-in strict mode, are covered in `security.md`. Verify each technique against your site before
building on it.

## When it is worth it

A page often renders from a JSON response it fetched. Reading that response
can be more stable than scraping the rendered DOM, because an API shape
changes less often than markup. It is still the site's private interface:

- Do it only where you are authorized to automate the site, and only for the
  responses the page itself requests during normal use.
- Do not call those endpoints directly with copied cookies or tokens. That is
  credential extraction, which the production agent ruled out by policy.
- Expect the format to change without notice, as markup does. Validate it
  with a schema and fail with a clear envelope when it no longer matches.

## HTTP responses

Wait for a specific response around the action that triggers it, inside one
worker job:

```python
def read_status(session, url: str) -> dict:
    with session.page.expect_response(
        lambda r: r.url.endswith("/api/status") and r.request.method == "GET"
    ) as info:
        session.page.goto(url)
    response = info.value
    if not response.ok:
        raise RuntimeError(f"status API answered {response.status}")
    return response.json()          # plain data out of the job
```

- Filter on the URL path and method, not just a substring of the host.
- `page.on("response", handler)` sees every response. Keep handlers small:
  record the URL and status, and read bodies after the action, inside the job.
- The response object is bound to the worker thread like any other
  Playwright object. Return its parsed body, never the object.

## WebSocket frames

```python
def collect_frames(session, url: str, *, seconds: float) -> list[str]:
    frames: list[str] = []

    def on_socket(ws):
        ws.on("framereceived", lambda payload: frames.append(str(payload)[:2000]))

    session.page.on("websocket", on_socket)
    session.page.goto(url)
    session.page.wait_for_timeout(seconds * 1000)   # bounded: this is a job
    return frames
```

- Bound every collection by time and size. A job that listens forever holds
  the browser thread forever, and every other tool call waits behind it.
- Parse frames in a pure function, as with HTML, and test it on recorded
  frames.
- For continuous monitoring, do not keep a listener running between tool
  calls. Take bounded samples on a schedule; see `proactive-observation.md`.

## Recordings are secrets

HAR files (`record_har_path`) and Playwright traces (`context.tracing`) are
excellent for debugging, and they contain cookies, authorization headers and
page content. Treat them like the profile directory: outside the repository,
never in CI artifacts, deleted after use.
