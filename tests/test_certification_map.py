"""Keep `docs/certification-map.md` from drifting into a lie.

The map claims that each exam objective is backed by a module, a test, and a
notebook section. Documentation that claims coverage it does not have is worse
than documentation that admits a gap, so these tests check the claims against
the tree rather than trusting them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from learning.catalog import (
    DOMAIN_WEIGHTS,
    OBJECTIVES,
    SCENARIOS,
    ExamDomain,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MAP = REPO_ROOT / "docs" / "certification-map.md"
NOTEBOOKS = REPO_ROOT / "notebooks"

NOTEBOOK_FOR = {
    ExamDomain.AGENT_ARCHITECTURE: "D1_AgentArchitecture_Orchestration.ipynb",
    ExamDomain.TOOL_DESIGN_MCP: "D2_ToolDesign_MCP.ipynb",
    ExamDomain.CLAUDE_CODE_CONFIG: "D3_ClaudeCodeConfiguration.ipynb",
    ExamDomain.PROMPT_STRUCTURED_OUTPUT: "D4_PromptEngineering_StructuredOutput.ipynb",
    ExamDomain.CONTEXT_RELIABILITY: "D5_ContextManagement_Reliability.ipynb",
}

# A row's module cell is either a backticked path, a bold "not implemented", or
# a non-code artefact like `.mcp.json`.
_ROW = re.compile(r"^\|\s*(D\d\.\d+)\s*\|([^|]*)\|([^|]*)\|([^|]*)\|")


def _map_text() -> str:
    return MAP.read_text(encoding="utf-8")


def _rows() -> dict[str, tuple[str, str, str]]:
    """Objective code -> (title, module cell, test cell)."""
    rows: dict[str, tuple[str, str, str]] = {}
    for line in _map_text().splitlines():
        match = _ROW.match(line.strip())
        if match:
            code, title, module, test = (part.strip() for part in match.groups())
            rows[code] = (title, module, test)
    return rows


def _paths_in(cell: str) -> list[str]:
    """Repository paths mentioned in a table cell, if any."""
    return [
        candidate
        for candidate in re.findall(r"`([^`]+)`", cell)
        if "/" in candidate and not candidate.startswith("(")
    ]


def test_the_map_exists():
    assert MAP.is_file()


def test_every_objective_appears_in_the_map():
    """A module the map forgets is a module nobody studying will find."""
    rows = _rows()
    missing = [obj.code for obj in OBJECTIVES if obj.code not in rows]

    assert not missing, f"Objectives absent from the map: {missing}"


def test_the_map_invents_no_objectives():
    known = {obj.code for obj in OBJECTIVES}
    invented = [code for code in _rows() if code not in known]

    assert not invented, f"Map rows with no objective behind them: {invented}"


def _resolves(path: str) -> bool:
    """Whether a claimed path exists, as a literal or as a glob.

    A row may legitimately name a set — `.claude/rules/*.md` — so a glob that
    matches nothing is the failure, not the glob itself. Package-relative paths
    like `domain/tools/errors.py` resolve under `src/langchain_agent/` too.
    """
    for base in (REPO_ROOT, REPO_ROOT / "src" / "langchain_agent"):
        if any(char in path for char in "*?["):
            if any(base.glob(path)):
                return True
        elif (base / path).exists():
            return True
    return False


def test_every_claimed_module_exists_on_disk():
    """The highest-severity failure: the map pointing at nothing."""
    broken = [
        f"{code} -> {path}"
        for code, (_title, module, _test) in _rows().items()
        for path in _paths_in(module)
        if not _resolves(path)
    ]

    assert not broken, f"Map claims modules that do not exist: {broken}"


def test_every_claimed_test_file_exists():
    broken: list[str] = []
    for code, (_title, _module, test) in _rows().items():
        for path in _paths_in(test):
            if not (REPO_ROOT / path).exists():
                broken.append(f"{code} -> {path}")

    assert not broken, f"Map claims tests that do not exist: {broken}"


def test_unimplemented_objectives_say_so_plainly():
    """An honest gap is fine. A vague one is not."""
    for code, (_title, module, _test) in _rows().items():
        if "not implemented" in module.lower():
            assert "Known gaps" in _map_text(), (
                f"{code} is marked unimplemented but the map has no Known gaps "
                "section explaining why"
            )


def test_the_weights_in_the_map_match_the_catalogue():
    text = _map_text()
    for domain, weight in DOMAIN_WEIGHTS.items():
        assert f"**{weight}%**" in text, (
            f"{domain.value} weight {weight}% is not stated in the map"
        )


def test_all_eight_scenarios_are_listed():
    text = _map_text()
    for scenario in SCENARIOS:
        assert scenario.title in text, f"Scenario {scenario.number} is missing"


def test_the_undocumented_scenario_is_marked_rather_than_invented():
    """Scenario 8 has no published content; claiming coverage would be false."""
    undocumented = [s for s in SCENARIOS if not s.documented]

    assert len(undocumented) == 1
    assert "not documented" in _map_text()


@pytest.mark.parametrize(("domain", "filename"), sorted(NOTEBOOK_FOR.items()))
def test_each_domain_has_a_notebook(domain, filename):
    assert (NOTEBOOKS / filename).is_file(), f"{domain.value} has no notebook"


@pytest.mark.parametrize(("domain", "filename"), sorted(NOTEBOOK_FOR.items()))
def test_each_notebook_is_valid_and_stripped(domain, filename):
    """Committed notebooks carry no outputs; nbstripout enforces it."""
    doc = json.loads((NOTEBOOKS / filename).read_text(encoding="utf-8"))

    assert doc["cells"], f"{filename} has no cells"
    for index, cell in enumerate(doc["cells"]):
        assert not cell.get("outputs"), f"{filename} cell {index} carries output"
        assert not cell.get("execution_count"), (
            f"{filename} cell {index} carries an execution count"
        )


@pytest.mark.parametrize(("domain", "filename"), sorted(NOTEBOOK_FOR.items()))
def test_each_notebook_tags_the_objectives_it_teaches(domain, filename):
    """Sections carry `> Covers **D1.1**` so the map can be checked against them."""
    text = (NOTEBOOKS / filename).read_text(encoding="utf-8")
    tagged = set(re.findall(r"Covers \*\*(D\d\.\d+)\*\*", text))

    assert tagged, f"{filename} tags no objectives"
    foreign = {code for code in tagged if not code.startswith(domain.value)}
    assert not foreign, f"{filename} tags objectives from another domain: {foreign}"


@pytest.mark.parametrize(("domain", "filename"), sorted(NOTEBOOK_FOR.items()))
def test_each_notebook_follows_the_house_conventions(domain, filename):
    text = (NOTEBOOKS / filename).read_text(encoding="utf-8")

    assert "## Prerequisites" in text, f"{filename} has no prerequisites cell"
    assert "## Outline" in text, f"{filename} has no outline"
    assert "Architecture summary" in text, f"{filename} has no closing summary"


@pytest.mark.parametrize(("domain", "filename"), sorted(NOTEBOOK_FOR.items()))
def test_no_notebook_installs_packages_from_a_cell(domain, filename):
    """`.claude/rules/notebooks.md` bans it; this is the check behind the rule."""
    text = (NOTEBOOKS / filename).read_text(encoding="utf-8")

    for forbidden in ("uv add", "pip install", "!pip"):
        assert forbidden not in text, (
            f"{filename} installs packages from a cell ({forbidden}); every "
            "dependency belongs in pyproject.toml"
        )


def test_the_map_links_the_study_material_package():
    """The study material moved out of domain/; the map must not say otherwise."""
    text = _map_text()

    assert "learning/catalog.py" in text
    assert "domain/certification.py" not in text
