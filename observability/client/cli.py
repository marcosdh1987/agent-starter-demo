"""Command-line entry point of the engineering telemetry emitter.

Three kinds of caller, one binary:

- **hooks** (``snapshot``, ``ai-session``) run unattended, many times a day.
  They must be quiet and must never fail a commit or a chat turn, so they print
  only on change and always exit 0 unless explicitly asked to be verbose.
- **the developer** (``status``, ``doctor``) asks what is being observed and
  whether capture is wired up.
- **the fallback** (``start``, ``end``, ``abandon``, ``verify``) declares what
  git cannot infer.

``verify`` forwards the wrapped command's exit code, so it can sit in front of
``make check`` without changing what a failing check means.
"""

from __future__ import annotations

import argparse
import json
import logging
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from observability.client import doctor
from observability.client.factories import ClientBundle, build_bundle
from observability.domain.events import SnapshotTrigger

if TYPE_CHECKING:
    from observability.client.lifecycle import LifecycleResult

DEFAULT_VERIFY_COMMAND = "make check"


def _print(message: str) -> None:
    print(message)


def _report(result: LifecycleResult) -> None:
    _print(f"{'✅' if result.ok else '⚠️ '} {result.message}")
    if result.ok and result.work_unit is not None and not result.delivered:
        _print(
            "   (telemetry not delivered — endpoint unreachable. "
            "Local work is unaffected.)"
        )


def _read_hook_payload() -> dict[str, str]:
    """Claude Code hooks receive a JSON object on stdin.

    Anything unreadable is treated as an empty payload: a hook that crashes on
    a payload change would break the developer's session, which this must never
    do. Only the two identifying fields are read; the rest is ignored.
    """
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        key: str(payload[key])
        for key in ("session_id", "model")
        if isinstance(payload.get(key), (str, int))
    }


def _cmd_snapshot(bundle: ClientBundle, args: argparse.Namespace) -> int:
    result = bundle.snapshotter().snapshot(
        force=args.force, trigger=SnapshotTrigger(args.trigger)
    )
    if args.quiet:
        return 0
    context = bundle.context
    if result.emitted and not context.is_trunk and context.trunk is None:
        _print(
            "⚠️  No integration branch found, so change size cannot be measured "
            f"(looked for: {', '.join(bundle.config.trunk_branches)}). "
            "Set OBSERVABILITY_TRUNK_BRANCHES to the branch you merge into."
        )
    for branch in result.merged_branches:
        _print(f"✅ Branch '{branch}' merged — work unit closed.")
    if result.delivered:
        undelivered = ""
    elif not bundle.config.enabled:
        undelivered = " (not delivered — telemetry disabled)"
    else:
        undelivered = " (not delivered — endpoint down)"
    if result.emitted and result.reason == "activity":
        _print(f"· Activity heartbeat sent for '{bundle.context.branch}'{undelivered}.")
    elif result.emitted:
        _print(f"✅ Snapshot sent for '{bundle.context.branch}'{undelivered}.")
    elif result.reason == "unchanged":
        _print("· No change since the last snapshot.")
    else:
        _print(f"· No snapshot: {result.reason}.")
    return 0


def _cmd_ai_session(bundle: ClientBundle, args: argparse.Namespace) -> int:
    payload = _read_hook_payload() if args.stdin else {}
    recorder = bundle.recorder()
    session_id = args.session_id or payload.get("session_id")
    if args.phase == "start":
        result = recorder.started(
            tool=args.tool,
            session_id=session_id,
            model=args.model or payload.get("model"),
        )
    else:
        result = recorder.ended(tool=args.tool, session_id=session_id)
    if not args.quiet:
        _print(f"· AI observation: {result.message}")
    return 0


def _run_verification(bundle: ClientBundle, command: str, cwd: Path) -> int:
    lifecycle = bundle.lifecycle()
    started = lifecycle.begin_verification()
    _report(started)
    if not started.ok:
        return 1
    # argv form, never a shell: the command comes from a Makefile variable and
    # this process must not become a way to run one string as another. Its
    # output goes to the terminal, not to us: duration is the only thing kept.
    began = time.monotonic()
    completed = subprocess.run(shlex.split(command), cwd=cwd, check=False)
    duration = round(time.monotonic() - began, 3)
    _report(
        lifecycle.finish_verification(
            passed=completed.returncode == 0, duration_seconds=duration
        )
    )
    return completed.returncode


_STATUS_ICON = {
    doctor.Status.OK: "✅",
    doctor.Status.WARN: "⚠️ ",
    doctor.Status.FAIL: "❌",
}


def _cmd_doctor(bundle: ClientBundle) -> int:
    """Report the emitter's wiring. Exit 1 only when this machine needs fixing."""
    _print("🩺 Engineering telemetry emitter:")
    checks = doctor.run_checks(bundle)
    for check in checks:
        _print(f"  {_STATUS_ICON[check.status]} {check.label}")
    _print("")
    _report(bundle.lifecycle().status())
    return 0 if doctor.healthy(checks) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="observability",
        description="Engineering telemetry emitter for the Engineering Delivery Observatory.",
    )
    # dest="action", not "command": the `verify` subparser owns `--command`,
    # and argparse writes both into one namespace.
    sub = parser.add_subparsers(dest="action", required=True)

    snapshot = sub.add_parser(
        "snapshot", help="send aggregate git evidence for this branch"
    )
    snapshot.add_argument("--force", action="store_true", help="send even if unchanged")
    snapshot.add_argument(
        "--trigger",
        choices=[trigger.value for trigger in SnapshotTrigger],
        default=SnapshotTrigger.MANUAL.value,
        help="what caused this snapshot (a dimension for activity windows)",
    )
    snapshot.add_argument("--quiet", action="store_true")

    session = sub.add_parser("ai-session", help="record an AI session observation")
    session.add_argument("phase", choices=("start", "end"))
    session.add_argument("--tool", default="claude")
    session.add_argument("--session-id", dest="session_id", default=None)
    session.add_argument("--model", default=None)
    session.add_argument("--stdin", action="store_true", help="read the hook payload")
    session.add_argument("--quiet", action="store_true")

    sub.add_parser("status", help="show what is being observed here")
    sub.add_parser(
        "doctor", help="check that the emitter is wired up (no backend needed)"
    )

    start = sub.add_parser("start", help="declare a work unit (fallback)")
    start.add_argument("--tool", default=None)
    start.add_argument("--task", dest="task_id", default=None)
    start.add_argument("--issue", dest="issue_id", default=None)
    start.add_argument("--model", default=None)
    start.add_argument("--force", action="store_true")

    sub.add_parser("end", help="close the work unit (fallback)")
    sub.add_parser("abandon", help="drop the work unit (fallback)")

    verify = sub.add_parser("verify", help="run local verification and record it")
    verify.add_argument("--command", default=DEFAULT_VERIFY_COMMAND)
    verify.add_argument("--result", choices=("passed", "failed"), default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    args = build_parser().parse_args(argv)
    root = Path.cwd()
    bundle = build_bundle(root)

    if args.action == "snapshot":
        return _cmd_snapshot(bundle, args)
    if args.action == "ai-session":
        return _cmd_ai_session(bundle, args)
    if args.action == "doctor":
        return _cmd_doctor(bundle)

    lifecycle = bundle.lifecycle()
    match args.action:
        case "status":
            result = lifecycle.status()
        case "start":
            result = lifecycle.start(
                tool=args.tool,
                task_id=args.task_id,
                issue_id=args.issue_id,
                model=args.model,
                force=args.force,
            )
            # A declaration is only useful next to the git evidence it enriches.
            bundle.snapshotter().snapshot()
        case "end":
            bundle.snapshotter().snapshot()
            result = lifecycle.end()
        case "abandon":
            result = lifecycle.abandon()
        case "verify":
            if args.result is None:
                return _run_verification(bundle, args.command, root)
            started = lifecycle.begin_verification()
            _report(started)
            if not started.ok:
                return 1
            result = lifecycle.finish_verification(passed=args.result == "passed")
        case _:  # pragma: no cover - argparse rejects this first
            return 2

    _report(result)
    return 0 if result.ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
