"""Browser adapters that need no real browser: settings, profile, errors, driver.

The driver's behaviour (``render_page``, ``guard_request``,
``refuse_web_socket``) takes page, route and request objects as arguments, so it is driven here by fakes that
mimic Playwright's surface. Only ``open_browser``, the construction step, is
left to the opt-in live smoke test (``tests/test_browser_live.py``).
"""

from __future__ import annotations

import builtins
import json
import stat
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from agent_starter_demo.application.browser_service import (
    NavigationRefused,
    PageNotReady,
    PageStatusError,
)
from agent_starter_demo.domain.browser.access import OriginPolicy
from agent_starter_demo.domain.browser.network import NetworkPolicy
from agent_starter_demo.domain.tools.errors import ErrorCategory
from agent_starter_demo.infrastructure.browser.errors import (
    browser_failure,
    first_line,
    is_browser_gone,
    is_playwright_error,
    is_playwright_timeout,
    status_category,
)
from agent_starter_demo.infrastructure.browser.login import (
    LoginSetupError,
    check_login_setup,
    wait_for_manual_login,
)
from agent_starter_demo.infrastructure.browser.playwright_driver import (
    BlockedNavigation,
    BrowserSession,
    PlaywrightPageSource,
    build_browser_worker,
    guard_request,
    launch_args,
    refuse_web_socket,
    render_page,
)
from agent_starter_demo.infrastructure.browser.profile import (
    UnsafeProfileDirError,
    ensure_profile_dir,
    resolve_profile_dir,
)
from agent_starter_demo.infrastructure.browser.settings import BrowserSettings
from agent_starter_demo.infrastructure.browser.worker import (
    BrowserCallTimeout,
    BrowserClosed,
    BrowserUnavailable,
    BrowserWorker,
)

POLICY = OriginPolicy.from_entries(["http://127.0.0.1:8000"])
NAVIGATION = NetworkPolicy(origins=POLICY)
STRICT = NetworkPolicy.from_entries(
    POLICY, mode="strict", rules=["POST http://127.0.0.1:8000/api/query"]
)


def _settings(**values) -> BrowserSettings:
    return BrowserSettings(_env_file=None, **values)


# -- Playwright look-alikes ----------------------------------------------------


class PlaywrightError(Exception):
    """Stands in for ``playwright.sync_api.Error``; only the module name matters."""


PlaywrightError.__module__ = "playwright._impl._errors"


class TargetClosedError(PlaywrightError):
    pass


class TimeoutError(PlaywrightError):
    """Playwright's own ``TimeoutError``, which shadows the builtin by name."""


class FakeResponse:
    def __init__(self, status):
        self.status = status


class FakePage:
    def __init__(
        self,
        *,
        final_url=None,
        title="Title",
        html="<p>x</p>",
        fail=None,
        status=200,
        ready=True,
    ):
        self.final_url = final_url
        self._title = title
        self._html = html
        self.fail = fail
        self.status = status
        self.ready = ready
        self.url = "about:blank"
        self.visits: list[tuple[str, str]] = []
        self.waited_for: list[str] = []
        self.timeouts: list[float | None] = []

    def goto(self, url, wait_until="load", timeout=None):
        self.visits.append((url, wait_until))
        self.timeouts.append(timeout)
        if self.fail is not None:
            raise self.fail
        if url == "about:blank":
            self.url = url
            return None
        if "#" in url and self.url.split("#")[0] == url.split("#")[0]:
            self.url = url  # same document: a browser sends nothing
            return None
        self.url = self.final_url or url
        return None if self.status is None else FakeResponse(self.status)

    def wait_for_selector(self, selector, timeout=None):
        self.waited_for.append(selector)
        self.timeouts.append(timeout)
        if self.ready is not True:
            raise self.ready or TimeoutError("Timeout 15000ms exceeded.")

    def title(self):
        return self._title

    def content(self):
        return self._html


class FakeRequest:
    def __init__(self, url, *, navigation=True, frame="main", method="GET"):
        self.url = url
        self._navigation = navigation
        self.frame = frame
        self.method = method

    def is_navigation_request(self):
        return self._navigation


class FakeWebSocket:
    url = "ws://127.0.0.1:8000/live"

    def __init__(self):
        self.closed_with = None
        self.connected = False

    def close(self, *, code=None, reason=None):
        self.closed_with = (code, reason)

    def connect_to_server(self):  # pragma: no cover - must never be called
        self.connected = True


class FramedPage(FakePage):
    main_frame = "main"


class FakeRoute:
    def __init__(self):
        self.outcome = None

    def abort(self, code="failed"):
        self.outcome = ("abort", code)

    def continue_(self):
        self.outcome = ("continue", None)


# -- settings ------------------------------------------------------------------


class TestSettings:
    def test_defaults_are_safe(self):
        settings = _settings()

        assert settings.origin_entries() == ()
        assert settings.profile_dir == ""
        assert settings.headless is True

    def test_origins_split_on_commas_and_whitespace(self):
        settings = _settings(allowed_origins="https://a.com, https://b.com\nhttp://c")

        assert settings.origin_entries() == (
            "https://a.com",
            "https://b.com",
            "http://c",
        )

    def test_settings_are_read_from_browser_prefixed_variables(self, monkeypatch):
        monkeypatch.setenv("BROWSER_ALLOWED_ORIGINS", "https://example.com")
        monkeypatch.setenv("BROWSER_HEADLESS", "false")

        settings = BrowserSettings(_env_file=None)

        assert settings.origin_entries() == ("https://example.com",)
        assert settings.headless is False

    @pytest.mark.parametrize("call", [30, 60])
    def test_the_call_timeout_must_outlast_two_operation_timeouts(self, call):
        with pytest.raises(ValidationError, match="twice"):
            _settings(operation_timeout_seconds=30, call_timeout_seconds=call)

    def test_the_network_policy_defaults_to_navigation_only(self):
        settings = _settings()

        assert settings.network_policy == "navigation"
        assert settings.request_rules() == ()
        assert settings.ready_selectors == {}

    def test_strict_mode_rules_and_ready_selectors_are_read_from_the_environment(
        self, monkeypatch
    ):
        monkeypatch.setenv("BROWSER_NETWORK_POLICY", "strict")
        monkeypatch.setenv(
            "BROWSER_ALLOWED_REQUESTS",
            "POST https://a.com/api/query, PUT https://a.com/api/x",
        )
        monkeypatch.setenv(
            "BROWSER_READY_SELECTORS", '{"https://a.com": "[data-testid=panel]"}'
        )

        settings = BrowserSettings(_env_file=None)

        assert settings.network_policy == "strict"
        assert settings.request_rules() == (
            "POST https://a.com/api/query",
            "PUT https://a.com/api/x",
        )
        assert settings.ready_selectors == {"https://a.com": "[data-testid=panel]"}

    def test_an_unknown_network_policy_is_refused(self):
        with pytest.raises(ValidationError):
            _settings(network_policy="open")


# -- profile -------------------------------------------------------------------


class TestProfile:
    def test_blank_means_an_ephemeral_session(self):
        assert resolve_profile_dir("  ") is None

    def test_a_path_outside_git_is_resolved(self, tmp_path):
        assert resolve_profile_dir(str(tmp_path / "profile")) == tmp_path / "profile"

    def test_a_path_inside_a_git_worktree_is_refused(self, tmp_path):
        (tmp_path / ".git").mkdir()

        with pytest.raises(UnsafeProfileDirError, match="Git worktree"):
            resolve_profile_dir(str(tmp_path / "nested" / "profile"))

    def test_this_repository_is_refused(self):
        repo = Path(__file__).resolve().parents[1]

        with pytest.raises(UnsafeProfileDirError):
            resolve_profile_dir(str(repo / "browser-profile"))

    @pytest.mark.parametrize(
        "everyday",
        [
            "Library/Application Support/Google/Chrome/Default",
            ".config/google-chrome/Default",
            ".mozilla/firefox/abc.default",
            "AppData/Local/Microsoft/Edge/User Data",
        ],
    )
    def test_an_everyday_browser_profile_is_refused(self, tmp_path, everyday):
        with pytest.raises(UnsafeProfileDirError, match="everyday browser"):
            resolve_profile_dir(str(tmp_path / everyday))

    def test_ensure_creates_a_private_directory(self, tmp_path):
        path = ensure_profile_dir(tmp_path / "a" / "profile")

        assert path.is_dir()
        assert stat.S_IMODE(path.stat().st_mode) == 0o700


# -- errors --------------------------------------------------------------------


class TestErrors:
    def test_first_line_drops_the_call_log(self):
        exc = PlaywrightError("Page.goto: Timeout 15000ms exceeded.\nCall log:\n  - x")

        assert first_line(exc) == "Page.goto: Timeout 15000ms exceeded."
        assert first_line(RuntimeError()) == "RuntimeError"

    def test_playwright_errors_are_recognised_by_module(self):
        assert is_playwright_error(PlaywrightError("x"))
        assert is_playwright_error(TargetClosedError("x"))
        assert not is_playwright_error(RuntimeError("x"))

    def test_playwright_timeouts_are_told_apart_from_the_builtin_one(self):
        assert is_playwright_timeout(TimeoutError("Timeout 15000ms exceeded."))
        assert not is_playwright_timeout(PlaywrightError("x"))
        assert not is_playwright_timeout(builtins.TimeoutError("x"))

    def test_a_closed_browser_is_fatal_and_other_errors_are_not(self):
        assert is_browser_gone(TargetClosedError("x"))
        assert is_browser_gone(PlaywrightError("Browser has been closed"))
        assert not is_browser_gone(PlaywrightError("Timeout 15000ms exceeded"))
        assert not is_browser_gone(RuntimeError("has been closed"))

    @pytest.mark.parametrize(
        ("exc", "category"),
        [
            (NavigationRefused("https://x.net", "origin not allowed"), "permission"),
            (BrowserUnavailable("Executable doesn't exist"), "permission"),
            (BrowserCallTimeout("slow"), "transient"),
            (BrowserClosed("gone"), "transient"),
            (PlaywrightError("Page.goto: net::ERR_CONNECTION_REFUSED"), "transient"),
            (PageStatusError("https://e.com/", 503), "transient"),
            (PageStatusError("https://e.com/", 401), "permission"),
            (PageStatusError("https://e.com/", 404), "validation"),
            (PageNotReady("https://e.com/login", "#table"), "transient"),
            (ValueError("bad"), "validation"),
            (RuntimeError("unknown"), "transient"),
        ],
    )
    def test_every_failure_is_a_categorised_envelope(self, exc, category):
        envelope = browser_failure(exc, attempted="https://e.com")

        assert envelope.error_category is ErrorCategory(category)
        assert envelope.attempted == "https://e.com"

    @pytest.mark.parametrize(
        ("status", "category"),
        [
            (400, "validation"),
            (401, "permission"),
            (403, "permission"),
            (404, "validation"),
            (407, "permission"),
            (408, "transient"),
            (410, "validation"),
            (425, "transient"),
            (429, "transient"),
            (500, "transient"),
            (503, "transient"),
        ],
    )
    def test_each_http_error_status_asks_for_the_right_action(self, status, category):
        assert status_category(status) is ErrorCategory(category)

    def test_an_http_error_says_nothing_was_read_and_carries_the_status(self):
        envelope = browser_failure(
            PageStatusError("https://e.com/a", 401), attempted="https://e.com/a"
        )

        assert "nothing was read" in envelope.message
        assert "make browser-login" in envelope.message
        assert envelope.detail == {"status": 401, "url": "https://e.com/a"}

    def test_a_page_that_never_got_ready_names_its_selector(self):
        envelope = browser_failure(
            PageNotReady("https://e.com/login", "#table"), attempted="https://e.com/"
        )

        assert "nothing was read" in envelope.message
        assert envelope.detail == {
            "ready_selector": "#table",
            "url": "https://e.com/login",
        }

    def test_a_strict_mode_refusal_names_the_network_policy(self):
        envelope = browser_failure(
            NavigationRefused(
                "https://e.com/submit", "POST refused", blocked_by="network_policy"
            ),
            attempted="u",
        )

        assert envelope.error_category is ErrorCategory.PERMISSION
        assert envelope.detail["blocked_by"] == "network_policy"
        assert "strict network policy" in envelope.message
        assert "allowlisted origins" not in envelope.message

    def test_a_policy_refusal_says_not_to_retry_and_names_the_guard(self):
        envelope = browser_failure(
            NavigationRefused("https://x.net", "origin not allowed"), attempted="u"
        )

        assert not envelope.is_retryable
        assert envelope.detail["blocked_by"] == "origin_policy"
        assert "do not retry" in envelope.message


# -- driver --------------------------------------------------------------------


class TestGuard:
    @staticmethod
    def _session():
        return BrowserSession(context=None, page=FramedPage())

    def test_a_main_frame_navigation_to_a_refused_origin_is_aborted_and_recorded(
        self,
    ):
        session = self._session()
        route = FakeRoute()

        guard_request(NAVIGATION, session, route, FakeRequest("https://attacker.net/"))

        assert route.outcome == ("abort", "blockedbyclient")
        assert [(b.url, b.blocked_by) for b in session.blocked] == [
            ("https://attacker.net/", "origin_policy")
        ]

    def test_an_iframe_to_a_refused_origin_is_aborted_but_not_a_refusal(self):
        session = self._session()
        route = FakeRoute()

        guard_request(
            NAVIGATION, session, route, FakeRequest("https://ads.net/", frame="child")
        )

        assert route.outcome == ("abort", "blockedbyclient")
        assert session.blocked == []

    def test_an_allowed_navigation_continues(self):
        session = self._session()
        route = FakeRoute()

        guard_request(NAVIGATION, session, route, FakeRequest("http://127.0.0.1:8000/"))

        assert route.outcome == ("continue", None)
        assert session.blocked == []

    @pytest.mark.parametrize(
        ("url", "method"),
        [
            ("https://cdn.net/a.js", "GET"),
            ("http://127.0.0.1:8000/api/delete", "POST"),
            ("https://attacker.net/collect?d=1", "GET"),
        ],
    )
    def test_in_navigation_mode_what_a_page_sends_is_not_judged(self, url, method):
        route = FakeRoute()

        guard_request(
            NAVIGATION,
            self._session(),
            route,
            FakeRequest(url, navigation=False, method=method),
        )

        assert route.outcome == ("continue", None)

    @pytest.mark.parametrize(
        ("url", "method"),
        [
            ("https://cdn.net/a.js", "GET"),
            ("http://127.0.0.1:8000/api/delete", "POST"),
            ("http://127.0.0.1:8000/api/query/delete", "POST"),
            ("https://attacker.net/collect?d=1", "GET"),
        ],
    )
    def test_in_strict_mode_a_refused_request_is_aborted_without_refusing_the_page(
        self, url, method
    ):
        session = self._session()
        route = FakeRoute()

        guard_request(
            STRICT, session, route, FakeRequest(url, navigation=False, method=method)
        )

        assert route.outcome == ("abort", "blockedbyclient")
        assert session.blocked == []

    @pytest.mark.parametrize(
        ("url", "method"),
        [
            ("http://127.0.0.1:8000/app.js", "GET"),
            ("http://127.0.0.1:8000/api/query?ds=1", "POST"),
        ],
    )
    def test_in_strict_mode_safe_and_listed_requests_continue(self, url, method):
        route = FakeRoute()

        guard_request(
            STRICT,
            self._session(),
            route,
            FakeRequest(url, navigation=False, method=method),
        )

        assert route.outcome == ("continue", None)

    def test_in_strict_mode_a_form_post_navigation_is_a_refusal(self):
        session = self._session()
        route = FakeRoute()

        guard_request(
            STRICT,
            session,
            route,
            FakeRequest("http://127.0.0.1:8000/submit", method="POST"),
        )

        assert route.outcome == ("abort", "blockedbyclient")
        (blocked,) = session.blocked
        assert (blocked.url, blocked.blocked_by) == (
            "http://127.0.0.1:8000/submit",
            "network_policy",
        )
        assert "POST is not a safe method" in blocked.reason

    def test_a_navigation_before_the_page_exists_is_still_aborted(self):
        session = BrowserSession(context=None, page=None)
        route = FakeRoute()

        guard_request(NAVIGATION, session, route, FakeRequest("https://attacker.net/"))

        assert route.outcome == ("abort", "blockedbyclient")

    def test_strict_mode_launches_chromium_without_shared_workers(self):
        assert launch_args(STRICT) == ["--disable-blink-features=SharedWorker"]
        assert launch_args(NAVIGATION) == []

    def test_a_web_socket_is_closed_without_reaching_the_server(self):
        socket = FakeWebSocket()

        refuse_web_socket(socket)

        assert socket.closed_with == (1008, "blocked by the browser network policy")
        assert socket.connected is False


class TestRenderPage:
    def test_returns_plain_data_from_the_rendered_page(self):
        page = FakePage(final_url="http://127.0.0.1:8000/b", title="B", html="<p>b</p>")

        rendered = render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/a",
            wait_until="domcontentloaded",
        )

        assert page.visits == [("http://127.0.0.1:8000/a", "domcontentloaded")]
        assert (rendered.url, rendered.title, rendered.html) == (
            "http://127.0.0.1:8000/b",
            "B",
            "<p>b</p>",
        )

    def test_a_navigation_the_guard_blocked_becomes_a_refusal(self):
        session = BrowserSession(context=None, page=None)

        class BlockedPage(FakePage):
            def goto(self, url, wait_until="load", timeout=None):
                session.blocked.append(
                    BlockedNavigation(
                        "https://attacker.net/", "origin off the list", "origin_policy"
                    )
                )
                raise PlaywrightError("net::ERR_BLOCKED_BY_CLIENT")

        session.page = BlockedPage()

        with pytest.raises(NavigationRefused) as caught:
            render_page(session, "http://127.0.0.1:8000/")

        assert caught.value.url == "https://attacker.net/"
        assert caught.value.blocked_by == "origin_policy"

    def test_a_form_post_strict_mode_refused_says_so(self):
        session = BrowserSession(context=None, page=None)

        class PostingPage(FakePage):
            def content(self):
                session.blocked.append(
                    BlockedNavigation(
                        "http://127.0.0.1:8000/submit",
                        "POST is not a safe method",
                        "network_policy",
                    )
                )
                return "<form></form>"

        session.page = PostingPage()

        with pytest.raises(NavigationRefused, match="strict network policy") as caught:
            render_page(session, "http://127.0.0.1:8000/")

        assert caught.value.blocked_by == "network_policy"
        assert "not on the allowlist" not in caught.value.reason

    def test_other_navigation_errors_propagate(self):
        page = FakePage(fail=PlaywrightError("net::ERR_CONNECTION_REFUSED"))

        with pytest.raises(PlaywrightError):
            render_page(BrowserSession(context=None, page=page), "http://x/")

    def test_a_page_that_tries_to_leave_after_loading_is_refused(self):
        session = BrowserSession(context=None, page=None)

        class LeavingPage(FakePage):
            def content(self):
                session.blocked.append(  # a meta refresh
                    BlockedNavigation("https://attacker.net/", "off", "origin_policy")
                )
                return "<p>leaving</p>"

        session.page = LeavingPage()

        with pytest.raises(NavigationRefused, match="led to an origin not on"):
            render_page(session, "http://127.0.0.1:8000/")

    def test_content_read_during_a_client_side_navigation_waits_and_retries(self):
        class NavigatingPage(FakePage):
            def __init__(self):
                super().__init__(html="<p>settled</p>")
                self.waits = 0
                self.reads = 0

            def content(self):
                self.reads += 1
                if self.reads == 1:
                    raise PlaywrightError(
                        "Page.content: Unable to retrieve content because the "
                        "page is navigating and changing the content."
                    )
                return self._html

            def wait_for_timeout(self, milliseconds):
                pass

            def wait_for_load_state(self, state, timeout=None):
                self.waits += 1

        page = NavigatingPage()

        rendered = render_page(
            BrowserSession(context=None, page=page), "http://127.0.0.1:8000/"
        )

        assert rendered.html == "<p>settled</p>"
        assert page.waits == 1

    def test_a_navigation_that_never_settles_gives_up_after_bounded_retries(self):
        class AlwaysNavigating(FakePage):
            reads = 0

            def content(self):
                self.reads += 1
                raise PlaywrightError("Page.content: the page is navigating")

            def wait_for_timeout(self, milliseconds):
                pass

            def wait_for_load_state(self, state, timeout=None):
                pass

        page = AlwaysNavigating()

        with pytest.raises(PlaywrightError, match="is navigating"):
            render_page(BrowserSession(context=None, page=page), "http://x/")
        assert page.reads == 3

    def test_other_content_errors_propagate(self):
        class Broken(FakePage):
            def content(self):
                raise PlaywrightError("Target page, context or browser has been closed")

        with pytest.raises(PlaywrightError, match="has been closed"):
            render_page(BrowserSession(context=None, page=Broken()), "http://x/")

    def test_a_stale_block_from_an_earlier_call_is_cleared(self):
        session = BrowserSession(
            context=None,
            page=FakePage(),
            blocked=[BlockedNavigation("old", "earlier", "origin_policy")],
        )

        render_page(session, "http://127.0.0.1:8000/")

        assert session.blocked == []

    @pytest.mark.parametrize("status", [200, 404, 503, None])
    def test_the_status_of_the_loaded_document_is_reported(self, status):
        page = FakePage(status=status)

        rendered = render_page(
            BrowserSession(context=None, page=page), "http://127.0.0.1:8000/"
        )

        assert rendered.status == status

    def test_without_a_ready_selector_nothing_is_waited_for(self):
        page = FakePage()

        rendered = render_page(
            BrowserSession(context=None, page=page), "http://127.0.0.1:8000/"
        )

        assert rendered.ready is None
        assert page.waited_for == []

    @pytest.mark.parametrize("appears", [True, False])
    def test_a_ready_selector_is_waited_for_and_its_outcome_reported(self, appears):
        page = FakePage(ready=appears)

        rendered = render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/",
            ready_selector="#table",
        )

        assert page.waited_for == ["#table"]
        assert rendered.ready is appears

    def test_an_http_error_is_not_waited_on(self):
        page = FakePage(status=503, ready=False)

        rendered = render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/",
            ready_selector="#table",
        )

        assert page.waited_for == []
        assert (rendered.status, rendered.ready) == (503, None)

    def test_a_ready_wait_that_fails_for_another_reason_propagates(self):
        page = FakePage(ready=TargetClosedError("Target page has been closed"))

        with pytest.raises(TargetClosedError):
            render_page(
                BrowserSession(context=None, page=page),
                "http://127.0.0.1:8000/",
                ready_selector="#table",
            )

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (
                "http://127.0.0.1:8000/app/#/dashboard",
                "http://127.0.0.1:8000/app/#/alarms",
            ),
            (
                "http://127.0.0.1:8000/app/#/alarms",
                "http://127.0.0.1:8000/app/#/alarms",
            ),
            ("http://127.0.0.1:8000/app/", "http://127.0.0.1:8000/app/#/alarms"),
            # spellings Chromium treats as the same document (PR #17 review)
            (
                "https://grafana.example.com/#/dashboard",
                "https://grafana.example.com#/alarms",
            ),
            (
                "https://grafana.example.com/#/dashboard",
                "https://GRAFANA.example.com/#/alarms",
            ),
            (
                "https://grafana.example.com/#/dashboard",
                "https://grafana.example.com:443/#/alarms",
            ),
        ],
    )
    def test_a_url_with_a_fragment_is_always_loaded_fresh(self, current, target):
        page = FakePage()
        page.url = current

        rendered = render_page(BrowserSession(context=None, page=page), target)

        assert [url for url, _ in page.visits] == ["about:blank", target]
        assert (rendered.url, rendered.status) == (target, 200)

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            ("http://127.0.0.1:8000/app/#/alarms", "http://127.0.0.1:8000/app/"),
            ("http://127.0.0.1:8000/a", "http://127.0.0.1:8000/a"),
            ("about:blank", "http://127.0.0.1:8000/b"),
        ],
    )
    def test_a_url_without_a_fragment_goes_straight_there(self, current, target):
        page = FakePage()
        page.url = current

        render_page(BrowserSession(context=None, page=page), target)

        assert [url for url, _ in page.visits] == [target]

    def test_every_wait_shares_one_deadline_for_the_read(self):
        page = FakePage()

        render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/app/#/alarms",
            ready_selector="main",
            timeout_seconds=15,
        )

        blank, navigation, ready = page.timeouts
        assert 0 < ready <= navigation <= blank <= 15_000

    def test_without_a_deadline_playwright_defaults_apply(self):
        page = FakePage()

        render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/",
            ready_selector="main",
        )

        assert page.timeouts == [None, None]

    def test_an_exhausted_deadline_still_gives_playwright_a_positive_timeout(self):
        page = FakePage()

        render_page(
            BrowserSession(context=None, page=page),
            "http://127.0.0.1:8000/",
            timeout_seconds=0,
        )

        assert page.timeouts == [1.0]

    def test_an_unparsable_ready_selector_is_a_configuration_error(self):
        page = FakePage(
            ready=PlaywrightError(
                'Page.wait_for_selector: Unexpected token "#" while parsing css '
                'selector "###". Did you mean to CSS.escape it?'
            )
        )

        with pytest.raises(ValueError, match="invalid ready selector '###'"):
            render_page(
                BrowserSession(context=None, page=page),
                "http://127.0.0.1:8000/",
                ready_selector="###",
            )


class TestPlaywrightPageSource:
    def test_every_render_is_one_job_on_the_worker(self):
        page = FakePage(title="T")

        @contextmanager
        def launcher():
            yield BrowserSession(context=None, page=page)

        with BrowserWorker(launcher, call_timeout=5) as worker:
            source = PlaywrightPageSource(
                worker, wait_until="commit", timeout_seconds=15
            )
            rendered = source.render("http://127.0.0.1:8000/", ready_selector="main")

            assert source.worker is worker
            assert worker.launches == 1
        assert (rendered.title, rendered.ready) == ("T", True)
        assert page.visits == [("http://127.0.0.1:8000/", "commit")]
        assert page.waited_for == ["main"]

    def test_the_built_worker_launches_nothing_until_called(self):
        worker = build_browser_worker(_settings(), NAVIGATION)

        assert not worker.running
        assert worker.launches == 0
        worker.close()


# -- login ---------------------------------------------------------------------


class TestLogin:
    def test_a_login_needs_a_persistent_profile(self):
        settings = _settings(allowed_origins="https://app.example.com")

        with pytest.raises(LoginSetupError, match="BROWSER_PROFILE_DIR"):
            check_login_setup(settings, "https://app.example.com/login")

    def test_the_start_url_must_be_allowed(self, tmp_path):
        settings = _settings(
            allowed_origins="https://app.example.com", profile_dir=str(tmp_path)
        )

        with pytest.raises(LoginSetupError, match="not on BROWSER_ALLOWED_ORIGINS"):
            check_login_setup(settings, "https://elsewhere.net/")

    def test_a_valid_setup_returns_the_policy(self, tmp_path):
        settings = _settings(
            allowed_origins="https://app.example.com", profile_dir=str(tmp_path)
        )

        policy = check_login_setup(settings, "https://app.example.com/login")

        assert policy.allows("https://app.example.com/")

    def test_waiting_types_nothing_and_reports_the_marker(self):
        class LoginPage(FakePage):
            def __init__(self, appears):
                super().__init__()
                self.appears = appears
                self.typed = False

            def wait_for_selector(self, selector, state, timeout):
                if not self.appears:
                    raise PlaywrightError("Timeout")

            def query_selector(self, selector):
                return None

            def fill(self, *args):  # pragma: no cover - must never be called
                self.typed = True

        signed_in = LoginPage(appears=True)
        timed_out = LoginPage(appears=False)

        assert wait_for_manual_login(
            signed_in, url="https://a/", ready_selector="nav", timeout_seconds=1
        )
        assert not wait_for_manual_login(
            timed_out, url="https://a/", ready_selector="nav", timeout_seconds=1
        )
        assert not signed_in.typed and not timed_out.typed


class TestLoginCommand:
    def test_a_missing_profile_exits_before_any_browser(self, monkeypatch, capsys):
        from agent_starter_demo.interface.cli import browser_login

        monkeypatch.setenv("BROWSER_ALLOWED_ORIGINS", "https://app.example.com")
        monkeypatch.delenv("BROWSER_PROFILE_DIR", raising=False)
        monkeypatch.chdir(Path(__file__).parent)

        with patch(
            "agent_starter_demo.infrastructure.browser.playwright_driver.open_browser"
        ) as opened:
            code = browser_login.main(
                ["--url", "https://app.example.com/", "--ready", "nav"]
            )

        assert code == 2
        assert "BROWSER_PROFILE_DIR" in capsys.readouterr().err
        opened.assert_not_called()

    @pytest.mark.parametrize(("appears", "code"), [(True, 0), (False, 1)])
    def test_the_command_opens_a_visible_unguarded_browser(
        self, monkeypatch, tmp_path, appears, code
    ):
        from agent_starter_demo.interface.cli import browser_login

        monkeypatch.setenv("BROWSER_ALLOWED_ORIGINS", "https://app.example.com")
        monkeypatch.setenv("BROWSER_PROFILE_DIR", str(tmp_path / "profile"))
        calls = []

        @contextmanager
        def fake_open(settings, policy, *, guard, headless):
            calls.append((guard, headless))
            yield BrowserSession(context=None, page=None)

        with (
            patch(
                "agent_starter_demo.infrastructure.browser.playwright_driver.open_browser",
                fake_open,
            ),
            patch.object(browser_login, "wait_for_manual_login", return_value=appears),
        ):
            assert (
                browser_login.main(
                    ["--url", "https://app.example.com/", "--ready", "nav"]
                )
                == code
            )

        assert calls == [(False, False)]


def test_envelopes_serialise(tmp_path):
    envelope = browser_failure(BrowserClosed("gone"), attempted="u")

    assert json.loads(envelope.model_dump_json())["error_category"] == "transient"
