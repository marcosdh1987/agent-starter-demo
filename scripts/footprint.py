"""Measure what a default agent costs to install, start and hold in memory.

Counting imported modules says little: one import can pull in two hundred
others or open a connection. This reports the things that are actually paid:

- the size of the installed environment and how many distributions it holds,
  with the largest ones named;
- wall-clock time and peak resident memory, in a fresh interpreter each time,
  for four steps: a bare interpreter, importing the package, building a
  default ``Agent`` and importing the HTTP app;
- which opt-in dependencies each step loaded.

Every probe runs with outbound sockets refused, so a default path that starts
reaching for a service fails here.

.. code-block:: bash

    make footprint            # table
    make footprint JSON=1     # raw numbers

The numbers describe *this* environment. For the size of a production install,
build one without the dev group and point ``--site-packages`` at it; the recipe
is in ``docs/architecture/footprint.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import sysconfig
from importlib import metadata
from pathlib import Path
from typing import Any

MODES = ("python", "import", "agent", "api")

# Top-level packages that belong to an opt-in capability or an optional
# provider. Reported as loaded or not, per step.
WATCHED = (
    "langfuse",
    "mcp",
    "langchain_mcp_adapters",
    "fastapi",
    "starlette",
    "anthropic",
    "langchain_anthropic",
    "boto3",
    "langchain_aws",
    "langchain_google_genai",
    "langchain_ollama",
    "openai",
    "langchain_openai",
    "langchain_community",
    "wikipedia",
    "numpy",
    "sqlalchemy",
    "IPython",
    "ipykernel",
)

PROBE = """
import json, os, resource, socket, sys, time

mode = sys.argv[1]
watched = sys.argv[2].split(",")
attempts = []

def refuse(self, address, *args, **kwargs):
    attempts.append(str(address))
    raise OSError("network disabled by the footprint probe")

socket.socket.connect = refuse
socket.socket.connect_ex = refuse

started = time.perf_counter()
if mode == "import":
    import agent_starter_demo.agent
elif mode == "agent":
    from agent_starter_demo.agent import Agent
    from agent_starter_demo.config import AgentConfig
    Agent(config=AgentConfig(_env_file=None), tools=[])
elif mode == "api":
    import agent_starter_demo.interface.api.app
elapsed = time.perf_counter() - started

peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
tops = {name.split(".")[0] for name in sys.modules}
print(json.dumps({
    "seconds": elapsed,
    "peak_rss_mb": peak / divisor,
    "modules": len(sys.modules),
    "package_modules": sum(name.startswith("agent_starter_demo") for name in sys.modules),
    "loaded": sorted(name for name in watched if name in tops),
    "network_attempts": attempts,
}))
"""


def _probe_environment() -> dict[str, str]:
    """An environment with no credentials, no opt-in settings and one provider."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.endswith("_API_KEY")
        and not key.startswith(("LANGFUSE", "LANFUSE", "LANGSMITH", "MCP_", "PEER_"))
        and key not in {"CHECKPOINTER", "INSPECTOR_ENABLED", "MODEL_PROVIDER"}
    }
    env.update(OPENAI_API_KEY="sk-not-a-real-key", MODEL_PROVIDER="openai")
    return env


def probe(mode: str, python: str) -> dict[str, Any]:
    """Run one step in a fresh interpreter and return what it reported."""
    completed = subprocess.run(
        [python, "-W", "ignore", "-c", PROBE, mode, ",".join(WATCHED)],
        capture_output=True,
        text=True,
        env=_probe_environment(),
        timeout=300,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"probe '{mode}' failed:\n{completed.stderr[-2000:]}")
    return dict(json.loads(completed.stdout.strip().splitlines()[-1]))


def measure_startup(python: str, repeat: int) -> dict[str, dict[str, Any]]:
    """Run every step ``repeat`` times and keep the medians.

    One extra run comes first and is thrown away: it pays for writing bytecode
    caches, which is a cost of the first start after an install, not of a start.
    """
    results: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        probe(mode, python)
        runs = [probe(mode, python) for _ in range(repeat)]
        results[mode] = {
            "seconds": statistics.median(run["seconds"] for run in runs),
            "peak_rss_mb": statistics.median(run["peak_rss_mb"] for run in runs),
            "modules": runs[-1]["modules"],
            "package_modules": runs[-1]["package_modules"],
            "loaded": runs[-1]["loaded"],
            "network_attempts": sorted(
                {attempt for run in runs for attempt in run["network_attempts"]}
            ),
        }
    return results


def _directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def measure_install(site_packages: Path, top: int) -> dict[str, Any]:
    """Size the environment at ``site_packages``, naming its largest entries."""
    entries = [
        (
            item.name,
            _directory_size(item) if item.is_dir() else item.stat().st_size,
        )
        for item in site_packages.iterdir()
        if not item.name.endswith((".dist-info", ".pth")) and item.name != "__pycache__"
    ]
    entries.sort(key=lambda entry: entry[1], reverse=True)
    distributions = {
        dist.metadata["Name"]
        for dist in metadata.distributions(path=[str(site_packages)])
        if dist.metadata["Name"]
    }
    return {
        "site_packages": str(site_packages),
        "total_mb": _directory_size(site_packages) / 1e6,
        "distributions": len(distributions),
        "largest": [
            {"name": name, "mb": size / 1e6} for name, size in entries[: max(top, 0)]
        ],
    }


def render(install: dict[str, Any], startup: dict[str, dict[str, Any]]) -> str:
    """Render both measurements as Markdown."""
    lines = [
        "# Footprint",
        "",
        f"Environment: `{install['site_packages']}`",
        f"Installed: **{install['total_mb']:.0f} MB** in "
        f"**{install['distributions']}** distributions",
        "",
        "| Largest entries | MB |",
        "|---|---|",
    ]
    lines += [f"| {item['name']} | {item['mb']:.1f} |" for item in install["largest"]]
    lines += [
        "",
        "| Step (fresh interpreter) | Seconds | Peak RSS MB | Modules | "
        "Package modules | Opt-in packages loaded | Network attempts |",
        "|---|---|---|---|---|---|---|",
    ]
    for mode, row in startup.items():
        lines.append(
            f"| {mode} | {row['seconds']:.3f} | {row['peak_rss_mb']:.0f} "
            f"| {row['modules']} | {row['package_modules']} "
            f"| {', '.join(row['loaded']) or 'none'} "
            f"| {len(row['network_attempts'])} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeat", type=int, default=5, help="Runs per step.")
    parser.add_argument("--top", type=int, default=12, help="Largest entries to list.")
    parser.add_argument("--json", action="store_true", help="Emit raw numbers.")
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Interpreter to probe; defaults to the current one.",
    )
    parser.add_argument(
        "--site-packages",
        default=sysconfig.get_paths()["purelib"],
        help="Environment to size; defaults to the current one.",
    )
    args = parser.parse_args(argv)

    install = measure_install(Path(args.site_packages), args.top)
    startup = measure_startup(args.python, args.repeat)
    if args.json:
        print(json.dumps({"install": install, "startup": startup}, indent=2))
    else:
        print(render(install, startup))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
