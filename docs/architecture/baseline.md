# T0 — Verified baseline (2026-11-30)

What the template does today, measured rather than read from documentation.
Every claim below names how it was verified. "Verified" means it was executed
on 2026-11-30 against the locked environment (`uv sync --locked`, Python
3.11.9). "Unit-tested" means a test exercises the module but nothing on a
shipped entry point calls it.

> **Since this baseline.** B-01 to B-06 are fixed (`backlog.md` → Resolved),
> so the "Broken", "with defects" and "execution fails" entries in §2 and the
> table in §4 describe the tree as it was at this baseline, not today's. Runtime and install
> cost are measured in `footprint.md`. The baseline was taken on the template
> this repository was generated from: the branch and commit ids below belong
> to that template's history, and it compiled three graph shapes where this
> repository installs one (the tool loop).

## 1. Repository state and quality gate

| Item | Value | How verified |
|---|---|---|
| Branch / tree | the template's development branch, clean before this work | `git status` |
| `make check` (baseline) | **passed**: ruff format/lint, bandit, mypy (120 files), **1097 passed, 4 skipped**, coverage **94.92 %** (floor 88) | ran `make check` |
| Locked stack | langgraph 1.0.9, langgraph-checkpoint 4.0.0, langchain-core 1.5.3, langfuse 3.14.5, fastapi 0.133.1, starlette 0.52.1, mcp 1.27.1, langchain-mcp-adapters 0.2.2 | `uv.lock` |
| Upstream latest (for contrast) | langgraph 1.2.24, langfuse 5.2.0, langgraph-api 0.19.1, mcp 2.3.0 | PyPI, see `technology-assessment.md` |

No baseline failures. The four skipped tests are the opt-in live LM Studio
checks (`tests/test_lmstudio_live.py`).

## 2. Capability matrix

| Capability | Status | Evidence |
|---|---|---|
| Agent graph (tool loop, the installed shape) | **Verified**: compiled and run with a scripted model. The baseline also compiled the template's reflection and minimal shapes, which this repository does not install | `make graph-export`; `make inspector-demo` |
| Stop-reason routing, escalation on `max_tokens` | **Verified** | inspector demo run 3 (`stop_reason=max_tokens`, `escalated=true`) |
| Safety valve (`MAX_TOOL_CALLS`, wall clock) | Unit-tested against the compiled graph | `tests/test_graph.py` |
| Tool envelope (`ToolResultEnvelope`) | **Verified** | demo run 2 records `error_category=transient` |
| Policy preconditions (`GuardedToolNode`) | Unit-tested; **inactive in every shipped entry point** (API and CLI pass no policy) | `agent.py`, `interface/*` |
| Checkpointer `memory` | **Verified**, with defects B-01 and B-02 | `docs/architecture/backlog.md` |
| Checkpointer `sqlite` | **Broken** (B-05) | `build_checkpointer("sqlite")` raises |
| Conversation fork / history | Python API only, no HTTP or CLI surface | `agent.py:183-193` |
| MCP client (tools) | Discovery works; **execution fails** for coroutine-only tools (B-04) | repro below |
| MCP server, MCP resources | Not implemented | `docs/agent-network.md` |
| Agent Service Contract (`/health`, `/capabilities`, `/invoke`) | Implemented and tested | `tests/test_api_service_contract.py` |
| Peer-agent tools | Discovery works; **arguments are lost** (B-03) | repro below |
| `/.well-known/agent.json` | Serves the home-grown manifest; **not an A2A AgentCard** | A2A ≥0.3 uses `/.well-known/agent-card.json` |
| A2A JSON-RPC | Not implemented | no `message/send`, `tasks/*` in `src/` |
| Subagent coordinator | Unit-tested; not reachable from `Agent()`, the API or the CLI | `application/coordinator_service.py` |
| Langfuse tracing | Works through a fallback path (see ADR-0012) | `infrastructure/observability.py` |
| LangGraph Studio (`make run-dev`) | **Was broken; fixed in this change** | §3 |
| Local inspector, graph export, event contract | **New in this change** | ADR-0011 |
| Engineering Delivery Observatory | Emitter only, separate plane | ADR-0009 |
| Scheduling / proactive runs | Not implemented | ADR-0013 (proposed) |
| Auth on HTTP endpoints | None (no auth, CORS or rate limiting) | grep of `interface/api/app.py` |

## 3. Why `make run-dev` stopped working

Reproduced in order. Each fix exposed the next failure.

1. `make run-dev` → `/bin/sh: langgraph: command not found` (exit 127).
   `langgraph-cli` was never a dependency.
2. With the CLI provided, startup failed with
   `GraphLoadError: Failed to load graph 'agent' ... Graph factory <function build_graph>
   must take 0, 1, or 2 arguments. Got 6 parameters`. The `langgraph.json`
   target became invalid when ADR-0004 added keyword parameters to
   `build_graph`. The contract test only checked that the attribute existed.
3. Port behaviour. A `langgraph dev` whose graph failed to load kept its
   reloader running, and a `kill -9` of the reloader orphaned the uvicorn worker
   (parent PID 1) with the port still bound. The next start printed
   `Port 2024 is already in use, using port 51675 instead`, so the documented
   Studio URL pointed at nothing.
4. `langgraph-api` needs `starlette>=1.3.1`, against the locked 0.52.1, so the
   CLI cannot simply be locked as a dependency (ADR-0010). The newest server
   that resolves against the locked LangGraph is **0.13.8, which reports itself
   end of life** (B-07).

After the fix, everything was verified with the real server: health OK, the
assistant registered, the served topology identical to `make graph-export`, and
a run reaching the provider (a placeholder key produced the expected 401).
Details in `docs/langgraph-studio.md`.

## 4. Latent defects found (verified)

Each one was reproduced with a scripted model and no network; the probes are
summarised here. IDs refer to `backlog.md`.

| ID | Defect | Reproduction result |
|---|---|---|
| B-01 | Runs without a `thread_id` all write to the agent's session thread, so `/chat`, `/v1/chat/completions` and `/twilio/sms` callers share one ever-growing transcript | two `agent.run()` calls → the thread holds `['q1','ans','q2','ans']` |
| B-02 | Threaded turns are stored twice (`AgentService._remember` re-appends what the checkpointer already holds) | two turns on thread `t` → `['a','ans','a','ans','b','ans','b','ans']` |
| B-03 | Peer-agent tools lose their arguments | tool schema is `{arguments: object}`; `invoke({"query": "x"})` forwards `{'arguments': None}` |
| B-04 | Coroutine-only tools (all MCP adapter tools) cannot run through the sync tool node | result envelope: `NotImplementedError: StructuredTool does not support sync invocation`, mislabelled `transient`/retryable |
| B-05 | `CHECKPOINTER=sqlite` cannot work | the package is not declared (`RuntimeError`), and `SqliteSaver.from_conn_string` returns a context manager the code never enters |

The inventory also found, by inspection: async routes call the synchronous
agent, which blocks the event loop and starves `/health` (B-06). It found that
provider timeout exceptions map to `BUSINESS` and so to a non-retryable 409
(B-10). And the Twilio webhook neither validates signatures nor escapes TwiML,
and it logs phone numbers (B-09).

## 5. Documentation claims not backed by code

- `interface/api/app.py` says discovery follows "the A2A convention". It
  doesn't: there is no AgentCard schema and no JSON-RPC, and the path is A2A's
  legacy one.
- `docs/agent-network.md` says the MCP client "already works" (see B-04), that
  peer capabilities become usable tools (B-03), that `request_id` makes call
  chains traceable (the client never sends it), and that `/invoke` always
  returns an envelope (500 and not-initialised 503 return FastAPI's
  `{"detail"}`).
- `docs/api-patterns.md` says Pattern A is stateless; B-01 contradicts it.
- `checkpointing.py` says "SQLite is an opt-in extra"; no such extra is
  declared.
- ASCII graph diagrams in `README.md`, `docs/agent-template.md` and the
  `tool_loop` docstring (now `infrastructure/graph/builder.py`) omitted
  `begin_run`, the self-loop or `escalate`. The generated
  `docs/architecture/agent-graphs.md` supersedes them.

## 6. What this change adds (T1, T2)

| Deliverable | Where |
|---|---|
| Working Studio workflow | `make studio` (`run-dev` alias), `infrastructure/graph/studio.py`, `langgraph.json` |
| Diagnostics | `make studio-doctor` |
| Graph diagrams from compiled graphs, with a drift test | `make graph-export`, `docs/architecture/agent-graphs.md` |
| Shared tool loader (API, CLI and Studio bind the same tools) | `infrastructure/tools/dynamic.py` |
| Execution event contract and projection | `domain/execution/` |
| Local inspector (recorder, store, UI) | `infrastructure/inspector/`, `interface/inspector/`, `make inspector`, `make inspector-demo` |
