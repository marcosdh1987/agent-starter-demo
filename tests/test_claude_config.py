"""The repository's own Claude Code configuration.

Plain file reads only. They pin the parts of the configuration that are easy to
break without noticing: path-scoped rules that must match real files, ``@path``
imports, skills projected without being rewritten, and a review workflow that
is opt-in and can never block a merge.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RULES_DIR = REPO_ROOT / ".claude" / "rules"


def test_the_repository_has_path_scoped_rules():
    assert RULES_DIR.is_dir()
    assert list(RULES_DIR.glob("*.md"))


def _rule_globs(rule: Path) -> list[str]:
    """The ``paths:`` globs in a rule's frontmatter, without a YAML parser."""
    frontmatter = rule.read_text(encoding="utf-8").split("---")[1]
    return [
        line.strip().removeprefix("- ").strip("\"'")
        for line in frontmatter.splitlines()
        if line.strip().startswith("- ")
    ]


def test_every_path_scoped_rule_matches_a_file_that_exists():
    """A rule whose glob matches nothing never loads, and nothing says so.

    Renaming the package once left two rules pointing at the old package path.
    """
    for rule in sorted(RULES_DIR.glob("*.md")):
        globs = _rule_globs(rule)
        assert globs, f"{rule.name} declares no paths"
        for pattern in globs:
            assert any(REPO_ROOT.glob(pattern)), (
                f"{rule.name}: `{pattern}` matches no file in this repository"
            )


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


def test_projected_skills_are_the_governed_files_unmodified():
    """Projection links; it never rewrites. Frontmatter a tool reads beyond
    ``name`` and ``description`` therefore reaches the tool untouched."""
    governed = sorted(
        path
        for path in (REPO_ROOT / ".github" / "skills").glob("*.md")
        if path.name != "README.md"
    )
    assert governed

    for source in governed:
        projected = REPO_ROOT / ".claude" / "skills" / source.stem / "SKILL.md"
        assert projected.exists(), f"{source.stem} is not projected"
        assert projected.read_bytes() == source.read_bytes(), source.stem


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


def test_the_review_workflow_is_opt_in():
    """Standard CI needs no proprietary credential: the review job runs only
    when a maintainer has set the repository variable that enables it."""
    workflow = (REPO_ROOT / ".github" / "workflows" / "claude-review.yml").read_text(
        encoding="utf-8"
    )
    gate = REPO_ROOT / ".github" / "workflows" / "docs-quality-guardrails.yml"

    assert "vars.CLAUDE_REVIEW_ENABLED == 'true'" in workflow
    assert "secrets." not in gate.read_text(encoding="utf-8")
