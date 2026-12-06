"""Turn rendered HTML into a :class:`PageObservation`, deterministically.

The browser's job ends when it hands back the rendered HTML. Everything after
that is a pure function: split visible text into blocks, collect links, cap the
size. Keeping it here means the bulk of the extraction behaviour is pinned by
fixture tests that never open a browser, and the same page always yields the
same observation, with no model in the loop.

The parser is deliberately small. It is not an HTML-to-Markdown converter: an
agent needs readable text, block boundaries and links, and a site-specific
agent adds its own extraction on top (a table, a status field) as another pure
function over the same HTML.

Proven in a production browser agent built from this template for page text;
links and the size cap were added here.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import urldefrag, urljoin, urlsplit

from agent_starter_demo.domain.browser.observation import PageLink, PageObservation

if TYPE_CHECKING:
    from collections.abc import Callable

# Tags whose boundaries end one readable block and begin the next.
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
)
# Cells stay on their row's line, joined by " | ": a status table is read row
# by row, and "API" on one line with "99.98%" on the next loses the pairing.
_CELL_TAGS = frozenset({"td", "th"})
# Content a reader never sees. `template` holds inert markup for scripts.
_SKIP_TAGS = frozenset({"head", "noscript", "script", "style", "svg", "template"})
_IGNORED_SCHEMES = ("javascript:", "mailto:", "tel:", "data:", "blob:")


class _PageParser(HTMLParser):
    """Collect visible text blocks and anchors in one pass."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._buffer: list[str] = []
        self._skip_depth = 0
        self._anchor_href: str | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag in _BLOCK_TAGS:
            self._flush()
        elif tag in _CELL_TAGS and "".join(self._buffer).strip():
            self._buffer.append(" | ")
        if tag == "a" and self._skip_depth == 0:
            self._anchor_href = dict(attrs).get("href") or None
            self._anchor_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "a" and self._anchor_href is not None:
            text = " ".join("".join(self._anchor_text).split())
            self.links.append((text, self._anchor_href))
            self._anchor_href = None
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._buffer.append(data)
        if self._anchor_href is not None:
            self._anchor_text.append(data)

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        if text:
            self.blocks.append(text)
        self._buffer = []

    def close(self) -> None:
        super().close()
        self._flush()


def extract_blocks(html: str) -> tuple[str, ...]:
    """Split HTML into non-empty, whitespace-collapsed blocks of visible text."""
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    return tuple(parser.blocks)


def _resolve(base_url: str, href: str) -> str | None:
    """``href`` as an absolute URL, or ``None`` when it cannot be one.

    Link targets are written by the page's author, so a malformed one (an
    unclosed IPv6 bracket, a port out of range) is skipped here instead of
    failing the whole observation with a ``ValueError``.
    """
    try:
        absolute = urljoin(base_url, href)
        _ = urlsplit(absolute).port  # raises on a port out of range
    except ValueError:
        return None
    return absolute


def _document_of(url: str) -> str | None:
    try:
        return urldefrag(url).url
    except ValueError:
        return None


def _is_in_page_anchor(url: str, current_document: str | None) -> bool:
    """A ``#section`` on the current page, as opposed to a ``#/route`` screen."""
    document, _, fragment = url.partition("#")
    return (
        bool(fragment)
        and document == current_document
        and not fragment.startswith(("/", "!"))
    )


def extract_links(
    html: str,
    base_url: str,
    *,
    allows: Callable[[str], bool] | None = None,
) -> tuple[PageLink, ...]:
    """Collect the page's links as absolute URLs, once each, in page order.

    Relative links resolve against ``base_url``, and fragments are kept. In a
    hash-routed application ``/#/dashboard`` and ``/#/alarms`` are different
    screens, and dropping the fragment would hand the model the wrong target.
    Duplicates are judged on the full URL, fragment included.

    Anchors within the current page (``#top``, a table of contents) come after
    every other link, so a long table of contents cannot push the page's real
    links past the cap. Route-like fragments (``#/...``, ``#!...``) are
    screens, not anchors, and keep their place.

    Skipped: a bare ``#`` (a script's click target, not a destination),
    non-navigational schemes (``javascript:``, ``mailto:`` and the like) and
    hrefs that are not valid URLs. ``allows`` marks each link with whether the
    agent could follow it.
    """
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    current_document = _document_of(base_url)
    seen: set[str] = set()
    links: list[PageLink] = []
    anchors: list[PageLink] = []
    for text, href in parser.links:
        stripped = href.strip()
        if not stripped or stripped == "#":
            continue
        if stripped.lower().startswith(_IGNORED_SCHEMES):
            continue
        absolute = _resolve(base_url, stripped)
        if absolute is None or absolute in seen:
            continue
        seen.add(absolute)
        link = PageLink(
            text=text,
            url=absolute,
            allowed=bool(allows and allows(absolute)),
        )
        if _is_in_page_anchor(absolute, current_document):
            anchors.append(link)
        else:
            links.append(link)
    return (*links, *anchors)


def _cap_blocks(
    blocks: tuple[str, ...], max_chars: int
) -> tuple[tuple[str, ...], bool]:
    """Keep whole blocks up to ``max_chars``; cut the last one if it alone is over."""
    kept: list[str] = []
    used = 0
    for block in blocks:
        separator = 1 if kept else 0
        if used + separator + len(block) <= max_chars:
            kept.append(block)
            used += separator + len(block)
            continue
        room = max_chars - used - separator
        if room > 0:
            kept.append(block[:room])
        return tuple(kept), True
    return tuple(kept), False


def build_observation(
    *,
    requested_url: str,
    final_url: str,
    title: str,
    html: str,
    max_chars: int = 20_000,
    max_links: int = 50,
    allows: Callable[[str], bool] | None = None,
) -> PageObservation:
    """Reduce one rendered page to a bounded :class:`PageObservation`.

    ``max_chars`` caps the text and ``max_links`` the links, because whatever
    is returned is pasted into the model's context. ``truncated`` says that
    either cap was hit, so the model does not mistake a cut page for a short
    one.

    Raises:
        ValueError: if a cap is not positive.
    """
    if max_chars <= 0 or max_links <= 0:
        raise ValueError("max_chars and max_links must both be positive")
    blocks, text_cut = _cap_blocks(extract_blocks(html), max_chars)
    links = extract_links(html, final_url, allows=allows)
    return PageObservation(
        requested_url=requested_url,
        url=final_url,
        title=" ".join(title.split()),
        blocks=blocks,
        links=links[:max_links],
        truncated=text_cut or len(links) > max_links,
    )


__all__ = [
    "build_observation",
    "extract_blocks",
    "extract_links",
]
