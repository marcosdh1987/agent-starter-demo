"""Guards the ``langgraph.json`` path contract.

`langgraph.json` points the LangGraph dev server at a file path plus an
attribute name. Nothing else in the suite exercises it, so moving the builder
module breaks `langgraph dev` silently — the failure only shows up when someone
starts the server by hand. These tests turn that into a red test instead.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
import uuid
from pathlib import Path

from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.interface.cli.studio_doctor import factory_problem

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = REPO_ROOT / "langgraph.json"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_exists_and_declares_graphs():
    assert MANIFEST.is_file(), "langgraph.json is missing"
    graphs = _manifest().get("graphs")
    assert graphs, "langgraph.json declares no graphs"


def test_declared_graph_targets_are_importable():
    """Every `path.py:attribute` target must resolve to a real symbol."""
    for name, target in _manifest()["graphs"].items():
        module_path, separator, attribute = target.partition(":")
        assert separator, f"graph '{name}': target {target!r} has no ':attribute' part"

        file_path = (REPO_ROOT / module_path).resolve()
        assert file_path.is_file(), f"graph '{name}': {module_path} does not exist"

        module_name = (
            module_path.removeprefix("./src/").removesuffix(".py").replace("/", ".")
        )
        module = importlib.import_module(module_name)
        assert hasattr(module, attribute), (
            f"graph '{name}': {module_name} has no attribute {attribute!r}"
        )


def test_declared_dependencies_are_importable():
    for dependency in _manifest().get("dependencies", []):
        if dependency.startswith("."):  # local path dependency, not a module
            continue
        importlib.import_module(dependency)


# ---------------------------------------------------------------------------
# The Agent Server's own rules
#
# Importable is not enough. `langgraph dev` refused the old target,
# `builder.py:build_graph`, with "Graph factory ... must take 0, 1, or 2
# arguments. Got 6 parameters" (langgraph-api 0.13, `_classify_factory`), and
# every test above stayed green. The tests below hold the manifest to the
# server's rules, not just to Python's import system.
# ---------------------------------------------------------------------------


def _load_by_path(target: str) -> object:
    """Import a `path.py:attribute` target from its file, as the server does.

    The server never imports by module name, so neither does this: a target
    that only works through `sys.path` would pass here and fail there.
    """
    file_part, _, attribute = target.partition(":")
    module_name = f"_langgraph_contract_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, REPO_ROOT / file_part)
    assert spec is not None and spec.loader is not None, f"cannot load {file_part}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return getattr(module, attribute)


def test_dependencies_include_this_project_as_a_path():
    """`"."` is what lets the server install this package, not a PyPI copy."""
    assert "." in _manifest().get("dependencies", [])


def test_an_env_file_is_declared():
    """The server reads `.env` like the API and the CLI do, or runs keyless."""
    env = _manifest().get("env")
    assert isinstance(env, str) and env, "langgraph.json declares no env file"


def test_every_graph_target_satisfies_the_server_factory_rules():
    """A compiled graph, or a callable of 0-2 parameters that take no AgentConfig."""
    for name, target in _manifest()["graphs"].items():
        loaded = _load_by_path(target)

        problem = factory_problem(loaded)
        assert problem is None, f"graph '{name}' ({target}): {problem}"
        if callable(loaded):
            # Independent of `factory_problem`, so the rule cannot rot with it.
            arity = len(inspect.signature(loaded).parameters)
            assert arity <= 2, f"graph '{name}' takes {arity} parameters"


def test_the_graph_target_is_an_async_factory():
    """Async, so the server can build the graph off its event loop."""
    for name, target in _manifest()["graphs"].items():
        assert inspect.iscoroutinefunction(_load_by_path(target)), (
            f"graph '{name}' ({target}) is not a coroutine function"
        )


def test_the_old_builder_target_is_rejected_by_the_rule():
    """The rule must refuse the target that actually broke `langgraph dev`.

    Without this, a `factory_problem` that accepted everything would make the
    test above pass for any manifest.
    """
    problem = factory_problem(build_graph)

    assert problem is not None
    assert f"takes {len(inspect.signature(build_graph).parameters)} parameters" in (
        problem
    )
