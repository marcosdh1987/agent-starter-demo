"""Unit tests for the exam catalogue and the Rosetta mapping."""

import pytest

from learning.catalog import (
    DOMAIN_TITLES,
    DOMAIN_WEIGHTS,
    OBJECTIVES,
    PASSING_SCORE,
    SCENARIOS,
    SCORE_RANGE,
    ExamDomain,
    Objective,
    objective_by_code,
    objectives_for,
)
from learning.rosetta import (
    ROSETTA,
    RosettaEntry,
    entries_for,
    render_rosetta,
)


def test_domain_weights_sum_to_one_hundred():
    assert sum(DOMAIN_WEIGHTS.values()) == 100


def test_every_domain_has_a_weight_and_a_title():
    for domain in ExamDomain:
        assert domain in DOMAIN_WEIGHTS
        assert DOMAIN_TITLES[domain]


def test_the_passing_score_sits_inside_the_range():
    low, high = SCORE_RANGE
    assert low < PASSING_SCORE < high


def test_objective_codes_are_unique():
    codes = [objective.code for objective in OBJECTIVES]
    assert len(codes) == len(set(codes))


def test_every_objective_belongs_to_a_populated_domain():
    for domain in ExamDomain:
        assert objectives_for(domain), f"{domain.value} has no objectives"


def test_objectives_are_partitioned_across_domains():
    total = sum(len(objectives_for(domain)) for domain in ExamDomain)
    assert total == len(OBJECTIVES)


def test_an_objective_code_must_match_its_domain():
    with pytest.raises(ValueError, match="does not belong to D2"):
        Objective("D1.1", ExamDomain.TOOL_DESIGN_MCP, "Mismatched")


def test_objective_lookup_round_trips():
    assert objective_by_code("D4.3").domain is ExamDomain.PROMPT_STRUCTURED_OUTPUT


def test_unknown_objective_lookup_raises():
    with pytest.raises(KeyError, match=r"D9\.9"):
        objective_by_code("D9.9")


def test_there_are_eight_scenarios_numbered_one_to_eight():
    assert [scenario.number for scenario in SCENARIOS] == list(range(1, 9))


def test_scenario_eight_is_recorded_as_undocumented():
    """The public study guide has no content for it; do not invent coverage."""
    scenario_eight = SCENARIOS[7]

    assert scenario_eight.documented is False
    assert scenario_eight.domains == ()


def test_every_other_scenario_maps_to_domains():
    for scenario in SCENARIOS[:7]:
        assert scenario.documented
        assert all(isinstance(domain, ExamDomain) for domain in scenario.domains)


def test_every_rosetta_entry_names_an_existing_objective():
    known = {objective.code for objective in OBJECTIVES}
    for entry in ROSETTA:
        assert entry.objective in known, entry.objective


def test_a_rosetta_entry_without_an_objective_is_rejected():
    with pytest.raises(ValueError, match="has no objective code"):
        RosettaEntry(objective="  ", concept="X", anthropic_native="a", langchain="b")


def test_entries_for_filters_by_objective():
    entries = entries_for("D1.1")

    assert entries
    assert all(entry.objective == "D1.1" for entry in entries)


def test_entries_for_an_unmapped_objective_is_empty():
    assert entries_for("D3.4") == ()


def test_render_produces_an_aligned_table_with_a_header():
    rendered = render_rosetta(entries_for("D2.6"))
    lines = rendered.splitlines()

    assert "Anthropic-native" in lines[0]
    assert "LangChain / LangGraph" in lines[0]
    assert set(lines[1]) == {"-"}
    assert any("tool_choice" in line for line in lines[2:])


def test_render_includes_notes_when_present():
    rendered = render_rosetta(entries_for("D4.10"))

    assert "note: Order is not a safe key" in rendered


def test_render_of_nothing_is_empty_rather_than_a_bare_header():
    assert render_rosetta(()) == ""


def test_render_defaults_to_the_whole_table():
    assert len(render_rosetta().splitlines()) >= len(ROSETTA)
