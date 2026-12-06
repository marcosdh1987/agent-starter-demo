"""The repository's own Claude Code configuration.

Plain file reads only: these assertions survive `make init`, because the
configuration they check is useful to any project, not just to someone studying
for the exam. The tests that parse the rules with `learning/claude_rules.py`
live in `tests/test_claude_rules.py`, which init deletes along with the rest of
the study material.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RULES_DIR = REPO_ROOT / ".claude" / "rules"


def test_the_repository_has_path_scoped_rules():
    assert RULES_DIR.is_dir()
    assert list(RULES_DIR.glob("*.md"))


def test_claude_md_imports_context_with_at_path():
    """@path keeps the instructions and the documents from drifting apart."""
    text = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")

    imports = [
        line.strip() for line in text.splitlines() if line.strip().startswith("@./")
    ]

    assert imports, "CLAUDE.md declares no @path imports"
    for line in imports:
        # removeprefix, not lstrip: lstrip strips any of '@', '.' and '/', which
        # would eat the leading dot of a path like `@./.github/...`.
        target = REPO_ROOT / line.removeprefix("@./")
        assert target.is_file(), f"CLAUDE.md imports a missing file: {line}"


def test_at_path_imports_sit_outside_the_generated_block():
    """Anything inside the sentinels is overwritten by `make sync-skills`."""
    lines = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    begin = next(i for i, line in enumerate(lines) if "BEGIN GENERATED SKILLS" in line)
    end = next(i for i, line in enumerate(lines) if "END GENERATED SKILLS" in line)

    for index, line in enumerate(lines):
        if line.strip().startswith("@./"):
            assert not begin < index < end, (
                f"line {index + 1} is inside the generated block and will be lost"
            )


def test_the_audit_skill_declares_the_frontmatter_the_exam_asks_about():
    skill = (REPO_ROOT / ".github" / "skills" / "certification_audit.md").read_text(
        encoding="utf-8"
    )

    assert "context: fork" in skill
    assert "allowed-tools:" in skill
    assert "argument-hint:" in skill


def test_the_projected_skill_keeps_that_frontmatter():
    """skills_sync reads only name and description; the rest passes through."""
    projected = REPO_ROOT / ".claude" / "skills" / "certification_audit" / "SKILL.md"

    assert projected.exists()
    assert "context: fork" in projected.read_text(encoding="utf-8")


def test_the_review_schema_is_strict():
    """additionalProperties: false is what makes the constraint mean anything."""
    schema = json.loads(
        (REPO_ROOT / "schemas" / "review-finding.schema.json").read_text(
            encoding="utf-8"
        )
    )

    assert schema["additionalProperties"] is False
    item = schema["properties"]["findings"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {
        "file",
        "line",
        "severity",
        "summary",
        "confidence",
    }


def test_the_ci_workflow_runs_claude_headless_with_a_schema():
    workflow = (REPO_ROOT / ".github" / "workflows" / "claude-review.yml").read_text(
        encoding="utf-8"
    )

    assert "claude -p" in workflow
    assert "--output-format json" in workflow
    assert "--json-schema schemas/review-finding.schema.json" in workflow


def test_the_ci_workflow_cannot_hang_or_block_a_merge():
    workflow = (REPO_ROOT / ".github" / "workflows" / "claude-review.yml").read_text(
        encoding="utf-8"
    )

    assert "continue-on-error: true" in workflow
    assert "head.repo.full_name == github.repository" in workflow
