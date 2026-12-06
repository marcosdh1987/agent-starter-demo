# Prioritized improvement backlog (2026-11-30)

**P0** = wrong behaviour on a shipped path; fix before building on it.
**P1** = blocks a milestone or a security baseline. **P2** = correctness or
debt with a workaround. **P3** = polish. "Verified" means reproduced
(`baseline.md` §4); "inspected" means found by reading code with `path:line`
evidence, not yet reproduced.

Items struck through are fixed; the fix and its test are listed under
[Resolved](#resolved-2026-11-30).

| ID | P | Item | Type | Evidence | Milestone |
|---|---|---|---|---|---|
| ~~B-01~~ | P0 | ~~Runs without `thread_id` share the agent's session thread: cross-caller history leak on `/chat`, `/v1/chat/completions`, `/twilio/sms`, plus unbounded growth~~ **fixed** | bug | verified | before T3 |
| ~~B-02~~ | P0 | ~~`AgentService._remember` re-appends turns the checkpointer already stored (every threaded turn twice)~~ **fixed** | bug | verified | before T3 |
| ~~B-03~~ | P0 | ~~Peer-agent tools expose `{arguments: object}` and forward `{arguments: None}` → peers 422~~ **fixed** | bug | verified | before T6 |
| ~~B-04~~ | P0 | ~~MCP (coroutine-only) tools fail in the sync tool node, mislabelled `transient`~~ **fixed** | bug | verified | before T6 |
| ~~B-05~~ | P1 | ~~`CHECKPOINTER=sqlite`: dependency undeclared; `from_conn_string` is a context manager. Pin `langgraph-checkpoint-sqlite>=3.0.2,<3.1` for checkpoint 4.0, or upgrade with B-07~~ **fixed** | bug | verified | T7 |
| ~~B-06~~ | P1 | ~~Async routes call the sync agent, blocking the event loop (one request at a time; `/health` starves)~~ **fixed** | bug | inspected (`app.py` routes) | T5 |
| ~~B-07~~ | P1 | ~~Upgrade the LangGraph stack (langgraph 1.0.9 → 1.2.x, checkpoint 4.3) so `make studio` resolves a supported `langgraph-api` (0.13.8 is EOL); revisit the starlette constraint~~ **fixed** (the starlette constraint remains: step U3) | debt | verified (server log) | T3 |
| B-08 | P1 | Langfuse adapter: dead v2 import and v3-invalid kwargs; upgrade to SDK v4/v5; inject a shared `TracerProvider` | debt | inspected + upstream source | T3 |
| B-09 | P1 | No auth on `/invoke`, `/chat` or `/v1/*`; Twilio webhook unsigned, TwiML unescaped, PII logged at INFO | security | inspected | T6 |
| B-10 | P2 | Provider `APITimeoutError` classified `BUSINESS` → non-retryable 409 | bug | inspected (`capability_service.py`) | T3 |
| B-11 | P2 | `/.well-known/agent.json` claims "A2A convention" on A2A's legacy path; rename the claim, move the A2A card to `agent-card.json` with T6 | doc/interop | verified vs spec | T6 |
| B-12 | P2 | `request_id` never sent by the peer client; no `traceparent` | interop | inspected | T3 |
| B-13 | P2 | Langfuse session = process UUID; caller `thread_id` never reaches traces | observability | inspected | T3 |
| B-14 | P2 | `graph_invoker` (subagents) passes no `thread_id` → fails against a checkpointed graph | bug | inspected | — |
| B-15 | P2 | `Dockerfile.api` uses `pip install .` (ignores `uv.lock`) and runs as root | supply chain | inspected | T8 |
| B-16 | P2 | Inspector writes synchronously; move to a bounded queue + worker, report drops (ADR-0012 §5) | debt | design | T3 |
| B-17 | P2 | Studio runs are neither traced (Langfuse) nor recorded (inspector) | observability | verified | T3 |
| B-18 | P2 | No checkpoint retention or pruning; add a scheduled `delete_thread`/`prune` job | ops | inspected | T5/T7 |
| ~~B-19~~ | P3 | ~~Stale ASCII graph diagrams in `README.md`, `docs/agent-template.md`, the `tool_loop` docstring → link `agent-graphs.md`~~ **fixed**: all three now show the installed tool loop (`begin_run`, the `pause_turn` self-loop, `escalate`), and `README.md` and `docs/agent-template.md` point at the generated `agent-graphs.md` | doc | verified | — |
| B-20 | P3 | `/v1/chat/completions` "streaming" sends one chunk after the full run | feature | inspected | T6 |
| B-21 | P3 | Inspector: request `subgraphs=True` so subagent graphs appear nested | feature | design | T3 |
| B-22 | P3 | Peer HTTP client: hard-coded 30 s timeout, clients never closed | bug | inspected | T6 |
| B-23 | P1 | Every provider and optional integration is a base dependency: 150 MB and 117 distributions installed for an agent that uses about 35 MB and 42. Split into extras. **First step done:** `ipykernel` and `nbstripout` moved to the dev group (was 200 MB and 144) | debt | measured (`footprint.md`) | before T8 |
| B-24 | P1 | `langchain-community` is being sunset and warns at import from 0.4.2, which fails the suite at collection. Only `infrastructure/tools/wikipedia.py` uses it | debt | verified (`dependency-upgrade-plan.md`) | with B-07 |
| B-25 | P2 | A coroutine-only tool has no per-call timeout: a hung MCP call holds its run until the wall-clock valve is next checked, which is between steps | bug | inspected (`sync_bridge.py`) | T6 |
| B-26 | P3 | Peer tool arguments are untyped (the manifest declares names only); a strict provider may reject or mis-type them. Closed by typed `input_schema` on `CapabilitySpec`, which the tool already honours | interop | inspected | T6 |
| B-28 | P2 | Skill eval cases score completion by phrases the scripted model emits; real models that answer correctly in other words are counted as failures | test debt | verified (live run, `docs/runtime-skills.md`) | T7 |

## Resolved (2026-11-30)

Each was reproduced as a failing test first, then fixed. Decision record for
the first two: ADR-0015.

| ID | Fix | Proof |
|---|---|---|
| B-01 | A run without a `thread_id` gets a private thread, discarded when the run ends (`AgentService.run`, `.stream`) | `tests/test_conversation_isolation.py::TestRunsWithoutAThread` |
| B-02 | The store declares `persists_runs`; the service then neither prepends history nor appends the exchange | `tests/test_conversation_isolation.py::TestRunsOnAThread` |
| B-03 | Peer tools carry an explicit argument schema built from the peer's manifest; null optionals are not sent | `tests/test_remote_agent.py::TestPeerToolArguments` |
| B-04 | The tool node gives a coroutine-only tool a sync entry point on one long-lived loop (`infrastructure/tools/sync_bridge.py`) | `tests/test_coroutine_tools.py`, including a real stdio MCP server |
| B-05 | `sqlite` extra declared and locked; the saver is built on an owned connection; `CHECKPOINTER_PATH` added | `tests/test_conversation_isolation.py::TestSqliteCheckpointer` |
| B-06 | Agent and embedding calls run in the worker pool (`run_in_threadpool`); runs on one `thread_id` take turns, since the pool lets them overlap | `tests/test_api.py::TestRunsDoNotBlockTheEventLoop`, `tests/test_conversation_isolation.py::TestConcurrentRunsOnOneThread` |
| B-07 | Lock-only bump: `langchain` 1.5.2, `langgraph` 1.2.24, `langchain-core` 1.8.5, `langgraph-checkpoint` 4.3.2; floors raised in `pyproject.toml` | `make ci` green; `make studio` serves `langgraph-api` 0.19.1 (health, topology and a run checked live) |

Found and fixed on the way:

- **The template's `minimal` graph shape counted iterations across turns** on
  a checkpointed thread. Found, in the template, by generating a project from
  each of its graph shapes and running its gate. That shape is not part of
  this repository, which installs the tool loop only.
- **There was no single place to list an agent's own tools.** Both agents
  derived from the template worked around it (one built tools separately in
  the CLI and the API, one rewrote the default provider to take a config).
  `build_local_tools(config)` now feeds every entry point, and three template
  tests no longer assume the tool is Wikipedia. Found by building a tool agent
  from the README (`docs/adding-tools.md`).
- **The Langfuse SDK was imported with tracing off**, costing about 40% of
  import time. Now loaded on first use (`footprint.md`).

## Suggested order

1. **B-08**, then **B-24**. Together they unblock T3.
2. **B-09** (API key, Twilio) before anything is exposed beyond localhost.
3. **B-23**, the extras split, with a migration note.
4. Then the sequence in `implementation-plan.md`.
