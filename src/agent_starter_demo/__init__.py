"""agent_starter_demo - reusable LangChain/LangGraph agent template.

Quick start
-----------
::

    from agent_starter_demo import Agent

    agent = Agent()
    print(agent.run("What is the capital of France?"))

Layers
------
- :mod:`agent_starter_demo.domain`         - entities, pure rules, deterministic
  workflows, the model catalog and prompt content. Imports nothing but the
  standard library and Pydantic.
- :mod:`agent_starter_demo.application`    - use cases and the ports they depend on.
- :mod:`agent_starter_demo.infrastructure` - LangGraph, provider SDKs, Langfuse,
  tools, prompt loading.
- :mod:`agent_starter_demo.interface`      - HTTP API and CLI.

Two modules sit outside the layering on purpose:

- :mod:`agent_starter_demo.config` is a shared kernel — every layer may import it,
  it imports nothing from the package.
- :mod:`agent_starter_demo.agent` is the composition root, where the ports get
  bound to concrete adapters.

The rules are stated in ``.github/domain-boundaries.md`` and enforced by
``tests/test_architecture_boundaries.py``.
"""

from agent_starter_demo.agent import Agent
from agent_starter_demo.config import AgentConfig

__all__ = ["Agent", "AgentConfig"]
