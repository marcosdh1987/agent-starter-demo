"""``BROWSER_*`` settings for the opt-in browser capability.

These live with the feature rather than in ``config.py`` on purpose. The
browser capability is opt-in and can be deleted as a unit; a project that
removes this package would otherwise keep settings in the shared kernel that
describe a capability it does not have. ``AgentConfig`` ignores unknown keys,
so both classes read the same ``.env`` without seeing each other.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WaitUntil = Literal["commit", "domcontentloaded", "load", "networkidle"]
NetworkPolicyMode = Literal["navigation", "strict"]


class BrowserSettings(BaseSettings):
    """How the browser is launched, where it may go and how long it may take.

    The three timeouts nest, and the order matters:

    2 * ``operation_timeout_seconds`` < ``call_timeout_seconds`` < ``MAX_WALL_CLOCK_SECONDS``

    The operation timeout is what actually stops a slow page: it is one budget
    per read, shared by the navigation, the ready-selector wait and any
    settling after a client-side redirect, and Playwright enforces it inside
    the browser thread. The call timeout only stops the *caller* from waiting;
    the browser thread cannot be interrupted mid-call, so a call timeout that
    the browser can still be working past would report a failure while the
    browser kept working. Twice the operation timeout leaves room for reading
    the DOM and for the worker's own overhead. The agent's wall-clock valve
    bounds the whole run above both.
    """

    model_config = SettingsConfigDict(
        env_prefix="BROWSER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    allowed_origins: str = Field(
        default="",
        description=(
            "Comma-separated exact origins the browser may load, e.g. "
            "'https://example.com,http://127.0.0.1:8000'. Empty refuses all."
        ),
    )
    profile_dir: str = Field(
        default="",
        description=(
            "Directory for a persistent browser profile (cookies, local "
            "storage). Empty means a fresh, throwaway session per process. "
            "Must be outside any Git worktree."
        ),
    )
    headless: bool = Field(default=True, description="Run Chromium without a window.")
    locale: str = Field(default="en-US", description="Browser locale.")
    wait_until: WaitUntil = Field(
        default="load",
        description="Navigation event that counts as 'rendered'.",
    )
    network_policy: NetworkPolicyMode = Field(
        default="navigation",
        description=(
            "'navigation' judges only where the browser goes. 'strict' judges "
            "every request Playwright routes: allowed origins only, GET and "
            "HEAD only unless BROWSER_ALLOWED_REQUESTS names it; it also "
            "refuses WebSockets from pages and removes SharedWorker. Workers' "
            "WebSockets and WebRTC are not covered: see docs/browser-automation.md."
        ),
    )
    allowed_requests: str = Field(
        default="",
        description=(
            "Strict mode only. Comma-separated exceptions as 'METHOD URL', "
            "exact path, query ignored, e.g. "
            "'POST https://grafana.example.com/api/ds/query'."
        ),
    )
    ready_selectors: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "JSON object from origin to the CSS selector that marks a page of "
            'that origin as rendered, e.g. {"https://app.example.com": '
            '"#alarm-table"}. A page that never shows it is not observed.'
        ),
    )
    operation_timeout_seconds: float = Field(default=15.0, gt=0)
    call_timeout_seconds: float = Field(default=45.0, gt=0)
    max_chars: int = Field(default=20_000, gt=0)
    max_links: int = Field(default=50, gt=0)

    @model_validator(mode="after")
    def _timeouts_nest(self) -> BrowserSettings:
        if self.call_timeout_seconds <= 2 * self.operation_timeout_seconds:
            raise ValueError(
                "BROWSER_CALL_TIMEOUT_SECONDS must be greater than twice "
                "BROWSER_OPERATION_TIMEOUT_SECONDS: the browser thread cannot "
                "be interrupted, so a call timeout without headroom over one "
                "read's budget reports a failure while the browser is still "
                "working."
            )
        return self

    def origin_entries(self) -> tuple[str, ...]:
        """The allowlist entries, split on commas or whitespace."""
        return tuple(part for part in re.split(r"[,\s]+", self.allowed_origins) if part)

    def request_rules(self) -> tuple[str, ...]:
        """The strict-mode exceptions, split on commas; each is 'METHOD URL'."""
        return tuple(
            part.strip() for part in self.allowed_requests.split(",") if part.strip()
        )


__all__ = ["BrowserSettings", "NetworkPolicyMode", "WaitUntil"]
