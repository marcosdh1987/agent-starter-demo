"""Extraction schemas, and the field-design decisions behind them.

Three choices in this file do most of the work, and all three are exam material:

- **Optional and nullable are different.** A field that must be absent when the
  source does not mention it is optional. A field that may be present but empty
  is nullable. Marking a genuinely-absent field required is what makes a model
  invent a plausible value rather than admit the gap.
- **Enums need an escape hatch.** A closed enum forces every unforeseen case into
  the nearest wrong bucket. ``"other"`` plus a free-text detail keeps the
  category usable and keeps the surprise visible.
- **Extract the arithmetic twice.** ``line_total`` and ``stated_total`` come from
  different places in the document. Extracting both lets a pure function detect a
  discrepancy that no schema could catch.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DocumentKind(str, Enum):
    """Document categories, with a deliberate escape hatch."""

    INVOICE = "invoice"
    RECEIPT = "receipt"
    PURCHASE_ORDER = "purchase_order"
    OTHER = "other"
    """Pair with ``kind_detail`` so the surprise stays visible."""

    UNCLEAR = "unclear"
    """The document type could not be determined. Not a guess."""


class LineItem(BaseModel):
    """One billed line."""

    model_config = ConfigDict(extra="forbid")

    description: str
    quantity: Decimal
    unit_price: Decimal

    @property
    def line_total(self) -> Decimal:
        """What this line should contribute."""
        return self.quantity * self.unit_price


class InvoiceExtraction(BaseModel):
    """An extracted invoice.

    Note what is *not* required. ``vat_id`` and ``purchase_order`` are absent from
    plenty of legitimate invoices; requiring them would push the model to invent
    them. ``stated_total`` is nullable rather than optional because "the document
    shows no total" is itself a finding worth recording.
    """

    model_config = ConfigDict(extra="forbid")

    invoice_number: str
    kind: DocumentKind
    kind_detail: str | None = None
    """Required in practice when ``kind`` is ``OTHER``; see the validator."""

    currency: str = Field(min_length=3, max_length=3)
    line_items: tuple[LineItem, ...]

    stated_total: Decimal | None = None
    """The total as printed. Nullable: some documents genuinely show none."""

    vat_id: str | None = None
    purchase_order: str | None = None

    detected_pattern: str | None = None
    """Which cue drove the extraction, for false-positive analysis later."""

    @property
    def calculated_total(self) -> Decimal:
        """The total implied by the line items."""
        return sum(
            (item.line_total for item in self.line_items),
            start=Decimal("0"),
        )

    @classmethod
    def json_schema_for_tool(cls) -> dict[str, Any]:
        """Return a strict JSON Schema suitable for a `tool_use` definition.

        ``additionalProperties: false`` is what makes the schema strict; without
        it a model may add fields and still validate.
        """
        schema = cls.model_json_schema()
        schema["additionalProperties"] = False
        return schema


class ExtractionAttempt(BaseModel):
    """One extraction attempt, successful or not.

    A schema violation is data here, not an exception: the caller needs the
    errors in order to compose useful retry feedback.
    """

    model_config = ConfigDict(extra="forbid")

    raw: dict[str, Any] | None = None
    parsed: InvoiceExtraction | None = None
    schema_errors: tuple[str, ...] = ()

    @property
    def conforms(self) -> bool:
        """True when the payload satisfied the schema."""
        return self.parsed is not None and not self.schema_errors


__all__ = [
    "DocumentKind",
    "ExtractionAttempt",
    "InvoiceExtraction",
    "LineItem",
]
