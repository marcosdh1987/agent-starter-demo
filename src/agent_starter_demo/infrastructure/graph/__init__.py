"""Graph package.

Exports the :func:`build_graph` factory and the :class:`AgentState` type.
"""

from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.graph.state import AgentState

__all__ = ["AgentState", "build_graph"]
