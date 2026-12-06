"""Observe web pages through a browser, with the origin policy enforced in code.

The model proposes a URL. This service decides whether the browser goes there,
asks a :class:`PageSource` to render it, checks where the browser actually
ended up, and returns plain data. The model never holds a page, a locator or a
browser; it holds a :class:`~langchain_agent.domain.browser.observation.PageObservation`.

The policy is checked twice:

1. **Before navigation**, on the URL the model asked for. A refused URL never
   reaches the browser.
2. **After navigation**, on the URL the browser landed on. A redirect from an
   allowed origin to another one fails closed: the content is discarded and
   the caller gets :class:`NavigationRefused`.

A page that loaded is not yet an observation. An HTTP error status (a 503, a
404, a 401 from an expired session) raises :class:`PageStatusError`, and a page
that never showed its *ready selector* raises :class:`PageNotReady`: a login
form or a "Loading..." placeholder must never become an observation with a
digest, or a watcher comparing digests reports an event that did not happen.

The Playwright adapter adds a third check inside the browser, aborting a
navigation request to a refused origin before it is sent. This service does
not rely on it: the post-navigation check holds for any :class:`PageSource`.

Why the port is declared here and not in ``application/ports.py``
-------------------------------------------------------------------
Every other port lives in ``ports.py``. This one does not because the browser
capability is removed from a new project unless it asks for it
(``make init ... WITH=browser``), and a port left behind in ``ports.py`` with
no implementation is the speculative generality ``.github/architecture.md``
forbids. Declared beside its only consumer, it leaves with it.

Deterministic callers (a periodic observer, a test, a CLI command) call
:meth:`BrowserObservationService.observe` directly. No model is involved, so
observation keeps working when the model provider does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from langchain_agent.domain.browser.access import origin_of, parse_origin
from langchain_agent.domain.browser.extraction import build_observation

if TYPE_CHECKING:
    from collections.abc import Mapping

    from langchain_agent.domain.browser.access import OriginPolicy
    from langchain_agent.domain.browser.observation import PageObservation


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """What a browser hands back: where it ended, the title and the HTML.

    ``status`` is the HTTP status of the document the navigation loaded, or
    ``None`` when the browser reported none. ``ready`` is ``None`` when no
    ready selector was asked for, otherwise whether it appeared in time.
    """

    url: str
    title: str
    html: str
    status: int | None = None
    ready: bool | None = None


class PageSource(Protocol):
    """Renders a URL in a browser and returns the result as plain data.

    Implementations must return no browser objects and must be safe to call
    from any thread: the Playwright adapter does this by running every call on
    the one thread that owns the browser.
    """

    def render(self, url: str, *, ready_selector: str | None = None) -> RenderedPage:
        """Navigate to ``url``, wait for it to render, and read it.

        With ``ready_selector``, also wait (within the operation timeout) for
        an element matching it, and report in ``ready`` whether one appeared.
        """
        ...


class NavigationRefused(Exception):
    """A policy refused a URL, before or after navigation.

    ``blocked_by`` is ``"origin_policy"`` for an origin off the allowlist, the
    usual case, or ``"network_policy"`` when strict mode refused the request
    method of a navigation (a form ``POST``) to an allowed origin.
    """

    def __init__(
        self, url: str, reason: str, *, blocked_by: str = "origin_policy"
    ) -> None:
        super().__init__(f"Navigation to {url} refused: {reason}")
        self.url = url
        self.reason = reason
        self.blocked_by = blocked_by


class PageStatusError(Exception):
    """The page loaded with an HTTP error status (400 or above)."""

    def __init__(self, url: str, status: int) -> None:
        super().__init__(f"{url} answered HTTP {status}")
        self.url = url
        self.status = status


class PageNotReady(Exception):
    """The page loaded but never showed the element that marks it as ready.

    Either it is still rendering, or it is not the page expected: a sign-in
    form after the session expired is the common case.
    """

    def __init__(self, url: str, selector: str) -> None:
        super().__init__(
            f"{url} never showed its ready selector {selector!r}: still "
            "loading, or not the page expected (for example a sign-in page)"
        )
        self.url = url
        self.selector = selector


class BrowserObservationService:
    """Read-only page observation behind an exact-origin allowlist.

    Parameters
    ----------
    source:
        The :class:`PageSource` that drives the browser.
    policy:
        Where the browser may go. An empty policy refuses every URL, so the
        constructor rejects one: a service that can do nothing is a
        configuration mistake to report at startup, not at the first call.
    max_chars, max_links:
        Caps on what one observation may put into the model's context.
    ready_selectors:
        Per-origin CSS selectors that mark a page of that origin as rendered,
        e.g. ``{"https://grafana.example.com": "[data-testid=panel]"}``. A
        page that never shows its selector is :class:`PageNotReady`, not an
        observation. Each key must be an allowed origin.
    """

    def __init__(
        self,
        source: PageSource,
        policy: OriginPolicy,
        *,
        max_chars: int = 20_000,
        max_links: int = 50,
        ready_selectors: Mapping[str, str] | None = None,
    ) -> None:
        if policy.is_empty:
            raise ValueError(
                "The browser origin allowlist is empty, so every URL would be "
                "refused. Set BROWSER_ALLOWED_ORIGINS, e.g. https://example.com"
            )
        if max_chars <= 0 or max_links <= 0:
            raise ValueError("max_chars and max_links must both be positive")
        self._source = source
        self._policy = policy
        self._max_chars = max_chars
        self._max_links = max_links
        self._ready_selectors = _ready_selectors_by_origin(policy, ready_selectors)

    @property
    def policy(self) -> OriginPolicy:
        """The allowlist this service enforces."""
        return self._policy

    def observe(
        self, url: str, *, ready_selector: str | None = None
    ) -> PageObservation:
        """Render ``url`` and return what is on it.

        ``ready_selector`` overrides the origin's configured one for this
        call: a deterministic watcher that knows which element marks each
        page as loaded passes it here.

        Raises:
            NavigationRefused: if ``url``, or the URL the browser was
                redirected to, is outside the allowlist.
            PageStatusError: if the page answered with an HTTP error status.
            PageNotReady: if the ready selector never appeared.

        Anything the :class:`PageSource` raises (a timeout, a crashed browser)
        propagates unchanged; the tool layer turns it into a categorised
        envelope.
        """
        requested = url.strip()
        before = self._policy.check(requested)
        if not before.allowed:
            raise NavigationRefused(requested, before.reason)

        selector = (ready_selector or "").strip() or self._ready_selectors.get(
            origin_of(requested) or ""
        )
        page = self._source.render(requested, ready_selector=selector)

        after = self._policy.check(page.url)
        if not after.allowed:
            raise NavigationRefused(
                page.url, f"redirected from {requested}: {after.reason}"
            )
        if page.status is not None and page.status >= 400:
            raise PageStatusError(page.url, page.status)
        if selector and page.ready is not True:
            raise PageNotReady(page.url, selector)
        return build_observation(
            requested_url=requested,
            final_url=page.url,
            title=page.title,
            html=page.html,
            max_chars=self._max_chars,
            max_links=self._max_links,
            allows=self._policy.allows,
        )


def _ready_selectors_by_origin(
    policy: OriginPolicy, configured: Mapping[str, str] | None
) -> dict[str, str]:
    """Normalise the keys to origins, and refuse one the policy does not allow.

    A selector for an origin the agent cannot open is a typo in one of the two
    settings, and failing at startup says so.
    """
    selectors: dict[str, str] = {}
    for key, selector in (configured or {}).items():
        origin = parse_origin(key)
        if origin not in policy.allowed_origins:
            raise ValueError(
                f"BROWSER_READY_SELECTORS names {origin}, which is not on "
                "BROWSER_ALLOWED_ORIGINS"
            )
        if not selector.strip():
            raise ValueError(
                f"BROWSER_READY_SELECTORS has an empty selector for {origin}"
            )
        selectors[origin] = selector.strip()
    return selectors


__all__ = [
    "BrowserObservationService",
    "NavigationRefused",
    "PageNotReady",
    "PageSource",
    "PageStatusError",
    "RenderedPage",
]
