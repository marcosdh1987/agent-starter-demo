"""``make browser-login``: sign into the agent's browser profile by hand.

.. code-block:: bash

    make browser-login URL=https://app.example.com READY='nav[aria-label="Account"]'

Opens a visible Chromium on ``BROWSER_PROFILE_DIR`` and waits until the
``READY`` selector, which only a signed-in page shows, appears. Nothing is
typed for you. See ``infrastructure/browser/login.py`` for the rules.

Part of the opt-in browser capability: inert until the ``browser`` extra is
installed (``make browser-install``).
"""

from __future__ import annotations

import argparse
import sys

from agent_starter_demo.infrastructure.browser.login import (
    check_login_setup,
    wait_for_manual_login,
)
from agent_starter_demo.infrastructure.browser.settings import BrowserSettings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sign into the agent's persistent browser profile by hand."
    )
    parser.add_argument("--url", required=True, help="page to open for sign-in")
    parser.add_argument(
        "--ready",
        required=True,
        help="CSS selector that exists only once signed in",
    )
    parser.add_argument(
        "--timeout", type=float, default=300.0, help="seconds to wait (default 300)"
    )
    args = parser.parse_args(argv)

    settings = BrowserSettings()
    try:
        policy = check_login_setup(settings, args.url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201
        return 2

    from agent_starter_demo.domain.browser.network import NetworkPolicy
    from agent_starter_demo.infrastructure.browser.playwright_driver import open_browser

    print("A browser window is opening. Sign in by hand; nothing is typed for you.")  # noqa: T201
    network = NetworkPolicy(origins=policy)
    with open_browser(settings, network, guard=False, headless=False) as session:
        signed_in = wait_for_manual_login(
            session.page,
            url=args.url,
            ready_selector=args.ready,
            timeout_seconds=args.timeout,
        )
    if not signed_in:
        print("error: the signed-in marker never appeared.", file=sys.stderr)  # noqa: T201
        return 1
    print(f"Signed in. The session is stored in {settings.profile_dir}.")  # noqa: T201
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
