"""Read a compiled LangGraph graph's shape into a framework-free value.

The one place that knows how LangGraph exposes nodes and edges. Graph export,
the Studio doctor and the local inspector all go through here, so all three
describe the graph that was actually compiled rather than a hand-drawn copy.
"""

from __future__ import annotations

from typing import Any

from agent_starter_demo.domain.execution.topology import GraphEdge, GraphTopology


def topology_of(graph: Any) -> GraphTopology:
    """Return the topology of a compiled graph.

    ``graph.get_graph()`` is LangGraph's own introspection: the same view the
    Agent Server serves at ``/assistants/{id}/graph`` and Studio draws.
    """
    drawable = graph.get_graph()
    nodes = tuple(drawable.nodes)
    edges = tuple(
        GraphEdge(
            source=edge.source,
            target=edge.target,
            conditional=bool(edge.conditional),
        )
        for edge in drawable.edges
    )
    return GraphTopology(nodes=nodes, edges=edges)


__all__ = ["topology_of"]
