"""Infrastructure layer: frameworks, SDKs, network and process-level state.

Import rule
-----------
May import: ``langchain_agent.domain``, ``langchain_agent.application``,
``langchain_agent.config``, and any third-party framework.

May NOT import: ``langchain_agent.interface``.

The dividing line is deliberately simple and worth stating plainly, because it
is the one readers of this template will apply to their own code:

    if it imports the framework, it is infrastructure.

That is why ``infrastructure/graph/state.py`` lives here rather than in
``domain/``: ``AgentState.messages`` is annotated with LangGraph's ``add_messages``
reducer, so the type cannot exist without LangGraph. Re-implementing the reducer
to "purify" it would be strictly worse than admitting where it belongs.
"""
