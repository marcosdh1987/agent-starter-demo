"""Is the emitter wired up here? Checks the client, never a backend's health.

The doctor answers three separate questions and keeps them separate:

- **client configured** — telemetry on, an endpoint chosen, dimensions inferred;
- **hooks installed** — git and Claude Code will actually fire the emitter;
- **endpoint reachable** — the central Observatory answers right now.

Only the first two can fail. A backend that is down is a *warning*: nothing on
this machine is wrong, the events will be retried by the next snapshot, and
telling a developer to "fix" it would send them to a service they do not run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import httpx

from observability.client import git
from observability.client.context import CLAUDE_HOOK_MARKER

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from observability.client.factories import ClientBundle

HEALTH_PATH = "/health"
GIT_HOOKS = ("post-commit", "post-checkout")
CLAUDE_HOOK_EVENTS = ("SessionStart", "Stop", "SessionEnd")


class Status(StrEnum):
    OK = "ok"
    #: Worth knowing, not a problem with this machine's setup.
    WARN = "warn"
    #: The emitter will not capture until this is fixed.
    FAIL = "fail"


@dataclass(frozen=True)
class Check:
    status: Status
    label: str


def _claude_hook_events(root: Path) -> tuple[str, ...]:
    """Which Claude Code events run the observability hook, from committed settings."""
    settings = root / ".claude" / "settings.json"
    try:
        loaded = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    hooks = loaded.get("hooks", {}) if isinstance(loaded, dict) else {}
    wired: list[str] = []
    for event, groups in hooks.items():
        text = json.dumps(groups)
        if CLAUDE_HOOK_MARKER in text:
            wired.append(event)
    return tuple(wired)


def _probe(endpoint: str, timeout: float, http_get: Callable[..., Any]) -> Check:
    url = f"{endpoint}{HEALTH_PATH}"
    try:
        response = http_get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        return Check(
            Status.WARN,
            f"telemetry backend unavailable at {endpoint} ({exc.__class__.__name__}) "
            "— the next snapshot retries; development is unaffected",
        )
    if response.status_code >= 400:
        return Check(
            Status.WARN,
            f"telemetry backend at {endpoint} answered HTTP {response.status_code}",
        )
    return Check(Status.OK, f"endpoint reachable: {endpoint}")


def run_checks(
    bundle: ClientBundle, *, http_get: Callable[..., Any] | None = None
) -> list[Check]:
    # Resolved at call time so a test can stub ``httpx.get`` the way the CLI
    # tests stub ``httpx.post``.
    probe = http_get or httpx.get
    config, context, root = bundle.config, bundle.context, bundle.root
    checks: list[Check] = []

    # -- client configured ------------------------------------------------
    if config.enabled:
        checks.append(
            Check(Status.OK, f"telemetry enabled (mode: {config.mode.value})")
        )
    else:
        checks.append(
            Check(
                Status.WARN,
                "telemetry disabled (the default) — nothing is sent. Set "
                "OBSERVABILITY_MODE=local or remote in .env to opt in.",
            )
        )
    if config.endpoint_explicit:
        checks.append(Check(Status.OK, f"endpoint configured: {config.endpoint}"))
    else:
        checks.append(
            Check(
                Status.WARN,
                f"endpoint not configured — the pilot default is {config.endpoint}. "
                "Set OBSERVABILITY_ENDPOINT to your Observatory collector.",
            )
        )
    checks.append(
        Check(
            Status.OK,
            f"dimensions: organization={config.organization} project={config.project} "
            f"repository={config.repository}",
        )
    )
    if config.organization == "unknown":
        checks.append(
            Check(
                Status.WARN,
                "organization could not be inferred from the origin remote — set "
                "OBSERVABILITY_ORGANIZATION",
            )
        )
    if context.branch:
        checks.append(Check(Status.OK, f"branch detected: {context.branch}"))
    else:
        checks.append(
            Check(
                Status.WARN,
                "no branch detected (detached HEAD or not a repository) — nothing "
                "to key a work unit on until you check out a branch",
            )
        )
    if context.trunk:
        checks.append(Check(Status.OK, f"integration branch: {context.trunk}"))
    else:
        checks.append(
            Check(
                Status.WARN,
                "no integration branch found — change size cannot be measured "
                f"(looked for: {', '.join(config.trunk_branches)}). Set "
                "OBSERVABILITY_TRUNK_BRANCHES.",
            )
        )

    # -- hooks installed --------------------------------------------------
    hooks_dir = git.hooks_dir(root)
    for name in GIT_HOOKS:
        if hooks_dir is not None and (hooks_dir / name).is_file():
            checks.append(Check(Status.OK, f"git {name} hook installed"))
        else:
            checks.append(
                Check(Status.FAIL, f"git {name} hook missing (run: make setup-hooks)")
            )
    wired = _claude_hook_events(root)
    missing = [event for event in CLAUDE_HOOK_EVENTS if event not in wired]
    if not missing:
        checks.append(
            Check(
                Status.OK,
                f"Claude Code hooks present ({', '.join(CLAUDE_HOOK_EVENTS)})",
            )
        )
    else:
        checks.append(
            Check(
                Status.FAIL,
                f"Claude Code hooks missing from .claude/settings.json: {', '.join(missing)}",
            )
        )

    # -- endpoint reachable -----------------------------------------------
    if config.enabled:
        checks.append(_probe(config.endpoint, config.timeout_seconds, probe))

    return checks


def healthy(checks: list[Check]) -> bool:
    """True unless something on this machine needs fixing. Warnings pass."""
    return all(check.status is not Status.FAIL for check in checks)
