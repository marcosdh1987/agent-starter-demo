"""Which requests a page the agent opened may send, not only where it may go.

:class:`~agent_starter_demo.domain.browser.access.OriginPolicy` decides where the
*browser goes*. A page is a program, though: once an allowed page is loaded,
its scripts can ``fetch`` with any method, to any origin, from the page or
from a worker, send beacons and open WebSockets. A read-only *tool* does not
make a read-only *browser*.

Two modes, one decision function:

- ``navigation`` (the default) judges navigation requests only: the page the
  agent opens, and any page a script, meta refresh or iframe tries to load.
  Everything else a page sends goes out unjudged. Not quite as a person's
  browser would send it, either: once any route is installed, Playwright
  answers CORS preflights itself, so a cross-origin ``PUT`` or JSON ``POST``
  that the target's CORS policy would refuse is sent anyway (measured with
  Playwright 1.65). Right for public pages that load assets from CDNs.
- ``strict`` judges **every** request the browser routes. A request leaves
  only if its origin is on the allowlist **and** its method is ``GET`` or
  ``HEAD``, unless an explicit :class:`RequestRule` allows that exact method,
  origin and path, for instance a dashboard that reads through
  ``POST /api/ds/query``. The Playwright adapter also refuses WebSockets that
  pages and frames open, and removes ``SharedWorker``, whose requests routing
  never sees.

What no mode covers, measured and documented in
``docs/browser-automation.md``: a ``GET`` on an allowed origin can still have
side effects on a badly designed site; an HTTP redirect hop is sent before
anything can judge it; a WebSocket opened by a dedicated worker is not
refused; and transports Playwright cannot route (WebRTC, DNS prefetch) are out
of reach. For a signed-in agent that must not change anything, the account and
the network egress are the boundaries; this policy is defence in depth.

Pure: stdlib only, no network.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from agent_starter_demo.domain.browser.access import (
    InvalidOriginError,
    OriginPolicy,
    origin_of,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

NetworkMode = Literal["navigation", "strict"]

SAFE_METHODS = frozenset({"GET", "HEAD"})
"""Methods ``strict`` mode lets through without a rule. HTTP defines them as
safe; whether a given site honours that is the site's business, which is why
the account matters more than this list."""


@dataclass(frozen=True, slots=True)
class RequestVerdict:
    """Whether one request may leave the browser, and why not when it may not.

    ``blocked_by`` names the rule that refused it: ``"origin_policy"`` when
    the origin is not on the allowlist, ``"network_policy"`` when strict mode
    refused the method.
    """

    allowed: bool
    reason: str = ""
    blocked_by: str = ""


def _path_of(url: str) -> str:
    """The URL's path; only called once ``origin_of`` has parsed the URL."""
    return urlsplit(url).path or "/"


@dataclass(frozen=True, slots=True)
class RequestRule:
    """One explicit exception: this method, to this origin and exact path.

    The query string is ignored, so ``POST https://grafana.example.com/api/ds/query``
    matches ``POST https://grafana.example.com/api/ds/query?ds_type=prometheus``.
    The path must match exactly: ``/api/ds/query`` does not match
    ``/api/ds/query/delete``.
    """

    method: str
    origin: str
    path: str

    @classmethod
    def parse(cls, entry: str) -> RequestRule:
        """Parse ``"METHOD scheme://host[:port]/path"``.

        Raises:
            InvalidOriginError: if the entry is not one method and one absolute
                http(s) URL without credentials, query or fragment.
        """
        parts = entry.split()
        if len(parts) != 2:
            raise InvalidOriginError(
                f"{entry!r} is not a request rule: use 'METHOD URL', e.g. "
                "'POST https://grafana.example.com/api/ds/query'"
            )
        method, url = parts[0].upper(), parts[1]
        origin = origin_of(url)
        if not method.isalpha() or origin is None:
            raise InvalidOriginError(
                f"{entry!r} is not a request rule: the method must be a word and "
                "the URL an absolute http(s) URL without credentials"
            )
        split = urlsplit(url)
        if split.query or split.fragment:
            raise InvalidOriginError(
                f"{entry!r} carries a query or fragment; a rule names a path only"
            )
        return cls(method=method, origin=origin, path=split.path or "/")

    def matches(self, method: str, url: str) -> bool:
        """True when ``method`` and ``url`` are exactly what this rule allows."""
        return (
            method.upper() == self.method
            and origin_of(url) == self.origin
            and _path_of(url) == self.path
        )

    def __str__(self) -> str:
        return f"{self.method} {self.origin}{self.path}"


@dataclass(frozen=True, slots=True)
class NetworkPolicy:
    """What a page may send, on top of where the browser may go.

    Raises:
        ValueError: if rules are given outside ``strict`` mode, where they
            would allow nothing that is not already allowed and suggest a
            confinement that is not there; or if a rule names an origin that
            is not on the allowlist.
    """

    origins: OriginPolicy
    mode: NetworkMode = "navigation"
    allowed_requests: tuple[RequestRule, ...] = ()

    def __post_init__(self) -> None:
        if self.allowed_requests and self.mode != "strict":
            raise ValueError(
                "BROWSER_ALLOWED_REQUESTS only applies with "
                "BROWSER_NETWORK_POLICY=strict; in navigation mode a page's "
                "requests are not judged at all."
            )
        outside = [
            str(rule)
            for rule in self.allowed_requests
            if rule.origin not in self.origins.allowed_origins
        ]
        if outside:
            raise ValueError(
                f"Request rules name origins not on BROWSER_ALLOWED_ORIGINS: "
                f"{', '.join(outside)}"
            )

    @classmethod
    def from_entries(
        cls,
        origins: OriginPolicy,
        *,
        mode: NetworkMode = "navigation",
        rules: Iterable[str] = (),
    ) -> NetworkPolicy:
        """Build a policy from configured strings, failing loudly on a typo."""
        return cls(
            origins=origins,
            mode=mode,
            allowed_requests=tuple(
                RequestRule.parse(rule) for rule in rules if rule.strip()
            ),
        )

    @property
    def strict(self) -> bool:
        """True when every request is judged, not only navigations."""
        return self.mode == "strict"

    def check(self, *, method: str, url: str, navigation: bool) -> RequestVerdict:
        """Decide whether one request may leave the browser."""
        if not navigation and not self.strict:
            return RequestVerdict(allowed=True)
        where = self.origins.check(url)
        if not where.allowed:
            return RequestVerdict(
                allowed=False, reason=where.reason, blocked_by="origin_policy"
            )
        if not self.strict or method.upper() in SAFE_METHODS:
            return RequestVerdict(allowed=True)
        if any(rule.matches(method, url) for rule in self.allowed_requests):
            return RequestVerdict(allowed=True)
        return RequestVerdict(
            allowed=False,
            reason=(
                f"{method.upper()} is not a safe method and no request rule "
                "allows it (strict network policy)"
            ),
            blocked_by="network_policy",
        )


__all__ = [
    "SAFE_METHODS",
    "NetworkMode",
    "NetworkPolicy",
    "RequestRule",
    "RequestVerdict",
]
