"""The agent-network example is real code, so it is tested like real code.

An example that does not run is worse than no example. Driven against
``httpx.MockTransport``, so no agent needs to be running.
"""

from __future__ import annotations

import json

import httpx
import pytest

# `examples/` is on sys.path via tests/conftest.py.
from agent_network import call, describe, main

from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.tools.remote_agent import RemoteAgentClient

MANIFEST = {
    "name": "trello-agent",
    "version": "1.0.0",
    "description": "Trello operations.",
    "capabilities": ["search_cards"],
    "capability_details": [
        {
            "name": "search_cards",
            "summary": "Find Trello cards matching a text query.",
            "required_arguments": ["query"],
            "optional_arguments": [],
        }
    ],
    "metadata": {},
}


def _serve_manifest(client: RemoteAgentClient) -> dict:
    """Stand in for RemoteAgentClient.manifest without a transport."""
    return MANIFEST


def _echo_arguments(
    client: RemoteAgentClient, capability: str, arguments: dict
) -> ToolResultEnvelope:
    """Stand in for RemoteAgentClient.invoke, echoing what it was given."""
    return ToolResultEnvelope.ok(f"ran {capability}", dict(arguments))


def _client(invoke_payload: dict, status_code: int = 200) -> RemoteAgentClient:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/capabilities":
            return httpx.Response(200, json=MANIFEST)
        return httpx.Response(status_code, json=invoke_payload)

    return RemoteAgentClient(
        "http://trello-agent:8008",
        client=httpx.Client(transport=httpx.MockTransport(handle)),
    )


def test_describe_prints_what_the_peer_offers(capsys):
    client = _client({})

    manifest = describe(client)

    output = capsys.readouterr().out
    assert "trello-agent v1.0.0" in output
    assert "search_cards(query)" in output
    assert manifest["capabilities"] == ["search_cards"]


def test_a_successful_call_prints_the_envelope_and_returns_zero(capsys):
    payload = ToolResultEnvelope.ok("Found 2.", {"count": 2}).model_dump(mode="json")

    exit_code = call(_client(payload), "search_cards", {"query": "roadmap"})

    assert exit_code == 0
    assert json.loads(capsys.readouterr().out)["data"] == {"count": 2}


def test_a_failed_call_returns_one_and_reports_retryability(capsys):
    payload = ToolResultEnvelope.failed(
        "Trello is unreachable.",
        category=ErrorCategory.TRANSIENT,
        attempted="search_cards",
    ).model_dump(mode="json")

    exit_code = call(_client(payload, status_code=503), "search_cards", {"query": "x"})

    assert exit_code == 1
    assert "retryable" in capsys.readouterr().out


def test_no_arguments_prints_usage(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["agent_network.py"])

    assert main() == 2


def test_a_capability_the_peer_does_not_offer_is_caught_locally(monkeypatch, capsys):
    """A typo costs a local error, not a round trip. The peer stays the authority."""
    monkeypatch.setattr(
        "sys.argv", ["agent_network.py", "http://trello-agent:8008", "delete_board"]
    )
    monkeypatch.setattr("agent_network.RemoteAgentClient.manifest", _serve_manifest)

    assert main() == 2
    assert "not offered" in capsys.readouterr().out


def test_the_manifest_only_path_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.argv", ["agent_network.py", "http://trello-agent:8008"])
    monkeypatch.setattr("agent_network.RemoteAgentClient.manifest", _serve_manifest)

    assert main() == 0


@pytest.mark.parametrize("arguments", ['{"query": "roadmap"}', None])
def test_main_invokes_a_capability_end_to_end(monkeypatch, capsys, arguments):
    argv = ["agent_network.py", "http://trello-agent:8008", "search_cards"]
    if arguments is not None:
        argv.append(arguments)
    monkeypatch.setattr("sys.argv", argv)
    monkeypatch.setattr("agent_network.RemoteAgentClient.manifest", _serve_manifest)
    monkeypatch.setattr("agent_network.RemoteAgentClient.invoke", _echo_arguments)

    assert main() == 0
