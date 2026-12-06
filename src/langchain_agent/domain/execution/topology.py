"""A graph's shape as a value: nodes, edges, and a stable fingerprint.

The topology is read from the *compiled* graph (see
``infrastructure/graph/topology.py``), never written by hand, so a diagram
rendered from it cannot describe a graph that does not exist. The fingerprint
is what an execution event calls ``graph_version``: two runs with the same
fingerprint ran the same shape, whatever the code around it looked like.
"""

from __future__ import annotations

import hashlib
import json
from typing import Final

from pydantic import BaseModel, ConfigDict

START_NODE: Final = "__start__"
END_NODE: Final = "__end__"

_TERMINALS: Final[dict[str, str]] = {START_NODE: "START", END_NODE: "END"}


class GraphEdge(BaseModel):
    """One edge. ``conditional`` edges are chosen at runtime by a router."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    conditional: bool = False


class GraphTopology(BaseModel):
    """The nodes and edges of one compiled graph."""

    model_config = ConfigDict(frozen=True)

    nodes: tuple[str, ...]
    edges: tuple[GraphEdge, ...]

    @property
    def fingerprint(self) -> str:
        """A short, order-independent hash of the shape.

        Sorted before hashing so that a framework that happens to list nodes in
        a different order does not mint a new graph version.
        """
        canonical = {
            "nodes": sorted(self.nodes),
            "edges": sorted(
                [edge.source, edge.target, edge.conditional] for edge in self.edges
            ),
        }
        digest = hashlib.sha256(
            json.dumps(canonical, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return digest[:12]

    def has_edge(self, source: str, target: str) -> bool:
        """True when the graph can move from ``source`` to ``target``."""
        return any(e.source == source and e.target == target for e in self.edges)

    def to_mermaid(self) -> str:
        """Render as a Mermaid flowchart, deterministically.

        Rendered here rather than by LangGraph's ``draw_mermaid`` so the output
        depends only on the topology: a generated diagram changes when the graph
        changes, not when a framework release restyles its renderer.
        Conditional edges are dotted, matching LangGraph's own convention.
        """
        lines = ["flowchart TD"]
        for node in self.nodes:
            if node in _TERMINALS:
                lines.append(f"    {_mermaid_id(node)}(({_TERMINALS[node]}))")
            else:
                lines.append(f"    {_mermaid_id(node)}[{node}]")
        for edge in self.edges:
            arrow = "-.->" if edge.conditional else "-->"
            lines.append(
                f"    {_mermaid_id(edge.source)} {arrow} {_mermaid_id(edge.target)}"
            )
        return "\n".join(lines) + "\n"


# Lower-case words Mermaid's flowchart grammar reserves. A node literally named
# `end` breaks the whole diagram, which is the trap LangGraph's `__end__` walks
# straight into once its underscores are stripped.
_MERMAID_RESERVED: Final = frozenset({"end", "graph", "subgraph", "flowchart"})


def _mermaid_id(node: str) -> str:
    """A Mermaid-safe id: terminals upper-cased, reserved words prefixed."""
    if node in _TERMINALS:
        return _TERMINALS[node]
    safe = node.strip("_") or node
    return f"node_{safe}" if safe.lower() in _MERMAID_RESERVED else safe


__all__ = ["END_NODE", "START_NODE", "GraphEdge", "GraphTopology"]
