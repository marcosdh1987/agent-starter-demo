"""How a browser failure becomes an envelope the model can act on.

Every browser-facing tool must return a :class:`ToolResultEnvelope`, never let
an exception escape. A production browser agent built from this template
learned this twice: an uncaught Playwright timeout in search, then again in
read, each one ending a whole run mid-loop with an untyped error in the trace.
The categories:

| Failure | Category | Why |
|---|---|---|
| Origin policy refused the URL | ``PERMISSION`` | Retrying the same URL cannot work |
| Browser could not start (no Chromium, bad profile) | ``PERMISSION`` | Needs an operator |
| HTTP 401, 403 or 407 | ``PERMISSION`` | Signed out or no access: sign in again, not retry |
| HTTP 404, 410 or another 4xx | ``VALIDATION`` | The URL is wrong |
| HTTP 408, 425, 429 or 5xx | ``TRANSIENT`` | The site is struggling; a retry may work |
| The ready selector never appeared | ``TRANSIENT`` | Still loading, or a sign-in page; see the message |
| Playwright timeout or error, browser closed mid-call | ``TRANSIENT`` | A retry may work |
| Caller stopped waiting | ``TRANSIENT`` | A retry may work |

Playwright is recognised by module name rather than imported, so this module
loads, and is tested, without the ``browser`` extra installed.
"""

from __future__ import annotations

from agent_starter_demo.application.browser_service import (
    NavigationRefused,
    PageNotReady,
    PageStatusError,
)
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ToolResultEnvelope,
    categorise_exception,
)
from agent_starter_demo.infrastructure.browser.worker import (
    BrowserCallTimeout,
    BrowserClosed,
    BrowserUnavailable,
)


def first_line(exc: BaseException) -> str:
    """The headline of an exception message.

    Playwright errors carry a long call log after the first line. The model
    needs the headline (``Page.goto: Timeout 15000ms exceeded``) to decide
    what to do next, and the rest only costs context.
    """
    text = str(exc).strip()
    return text.splitlines()[0].strip() if text else type(exc).__name__


def is_playwright_error(exc: BaseException) -> bool:
    """True for any exception class defined by the Playwright package."""
    return any(
        (cls.__module__ or "").startswith("playwright")
        for cls in type(exc).__mro__
        if cls is not object
    )


def is_playwright_timeout(exc: BaseException) -> bool:
    """True for Playwright's own ``TimeoutError``, which is not the builtin one."""
    return is_playwright_error(exc) and any(
        cls.__name__ == "TimeoutError" for cls in type(exc).__mro__
    )


_SIGNED_OUT = frozenset({401, 403, 407})
_RETRYABLE = frozenset({408, 425, 429})


def status_category(status: int) -> ErrorCategory:
    """What an HTTP error status asks the caller to do."""
    if status in _SIGNED_OUT:
        return ErrorCategory.PERMISSION
    if status in _RETRYABLE or status >= 500:
        return ErrorCategory.TRANSIENT
    return ErrorCategory.VALIDATION


_STATUS_ADVICE = {
    ErrorCategory.PERMISSION: (
        "The session may have expired or the account lacks access; an operator "
        "must sign in again (make browser-login). Retrying cannot fix it."
    ),
    ErrorCategory.TRANSIENT: "The site is failing or busy; retry once at most.",
    ErrorCategory.VALIDATION: "Check the URL; retrying it unchanged cannot work.",
}


def is_browser_gone(exc: BaseException) -> bool:
    """True when the browser, context or page has been closed under us.

    Used as the worker's ``is_fatal``: the next call then launches a new
    browser instead of failing forever against a dead one.
    """
    if any(cls.__name__ == "TargetClosedError" for cls in type(exc).__mro__):
        return True
    return is_playwright_error(exc) and "has been closed" in str(exc)


def browser_failure(exc: BaseException, *, attempted: str) -> ToolResultEnvelope:
    """Classify a browser failure into a categorised, failed envelope."""
    if isinstance(exc, NavigationRefused):
        advice = (
            "The browser's strict network policy allows only safe requests; do "
            "not retry this page."
            if exc.blocked_by == "network_policy"
            else "Only allowlisted origins can be opened; do not retry this URL."
        )
        return ToolResultEnvelope.failed(
            f"{exc.reason}. {advice}",
            category=ErrorCategory.PERMISSION,
            attempted=attempted,
            detail={"blocked_by": exc.blocked_by, "url": exc.url},
        )
    if isinstance(exc, PageStatusError):
        category = status_category(exc.status)
        return ToolResultEnvelope.failed(
            f"{exc.url} answered HTTP {exc.status}, so nothing was read. "
            f"{_STATUS_ADVICE[category]}",
            category=category,
            attempted=attempted,
            detail={"status": exc.status, "url": exc.url},
        )
    if isinstance(exc, PageNotReady):
        return ToolResultEnvelope.failed(
            f"{exc.url} never showed the content that marks it as loaded "
            f"({exc.selector}), so nothing was read. It may still be loading "
            "(retry once), or it is a sign-in page and an operator must sign in "
            "again.",
            category=ErrorCategory.TRANSIENT,
            attempted=attempted,
            detail={"ready_selector": exc.selector, "url": exc.url},
        )
    if isinstance(exc, BrowserUnavailable):
        return ToolResultEnvelope.failed(
            f"The browser is unavailable: {first_line(exc)}. An operator must "
            "fix the installation (make browser-install) or the profile.",
            category=ErrorCategory.PERMISSION,
            attempted=attempted,
            detail={"exception": type(exc).__name__},
        )
    if isinstance(exc, BrowserCallTimeout | BrowserClosed) or is_playwright_error(exc):
        return ToolResultEnvelope.failed(
            f"The browser failed: {first_line(exc)}",
            category=ErrorCategory.TRANSIENT,
            attempted=attempted,
            detail={"exception": type(exc).__name__},
        )
    return ToolResultEnvelope.failed(
        f"{type(exc).__name__}: {first_line(exc)}",
        category=categorise_exception(exc, default=ErrorCategory.TRANSIENT),
        attempted=attempted,
        detail={"exception": type(exc).__name__},
    )


__all__ = [
    "browser_failure",
    "first_line",
    "is_browser_gone",
    "is_playwright_error",
    "is_playwright_timeout",
    "status_category",
]
