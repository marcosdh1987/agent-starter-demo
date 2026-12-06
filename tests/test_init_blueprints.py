"""Guards on the `make init` bootstrap.

The failure mode these prevent is silent: a blueprint that stops compiling, or a
study-material path that gets renamed and then no longer matches, leaves a broken
project for whoever runs `make init` next — and nobody runs it in the repository
where the mistake was made.
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from init_project import (
    BLUEPRINTS_DIR,
    COMBINED_FEATURE_PATHS,
    DEFAULT_BLUEPRINT,
    FEATURE_REQUIRES,
    OPTIONAL_FEATURES,
    STUDY_MATERIAL,
    InitError,
    available_blueprints,
    parse_features,
    remove_optional_features,
    validate_blueprint,
)

from langchain_agent.config import AgentConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
BLUEPRINTS = REPO_ROOT / BLUEPRINTS_DIR


def _load_blueprint_build_graph(name: str):
    """Import a blueprint's ``builder.py`` as a standalone module.

    Blueprints live outside the ``langchain_agent`` package (they are copied
    into it by ``make init``), so they need a synthetic module name rather
    than a dotted import path.
    """
    path = BLUEPRINTS / name / "builder.py"
    module_name = f"_blueprint_{name}_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return module.build_graph


# How a blueprint can reach the model, and the module its `build_llm` name
# therefore lives in once `make init` copies the builder into the package.
_LLM_ROUTES = {
    # `from langchain_agent.infrastructure.model.llm import build_llm`
    "langchain_agent.infrastructure.model.llm": (
        "langchain_agent.infrastructure.graph.builder"
    ),
    # `from langchain_agent.infrastructure.graph.nodes import _build_nodes`
    "langchain_agent.infrastructure.graph.nodes": (
        "langchain_agent.infrastructure.graph.nodes"
    ),
}


def _llm_binding_module(name: str) -> str:
    """Where the installed shape will hold its `build_llm` name.

    Read from the import statements rather than guessed, so a blueprint that
    reaches the model by some third route is not silently classified as one of
    the two we know how to patch.
    """
    tree = ast.parse((BLUEPRINTS / name / "builder.py").read_text(encoding="utf-8"))
    routes = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module in _LLM_ROUTES
        for alias in node.names
        if alias.name in ("build_llm", "_build_nodes")
    }
    assert routes, (
        f"blueprint '{name}' reaches the model by an unrecognised route; "
        "tests/test_graph.py cannot patch it, so its tests would call out to "
        "the provider for real. Add the route to _LLM_ROUTES and the binding "
        "to _LLM_BINDINGS."
    )
    # A shape that goes through the node factory binds nothing locally.
    if "langchain_agent.infrastructure.graph.nodes" in routes:
        return _LLM_ROUTES["langchain_agent.infrastructure.graph.nodes"]
    return _LLM_ROUTES["langchain_agent.infrastructure.model.llm"]


@pytest.mark.parametrize("name", ("reflection", "tool_loop", "minimal"))
def test_every_blueprint_binds_build_llm_where_the_tests_patch_it(name: str):
    """A shape whose LLM the suite cannot patch makes real network calls.

    `tests/test_graph.py` patches `build_llm` at a fixed set of binding sites.
    Two blueprints reach it through `graph.nodes`; `minimal` imports it into
    its own builder module, and until both were covered the `minimal` tests
    quietly called OpenAI and failed on a 401 — but only in a generated
    project, never here.
    """
    from tests.test_graph import _LLM_BINDINGS

    covered = {target.rsplit(".", 1)[0] for target in _LLM_BINDINGS}
    assert _llm_binding_module(name) in covered, (
        f"blueprint '{name}' binds build_llm outside _LLM_BINDINGS"
    )


def test_the_blueprints_directory_exists():
    assert BLUEPRINTS.is_dir()


def test_the_three_documented_shapes_are_present():
    assert available_blueprints(REPO_ROOT) == ["minimal", "reflection", "tool_loop"]


def test_the_default_is_one_of_them():
    assert DEFAULT_BLUEPRINT in available_blueprints(REPO_ROOT)


def test_an_unknown_type_is_rejected_by_name():
    with pytest.raises(InitError, match="unknown agent type 'graphql'"):
        validate_blueprint(REPO_ROOT, "graphql")


def test_the_error_lists_what_is_available():
    with pytest.raises(InitError, match="reflection"):
        validate_blueprint(REPO_ROOT, "nope")


@pytest.mark.parametrize("name", ["minimal", "reflection", "tool_loop"])
def test_every_blueprint_parses(name):
    """A blueprint that does not compile is a project that will not start."""
    source = (BLUEPRINTS / name / "builder.py").read_text(encoding="utf-8")

    ast.parse(source)


@pytest.mark.parametrize("name", ["minimal", "reflection", "tool_loop"])
def test_every_blueprint_exposes_build_graph(name):
    """`Agent` calls `build_graph(config, tools, checkpointer=...)` for all of them."""
    tree = ast.parse((BLUEPRINTS / name / "builder.py").read_text(encoding="utf-8"))
    functions = {
        node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)
    }

    assert "build_graph" in functions, f"{name} has no build_graph"
    args = [arg.arg for arg in functions["build_graph"].args.args]
    assert args[:3] == ["config", "tools", "checkpointer"], (
        f"{name}'s build_graph signature is {args}; Agent calls it positionally"
    )


@pytest.mark.parametrize("name", ["minimal", "reflection", "tool_loop"])
def test_every_blueprint_accepts_the_agent_composition_root_contract(name):
    """`Agent.__init__` calls `build_graph` with `policy=` and `tool_choice=`.

    This is the exact contract every blueprint must honour: whichever shape
    `make init` copies into `src/<package>/infrastructure/graph/builder.py`
    becomes the module `Agent` imports and calls unconditionally with those
    keyword arguments. A blueprint whose `build_graph()` cannot accept them
    raises `TypeError` the moment a generated project is instantiated — the
    exact regression this test catches, for all three shapes at once so a
    future change to `Agent`'s call cannot silently break just one of them.
    """
    build_graph = _load_blueprint_build_graph(name)

    with patch(
        "langchain_agent.infrastructure.graph.nodes.build_llm"
    ) as mock_build_llm:
        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        mock_build_llm.return_value = mock_llm

        # Mirrors `Agent.__init__`'s call exactly: positional config/tools,
        # keyword checkpointer/policy/tool_choice.
        graph = build_graph(
            AgentConfig(openai_api_key="test-key"),
            [],
            checkpointer=None,
            policy=None,
            tool_choice=None,
        )

    assert hasattr(graph, "invoke")
    assert hasattr(graph, "stream")


@pytest.mark.parametrize("name", ["minimal", "reflection", "tool_loop"])
def test_every_blueprint_declares_the_keyword_only_di_parameters(name):
    """`policy`, `facts_from_state`, and `tool_choice` must be keyword-only.

    A positional-only or required version of any of these would still break
    `Agent`, which always passes them by keyword and never assumes a
    blueprint needs them positionally.
    """
    build_graph = _load_blueprint_build_graph(name)
    signature = inspect.signature(build_graph)

    for keyword in ("policy", "facts_from_state", "tool_choice"):
        parameter = signature.parameters.get(keyword)
        assert parameter is not None, f"{name}'s build_graph is missing {keyword!r}"
        assert parameter.kind == inspect.Parameter.KEYWORD_ONLY, (
            f"{name}'s build_graph must accept {keyword!r} as keyword-only"
        )
        assert parameter.default is None


@pytest.mark.parametrize("name", ["minimal", "reflection", "tool_loop"])
def test_every_blueprint_keeps_the_escalation_branch(name):
    """A truncated or refused turn is not an answer, whatever the agent's shape."""
    source = (BLUEPRINTS / name / "builder.py").read_text(encoding="utf-8")

    assert "escalate" in source, f"{name} drops escalation"


def test_the_reflection_blueprint_matches_the_shipped_builder():
    """`TYPE=reflection` must reproduce exactly what the template ships today."""
    blueprint = (BLUEPRINTS / "reflection" / "builder.py").read_text(encoding="utf-8")
    shipped = (
        REPO_ROOT
        / "src"
        / "langchain_agent"
        / "infrastructure"
        / "graph"
        / "builder.py"
    ).read_text(encoding="utf-8")

    assert blueprint == shipped, (
        "blueprints/reflection/builder.py has drifted from the shipped builder; "
        "copy the shipped one over it"
    )


def test_the_blueprint_readme_documents_each_shape():
    readme = (BLUEPRINTS / "README.md").read_text(encoding="utf-8")

    for name in available_blueprints(REPO_ROOT):
        assert f"`{name}`" in readme, f"{name} is undocumented in blueprints/README.md"


def test_every_study_material_path_exists():
    """A stale entry silently stops deleting what it was meant to delete."""
    missing = [
        relative for relative in STUDY_MATERIAL if not (REPO_ROOT / relative).exists()
    ]

    assert not missing, f"STUDY_MATERIAL names paths that are gone: {missing}"


def test_no_study_material_lives_under_src():
    """Anything under src/ is renamed into the project; study material must not be."""
    inside = [rel for rel in STUDY_MATERIAL if rel.startswith("src/")]

    assert not inside, (
        f"Study material inside src/ would be renamed, not removed: {inside}"
    )


def test_the_agent_code_does_not_import_the_study_material():
    """The dependency runs one way: learning reads the agent, never the reverse."""
    offenders = []
    for path in (REPO_ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            module = getattr(node, "module", None)
            if (
                isinstance(node, ast.ImportFrom)
                and module
                and (module == "learning" or module.startswith("learning."))
            ):
                offenders.append(str(path.relative_to(REPO_ROOT)))

    assert not offenders, (
        f"These would break after `make init` deletes learning/: {offenders}"
    )


class TestOptionalFeatures:
    """`make init` leaves the inspector and runtime skills out unless asked.

    The lists are paths in this repository. A renamed or moved file would make
    a list silently stop matching, and a new project would then carry half a
    feature, so every path is checked to exist here.
    """

    @pytest.mark.parametrize(
        ("feature", "relative"),
        [(name, path) for name, paths in OPTIONAL_FEATURES.items() for path in paths]
        + [
            ("+".join(names), path)
            for names, paths in COMBINED_FEATURE_PATHS.items()
            for path in paths
        ],
    )
    def test_every_listed_path_exists(self, feature, relative):
        assert (REPO_ROOT / relative).exists(), f"{feature}: {relative} is gone"

    def test_combinations_name_only_known_features(self):
        for names in COMBINED_FEATURE_PATHS:
            assert set(names) <= set(OPTIONAL_FEATURES), names
            assert len(names) > 1, f"{names}: one feature is not a combination"

    def test_nothing_is_kept_by_default(self):
        assert parse_features("") == frozenset()
        assert parse_features("none") == frozenset()

    def test_skills_brings_the_inspector_it_records_through(self):
        assert parse_features("skills") == {"skills", "inspector"}
        assert FEATURE_REQUIRES["skills"] == ("inspector",)

    def test_names_are_forgiving_about_case_and_separators(self):
        assert parse_features(" Inspector , SKILLS ") == {"skills", "inspector"}

    def test_an_unknown_feature_is_refused_by_name(self):
        with pytest.raises(InitError, match="scheduler"):
            parse_features("inspector,scheduler")

    @staticmethod
    def _tree(tmp_path):
        for paths in [*OPTIONAL_FEATURES.values(), *COMBINED_FEATURE_PATHS.values()]:
            for relative in paths:
                target = tmp_path / relative
                if "." in target.name:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("x")
                else:
                    target.mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_by_default_every_feature_is_removed(self, tmp_path):
        root = self._tree(tmp_path)

        remove_optional_features(root, frozenset(), dry_run=False)

        for paths in [*OPTIONAL_FEATURES.values(), *COMBINED_FEATURE_PATHS.values()]:
            assert not any((root / relative).exists() for relative in paths)

    def test_browser_alone_drops_what_needs_skills_too(self, tmp_path):
        root = self._tree(tmp_path)
        combined = COMBINED_FEATURE_PATHS[("browser", "skills")]

        remove_optional_features(root, parse_features("browser"), dry_run=False)

        assert all((root / p).exists() for p in OPTIONAL_FEATURES["browser"])
        assert not any((root / p).exists() for p in OPTIONAL_FEATURES["skills"])
        assert not any((root / p).exists() for p in combined)

    def test_browser_and_skills_together_keep_the_combination(self, tmp_path):
        root = self._tree(tmp_path)
        keep = parse_features("skills,browser")

        remove_optional_features(root, keep, dry_run=False)

        assert keep == {"skills", "inspector", "browser"}
        for names, paths in COMBINED_FEATURE_PATHS.items():
            assert all((root / p).exists() for p in paths), names

    def test_a_kept_feature_is_left_whole(self, tmp_path):
        root = self._tree(tmp_path)

        remove_optional_features(root, parse_features("inspector"), dry_run=False)

        assert all((root / p).exists() for p in OPTIONAL_FEATURES["inspector"])
        assert not any((root / p).exists() for p in OPTIONAL_FEATURES["skills"])

    def test_a_dry_run_removes_nothing(self, tmp_path):
        root = self._tree(tmp_path)

        remove_optional_features(root, frozenset(), dry_run=True)

        assert all((root / p).exists() for p in OPTIONAL_FEATURES["skills"])

    def test_no_default_module_imports_an_optional_one(self):
        """Otherwise leaving a feature out would break a project at import."""
        removable = [
            path
            for paths in OPTIONAL_FEATURES.values()
            for path in paths
            if path.startswith("src/")
        ]
        modules = {
            path.removeprefix("src/").removesuffix(".py").replace("/", ".")
            for path in removable
        }
        offenders = []
        for source in (REPO_ROOT / "src" / "langchain_agent").rglob("*.py"):
            relative = source.relative_to(REPO_ROOT).as_posix()
            if "skills_sync" in relative or any(
                relative == p or relative.startswith(p + "/") for p in removable
            ):
                continue
            for node in ast.walk(ast.parse(source.read_text())):
                if isinstance(node, ast.ImportFrom) and node.module:
                    hit = any(
                        node.module == m or node.module.startswith(m + ".")
                        for m in modules
                    )
                    lazy = node.col_offset > 0
                    if hit and not lazy:
                        offenders.append(f"{relative} imports {node.module}")
        assert offenders == []


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def _feature_modules(paths: tuple[str, ...]) -> set[str]:
    """Importable names a feature provides: package modules and example stems."""
    names: set[str] = set()
    for relative in paths:
        if relative.startswith("src/"):
            names.add(
                relative.removeprefix("src/").removesuffix(".py").replace("/", ".")
            )
        elif relative.startswith("examples/") and relative.endswith(".py"):
            names.add(Path(relative).stem)
    return names


def _python_files(paths: tuple[str, ...]) -> list[Path]:
    files: list[Path] = []
    for relative in paths:
        path = REPO_ROOT / relative
        files.extend(sorted(path.rglob("*.py")) if path.is_dir() else [path])
    return [file for file in files if file.suffix == ".py"]


@pytest.mark.parametrize("feature", sorted(OPTIONAL_FEATURES))
def test_a_feature_imports_no_optional_feature_it_does_not_require(feature):
    """`WITH=browser` without `skills` must not ship a file importing skills code.

    A feature may use the features it requires (`FEATURE_REQUIRES`) and the
    default modules. Anything spanning two features belongs in
    `COMBINED_FEATURE_PATHS`, which is removed unless both are kept.
    """
    allowed = {feature, *FEATURE_REQUIRES.get(feature, ())}
    foreign = set().union(
        *(
            _feature_modules(paths)
            for name, paths in OPTIONAL_FEATURES.items()
            if name not in allowed
        )
    )
    offenders = [
        f"{file.relative_to(REPO_ROOT)} imports {module}"
        for file in _python_files(OPTIONAL_FEATURES[feature])
        for module in _imported_modules(file)
        if any(module == name or module.startswith(name + ".") for name in foreign)
    ]

    assert offenders == []
