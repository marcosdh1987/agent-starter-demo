"""Domain layer: entities, value objects and core rules.

Import rule
-----------
May import: the standard library and ``pydantic``. Nothing else.

May NOT import: any other layer of this package (including
``agent_starter_demo.config``), LangChain, LangGraph, Langfuse, FastAPI, or any
provider SDK. Domain functions take primitives — ``max_iterations: int``, not an
``AgentConfig`` — and that is precisely what keeps this layer honest.

The rule is enforced mechanically by ``tests/test_architecture_boundaries.py``.
"""
