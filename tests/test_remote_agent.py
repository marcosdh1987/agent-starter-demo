"""Calling a peer agent over HTTP.

Driven with ``httpx.MockTransport``: no network, no running server, and no new
test dependency — httpx is already a runtime dependency for exactly this module.
"""

import json

import httpx
import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
)
from agent_starter_demo.infrastructure.tools.remote_agent import (
    RemoteAgentClient,
    build_remote_agent_tools,
)

MANIFEST = {
    "name": "trello-agent",
    "version": "1.0.0",
    "description": "Trello operations.",
    "capabilities": ["search_cards", "create_card"],
    "capability_details": [
        {
            "name": "search_cards",
            "summary": "Find Trello cards matching a text query.",
            "required_arguments": ["query"],
            "optional_arguments": ["board_id"],
        },
        {
            "name": "create_card",
            "summary": "Create a card on a board.",
            "required_arguments": ["board_id", "title"],
            "optional_arguments": [],
        },
    ],
    "metadata": {},
}


def _serve_manifest(client: RemoteAgentClient) -> dict:
    """Stand in for RemoteAgentClient.manifest, with no transport at all."""
    return MANIFEST


def _refuse_manifest(client: RemoteAgentClient) -> dict:
    """Stand in for a peer that cannot be reached at startup."""
    raise httpx.ConnectError("refused")


def _serve_manifest_unless_broken(client: RemoteAgentClient) -> dict:
    """Reachable, except for the peer whose URL says otherwise."""
    if "broken" in client.base_url:
        raise httpx.ConnectError("refused")
    return MANIFEST


def _echo_capability(
    client: RemoteAgentClient, capability: str, arguments: dict
) -> ToolResultEnvelope:
    """Stand in for RemoteAgentClient.invoke, naming what it was asked to run."""
    return ToolResultEnvelope.ok("Found 2.", {"count": 2, "capability": capability})


def _client(handler) -> RemoteAgentClient:
    transport = httpx.MockTransport(handler)
    return RemoteAgentClient(
        "http://trello-agent:8008", client=httpx.Client(transport=transport)
    )


def _serving(status_code: int, payload: dict):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/capabilities":
            return httpx.Response(200, json=MANIFEST)
        return httpx.Response(status_code, json=payload)

    return handle


class TestManifest:
    def test_it_reads_a_peer_manifest(self):
        client = _client(_serving(200, {}))

        assert client.manifest()["name"] == "trello-agent"
        assert client.manifest()["capabilities"] == ["search_cards", "create_card"]

    def test_a_trailing_slash_in_the_base_url_does_not_double_up(self):
        seen: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(200, json=MANIFEST)

        RemoteAgentClient(
            "http://trello-agent:8008/",
            client=httpx.Client(transport=httpx.MockTransport(handle)),
        ).manifest()

        assert seen == ["/capabilities"]

    def test_an_unreachable_peer_raises_rather_than_returning_a_manifest(self):
        """A startup problem for the caller to handle, not a result for a model."""

        def handle(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        with pytest.raises(httpx.ConnectError):
            _client(handle).manifest()

    def test_a_non_object_body_is_rejected(self):
        def handle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=["not", "a", "manifest"])

        with pytest.raises(ValueError, match="JSON object"):
            _client(handle).manifest()

    def test_an_http_error_status_is_raised(self):
        def handle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        with pytest.raises(httpx.HTTPStatusError):
            _client(handle).manifest()


class TestInvoke:
    def test_a_successful_call_returns_the_peers_envelope(self):
        payload = ToolResultEnvelope.ok("Found 2.", {"count": 2}).model_dump(
            mode="json"
        )
        client = _client(_serving(200, payload))

        result = client.invoke("search_cards", {"query": "roadmap"})

        assert result.status is ResultStatus.OK
        assert result.data == {"count": 2}

    def test_the_arguments_are_sent_in_the_contract_shape(self):
        sent: list[dict] = []

        def handle(request: httpx.Request) -> httpx.Response:
            sent.append(json.loads(request.content))
            return httpx.Response(
                200, json=ToolResultEnvelope.ok("ok", {}).model_dump(mode="json")
            )

        _client(handle).invoke("search_cards", {"query": "roadmap"})

        assert sent == [
            {"capability": "search_cards", "arguments": {"query": "roadmap"}}
        ]

    @pytest.mark.parametrize("status_code", [403, 404, 409, 422, 503])
    def test_an_error_status_still_parses_as_an_envelope(self, status_code):
        """The payoff of the peer promising the body is always an envelope:
        one parse path, and the peer's own categorisation survives the hop."""
        payload = ToolResultEnvelope.failed(
            "not allowed",
            category=ErrorCategory.PERMISSION,
            attempted="search_cards",
        ).model_dump(mode="json")
        client = _client(_serving(status_code, payload))

        result = client.invoke("search_cards", {"query": "x"})

        assert result.status is ResultStatus.ERROR
        assert result.error_category is ErrorCategory.PERMISSION
        assert result.message == "not allowed"

    def test_an_unreachable_peer_becomes_a_retryable_envelope(self):
        """A peer outage looks like any other local tool failure."""

        def handle(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        result = _client(handle).invoke("search_cards", {"query": "x"})

        assert result.status is ResultStatus.ERROR
        assert result.error_category is ErrorCategory.TRANSIENT
        assert result.is_retryable is True
        assert result.attempted == "search_cards"
        assert result.detail["peer"] == "http://trello-agent:8008"

    def test_a_timeout_becomes_a_retryable_envelope(self):
        def handle(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("too slow")

        result = _client(handle).invoke("search_cards", {"query": "x"})

        assert result.error_category is ErrorCategory.TRANSIENT
        assert result.is_retryable is True

    def test_a_body_that_is_not_an_envelope_does_not_crash_the_caller(self):
        """Reached something, but not an agent speaking this contract.

        TRANSIENT, not VALIDATION: a malformed *response* is a transport
        problem worth retrying. `categorise_exception` cannot make that call --
        JSONDecodeError subclasses ValueError -- so this caller does.
        """

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/capabilities":
                return httpx.Response(200, json=MANIFEST)
            return httpx.Response(200, text="<html>a proxy error page</html>")

        result = _client(handle).invoke("search_cards", {"query": "x"})

        assert result.status is ResultStatus.ERROR
        assert result.error_category is ErrorCategory.TRANSIENT
        assert result.detail["status_code"] == 200


class TestBuildingToolsFromPeers:
    def test_no_peers_configured_costs_nothing(self):
        """The default. A single agent pays nothing for this module existing."""
        config = AgentConfig(_env_file=None)

        assert build_remote_agent_tools(config) == []

    def test_one_tool_per_peer_capability(self, monkeypatch):
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _serve_manifest,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
        )

        tools = build_remote_agent_tools(config)

        assert [tool.name for tool in tools] == [
            "trello-agent__search_cards",
            "trello-agent__create_card",
        ]

    def test_the_description_comes_from_the_peers_own_manifest(self, monkeypatch):
        """Which is what /capabilities is for: no hardcoded description to drift."""
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _serve_manifest,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
        )

        description = build_remote_agent_tools(config)[0].description

        assert "Find Trello cards matching a text query." in description
        assert "query" in description
        assert "board_id" in description

    def test_an_unreachable_peer_is_skipped_by_default(self, monkeypatch, caplog):
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _refuse_manifest,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
        )

        assert build_remote_agent_tools(config) == []

    def test_an_unreachable_peer_is_fatal_under_fail_fast(self, monkeypatch):
        """One flag governs both remote catalogues, MCP and peers."""

        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _refuse_manifest,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
            mcp_fail_fast=True,
        )

        with pytest.raises(httpx.ConnectError):
            build_remote_agent_tools(config)

    def test_a_reachable_peer_survives_an_unreachable_one(self, monkeypatch):
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _serve_manifest_unless_broken,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json=(
                '{"broken-agent": "http://broken:8008",'
                ' "trello-agent": "http://trello-agent:8008"}'
            ),
        )

        tools = build_remote_agent_tools(config)

        assert [tool.name for tool in tools] == [
            "trello-agent__search_cards",
            "trello-agent__create_card",
        ]

    def test_a_tool_call_returns_the_envelope_as_json(self, monkeypatch):
        """What the model actually receives: a parseable failure, not an apology."""
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.manifest",
            _serve_manifest,
        )
        monkeypatch.setattr(
            "agent_starter_demo.infrastructure.tools.remote_agent.RemoteAgentClient.invoke",
            _echo_capability,
        )
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
        )

        tool = build_remote_agent_tools(config)[0]
        payload = json.loads(tool.invoke({"query": "roadmap"}))

        assert payload["status"] == "ok"
        assert payload["data"]["capability"] == "search_cards"


class TestPeerToolArguments:
    """A peer tool must carry the peer's arguments, both ways (backlog B-03).

    Inferred from ``**arguments``, the schema shown to the model was one object
    called ``arguments``, and the call forwarded ``{"arguments": None}``.
    """

    @staticmethod
    def _tools(handler, monkeypatch):
        transport = httpx.MockTransport(handler)
        real_init = RemoteAgentClient.__init__

        def init(self, base_url, **_kwargs):
            real_init(self, base_url, client=httpx.Client(transport=transport))

        monkeypatch.setattr(RemoteAgentClient, "__init__", init)
        config = AgentConfig(
            _env_file=None,
            peer_agents_json='{"trello-agent": "http://trello-agent:8008"}',
        )
        return build_remote_agent_tools(config)

    def test_the_schema_names_the_declared_arguments(self, monkeypatch):
        search, create = self._tools(_serving(200, {}), monkeypatch)

        assert set(search.args) == {"query", "board_id"}
        assert search.tool_call_schema["required"] == ["query"]
        assert set(create.args) == {"board_id", "title"}
        assert create.tool_call_schema["required"] == ["board_id", "title"]

    def test_a_capability_without_arguments_has_an_empty_schema(self, monkeypatch):
        def handle(request: httpx.Request) -> httpx.Response:
            manifest = {
                **MANIFEST,
                "capability_details": [{"name": "ping", "summary": "Answer."}],
            }
            return httpx.Response(200, json=manifest)

        (ping,) = self._tools(handle, monkeypatch)

        assert ping.args == {}

    def test_the_peer_receives_what_the_model_sent(self, monkeypatch):
        received: list[dict] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/capabilities":
                return httpx.Response(200, json=MANIFEST)
            received.append(json.loads(request.content))
            return httpx.Response(
                200, json=ToolResultEnvelope.ok("Found 1.", {"count": 1}).model_dump()
            )

        search = self._tools(handle, monkeypatch)[0]
        payload = json.loads(search.invoke({"query": "roadmap", "board_id": "b-7"}))

        assert payload["status"] == "ok"
        assert received == [
            {
                "capability": "search_cards",
                "arguments": {"query": "roadmap", "board_id": "b-7"},
            }
        ]

    def test_a_tool_call_from_a_model_is_forwarded_the_same_way(self, monkeypatch):
        """The shape the tool node passes: a tool call, not a bare dict."""
        received: list[dict] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/capabilities":
                return httpx.Response(200, json=MANIFEST)
            received.append(json.loads(request.content))
            return httpx.Response(
                200, json=ToolResultEnvelope.ok("ok", {}).model_dump()
            )

        search = self._tools(handle, monkeypatch)[0]
        search.invoke(
            {
                "type": "tool_call",
                "id": "call-1",
                "name": search.name,
                "args": {"query": "roadmap"},
            }
        )

        assert received[0]["arguments"] == {"query": "roadmap"}

    def test_an_optional_argument_left_null_is_not_sent(self, monkeypatch):
        received: list[dict] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/capabilities":
                return httpx.Response(200, json=MANIFEST)
            received.append(json.loads(request.content))
            return httpx.Response(
                200, json=ToolResultEnvelope.ok("ok", {}).model_dump()
            )

        search = self._tools(handle, monkeypatch)[0]
        search.invoke({"query": "roadmap", "board_id": None})

        assert received[0]["arguments"] == {"query": "roadmap"}

    def test_a_declared_input_schema_is_used_as_is(self, monkeypatch):
        """Not in the contract yet; a peer that sends one is still understood."""
        declared = {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
            "required": ["limit"],
        }

        def handle(request: httpx.Request) -> httpx.Response:
            manifest = {
                **MANIFEST,
                "capability_details": [
                    {"name": "recent", "summary": "List.", "input_schema": declared}
                ],
            }
            return httpx.Response(200, json=manifest)

        (recent,) = self._tools(handle, monkeypatch)

        assert recent.args == {"limit": {"type": "integer"}}
