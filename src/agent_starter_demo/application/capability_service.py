"""Binding capabilities to handlers, and dispatching an invocation to one.

This is the use case behind ``GET /capabilities`` and ``POST /invoke``, and it
imports no framework — the same property that makes ``agent_service.py`` the
point of the layering exercise. HTTP, the CLI and (eventually) MCP are three
adapters over the one object defined here.

A handler is a plain callable::

    CapabilityHandler = Callable[[Mapping[str, Any]], ToolResultEnvelope]

and deliberately *not* a Protocol in ``ports.py``. A port exists to invert a
dependency on infrastructure; handlers are supplied downward by the composition
root, and the application never reaches for one it was not given. A one-method
Protocol whose method is ``__call__`` is a type alias in costume.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agent_starter_demo.domain.service_contract import (
    CapabilityRequest,
    CapabilitySpec,
    ServiceManifest,
)
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ToolResultEnvelope,
    categorise_exception,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_starter_demo.application.agent_service import AgentService

CapabilityHandler = Callable[["Mapping[str, Any]"], ToolResultEnvelope]
"""What a capability does. Takes validated arguments, returns an envelope."""


def envelope_from_error(
    exc: BaseException,
    *,
    attempted: str,
    default: ErrorCategory = ErrorCategory.BUSINESS,
    detail: dict[str, Any] | None = None,
) -> ToolResultEnvelope:
    """Turn a raised exception into the envelope every transport returns.

    One mapping, shared by HTTP, the CLI and the remote client, so a caller sees
    the same shape whether the failure happened locally or three hops away.
    """
    return ToolResultEnvelope.failed(
        str(exc) or exc.__class__.__name__,
        category=categorise_exception(exc, default=default),
        attempted=attempted,
        detail=detail or {},
    )


class CapabilityRegistry:
    """Binds capability specs to handlers and dispatches invocations.

    An object you construct and pass around, following ``ToolRegistry`` rather
    than the process-wide registry in ``infrastructure/tools/providers.py``:
    ambient state an import can rewrite is what makes a second instance in the
    same process behave unpredictably.
    """

    def __init__(
        self,
        *,
        name: str,
        version: str,
        description: str = "",
        metadata: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self._name = name
        self._version = version
        self._description = description
        self._metadata = metadata
        # A dict, so the manifest reports capabilities in registration order.
        self._handlers: dict[str, tuple[CapabilitySpec, CapabilityHandler]] = {}

    def register(self, spec: CapabilitySpec, handler: CapabilityHandler) -> None:
        """Add one capability.

        Raises:
            ValueError: if the name is already registered. Silently replacing a
                handler would make the manifest and the behaviour disagree in a
                way nothing downstream could detect.
        """
        if spec.name in self._handlers:
            raise ValueError(
                f"Capability '{spec.name}' is already registered on '{self._name}'."
            )
        self._handlers[spec.name] = (spec, handler)

    def capability(
        self,
        name: str,
        *,
        summary: str,
        required_arguments: tuple[str, ...] = (),
        optional_arguments: tuple[str, ...] = (),
    ) -> Callable[[CapabilityHandler], CapabilityHandler]:
        """Decorator form of :meth:`register`, for defining handlers inline."""

        def decorate(handler: CapabilityHandler) -> CapabilityHandler:
            self.register(
                CapabilitySpec(
                    name=name,
                    summary=summary,
                    required_arguments=required_arguments,
                    optional_arguments=optional_arguments,
                ),
                handler,
            )
            return handler

        return decorate

    def manifest(self) -> ServiceManifest:
        """What this service tells the network it can do."""
        return ServiceManifest(
            name=self._name,
            version=self._version,
            description=self._description,
            capabilities=tuple(spec for spec, _ in self._handlers.values()),
            metadata=self._metadata,
        )

    def invoke(self, request: CapabilityRequest) -> ToolResultEnvelope:
        """Run one capability.

        Routing failures *raise*; execution failures *return* an envelope. The
        split is deliberate: an unknown capability or a malformed argument set
        means the request never reached a handler, and a transport wants to say
        so distinctly — 404 and 422 rather than a 200 carrying an error body
        that looks like the capability itself failed. Transports that would
        rather have an envelope call :func:`envelope_from_error`.

        Raises:
            UnknownCapabilityError: the capability is not in the manifest.
            CapabilityArgumentError: the arguments do not match its declaration.
            TypeError: the handler returned something other than an envelope.
        """
        spec = self.manifest().find(request.capability)
        spec.validate_arguments(request.arguments)
        _, handler = self._handlers[request.capability]

        detail = {"request_id": request.request_id} if request.request_id else None
        try:
            result = handler(request.arguments)
        except Exception as exc:
            return envelope_from_error(exc, attempted=request.capability, detail=detail)

        if not isinstance(result, ToolResultEnvelope):
            # Loud in the template rather than silent in production: a handler
            # returning a bare string would serialise into a valid-looking
            # response that no caller could branch on.
            raise TypeError(
                f"Capability '{request.capability}' returned "
                f"{type(result).__name__}, not a ToolResultEnvelope."
            )
        return result


ANSWER_QUESTION = CapabilitySpec(
    name="answer_question",
    summary=(
        "Answer a natural-language question using the agent's tools and "
        "reflection loop."
    ),
    required_arguments=("question",),
    optional_arguments=("thread_id",),
)
"""The capability every agent built on this template has.

It is what makes a freshly cloned repository a working service: ``POST /invoke``
answers before anyone has written a handler. A derived agent adds its own
capabilities alongside it, and deletes this one if free-form questions are not
part of what it offers.
"""


def _answer_question_handler(service: AgentService) -> CapabilityHandler:
    """Wrap the agent use case as a capability handler."""

    def handle(arguments: Mapping[str, Any]) -> ToolResultEnvelope:
        result = service.run(
            str(arguments["question"]),
            thread_id=arguments.get("thread_id"),
        )
        # An escalated run stays OK, with the flag in `data`. `POST /chat`
        # already returns 200 with `escalated: true`, and two endpoints in one
        # process disagreeing about whether a truncated answer is an error is
        # worse than either choice. The requirement is that an incomplete
        # answer be *detectable*, and this is machine-readable.
        return ToolResultEnvelope.ok(
            str(result),
            {
                "answer": str(result),
                "escalated": bool(result.escalated),
                "stop_reason": result.stop_reason or None,
            },
        )

    return handle


def build_default_registry(
    service: AgentService,
    *,
    name: str,
    version: str,
    description: str = "",
    metadata: tuple[tuple[str, str], ...] = (),
) -> CapabilityRegistry:
    """Build the registry every agent starts with.

    Takes primitives rather than an ``AgentConfig``, matching
    ``AgentService.__init__``: reading configuration is the composition root's
    job, not a use case's.
    """
    registry = CapabilityRegistry(
        name=name,
        version=version,
        description=description,
        metadata=metadata,
    )
    registry.register(ANSWER_QUESTION, _answer_question_handler(service))
    return registry


__all__ = [
    "ANSWER_QUESTION",
    "CapabilityHandler",
    "CapabilityRegistry",
    "build_default_registry",
    "envelope_from_error",
]
