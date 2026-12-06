"""Calling another agent's service contract over HTTP.

This solves the same problem as ``mcp.py`` — fetch a remote catalogue, turn it
into LangChain tools, degrade gracefully when the remote is down — and it is
deliberately as small. Under Docker Compose a peer's *service name* is its
hostname, so ``http://trello-agent:8008`` resolves with no registry, no broker
and no mesh. That is the entire discovery mechanism, and it is enough.

Failures come back as
:class:`~agent_starter_demo.domain.tools.errors.ToolResultEnvelope`, not as
exceptions. A peer that is unreachable then looks exactly like a local tool that
failed, and the model reads one shape either way.

What this deliberately does **not** do: retry, back off, or break a circuit. The
envelope says whether a failure is worth retrying; deciding *for* the caller is
a policy this template does not own.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import httpx

from agent_starter_demo.application.capability_service import envelope_from_error
from agent_starter_demo.domain.tools.catalog import ToolDescriptor
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_starter_demo.config import AgentConfig

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 30.0


class RemoteAgentClient:
    """A typed client for one peer's ``/capabilities`` and ``/invoke``.

    Pass ``client`` to supply a pre-configured ``httpx.Client`` — that is also
    how the tests drive this against ``httpx.MockTransport`` without a network.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)

    @property
    def base_url(self) -> str:
        """The peer's root URL, without a trailing slash."""
        return self._base_url

    def manifest(self) -> dict[str, Any]:
        """Fetch the peer's service manifest.

        Raises rather than returning an envelope: a manifest that could not be
        read is a startup problem for the caller to handle (or to let
        ``MCP_FAIL_FAST`` decide about), not a result to hand a model.
        """
        response = self._client.get(f"{self._base_url}/capabilities")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(
                f"{self._base_url}/capabilities did not return a JSON object."
            )
        return payload

    def invoke(
        self, capability: str, arguments: Mapping[str, Any]
    ) -> ToolResultEnvelope:
        """Run one capability on the peer and return its envelope.

        The response body is parsed as an envelope **regardless of status
        code**. That is the payoff of the peer promising the body is always one:
        a 404, a 422 and a 503 all carry the same structure as a 200, so there
        is a single parse path and the peer's own categorisation survives the
        hop instead of being re-guessed from a status code.
        """
        try:
            response = self._client.post(
                f"{self._base_url}/invoke",
                json={"capability": capability, "arguments": dict(arguments)},
            )
        except httpx.HTTPError as exc:
            # The peer could not be reached at all. TRANSIENT rather than the
            # BUSINESS default: this is precisely the "adapter wrapping a flaky
            # network" case `categorise_exception` documents.
            return envelope_from_error(
                exc,
                attempted=capability,
                default=ErrorCategory.TRANSIENT,
                detail={"peer": self._base_url},
            )

        try:
            return ToolResultEnvelope.model_validate(response.json())
        except Exception as exc:
            # Reached something, but not an agent speaking this contract -- a
            # proxy error page, a half-deployed peer, the wrong port.
            #
            # `envelope_from_error` is deliberately NOT used here.
            # `json.JSONDecodeError` and pydantic's `ValidationError` both
            # subclass `ValueError`, so `categorise_exception` would classify
            # them VALIDATION and the `default=` would never apply -- the exact
            # trap its docstring describes. A malformed *response* is a
            # transport problem and worth retrying; a malformed *argument* is
            # not. Only this caller can tell them apart, so it says so.
            logger.warning(
                "Peer %s returned an unparseable body for '%s' (HTTP %s).",
                self._base_url,
                capability,
                response.status_code,
            )
            return ToolResultEnvelope.failed(
                f"Peer at {self._base_url} did not return a result envelope: {exc}",
                category=ErrorCategory.TRANSIENT,
                attempted=capability,
                detail={"peer": self._base_url, "status_code": response.status_code},
            )


def _descriptor_for(peer: str, capability: dict[str, Any]) -> ToolDescriptor:
    """Describe a peer's capability the way a local tool is described.

    The peer authored this text in its own manifest, which is what
    ``/capabilities`` is *for*: the caller does not hardcode a description that
    can drift from what the peer actually does.
    """
    required = ", ".join(capability.get("required_arguments") or ()) or "no arguments"
    optional = ", ".join(capability.get("optional_arguments") or ())
    input_format = f"JSON object with: {required}."
    if optional:
        input_format += f" Optional: {optional}."

    return ToolDescriptor(
        name=f"{peer}__{capability['name']}",
        summary=capability.get("summary", ""),
        when_to_use=f"the request needs the '{peer}' agent to {capability['name']}",
        boundaries=f"anything outside what the '{peer}' agent offers",
        input_format=input_format,
    )


def _arguments_schema(capability: dict[str, Any]) -> dict[str, Any]:
    """The JSON Schema a model fills in to call one capability.

    A peer's manifest declares argument *names*, so that is what the schema
    carries: one property per declared argument, the required ones marked, and
    nothing else accepted. The properties are untyped because the contract does
    not say what they are, and guessing ``string`` would make a model quote a
    number the peer wanted as one.

    A manifest that carries a full ``input_schema`` for the capability wins
    outright. The contract does not define that field yet; honouring it here
    means a peer that starts sending one is understood without a client change.
    """
    declared = capability.get("input_schema")
    if isinstance(declared, dict) and declared.get("type") == "object":
        return declared

    required = list(capability.get("required_arguments") or ())
    optional = list(capability.get("optional_arguments") or ())
    properties: dict[str, Any] = {
        name: {"description": f"Required argument '{name}'."} for name in required
    }
    properties.update(
        {name: {"description": f"Optional argument '{name}'."} for name in optional}
    )
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def build_remote_agent_tool(
    client: RemoteAgentClient, peer: str, capability: dict[str, Any]
) -> Any:
    """Wrap one of a peer's capabilities as a LangChain tool.

    The argument schema is passed explicitly. Left to inference, a
    ``**arguments`` function is described to the model as taking one object
    named ``arguments``, and whatever the model sent was then dropped on the
    way in: the peer received ``{"arguments": null}`` and answered 422.
    """
    from langchain_core.tools import StructuredTool

    name = capability["name"]

    def call(**arguments: Any) -> str:
        # An optional argument the model left as null was not provided; the
        # peer validates names, and null is not a value it asked for.
        provided = {key: value for key, value in arguments.items() if value is not None}
        return client.invoke(name, provided).model_dump_json()

    return StructuredTool.from_function(
        func=call,
        name=f"{peer}__{name}",
        description=_descriptor_for(peer, capability).render(),
        args_schema=_arguments_schema(capability),
    )


def build_remote_agent_tools(config: AgentConfig) -> list[Any]:
    """Build one tool per capability of every configured peer.

    Returns an empty list when ``PEER_AGENTS_JSON`` is unset, which is the
    default — a single agent pays nothing for this module existing.

    An unreachable peer honours ``MCP_FAIL_FAST``, the same flag that already
    governs an unreachable MCP server. One knob for "a remote catalogue could
    not be read", not two that can disagree.
    """
    peers = config.peer_agents
    if not peers:
        return []

    tools: list[Any] = []
    for peer, base_url in peers.items():
        client = RemoteAgentClient(base_url)
        try:
            manifest = client.manifest()
        except Exception:
            if config.mcp_fail_fast:
                logger.exception(
                    "Could not read the manifest of peer '%s' at %s.", peer, base_url
                )
                raise
            logger.exception(
                "Skipping peer '%s' at %s: its manifest could not be read.",
                peer,
                base_url,
            )
            continue

        details = manifest.get("capability_details") or []
        tools.extend(
            build_remote_agent_tool(client, peer, capability) for capability in details
        )
        logger.info("Loaded %d capabilities from peer '%s'.", len(details), peer)

    return tools


__all__ = [
    "RemoteAgentClient",
    "build_remote_agent_tool",
    "build_remote_agent_tools",
]
