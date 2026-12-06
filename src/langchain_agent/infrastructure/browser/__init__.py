"""Browser infrastructure: the thread that owns the browser, and the driver.

Layout, by how much of it a test can reach without a browser:

- ``settings`` — ``BROWSER_*`` settings, read from the environment and ``.env``.
- ``profile`` — where a persistent session may live (never in a Git worktree).
- ``worker`` — :class:`~langchain_agent.infrastructure.browser.worker.BrowserWorker`,
  a dedicated thread that owns the browser for its whole life. Generic over
  what it owns, so it is tested with a fake.
- ``errors`` — how a browser failure becomes a categorised envelope.
- ``playwright_driver`` — the only module that imports Playwright. Excluded
  from coverage and exercised by the opt-in live smoke test
  (``make browser-smoke``).
- ``login`` — a manual, observed sign-in into a persistent profile.

Opt-in: created with ``make init ... WITH=browser`` and installed with
``uv sync --extra browser``. A default agent never imports this package.
"""
