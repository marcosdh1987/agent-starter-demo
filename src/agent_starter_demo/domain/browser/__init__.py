"""Browser observation: the pure half of the opt-in browser capability.

Nothing here launches a browser, touches the network or imports Playwright.
It holds the decisions a browser-backed agent must make in code rather than in
a prompt: which origins the agent may navigate to (``access``), which requests
a page it opened may send (``network``), what a page observation is and how to
recognise that it changed (``observation``), and how rendered HTML becomes
plain, deterministic data (``extraction``).

Opt-in: inert until an agent is given the browser tools. A default agent never
imports this package; ``tests/test_default_footprint.py`` checks it.
"""
