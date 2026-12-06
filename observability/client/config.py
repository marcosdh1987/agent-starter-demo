"""Where the emitter sends events, and under which dimensions.

The architectural point of this module is that *a laptop pilot and the central
Observatory differ by one environment variable*. Nothing below branches on the
mode except the choice of default endpoint; the event contract, the work-unit
lifecycle and the git metadata are identical either way.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: Where events go in ``local`` mode when no endpoint is set: a pilot endpoint
#: on this machine (a collector running locally, or a stub while developing
#: one). Nothing in this repository listens there.
DEFAULT_LOCAL_ENDPOINT = "http://localhost:8095"
DEFAULT_TIMEOUT_SECONDS = 2.0
# Integration branches. Work on these is measured like any other work; the
# only difference is lifecycle — a trunk unit is a daily window, not a branch
# that completes by merging.
DEFAULT_TRUNK_BRANCHES = ("main", "master", "develop")


class ObservabilityMode(StrEnum):
    LOCAL = "local"
    REMOTE = "remote"
    #: Telemetry off. The lifecycle still works; nothing leaves the machine.
    #: This is the default: emitting is opt-in, so a fresh clone never sends
    #: anything until someone sets ``OBSERVABILITY_MODE``.
    DISABLED = "disabled"


@dataclass(frozen=True)
class ClientConfig:
    """Resolved client configuration.

    ``organization``/``project``/``repository`` are the only dimensions the
    dashboards aggregate by. There is no developer field, and the resolution
    order below never consults ``git config user.*`` for that reason.
    """

    mode: ObservabilityMode
    endpoint: str
    organization: str
    project: str
    repository: str
    timeout_seconds: float
    api_key: str | None = None
    trunk_branches: tuple[str, ...] = DEFAULT_TRUNK_BRANCHES
    #: False when ``endpoint`` is the built-in default rather than something a
    #: person set. The doctor uses it to say "nothing configured yet" instead of
    #: "backend down", which are different problems with different fixes.
    endpoint_explicit: bool = True

    @property
    def enabled(self) -> bool:
        return self.mode is not ObservabilityMode.DISABLED


def read_dotenv(root: Path) -> dict[str, str]:
    """``OBSERVABILITY_*`` settings from the repository's ``.env``.

    Hooks are the reason this exists. A git hook and a Claude Code hook inherit
    no shell profile, so configuration a developer wrote in ``.env`` — the file
    the docs tell them to copy from ``.env.example`` and edit — would be
    invisible to exactly the code paths that matter most, and a project pointed
    at the central Observatory would silently keep reporting to localhost.

    Parsed with the stdlib rather than python-dotenv to keep the client free of
    runtime dependencies. Only this package's own keys are read; anything else
    in the file is none of its business.
    """
    path = root / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}

    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip().removeprefix("export ").strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, raw = stripped.partition("=")
        key = key.strip()
        if not key.startswith("OBSERVABILITY_"):
            continue
        value = raw.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load_config(
    *,
    repository: str,
    organization_hint: str | None = None,
    root: Path | None = None,
) -> ClientConfig:
    """Build the client configuration from the environment, then ``.env``.

    A real environment variable always wins; ``.env`` fills the gaps. That order
    is what lets ``OBSERVABILITY_MODE=disabled make …`` turn telemetry off for
    one command without editing a file.

    ``repository`` and ``organization_hint`` come from read-only git metadata so
    an enabled emitter reports something meaningful without further settings.
    """
    fallback = read_dotenv(root) if root is not None else {}

    def _env(name: str, default: str | None = None) -> str | None:
        value = os.environ.get(name) or fallback.get(name)
        return value.strip() if value and value.strip() else default

    # Opt-in: with nothing configured the emitter is off. A fresh clone must
    # not post anywhere, not even to localhost, before someone asks it to.
    raw_mode = _env("OBSERVABILITY_MODE", ObservabilityMode.DISABLED.value)
    try:
        mode = ObservabilityMode(str(raw_mode).lower())
    except ValueError:
        # An unrecognised mode disables telemetry rather than failing the
        # developer's command: this system is never allowed to block work.
        mode = ObservabilityMode.DISABLED

    configured_endpoint = _env("OBSERVABILITY_ENDPOINT")
    endpoint = configured_endpoint or DEFAULT_LOCAL_ENDPOINT

    timeout_raw = _env("OBSERVABILITY_TIMEOUT_SECONDS")
    try:
        timeout = float(timeout_raw) if timeout_raw else DEFAULT_TIMEOUT_SECONDS
    except ValueError:
        timeout = DEFAULT_TIMEOUT_SECONDS

    trunk_raw = _env("OBSERVABILITY_TRUNK_BRANCHES")
    trunk_branches = (
        tuple(name.strip() for name in trunk_raw.split(",") if name.strip())
        if trunk_raw
        else DEFAULT_TRUNK_BRANCHES
    )

    return ClientConfig(
        mode=mode,
        endpoint=endpoint.rstrip("/"),
        organization=_env("OBSERVABILITY_ORGANIZATION")
        or organization_hint
        or "unknown",
        project=_env("OBSERVABILITY_PROJECT") or repository,
        repository=repository,
        timeout_seconds=timeout,
        api_key=_env("OBSERVABILITY_API_KEY"),
        trunk_branches=trunk_branches,
        endpoint_explicit=configured_endpoint is not None,
    )
