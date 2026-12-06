"""Executable governance.

Mirrors `.github/architecture.md` and `.github/domain-boundaries.md`. Those are
prose; this file is what makes them fail the build.

It walks the AST of every module in the package rather than importing anything,
so it is fast, has no dependencies, and reports *all* violations at once instead
of stopping at the first import error.

Two deliberate design points:

- Imports guarded by ``TYPE_CHECKING`` count. A boundary is a boundary; a layer
  that needs a forbidden type to describe itself still depends on it.
- ``DEPRECATED_SHIMS`` was a shrinking allowlist during the migration to clean
  architecture. It is now empty, which means every rule below applies to the
  whole package with no exemptions. Keep it that way: it is easier to hold a
  boundary at zero than to argue about the second exception.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = "langchain_agent"
PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / PACKAGE

# Repository tooling, not product code: the harness engine is excluded from the
# wheel and from coverage, and it is excluded from the layering rules too.
# Harness tooling, not product code: excluded from the wheel and from these
# layer rules. (The exam study material used to be listed here too; it now
# lives in top-level `learning/`, outside `src/` entirely.)
NON_PRODUCT = frozenset({"skills_sync"})

# Modules still sitting at their pre-migration flat paths. Empty: the migration
# is complete and every shim has been deleted. Adding an entry here re-opens a
# hole in all four rules below, so it should only ever happen for a migration
# that is actively in progress.
DEPRECATED_SHIMS: frozenset[str] = frozenset()

# Layer -> the first path segment of `langchain_agent.*` it is allowed to import.
# "" is the package root: __init__.py, agent.py (the composition root) and
# config.py (the shared kernel).
ALLOWED_INTERNAL: dict[str, frozenset[str]] = {
    "": frozenset({"domain", "application", "infrastructure", "config", "agent"}),
    "domain": frozenset({"domain"}),
    "application": frozenset({"domain", "application", "config"}),
    "infrastructure": frozenset({"domain", "application", "infrastructure", "config"}),
    "interface": frozenset(
        {"domain", "application", "infrastructure", "interface", "config", "agent"}
    ),
}

# Layers that may still reach the pre-migration flat modules while the move is
# in progress. Derived from DEPRECATED_SHIMS, so emptying that set in the final
# phase tightens this automatically — there is no second list to remember.
# `domain` and `application` are absent on purpose: the pure layers never get a
# migration allowance, or the migration would be able to hide a real violation.
MIGRATION_TOLERANT_LAYERS = frozenset({"", "infrastructure", "interface"})
MIGRATION_ALLOWANCE = frozenset(name.removesuffix(".py") for name in DEPRECATED_SHIMS)

# Third-party roots each pure layer must stay clear of.
FORBIDDEN_THIRD_PARTY: dict[str, tuple[str, ...]] = {
    "domain": (
        "langchain",
        "langchain_core",
        "langchain_community",
        "langgraph",
        "langfuse",
        "fastapi",
        "uvicorn",
        "pydantic_settings",
        "playwright",
    ),
    # The application layer may speak the langchain_core message vocabulary and
    # nothing heavier. See application/__init__.py for why.
    "application": (
        "langgraph",
        "langfuse",
        "fastapi",
        "uvicorn",
        "langchain_community",
        "langchain_openai",
        "langchain_aws",
        "langchain_ollama",
        "langchain_google_genai",
        "langchain_mcp_adapters",
        # The model proposes; use cases authorize; only infrastructure drives
        # a browser (docs/browser-automation.md).
        "playwright",
    ),
}


def _modules() -> list[tuple[Path, ast.Module]]:
    """Parse every product module in the package."""
    parsed: list[tuple[Path, ast.Module]] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if path.relative_to(PACKAGE_ROOT).parts[0] in NON_PRODUCT:
            continue
        parsed.append(
            (path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        )
    return parsed


def _layer_of(path: Path) -> str:
    relative = path.relative_to(PACKAGE_ROOT)
    return relative.parts[0] if len(relative.parts) > 1 else ""


def _is_shim(path: Path) -> bool:
    return path.relative_to(PACKAGE_ROOT).parts[0] in DEPRECATED_SHIMS


def _imports(tree: ast.Module) -> list[str]:
    """Every imported module name, including under `if TYPE_CHECKING`."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append("." * node.level + (node.module or ""))
    return names


def _report(path: Path, name: str) -> str:
    return f"  {path.relative_to(PACKAGE_ROOT)} -> {name}"


def test_no_relative_imports():
    """`.github/standards.md`: absolute imports only."""
    offenders = [
        _report(path, name)
        for path, tree in _modules()
        for name in _imports(tree)
        if name.startswith(".")
    ]

    assert not offenders, "Relative imports are banned:\n" + "\n".join(offenders)


def test_layer_dependency_direction():
    """`.github/architecture.md`: domain <- application <- infrastructure <- interface."""
    violations: list[str] = []
    for path, tree in _modules():
        if _is_shim(path):
            continue
        layer = _layer_of(path)
        allowed = ALLOWED_INTERNAL[layer]
        if layer in MIGRATION_TOLERANT_LAYERS:
            allowed = allowed | MIGRATION_ALLOWANCE
        for name in _imports(tree):
            if not name.startswith(f"{PACKAGE}."):
                continue
            if name.split(".")[1] not in allowed:
                violations.append(_report(path, name))

    assert not violations, "Illegal cross-layer imports:\n" + "\n".join(violations)


def test_pure_layers_have_no_framework_imports():
    """`.github/architecture.md`: infrastructure concerns stay out of the core."""
    violations: list[str] = []
    for path, tree in _modules():
        forbidden = FORBIDDEN_THIRD_PARTY.get(_layer_of(path))
        if not forbidden or _is_shim(path):
            continue
        for name in _imports(tree):
            if name.split(".")[0] in forbidden:
                violations.append(_report(path, name))

    assert not violations, "A framework leaked into a pure layer:\n" + "\n".join(
        violations
    )


def test_workflows_do_not_depend_on_the_llm_graph():
    """`.github/domain-boundaries.md`, stated verbatim.

    Redundant with the layering rule once workflows live in `domain/`, and kept
    anyway: governance names this rule explicitly, so it should fail with a
    message that quotes it rather than a generic layering error.
    """
    workflow_dirs = (
        PACKAGE_ROOT / "domain" / "workflows",
        PACKAGE_ROOT / "workflows",
    )
    violations = [
        _report(path, name)
        for path, tree in _modules()
        if any(directory in path.parents for directory in workflow_dirs)
        for name in _imports(tree)
        if "graph" in name.split(".") or name.startswith(f"{PACKAGE}.infrastructure")
    ]

    assert not violations, (
        "Deterministic workflows must not depend on the LLM graph "
        "(.github/domain-boundaries.md):\n" + "\n".join(violations)
    )


def test_every_layer_documents_its_import_rule():
    """A layer whose `__init__.py` says nothing teaches nothing."""
    missing = [
        layer
        for layer in ("domain", "application", "infrastructure", "interface")
        if "Import rule" not in (PACKAGE_ROOT / layer / "__init__.py").read_text()
    ]

    assert not missing, f"Layers missing an 'Import rule' docstring: {missing}"
