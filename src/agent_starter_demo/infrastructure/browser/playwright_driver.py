"""The Playwright adapter: the only module that imports Playwright.

Three pieces, kept apart so most of this file is testable without a browser:

- :func:`open_browser` launches Chromium and yields a :class:`BrowserSession`.
  It is the literal construction step, the one place excluded from coverage,
  and it runs on the :class:`BrowserWorker` thread. ``make browser-smoke``
  exercises it against a local web application.
- :func:`render_page`, :func:`guard_request` and :func:`refuse_web_socket` are
  the behaviour. They take the page, route and request objects as arguments,
  so the offline suite drives them with fakes.
- :class:`PlaywrightPageSource` is the :class:`PageSource` the application
  service depends on. Every ``render`` is one job on the worker.

Synchronous Playwright, deliberately: the agent's tool node is synchronous,
and the worker thread gives the sync API the one thing it needs, a thread of
its own with no event loop. ``docs/browser-automation.md`` explains when the
async API is the better choice.
"""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any

from agent_starter_demo.application.browser_service import (
    NavigationRefused,
    RenderedPage,
)
from agent_starter_demo.infrastructure.browser.errors import (
    first_line,
    is_browser_gone,
    is_playwright_timeout,
)
from agent_starter_demo.infrastructure.browser.profile import (
    ensure_profile_dir,
    resolve_profile_dir,
)
from agent_starter_demo.infrastructure.browser.worker import BrowserWorker

if TYPE_CHECKING:
    from collections.abc import Iterator

    from agent_starter_demo.domain.browser.network import NetworkPolicy
    from agent_starter_demo.infrastructure.browser.settings import (
        BrowserSettings,
        WaitUntil,
    )

logger = logging.getLogger(__name__)

_MISSING_EXTRA = (
    "Browser automation needs the 'browser' extra. Install it with "
    "`make browser-install` (uv sync --extra browser, then "
    "`playwright install chromium`)."
)


@dataclass(frozen=True, slots=True)
class BlockedNavigation:
    """A main-frame navigation the guard aborted, and which rule refused it."""

    url: str
    reason: str
    blocked_by: str


@dataclass
class BrowserSession:
    """What the worker thread owns: the context, its page, and what was blocked."""

    context: Any
    page: Any
    blocked: list[BlockedNavigation] = field(default_factory=list)


def launch_args(network: NetworkPolicy) -> list[str]:
    """Chromium flags a network policy needs.

    Strict mode removes ``SharedWorker``: Playwright never routes a shared
    worker's requests, so a script on an allowed page could otherwise ``fetch``
    any origin, with any method, from one. Measured with Playwright 1.65; the
    flag makes the constructor undefined in every frame.
    """
    return ["--disable-blink-features=SharedWorker"] if network.strict else []


def guard_request(
    network: NetworkPolicy, session: BrowserSession, route: Any, request: Any
) -> None:
    """Abort a request the network policy refuses, before it is sent.

    In the default ``navigation`` mode only navigation requests are judged:
    a script, meta refresh or iframe sending the page to a refused origin,
    for instance with data in the query string. What else a page sends
    (scripts and images from a CDN, but also a ``fetch`` POST) goes out
    unjudged. In ``strict`` mode every routed request is judged, which is the
    mode for a signed-in agent that must not change anything; see
    :mod:`agent_starter_demo.domain.browser.network` for what it still cannot see.

    Every refused request is aborted, but only a navigation of the session
    page's own main frame is recorded: that is the one that makes the page the
    agent asked for a refusal. A blocked iframe, image or ``fetch`` on an
    allowed page is not a reason to call the whole read forbidden.
    """
    navigation = bool(request.is_navigation_request())
    verdict = network.check(
        method=request.method, url=request.url, navigation=navigation
    )
    if verdict.allowed:
        route.continue_()
        return
    page = session.page
    if navigation and page is not None and request.frame == page.main_frame:
        session.blocked.append(
            BlockedNavigation(request.url, verdict.reason, verdict.blocked_by)
        )
    logger.info("Blocked %s %s: %s.", request.method, request.url, verdict.reason)
    route.abort("blockedbyclient")


def refuse_web_socket(web_socket: Any) -> None:
    """Close a WebSocket before it reaches the server (strict mode only).

    Request rules cannot inspect what travels over an open socket, so strict
    mode does not open one. The handler never calls ``connect_to_server``,
    which is what keeps the connection from leaving the browser. Playwright
    applies it to pages and frames, not to workers: a WebSocket a dedicated
    worker opens still connects. Both measured with Playwright 1.65 in
    ``tests/test_browser_live.py``.
    """
    logger.info("Blocked WebSocket %s: strict network policy.", web_socket.url)
    web_socket.close(code=1008, reason="blocked by the browser network policy")


class _Deadline:
    """One time budget for a whole read, shared by every wait inside it.

    Without it each step (navigation, ready wait, settling after a client-side
    redirect) could spend the full operation timeout, and the worst case of a
    read would be several times what the settings promise.
    """

    def __init__(self, seconds: float | None) -> None:
        self._end = None if seconds is None else time.monotonic() + seconds

    def remaining_ms(self) -> float | None:
        """Milliseconds left, at least 1, or ``None`` for Playwright's default."""
        if self._end is None:
            return None
        return max(1.0, (self._end - time.monotonic()) * 1000)


_CONTENT_ATTEMPTS = 3


def _read_content(page: Any, deadline: _Deadline) -> str:
    """``page.content()``, retried while a client-side navigation settles.

    A meta refresh or a script can start a navigation right after the page
    loaded, and Playwright then refuses to read the DOM ("the page is
    navigating"); measured with Playwright 1.65 on a meta refresh. Waiting for
    the load state alone is not enough, because the page still reports its old
    "loaded" state for a moment. So: pause briefly, wait for the load state,
    try again, a bounded number of times, within the read's deadline.
    """
    for attempt in range(_CONTENT_ATTEMPTS):
        try:
            return str(page.content())
        except Exception as exc:
            if "is navigating" not in str(exc) or attempt == _CONTENT_ATTEMPTS - 1:
                raise
            page.wait_for_timeout(200)
            page.wait_for_load_state("load", timeout=deadline.remaining_ms())
    raise AssertionError("unreachable")


def _refused(url: str, blocked: list[BlockedNavigation]) -> NavigationRefused:
    first = blocked[0]
    if first.blocked_by == "network_policy":
        reason = (
            f"blocked inside the browser: {url} led to a request the strict "
            f"network policy refused ({first.reason})"
        )
    else:
        reason = (
            f"blocked inside the browser: {url} led to an origin not on the allowlist"
        )
    return NavigationRefused(first.url, reason, blocked_by=first.blocked_by)


def _may_stay_in_document(target: str) -> bool:
    """True when going to ``target`` might not load a new document.

    A URL that equals the current one apart from its fragment is a
    same-document navigation: no request, no reload, and ``goto`` returns no
    response. On a hash-routed application the old screen is then read before
    the new one renders, and re-reading the same ``#/route`` to poll it never
    fetches fresh data; both measured with Playwright 1.65.

    Whether two URLs are "equal apart from the fragment" is decided by
    Chromium after normalising them (host case, default port, a missing ``/``),
    so any target with a fragment is treated as one that might stay. The cost
    is one ``about:blank`` load; the alternative is reimplementing Chromium's
    URL normalisation and getting a stale read whenever it differs.
    """
    return "#" in target


_INVALID_SELECTOR_MARKERS = ("while parsing css selector", "is not a valid selector")


def _wait_until_ready(page: Any, selector: str, deadline: _Deadline) -> bool:
    """Wait, within the read's deadline, for ``selector`` to be visible.

    Raises:
        ValueError: if Playwright cannot parse the selector, so a typo in
            ``BROWSER_READY_SELECTORS`` reads as a configuration error rather
            than a failure worth retrying.
    """
    try:
        page.wait_for_selector(selector, timeout=deadline.remaining_ms())
    except Exception as exc:
        if is_playwright_timeout(exc):
            return False
        message = str(exc).lower()
        if any(marker in message for marker in _INVALID_SELECTOR_MARKERS):
            raise ValueError(
                f"invalid ready selector {selector!r}: {first_line(exc)}"
            ) from exc
        raise
    return True


def render_page(
    session: BrowserSession,
    url: str,
    *,
    wait_until: WaitUntil = "load",
    ready_selector: str | None = None,
    timeout_seconds: float | None = None,
) -> RenderedPage:
    """Navigate the session's page to ``url`` and read the rendered result.

    Returns plain data only. ``page.content()`` is the DOM after scripts ran,
    which is the reason to use a browser at all rather than an HTTP client.
    The URL and title are read after the content, since a client-side redirect
    may have changed both.

    ``timeout_seconds`` bounds the whole read: the navigation, the ready wait
    and any settling share it.

    Every read loads a fresh document: when ``url`` has a fragment, the page
    goes to ``about:blank`` first, so a hash-routed screen is rendered from
    scratch and reports its own status. The status is the one ``goto`` saw for
    the document it loaded; a client-side redirect after that is covered by
    ``ready_selector``, not by the status. The ready wait is skipped for an
    HTTP error, which fails anyway.

    Raises:
        NavigationRefused: if the request guard aborted a main-frame
            navigation during this call: a script or meta refresh heading for
            a refused origin, or, in strict mode, a form ``POST``. (The URL
            asked for was already checked by the service before the browser
            was asked.)
        ValueError: if ``ready_selector`` is not a valid selector.
    """
    session.blocked.clear()
    page = session.page
    deadline = _Deadline(timeout_seconds)
    try:
        if _may_stay_in_document(url):
            page.goto("about:blank", timeout=deadline.remaining_ms())
        response = page.goto(
            url, wait_until=wait_until, timeout=deadline.remaining_ms()
        )
        status = int(response.status) if response is not None else None
        ready = None
        if ready_selector and (status is None or status < 400):
            ready = _wait_until_ready(page, ready_selector, deadline)
        html = _read_content(page, deadline)
    except Exception as exc:
        if session.blocked:
            raise _refused(url, session.blocked) from exc
        raise
    if session.blocked:
        raise _refused(url, session.blocked)
    return RenderedPage(
        url=str(page.url),
        title=str(page.title()),
        html=html,
        status=status,
        ready=ready,
    )


@contextmanager
def open_browser(  # pragma: no cover - launches Chromium; see make browser-smoke
    settings: BrowserSettings,
    network: NetworkPolicy,
    *,
    guard: bool = True,
    headless: bool | None = None,
) -> Iterator[BrowserSession]:
    """Launch Chromium and yield a session. Must run on the worker thread.

    With ``BROWSER_PROFILE_DIR`` set, the context is persistent and reuses the
    session signed into by hand; otherwise it is a fresh, throwaway context.
    Service workers are blocked because Playwright's routing cannot see the
    requests they make, and the request guard depends on routing. In strict
    mode, WebSockets from pages and frames are refused and ``SharedWorker``
    is removed (:func:`launch_args`). ``guard=False`` is for the manual login
    only, where a person is driving and an identity provider on another
    origin must be reachable.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(_MISSING_EXTRA) from exc

    profile = resolve_profile_dir(settings.profile_dir)
    run_headless = settings.headless if headless is None else headless
    timeout_ms = int(settings.operation_timeout_seconds * 1000)
    args = launch_args(network) if guard else []
    with sync_playwright() as playwright:
        browser = None
        if profile is not None:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(ensure_profile_dir(profile)),
                headless=run_headless,
                locale=settings.locale,
                service_workers="block",
                args=args,
            )
        else:
            browser = playwright.chromium.launch(headless=run_headless, args=args)
            context = browser.new_context(
                locale=settings.locale, service_workers="block"
            )
        try:
            context.set_default_timeout(timeout_ms)
            context.set_default_navigation_timeout(timeout_ms)
            session = BrowserSession(context=context, page=None)
            if guard:
                context.route("**/*", partial(guard_request, network, session))
                if network.strict:
                    context.route_web_socket("**/*", refuse_web_socket)
            session.page = context.pages[0] if context.pages else context.new_page()
            yield session
        finally:
            context.close()
            if browser is not None:
                browser.close()


class PlaywrightPageSource:
    """A :class:`~agent_starter_demo.application.browser_service.PageSource` on a worker.

    Safe to call from any thread: each :meth:`render` is a single job on the
    :class:`BrowserWorker`, which owns the browser.
    """

    def __init__(
        self,
        worker: BrowserWorker[BrowserSession],
        *,
        wait_until: WaitUntil = "load",
        timeout_seconds: float | None = None,
    ) -> None:
        self._worker = worker
        self._wait_until = wait_until
        self._timeout_seconds = timeout_seconds

    @property
    def worker(self) -> BrowserWorker[BrowserSession]:
        """The worker that owns the browser. Close it to release Chromium."""
        return self._worker

    def render(self, url: str, *, ready_selector: str | None = None) -> RenderedPage:
        return self._worker.call(
            partial(
                render_page,
                url=url,
                wait_until=self._wait_until,
                ready_selector=ready_selector,
                timeout_seconds=self._timeout_seconds,
            )
        )


def build_browser_worker(
    settings: BrowserSettings, network: NetworkPolicy
) -> BrowserWorker[BrowserSession]:
    """A worker that launches Chromium on its first job, not before."""
    return BrowserWorker(
        partial(open_browser, settings, network),
        call_timeout=settings.call_timeout_seconds,
        is_fatal=is_browser_gone,
        name="browser-worker",
    )


__all__ = [
    "BlockedNavigation",
    "BrowserSession",
    "PlaywrightPageSource",
    "build_browser_worker",
    "guard_request",
    "launch_args",
    "open_browser",
    "refuse_web_socket",
    "render_page",
]
