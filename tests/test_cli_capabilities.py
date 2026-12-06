"""The CLI as a transport over the service contract.

The CLI had no tests at all. These cover the new surface and pin the two things
that make it scriptable: JSON on stdout, and a non-zero exit code when the
invocation failed — `set -e` cannot read a JSON body.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilitySpec,
    ServiceManifest,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.interface.cli.main import build_parser, main

MANIFEST = ServiceManifest(
    name="trello-agent",
    version="1.0.0",
    capabilities=(
        CapabilitySpec(
            name="search_cards", summary="Find cards.", required_arguments=("query",)
        ),
    ),
)


@pytest.fixture
def fake_agent():
    """A stand-in Agent, patched into the CLI module."""
    agent = MagicMock()
    agent.manifest.return_value = MANIFEST
    agent.invoke.return_value = ToolResultEnvelope.ok("Found 2.", {"count": 2})

    with (
        patch(
            "agent_starter_demo.interface.cli.main.Agent", return_value=agent
        ) as constructor,
        patch("agent_starter_demo.interface.cli.main.load_tools", return_value=[]),
    ):
        agent.constructor = constructor
        yield agent


def _run(argv, monkeypatch):
    monkeypatch.setattr("sys.argv", ["langchain-agent", *argv])
    main()


class TestTheParserStillAcceptsEveryOldInvocation:
    def test_question_alone_parses(self):
        args = build_parser().parse_args(["--question", "hi"])

        assert args.question == "hi"
        assert args.capability is None

    def test_interactive_alone_parses(self):
        assert build_parser().parse_args(["--interactive"]).interactive is True

    def test_a_mode_is_still_required(self):
        with pytest.raises(SystemExit):
            build_parser().parse_args([])

    def test_the_four_modes_are_mutually_exclusive(self):
        with pytest.raises(SystemExit):
            build_parser().parse_args(["--question", "hi", "--list-capabilities"])

        with pytest.raises(SystemExit):
            build_parser().parse_args(["--capability", "search_cards", "--interactive"])


class TestListCapabilities:
    def test_it_prints_the_manifest_as_json(self, fake_agent, monkeypatch, capsys):
        _run(["--list-capabilities"], monkeypatch)

        payload = json.loads(capsys.readouterr().out)
        assert payload["name"] == "trello-agent"
        assert payload["capabilities"] == ["search_cards"]

    def test_it_does_not_pay_for_tool_loading(self, fake_agent, monkeypatch, capsys):
        """Printing a list of names must not trigger an MCP round trip."""
        with patch("agent_starter_demo.interface.cli.main.load_tools") as load:
            _run(["--list-capabilities"], monkeypatch)

        load.assert_not_called()


class TestInvokeACapability:
    def test_a_successful_call_prints_the_envelope_and_exits_zero(
        self, fake_agent, monkeypatch, capsys
    ):
        _run(
            ["--capability", "search_cards", "--arguments", '{"query": "roadmap"}'],
            monkeypatch,
        )

        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "ok"
        assert payload["data"] == {"count": 2}

    def test_the_arguments_reach_the_agent(self, fake_agent, monkeypatch, capsys):
        _run(
            ["--capability", "search_cards", "--arguments", '{"query": "roadmap"}'],
            monkeypatch,
        )

        request = fake_agent.invoke.call_args.args[0]
        assert request.capability == "search_cards"
        assert request.arguments == {"query": "roadmap"}

    def test_a_capability_with_no_arguments_needs_no_flag(
        self, fake_agent, monkeypatch, capsys
    ):
        _run(["--capability", "ping"], monkeypatch)

        assert fake_agent.invoke.call_args.args[0].arguments == {}

    def test_a_failed_invocation_exits_one(self, fake_agent, monkeypatch, capsys):
        """A shell script needs the exit code, not only the body."""
        fake_agent.invoke.return_value = ToolResultEnvelope.failed(
            "Trello is unreachable.",
            category=ErrorCategory.TRANSIENT,
            attempted="search_cards",
        )

        with pytest.raises(SystemExit) as caught:
            _run(["--capability", "search_cards"], monkeypatch)

        assert caught.value.code == 1
        assert json.loads(capsys.readouterr().out)["status"] == "error"

    def test_an_empty_result_is_not_a_failure(self, fake_agent, monkeypatch, capsys):
        fake_agent.invoke.return_value = ToolResultEnvelope.empty(
            "No cards matched.", attempted="zzz"
        )

        _run(["--capability", "search_cards"], monkeypatch)

        assert json.loads(capsys.readouterr().out)["status"] == "empty"

    @pytest.mark.parametrize(
        "error",
        [UnknownCapabilityError("no such thing"), CapabilityArgumentError("no query")],
    )
    def test_a_routing_failure_still_prints_an_envelope(
        self, fake_agent, monkeypatch, capsys, error
    ):
        """The CLI and HTTP report the same shape for the same failure."""
        fake_agent.invoke.side_effect = error

        with pytest.raises(SystemExit) as caught:
            _run(["--capability", "whatever"], monkeypatch)

        assert caught.value.code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "error"
        assert payload["error_category"] == "validation"


class TestArgumentHandling:
    def test_arguments_without_a_capability_is_a_usage_error(self, monkeypatch):
        with pytest.raises(SystemExit) as caught:
            _run(["--question", "hi", "--arguments", '{"a": 1}'], monkeypatch)

        assert caught.value.code == 2

    def test_malformed_json_is_a_usage_error(self, fake_agent, monkeypatch):
        with pytest.raises(SystemExit) as caught:
            _run(["--capability", "search_cards", "--arguments", "{oops"], monkeypatch)

        assert caught.value.code == 2

    def test_a_json_array_is_a_usage_error(self, fake_agent, monkeypatch):
        """Arguments are named, so a list could never be dispatched."""
        with pytest.raises(SystemExit) as caught:
            _run(["--capability", "search_cards", "--arguments", "[1,2]"], monkeypatch)

        assert caught.value.code == 2


class TestTheServerEntryPoint:
    def test_it_binds_the_configured_host_and_port(self, monkeypatch):
        """API_HOST and API_PORT were declared and read by nothing until now."""
        monkeypatch.setenv("API_HOST", "127.0.0.1")
        monkeypatch.setenv("API_PORT", "9100")

        from agent_starter_demo.interface.api import server

        with patch.object(server, "uvicorn") as uvicorn_module:
            server.main()

        uvicorn_module.run.assert_called_once_with(
            server.APP_IMPORT_STRING, host="127.0.0.1", port=9100
        )

    def test_it_addresses_the_app_the_makefile_and_dockerfile_do(self):
        assert server_import_string() == "agent_starter_demo.interface.api.app:app"


def server_import_string() -> str:
    from agent_starter_demo.interface.api.server import APP_IMPORT_STRING

    return APP_IMPORT_STRING
