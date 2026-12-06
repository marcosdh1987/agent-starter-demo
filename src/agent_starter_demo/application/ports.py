"""Ports: the protocols the application layer depends on.

They all live in one file on purpose. A ``ports/`` package with one Protocol per
file is ceremony at this size, and the value of a port is that you can read the
whole contract surface at once.

``Protocol`` rather than ``ABC``: structural typing means existing objects
conform without a wrapper class. ``CompiledStateGraph`` satisfies
:class:`GraphRunner` and ``PromptLoader`` satisfies :class:`PromptRepository`
without either of them knowing this module exists.

Deliberately NOT ports
----------------------
- **Chat models and embeddings.** ``langchain_core.language_models.BaseChatModel``
  and ``langchain_core.embeddings.Embeddings`` are already vendor-neutral
  abstractions owned by a neutral package. Wrapping them buys no substitution and
  immediately breaks ``.bind_tools()``. If you need substitution, inject the
  factory: ``build_llm`` is already ``Callable[[AgentConfig], BaseChatModel]``.
- **The model catalog.** Abstracting a frozen tuple of frozen dataclasses is ritual.
- **``AgentConfig``.** It is a value object, not a collaborator.
- **An audit sink / workflow repository.** Zero implementations exist. A port
  with no implementations is speculative generality, which
  ``.github/architecture.md`` explicitly forbids.
- **The checkpointer.** Only ``build_graph`` touches it, and ``build_graph`` is
  infrastructure. :class:`ConversationStore` is the application-facing view of
  the same capability, and it is the one the use cases actually need.
- **The hook runner.** The decision is pure and lives in
  ``domain/policy/preconditions.py``; the execution is a LangGraph node. No
  application code sits between them, so there is nothing to invert.
- **The MCP client.** Already behind ``build_mcp_tools``, which yields LangChain
  tools — :class:`ToolProvider` covers them.
- **A capability handler.** ``Callable[[Mapping[str, Any]], ToolResultEnvelope]``,
  declared as a type alias in ``application/capability_service.py``. A port
  inverts a dependency on infrastructure; handlers are supplied *downward* by
  the composition root and the application never reaches for one it was not
  given, so there is nothing to invert. A one-method Protocol whose method is
  ``__call__`` is a type alias in costume.
- **A remote agent client.** ``RemoteAgentClient`` calls a peer's HTTP service
  contract from ``infrastructure/tools/remote_agent.py``, and — like the MCP
  client — surfaces as LangChain tools. No application use case calls a peer
  directly, so :class:`ToolProvider` covers this too.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from pydantic import BaseModel

    from agent_starter_demo.domain.batch.requests import (
        BatchRequest,
        BatchResultItem,
    )
    from agent_starter_demo.domain.evidence.confidence import (
        ReviewDecision,
        ReviewItem,
    )
    from agent_starter_demo.domain.extraction.schemas import ExtractionAttempt
    from agent_starter_demo.domain.orchestration.agents import (
        SubagentResult,
        SubagentTask,
    )


@runtime_checkable
class PromptRepository(Protocol):
    """A source of prompt text.

    Two genuinely different sources exist: Langfuse-backed
    (``infrastructure.prompts.loader.PromptLoader``) and static
    (``infrastructure.prompts.static.StaticPromptRepository``).
    """

    def get_prompt(self, name: str, fallback: str) -> str: ...

    def get_system_prompt(self) -> str: ...

    def get_reflection_prompt(self) -> str: ...


@runtime_checkable
class ToolProvider(Protocol):
    """A source of LangChain tools."""

    def get_tools(self) -> list[Any]: ...


@runtime_checkable
class Tracer(Protocol):
    """Run-level observability.

    Implementations must degrade gracefully: tracing is a side concern, so a
    misconfigured backend returns no callbacks rather than raising.
    """

    def build_callbacks(self) -> list[Any]: ...

    def build_run_config(
        self, *, agent_name: str, question: str, session_id: str
    ) -> dict[str, Any] | None: ...


@runtime_checkable
class GraphRunner(Protocol):
    """Anything that can execute the compiled agent graph.

    LangGraph's ``CompiledStateGraph`` satisfies this structurally, so no
    adapter class exists — this is the port that makes the application layer
    framework-free at a cost of zero adapter code.

    Two details are load-bearing and easy to get wrong:

    - The first parameter must be named ``input``. Mypy compares parameter
      *names* for structural conformance, and ``CompiledStateGraph.invoke``
      calls it ``input``.
    - ``config`` must be ``Any``. LangGraph declares it as ``RunnableConfig``, a
      TypedDict that ``dict[str, Any]`` is not assignable to.
    """

    def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]: ...

    def stream(
        self, input: dict[str, Any], config: Any = None
    ) -> Iterator[dict[str, Any]]: ...


@runtime_checkable
class ConversationStore(Protocol):
    """Durable multi-turn history, keyed by thread.

    This is the application-facing view of checkpointing. ``fork`` is the reason
    it is a port at all: branching a conversation to explore an alternative,
    without disturbing the original, is a use case rather than a storage detail.

    Messages are ``Any`` deliberately — they are ``langchain_core`` objects the
    application only passes through, never inspects.

    Two members are optional, and read with ``getattr`` rather than declared
    here so a store written against the four methods below still satisfies the
    protocol:

    - ``persists_runs`` (bool): the graph the store reads from writes every run
      to its thread by itself. ``AgentService`` then neither prepends the
      history to a run nor appends the exchange after it.
    - ``discard(thread_id)``: forget a thread. Called for the private thread of
      a run that was given no ``thread_id``.
    """

    def load(self, thread_id: str) -> list[Any]: ...

    def append(self, thread_id: str, messages: Sequence[Any]) -> None: ...

    def fork(self, thread_id: str, *, checkpoint_id: str | None = None) -> str: ...

    def checkpoints(self, thread_id: str) -> list[str]: ...


@runtime_checkable
class StructuredExtractor(Protocol):
    """Schema-conformant extraction.

    A schema violation is returned, not raised: the caller needs the errors in
    order to compose the retry feedback that might fix them.
    """

    def extract(
        self,
        *,
        instructions: str,
        document: str,
        schema: type[BaseModel],
    ) -> ExtractionAttempt: ...


@runtime_checkable
class SubagentRunner(Protocol):
    """Executes isolated subagent turns.

    ``run_parallel`` must spawn every task in one coordinator turn. Looping over
    ``run`` instead is the difference between a fan-out and a queue, and it is
    invisible in the results — which is why the fake in the tests asserts on the
    call itself.
    """

    def run(self, task: SubagentTask) -> SubagentResult: ...

    def run_parallel(self, tasks: Sequence[SubagentTask]) -> list[SubagentResult]: ...


@runtime_checkable
class BatchClient(Protocol):
    """The Message Batches API: half price, up to 24h, no tool loop."""

    def submit(self, requests: Sequence[BatchRequest]) -> str: ...

    def status(self, batch_id: str) -> str: ...

    def results(self, batch_id: str) -> Iterator[BatchResultItem]: ...


@runtime_checkable
class HumanReviewQueue(Protocol):
    """Where low-confidence fields and escalations wait for a person."""

    def enqueue(self, item: ReviewItem) -> str: ...

    def pending(self) -> list[ReviewItem]: ...

    def resolve(self, item_id: str, decision: ReviewDecision) -> None: ...


@runtime_checkable
class ScratchpadStore(Protocol):
    """Working notes that outlive the context window they were written in."""

    def write(self, key: str, content: str) -> None: ...

    def read(self, key: str) -> str | None: ...

    def keys(self) -> list[str]: ...


__all__ = [
    "BatchClient",
    "ConversationStore",
    "GraphRunner",
    "HumanReviewQueue",
    "PromptRepository",
    "ScratchpadStore",
    "StructuredExtractor",
    "SubagentRunner",
    "ToolProvider",
    "Tracer",
]
