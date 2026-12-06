"""The composition root.

:class:`Agent` is the single public entry point, and the one place in the
package allowed to bind the protocols in
:mod:`agent_starter_demo.application.ports` to concrete infrastructure adapters.
Everything it delegates to — :class:`~agent_starter_demo.application.agent_service.AgentService`
— is framework-free and constructor-injected.

Keeping this class at its original path and with its original signature is
deliberate: ``from agent_starter_demo import Agent`` and ``Agent()`` still work
exactly as before, so the layering cost nobody a single import change.

Example - basic invocation
--------------------------
::

    from agent_starter_demo.agent import Agent

    agent = Agent()
    answer = agent.run("What is the Eiffel Tower?")
    print(answer)

Example - streaming
-------------------
::

    for chunk in agent.stream("Tell me about Python programming"):
        print(chunk, end="", flush=True)

Example - injecting a fake for tests
------------------------------------
::

    from agent_starter_demo.application.agent_service import AgentService

    agent = Agent(service=AgentService(fake_graph, tracer=NullTracer(), ...))
"""

import logging
from collections.abc import Generator
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from agent_starter_demo.application.agent_service import AgentRunResult, AgentService
from agent_starter_demo.application.capability_service import (
    CapabilityRegistry,
    build_default_registry,
)
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.service_contract import (
    CapabilityRequest,
    CapabilitySpec,
    ServiceManifest,
)
from agent_starter_demo.domain.tools.errors import ToolResultEnvelope
from agent_starter_demo.infrastructure.conversation import LangGraphConversationStore
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.graph.checkpointing import build_checkpointer
from agent_starter_demo.infrastructure.observability import LangfuseTracer

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agent_starter_demo.application.capability_service import CapabilityHandler
    from agent_starter_demo.domain.policy.preconditions import PolicyEngine
    from agent_starter_demo.domain.tools.choice import ToolChoice


def build_capability_registry(
    service: AgentService, config: AgentConfig
) -> CapabilityRegistry:
    """Build what this deployment offers the network. **The seam to edit.**

    A derived agent — ``trello-agent``, ``github-agent`` — registers its own
    capabilities here, in the composition root, which is where binding belongs.

    There is no plugin loader, no entry-point scan and no import hook driven by
    an environment variable. This repository is a template you clone, so the
    honest extension point is one clearly-marked function::

        registry = build_default_registry(service, name=..., version=...)
        register_trello_capabilities(registry, TrelloClient(config.trello_token))
        return registry

    Delete ``ANSWER_QUESTION`` from the default registry if free-form questions
    are not part of what your agent offers.
    """
    return build_default_registry(
        service,
        name=config.agent_slug,
        version=config.agent_version,
        description=config.agent_description,
        metadata=tuple(sorted(config.agent_metadata.items())),
    )


class Agent:
    """Thin composition root over the compiled LangGraph graph.

    Parameters
    ----------
    config:
        Optional :class:`~agent_starter_demo.config.AgentConfig`. A default
        instance is created if *None* is provided.
    tools:
        Optional list of LangChain tools. Falls back to the process-wide tool
        registry when omitted.
    policy:
        Optional :class:`~agent_starter_demo.domain.policy.preconditions.PolicyEngine`.
        With one, a tool call it denies is never executed — the guarantee a
        prompt cannot give. Without one the tool node runs unguarded.
    tool_choice:
        Optional :class:`~agent_starter_demo.domain.tools.choice.ToolChoice`. Use
        ``ToolChoice.any_tool()`` when a tool call is required (structured
        output), or ``ToolChoice.forced(name)`` for a mandatory first step.
    service:
        Optional pre-built :class:`AgentService`, for tests that want to inject
        a fake graph or tracer. Normally left unset.
    capabilities:
        Optional pre-built
        :class:`~agent_starter_demo.application.capability_service.CapabilityRegistry`.
        Defaults to :func:`build_capability_registry`, which is the seam a
        derived agent edits.
    """

    def __init__(
        self,
        config: AgentConfig | None = None,
        tools: list[Any] | None = None,
        *,
        policy: "PolicyEngine | None" = None,
        tool_choice: "ToolChoice | None" = None,
        service: AgentService | None = None,
        capabilities: CapabilityRegistry | None = None,
    ) -> None:
        self._config = config or AgentConfig()
        # The checkpointer is what makes a thread_id mean something. Without one
        # the graph keeps no state, so every turn starts from an empty
        # transcript regardless of what identifier the caller passes.
        checkpointer = build_checkpointer(
            self._config.checkpointer, sqlite_path=self._config.checkpointer_path
        )
        self._graph = build_graph(
            self._config,
            tools,
            checkpointer=checkpointer,
            policy=policy,
            tool_choice=tool_choice,
        )
        self._session_id = str(uuid4())
        self._conversation = (
            LangGraphConversationStore(self._graph)
            if checkpointer is not None
            else None
        )
        self._service = service or AgentService(
            self._graph_runner(),
            tracer=LangfuseTracer(self._config),
            agent_name=self._config.agent_name,
            max_iterations=self._config.max_iterations,
            session_id=self._session_id,
            conversation=self._conversation,
        )
        self._capabilities = capabilities or build_capability_registry(
            self._service, self._config
        )

    def _graph_runner(self) -> Any:
        """The graph as the service runs it: recorded when the inspector is on.

        Imported lazily so an agent with the inspector off loads none of it.
        The conversation store keeps the bare graph: reading history is not a
        run and must not appear in the inspector as one.
        """
        if not self._config.inspector_enabled:
            return self._graph
        try:
            from agent_starter_demo.infrastructure.inspector import (
                build_recording_runner,
            )
        except ImportError as exc:
            raise RuntimeError(
                "INSPECTOR_ENABLED is set, but this checkout does not include "
                "the inspector: the package "
                "`agent_starter_demo.infrastructure.inspector` is missing. "
                "Restore it, or unset INSPECTOR_ENABLED."
            ) from exc

        return build_recording_runner(
            self._graph, self._config, session_id=self._session_id
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, question: str, *, thread_id: str | None = None) -> AgentRunResult:
        """Run the agent synchronously and return the final answer.

        Passing ``thread_id`` continues that conversation. Omitting it keeps the
        original stateless behaviour, so every existing caller is unaffected.

        The result is a plain string that also carries ``escalated`` and
        ``stop_reason``, so a truncated or refused turn is detectable instead of
        being presented as a complete answer.
        """
        return self._service.run(question, thread_id=thread_id)

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        """Branch a conversation and return the new thread id.

        Raises:
            RuntimeError: if ``CHECKPOINTER=none`` left this agent stateless.
        """
        return self._service.fork(thread_id, checkpoint_id=checkpoint_id)

    def history(self, thread_id: str) -> list[Any]:
        """Return a thread's messages; empty when the agent is stateless."""
        return self._service.history(thread_id)

    def stream(self, question: str) -> Generator[str, None, None]:
        """Stream agent output token-by-token."""
        yield from self._service.stream(question)

    # ------------------------------------------------------------------
    # The service contract, shared by HTTP, the CLI and (eventually) MCP
    # ------------------------------------------------------------------

    def manifest(self) -> ServiceManifest:
        """What this agent tells the network it can do.

        Served by ``GET /capabilities`` and by ``GET /.well-known/agent.json``,
        printed by ``--list-capabilities``. One source, so no two transports can
        advertise different things.
        """
        return self._capabilities.manifest()

    def invoke(self, request: CapabilityRequest) -> ToolResultEnvelope:
        """Run one capability by name.

        Raises:
            UnknownCapabilityError: the capability is not in the manifest.
            CapabilityArgumentError: the arguments do not match its declaration.
        """
        return self._capabilities.invoke(request)

    def register_capability(
        self, spec: CapabilitySpec, handler: "CapabilityHandler"
    ) -> None:
        """Add a capability after construction.

        Useful when a handler needs the agent itself — a capability that calls
        ``self.run`` cannot be registered inside ``build_capability_registry``,
        which runs before the agent exists.
        """
        self._capabilities.register(spec, handler)

    def get_graph_image(self) -> bytes | None:
        """Return a PNG image of the compiled graph.

        A LangGraph debug affordance, not a use case, which is why it stays on
        the composition root rather than moving into the service. Returns
        ``None`` silently when rendering is unavailable.
        """
        try:
            return self._graph.get_graph().draw_mermaid_png()
        except Exception as exc:
            logger.warning("Could not render graph image: %s", exc)
            return None


__all__ = ["Agent", "build_capability_registry"]
