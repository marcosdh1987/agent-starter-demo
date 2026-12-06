"""The CLI the hooks and the Make targets drive.

Worth its own file: the client can be perfect and the command surface still
wrong. The first end-to-end run of an earlier version found exactly that — a
`verify` subcommand whose `--command` option overwrote argparse's own
subcommand dest, so every `verify` fell through to the unreachable branch.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest

from observability.client.cli import build_parser, main
from observability.client.state import STATE_DIR_NAME, LocalState, SnapshotState
from tests.observability.conftest import commit


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """Intercept the transport, not the sink.

    Stubbing ``httpx.post`` rather than injecting a fake sink keeps the CLI's
    own wiring under test — including which endpoint each family is routed to
    — while a delivered response lets the snapshot's dedupe actually engage.
    """
    calls: list[tuple[str, dict]] = []

    def fake_post(url, *, json, headers, timeout):
        calls.append((url, json))
        return httpx.Response(202, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    return calls


@pytest.fixture(autouse=True)
def offline_repo(
    monkeypatch: pytest.MonkeyPatch, feature_repo: Path, posted: list
) -> Path:
    """Run every CLI test inside a throwaway repo, against a stubbed endpoint."""
    monkeypatch.chdir(feature_repo)
    monkeypatch.setenv("OBSERVABILITY_MODE", "local")
    monkeypatch.setenv("OBSERVABILITY_ENDPOINT", "http://collector.invalid")
    monkeypatch.setenv("OBSERVABILITY_ORGANIZATION", "acme")
    monkeypatch.setenv("OBSERVABILITY_PROJECT", "checkout")
    monkeypatch.setenv("OBSERVABILITY_TRUNK_BRANCHES", "develop")
    return feature_repo


def test_each_subcommand_survives_its_own_options():
    """No subparser option may shadow the subcommand dest."""
    parser = build_parser()
    for argv, action in (
        (["snapshot"], "snapshot"),
        (["snapshot", "--trigger", "commit", "--quiet"], "snapshot"),
        (["doctor"], "doctor"),
        (["ai-session", "start"], "ai-session"),
        (["status"], "status"),
        (["start", "--tool", "claude"], "start"),
        (["verify", "--command", "make test"], "verify"),
        (["end"], "end"),
        (["abandon"], "abandon"),
    ):
        assert parser.parse_args(argv).action == action


# -- the automatic path ---------------------------------------------------------


def test_snapshot_records_branch_state_and_remembers_it(offline_repo, capsys):
    commit(offline_repo, "a.txt", "1\n")

    assert main(["snapshot"]) == 0
    assert "Snapshot sent" in capsys.readouterr().out

    assert main(["snapshot"]) == 0
    assert "No change" in capsys.readouterr().out


def test_snapshot_force_sends_regardless(offline_repo, capsys):
    main(["snapshot"])
    capsys.readouterr()
    main(["snapshot", "--force"])
    assert "Snapshot sent" in capsys.readouterr().out


def test_a_quiet_snapshot_prints_nothing(offline_repo, capsys):
    assert main(["snapshot", "--quiet"]) == 0
    assert capsys.readouterr().out == ""


def test_snapshot_state_is_ephemeral_and_self_ignoring(offline_repo):
    main(["snapshot"])
    assert SnapshotState(offline_repo).path.exists()
    assert (offline_repo / STATE_DIR_NAME / ".gitignore").exists()


def test_an_ai_session_is_recorded_without_any_developer_action(
    offline_repo, posted, capsys
):
    assert main(["ai-session", "start", "--tool", "claude"]) == 0
    assert "ai_session_started" in capsys.readouterr().out
    assert main(["ai-session", "end", "--tool", "claude"]) == 0
    assert "ai_session_ended" in capsys.readouterr().out

    urls = [url for url, _ in posted]
    assert urls == ["http://collector.invalid/ai-observations"] * 2
    assert posted[0][1]["observation_type"] == "ai_session_started"


def test_git_evidence_and_ai_evidence_carry_the_same_work_unit(offline_repo, posted):
    """The whole correlation strategy, exercised through the real CLI."""
    commit(offline_repo, "a.txt", "1\n")
    main(["snapshot", "--quiet"])
    main(["ai-session", "start", "--quiet"])

    by_url = dict(posted)
    assert set(by_url) == {
        "http://collector.invalid/events",
        "http://collector.invalid/ai-observations",
    }
    ids = {body["work_unit_id"] for body in by_url.values()}
    assert len(ids) == 1


def test_the_hook_payload_supplies_the_session_id(offline_repo, monkeypatch, capsys):
    payload = json.dumps({"session_id": "abc123", "model": "opus", "cwd": "/x"})
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))

    assert main(["ai-session", "start", "--stdin", "--quiet"]) == 0


def test_a_malformed_hook_payload_never_breaks_the_session(offline_repo, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json at all"))
    assert main(["ai-session", "start", "--stdin", "--quiet"]) == 0


def test_hook_commands_always_exit_zero_even_off_a_branch(offline_repo, posted):
    """A detached HEAD must not make a chat turn or a commit fail."""
    from tests.observability.conftest import git_run

    git_run(offline_repo, "checkout", "-q", "--detach")
    assert main(["snapshot", "--quiet"]) == 0
    assert main(["ai-session", "start", "--quiet"]) == 0
    assert posted == []


def test_hook_commands_survive_a_collector_outage(offline_repo, monkeypatch, capsys):
    """Telemetry is best-effort: an outage is a log line, not a failure."""

    def refuse(url, **_):
        raise httpx.ConnectError("collector down")

    monkeypatch.setattr(httpx, "post", refuse)
    assert main(["snapshot"]) == 0
    assert main(["ai-session", "start", "--quiet"]) == 0
    assert "not delivered" in capsys.readouterr().out


# -- the manual fallback -----------------------------------------------------------


def test_status_explains_automatic_observation(offline_repo, capsys):
    assert main(["status"]) == 0
    assert "observed automatically" in capsys.readouterr().out


def test_declaring_and_closing_a_work_unit(offline_repo, capsys):
    assert main(["start", "--task", "ABC-123"]) == 0
    assert main(["end"]) == 0
    out = capsys.readouterr().out
    assert "declared" in out
    assert "completed" in out


def test_a_duplicate_declaration_exits_non_zero(offline_repo):
    assert main(["start", "--tool", "claude"]) == 0
    assert main(["start", "--tool", "codex"]) == 1


def test_declaring_also_sends_git_evidence(offline_repo, posted):
    """A declaration is only useful next to the evidence it enriches."""
    main(["start", "--task", "ABC-1"])

    kinds = [body.get("event_type") for _, body in posted]
    assert kinds == ["work_unit_declared", "branch_snapshot"]
    assert SnapshotState(offline_repo).load() != {}


def test_verify_returns_the_wrapped_commands_exit_code(offline_repo):
    assert main(["verify", "--command", "python -c 'raise SystemExit(3)'"]) == 3
    assert main(["verify", "--command", "python -c ''"]) == 0


def test_verify_records_every_attempt_against_a_declaration(offline_repo):
    main(["start", "--tool", "claude"])
    main(["verify", "--command", "python -c 'raise SystemExit(1)'"])
    main(["verify", "--command", "python -c ''"])

    unit = LocalState(offline_repo).load()
    assert unit.verification_attempts == 2
    assert unit.verification_failures == 1


def test_verify_can_record_an_outcome_without_running_anything(offline_repo):
    main(["start", "--tool", "claude"])
    assert main(["verify", "--result", "failed"]) == 1
    assert LocalState(offline_repo).load().verification_failures == 1


def test_abandon_clears_the_state_file(offline_repo):
    main(["start", "--tool", "claude"])
    assert main(["abandon"]) == 0
    assert LocalState(offline_repo).load() is None


def test_declaring_no_tool_records_no_observed_signal(offline_repo):
    main(["start", "--tool", "none"])
    assert (
        LocalState(offline_repo).load().declared_ai_status.value == "no_observed_signal"
    )


def test_declaring_nothing_records_unknown_not_no_ai(offline_repo):
    main(["start"])
    assert LocalState(offline_repo).load().declared_ai_status.value == "unknown"


# -- the trigger dimension ----------------------------------------------------------


def test_a_hook_names_its_trigger_on_the_wire(offline_repo, posted):
    assert main(["snapshot", "--trigger", "commit", "--quiet"]) == 0
    _, payload = posted[0]
    assert payload["attributes"]["trigger"] == "commit"
    assert payload["attributes"]["in_progress_activity"] is not None


def test_a_manual_snapshot_defaults_to_the_manual_trigger(offline_repo, posted):
    assert main(["snapshot", "--force"]) == 0
    assert posted[0][1]["attributes"]["trigger"] == "manual"


# -- doctor: the emitter only, never a local stack ------------------------------------


def _install_hooks(repo: Path) -> None:
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    for name in ("post-commit", "post-checkout"):
        (hooks / name).write_text("#!/bin/sh\nexit 0\n")
    settings = repo / ".claude"
    settings.mkdir(exist_ok=True)
    (settings / "settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    event: [{"hooks": [{"command": "observability_hook.sh"}]}]
                    for event in ("SessionStart", "Stop", "SessionEnd")
                }
            }
        )
    )


@pytest.fixture
def health(monkeypatch: pytest.MonkeyPatch):
    """Control what the endpoint's /health answers, or whether it answers."""
    state: dict = {"response": httpx.Response(200, request=httpx.Request("GET", "x"))}

    def fake_get(url, *, timeout):
        state["url"] = url
        if isinstance(state["response"], Exception):
            raise state["response"]
        return state["response"]

    monkeypatch.setattr(httpx, "get", fake_get)
    return state


def test_doctor_passes_with_hooks_and_a_reachable_endpoint(
    offline_repo, health, capsys
):
    _install_hooks(offline_repo)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "❌" not in out
    assert "endpoint reachable" in out
    assert health["url"] == "http://collector.invalid/health"
    assert "feat/checkout" in out


def test_a_downed_backend_is_a_warning_not_a_failure(offline_repo, health, capsys):
    _install_hooks(offline_repo)
    health["response"] = httpx.ConnectError("down")
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "⚠️  telemetry backend unavailable" in out
    assert "❌" not in out


def test_missing_hooks_fail_the_doctor(offline_repo, health, capsys):
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "❌ git post-commit hook missing" in out
    assert "❌ Claude Code hooks missing" in out


def test_doctor_warns_when_the_endpoint_was_never_configured(
    offline_repo, health, monkeypatch, capsys
):
    monkeypatch.delenv("OBSERVABILITY_ENDPOINT")
    _install_hooks(offline_repo)
    main(["doctor"])
    assert "endpoint not configured" in capsys.readouterr().out


def test_doctor_never_checks_a_local_container(offline_repo, health, capsys):
    """The emitter has no stack of its own to inspect."""
    _install_hooks(offline_repo)
    main(["doctor"])
    out = capsys.readouterr().out.lower()
    assert "docker" not in out
    assert "metabase" not in out
    assert "observability-up" not in out


def test_doctor_with_telemetry_disabled_skips_the_probe(
    offline_repo, health, monkeypatch, capsys
):
    monkeypatch.setenv("OBSERVABILITY_MODE", "disabled")
    _install_hooks(offline_repo)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "telemetry disabled" in out
    assert "url" not in health
