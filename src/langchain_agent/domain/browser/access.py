"""Which origins a browser-backed agent may navigate to.

The model proposes a URL; this module decides whether the browser goes there.
The decision is an exact-origin allowlist, checked twice by the callers: once
before navigation, and again on the URL the browser actually landed on, so a
redirect to somewhere else fails closed.

Three properties are deliberate, and each one closes a hole found in practice
or in review:

- **Exact origins, no suffix matching.** ``https://example.com`` allows that
  origin only. ``https://example.com.attacker.net`` and
  ``https://attacker.net/https://example.com`` are different origins, and a
  check on substrings or suffixes would let both through.
- **No userinfo.** ``https://example.com@attacker.net`` points at
  ``attacker.net``. A URL carrying a user or password is refused outright.
- **An empty policy refuses everything.** There is no "unset means allow all";
  an agent that was never told where it may go goes nowhere.

Pure: stdlib only, no network, no DNS resolution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterable

_DEFAULT_PORTS = {"http": 80, "https": 443}
_SCHEMES = frozenset(_DEFAULT_PORTS)


class InvalidOriginError(ValueError):
    """An allowlist entry is not a bare ``scheme://host[:port]`` origin."""


@dataclass(frozen=True, slots=True)
class NavigationVerdict:
    """Whether a URL may be visited, and why not when it may not."""

    allowed: bool
    url: str
    reason: str = ""


def origin_of(url: str) -> str | None:
    """Return the normalised origin of ``url``, or ``None`` if it has none.

    Normalisation lowercases the scheme and host and drops a default port, so
    ``HTTPS://Example.COM:443/x`` and ``https://example.com/y`` share the
    origin ``https://example.com``. Anything that is not an absolute http(s)
    URL with a host, or that carries userinfo, has no usable origin.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _SCHEMES or not host:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if ":" in host:
        # `hostname` drops an IPv6 literal's brackets. Put them back, or
        # http://[::1]:8000 and http://[::1:8000] would both read as
        # http://::1:8000: two addresses, one origin.
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def parse_origin(entry: str) -> str:
    """Validate one configured origin and return it normalised.

    Raises:
        InvalidOriginError: if ``entry`` is not a bare ``scheme://host[:port]``.
    """
    raw = entry.strip()
    origin = origin_of(raw)
    if origin is None:
        raise InvalidOriginError(
            f"{entry!r} is not an origin: use scheme://host[:port], "
            "e.g. https://example.com or http://127.0.0.1:8000"
        )
    parts = urlsplit(raw)
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise InvalidOriginError(
            f"{entry!r} carries a path, query or fragment; an allowlist entry "
            "is an origin only, e.g. https://example.com"
        )
    return origin


@dataclass(frozen=True, slots=True)
class OriginPolicy:
    """An exact-origin allowlist for browser navigation."""

    allowed_origins: frozenset[str]

    @classmethod
    def from_entries(cls, entries: Iterable[str]) -> OriginPolicy:
        """Build a policy from configured strings, rejecting anything vague.

        Raises:
            InvalidOriginError: if an entry is not a bare origin. A typo in an
                allowlist must fail at startup, not widen or silently narrow
                what the agent can reach.
        """
        return cls(frozenset(parse_origin(entry) for entry in entries if entry.strip()))

    @property
    def is_empty(self) -> bool:
        """True when no origin is allowed, so every navigation is refused."""
        return not self.allowed_origins

    def allows(self, url: str) -> bool:
        """True when ``url`` belongs to an allowed origin."""
        return self.check(url).allowed

    def check(self, url: str) -> NavigationVerdict:
        """Decide whether the browser may load ``url``."""
        origin = origin_of(url)
        if origin is None:
            return NavigationVerdict(
                allowed=False,
                url=url,
                reason="not an absolute http(s) URL without credentials",
            )
        if origin not in self.allowed_origins:
            return NavigationVerdict(
                allowed=False,
                url=url,
                reason=f"origin {origin} is not on the browser allowlist",
            )
        return NavigationVerdict(allowed=True, url=url)


__all__ = [
    "InvalidOriginError",
    "NavigationVerdict",
    "OriginPolicy",
    "origin_of",
    "parse_origin",
]
