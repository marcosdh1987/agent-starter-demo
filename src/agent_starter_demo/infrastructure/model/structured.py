"""Schema-conformant extraction through ``with_structured_output``.

This is the LangChain way to get structured output. Anthropic's answer is a
`tool_use` block with a strict JSON Schema; LangChain's is
``llm.with_structured_output(Model)``, which builds that tool definition and
parses the result back into the model for you.

``include_raw=True`` is the load-bearing detail. Without it a schema violation
raises, which loses the payload — and the payload is exactly what the retry
feedback needs to name. With it, the failure comes back as data, which is what
``ExtractionAttempt`` is shaped to carry.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from agent_starter_demo.domain.extraction.schemas import ExtractionAttempt

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel
    from pydantic import BaseModel


class LangChainStructuredExtractor:
    """Extracts a Pydantic model from a document using a chat model."""

    def __init__(self, llm: BaseChatModel) -> None:
        self._llm = llm

    def extract(
        self,
        *,
        instructions: str,
        document: str,
        schema: type[BaseModel],
    ) -> ExtractionAttempt:
        """Run one extraction attempt.

        A schema violation is returned rather than raised: the caller needs the
        errors to compose the retry that might fix them.
        """
        runnable = self._llm.with_structured_output(schema, include_raw=True)
        prompt = f"{instructions}\n\n<document>\n{document}\n</document>"

        # with_structured_output(include_raw=True) always yields the
        # {raw, parsed, parsing_error} envelope, but its declared return type
        # covers the bare-model case too.
        response = cast("dict[str, Any]", runnable.invoke(prompt))
        parsed = response.get("parsed")
        error = response.get("parsing_error")

        if error is not None:
            logger.debug("Structured output did not conform: %s", error)
            return ExtractionAttempt(
                raw=self._raw_of(response),
                schema_errors=(str(error),),
            )

        return ExtractionAttempt(raw=self._raw_of(response), parsed=parsed)

    @staticmethod
    def _raw_of(response: dict[str, Any]) -> dict[str, Any] | None:
        """Best-effort capture of what the model actually returned."""
        raw = response.get("raw")
        content = getattr(raw, "content", None)
        if content is None:
            return None
        return {"content": content}


__all__ = ["LangChainStructuredExtractor"]
