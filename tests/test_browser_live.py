"""Opt-in live smoke test: real Chromium against a local web application.

Skipped unless ``RUN_BROWSER_LIVE=1`` and the ``browser`` extra is installed.
Never part of ``make ci``; run it with ``make browser-smoke``. It needs no
account, no credentials and no network beyond ``127.0.0.1``.

What only a real browser can show, and therefore what this file checks:

- the page's scripts ran (the status line is rendered by JavaScript);
- the stock LangGraph tool node can call the browser tool, which is the bug
  a production browser agent built from this template hit with sync
  Playwright;
- calls from many threads share one browser on its own thread;
- a browser that dies is replaced on the next call;
- where an off-allowlist redirect is stopped, measured by which hosts the
  local server actually received requests for: a script redirect never
  leaves the browser, an HTTP 302 is sent and its content discarded;
- what a page's own scripts can send: everything, in the default navigation
  mode (pinned, so the docs cannot drift from it), including a cross-origin
  PUT whose preflight Playwright answers itself; only safe methods to allowed
  origins, in strict mode, with page WebSockets refused and SharedWorker
  removed, and a worker's WebSocket still connecting (pinned);
- that an HTTP error, a page that never showed its ready selector and a
  same-origin redirect to a sign-in page are failures, not observations;
- that hash routes are separate screens, and re-reading one fetches fresh data.

The server listens on 127.0.0.1 only. ``localhost`` reaches the same socket
but is a different origin, which gives a second, refused origin with no
outside network.
"""

from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = [
    pytest.mark.browser_live,
    pytest.mark.skipif(
        os.environ.get("RUN_BROWSER_LIVE") != "1",
        reason="opt-in: set RUN_BROWSER_LIVE=1 (make browser-smoke)",
    ),
]


@pytest.fixture(scope="module", autouse=True)
def _playwright_installed():
    pytest.importorskip("playwright", reason="needs the browser extra")


_SIDE_EFFECTS = """<!doctype html><title>Side effects</title><p>Dashboard</p>
<script>
(async () => {
  const quiet = (promise) => promise.then(() => "sent", () => "blocked");
  await quiet(fetch("/api/mutate", {method: "POST", body: "x"}));
  await quiet(fetch("/api/query", {method: "POST", body: "q"}));
  await quiet(fetch("/api/state"));
  await quiet(fetch("OTHER/collect?data=secret", {mode: "no-cors"}));
  navigator.sendBeacon("/api/beacon", "x");
  await new Promise((done) => {
    const socket = new WebSocket("ws://HOST/ws");
    socket.onopen = socket.onerror = socket.onclose = done;
    setTimeout(done, 1500);
  });
  await new Promise((done) => {
    const worker = new Worker("/worker.js");
    worker.onmessage = done;
    setTimeout(done, 1500);
  });
  await new Promise((done) => {
    const source = `self.onmessage = () => {
      const socket = new WebSocket("ws://HOST/ws-worker");
      socket.onopen = socket.onerror = socket.onclose = () => postMessage("done");
    };`;
    const worker = new Worker(URL.createObjectURL(new Blob([source])));
    worker.onmessage = done;
    worker.postMessage("go");
    setTimeout(done, 1500);
  });
  if (typeof SharedWorker === "function") {
    await new Promise((done) => {
      const source = `onconnect = async (event) => {
        await fetch("http://HOST/api/shared-post", {method: "POST"}).catch(() => {});
        await fetch("OTHER/collect-shared", {mode: "no-cors"}).catch(() => {});
        event.ports[0].postMessage("done");
      };`;
      const shared = new SharedWorker(URL.createObjectURL(new Blob([source])));
      shared.port.onmessage = done;
      setTimeout(done, 1500);
    });
  }
  await quiet(fetch("OTHER/api/put", {
    method: "PUT",
    credentials: "include",
    headers: {"Content-Type": "application/json"},
    body: "{}",
  }));
  const marker = document.createElement("p");
  marker.id = "attempted";
  marker.textContent = "All requests attempted";
  document.body.append(marker);
})();
</script>"""

_PLANT = {"alarms": 0}
"""What the plant monitor's ``/api/state`` reports; a test changes it."""

_WORKER = (
    'fetch("/api/from-worker", {method: "POST"}).finally(() => postMessage("done"));'
)

_SPA = """<!doctype html><title>Plant monitor</title>
<nav><a href="#/dashboard">Dashboard</a> <a href="#/alarms">Alarms</a>
<a href="/spa.html#/settings">Settings</a></nav><main id="view">Loading...</main>
<script>
async function show() {
  const state = await (await fetch("/api/state")).json();
  const view = document.getElementById("view");
  view.textContent = `Screen ${location.hash || "#/"}: ${state.alarms} active alarms`;
  view.dataset.ready = "1";
}
addEventListener("hashchange", show);
show();
</script>"""

_DELAYED = """<!doctype html><title>Slow panel</title><p>Panel</p>
<script>
setTimeout(() => {
  const value = document.createElement("p");
  value.id = "reading";
  value.textContent = "Pressure: 4.2 bar";
  document.body.append(value);
}, 1500);
</script>"""


class _Site(SimpleHTTPRequestHandler):
    """The example site, plus pages that try to leave the allowed origin."""

    seen: list[tuple[str, str, str]]
    other_origin: str
    state: dict[str, int]

    def log_message(self, format, *args):
        pass

    def _html(self, body: str, status: int = 200, content_type: str = "text/html"):
        payload = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        self.seen.append((self.command, self.headers.get("Host", ""), self.path))
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._html("ok", content_type="text/plain")

    # A preflight answered without CORS headers: a browser on its own refuses
    # the cross-origin PUT that follows, so the PUT should never arrive.
    do_PUT = do_OPTIONS = do_POST

    def do_GET(self):
        self.seen.append(("GET", self.headers.get("Host", ""), self.path))
        host = self.headers.get("Host", "")
        if self.path == "/redirect-away":
            self.send_response(302)
            self.send_header("Location", f"{self.other_origin}/index.html?via=302")
            self.end_headers()
            return
        if self.path == "/protected":
            self.send_response(302)
            self.send_header("Location", "/login.html")
            self.end_headers()
            return
        if self.path == "/login.html":
            return self._html(
                "<!doctype html><title>Sign in</title><form>Password</form>"
            )
        if self.path == "/unavailable":
            return self._html(
                "<!doctype html><title>Unavailable</title><p>Try later</p>", 503
            )
        if self.path == "/side-effects.html":
            return self._html(
                _SIDE_EFFECTS.replace("OTHER", self.other_origin).replace("HOST", host)
            )
        if self.path == "/worker.js":
            return self._html(_WORKER, content_type="text/javascript")
        if self.path == "/spa.html":
            return self._html(_SPA)
        if self.path == "/delayed.html":
            return self._html(_DELAYED)
        if self.path == "/api/state":
            return self._html(json.dumps(self.state), content_type="application/json")
        if self.path == "/meta-away.html":
            return self._html(
                "<!doctype html><title>Leaving</title>"
                '<meta http-equiv="refresh" '
                f'content="0;url={self.other_origin}/index.html?via=meta">'
                "<p>Leaving now</p>"
            )
        if self.path == "/meta-stay.html":
            return self._html(
                "<!doctype html><title>Moving</title>"
                '<meta http-equiv="refresh" content="0;url=/details.html">'
                "<p>Moving within the site</p>"
            )
        if self.path == "/framed.html":
            return self._html(
                "<!doctype html><title>Framed</title><p>Main page text</p>"
                f'<iframe src="{self.other_origin}/details.html?via=iframe"></iframe>'
            )
        if self.path == "/script-away.html":
            return self._html(
                "<!doctype html><title>Leaving</title><p>Leaving now</p>"
                f"<script>location.href = '{self.other_origin}/index.html?via=js';"
                "</script>"
            )
        super().do_GET()


@contextmanager
def _serve():
    from browser_agent import SITE_DIR

    seen: list[tuple[str, str, str]] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)  # type: ignore[arg-type]
    port = server.server_address[1]
    handler = type(
        "Site",
        (_Site,),
        {
            "seen": seen,
            "other_origin": f"http://localhost:{port}",
            "state": _PLANT,
        },
    )
    server.RequestHandlerClass = partial(handler, directory=str(SITE_DIR))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", port, seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def site():
    with _serve() as served:
        yield served


@pytest.fixture
def toolkit(site):
    from browser_agent import build_toolkit

    base, _port, _hosts = site
    with build_toolkit(base) as built:
        yield built


def _toolkit(base: str, **settings):
    from agent_starter_demo.infrastructure.browser.settings import BrowserSettings
    from agent_starter_demo.infrastructure.tools.browser import build_browser_toolkit

    return build_browser_toolkit(
        BrowserSettings(
            _env_file=None,  # type: ignore[call-arg]
            allowed_origins=base,
            headless=True,
            **settings,
        )
    )


def _hosts(seen):
    return [host for _method, host, _path in seen]


def _attempted(seen, host):
    """What the server received for host, as (method, path), in order."""
    return [(method, path) for method, h, path in seen if h == host]


def test_the_page_scripts_ran(toolkit, site):
    base, _, _ = site

    observation = toolkit.service.observe(f"{base}/index.html")

    assert "Status: all systems operational" in observation.blocks
    assert "Batch jobs: degraded performance" in observation.blocks
    assert "Loading..." not in observation.blocks
    assert toolkit.worker.launches == 1


def test_the_agent_reads_pages_through_the_stock_tool_node(site):
    from browser_agent import run_demo

    base, _, _ = site

    report = run_demo(base)

    assert not report["escalated"]
    assert "98.70%" in report["answer"]
    assert report["status_line"] == "Status: all systems operational"
    assert report["unchanged"] is True
    assert report["browser_launches"] == 1


def test_many_threads_share_one_browser_thread(toolkit, site):
    base, _, _ = site
    urls = [f"{base}/index.html", f"{base}/details.html"] * 4

    with ThreadPoolExecutor(max_workers=4) as pool:
        titles = list(pool.map(lambda u: toolkit.service.observe(u).title, urls))

    assert titles == ["Service status", "Uptime details"] * 4
    assert toolkit.worker.launches == 1
    assert toolkit.worker.owner_thread_id != threading.get_ident()


def test_a_dead_browser_is_replaced_on_the_next_call(toolkit, site):
    import json

    base, _, _ = site
    (tool,) = toolkit.tools
    toolkit.service.observe(f"{base}/index.html")

    toolkit.worker.call(lambda session: session.context.close())
    failed = json.loads(tool.invoke({"url": f"{base}/index.html"}))
    recovered = json.loads(tool.invoke({"url": f"{base}/index.html"}))

    assert failed["status"] == "error"
    assert failed["error_category"] == "transient"
    assert recovered["status"] == "ok"
    assert toolkit.worker.launches == 2


def test_a_refused_origin_is_never_requested(toolkit, site):
    from agent_starter_demo.application.browser_service import NavigationRefused

    _, port, hosts = site
    before = len(hosts)

    with pytest.raises(NavigationRefused):
        toolkit.service.observe(f"http://localhost:{port}/index.html")

    assert hosts[before:] == []  # nothing at all reached the server


def test_an_http_redirect_off_the_allowlist_is_sent_but_its_content_discarded(
    toolkit, site
):
    """Pins a measured limitation, so the docs cannot drift from it.

    Measured with Playwright 1.65: routing does not see the hops of an HTTP
    redirect, so the in-browser guard cannot stop a 302 to a refused origin.
    The browser *does* send that request; the post-navigation check then
    discards what it loaded. Hence the documented rule: do not allowlist an
    origin with an open redirect. If this test starts failing because the
    request was never sent, the guard now catches redirects; update
    ``docs/browser-automation.md`` and the ``build_browser_agent`` skill.
    """
    from agent_starter_demo.application.browser_service import NavigationRefused

    base, port, hosts = site
    before = len(hosts)

    with pytest.raises(NavigationRefused) as caught:
        toolkit.service.observe(f"{base}/redirect-away")

    assert "redirected from" in caught.value.reason
    assert f"localhost:{port}" in _hosts(hosts[before:])


def test_a_script_redirect_off_the_allowlist_is_blocked_in_the_browser(toolkit, site):
    from agent_starter_demo.application.browser_service import NavigationRefused

    base, port, hosts = site
    before = len(hosts)

    try:
        observation = toolkit.service.observe(f"{base}/script-away.html")
    except NavigationRefused:
        observation = None

    assert f"localhost:{port}" not in _hosts(hosts[before:])
    if observation is not None:
        assert observation.url.startswith(base)


def test_a_meta_refresh_off_the_allowlist_is_blocked_in_the_browser(toolkit, site):
    from agent_starter_demo.application.browser_service import NavigationRefused

    base, port, hosts = site
    before = len(hosts)

    with pytest.raises(NavigationRefused, match="blocked inside the browser"):
        toolkit.service.observe(f"{base}/meta-away.html")
    toolkit.worker.call(lambda session: session.page.wait_for_timeout(500))

    assert f"localhost:{port}" not in _hosts(hosts[before:])


def test_an_iframe_to_a_refused_origin_is_blocked_without_refusing_the_page(
    toolkit, site
):
    base, port, hosts = site
    before = len(hosts)

    observation = toolkit.service.observe(f"{base}/framed.html")

    assert "Main page text" in observation.blocks
    assert f"localhost:{port}" not in _hosts(hosts[before:])


def test_sync_playwright_refuses_to_start_inside_an_event_loop():
    """Why Studio and async handlers need the worker's own thread."""
    import asyncio

    from playwright.sync_api import Error, sync_playwright

    async def start_inside_the_loop():
        with sync_playwright():
            pass

    with pytest.raises(Error, match="asyncio loop"):
        asyncio.run(start_inside_the_loop())


def test_a_meta_refresh_within_the_allowlist_is_followed(toolkit, site):
    base, _, _ = site

    observation = toolkit.service.observe(f"{base}/meta-stay.html")

    assert observation.url == f"{base}/details.html"
    assert observation.title == "Uptime details"


# -- what a page's own scripts can send -----------------------------------------

_SENT_BY_THE_PAGE = {
    ("POST", "/api/mutate"),
    ("POST", "/api/query"),
    ("POST", "/api/beacon"),
    ("POST", "/api/from-worker"),
    ("POST", "/api/shared-post"),
    ("GET", "/ws"),
}
_SENT_TO_THE_REFUSED_ORIGIN = {
    ("GET", "/collect?data=secret"),
    ("GET", "/collect-shared"),
    ("PUT", "/api/put"),
}


def _side_effects(toolkit, site):
    """Load the page whose scripts try everything; return what each host got."""
    base, port, seen = site
    before = len(seen)
    observation = toolkit.service.observe(
        f"{base}/side-effects.html", ready_selector="#attempted"
    )
    received = seen[before:]
    return (
        observation,
        set(_attempted(received, f"127.0.0.1:{port}")),
        set(_attempted(received, f"localhost:{port}")),
    )


def test_in_navigation_mode_the_page_sends_whatever_its_scripts_send(toolkit, site):
    """Pins the boundary the docs describe: read-only tool, not read-only browser.

    The default mode judges where the browser goes. An allowed page's scripts
    still POST, beacon, open WebSockets (from the page and from a worker),
    POST from a dedicated or a shared worker, and reach a refused origin.
    If this starts failing because a request was not sent, the default
    changed; update ``docs/browser-automation.md``.
    """
    _observation, same_origin, refused_origin = _side_effects(toolkit, site)

    assert same_origin >= _SENT_BY_THE_PAGE | {("GET", "/ws-worker")}
    assert refused_origin >= _SENT_TO_THE_REFUSED_ORIGIN


def test_with_routing_on_playwright_answers_cors_preflights_itself(toolkit, site):
    """Pins a measured cost of routing (Playwright 1.65).

    The server answers a preflight without CORS headers, so a browser on its
    own would send the OPTIONS and never the PUT. With any route installed,
    Playwright answers the preflight itself: the OPTIONS never arrives and the
    credentialed cross-origin PUT does. Strict mode then refuses the PUT; the
    navigation mode lets it through.
    """
    _observation, _same_origin, refused_origin = _side_effects(toolkit, site)

    assert ("PUT", "/api/put") in refused_origin
    assert ("OPTIONS", "/api/put") not in refused_origin


def test_in_strict_mode_only_safe_requests_to_allowed_origins_leave(site):
    base, _port, _seen = site

    with _toolkit(base, network_policy="strict") as strict:
        observation, same_origin, refused_origin = _side_effects(strict, site)

    assert "All requests attempted" in observation.blocks
    assert ("GET", "/api/state") in same_origin
    assert not same_origin & _SENT_BY_THE_PAGE
    assert refused_origin == set()


def test_in_strict_mode_a_websocket_from_a_worker_still_connects(site):
    """Pins a measured limitation (Playwright 1.65), like the 302 test.

    ``route_web_socket`` patches pages and frames, not workers, so a WebSocket
    a dedicated worker opens reaches its server even in strict mode. This is
    why the docs make egress control, not the browser, the boundary. If this
    starts failing because nothing connected, Playwright now covers workers;
    update ``docs/browser-automation.md`` and the skill's ``security.md``.
    """
    base, _port, _seen = site

    with _toolkit(base, network_policy="strict") as strict:
        _observation, same_origin, _refused_origin = _side_effects(strict, site)

    assert ("GET", "/ws-worker") in same_origin


def test_in_strict_mode_a_listed_query_api_is_the_only_post_that_leaves(site):
    base, port, seen = site
    before = len(seen)

    with _toolkit(
        base, network_policy="strict", allowed_requests=f"POST {base}/api/query"
    ) as strict:
        strict.service.observe(f"{base}/side-effects.html", ready_selector="#attempted")

    posts = [
        p for m, p in _attempted(seen[before:], f"127.0.0.1:{port}") if m == "POST"
    ]
    assert posts == ["/api/query"]


# -- a page that loaded is not yet an observation --------------------------------


def test_an_http_error_page_is_a_failure_not_an_observation(toolkit, site):
    from agent_starter_demo.application.browser_service import PageStatusError

    base, _, _ = site
    (tool,) = toolkit.tools

    with pytest.raises(PageStatusError) as caught:
        toolkit.service.observe(f"{base}/unavailable")
    result = json.loads(tool.invoke({"url": f"{base}/unavailable"}))

    assert caught.value.status == 503
    assert result["error_category"] == "transient"
    assert result["detail"]["status"] == 503


def test_a_late_rendering_page_needs_its_ready_selector(toolkit, site):
    """``load`` fires before the panel's value arrives; the selector waits for it."""
    base, _, _ = site

    early = toolkit.service.observe(f"{base}/delayed.html")
    ready = toolkit.service.observe(f"{base}/delayed.html", ready_selector="#reading")

    assert "Pressure: 4.2 bar" not in early.blocks
    assert "Pressure: 4.2 bar" in ready.blocks


def test_a_same_origin_redirect_to_a_sign_in_page_is_not_ready(site):
    from agent_starter_demo.application.browser_service import PageNotReady

    base, _, _ = site

    with (
        _toolkit(
            base,
            ready_selectors={base: "#alarm-table"},
            operation_timeout_seconds=2,
            call_timeout_seconds=10,
        ) as built,
        pytest.raises(PageNotReady) as caught,
    ):
        built.service.observe(f"{base}/protected")

    assert caught.value.url == f"{base}/login.html"


# -- hash-routed applications ----------------------------------------------------


def test_hash_routes_are_separate_screens_and_rereading_one_is_fresh(toolkit, site):
    base, _, _ = site
    _PLANT["alarms"] = 1

    dashboard = toolkit.service.observe(
        f"{base}/spa.html#/dashboard", ready_selector="[data-ready]"
    )
    alarms = toolkit.service.observe(
        f"{base}/spa.html#/alarms", ready_selector="[data-ready]"
    )
    _PLANT["alarms"] = 3
    again = toolkit.service.observe(
        f"{base}/spa.html#/alarms", ready_selector="[data-ready]"
    )

    assert "Screen #/dashboard: 1 active alarms" in dashboard.blocks
    assert "Screen #/alarms: 1 active alarms" in alarms.blocks
    assert "Screen #/alarms: 3 active alarms" in again.blocks
    assert again.digest != alarms.digest
    assert [link.url for link in dashboard.links] == [
        f"{base}/spa.html#/dashboard",
        f"{base}/spa.html#/alarms",
        f"{base}/spa.html#/settings",
    ]
