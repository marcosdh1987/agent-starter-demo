"""Path-scoped rules, parsed by the study material's frontmatter reader.

Domain 3 of the exam asks how glob-scoped rules load conditionally. This checks
that claim against the real `.claude/rules/` directory rather than describing it.

`make init` deletes this file with the rest of `learning/`; the configuration it
exercises stays, verified by `tests/test_claude_config.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from learning.claude_rules import parse_rule_frontmatter, rules_for

REPO_ROOT = Path(__file__).resolve().parents[1]
RULES_DIR = REPO_ROOT / ".claude" / "rules"


def _rules():
    return tuple(
        parse_rule_frontmatter(path.read_text(encoding="utf-8"), path=path.name)
        for path in sorted(RULES_DIR.glob("*.md"))
    )


def test_every_rule_declares_a_scope():
    """An unscoped rule loads everywhere, which defeats the point of the directory."""
    for rule in _rules():
        assert rule.is_scoped, f"{rule.path} has no paths: frontmatter"


def test_every_rule_has_a_body():
    for rule in _rules():
        assert rule.body.strip(), f"{rule.path} is frontmatter with nothing in it"


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("src/langchain_agent/domain/tools/errors.py", "domain-purity.md"),
        (
            "src/langchain_agent/infrastructure/graph/hooks.py",
            "infrastructure-adapters.md",
        ),
        ("notebooks/D1_AgentArchitecture.ipynb", "notebooks.md"),
    ],
)
def test_editing_a_file_loads_exactly_the_matching_rule(target, expected):
    """This is what "loads conditionally" actually means."""
    loaded = [rule.path for rule in rules_for(target, _rules())]

    assert loaded == [expected]


def test_an_unrelated_file_loads_no_rules():
    assert rules_for("README.md", _rules()) == ()


def test_the_domain_rule_states_the_import_constraint():
    domain_rule = next(r for r in _rules() if r.path == "domain-purity.md")

    assert "pydantic" in domain_rule.body
    assert "config" in domain_rule.body


def test_the_notebook_rule_bans_installing_from_a_cell():
    notebook_rule = next(r for r in _rules() if r.path == "notebooks.md")

    assert "uv add" in notebook_rule.body


RULE_TEXT = """---
paths:
  - "src/langchain_agent/domain/**/*.py"
---

Domain modules import only the standard library and pydantic.
"""


def test_frontmatter_yields_globs_and_body():
    rule = parse_rule_frontmatter(RULE_TEXT, path=".claude/rules/domain-purity.md")

    assert rule.globs == ("src/langchain_agent/domain/**/*.py",)
    assert rule.body.startswith("Domain modules import")
    assert rule.is_scoped


def test_an_inline_paths_list_is_supported():
    rule = parse_rule_frontmatter(
        '---\npaths: ["a/**", "b/**"]\n---\nBody.\n', path="r.md"
    )

    assert rule.globs == ("a/**", "b/**")


def test_a_rule_without_frontmatter_applies_everywhere():
    rule = parse_rule_frontmatter("Just a body.\n", path="r.md")

    assert rule.globs == ()
    assert rule.is_scoped is False
    assert rule.matches("anything/at/all.py")


def test_unclosed_frontmatter_is_an_error():
    with pytest.raises(ValueError, match="never closed"):
        parse_rule_frontmatter("---\npaths:\n  - 'a'\nBody\n", path="r.md")


def test_comments_and_sibling_keys_do_not_leak_into_the_globs():
    rule = parse_rule_frontmatter(
        "---\n# a comment\npaths:\n  - 'a/**'\nname: something\n---\nBody.\n",
        path="r.md",
    )

    assert rule.globs == ("a/**",)


def test_a_double_star_glob_spans_directories():
    rule = parse_rule_frontmatter(RULE_TEXT, path="r.md")

    assert rule.matches("src/langchain_agent/domain/tools/errors.py")
    assert rule.matches("src/langchain_agent/infrastructure/graph/nodes.py") is False


def test_only_matching_rules_load():
    """This is what 'loads conditionally' actually means."""
    domain_rule = parse_rule_frontmatter(RULE_TEXT, path="domain-purity.md")
    notebook_rule = parse_rule_frontmatter(
        '---\npaths: ["notebooks/**"]\n---\nNever run uv add.\n', path="notebooks.md"
    )
    rules = (domain_rule, notebook_rule)

    loaded = rules_for("src/langchain_agent/domain/tools/errors.py", rules)

    assert [rule.path for rule in loaded] == ["domain-purity.md"]


def test_a_file_type_glob_applies_across_the_tree():
    rule = parse_rule_frontmatter(
        '---\npaths: ["**/*.test.tsx"]\n---\nTesting conventions.\n', path="t.md"
    )

    assert rule.matches("src/components/Button.test.tsx")
    assert rule.matches("apps/web/features/Cart.test.tsx")
    assert rule.matches("src/components/Button.tsx") is False
