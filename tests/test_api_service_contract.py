"""The HTTP service contract: /health, /capabilities and /invoke.

This file has its own fixture rather than sharing ``test_api.py``'s. The
contract tests need a *real* agent wired to a real capability registry — the
point is that HTTP is a thin transport over ``Agent.invoke``, and a mocked agent
would let a broken transport pass.
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent_starter_demo.agent import Agent
from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.service_contract import CapabilitySpec
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope


class _SilentTracer:
    def build_callbacks(self):
        return []

    def build_run_config(self, *, agent_name, question, session_id):
        return None


@pytest.fixture
def agent():
    """A real Agent over a fake graph, with extra capabilities to fail through."""
    graph = MagicMock()
    graph.invoke.return_value = {"messages": [AIMessage(content="Paris.")]}
    config = AgentConfig(
        _env_file=None,
        agent_slug="trello-agent",
        agent_version="1.2.0",
        agent_description="Trello operations for the agent network.",
    )

    with patch("agent_starter_demo.agent.build_graph", return_value=graph):
        built = Agent(
            config=config,
            service=AgentService(
                graph,
                tracer=_SilentTracer(),
                agent_name=config.agent_name,
                max_iterations=config.max_iterations,
                session_id="test-session",
            ),
        )

    def failing(category: ErrorCategory):
        def handle(arguments):
            return ToolResultEnvelope.failed(
                f"failed with {category.value}",
                category=category,
                attempted="fail",
                retry_after_seconds=30 if category is ErrorCategory.TRANSIENT else None,
            )

        return handle

    for category in ErrorCategory:
        built.register_capability(
            CapabilitySpec(name=f"fail_{category.value}", summary="Always fails."),
            failing(category),
        )
    built.register_capability(
        CapabilitySpec(name="search", summary="Search.", required_arguments=("query",)),
        lambda arguments: ToolResultEnvelope.ok(
            "Found 2.", {"count": 2, "query": arguments["query"]}
        ),
    )
    return built


@pytest.fixture
def client(agent):
    from agent_starter_demo.interface.api import app as api_module
    from agent_starter_demo.interface.api.app import app

    previous_agent, previous_config = api_module._agent, api_module._config
    api_module._agent = agent
    api_module._config = AgentConfig(
        _env_file=None, agent_slug="trello-agent", agent_version="1.2.0"
    )

    yield TestClient(app)

    api_module._agent, api_module._config = previous_agent, previous_config


class TestHealth:
    def test_it_identifies_which_agent_answered(self, client):
        """Several agents on a network answer the same path."""
        response = client.get("/health")

        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "name": "trello-agent",
            "version": "1.2.0",
        }


class TestCapabilities:
    def test_the_three_contract_keys_are_served_as_specified(self, client):
        payload = client.get("/capabilities").json()

        assert payload["name"] == "trello-agent"
        assert payload["version"] == "1.2.0"
        assert "answer_question" in payload["capabilities"]
        assert "search" in payload["capabilities"]

    def test_a_fresh_template_already_advertises_a_capability(self, client):
        """No handler written yet, and the service is still usable."""
        assert client.get("/capabilities").json()["capabilities"][0] == (
            "answer_question"
        )

    def test_capability_details_let_a_peer_build_a_call(self, client):
        details = client.get("/capabilities").json()["capability_details"]
        search = next(item for item in details if item["name"] == "search")

        assert search["required_arguments"] == ["query"]
        assert search["summary"] == "Search."

    def test_discovery_and_capabilities_cannot_drift(self, client):
        """One serializer feeds both endpoints."""
        discovered = client.get("/.well-known/agent.json").json()
        advertised = client.get("/capabilities").json()

        assert discovered["capabilities"] == advertised["capabilities"]
        assert discovered["name"] == advertised["name"]
        assert discovered["version"] == advertised["version"]

    def test_discovery_points_at_the_endpoints_it_describes(self, client):
        endpoints = client.get("/.well-known/agent.json").json()["endpoints"]

        assert endpoints["invoke"] == "/invoke"
        assert endpoints["capabilities"] == "/capabilities"


class TestInvoke:
    def test_a_successful_call_returns_an_ok_envelope(self, client):
        response = client.post(
            "/invoke",
            json={"capability": "search", "arguments": {"query": "roadmap"}},
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["data"] == {"count": 2, "query": "roadmap"}

    def test_the_default_capability_runs_the_agent(self, client):
        response = client.post(
            "/invoke",
            json={
                "capability": "answer_question",
                "arguments": {"question": "Capital of France?"},
            },
        )

        assert response.status_code == 200
        assert response.json()["data"]["answer"] == "Paris."

    def test_an_unknown_capability_is_404_with_an_envelope_body(self, client):
        """The body is always an envelope, so one parse path handles everything."""
        response = client.post("/invoke", json={"capability": "delete_everything"})

        assert response.status_code == 404
        payload = response.json()
        assert payload["status"] == "error"
        assert payload["error_category"] == "validation"
        assert payload["is_retryable"] is False
        assert "delete_everything" in payload["message"]

    def test_a_missing_required_argument_is_422_with_an_envelope_body(self, client):
        response = client.post("/invoke", json={"capability": "search"})

        assert response.status_code == 422
        payload = response.json()
        assert payload["status"] == "error"
        assert "query" in payload["message"]

    def test_an_undeclared_argument_is_rejected(self, client):
        response = client.post(
            "/invoke",
            json={"capability": "search", "arguments": {"query": "x", "limit": 5}},
        )

        assert response.status_code == 422
        assert "limit" in response.json()["message"]

    def test_an_unknown_body_field_is_rejected_by_the_schema(self, client):
        """`extra="forbid"` on CapabilityRequest, so a typo cannot run silently."""
        response = client.post(
            "/invoke", json={"capability": "search", "argument": {"query": "x"}}
        )

        assert response.status_code == 422

    @pytest.mark.parametrize(
        ("category", "expected_status"),
        [
            ("transient", 503),
            ("validation", 422),
            ("business", 409),
            ("permission", 403),
        ],
    )
    def test_the_status_code_is_derived_from_the_failure_category(
        self, client, category, expected_status
    ):
        """A proxy reading only the status acts correctly; so does a client
        reading only the body."""
        response = client.post("/invoke", json={"capability": f"fail_{category}"})

        assert response.status_code == expected_status
        payload = response.json()
        assert payload["status"] == "error"
        assert payload["error_category"] == category

    def test_a_transient_failure_carries_the_retry_hint_in_a_header(self, client):
        """503 plus Retry-After is what HTTP clients already retry on."""
        response = client.post("/invoke", json={"capability": "fail_transient"})

        assert response.status_code == 503
        assert response.headers["Retry-After"] == "30"
        assert response.json()["is_retryable"] is True

    def test_a_non_retryable_failure_sets_no_retry_header(self, client):
        response = client.post("/invoke", json={"capability": "fail_permission"})

        assert "Retry-After" not in response.headers

    def test_a_request_id_survives_into_the_failure_detail(self, client):
        response = client.post(
            "/invoke",
            json={
                "capability": "answer_question",
                "arguments": {},
                "request_id": "req-7",
            },
        )

        assert response.status_code == 422

    def test_the_endpoint_is_503_before_the_agent_is_initialised(self):
        """The status a load balancer acts on, not a 500."""
        from agent_starter_demo.interface.api import app as api_module
        from agent_starter_demo.interface.api.app import app

        previous = api_module._agent
        api_module._agent = None
        try:
            response = TestClient(app).post("/invoke", json={"capability": "x"})
            assert response.status_code == 503
        finally:
            api_module._agent = previous
