"""Unit tests for provenance, confidence routing, and coverage annotations."""

from datetime import date

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.evidence.confidence import (
    ConfidenceThresholds,
    FieldConfidence,
    ReviewRoute,
    route,
    route_fields,
    stratified_sample,
)
from agent_starter_demo.domain.evidence.coverage import (
    Coverage,
    SectionCoverage,
    aggregate_coverage,
    gaps,
)
from agent_starter_demo.domain.evidence.provenance import (
    AttributedFact,
    AttributedValue,
    Claim,
    Source,
    disputed_facts,
    unsupported_claims,
)

REUTERS = Source(
    name="Reuters",
    url="https://example.test/a",
    quote="Revenue rose 12%.",
    published_on=date(2026, 3, 1),
)
BLOOMBERG = Source(
    name="Bloomberg",
    url="https://example.test/b",
    published_on=date(2026, 3, 2),
)


def test_a_citation_includes_the_date_and_url():
    assert REUTERS.cite() == "Reuters (2026-03-01) <https://example.test/a>"


def test_a_bare_source_cites_as_its_name():
    assert Source(name="Internal memo").cite() == "Internal memo"


def test_a_supported_claim_renders_its_citations():
    claim = Claim(statement="Revenue rose 12%.", sources=(REUTERS,))

    assert claim.supported
    assert "Reuters" in claim.render()


def test_an_unsupported_claim_is_marked_rather_than_dropped():
    claim = Claim(statement="Margins improved.")

    assert claim.supported is False
    assert claim.render().endswith("[UNSUPPORTED]")


def test_unsupported_claims_are_findable():
    claims = (
        Claim(statement="Backed.", sources=(REUTERS,)),
        Claim(statement="Bare."),
    )

    assert unsupported_claims(claims) == (claims[1],)


def test_agreeing_sources_are_not_a_conflict():
    fact = AttributedFact(
        measure="FY26 revenue",
        values=(
            AttributedValue(value="1.2B", source=REUTERS),
            AttributedValue(value="1.2B", source=BLOOMBERG),
        ),
    )

    assert fact.has_conflict is False
    assert "DISPUTED" not in fact.render()


def test_conflicting_values_are_both_kept_and_attributed():
    """Picking one would discard the disagreement the reader needs."""
    fact = AttributedFact(
        measure="FY26 revenue",
        values=(
            AttributedValue(value="1.2B", source=REUTERS),
            AttributedValue(value="1.4B", source=BLOOMBERG),
        ),
    )
    rendered = fact.render()

    assert fact.has_conflict
    assert "DISPUTED" in rendered
    assert "1.2B" in rendered
    assert "1.4B" in rendered
    assert "Reuters" in rendered
    assert "Bloomberg" in rendered


def test_a_conflict_across_dates_is_annotated_as_possibly_temporal():
    fact = AttributedFact(
        measure="FY26 revenue",
        values=(
            AttributedValue(value="1.2B", source=REUTERS),
            AttributedValue(value="1.4B", source=BLOOMBERG),
        ),
    )

    assert fact.spans_multiple_dates
    assert "change over time" in fact.render()


def test_a_conflict_within_one_date_carries_no_temporal_note():
    same_day = BLOOMBERG.model_copy(update={"published_on": REUTERS.published_on})
    fact = AttributedFact(
        measure="FY26 revenue",
        values=(
            AttributedValue(value="1.2B", source=REUTERS),
            AttributedValue(value="1.4B", source=same_day),
        ),
    )

    assert fact.spans_multiple_dates is False
    assert "change over time" not in fact.render()


def test_disputed_facts_are_findable():
    agreed = AttributedFact(
        measure="Headcount",
        values=(AttributedValue(value="900", source=REUTERS),),
    )
    disputed = AttributedFact(
        measure="Revenue",
        values=(
            AttributedValue(value="1.2B", source=REUTERS),
            AttributedValue(value="1.4B", source=BLOOMBERG),
        ),
    )

    assert disputed_facts((agreed, disputed)) == (disputed,)


def test_sources_are_immutable():
    with pytest.raises(ValidationError):
        REUTERS.name = "Changed"


DEFAULTS = ConfidenceThresholds()


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [
        (1.0, ReviewRoute.AUTO_ACCEPT),
        (0.95, ReviewRoute.AUTO_ACCEPT),
        (0.949, ReviewRoute.HUMAN_REVIEW),
        (0.40, ReviewRoute.HUMAN_REVIEW),
        (0.399, ReviewRoute.REJECT),
        (0.0, ReviewRoute.REJECT),
    ],
)
def test_routing_boundaries(confidence, expected):
    assert route(confidence, DEFAULTS) is expected


@pytest.mark.parametrize("confidence", [-0.1, 1.1])
def test_confidence_outside_the_unit_interval_is_rejected(confidence):
    with pytest.raises(ValueError, match=r"confidence must be in \[0, 1\]"):
        route(confidence, DEFAULTS)


def test_thresholds_must_be_ordered():
    with pytest.raises(ValueError, match="must be under"):
        ConfidenceThresholds(auto_accept_at=0.4, reject_below=0.9)


@pytest.mark.parametrize("kwargs", [{"auto_accept_at": 1.5}, {"reject_below": -0.2}])
def test_thresholds_must_be_proportions(kwargs):
    with pytest.raises(ValueError, match=r"must be in \[0, 1\]"):
        ConfidenceThresholds(**kwargs)


def test_fields_route_independently_not_per_document():
    """One weak field must not condemn an otherwise clean extraction."""
    routed = route_fields(
        [
            FieldConfidence(field="invoice_number", value="INV-1", confidence=0.99),
            FieldConfidence(field="total", value="1200", confidence=0.72),
            FieldConfidence(field="vat_id", value="??", confidence=0.10),
        ],
        DEFAULTS,
    )

    assert routed == {
        "invoice_number": ReviewRoute.AUTO_ACCEPT,
        "total": ReviewRoute.HUMAN_REVIEW,
        "vat_id": ReviewRoute.REJECT,
    }


def test_an_ambiguous_source_overrides_a_high_score():
    """Confidence in a reading of unclear text is confidence in a guess."""
    routed = route_fields(
        [
            FieldConfidence(
                field="total",
                value="1200",
                confidence=0.99,
                source_is_ambiguous=True,
            )
        ],
        DEFAULTS,
    )

    assert routed["total"] is ReviewRoute.HUMAN_REVIEW


def test_stratified_sampling_is_reproducible_under_a_fixed_seed():
    population = {"invoice": list(range(100)), "receipt": list(range(100, 200))}

    first = stratified_sample(population, per_stratum=5, seed=7)
    second = stratified_sample(population, per_stratum=5, seed=7)

    assert first == second


def test_stratified_sampling_covers_every_stratum():
    """Plain random sampling would mostly re-check the largest segment."""
    population = {"invoice": list(range(1000)), "handwritten": list(range(10))}

    sample = stratified_sample(population, per_stratum=5, seed=1)

    assert set(sample) == {"invoice", "handwritten"}
    assert len(sample["invoice"]) == 5


def test_a_small_stratum_is_returned_whole_rather_than_padded():
    sample = stratified_sample({"rare": [1, 2]}, per_stratum=5, seed=1)

    assert sample["rare"] == (1, 2)


def test_a_non_positive_sample_size_is_rejected():
    with pytest.raises(ValueError, match="per_stratum must be at least 1"):
        stratified_sample({"a": [1]}, per_stratum=0, seed=1)


FULL = SectionCoverage(section="Visual art", coverage=Coverage.FULL)
PARTIAL = SectionCoverage(
    section="Music",
    coverage=Coverage.PARTIAL,
    gap_reason="search agent timed out",
)
MISSING = SectionCoverage(
    section="Literature",
    coverage=Coverage.NONE,
    gap_reason="no sources reachable",
)


def test_a_report_is_only_fully_covered_when_every_section_is():
    assert aggregate_coverage((FULL, FULL)) is Coverage.FULL
    assert aggregate_coverage((FULL, PARTIAL)) is Coverage.PARTIAL
    assert aggregate_coverage((FULL, MISSING)) is Coverage.PARTIAL
    assert aggregate_coverage((MISSING, MISSING)) is Coverage.NONE


def test_aggregating_zero_sections_is_an_error():
    with pytest.raises(ValueError, match="zero sections"):
        aggregate_coverage(())


def test_an_incomplete_section_must_state_its_gap():
    with pytest.raises(ValueError, match="must state why"):
        SectionCoverage(section="Music", coverage=Coverage.PARTIAL)


def test_a_full_section_may_not_claim_a_gap():
    with pytest.raises(ValueError, match="has no gap"):
        SectionCoverage(section="Visual art", coverage=Coverage.FULL, gap_reason="none")


def test_headings_carry_the_coverage_label():
    assert PARTIAL.heading() == "Music (PARTIAL COVERAGE)"


def test_gaps_lists_only_incomplete_sections():
    assert gaps((FULL, PARTIAL, MISSING)) == (
        "Music: search agent timed out",
        "Literature: no sources reachable",
    )
