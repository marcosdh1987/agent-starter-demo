"""Diagnose the LangGraph Studio workflow before it fails in a browser tab.

``make studio-doctor`` runs every check; ``make studio`` runs the quick ones
(``--quick``: no graph build) before starting the server. Each check below
exists because its failure was observed, not imagined:

- ``langgraph`` was not installed at all, so ``make run-dev`` died with
  ``command not found``.
- ``langgraph.json`` named a six-parameter builder, and the Agent Server
  refused it: factories may take 0, 1 or 2 parameters.
- A dev server whose graph failed to load kept its reloader alive and its port
  bound, so the next start silently moved to a random port and the Studio URL
  printed in the docs pointed at nothing.
- Studio runs bypass ``AgentService``, so Langfuse never sees them; a developer
  with tracing enabled reasonably expects otherwise.

Secrets are never printed: a credential check reports *present* or *missing*.
Exit status is 1 when any check fails, 0 otherwise (warnings do not fail).
"""

from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import shutil
import socket
import sys
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import httpx
from dotenv import dotenv_values

from agent_starter_demo.config import AgentConfig

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PORT = 2024
DEFAULT_HOST = "127.0.0.1"

# Which setting carries each provider's credential. Local runtimes have none;
# they are probed for reachability instead.
_CREDENTIALS: dict[str, str] = {
    "openai": "openai_api_key",
    "anthropic": "anthropic_api_key",
    "google": "google_api_key",
}
_LOCAL_RUNTIMES: dict[str, str] = {
    "ollama": "ollama_base_url",
    "lmstudio": "lmstudio_base_url",
}


class Status(str, Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


_ICONS = {Status.OK: "✅", Status.WARN: "⚠️ ", Status.FAIL: "❌"}


@dataclass(frozen=True)
class Check:
    """One diagnostic result."""

    name: str
    status: Status
    detail: str
    hint: str = ""


# ---------------------------------------------------------------------------
# langgraph.json
# ---------------------------------------------------------------------------


def load_manifest(root: Path) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads(
        (root / "langgraph.json").read_text(encoding="utf-8")
    )
    return manifest


def check_manifest(root: Path) -> list[Check]:
    """The manifest parses, uses a path dependency, and names existing files."""
    path = root / "langgraph.json"
    if not path.is_file():
        return [Check("langgraph.json", Status.FAIL, "missing", "Restore it from git.")]
    try:
        manifest = load_manifest(root)
    except json.JSONDecodeError as exc:
        return [Check("langgraph.json", Status.FAIL, f"invalid JSON: {exc}")]

    checks: list[Check] = []
    dependencies = manifest.get("dependencies", [])
    if "." in dependencies:
        checks.append(Check("dependencies", Status.OK, 'path dependency "."'))
    else:
        checks.append(
            Check(
                "dependencies",
                Status.WARN,
                f"{dependencies!r} has no '.' entry",
                'Use "dependencies": ["."] so the server resolves this project.',
            )
        )

    graphs = manifest.get("graphs") or {}
    if not graphs:
        checks.append(Check("graphs", Status.FAIL, "no graphs declared"))
    for name, target in graphs.items():
        file_part, _, attribute = str(target).partition(":")
        if not attribute or not (root / file_part).is_file():
            checks.append(
                Check(f"graph '{name}'", Status.FAIL, f"{target!r} does not resolve")
            )

    env_file = manifest.get("env")
    if isinstance(env_file, str) and not (root / env_file).is_file():
        checks.append(
            Check(
                "env file",
                Status.WARN,
                f"{env_file} not found; the server starts with process env only",
                "cp .env.example .env",
            )
        )
    elif isinstance(env_file, str):
        checks.append(Check("env file", Status.OK, f"{env_file} present"))
    return checks


def _load_target(root: Path, target: str) -> Any:
    """Import a ``path.py:attribute`` target the way the Agent Server does."""
    file_part, _, attribute = target.partition(":")
    module_name = f"_studio_doctor_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, root / file_part)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot import {file_part}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return getattr(module, attribute)


def factory_problem(factory: Any) -> str | None:
    """Why the Agent Server would refuse this graph factory, or ``None``.

    Mirrors ``langgraph_api._factory_utils._classify_factory`` (0.13): a
    callable may take 0, 1 or 2 parameters. With 1 or 2, the server passes its
    own ``RunnableConfig`` and/or ``ServerRuntime`` — never an ``AgentConfig``,
    so a builder whose first parameter is an ``AgentConfig`` must not be named
    directly.
    """
    if not callable(factory):
        return None  # a compiled graph object: nothing to classify
    parameters = list(inspect.signature(factory).parameters.values())
    if len(parameters) > 2:
        names = [p.name for p in parameters]
        return (
            f"takes {len(parameters)} parameters {names}; the Agent Server "
            "accepts 0, 1 or 2"
        )
    for parameter in parameters:
        annotation = str(parameter.annotation)
        if "AgentConfig" in annotation:
            return (
                f"parameter '{parameter.name}' expects an AgentConfig, but the "
                "server passes its RunnableConfig there"
            )
    return None


def check_factories(root: Path) -> list[Check]:
    try:
        graphs = load_manifest(root).get("graphs") or {}
    except (OSError, json.JSONDecodeError):
        return []  # already reported by check_manifest
    checks: list[Check] = []
    for name, target in graphs.items():
        try:
            factory = _load_target(root, str(target))
        except Exception as exc:
            checks.append(
                Check(
                    f"factory '{name}'",
                    Status.FAIL,
                    f"import failed: {type(exc).__name__}: {exc}",
                    "Run `uv sync` so the project package is installed.",
                )
            )
            continue
        problem = factory_problem(factory)
        if problem:
            checks.append(
                Check(
                    f"factory '{name}'",
                    Status.FAIL,
                    problem,
                    "Point langgraph.json at "
                    "infrastructure/graph/studio.py:make_graph.",
                )
            )
        else:
            kind = "async factory" if inspect.iscoroutinefunction(factory) else "ok"
            checks.append(Check(f"factory '{name}'", Status.OK, kind))
    return checks


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def check_uv() -> Check:
    if shutil.which("uv"):
        return Check(
            "uv",
            Status.OK,
            "found; `make studio` runs the pinned CLI via `uv run --with`",
        )
    return Check(
        "uv",
        Status.FAIL,
        "not on PATH",
        "Install uv: https://docs.astral.sh/uv/",
    )


def check_config() -> tuple[Check, AgentConfig | None]:
    try:
        config = AgentConfig()
    except Exception as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return (
            Check(
                "configuration",
                Status.FAIL,
                f"AgentConfig() failed: {first_line}",
                "Fix the setting named above in .env.",
            ),
            None,
        )
    return (
        Check(
            "configuration",
            Status.OK,
            f"provider={config.active_model_provider} model={config.active_model_name}",
        ),
        config,
    )


def check_provider(
    config: AgentConfig, *, http_get: Any = None, timeout: float = 2.0
) -> Check:
    """The active provider has what it needs, without revealing it."""
    provider = config.active_model_provider
    if provider in _CREDENTIALS:
        field = _CREDENTIALS[provider]
        if getattr(config, field, ""):
            return Check("provider credential", Status.OK, f"{field.upper()} present")
        return Check(
            "provider credential",
            Status.FAIL,
            f"{field.upper()} missing for MODEL_PROVIDER={provider}",
            "Set it in .env; the graph builds, but every run fails with 401.",
        )
    if provider in _LOCAL_RUNTIMES:
        url = str(getattr(config, _LOCAL_RUNTIMES[provider]))
        getter = http_get or httpx.get
        try:
            getter(url, timeout=timeout)
        except Exception as exc:
            return Check(
                "provider reachability",
                Status.WARN,
                f"{provider} at {url} unreachable ({type(exc).__name__})",
                f"Start {provider}; runs will fail until it answers.",
            )
        return Check("provider reachability", Status.OK, f"{provider} at {url}")
    return Check(
        "provider credential",
        Status.WARN,
        f"cannot verify credentials for {provider}",
        "Make sure the provider's SDK can find its credentials.",
    )


def check_graph_build(config: AgentConfig) -> Check:
    """Build the exact graph Studio will serve, in this process."""
    from agent_starter_demo.infrastructure.graph.studio import build_studio_graph
    from agent_starter_demo.infrastructure.graph.topology import topology_of

    try:
        graph = build_studio_graph(config)
    except Exception as exc:
        return Check(
            "graph build",
            Status.FAIL,
            f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}",
            "This is the error the Agent Server would log on first access.",
        )
    if graph.checkpointer is not None:
        return Check(
            "graph build",
            Status.FAIL,
            "the graph brings its own checkpointer; the Agent Server refuses it",
        )
    topology = topology_of(graph)
    nodes = [n for n in topology.nodes if not n.startswith("__")]
    return Check(
        "graph build",
        Status.OK,
        f"{len(nodes)} nodes {nodes}, graph_version={topology.fingerprint}",
    )


def check_port(host: str, port: int) -> Check:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return Check(
                "port",
                Status.FAIL,
                f"{host}:{port} is already in use",
                "A previous `langgraph dev` may still be running — its reloader "
                "survives a failed graph load. Find it with "
                f"`lsof -nP -iTCP:{port} -sTCP:LISTEN`, or choose another "
                "port with STUDIO_PORT=<n>.",
            )
    return Check("port", Status.OK, f"{host}:{port} is free")


def _effective_env(name: str, env_file: Path | None) -> str:
    """The value the Agent Server will see for ``name``.

    ``langgraph-api`` applies the manifest's ``env`` file *over* the process
    environment, so a ``.env`` entry beats the ``LANGSMITH_TRACING=false``
    that ``make studio`` exports. Reading only ``os.environ`` would report
    tracing off while the server sends runs to LangSmith.
    """
    if env_file is not None and env_file.is_file():
        value = dotenv_values(env_file).get(name)
        if value is not None:
            return value
    return os.environ.get(name, "")


def check_tracing(
    config: AgentConfig | None, *, env_file: Path | None = None
) -> list[Check]:
    checks: list[Check] = []
    tracing = _effective_env("LANGSMITH_TRACING", env_file).lower() == "true"
    if tracing and not _effective_env("LANGSMITH_API_KEY", env_file):
        checks.append(
            Check(
                "LangSmith tracing",
                Status.WARN,
                "LANGSMITH_TRACING=true without LANGSMITH_API_KEY",
                "Remove it from .env and the shell; `make studio` defaults it "
                "to false, but a .env value wins.",
            )
        )
    else:
        checks.append(
            Check(
                "LangSmith tracing",
                Status.OK,
                "enabled: runs are sent to LangSmith"
                if tracing
                else "disabled (no data leaves this machine)",
            )
        )
    if config is not None and config.langfuse_enabled:
        checks.append(
            Check(
                "Langfuse",
                Status.WARN,
                "enabled, but Studio runs are NOT traced in Langfuse",
                "Langfuse callbacks are attached by AgentService, which Studio "
                "bypasses. Use the API or CLI for traced runs.",
            )
        )
    if config is not None and config.checkpointer != "none":
        checks.append(
            Check(
                "persistence",
                Status.OK,
                f"CHECKPOINTER={config.checkpointer} is ignored under Studio; "
                "threads persist in .langgraph_api/",
            )
        )
    return checks


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_checks(
    root: Path = REPO_ROOT,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    quick: bool = False,
) -> list[Check]:
    checks = [*check_manifest(root), *check_factories(root), check_uv()]
    config_check, config = check_config()
    checks.append(config_check)
    if config is not None and not quick:
        checks.append(check_provider(config))
        checks.append(check_graph_build(config))
    checks.append(check_port(host, port))
    checks.extend(check_tracing(config, env_file=root / ".env"))
    return checks


def render(checks: list[Check]) -> str:
    width = max(len(c.name) for c in checks)
    lines = []
    for check in checks:
        lines.append(
            f"{_ICONS[check.status]} {check.name.ljust(width)}  {check.detail}"
        )
        if check.hint and check.status is not Status.OK:
            lines.append(f"   {' ' * width}  → {check.hint}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--quick", action="store_true", help="Skip the provider and graph checks."
    )
    args = parser.parse_args(argv)

    checks = run_checks(REPO_ROOT, host=args.host, port=args.port, quick=args.quick)
    sys.stdout.write("LangGraph Studio doctor\n" + render(checks) + "\n")
    failed = [c for c in checks if c.status is Status.FAIL]
    if failed:
        sys.stdout.write(f"\n{len(failed)} check(s) failed.\n")
        return 1
    if not args.quick:
        sys.stdout.write(
            "\nReady. `make studio`, then open "
            f"https://smith.langchain.com/studio/?baseUrl=http://{args.host}:{args.port}"
            "\n(Studio's UI is hosted by LangSmith and needs a browser sign-in; "
            "for a fully local view use `make inspector`.)\n"
        )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
