"""The observation use case: the origin policy holds before and after navigation,
and only a page that loaded properly becomes an observation."""

from __future__ import annotations

import pytest

from agent_starter_demo.application.browser_service import (
    BrowserObservationService,
    NavigationRefused,
    PageNotReady,
    PageStatusError,
    RenderedPage,
)
from agent_starter_demo.domain.browser.access import OriginPolicy

POLICY = OriginPolicy.from_entries(["https://example.com"])


class FakeSource:
    """A PageSource that serves canned pages and records what it was asked."""

    def __init__(self, pages: dict[str, RenderedPage]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    def render(self, url: str, *, ready_selector: str | None = None) -> RenderedPage:
        self.calls.append(url)
        return self.pages[url]


def _page(url: str, html: str = "<p>hi</p>", title: str = "T") -> RenderedPage:
    return RenderedPage(url=url, title=title, html=html)


def test_an_allowed_page_is_observed():
    source = FakeSource(
        {
            "https://example.com/": _page(
                "https://example.com/",
                '<p>status: ok</p><a href="/next">next</a><a href="https://x.net">x</a>',
            )
        }
    )

    observation = BrowserObservationService(source, POLICY).observe(
        " https://example.com/ "
    )

    assert source.calls == ["https://example.com/"]
    assert observation.text.startswith("status: ok")
    assert [(link.url, link.allowed) for link in observation.links] == [
        ("https://example.com/next", True),
        ("https://x.net", False),
    ]


def test_a_refused_url_never_reaches_the_browser():
    source = FakeSource({})

    with pytest.raises(NavigationRefused, match="not on the browser allowlist"):
        BrowserObservationService(source, POLICY).observe("https://attacker.net/")

    assert source.calls == []


def test_a_redirect_off_the_allowlist_fails_closed():
    source = FakeSource(
        {"https://example.com/go": _page("https://attacker.net/landing", "<p>x</p>")}
    )

    with pytest.raises(NavigationRefused) as caught:
        BrowserObservationService(source, POLICY).observe("https://example.com/go")

    assert caught.value.url == "https://attacker.net/landing"
    assert "redirected from https://example.com/go" in caught.value.reason


def test_a_redirect_within_the_allowlist_is_followed():
    source = FakeSource(
        {"https://example.com/old": _page("https://example.com/new", "<p>moved</p>")}
    )

    observation = BrowserObservationService(source, POLICY).observe(
        "https://example.com/old"
    )

    assert observation.redirected
    assert observation.url == "https://example.com/new"


def test_caps_reach_the_observation():
    source = FakeSource(
        {"https://example.com/": _page("https://example.com/", "<p>" + "a" * 99)}
    )

    observation = BrowserObservationService(
        source, POLICY, max_chars=10, max_links=1
    ).observe("https://example.com/")

    assert observation.truncated
    assert len(observation.text) == 10


def test_an_empty_allowlist_is_a_startup_error():
    with pytest.raises(ValueError, match="BROWSER_ALLOWED_ORIGINS"):
        BrowserObservationService(FakeSource({}), OriginPolicy.from_entries([]))


def test_caps_must_be_positive():
    with pytest.raises(ValueError, match="positive"):
        BrowserObservationService(FakeSource({}), POLICY, max_chars=0)


def test_the_policy_is_exposed_for_callers_that_need_it():
    service = BrowserObservationService(FakeSource({}), POLICY)

    assert service.policy is POLICY


def test_source_failures_propagate_unchanged():
    class Broken:
        def render(
            self, url: str, *, ready_selector: str | None = None
        ) -> RenderedPage:
            raise TimeoutError("slow")

    with pytest.raises(TimeoutError, match="slow"):
        BrowserObservationService(Broken(), POLICY).observe("https://example.com/")


# -- a page that loaded is not yet an observation ------------------------------


class ReadySource(FakeSource):
    """Records the ready selector each render was asked to wait for."""

    def __init__(self, page: RenderedPage) -> None:
        super().__init__({})
        self.page = page
        self.selectors: list[str | None] = []

    def render(self, url: str, *, ready_selector: str | None = None) -> RenderedPage:
        self.calls.append(url)
        self.selectors.append(ready_selector)
        return self.page


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_an_http_error_status_is_a_failure_not_an_observation(status):
    source = ReadySource(
        RenderedPage(
            url="https://example.com/", title="Down", html="<p>error</p>", status=status
        )
    )

    with pytest.raises(PageStatusError) as caught:
        BrowserObservationService(source, POLICY).observe("https://example.com/")

    assert (caught.value.url, caught.value.status) == ("https://example.com/", status)


@pytest.mark.parametrize("status", [200, 204, 304, None])
def test_a_success_or_unknown_status_is_observed(status):
    source = ReadySource(
        RenderedPage(
            url="https://example.com/", title="Up", html="<p>ok</p>", status=status
        )
    )

    observation = BrowserObservationService(source, POLICY).observe(
        "https://example.com/"
    )

    assert observation.text == "ok"


def test_a_redirect_off_the_allowlist_is_a_refusal_even_with_an_error_status():
    source = ReadySource(
        RenderedPage(url="https://attacker.net/", title="", html="", status=503)
    )

    with pytest.raises(NavigationRefused):
        BrowserObservationService(source, POLICY).observe("https://example.com/")


def test_the_configured_ready_selector_of_the_origin_is_asked_for():
    source = ReadySource(
        RenderedPage(
            url="https://example.com/a", title="A", html="<p>a</p>", ready=True
        )
    )
    service = BrowserObservationService(
        source, POLICY, ready_selectors={"HTTPS://Example.com:443": " #table "}
    )

    service.observe("https://example.com/a")

    assert source.selectors == ["#table"]


def test_a_ready_selector_passed_to_observe_overrides_the_configured_one():
    source = ReadySource(
        RenderedPage(
            url="https://example.com/a", title="A", html="<p>a</p>", ready=True
        )
    )
    service = BrowserObservationService(
        source, POLICY, ready_selectors={"https://example.com": "#table"}
    )

    service.observe("https://example.com/a", ready_selector="#alarms")

    assert source.selectors == ["#alarms"]


def test_a_blank_ready_selector_passed_to_observe_falls_back_to_the_configured_one():
    source = ReadySource(
        RenderedPage(
            url="https://example.com/a", title="A", html="<p>a</p>", ready=True
        )
    )
    service = BrowserObservationService(
        source, POLICY, ready_selectors={"https://example.com": "#table"}
    )

    service.observe("https://example.com/a", ready_selector="  ")

    assert source.selectors == ["#table"]


def test_without_a_ready_selector_none_is_asked_for():
    source = ReadySource(
        RenderedPage(url="https://example.com/", title="", html="<p>x</p>")
    )

    BrowserObservationService(source, POLICY).observe("https://example.com/")

    assert source.selectors == [None]


@pytest.mark.parametrize("ready", [False, None])
def test_a_page_that_never_showed_its_ready_selector_is_not_observed(ready):
    """A same-origin redirect to a sign-in page loads fine and is still wrong."""
    source = ReadySource(
        RenderedPage(
            url="https://example.com/login",
            title="Sign in",
            html="<form>password</form>",
            status=200,
            ready=ready,
        )
    )

    with pytest.raises(PageNotReady) as caught:
        BrowserObservationService(source, POLICY).observe(
            "https://example.com/dashboard", ready_selector="#alarm-table"
        )

    assert caught.value.url == "https://example.com/login"
    assert caught.value.selector == "#alarm-table"


def test_a_ready_selector_for_an_origin_the_agent_cannot_open_is_a_startup_error():
    with pytest.raises(ValueError, match="not on BROWSER_ALLOWED_ORIGINS"):
        BrowserObservationService(
            FakeSource({}), POLICY, ready_selectors={"https://other.net": "main"}
        )


def test_an_empty_ready_selector_is_a_startup_error():
    with pytest.raises(ValueError, match="empty selector"):
        BrowserObservationService(
            FakeSource({}), POLICY, ready_selectors={"https://example.com": " "}
        )
