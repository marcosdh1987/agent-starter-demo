"""Read-only browser tools, and the one function that wires them.

The model gets one tool, ``read_web_page``. It cannot click, type, submit,
sign in or download. It names a URL; the
:class:`~agent_starter_demo.application.browser_service.BrowserObservationService`
decides whether the browser goes there and returns plain data. Page text comes
back fenced as untrusted (title and link texts included), and every failure
comes back as a categorised envelope, never as an exception that ends the run.

Adding it to an agent is one line in ``build_local_tools``::

    from agent_starter_demo.infrastructure.tools.browser import shared_browser_toolkit


    def build_local_tools(config):
        return [*shared_browser_toolkit().tools]

``build_local_tools`` runs on every graph build, so it takes the process's one
shared toolkit rather than building a new one each time. Nothing launches
until the first tool call; Chromium then runs on the browser's own thread and
stops at process exit, or at ``close_shared_browser_toolkit()``.

Mutations (submitting a form, editing a record) are deliberately absent. When
an agent needs one, it is a separate tool behind an approval step; see
``docs/browser-automation.md`` and the ``build_browser_agent`` development
skill for the pipeline a production browser agent built from this template
uses.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent_starter_demo.application.browser_service import (
    BrowserObservationService,
    PageSource,
)
from agent_starter_demo.domain.browser.access import OriginPolicy
from agent_starter_demo.domain.browser.network import NetworkPolicy
from agent_starter_demo.domain.browser.observation import (
    PageObservation,
    fence_untrusted,
)
from agent_starter_demo.domain.tools.catalog import ToolDescriptor
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
)
from agent_starter_demo.infrastructure.browser.errors import browser_failure
from agent_starter_demo.infrastructure.browser.settings import BrowserSettings

if TYPE_CHECKING:
    from agent_starter_demo.infrastructure.browser.worker import BrowserWorker

READ_WEB_PAGE = "read_web_page"

READ_WEB_PAGE_DESCRIPTOR = ToolDescriptor(
    name=READ_WEB_PAGE,
    summary=(
        "Opens a web page in a real browser, lets its scripts run, and returns "
        "its title, visible text and links."
    ),
    when_to_use=(
        "the answer is on a page of an allowed site, especially one whose "
        "content is rendered by JavaScript or needs the agent's signed-in "
        "browser session"
    ),
    boundaries=(
        "sites outside the configured allowlist; searching the web; clicking, "
        "typing, submitting forms, signing in or changing anything, since this "
        "tool only reads"
    ),
    input_format=(
        "one absolute http(s) URL, e.g. https://example.com/status; to follow "
        "a link, call the tool again with a URL from the returned links whose "
        "'allowed' is true"
    ),
    examples=("https://example.com/", "http://127.0.0.1:8000/status.html"),
)
"""What the model is told about the tool. ``boundaries`` keeps it from trying
to act through a tool that can only read."""

BROWSER_TOOL_NAMES = frozenset({READ_WEB_PAGE})


class _ReadWebPageArgs(BaseModel):
    url: str = Field(
        description="Absolute http(s) URL of the page to read, on an allowed origin."
    )


def untrusted_page_text(observation: PageObservation) -> str:
    """Everything the page's author wrote, as one block for the fence.

    The title and the link texts are written by the page too, so they go
    inside the fence with the body; only URLs, which the origin policy
    constrains, are also given outside it::

        Title: <title>

        <visible text, one block per line>

        Links:
        - <link text> -> <url> (allowed | not allowed)
    """
    lines = [f"Title: {observation.title}", "", observation.text]
    if observation.links:
        lines += ["", "Links:"]
        lines += [
            f"- {link.text or '(no text)'} -> {link.url} "
            f"({'allowed' if link.allowed else 'not allowed'})"
            for link in observation.links
        ]
    return "\n".join(lines)


def observation_envelope(observation: PageObservation) -> ToolResultEnvelope:
    """Render an observation as the envelope the model receives.

    Every string the page's author controls (title, text, link texts) is
    inside the fence. Outside it are only URLs, the flags and the digest, and
    ``untrusted_content`` says in a field a program can check, not only in
    prose, that the content came from the web.
    """
    status = ResultStatus.OK if observation.blocks else ResultStatus.EMPTY
    message = (
        f"Read {observation.url} ({len(observation.blocks)} text blocks"
        f"{', truncated' if observation.truncated else ''})."
        if observation.blocks
        else f"{observation.url} rendered no visible text."
    )
    # Built through the constructor, not `ok()` plus `model_copy`: a copy
    # skips the validator that keeps status and category consistent.
    return ToolResultEnvelope(
        status=status,
        message=message,
        attempted=observation.requested_url,
        data={
            "url": observation.url,
            "requested_url": observation.requested_url,
            "content": fence_untrusted(
                untrusted_page_text(observation), source=observation.url
            ),
            "links": [
                {"url": link.url, "allowed": link.allowed} for link in observation.links
            ],
            "truncated": observation.truncated,
            "digest": observation.digest,
            "untrusted_content": True,
        },
    )


def build_browser_tools(service: BrowserObservationService) -> list[StructuredTool]:
    """The read-only browser tools over an observation service."""

    def read_web_page(url: str) -> str:
        if not url or not url.strip():
            return ToolResultEnvelope.failed(
                "read_web_page needs an absolute http(s) URL, e.g. "
                "https://example.com/.",
                category=ErrorCategory.VALIDATION,
                attempted=url,
            ).model_dump_json()
        try:
            observation = service.observe(url)
        except Exception as exc:  # tool boundary: every failure is an envelope
            return browser_failure(exc, attempted=url).model_dump_json()
        return observation_envelope(observation).model_dump_json()

    return [
        StructuredTool.from_function(
            func=read_web_page,
            name=READ_WEB_PAGE,
            description=READ_WEB_PAGE_DESCRIPTOR.render(),
            args_schema=_ReadWebPageArgs,
        )
    ]


@dataclass
class BrowserToolkit:
    """The tools, the service behind them, and the worker that owns Chromium.

    The composition root that builds a toolkit owns its lifecycle. ``close()``
    stops the browser; a process exit does too, so a CLI run needs nothing.
    A long-lived process that builds toolkits repeatedly must close each one.
    """

    tools: list[Any]
    service: BrowserObservationService
    worker: BrowserWorker[Any] | None = None

    def close(self) -> None:
        if self.worker is not None:
            self.worker.close()

    def __enter__(self) -> BrowserToolkit:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def build_browser_toolkit(
    settings: BrowserSettings | None = None,
    *,
    source: PageSource | None = None,
) -> BrowserToolkit:
    """Wire settings, policy, worker, source, service and tools. Launches nothing.

    ``source`` replaces the Playwright adapter, which is how tests and offline
    demos run the same wiring without a browser.

    Raises:
        InvalidOriginError: if ``BROWSER_ALLOWED_ORIGINS``,
            ``BROWSER_ALLOWED_REQUESTS`` or a ``BROWSER_READY_SELECTORS`` key
            has a malformed entry.
        ValueError: if the allowlist is empty, since every call would then be
            refused, or if a request rule or ready selector names an origin
            that is not on it.
    """
    settings = settings or BrowserSettings()
    policy = OriginPolicy.from_entries(settings.origin_entries())
    network = NetworkPolicy.from_entries(
        policy, mode=settings.network_policy, rules=settings.request_rules()
    )
    worker: BrowserWorker[Any] | None = None
    if source is None:
        from agent_starter_demo.infrastructure.browser.playwright_driver import (
            PlaywrightPageSource,
            build_browser_worker,
        )

        worker = build_browser_worker(settings, network)
        source = PlaywrightPageSource(
            worker,
            wait_until=settings.wait_until,
            timeout_seconds=settings.operation_timeout_seconds,
        )
    service = BrowserObservationService(
        source,
        policy,
        max_chars=settings.max_chars,
        max_links=settings.max_links,
        ready_selectors=settings.ready_selectors,
    )
    return BrowserToolkit(
        tools=list(build_browser_tools(service)), service=service, worker=worker
    )


_shared: BrowserToolkit | None = None
_shared_lock = threading.Lock()


def shared_browser_toolkit() -> BrowserToolkit:
    """The process's one toolkit. This is what ``build_local_tools`` calls.

    ``build_local_tools`` runs on every graph build: each ``Agent()``, the
    Studio server, a skill graph. A toolkit per call is a browser worker per
    call, and two workers on one persistent profile fail on its lock. This
    builds the toolkit from the ``BROWSER_*`` settings on first use and
    returns the same one after that. It launches nothing by itself.
    """
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = build_browser_toolkit()
        return _shared


def close_shared_browser_toolkit() -> None:
    """Stop the shared browser and forget it; the next call builds a new one.

    For a shutdown hook, or a test. A process exit closes it anyway.
    """
    global _shared
    with _shared_lock:
        if _shared is not None:
            _shared.close()
        _shared = None


__all__ = [
    "BROWSER_TOOL_NAMES",
    "READ_WEB_PAGE",
    "READ_WEB_PAGE_DESCRIPTOR",
    "BrowserToolkit",
    "build_browser_toolkit",
    "build_browser_tools",
    "close_shared_browser_toolkit",
    "observation_envelope",
    "shared_browser_toolkit",
    "untrusted_page_text",
]
