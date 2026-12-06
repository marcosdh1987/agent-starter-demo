"""langchain_agent - reusable LangChain/LangGraph agent template.

Quick start
-----------
::

    from langchain_agent import Agent

    agent = Agent()
    print(agent.run("What is the capital of France?"))

Layers
------
- :mod:`langchain_agent.domain`         - entities, pure rules, deterministic
  workflows, the model catalog and prompt content. Imports nothing but the
  standard library and Pydantic.
- :mod:`langchain_agent.application`    - use cases and the ports they depend on.
- :mod:`langchain_agent.infrastructure` - LangGraph, provider SDKs, Langfuse,
  tools, prompt loading.
- :mod:`langchain_agent.interface`      - HTTP API and CLI.

Two modules sit outside the layering on purpose:

- :mod:`langchain_agent.config` is a shared kernel — every layer may import it,
  it imports nothing from the package.
- :mod:`langchain_agent.agent` is the composition root, where the ports get
  bound to concrete adapters.

The rules are stated in ``.github/domain-boundaries.md`` and enforced by
``tests/test_architecture_boundaries.py``.
"""

from langchain_agent.agent import Agent
from langchain_agent.config import AgentConfig

__all__ = ["Agent", "AgentConfig"]
