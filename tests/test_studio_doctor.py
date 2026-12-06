"""Tests for ``make studio-doctor`` (``interface/cli/studio_doctor.py``).

Every check in the doctor exists because its failure was observed: a manifest
naming a six-parameter builder, a port still held by a dead dev server, a
missing credential that only surfaces as a 401 in a browser tab. These tests
drive each check through both outcomes, so a check that silently always says
OK cannot ship. They also hold the doctor to its one promise about secrets:
it reports *present* or *missing*, never the value.
"""

from __future__ import annotations

import json
import socket
import textwrap
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.graph import studio
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.interface.cli import studio_doctor
from agent_starter_demo.interface.cli.studio_doctor import Check, Status

FAKE_SECRET = "sk-test-DO-NOT-PRINT-4f1c9a"

_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)


def _config(**overrides: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "_env_file": None,
        "model_provider": "openai",
        "openai_api_key": "test-key",
        "langfuse_enabled_flag": False,
        "mcp_tools_enabled_flag": False,
        "peer_agents_json": "{}",
        "checkpointer": "none",
    }
    values.update(overrides)
    return AgentConfig(**values)


def _write_manifest(root: Path, manifest: dict[str, Any]) -> None:
    (root / "langgraph.json").write_text(json.dumps(manifest), encoding="utf-8")


def _write_module(root: Path, name: str, source: str) -> str:
    (root / name).write_text(textwrap.dedent(source), encoding="utf-8")
    return f"./{name}"


def _by_name(checks: list[Check]) -> dict[str, Check]:
    return {check.name: check for check in checks}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(autouse=True)
def _fresh_studio_cache():
    """``check_graph_build`` goes through the Studio module; keep it clean."""
    studio.reset_studio_graph()
    yield
    studio.reset_studio_graph()


@pytest.fixture
def no_llm():
    """Patch `build_llm` wherever the installed graph shape binds it."""
    mock_llm = MagicMock()
    mock_llm.bind_tools.return_value = mock_llm
    with ExitStack() as stack:
        patched = 0
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=mock_llm))
            except (AttributeError, ModuleNotFoundError):
                continue
            patched += 1
        assert patched, "no build_llm binding found — the graph would call out"
        yield mock_llm


# ---------------------------------------------------------------------------
# check_manifest
# ---------------------------------------------------------------------------


class TestCheckManifest:
    def test_a_missing_manifest_fails(self, tmp_path):
        checks = studio_doctor.check_manifest(tmp_path)

        assert [(c.name, c.status) for c in checks] == [("langgraph.json", Status.FAIL)]
        assert checks[0].detail == "missing"

    def test_invalid_json_fails(self, tmp_path):
        (tmp_path / "langgraph.json").write_text("{not json", encoding="utf-8")

        checks = studio_doctor.check_manifest(tmp_path)

        assert len(checks) == 1
        assert checks[0].status is Status.FAIL
        assert "invalid JSON" in checks[0].detail

    def test_a_path_dependency_is_ok(self, tmp_path):
        target = _write_module(tmp_path, "graph.py", "graph = object()\n")
        _write_manifest(
            tmp_path, {"dependencies": ["."], "graphs": {"agent": f"{target}:graph"}}
        )

        checks = _by_name(studio_doctor.check_manifest(tmp_path))

        assert checks["dependencies"].status is Status.OK

    def test_no_path_dependency_warns(self, tmp_path):
        """Without ``"."`` the server cannot resolve this project's package."""
        target = _write_module(tmp_path, "graph.py", "graph = object()\n")
        _write_manifest(
            tmp_path,
            {"dependencies": ["langchain"], "graphs": {"agent": f"{target}:graph"}},
        )

        dependency = _by_name(studio_doctor.check_manifest(tmp_path))["dependencies"]

        assert dependency.status is Status.WARN
        assert '"dependencies": ["."]' in dependency.hint

    def test_no_graphs_fails(self, tmp_path):
        _write_manifest(tmp_path, {"dependencies": ["."], "graphs": {}})

        graphs = _by_name(studio_doctor.check_manifest(tmp_path))["graphs"]

        assert graphs.status is Status.FAIL

    @pytest.mark.parametrize(
        "target",
        [
            "./missing.py:make_graph",  # the file does not exist
            "./graph.py",  # no ':attribute' part
        ],
    )
    def test_an_unresolvable_graph_target_fails(self, tmp_path, target):
        _write_module(tmp_path, "graph.py", "graph = object()\n")
        _write_manifest(tmp_path, {"dependencies": ["."], "graphs": {"agent": target}})

        check = _by_name(studio_doctor.check_manifest(tmp_path))["graph 'agent'"]

        assert check.status is Status.FAIL
        assert "does not resolve" in check.detail

    def test_a_missing_env_file_warns(self, tmp_path):
        """The server still starts, but with process env only — worth knowing."""
        target = _write_module(tmp_path, "graph.py", "graph = object()\n")
        _write_manifest(
            tmp_path,
            {"dependencies": ["."], "graphs": {"a": f"{target}:graph"}, "env": ".env"},
        )

        env = _by_name(studio_doctor.check_manifest(tmp_path))["env file"]

        assert env.status is Status.WARN
        assert env.hint == "cp .env.example .env"

    def test_a_present_env_file_is_ok(self, tmp_path):
        target = _write_module(tmp_path, "graph.py", "graph = object()\n")
        (tmp_path / ".env").write_text("MODEL_PROVIDER=openai\n", encoding="utf-8")
        _write_manifest(
            tmp_path,
            {"dependencies": ["."], "graphs": {"a": f"{target}:graph"}, "env": ".env"},
        )

        env = _by_name(studio_doctor.check_manifest(tmp_path))["env file"]

        assert env.status is Status.OK

    def test_no_env_key_means_no_env_check(self, tmp_path):
        target = _write_module(tmp_path, "graph.py", "graph = object()\n")
        _write_manifest(
            tmp_path, {"dependencies": ["."], "graphs": {"a": f"{target}:graph"}}
        )

        assert "env file" not in _by_name(studio_doctor.check_manifest(tmp_path))

    def test_the_repository_manifest_has_no_failures(self):
        checks = studio_doctor.check_manifest(studio_doctor.REPO_ROOT)

        assert [c for c in checks if c.status is Status.FAIL] == []


# ---------------------------------------------------------------------------
# factory_problem
# ---------------------------------------------------------------------------


def _zero() -> None: ...


def _one(config) -> None: ...


def _two(config, runtime) -> None: ...


def _three(a, b, c) -> None: ...


def _wants_agent_config(config: AgentConfig) -> None: ...


def _wants_optional_agent_config(config: AgentConfig | None = None) -> None: ...


class TestFactoryProblem:
    @pytest.mark.parametrize("factory", [_zero, _one, _two])
    def test_zero_one_or_two_parameters_are_accepted(self, factory):
        assert studio_doctor.factory_problem(factory) is None

    def test_three_parameters_are_refused(self):
        problem = studio_doctor.factory_problem(_three)

        assert problem is not None
        assert "takes 3 parameters" in problem
        assert "accepts 0, 1 or 2" in problem

    @pytest.mark.parametrize(
        "factory", [_wants_agent_config, _wants_optional_agent_config]
    )
    def test_an_agent_config_parameter_is_refused(self, factory):
        """The server would pass its own RunnableConfig where AgentConfig is due."""
        problem = studio_doctor.factory_problem(factory)

        assert problem is not None
        assert "AgentConfig" in problem
        assert "'config'" in problem

    def test_a_compiled_graph_object_is_not_classified(self):
        """A non-callable target is a graph, not a factory: nothing to check."""
        assert studio_doctor.factory_problem(object()) is None

    def test_the_old_builder_target_is_refused(self):
        """The exact regression: ``builder.py:build_graph`` broke ``langgraph dev``."""
        problem = studio_doctor.factory_problem(build_graph)

        assert problem is not None
        assert "accepts 0, 1 or 2" in problem

    def test_the_studio_entrypoint_is_accepted(self):
        assert studio_doctor.factory_problem(studio.make_graph) is None


# ---------------------------------------------------------------------------
# check_factories
# ---------------------------------------------------------------------------


class TestCheckFactories:
    def _manifest_for(self, root: Path, source: str, attribute: str) -> None:
        target = _write_module(root, "entry.py", source)
        _write_manifest(
            root, {"dependencies": ["."], "graphs": {"agent": f"{target}:{attribute}"}}
        )

    def test_an_async_zero_arg_factory_passes(self, tmp_path):
        self._manifest_for(
            tmp_path, "async def make_graph():\n    return object()\n", "make_graph"
        )

        (check,) = studio_doctor.check_factories(tmp_path)

        assert check == Check("factory 'agent'", Status.OK, "async factory")

    def test_a_sync_factory_passes(self, tmp_path):
        self._manifest_for(
            tmp_path, "def make_graph(config):\n    pass\n", "make_graph"
        )

        (check,) = studio_doctor.check_factories(tmp_path)

        assert (check.status, check.detail) == (Status.OK, "ok")

    def test_a_graph_object_passes(self, tmp_path):
        self._manifest_for(tmp_path, "graph = object()\n", "graph")

        (check,) = studio_doctor.check_factories(tmp_path)

        assert check.status is Status.OK

    def test_a_six_parameter_builder_fails_with_a_hint(self, tmp_path):
        self._manifest_for(
            tmp_path,
            """
            def build_graph(config=None, tools=None, checkpointer=None, *,
                            policy=None, facts_from_state=None, tool_choice=None):
                pass
            """,
            "build_graph",
        )

        (check,) = studio_doctor.check_factories(tmp_path)

        assert check.status is Status.FAIL
        assert "takes 6 parameters" in check.detail
        assert "studio.py:make_graph" in check.hint

    def test_a_module_that_fails_to_import_fails(self, tmp_path):
        self._manifest_for(tmp_path, "raise ImportError('no such package')\n", "x")

        (check,) = studio_doctor.check_factories(tmp_path)

        assert check.status is Status.FAIL
        assert "import failed: ImportError: no such package" in check.detail

    def test_a_missing_attribute_fails(self, tmp_path):
        self._manifest_for(tmp_path, "graph = object()\n", "make_graph")

        (check,) = studio_doctor.check_factories(tmp_path)

        assert check.status is Status.FAIL
        assert "AttributeError" in check.detail

    @pytest.mark.parametrize("content", [None, "{not json"])
    def test_an_unreadable_manifest_is_left_to_check_manifest(self, tmp_path, content):
        """Reported once, by ``check_manifest``, not twice."""
        if content is not None:
            (tmp_path / "langgraph.json").write_text(content, encoding="utf-8")

        assert studio_doctor.check_factories(tmp_path) == []

    def test_the_repository_factory_passes(self):
        checks = studio_doctor.check_factories(studio_doctor.REPO_ROOT)

        assert checks
        assert all(c.status is Status.OK for c in checks), checks


# ---------------------------------------------------------------------------
# check_uv / check_config
# ---------------------------------------------------------------------------


def test_uv_found_is_ok(monkeypatch):
    monkeypatch.setattr(studio_doctor.shutil, "which", lambda name: "/usr/bin/uv")

    assert studio_doctor.check_uv().status is Status.OK


def test_uv_missing_fails(monkeypatch):
    """``make studio`` runs the pinned CLI through uv; without it nothing starts."""
    monkeypatch.setattr(studio_doctor.shutil, "which", lambda name: None)

    check = studio_doctor.check_uv()

    assert check.status is Status.FAIL
    assert "astral.sh/uv" in check.hint


def test_a_valid_configuration_is_returned(monkeypatch):
    monkeypatch.setattr(studio_doctor, "AgentConfig", lambda: _config())

    check, config = studio_doctor.check_config()

    assert check.status is Status.OK
    assert "provider=openai" in check.detail
    assert isinstance(config, AgentConfig)


def test_a_broken_configuration_fails_with_its_first_line(monkeypatch):
    def broken() -> AgentConfig:
        raise ValueError("MAX_TOKENS is not an integer\nfull pydantic dump")

    monkeypatch.setattr(studio_doctor, "AgentConfig", broken)

    check, config = studio_doctor.check_config()

    assert config is None
    assert check.status is Status.FAIL
    assert check.detail == "AgentConfig() failed: MAX_TOKENS is not an integer"
    assert "full pydantic dump" not in check.detail


def test_a_message_less_configuration_error_names_its_type(monkeypatch):
    def broken() -> AgentConfig:
        raise KeyError

    monkeypatch.setattr(studio_doctor, "AgentConfig", broken)

    check, _ = studio_doctor.check_config()

    assert check.detail == "AgentConfig() failed: KeyError"


# ---------------------------------------------------------------------------
# check_provider
# ---------------------------------------------------------------------------


class TestCheckProvider:
    @pytest.mark.parametrize(
        ("provider", "field"),
        [
            ("openai", "openai_api_key"),
            ("anthropic", "anthropic_api_key"),
            ("google", "google_api_key"),
        ],
    )
    def test_a_missing_credential_fails(self, provider, field):
        config = _config(model_provider=provider, **{field: ""})

        check = studio_doctor.check_provider(config)

        assert check.status is Status.FAIL
        assert f"{field.upper()} missing" in check.detail
        assert "401" in check.hint

    @pytest.mark.parametrize(
        ("provider", "field"),
        [
            ("openai", "openai_api_key"),
            ("anthropic", "anthropic_api_key"),
            ("google", "google_api_key"),
        ],
    )
    def test_a_present_credential_passes_without_being_printed(self, provider, field):
        config = _config(model_provider=provider, **{field: FAKE_SECRET})

        check = studio_doctor.check_provider(config)

        assert check.status is Status.OK
        assert check.detail == f"{field.upper()} present"
        assert FAKE_SECRET not in studio_doctor.render([check])

    @pytest.mark.parametrize(
        ("provider", "url"),
        [
            ("ollama", "http://localhost:11434"),
            ("lmstudio", "http://localhost:1234/v1"),
        ],
    )
    def test_an_unreachable_local_runtime_warns(self, provider, url):
        """A warning, not a failure: the graph still builds without it."""

        def refused(target: str, timeout: float) -> None:
            raise ConnectionError("refused")

        config = _config(
            model_provider=provider,
            model_name="served-model",  # LM Studio has no default model id
            ollama_base_url="http://localhost:11434",
            lmstudio_base_url="http://localhost:1234/v1",
        )

        check = studio_doctor.check_provider(config, http_get=refused)

        assert check.status is Status.WARN
        assert check.name == "provider reachability"
        assert f"{provider} at {url} unreachable (ConnectionError)" == check.detail

    def test_a_reachable_local_runtime_passes(self):
        calls: list[tuple[str, float]] = []

        def answers(target: str, timeout: float) -> object:
            calls.append((target, timeout))
            return object()

        config = _config(model_provider="ollama", ollama_base_url="http://ollama:11434")

        check = studio_doctor.check_provider(config, http_get=answers, timeout=0.5)

        assert check.status is Status.OK
        assert calls == [("http://ollama:11434", 0.5)]

    def test_the_default_probe_is_looked_up_at_call_time(self, monkeypatch):
        """A probe bound at import could not be stubbed, and would hit the network."""
        calls: list[str] = []
        monkeypatch.setattr(
            studio_doctor.httpx, "get", lambda url, timeout: calls.append(url)
        )

        studio_doctor.check_provider(_config(model_provider="ollama"))

        assert len(calls) == 1

    def test_a_provider_without_a_known_credential_warns(self):
        check = studio_doctor.check_provider(_config(model_provider="bedrock"))

        assert check.status is Status.WARN
        assert "cannot verify credentials for bedrock" in check.detail

    def test_an_unregistered_provider_warns(self):
        check = studio_doctor.check_provider(
            SimpleNamespace(active_model_provider="mystery")  # type: ignore[arg-type]
        )

        assert check.status is Status.WARN


# ---------------------------------------------------------------------------
# check_graph_build
# ---------------------------------------------------------------------------


class TestCheckGraphBuild:
    def test_the_real_graph_builds_offline(self, no_llm):
        """The exact graph Studio serves, compiled in-process, no model called."""
        check = studio_doctor.check_graph_build(_config(checkpointer="memory"))

        assert check.status is Status.OK, check.detail
        # `escalate` exists in every graph shape; `llm_call` need not (a
        # single-call graph may name its node differently).
        assert "escalate" in check.detail
        assert "graph_version=" in check.detail
        assert "__start__" not in check.detail
        no_llm.invoke.assert_not_called()

    def test_a_build_error_fails_with_its_first_line(self, monkeypatch):
        def broken(config: AgentConfig) -> Any:
            raise RuntimeError("provider client exploded\ntraceback noise")

        monkeypatch.setattr(studio, "build_studio_graph", broken)

        check = studio_doctor.check_graph_build(_config())

        assert check.status is Status.FAIL
        assert check.detail == "RuntimeError: provider client exploded"

    def test_a_message_less_build_error_names_its_type(self, monkeypatch):
        def broken(config: AgentConfig) -> Any:
            raise RuntimeError

        monkeypatch.setattr(studio, "build_studio_graph", broken)

        assert studio_doctor.check_graph_build(_config()).detail == "RuntimeError: "

    def test_a_graph_with_its_own_checkpointer_fails(self, monkeypatch):
        """The Agent Server refuses it; say so before the server does."""
        monkeypatch.setattr(
            studio,
            "build_studio_graph",
            lambda config: SimpleNamespace(checkpointer=object()),
        )

        check = studio_doctor.check_graph_build(_config())

        assert check.status is Status.FAIL
        assert "checkpointer" in check.detail


# ---------------------------------------------------------------------------
# check_port
# ---------------------------------------------------------------------------


def test_a_busy_port_fails_with_a_way_out():
    """A surviving dev server moves the next one to a random port, silently."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        port = blocker.getsockname()[1]

        check = studio_doctor.check_port("127.0.0.1", port)

    assert check.status is Status.FAIL
    assert f"lsof -nP -iTCP:{port}" in check.hint
    assert "STUDIO_PORT" in check.hint


def test_a_free_port_passes():
    port = _free_port()

    check = studio_doctor.check_port("127.0.0.1", port)

    assert check.status is Status.OK
    assert check.detail == f"127.0.0.1:{port} is free"


# ---------------------------------------------------------------------------
# check_tracing
# ---------------------------------------------------------------------------


class TestCheckTracing:
    def test_langsmith_tracing_without_a_key_warns(self, monkeypatch):
        monkeypatch.setenv("LANGSMITH_TRACING", "true")
        monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)

        (langsmith,) = studio_doctor.check_tracing(None)

        assert langsmith.status is Status.WARN
        assert "LANGSMITH_API_KEY" in langsmith.detail

    def test_langsmith_tracing_with_a_key_is_ok_and_the_key_stays_private(
        self, monkeypatch
    ):
        monkeypatch.setenv("LANGSMITH_TRACING", "TRUE")
        monkeypatch.setenv("LANGSMITH_API_KEY", FAKE_SECRET)

        checks = studio_doctor.check_tracing(None)

        assert _by_name(checks)["LangSmith tracing"].detail.startswith("enabled")
        assert FAKE_SECRET not in studio_doctor.render(checks)

    def test_tracing_off_says_nothing_leaves_the_machine(self, monkeypatch):
        monkeypatch.delenv("LANGSMITH_TRACING", raising=False)

        (langsmith,) = studio_doctor.check_tracing(None)

        assert langsmith.status is Status.OK
        assert "no data leaves this machine" in langsmith.detail

    def test_langfuse_enabled_warns_that_studio_is_untraced(self, monkeypatch):
        """Studio bypasses AgentService, so Langfuse never sees its runs."""
        monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
        config = _config(
            langfuse_enabled_flag=True,
            langfuse_secret_key=FAKE_SECRET,
            langfuse_public_key="pk-test",
        )

        checks = studio_doctor.check_tracing(config)
        langfuse = _by_name(checks)["Langfuse"]

        assert langfuse.status is Status.WARN
        assert "NOT traced" in langfuse.detail
        assert FAKE_SECRET not in studio_doctor.render(checks)

    def test_a_configured_checkpointer_is_noted_as_ignored(self, monkeypatch):
        monkeypatch.delenv("LANGSMITH_TRACING", raising=False)

        checks = _by_name(studio_doctor.check_tracing(_config(checkpointer="sqlite")))

        assert checks["persistence"].status is Status.OK
        assert "CHECKPOINTER=sqlite is ignored" in checks["persistence"].detail
        assert "Langfuse" not in checks

    def test_no_checkpointer_means_no_persistence_note(self, monkeypatch):
        monkeypatch.delenv("LANGSMITH_TRACING", raising=False)

        checks = _by_name(studio_doctor.check_tracing(_config(checkpointer="none")))

        assert "persistence" not in checks


# ---------------------------------------------------------------------------
# render
# ---------------------------------------------------------------------------


def test_render_shows_icons_and_hints_only_where_action_is_needed():
    checks = [
        Check("ok-check", Status.OK, "fine", hint="never shown"),
        Check("warn", Status.WARN, "careful", hint="do this"),
        Check("fail", Status.FAIL, "broken", hint="fix that"),
    ]

    lines = studio_doctor.render(checks).splitlines()

    assert lines[0].startswith("✅ ok-check")
    assert lines[1].startswith("⚠️  warn    ")
    assert lines[2].strip() == "→ do this"
    assert lines[3].startswith("❌ fail    ")
    assert lines[4].strip() == "→ fix that"
    assert len(lines) == 5
    assert "never shown" not in studio_doctor.render(checks)


def test_render_aligns_details_on_the_longest_name():
    output = studio_doctor.render(
        [Check("a", Status.OK, "x"), Check("longer-name", Status.OK, "y")]
    )

    first, second = output.splitlines()
    assert first.index("x") == second.index("y")


# ---------------------------------------------------------------------------
# run_checks
# ---------------------------------------------------------------------------


class TestRunChecks:
    @pytest.fixture
    def tmp_root(self, tmp_path):
        target = _write_module(
            tmp_path, "entry.py", "async def make_graph():\n    return None\n"
        )
        _write_manifest(
            tmp_path,
            {"dependencies": ["."], "graphs": {"agent": f"{target}:make_graph"}},
        )
        return tmp_path

    def test_quick_skips_the_provider_and_the_graph_build(self, tmp_root, monkeypatch):
        """``make studio`` runs ``--quick`` before every start; it must stay cheap."""
        monkeypatch.setattr(
            studio_doctor,
            "check_config",
            lambda: (Check("configuration", Status.OK, ""), _config()),
        )
        monkeypatch.setattr(
            studio_doctor, "check_graph_build", MagicMock(side_effect=AssertionError)
        )
        monkeypatch.setattr(
            studio_doctor, "check_provider", MagicMock(side_effect=AssertionError)
        )

        names = [
            c.name
            for c in studio_doctor.run_checks(tmp_root, port=_free_port(), quick=True)
        ]

        assert names[:4] == ["dependencies", "factory 'agent'", "uv", "configuration"]
        assert "port" in names
        assert "LangSmith tracing" in names
        assert "graph build" not in names

    def test_the_full_run_includes_the_provider_and_the_graph_build(
        self, tmp_root, monkeypatch
    ):
        config = _config()
        monkeypatch.setattr(
            studio_doctor,
            "check_config",
            lambda: (Check("configuration", Status.OK, ""), config),
        )
        monkeypatch.setattr(
            studio_doctor,
            "check_provider",
            lambda c: Check("provider credential", Status.OK, ""),
        )
        monkeypatch.setattr(
            studio_doctor,
            "check_graph_build",
            lambda c: Check("graph build", Status.OK, ""),
        )

        names = [c.name for c in studio_doctor.run_checks(tmp_root, port=_free_port())]

        assert {"provider credential", "graph build", "port"} <= set(names)

    def test_a_broken_configuration_skips_the_checks_that_need_it(
        self, tmp_root, monkeypatch
    ):
        monkeypatch.setattr(
            studio_doctor,
            "check_config",
            lambda: (Check("configuration", Status.FAIL, "bad"), None),
        )

        names = [c.name for c in studio_doctor.run_checks(tmp_root, port=_free_port())]

        assert "graph build" not in names
        assert "provider credential" not in names
        assert "port" in names

    def test_a_full_run_never_prints_the_credential(
        self, tmp_root, monkeypatch, no_llm
    ):
        """End to end through the real config, provider and graph checks."""
        monkeypatch.setenv("MODEL_PROVIDER", "openai")
        monkeypatch.setenv("MODEL_NAME", "")
        monkeypatch.setenv("OPENAI_API_KEY", FAKE_SECRET)
        monkeypatch.setenv("MCP_TOOLS_ENABLED", "false")
        monkeypatch.setenv("PEER_AGENTS_JSON", "{}")
        monkeypatch.setenv("LANGSMITH_API_KEY", FAKE_SECRET)

        checks = studio_doctor.run_checks(tmp_root, port=_free_port())
        output = studio_doctor.render(checks)

        assert _by_name(checks)["provider credential"].status is Status.OK
        assert FAKE_SECRET not in output


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


class TestMain:
    def _stub_checks(self, monkeypatch, checks: list[Check]) -> dict[str, Any]:
        received: dict[str, Any] = {}

        def fake_run_checks(root: Path, **kwargs: Any) -> list[Check]:
            received.update(root=root, **kwargs)
            return checks

        monkeypatch.setattr(studio_doctor, "run_checks", fake_run_checks)
        return received

    def test_all_ok_exits_zero_and_prints_the_studio_url(self, monkeypatch, capsys):
        self._stub_checks(monkeypatch, [Check("uv", Status.OK, "found")])

        assert studio_doctor.main(["--port", "2999"]) == 0

        out = capsys.readouterr().out
        assert out.startswith("LangGraph Studio doctor\n")
        assert "Ready." in out
        assert "baseUrl=http://127.0.0.1:2999" in out

    def test_warnings_do_not_fail(self, monkeypatch):
        self._stub_checks(monkeypatch, [Check("env file", Status.WARN, "missing")])

        assert studio_doctor.main([]) == 0

    def test_one_failure_exits_one(self, monkeypatch, capsys):
        self._stub_checks(
            monkeypatch,
            [Check("uv", Status.OK, "found"), Check("port", Status.FAIL, "busy")],
        )

        assert studio_doctor.main([]) == 1

        out = capsys.readouterr().out
        assert "1 check(s) failed." in out
        assert "Ready." not in out

    def test_quick_is_forwarded_and_skips_the_ready_banner(self, monkeypatch, capsys):
        received = self._stub_checks(monkeypatch, [Check("uv", Status.OK, "found")])

        assert studio_doctor.main(["--quick", "--host", "0.0.0.0", "--port", "1"]) == 0

        assert received == {
            "root": studio_doctor.REPO_ROOT,
            "host": "0.0.0.0",
            "port": 1,
            "quick": True,
        }
        assert "Ready." not in capsys.readouterr().out


def test_tracing_enabled_in_env_file_is_reported_even_when_the_shell_says_off(
    tmp_path, monkeypatch
):
    """``langgraph-api`` applies ``.env`` over the process environment."""
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("LANGSMITH_TRACING=true\n")

    checks = studio_doctor.check_tracing(None, env_file=env_file)

    tracing = _by_name(checks)["LangSmith tracing"]
    assert tracing.status is Status.WARN
