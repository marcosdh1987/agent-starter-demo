"""Unit tests for the FastAPI app."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.service_contract import CapabilitySpec, ServiceManifest


@pytest.fixture
def client():
    """Return a FastAPI test client with the agent mocked out.

    The config is a real ``AgentConfig`` rather than a mock: it is a value
    object, not a collaborator (see ``application/ports.py``), and a mock
    attribute is not JSON-serializable, so any endpoint that reads a new field
    would 500 instead of failing where the bug is.

    The module globals are restored on teardown. Leaving them set leaks a mock
    agent into every test module that runs afterwards.
    """
    mock_agent = MagicMock()
    mock_agent.run.return_value = "Mocked answer."
    mock_agent.manifest.return_value = ServiceManifest(
        name="test-agent",
        version="9.9.9",
        capabilities=(CapabilitySpec(name="answer_question", summary="Answer."),),
    )
    config = AgentConfig(_env_file=None, agent_name="TestAgent")

    from agent_starter_demo.interface.api import app as api_module
    from agent_starter_demo.interface.api.app import app

    previous_agent, previous_config = api_module._agent, api_module._config
    api_module._agent = mock_agent
    api_module._config = config

    yield TestClient(app)

    api_module._agent, api_module._config = previous_agent, previous_config


class TestHealthEndpoint:
    def test_health_ok(self, client):
        """`status` is preserved; name and version are additive."""
        response = client.get("/health")
        assert response.status_code == 200

        data = response.json()
        assert data["status"] == "ok"
        assert data["name"] == "langchain-agent"
        assert data["version"] == "0.1.0"


class TestChatEndpoint:
    def test_chat_returns_answer(self, client):
        response = client.post("/chat", json={"question": "What is Python?"})
        assert response.status_code == 200
        data = response.json()
        assert "answer" in data
        assert data["answer"] == "Mocked answer."

    def test_chat_surfaces_the_escalation_signal(self, client):
        """A truncated run must not be served as an ordinary complete answer."""
        from agent_starter_demo.application.agent_service import AgentRunResult
        from agent_starter_demo.interface.api import app as api_module

        api_module._agent.run.return_value = AgentRunResult(
            "Half an ans", escalated=True, stop_reason="max_tokens"
        )

        response = client.post("/chat", json={"question": "q"})

        assert response.status_code == 200
        data = response.json()
        assert data["answer"] == "Half an ans"
        assert data["escalated"] is True
        assert data["stop_reason"] == "max_tokens"

    def test_chat_defaults_to_unescalated(self, client):
        response = client.post("/chat", json={"question": "q"})
        data = response.json()
        assert data["escalated"] is False
        assert data["stop_reason"] is None

    def test_chat_missing_question(self, client):
        response = client.post("/chat", json={})
        assert response.status_code == 422  # Unprocessable Entity

    def test_chat_agent_error_returns_500(self, client):
        with patch("agent_starter_demo.interface.api.app._agent") as mock_agent:
            mock_agent.run.side_effect = RuntimeError("LLM error")
            response = client.post("/chat", json={"question": "test"})
        assert response.status_code == 500


class TestOpenAICompatibility:
    def test_models_endpoint_returns_list(self, client):
        response = client.get("/v1/models")
        assert response.status_code == 200

        payload = response.json()
        assert payload["object"] == "list"
        assert len(payload["data"]) >= 2
        assert payload["data"][0]["object"] == "model"
        assert any(item["active"] is True for item in payload["data"])

    def test_a_locally_served_model_appears_in_the_catalog(self):
        """The catalog must describe this deployment, not only the template.

        An LM Studio install serves whatever the operator loaded, so its active
        model is registered nowhere -- and a catalog that omits it also never
        marks anything active.
        """
        from agent_starter_demo.interface.api.app import _serialize_model_catalog

        config = AgentConfig(
            _env_file=None,
            model_provider="lmstudio",
            model_name="qwen/qwen3.6-35b-a3b",
        )

        entry = next(
            item
            for item in _serialize_model_catalog(config)
            if item["id"] == "qwen/qwen3.6-35b-a3b"
        )

        assert entry["provider"] == "lmstudio"
        assert entry["provider_display_name"] == "LM Studio"
        assert entry["active"] is True

    def test_embeddings_endpoint_returns_openai_shape(self, client):
        with patch(
            "agent_starter_demo.interface.api.app.build_embeddings"
        ) as mock_build_embeddings:
            mock_embedder = MagicMock()
            mock_build_embeddings.return_value = mock_embedder

            with patch(
                "agent_starter_demo.interface.api.app.embed_input",
                return_value=[0.1, 0.2, 0.3],
            ):
                response = client.post(
                    "/v1/embeddings",
                    json={
                        "model": "text-embedding-3-small",
                        "input": "hello world",
                    },
                )

        assert response.status_code == 200
        payload = response.json()
        assert payload["object"] == "list"
        assert payload["model"] == "text-embedding-3-small"
        assert payload["data"][0]["object"] == "embedding"
        assert payload["data"][0]["embedding"] == [0.1, 0.2, 0.3]

    def test_embeddings_endpoint_rejects_non_float_encoding(self, client):
        response = client.post(
            "/v1/embeddings",
            json={
                "input": "hello world",
                "encoding_format": "base64",
            },
        )

        assert response.status_code == 400

    def test_chat_completions_returns_openai_shape(self, client):
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "What is Python?"}],
            },
        )
        assert response.status_code == 200

        payload = response.json()
        assert payload["object"] == "chat.completion"
        assert payload["model"] == "gpt-4o-mini"
        assert payload["choices"][0]["message"]["role"] == "assistant"
        assert payload["choices"][0]["message"]["content"] == "Mocked answer."

    def test_chat_completions_report_truncation_as_length(self, client):
        """OpenAI clients read truncation from ``finish_reason``."""
        from agent_starter_demo.application.agent_service import AgentRunResult
        from agent_starter_demo.interface.api import app as api_module

        api_module._agent.run.return_value = AgentRunResult(
            "Half an ans", escalated=True, stop_reason="max_tokens"
        )

        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "q"}],
            },
        )

        assert response.status_code == 200
        assert response.json()["choices"][0]["finish_reason"] == "length"

    def test_a_safety_valve_run_is_not_reported_as_a_clean_stop(self, client):
        """`safety_valve` has no OpenAI equivalent, so `escalated` decides."""
        from agent_starter_demo.application.agent_service import AgentRunResult
        from agent_starter_demo.interface.api import app as api_module

        api_module._agent.run.return_value = AgentRunResult(
            "Partial work", escalated=True, stop_reason="safety_valve"
        )

        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "q"}],
            },
        )

        assert response.json()["choices"][0]["finish_reason"] == "length"

    def test_chat_completions_without_messages_returns_422(self, client):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o-mini"},
        )
        assert response.status_code == 422

    def test_chat_completions_stream_returns_sse(self, client):
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "test"}],
                "stream": True,
            },
        )
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        assert "data: [DONE]" in response.text

    def test_chat_completions_agent_error_returns_500(self, client):
        with patch("agent_starter_demo.interface.api.app._agent") as mock_agent:
            mock_agent.run.side_effect = RuntimeError("LLM error")
            response = client.post(
                "/v1/chat/completions",
                json={
                    "model": "gpt-4o-mini",
                    "messages": [{"role": "user", "content": "test"}],
                },
            )
        assert response.status_code == 500


class TestTwilioSMSEndpoint:
    def test_sms_returns_twiml(self, client):
        response = client.post(
            "/twilio/sms",
            data={"Body": "Hello agent", "From": "+15551234567"},
        )
        assert response.status_code == 200
        assert "<?xml" in response.text
        assert "<Message>" in response.text
        assert "Mocked answer." in response.text

    def test_sms_agent_error_returns_fallback(self, client):
        with patch("agent_starter_demo.interface.api.app._agent") as mock_agent:
            mock_agent.run.side_effect = RuntimeError("Error")
            response = client.post(
                "/twilio/sms",
                data={"Body": "hi", "From": "+1"},
            )
        assert response.status_code == 200
        assert "something went wrong" in response.text.lower()


class TestAgentDiscovery:
    def test_discovery_returns_metadata(self, client):
        response = client.get("/.well-known/agent.json")
        assert response.status_code == 200
        data = response.json()
        assert "name" in data
        assert "capabilities" in data


class TestRunsDoNotBlockTheEventLoop:
    """A run in progress must not stop the server answering (backlog B-06).

    The routes are coroutines and the agent is synchronous. Called directly,
    a run held the event loop for its whole duration: one request at a time,
    and a ``/health`` probe that timed out whenever a model was slow.
    """

    @staticmethod
    def _health_during(path: str, **request) -> tuple[int, bool, int]:
        """Ask for ``/health`` while a run on ``path`` is still in progress.

        Returns the health status, whether the run was still going when the
        health response arrived, and the run's own status.
        """
        import asyncio
        import threading

        import httpx

        from agent_starter_demo.interface.api import app as api_module
        from agent_starter_demo.interface.api.app import app

        started, release, finished = (threading.Event() for _ in range(3))

        def slow_run(*_args, **_kwargs):
            started.set()
            release.wait(timeout=5)
            finished.set()
            return "Slow answer."

        api_module._agent.run.side_effect = slow_run

        async def scenario() -> tuple[int, bool, int]:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as http:
                run = asyncio.create_task(http.post(path, **request))
                # Polled on the loop: if the run holds the loop, this cannot
                # advance until the run is over, which is the failure.
                while not (started.is_set() or run.done()):
                    await asyncio.sleep(0.01)
                health = await http.get("/health")
                still_running = not finished.is_set()
                release.set()
                return health.status_code, still_running, (await run).status_code

        return asyncio.run(scenario())

    def test_health_answers_while_a_chat_run_is_in_progress(self, client):
        health, still_running, run = self._health_during(
            "/chat", json={"question": "slow one"}
        )

        assert (health, run) == (200, 200)
        assert still_running

    def test_health_answers_while_a_completion_is_in_progress(self, client):
        health, still_running, run = self._health_during(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "slow one"}]},
        )

        assert (health, run) == (200, 200)
        assert still_running

    def test_health_answers_while_an_sms_is_being_answered(self, client):
        health, still_running, run = self._health_during(
            "/twilio/sms", data={"Body": "slow one", "From": "+10000000000"}
        )

        assert (health, run) == (200, 200)
        assert still_running

    def test_two_runs_proceed_at_the_same_time(self, client):
        import asyncio
        import threading

        import httpx

        from agent_starter_demo.interface.api import app as api_module
        from agent_starter_demo.interface.api.app import app

        both_inside = threading.Barrier(2, timeout=5)

        def run(*_args, **_kwargs):
            both_inside.wait()
            return "ok"

        api_module._agent.run.side_effect = run

        async def scenario() -> list[int]:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as http:
                responses = await asyncio.gather(
                    http.post("/chat", json={"question": "a"}),
                    http.post("/chat", json={"question": "b"}),
                )
            return [response.status_code for response in responses]

        assert asyncio.run(scenario()) == [200, 200]
