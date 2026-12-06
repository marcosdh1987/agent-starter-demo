"""Application layer: use cases, orchestration, and the ports they depend on.

Import rule
-----------
May import: ``langchain_agent.domain``, ``langchain_agent.config``, the standard
library, ``pydantic``, and ``langchain_core`` message types.

May NOT import: ``langchain_agent.infrastructure``, ``langchain_agent.interface``,
LangGraph, Langfuse, FastAPI, or any provider SDK. Use cases depend on the
protocols declared in ``langchain_agent.application.ports``; the composition root
(``langchain_agent.agent``) is what binds those protocols to concrete adapters.

``langchain_core`` is allowed on purpose: building domain message value objects
to keep it out would cost more code than it protects. The allowance is explicit
in ``tests/test_architecture_boundaries.py`` rather than implicit.
"""
