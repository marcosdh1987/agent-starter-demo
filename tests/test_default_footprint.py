"""What a default agent loads, and what it must be able to run without.

The template has to stay usable for a small, single-purpose agent, so the
default path is held to two promises, each checked in a fresh interpreter:

- **Disabled capabilities are not loaded.** With nothing opted into, building
  and running an agent imports no observability SDK, no MCP client, no web
  framework, no scheduler and no provider SDK other than the configured one.
- **Nothing reaches for a service.** The whole construct-and-run path completes
  with every outbound socket refused, apart from the model call itself, which
  the probe replaces.

Import counts alone would miss both: a module can be small and still open a
connection, or be one import and pull in two hundred.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

PROBE = textwrap.dedent(
    """
    import json, os, socket, sys

    attempts = []

    def refuse(self, address, *args, **kwargs):
        attempts.append(str(address))
        raise OSError("network disabled by the footprint probe")

    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse

    from unittest.mock import patch
    from langchain_core.messages import AIMessage

    from agent_starter_demo.agent import Agent
    from agent_starter_demo.config import AgentConfig


    class Model:
        def bind_tools(self, *args, **kwargs):
            return self

        def invoke(self, messages, *args, **kwargs):
            return AIMessage("DONE", response_metadata={"finish_reason": "stop"})


    targets = [
        "agent_starter_demo.infrastructure.graph.nodes.build_llm",
        "agent_starter_demo.infrastructure.graph.builder.build_llm",
    ]
    patches = []
    for target in targets:
        try:
            active = patch(target, return_value=Model())
            active.start()
            patches.append(active)
        except (AttributeError, ModuleNotFoundError):
            pass

    agent = Agent(config=AgentConfig(_env_file=None))
    answer = agent.run("hello")
    threaded = agent.run("hello again", thread_id="t")

    tops = sorted({name.split(".")[0] for name in sys.modules})
    print(json.dumps({
        "answer": str(answer),
        "threaded": str(threaded),
        "attempts": attempts,
        "top_level": tops,
        "package_modules": sorted(
            name for name in sys.modules if name.startswith("agent_starter_demo")
        ),
    }))
    """
)

# Top-level packages that belong to an opt-in capability. None may be imported
# by an agent that opted into nothing.
#
# `opentelemetry` is absent on purpose: a provider SDK imports its API package
# on its own, so its presence says nothing about this package's choices.
OPT_IN_PACKAGES = {
    "langfuse": "observability backend (LANGFUSE_ENABLED)",
    "mcp": "MCP client (MCP_TOOLS_ENABLED)",
    "langchain_mcp_adapters": "MCP client (MCP_TOOLS_ENABLED)",
    "fastapi": "HTTP transport (interface/api)",
    "starlette": "HTTP transport (interface/api)",
    "uvicorn": "HTTP transport (interface/api)",
    "apscheduler": "scheduler",
    "sqlalchemy": "external database",
    "aiosqlite": "sqlite checkpointer (CHECKPOINTER=sqlite)",
    "IPython": "notebook tooling",
    "ipykernel": "notebook tooling",
    "playwright": "browser automation (the browser extra)",
}

# Subpackages of this package that are opt-in by construction.
OPT_IN_SUBPACKAGES = (
    "agent_starter_demo.infrastructure.inspector",
    "agent_starter_demo.infrastructure.skills",
    "agent_starter_demo.infrastructure.graph.skills",
    "agent_starter_demo.infrastructure.graph.subagents",
    "agent_starter_demo.infrastructure.tools.mcp",
    "agent_starter_demo.infrastructure.tools.remote_agent",
    "agent_starter_demo.infrastructure.tools.dynamic",
    "agent_starter_demo.infrastructure.batch",
    "agent_starter_demo.domain.skills",
    "agent_starter_demo.domain.browser",
    "agent_starter_demo.application.browser_service",
    "agent_starter_demo.infrastructure.browser",
    "agent_starter_demo.infrastructure.tools.browser",
    "agent_starter_demo.interface",
)


@pytest.fixture(scope="module")
def default_run() -> dict:
    """Build and run a default agent in a clean interpreter, offline."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.endswith("_API_KEY")
        and not key.startswith(("LANGFUSE", "LANFUSE", "LANGSMITH", "MCP_", "PEER_"))
        and key not in {"CHECKPOINTER", "INSPECTOR_ENABLED", "MODEL_PROVIDER"}
    }
    env.update(
        PYTHONPATH=str(SRC),
        OPENAI_API_KEY="sk-not-a-real-key",
        MODEL_PROVIDER="openai",
    )
    completed = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", PROBE],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_a_default_agent_builds_and_runs_with_the_network_refused(default_run):
    assert default_run["answer"] == "DONE"
    assert default_run["threaded"] == "DONE"
    assert default_run["attempts"] == []


@pytest.mark.parametrize("package", sorted(OPT_IN_PACKAGES))
def test_an_opt_in_dependency_is_not_imported_by_default(default_run, package):
    assert package not in default_run["top_level"], (
        f"'{package}' ({OPT_IN_PACKAGES[package]}) was imported by an agent "
        "that opted into nothing."
    )


def test_opt_in_subpackages_are_not_imported_by_default(default_run):
    loaded = [
        name
        for name in default_run["package_modules"]
        if name.startswith(OPT_IN_SUBPACKAGES)
    ]

    assert loaded == []


# Opt-in capabilities that ship as an extra and must stay out of the base
# install: a project that never asked for a browser does not download one.
EXTRA_ONLY = {"playwright": "browser"}


@pytest.mark.parametrize("package", sorted(EXTRA_ONLY))
def test_an_extra_only_package_is_not_a_base_dependency(package):
    project = tomllib.loads(
        (SRC.parent / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]
    base = [requirement.split()[0].lower() for requirement in project["dependencies"]]

    assert not any(name.startswith(package) for name in base), (
        f"'{package}' is a base dependency; it belongs in the "
        f"'{EXTRA_ONLY[package]}' extra."
    )
    extra = project.get("optional-dependencies", {}).get(EXTRA_ONLY[package], [])
    assert any(requirement.startswith(package) for requirement in extra)
