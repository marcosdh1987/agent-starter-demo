"""Infrastructure layer: frameworks, SDKs, network and process-level state.

Import rule
-----------
May import: ``agent_starter_demo.domain``, ``agent_starter_demo.application``,
``agent_starter_demo.config``, and any third-party framework.

May NOT import: ``agent_starter_demo.interface``.

The dividing line is deliberately simple and worth stating plainly, because it
is the one readers of this template will apply to their own code:

    if it imports the framework, it is infrastructure.

That is why ``infrastructure/graph/state.py`` lives here rather than in
``domain/``: ``AgentState.messages`` is annotated with LangGraph's ``add_messages``
reducer, so the type cannot exist without LangGraph. Re-implementing the reducer
to "purify" it would be strictly worse than admitting where it belongs.
"""
