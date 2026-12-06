"""Application layer: use cases, orchestration, and the ports they depend on.

Import rule
-----------
May import: ``agent_starter_demo.domain``, ``agent_starter_demo.config``, the standard
library, ``pydantic``, and ``langchain_core`` message types.

May NOT import: ``agent_starter_demo.infrastructure``, ``agent_starter_demo.interface``,
LangGraph, Langfuse, FastAPI, or any provider SDK. Use cases depend on the
protocols declared in ``agent_starter_demo.application.ports``; the composition root
(``agent_starter_demo.agent``) is what binds those protocols to concrete adapters.

``langchain_core`` is allowed on purpose: building domain message value objects
to keep it out would cost more code than it protects. The allowance is explicit
in ``tests/test_architecture_boundaries.py`` rather than implicit.
"""
