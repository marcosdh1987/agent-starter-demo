"""Sign into a persistent browser profile by hand, once.

``make browser-login URL=... READY='css selector'`` (the command lives in
``interface/cli/browser_login.py``) opens a visible Chromium on the agent's own
profile and waits while a person signs in. It only *watches*:
it never types an email, a password or a one-time code, never touches a
CAPTCHA, and never reads another browser's profile. When the selector that only
appears for a signed-in user shows up, the session is saved in the profile and
the window closes.

Proven in a production browser agent built from this template, where it is the
reason the agent holds zero credentials: there is nothing to store, rotate or
leak.

The request guard is off for this one flow, because a person is driving and
the sign-in may pass through an identity provider on another origin. The start
URL must still be on ``BROWSER_ALLOWED_ORIGINS``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.browser.access import OriginPolicy
from agent_starter_demo.infrastructure.browser.profile import resolve_profile_dir

if TYPE_CHECKING:
    from agent_starter_demo.infrastructure.browser.settings import BrowserSettings


class LoginSetupError(ValueError):
    """The login cannot start: no profile, or a start URL off the allowlist."""


def check_login_setup(settings: BrowserSettings, url: str) -> OriginPolicy:
    """Validate everything a manual login needs before a browser opens.

    Raises:
        LoginSetupError: if no persistent profile is configured, or ``url`` is
            not on the allowlist.
        UnsafeProfileDirError: if the profile directory is unsafe.
    """
    if resolve_profile_dir(settings.profile_dir) is None:
        raise LoginSetupError(
            "A manual login needs somewhere to keep the session. Set "
            "BROWSER_PROFILE_DIR to a directory outside any Git worktree."
        )
    policy = OriginPolicy.from_entries(settings.origin_entries())
    if not policy.allows(url):
        raise LoginSetupError(
            f"{url} is not on BROWSER_ALLOWED_ORIGINS; add its origin first."
        )
    return policy


def wait_for_manual_login(
    page: Any, *, url: str, ready_selector: str, timeout_seconds: float
) -> bool:
    """Open ``url`` and wait until ``ready_selector`` exists. Types nothing.

    Returns ``True`` once the selector is present, ``False`` if the time ran
    out first.
    """
    page.goto(url, wait_until="domcontentloaded")
    try:
        page.wait_for_selector(
            ready_selector, state="attached", timeout=timeout_seconds * 1000
        )
    except Exception:
        return page.query_selector(ready_selector) is not None
    return True


__all__ = ["LoginSetupError", "check_login_setup", "wait_for_manual_login"]
