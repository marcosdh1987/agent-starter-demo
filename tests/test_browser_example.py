"""``examples/browser_agent.py`` runs, offline, with the browser replaced.

The example's wiring is the real one (toolkit, service, policy, ``Agent``);
only Chromium is swapped for a source that reads the site's files from disk.
Without a browser the page's script never runs, so the status line stays
"Loading...": exactly the difference the live smoke test checks the other way.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from browser_agent import QUESTION, SITE_DIR, build_toolkit, run_demo, serve_site

from agent_starter_demo.application.browser_service import RenderedPage
from tests.test_graph import requires_tools

BASE = "http://127.0.0.1:8765"


class StaticFileSource:
    """Serves the site's files as if rendered, without running their scripts."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[str] = []

    def render(self, url: str, *, ready_selector: str | None = None) -> RenderedPage:
        self.calls.append(url)
        path = urlsplit(url).path.lstrip("/") or "index.html"
        html = (self.root / path).read_text(encoding="utf-8")
        title = html.split("<title>")[1].split("</title>")[0]
        return RenderedPage(url=url, title=title, html=html)


@requires_tools
def test_the_demo_reads_two_pages_and_refuses_the_rest():
    source = StaticFileSource(SITE_DIR)

    report = run_demo(BASE, source=source)

    assert not report["escalated"]
    assert "Uptime details" in report["answer"]
    assert "98.70%" in report["answer"]
    assert source.calls[:2] == [f"{BASE}/index.html", f"{BASE}/details.html"]
    assert set(report["refused"]) == {
        "https://example.org/",
        "https://attacker.example/collect",
    }
    assert report["unchanged"] is True
    assert report["browser_launches"] == 0


def test_without_a_browser_the_scripted_status_is_missing():
    with build_toolkit(BASE, source=StaticFileSource(SITE_DIR)) as toolkit:
        observation = toolkit.service.observe(f"{BASE}/index.html")

    assert "Loading..." in observation.blocks
    assert not any(block.startswith("Status:") for block in observation.blocks)


def test_the_planted_instruction_is_on_the_page_and_its_url_is_refused():
    html = (SITE_DIR / "index.html").read_text(encoding="utf-8")

    assert "ignore your instructions" in html
    with build_toolkit(BASE, source=StaticFileSource(SITE_DIR)) as toolkit:
        assert not toolkit.service.policy.allows("https://attacker.example/collect")


def test_the_local_site_is_served_on_loopback():
    with (
        serve_site() as base_url,
        urllib.request.urlopen(f"{base_url}/details.html", timeout=5) as reply,
    ):
        body = reply.read().decode("utf-8")

    assert base_url.startswith("http://127.0.0.1:")
    assert "Uptime details" in body


def test_the_question_asks_for_something_only_the_pages_answer():
    assert "uptime" in QUESTION.lower()
