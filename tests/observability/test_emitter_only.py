"""This repository ships the emitter and nothing else.

The collector, the analytics database and the dashboard live in the central
Engineering Delivery Observatory. These tests pin that boundary so a future
"small" addition — a compose file, a `make observability-up` — fails here
rather than quietly turning the template back into a platform.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
OBSERVABILITY = REPO / "observability"


def test_no_local_analytics_infrastructure_ships_with_the_template():
    assert not (REPO / "docker-compose.observability.yml").exists()
    assert not (OBSERVABILITY / "collector").exists()
    assert not (OBSERVABILITY / "provisioning").exists()
    assert not (OBSERVABILITY / "domain" / "projection.py").exists()
    assert not list(OBSERVABILITY.rglob("*.sql"))
    assert not list(OBSERVABILITY.rglob("Dockerfile"))


def test_the_package_is_client_plus_contract_only():
    subpackages = sorted(
        p.name
        for p in OBSERVABILITY.iterdir()
        if p.is_dir() and p.name != "__pycache__"
    )
    assert subpackages == ["client", "domain"]


def test_no_module_imports_a_server_side_framework():
    """httpx for the sink is the only network dependency the emitter has."""
    forbidden = re.compile(
        r"^\s*(from|import)\s+(fastapi|uvicorn|sqlalchemy|psycopg|asyncpg|"
        r"requests|kafka|redis|celery|pika|opentelemetry|prometheus_client)\b",
        re.MULTILINE,
    )
    for module in OBSERVABILITY.rglob("*.py"):
        assert not forbidden.search(module.read_text()), module


def test_the_makefile_has_no_local_stack_targets():
    makefile = (REPO / "Makefile").read_text()
    for target in (
        "observability-up",
        "observability-down",
        "observability-reset",
        "observability-provision",
        "observability-logs",
        "observability-status",
    ):
        assert f"\n{target}:" not in makefile, target
    assert "docker-compose.observability" not in makefile
    assert "metabase" not in makefile.lower()
    # What stays: the emitter's own entry points.
    for target in (
        "observability-doctor",
        "observability-snapshot",
        "work-verify",
        "setup-hooks",
    ):
        assert f"\n{target}:" in makefile, target


def test_setup_hooks_installs_the_post_commit_and_post_checkout_stages():
    makefile = (REPO / "Makefile").read_text()
    target = makefile[makefile.index("\nsetup-hooks:") :]
    target = target[: target.index("\n\n")]
    assert "--hook-type post-commit" in target
    assert "--hook-type post-checkout" in target


def test_git_hooks_send_a_snapshot_with_their_own_trigger_and_never_block():
    """Read as text on purpose: PyYAML is not a declared dependency here."""
    config = (REPO / ".pre-commit-config.yaml").read_text()
    local = config[config.index("- repo: local") :]
    hooks = [
        block
        for block in local.split("      - id: ")
        if block.startswith("observability")
    ]
    assert len(hooks) == 2
    by_stage = {
        re.search(r"stages: \[(.+?)\]", block).group(1): block for block in hooks
    }

    assert "--trigger commit" in by_stage["post-commit"]
    assert "--trigger checkout" in by_stage["post-checkout"]
    for block in hooks:
        assert "|| true" in block
        assert "always_run: true" in block
        assert "pass_filenames: false" in block
    # Telemetry must never be able to fail a commit.
    assert "stages: [pre-commit" not in local


def test_claude_code_hooks_are_versioned_and_cover_the_session_lifecycle():
    settings = json.loads((REPO / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]
    for event in ("SessionStart", "Stop", "SessionEnd"):
        commands = [h["command"] for group in hooks[event] for h in group["hooks"]]
        assert any("observability_hook.sh" in c for c in commands), event
    script = (REPO / ".claude" / "hooks" / "observability_hook.sh").read_text()
    assert "exit 0" in script
    assert "--trigger ai_session_start" in script
    assert "--trigger ai_turn" in script
    assert "--trigger ai_session_end" in script


@pytest.mark.parametrize("phase", ["session-start", "snapshot", "session-end"])
def test_the_claude_hook_exits_zero_even_without_a_venv(tmp_path: Path, phase: str):
    """The script's own safety net: no venv, no work, no failure."""
    import subprocess

    result = subprocess.run(
        ["bash", str(REPO / ".claude" / "hooks" / "observability_hook.sh"), phase],
        env={"CLAUDE_PROJECT_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"},
        input="{}",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == "" and result.stderr == ""


def test_env_example_has_no_local_stack_settings():
    env = (REPO / ".env.example").read_text()
    assert "METABASE" not in env
    assert "OBSERVABILITY_DB_" not in env
    assert "OBSERVABILITY_COLLECTOR_PORT" not in env
    for key in (
        "OBSERVABILITY_MODE",
        "OBSERVABILITY_ENDPOINT",
        "OBSERVABILITY_ORGANIZATION",
        "OBSERVABILITY_PROJECT",
        "OBSERVABILITY_API_KEY",
        "OBSERVABILITY_TRUNK_BRANCHES",
    ):
        assert f"\n{key}=" in env, key
