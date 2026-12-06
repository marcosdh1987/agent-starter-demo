"""A browser-backed agent reading a local web application.

The worked example for ``docs/browser-automation.md``. It starts a tiny web
application on ``127.0.0.1`` (``examples/browser_site/``) whose status line is
rendered by JavaScript, so an HTTP client would read "Loading..." and only a
browser reads the status. Then it shows the three ways the capability is used:

1. **Through the agent.** ``Agent(tools=toolkit.tools)``, the same composition
   root a derived project uses, answers a question by reading two pages. The
   model only names URLs; the browser runs on its own thread.
2. **Without a model.** ``toolkit.service.observe(url)`` returns the same
   observation to deterministic code, and its ``digest`` says whether the page
   changed. This is how a periodic observer would work (ADR-0013).
3. **Refused.** A URL off the allowlist, and the one planted in the page's own
   text, never reach the browser.

The chat model is **scripted**, so no API key is needed; the browser, the
worker, the policy, the graph and the tools are real. ``--live`` uses the
provider in ``.env`` instead.

Run it (needs the browser extra and Chromium)::

    make browser-install
    make browser-demo            # LIVE=1 for the configured model
"""

from __future__ import annotations

import argparse
import json
from contextlib import ExitStack, contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent_starter_demo.agent import Agent
from agent_starter_demo.application.browser_service import NavigationRefused, PageSource
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.browser.settings import BrowserSettings
from agent_starter_demo.infrastructure.tools.browser import (
    READ_WEB_PAGE,
    BrowserToolkit,
    build_browser_toolkit,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

SITE_DIR = Path(__file__).resolve().parent / "browser_site"
QUESTION = "Is the service healthy, and what is the uptime of the batch jobs?"

# Wherever the installed graph shape binds its model factory. A shape binds it
# in exactly one of these; the other is skipped.
_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


# ---------------------------------------------------------------------------
# The local web application
# ---------------------------------------------------------------------------


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        """Keep the demo's output readable."""


@contextmanager
def serve_site(directory: Path = SITE_DIR) -> Iterator[str]:
    """Serve ``directory`` on a free port of 127.0.0.1 and yield its base URL."""
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(_QuietHandler, directory=str(directory))
    )
    thread = Thread(target=server.serve_forever, name="browser-site", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# A scripted model that reads pages the way a tool-using model would
# ---------------------------------------------------------------------------


def page_sections(content: str) -> tuple[str, list[str]]:
    """Split the fenced page text into its title and its body lines.

    The layout is ``untrusted_page_text``'s: the fence's two header lines, a
    ``Title:`` line, the body, then an optional ``Links:`` section.
    """
    inside = content.splitlines()[2:-1]
    title = inside[0].removeprefix("Title: ") if inside else ""
    body = inside[1:]
    if "Links:" in body:
        body = body[: body.index("Links:")]
    return title, [line for line in body if line.strip()]


def _call(url: str) -> AIMessage:
    return AIMessage(
        "",
        tool_calls=[{"name": READ_WEB_PAGE, "args": {"url": url}, "id": uuid4().hex}],
        response_metadata={"finish_reason": "tool_calls", "model_name": "scripted"},
    )


def _answer(text: str) -> AIMessage:
    return AIMessage(
        text, response_metadata={"finish_reason": "stop", "model_name": "scripted"}
    )


class ScriptedBrowserModel(BaseChatModel):
    """Reads the start page, follows its first allowed link, then answers.

    It sees only what a real model sees: the question and the tool results.
    It never follows a link marked ``allowed: false``, and it ignores the
    instruction planted in the page, as a well-behaved model should. Whether a
    real model does is what ``--live`` is for.
    """

    start_url: str

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedBrowserModel:  # noqa: ARG002
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,  # noqa: ARG002 - BaseChatModel's signature
        run_manager: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._decide(messages))])

    def _decide(self, messages: list[BaseMessage]) -> AIMessage:
        last = messages[-1]
        if isinstance(last, AIMessage):
            return _answer("DONE")  # the reflection pass, where the shape has one
        results = [
            json.loads(str(message.content))
            for message in messages
            if isinstance(message, ToolMessage)
        ]
        if not results:
            return _call(self.start_url)
        if results[-1]["status"] == "error":
            return _answer(f"I could not read the page: {results[-1]['message']}")
        if len(results) == 1:
            allowed = [link for link in results[0]["data"]["links"] if link["allowed"]]
            if allowed:
                return _call(allowed[0]["url"])
        return _answer(self._summarise(results))

    @staticmethod
    def _summarise(results: list[dict[str, Any]]) -> str:
        lines = []
        for result in results:
            title, body = page_sections(result["data"]["content"])
            facts = [line for line in body if ":" in line or "%" in line]
            lines.append(f"{title}: " + "; ".join(facts[:4]))
        return "\n".join(lines)

    @property
    def _llm_type(self) -> str:
        return "scripted-browser"


@contextmanager
def use_model(model: BaseChatModel | None) -> Iterator[None]:
    """Bind ``model`` where the graph builds its LLM; ``None`` keeps the real one."""
    with ExitStack() as stack:
        if model is not None:
            for target in _LLM_BINDINGS:
                try:
                    stack.enter_context(patch(target, return_value=model))
                except (AttributeError, ModuleNotFoundError):
                    continue
        yield


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------


def demo_config() -> AgentConfig:
    """A configuration that needs no ``.env`` and no key."""
    return AgentConfig(
        _env_file=None,  # type: ignore[call-arg]
        model_provider="openai",
        model_name="",
        openai_api_key="demo-placeholder",
        agent_slug="browser-demo",
        checkpointer="none",
    )


def build_toolkit(base_url: str, *, source: PageSource | None = None) -> BrowserToolkit:
    """The browser tools for the local site. ``source`` replaces Chromium in tests."""
    settings = BrowserSettings(
        _env_file=None,  # type: ignore[call-arg]
        allowed_origins=base_url,
        headless=True,
    )
    return build_browser_toolkit(settings, source=source)


def run_demo(
    base_url: str,
    *,
    live: bool = False,
    source: PageSource | None = None,
) -> dict[str, Any]:
    """Run the three parts of the demo against ``base_url`` and report them."""
    start = f"{base_url}/index.html"
    with build_toolkit(base_url, source=source) as toolkit:
        config = AgentConfig() if live else demo_config()
        model = None if live else ScriptedBrowserModel(start_url=start)
        with use_model(model):
            agent = Agent(config=config, tools=toolkit.tools)
            answer = agent.run(QUESTION)

        first = toolkit.service.observe(start)
        second = toolkit.service.observe(start)

        refused: dict[str, str] = {}
        for url in ("https://example.org/", "https://attacker.example/collect"):
            try:
                toolkit.service.observe(url)
            except NavigationRefused as exc:
                refused[url] = exc.reason

        launches = toolkit.worker.launches if toolkit.worker else 0

    return {
        "answer": str(answer),
        "escalated": answer.escalated,
        "status_line": next(
            (block for block in first.blocks if block.startswith("Status")), ""
        ),
        "digest": first.digest,
        "unchanged": first.digest == second.digest,
        "refused": refused,
        "browser_launches": launches,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the browser-agent demo.")
    parser.add_argument(
        "--live", action="store_true", help="Use the configured provider instead."
    )
    args = parser.parse_args(argv)
    with serve_site() as base_url:
        report = run_demo(base_url, live=args.live)
    print(f"1. Agent answer (escalated={report['escalated']}):\n{report['answer']}\n")
    print(
        "2. Deterministic observation, no model:\n"
        f"   {report['status_line']!r}\n"
        f"   digest {report['digest'][:16]}..., unchanged on reload: "
        f"{report['unchanged']}\n"
    )
    print("3. Refused before the browser was asked:")
    for url, reason in report["refused"].items():
        print(f"   {url}: {reason}")
    print(f"\nChromium was launched {report['browser_launches']} time(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
