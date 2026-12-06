"""Tests for ``make graph-export`` (``interface/cli/graph_export.py``).

The diagrams in ``docs/architecture/agent-graphs.md`` are read from compiled
graphs, never drawn by hand, so the first test here is the drift gate: the
committed file must equal what the code compiles today. The rest pin the
exporter's own behaviour — discovery, determinism, the ``--check`` exit code —
and the one Mermaid trap the renderer exists to avoid: a node id of ``end``.

This file travels to projects created by ``make init``, which deletes
``blueprints/``; the tests that need the blueprints skip there rather than fail.
"""

from __future__ import annotations

import re

import pytest

from langchain_agent.domain.execution.topology import GraphEdge, GraphTopology
from langchain_agent.infrastructure.graph.builder import build_graph
from langchain_agent.interface.cli import graph_export

HAS_BLUEPRINTS = graph_export.BLUEPRINTS_DIR.is_dir()

requires_blueprints = pytest.mark.skipif(
    not HAS_BLUEPRINTS,
    reason=(
        "blueprints/ is absent (a project created by `make init`); the committed "
        "diagrams describe the template's blueprints until `make graph-export` runs"
    ),
)

# A Mermaid node line (`id[label]`, `id((label))`) or edge line (`a --> b`,
# `a -.-> b`), as `GraphTopology.to_mermaid` renders them.
_NODE_LINE = re.compile(r"^\s+(?P<id>[^\s\[(]+)(?:\[|\(\()")
_EDGE_LINE = re.compile(r"^\s+(?P<source>\S+) (?:-->|-\.->) (?P<target>\S+)$")
_MERMAID_RESERVED = {"end", "graph", "subgraph", "flowchart"}


def _mermaid_ids(mermaid: str) -> set[str]:
    ids: set[str] = set()
    for line in mermaid.splitlines()[1:]:  # skip the `flowchart TD` header
        if edge := _EDGE_LINE.match(line):
            ids.update((edge["source"], edge["target"]))
        elif node := _NODE_LINE.match(line):
            ids.add(node["id"])
    return ids


def _reflection_topology() -> GraphTopology:
    """The reflection shape: from its blueprint, or from the installed graph."""
    if HAS_BLUEPRINTS:
        factory = graph_export.discover_shapes()["reflection"]
    else:
        factory = build_graph
    topology = graph_export.topology_for(factory)
    if "reflect" not in topology.nodes:
        pytest.skip("the installed graph is not the reflection shape")
    return topology


# ---------------------------------------------------------------------------
# The drift gate
# ---------------------------------------------------------------------------


@requires_blueprints
def test_the_committed_diagrams_match_the_compiled_graphs():
    """A node added to a builder must show up in the docs, or this fails."""
    committed = graph_export.DEFAULT_OUTPUT
    assert committed.is_file(), (
        f"{committed} is missing; run `make graph-export` to generate it"
    )

    assert committed.read_text(encoding="utf-8") == graph_export.build_document(), (
        f"{committed.name} is out of date with the compiled graphs; "
        "run `make graph-export` and commit the result"
    )


# ---------------------------------------------------------------------------
# discover_shapes
# ---------------------------------------------------------------------------


def test_without_blueprints_the_installed_graph_is_exported(tmp_path):
    """A generated project has no blueprints/; it documents what it installed."""
    shapes = graph_export.discover_shapes(tmp_path / "nope")

    assert shapes == {"agent": build_graph}


@requires_blueprints
def test_every_blueprint_is_discovered_in_the_documented_order():
    assert list(graph_export.discover_shapes()) == list(graph_export.SHAPE_ORDER)


def test_unknown_blueprints_follow_the_known_ones_alphabetically(tmp_path):
    """A derived shape is exported too, after the three the template ships."""
    for name in ("zeta", "reflection", "alpha"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "builder.py").write_text(
            f"def build_graph(*args, **kwargs):\n    return {name!r}\n",
            encoding="utf-8",
        )
    (tmp_path / "README.md").write_text("not a blueprint\n", encoding="utf-8")

    shapes = graph_export.discover_shapes(tmp_path)

    assert list(shapes) == ["reflection", "alpha", "zeta"]
    assert shapes["alpha"]() == "alpha"


# ---------------------------------------------------------------------------
# render_document
# ---------------------------------------------------------------------------


def _toy_topologies() -> dict[str, GraphTopology]:
    one = GraphTopology(
        nodes=("__start__", "work", "__end__"),
        edges=(
            GraphEdge(source="__start__", target="work"),
            GraphEdge(source="work", target="__end__", conditional=True),
        ),
    )
    two = GraphTopology(
        nodes=("__start__", "__end__"),
        edges=(GraphEdge(source="__start__", target="__end__"),),
    )
    return {"one": one, "two": two}


def test_render_document_is_deterministic():
    """Same graphs in, byte-identical document out — or the drift gate flaps."""
    first = graph_export.render_document(_toy_topologies())
    second = graph_export.render_document(_toy_topologies())

    assert first == second


def test_render_document_has_one_mermaid_block_and_edge_table_per_shape():
    topologies = _toy_topologies()

    document = graph_export.render_document(topologies)

    assert document.count("```mermaid") == len(topologies)
    for name, topology in topologies.items():
        assert f"## `{name}`" in document
        assert f"`{topology.fingerprint}`" in document
    assert "| `work` | `__end__` | conditional |" in document
    assert "| `__start__` | `work` | fixed |" in document
    assert "GENERATED by `make graph-export`" in document


def test_the_real_document_has_one_mermaid_block_per_shape():
    shapes = graph_export.discover_shapes()

    document = graph_export.build_document()

    assert document.count("```mermaid") == len(shapes)
    assert document == graph_export.build_document()


# ---------------------------------------------------------------------------
# main --check / write
# ---------------------------------------------------------------------------


def test_check_fails_when_the_output_is_missing(tmp_path, capsys):
    output = tmp_path / "agent-graphs.md"

    assert graph_export.main(["--check", "--output", str(output)]) == 1
    assert "out of date" in capsys.readouterr().err
    assert not output.exists(), "--check must never write"


def test_check_fails_when_the_output_is_stale(tmp_path):
    output = tmp_path / "agent-graphs.md"
    output.write_text("# hand-drawn and wrong\n", encoding="utf-8")

    assert graph_export.main(["--check", "--output", str(output)]) == 1
    assert output.read_text(encoding="utf-8") == "# hand-drawn and wrong\n"


def test_writing_then_checking_round_trips(tmp_path, capsys):
    """``make graph-export`` then ``CHECK=1`` is green — the documented loop."""
    output = tmp_path / "nested" / "dir" / "agent-graphs.md"

    assert graph_export.main(["--output", str(output)]) == 0
    assert output.read_text(encoding="utf-8") == graph_export.build_document()

    assert graph_export.main(["--check", "--output", str(output)]) == 0
    assert "matches the compiled graphs" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# The reflection topology and Mermaid safety
# ---------------------------------------------------------------------------


def test_the_reflection_topology_has_its_load_bearing_edges():
    """The tool loop, the way back from tools, and the critic's exit."""
    edges = {(e.source, e.target): e.conditional for e in _reflection_topology().edges}

    assert edges[("llm_call", "tools")] is True
    assert edges[("tools", "llm_call")] is False
    assert edges[("reflect", "__end__")] is True


def test_no_exported_diagram_uses_a_reserved_mermaid_id():
    """``__end__`` stripped of underscores is ``end``, which breaks Mermaid."""
    for name, factory in graph_export.discover_shapes().items():
        ids = _mermaid_ids(graph_export.topology_for(factory).to_mermaid())

        assert ids, f"{name}: no node ids parsed from the diagram"
        assert not ids & _MERMAID_RESERVED, f"{name}: reserved id in {sorted(ids)}"
        assert "END" in ids


def test_a_node_literally_named_end_is_renamed():
    """Not only the terminal: a user node called ``end`` is made safe too."""
    topology = GraphTopology(
        nodes=("__start__", "end", "_graph_", "__end__"),
        edges=(
            GraphEdge(source="__start__", target="end"),
            GraphEdge(source="end", target="_graph_"),
            GraphEdge(source="_graph_", target="__end__", conditional=True),
        ),
    )

    mermaid = topology.to_mermaid()

    assert _mermaid_ids(mermaid) == {"START", "node_end", "node_graph", "END"}
    assert "    node_end[end]" in mermaid
    assert "    node_graph -.-> END" in mermaid
