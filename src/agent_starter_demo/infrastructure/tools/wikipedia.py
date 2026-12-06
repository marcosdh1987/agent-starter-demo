"""Wikipedia search tool, returning structured results.

This tool used to swallow every failure into a friendly sentence. That reads well
and destroys the only thing the caller needs: a timeout, a malformed response,
and "the article does not exist" were all the same string, so the model could
neither retry the retryable one nor stop retrying the others.

Now every outcome is a :class:`ToolResultEnvelope` serialised to JSON, which
carries the category, the retry hint, and what was actually queried. The three
outcomes that matter are distinguishable:

- a hit, with content;
- a **valid empty result** — the search ran, nothing matched — which is a
  success, not an outage;
- a failure, categorised as transient or otherwise.
"""

from __future__ import annotations

import json

from langchain_community.tools import WikipediaQueryRun
from langchain_community.utilities import WikipediaAPIWrapper

from agent_starter_demo.domain.tools.catalog import ToolDescriptor
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ToolResultEnvelope,
    categorise_exception,
)

WIKIPEDIA_DESCRIPTOR = ToolDescriptor(
    name="wikipedia",
    summary=("Searches Wikipedia and returns the text of the best-matching articles."),
    when_to_use=(
        "the question is about an established topic an encyclopedia covers — "
        "people, places, historical events, organisations, scientific concepts"
    ),
    boundaries=(
        "current events, prices, live status, private or internal data, or "
        "anything needing a source more current than an encyclopedia article"
    ),
    input_format=(
        "a plain-language topic or phrase, not a question and not a URL, "
        "e.g. 'Eiffel Tower' rather than 'how tall is the Eiffel Tower?'"
    ),
    examples=("Eiffel Tower", "photosynthesis", "Treaty of Versailles"),
)
"""What the model is told about this tool.

The upstream description is one line, and a one-line description is the
selection mechanism working at its worst: it says what the tool is and nothing
about when to reach for it or when not to. ``boundaries`` in particular is what
keeps the model from sending a live-status question to an encyclopedia.
"""


class _StructuredWikipediaQueryRun(WikipediaQueryRun):
    """WikipediaQueryRun whose every outcome is a structured envelope."""

    def _run(self, query: str, **kwargs) -> str:  # type: ignore[override]
        # Validate before touching the network: a blank query will fail
        # identically on every retry, and the model can fix it on the next
        # turn only if the envelope says the *input* was the problem.
        if not query or not query.strip():
            return ToolResultEnvelope.failed(
                "Wikipedia search needs a non-empty query. "
                "Provide a topic name or phrase, e.g. 'Eiffel Tower'.",
                category=ErrorCategory.VALIDATION,
                attempted=query,
            ).model_dump_json()

        try:
            raw = super()._run(query, **kwargs)
        except json.JSONDecodeError:
            # The API answered with something unparseable, which is a transport
            # problem rather than a statement about the query. Checked before
            # the shared mapper because JSONDecodeError subclasses ValueError
            # and would otherwise be misread as a validation failure.
            return ToolResultEnvelope.failed(
                "Wikipedia returned a malformed response.",
                category=ErrorCategory.TRANSIENT,
                attempted=query,
            ).model_dump_json()
        # The upstream wrapper raises broadly, so catching narrowly here would
        # let an unclassified failure escape as a traceback to the model. The
        # shared mapper distinguishes what it can (a PermissionError is not
        # worth retrying); anything unrecognised from a network-backed API
        # defaults to TRANSIENT.
        except Exception as exc:
            return ToolResultEnvelope.failed(
                f"Wikipedia search failed: {exc}",
                category=categorise_exception(exc, default=ErrorCategory.TRANSIENT),
                attempted=query,
                detail={"exception": type(exc).__name__},
            ).model_dump_json()

        if not raw or not raw.strip():
            return ToolResultEnvelope.empty(
                "No Wikipedia article matched that query.",
                attempted=query,
            ).model_dump_json()

        return ToolResultEnvelope.ok(
            f"Found Wikipedia content for '{query}'.",
            {"content": raw},
        ).model_dump_json()


def build_wikipedia_tool(
    doc_content_chars_max: int = 2000,
    top_k_results: int = 2,
    lang: str = "es",
) -> _StructuredWikipediaQueryRun:
    """Create a Wikipedia search tool.

    Parameters
    ----------
    doc_content_chars_max:
        Maximum number of characters returned per Wikipedia article.
    top_k_results:
        Number of Wikipedia results to retrieve per query.
    lang:
        Wikipedia language code (default ``"es"`` for Spanish).

    Returns
    -------
    WikipediaQueryRun
        A LangChain tool whose results are ``ToolResultEnvelope`` JSON.
    """
    # `wiki_client` is declared as a required field but is populated by a
    # root validator that imports the `wikipedia` package, so passing it here
    # is neither possible nor correct.
    api_wrapper = WikipediaAPIWrapper(  # type: ignore[call-arg]
        top_k_results=top_k_results,
        doc_content_chars_max=doc_content_chars_max,
        lang=lang,
    )
    return _StructuredWikipediaQueryRun(
        api_wrapper=api_wrapper,
        description=WIKIPEDIA_DESCRIPTOR.render(),
    )


__all__ = ["WIKIPEDIA_DESCRIPTOR", "build_wikipedia_tool"]
