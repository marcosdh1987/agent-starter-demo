"""``python -m agent_starter_demo.interface.inspector`` — serve the inspector.

Binds to 127.0.0.1 unless told otherwise. Exposing it on another interface
publishes every recorded prompt preview to that network; do it deliberately.
"""

from __future__ import annotations

import argparse
import sys

import uvicorn

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.inspector.store import JsonlRunStore
from agent_starter_demo.interface.inspector.app import LOOPBACK_HOSTS, create_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local Agent Inspector")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--dir",
        default=None,
        help="Run store directory (default: INSPECTOR_DIR from .env / environment)",
    )
    args = parser.parse_args(argv)

    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        sys.stderr.write(
            f"warning: serving recorded runs on {args.host}, not loopback.\n"
        )
    # Read the directory from the same settings the agent writes with, so a
    # custom INSPECTOR_DIR in .env needs no second copy on the command line.
    directory = args.dir or AgentConfig().inspector_dir
    hosts = (*LOOPBACK_HOSTS, args.host)
    uvicorn.run(
        create_app(JsonlRunStore(directory), allowed_hosts=hosts),
        host=args.host,
        port=args.port,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
