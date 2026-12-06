"""Unit tests for the Agent class."""

import importlib.util
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent_starter_demo.agent import Agent
from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.application.capability_service import CapabilityRegistry
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.service_contract import (
    CapabilityRequest,
    CapabilitySpec,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import ResultStatus, ToolResultEnvelope
from agent_starter_demo.infrastructure.observability import build_run_config


class _StubTracer:
    """A Tracer that always produces a run config, without touching Langfuse."""

    def build_callbacks(self):
        return [object()]

    def build_run_config(self, *, agent_name, question, session_id):
        return build_run_config(
            self.build_callbacks(),
            agent_name=agent_name,
            question=question,
            session_id=session_id,
        )


def _service(graph, config: AgentConfig) -> AgentService:
    return AgentService(
        graph,
        tracer=_StubTracer(),
        agent_name=config.agent_name,
        max_iterations=config.max_iterations,
        session_id="test-session",
    )


@pytest.fixture
def mock_graph():
    """Return a mock compiled graph."""
    graph = MagicMock()
    return graph


@pytest.fixture
def config():
    return AgentConfig(openai_api_key="test-key", max_iterations=2)


class TestAgent:
    @pytest.fixture(autouse=True)
    def patch_build_graph(self, mock_graph):
        with patch("agent_starter_demo.agent.build_graph", return_value=mock_graph):
            yield mock_graph

    def test_run_returns_last_message_content(self, config, mock_graph):
        """Agent.run() returns the content of the last AI message."""
        mock_graph.invoke.return_value = {
            "messages": [
                HumanMessage(content="What is Python?"),
                AIMessage(content="Python is a programming language."),
            ]
        }
        agent = Agent(config=config)
        answer = agent.run("What is Python?")
        assert answer == "Python is a programming language."

    def test_run_builds_correct_initial_state(self, config, mock_graph):
        """Agent.run() passes the correct initial state to the graph."""
        mock_graph.invoke.return_value = {"messages": [AIMessage(content="ok")]}
        agent = Agent(config=config)
        agent.run("hello")

        call_args = mock_graph.invoke.call_args[0][0]
        assert call_args["iteration"] == 0
        assert call_args["max_iterations"] == config.max_iterations
        assert call_args["reflection_notes"] == ""
        assert isinstance(call_args["messages"][0], HumanMessage)

    def test_stream_yields_non_empty_chunks(self, config, mock_graph):
        """Agent.stream() yields content from node outputs."""
        mock_graph.stream.return_value = [
            {"llm_call": {"messages": [AIMessage(content="Hello ")]}},
            {"llm_call": {"messages": [AIMessage(content="World")]}},
        ]
        agent = Agent(config=config)
        chunks = list(agent.stream("hi"))
        assert chunks == ["Hello ", "World"]

    def test_extract_answer_skips_empty_messages(self, config, mock_graph):
        """_extract_answer skips messages with empty content."""
        mock_graph.invoke.return_value = {
            "messages": [
                HumanMessage(content="q"),
                AIMessage(content=""),
                AIMessage(content="The real answer."),
            ]
        }
        agent = Agent(config=config)
        answer = agent.run("q")
        assert answer == "The real answer."

    def test_get_graph_image_returns_none_on_error(self, config, mock_graph):
        """get_graph_image returns None when graphviz is unavailable."""
        mock_graph.get_graph.side_effect = Exception("graphviz not installed")
        agent = Agent(config=config)
        result = agent.get_graph_image()
        assert result is None

    # Tracing is now injected through the Tracer port rather than patched at
    # module level, so these no longer reach into agent_starter_demo.agent.

    def test_run_passes_tracing_config_when_the_tracer_provides_one(
        self, config, mock_graph
    ):
        """Agent.run() forwards the tracer's run config to the graph."""
        mock_graph.invoke.return_value = {
            "messages": [
                HumanMessage(content="q"),
                AIMessage(content="ok"),
            ]
        }
        agent = Agent(config=config, service=_service(mock_graph, config))
        agent.run("hello tracing")

        assert "config" in mock_graph.invoke.call_args.kwargs
        run_config = mock_graph.invoke.call_args.kwargs["config"]
        assert run_config["run_name"] == "langchain-agent-run"
        assert run_config["metadata"]["agent_name"] == config.agent_name

    def test_stream_passes_tracing_config_when_the_tracer_provides_one(
        self, config, mock_graph
    ):
        """Agent.stream() forwards the tracer's run config to the graph."""
        mock_graph.stream.return_value = [
            {"llm_call": {"messages": [AIMessage(content="Hello")]}},
        ]
        agent = Agent(config=config, service=_service(mock_graph, config))
        chunks = list(agent.stream("trace stream"))

        assert chunks == ["Hello"]
        assert "config" in mock_graph.stream.call_args.kwargs

    def test_the_graph_still_gets_a_thread_id_without_langfuse(
        self, config, mock_graph
    ):
        """With Langfuse disabled there is nothing to trace, but a checkpointed
        graph still requires `configurable.thread_id` -- and used to be invoked
        without one, which made every default-configured run fail."""
        mock_graph.invoke.return_value = {"messages": [AIMessage(content="ok")]}
        Agent(config=config).run("no tracing")

        sent = mock_graph.invoke.call_args.kwargs["config"]
        assert "callbacks" not in sent
        assert sent["configurable"]["thread_id"]


class TestTheServiceContract:
    """The manifest and invoke surface all three transports share."""

    @pytest.fixture(autouse=True)
    def patch_build_graph(self, mock_graph):
        with patch("agent_starter_demo.agent.build_graph", return_value=mock_graph):
            yield mock_graph

    def test_a_default_agent_already_offers_a_capability(self, config, mock_graph):
        """A cloned template is a working service with no handler written."""
        agent = Agent(config=config, service=_service(mock_graph, config))

        assert agent.manifest().capability_names() == ("answer_question",)

    def test_the_manifest_carries_the_configured_service_identity(self, mock_graph):
        config = AgentConfig(
            _env_file=None,
            agent_slug="trello-agent",
            agent_version="1.2.0",
            agent_description="Trello operations.",
        )
        agent = Agent(config=config, service=_service(mock_graph, config))

        manifest = agent.manifest()

        assert manifest.name == "trello-agent"
        assert manifest.version == "1.2.0"
        assert manifest.description == "Trello operations."

    def test_invoking_the_default_capability_runs_the_agent(self, config, mock_graph):
        mock_graph.invoke.return_value = {"messages": [AIMessage(content="Paris.")]}
        agent = Agent(config=config, service=_service(mock_graph, config))

        result = agent.invoke(
            CapabilityRequest(
                capability="answer_question",
                arguments={"question": "Capital of France?"},
            )
        )

        assert result.status is ResultStatus.OK
        assert result.data["answer"] == "Paris."

    def test_an_unknown_capability_raises(self, config, mock_graph):
        agent = Agent(config=config, service=_service(mock_graph, config))

        with pytest.raises(UnknownCapabilityError):
            agent.invoke(CapabilityRequest(capability="nope"))

    def test_a_capability_registered_after_construction_is_advertised(
        self, config, mock_graph
    ):
        """The seam for a handler that needs the agent itself."""
        agent = Agent(config=config, service=_service(mock_graph, config))

        agent.register_capability(
            CapabilitySpec(name="echo", summary="Echo.", required_arguments=("text",)),
            lambda arguments: ToolResultEnvelope.ok(arguments["text"], {}),
        )

        assert "echo" in agent.manifest().capability_names()
        result = agent.invoke(
            CapabilityRequest(capability="echo", arguments={"text": "hi"})
        )
        assert result.message == "hi"

    def test_an_injected_registry_replaces_the_default(self, config, mock_graph):
        registry = CapabilityRegistry(name="bare-agent", version="9.9.9")
        agent = Agent(
            config=config,
            service=_service(mock_graph, config),
            capabilities=registry,
        )

        assert agent.manifest().name == "bare-agent"
        assert agent.manifest().capability_names() == ()


_HAS_INSPECTOR = (
    importlib.util.find_spec("agent_starter_demo.infrastructure.inspector") is not None
)


class TestTheInspectorSeam:
    """``Agent`` wraps the graph in a recorder only when the inspector is on.

    These build the real graph with only the chat model scripted, because the
    claim under test is the composition root's wiring, not the recorder.

    The inspector is an optional package that can be deleted as a unit, so the
    tests that need it skip when it is not importable.
    """

    _LLM_BINDINGS = (
        "agent_starter_demo.infrastructure.graph.nodes.build_llm",
        "agent_starter_demo.infrastructure.graph.builder.build_llm",
    )

    @pytest.fixture
    def scripted_llm(self):
        from contextlib import ExitStack

        llm = MagicMock()
        llm.bind_tools.return_value = llm
        llm.invoke.side_effect = [
            AIMessage(content="answer", response_metadata={"finish_reason": "stop"}),
            AIMessage(content="DONE"),
        ]
        with ExitStack() as stack:
            for target in self._LLM_BINDINGS:
                try:
                    stack.enter_context(patch(target, return_value=llm))
                except (AttributeError, ModuleNotFoundError):
                    continue
            yield llm

    @staticmethod
    def _config(**overrides) -> AgentConfig:
        return AgentConfig(
            _env_file=None,
            openai_api_key="test-key",
            max_iterations=1,
            langfuse_enabled_flag=False,
            checkpointer="memory",
            **overrides,
        )

    def test_with_the_inspector_off_the_service_runs_the_bare_graph(self, scripted_llm):
        """Off means off: no wrapper, no recorder, nothing loaded."""
        agent = Agent(config=self._config(inspector_enabled=False))

        assert agent._service._graph is agent._graph

    def test_enabling_an_inspector_that_is_not_installed_says_so(
        self, scripted_llm, monkeypatch
    ):
        """A checkout without the inspector package must fail with a way out."""
        import sys

        monkeypatch.setitem(
            sys.modules, "agent_starter_demo.infrastructure.inspector", None
        )

        with pytest.raises(RuntimeError, match="does not include the inspector"):
            Agent(config=self._config(inspector_enabled=True))

    @pytest.mark.skipif(not _HAS_INSPECTOR, reason="the inspector is not installed")
    def test_with_the_inspector_on_a_run_is_recorded(self, scripted_llm, tmp_path):
        from agent_starter_demo.infrastructure.inspector import (
            JsonlRunStore,
            RecordingGraphRunner,
        )

        agent = Agent(
            config=self._config(inspector_enabled=True, inspector_dir=str(tmp_path))
        )
        assert isinstance(agent._service._graph, RecordingGraphRunner)

        answer = agent.run("What is Python?")

        assert answer == "answer"
        store = JsonlRunStore(tmp_path)
        (run_id,) = store.run_ids()
        events = store.events(run_id)
        assert events[0].input_preview == "What is Python?"
        assert events[0].session_id == agent._session_id
        assert events[-1].event_type.value == "run_completed"

    @pytest.mark.skipif(not _HAS_INSPECTOR, reason="the inspector is not installed")
    def test_reading_history_is_not_recorded_as_a_run(self, scripted_llm, tmp_path):
        """The conversation store keeps the bare graph on purpose."""
        from agent_starter_demo.infrastructure.inspector import JsonlRunStore

        agent = Agent(
            config=self._config(inspector_enabled=True, inspector_dir=str(tmp_path))
        )
        agent.run("What is Python?", thread_id="t1")
        recorded = JsonlRunStore(tmp_path).run_ids()

        agent.history("t1")

        assert JsonlRunStore(tmp_path).run_ids() == recorded
