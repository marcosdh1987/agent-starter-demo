"""The service contract: what an agent can do, and how you ask it to.

A *capability* is a named operation the agent exposes to another program — over
HTTP, from the CLI, or through MCP. That definition owes nothing to FastAPI and
nothing to LangChain, so it lives here, next to ``model_catalog.py``, which
solves the same problem for models: a frozen registry authored in Python and
rendered to a stable API dict at the edge.

The *result* of an invocation is deliberately not a new type.
:class:`~agent_starter_demo.domain.tools.errors.ToolResultEnvelope` already
distinguishes empty from failed and retryable from not, and already renders
itself as an MCP ``CallToolResult``. Three transports therefore share one result
shape for free, and none of them can disagree about what "failed" means.

Frozen dataclass or pydantic model?
-----------------------------------
The rule this package already follows, stated once so the next type lands on the
right side: **dataclasses for values authored in Python** (``ModelSpec``,
``ToolDescriptor``, and the two below) — no parsing, no coercion, nothing to
validate. **Pydantic for values that cross a wire** (``ToolResultEnvelope``,
``CapabilityRequest``) — parsed from untrusted JSON, and rejecting an unknown
field is part of the contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Mapping


class UnknownCapabilityError(ValueError):
    """The requested capability is not in this service's manifest."""


class CapabilityArgumentError(ValueError):
    """The arguments do not satisfy the capability's declared contract."""


# Both subclass ValueError on purpose: ``categorise_exception`` maps ValueError
# to ErrorCategory.VALIDATION, so an adapter that wraps an invocation in the
# standard exception-to-envelope mapping classifies these correctly with no
# special case. tests/test_service_contract.py asserts it, because the coupling
# is invisible from here and load-bearing everywhere else.


@dataclass(frozen=True, slots=True)
class CapabilitySpec:
    """One operation this service exposes, described machine-readably.

    ``required_arguments`` and ``optional_arguments`` are names, not types.
    That is the whole intent: the check they enable removes a required-key test
    from every handler in every derived agent, and stays a pure function over
    primitives. Anything richer — types, ranges, cross-field rules — belongs in
    the handler, which is where the domain knowledge is.
    """

    name: str
    summary: str
    required_arguments: tuple[str, ...] = ()
    optional_arguments: tuple[str, ...] = ()

    def to_api_dict(self) -> dict[str, Any]:
        """Return a stable API-facing representation of the capability."""
        return {
            "name": self.name,
            "summary": self.summary,
            "required_arguments": list(self.required_arguments),
            "optional_arguments": list(self.optional_arguments),
        }

    def validate_arguments(self, arguments: Mapping[str, Any]) -> None:
        """Check argument names against the declaration.

        Raises:
            CapabilityArgumentError: naming *every* missing required argument
                and *every* undeclared one, rather than the first found — a
                caller fixing a request should need one round trip, not four.
        """
        provided = set(arguments)
        missing = sorted(set(self.required_arguments) - provided)
        declared = set(self.required_arguments) | set(self.optional_arguments)
        unexpected = sorted(provided - declared)

        problems = []
        if missing:
            problems.append(f"missing required argument(s): {', '.join(missing)}")
        if unexpected:
            problems.append(f"unexpected argument(s): {', '.join(unexpected)}")
        if problems:
            raise CapabilityArgumentError(f"{self.name}: {'; '.join(problems)}.")


@dataclass(frozen=True, slots=True)
class ServiceManifest:
    """What a deployed agent tells the network about itself.

    ``metadata`` is a tuple of pairs rather than a mapping: a ``frozen=True,
    slots=True`` dataclass holding a dict is silently unhashable and only
    shallowly immutable. Every other frozen type here — ``ModelSpec``,
    ``ToolDescriptor`` — makes the same trade, and ``to_api_dict`` renders it
    back to an object.
    """

    name: str
    version: str
    description: str = ""
    capabilities: tuple[CapabilitySpec, ...] = ()
    metadata: tuple[tuple[str, str], ...] = ()

    def capability_names(self) -> tuple[str, ...]:
        """The invocable operation names, in declaration order."""
        return tuple(spec.name for spec in self.capabilities)

    def find(self, name: str) -> CapabilitySpec:
        """Look up one capability by name.

        Raises:
            UnknownCapabilityError: if this service does not offer it. The
                message lists what it does offer, so a caller reading a log
                does not need a second request to ``/capabilities``.
        """
        for spec in self.capabilities:
            if spec.name == name:
                return spec
        offered = ", ".join(self.capability_names()) or "none"
        raise UnknownCapabilityError(
            f"'{name}' is not a capability of '{self.name}'. Offered: {offered}."
        )

    def to_api_dict(self) -> dict[str, Any]:
        """Return the payload served by ``GET /capabilities``.

        ``capabilities`` is a flat list of names because that is what a caller
        routing a request needs. ``capability_details`` carries the rest, which
        is what lets a peer build a tool description from this manifest rather
        than hardcoding one.
        """
        return {
            "name": self.name,
            "version": self.version,
            "capabilities": list(self.capability_names()),
            "description": self.description,
            "capability_details": [spec.to_api_dict() for spec in self.capabilities],
            "metadata": dict(self.metadata),
        }


class CapabilityRequest(BaseModel):
    """A request to run one capability, parsed from untrusted JSON at the edge.

    ``request_id`` is optional and echoed back in a failure's ``detail``. One
    line here is what makes a call chain across four containers traceable.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    capability: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


__all__ = [
    "CapabilityArgumentError",
    "CapabilityRequest",
    "CapabilitySpec",
    "ServiceManifest",
    "UnknownCapabilityError",
]
