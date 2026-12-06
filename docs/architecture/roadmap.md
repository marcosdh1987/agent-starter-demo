# Roadmap: T0–T8

Status as of 2026-11-30. T0–T2 are delivered by this change; T3–T8 are designs
to build one at a time. Each milestone lists its exit criteria so "done" is
checkable. The P0 bugs that sat under the observability and interop work
(B-01 to B-04), and B-05 and B-06, are fixed. The build order for T3 to T6, cut
into reviewable changes, is in `implementation-plan.md`; the level each
milestone belongs to is in `docs/usage-levels.md`.

| Milestone | Status | Decision record |
|---|---|---|
| T0 Architecture baseline & assessment | ✅ delivered | `baseline.md`, `technology-assessment.md` |
| T1 Restore Studio, graph export | ✅ delivered | ADR-0010 |
| T2 Local Agent Inspector (PoC) | ✅ delivered | ADR-0011 |
| T3 Unified runtime observability | designed | ADR-0012 (proposed) |
| T4 Configurable agent profiles | designed | ADR to write when started |
| T5 Scheduled & proactive execution | designed | ADR-0013 (proposed) |
| T6 Interoperability (A2A, MCP server, auth) | designed | ADR to write when started |
| T7 Memory, feedback, evaluation | designed | ADR to write when started |
| T8 Readiness for an external reference implementation | designed | — |
| T9 Runtime skills & progressive disclosure | PoC delivered, opt-in; first live evaluation recorded | ADR-0014 |

---

## T3 — Unified runtime observability

**Goal:** one instrumentation path for every backend, correlated across agents
and processes, that never breaks a run.

1. **Prerequisites:** B-07 (LangGraph stack bump) and B-08 (Langfuse v4/v5:
   construct `CallbackHandler()` with no arguments, and pass
   `langfuse_session_id` and `langfuse_user_id` as metadata).
2. **Event bus:** `infrastructure/inspector/` gains a bounded queue
   (`maxsize` configurable, default 10 000) drained by one worker thread.
   Overflow increments a counter that the final event reports. The recorder
   never blocks on I/O.
3. **`OtelEventSink`:** maps `ExecutionEvent` to OTel GenAI v0.1.0:
   - run → `invoke_workflow {agent_id}` (span kind INTERNAL);
   - node → internal span `node {node_id}`;
   - tool → `execute_tool {tool}`, with `gen_ai.tool.call.id`;
   - model response → chat span only if no LLM instrumentation is active;
   - attributes `gen_ai.conversation.id = thread_id`, `gen_ai.usage.*` only
     when reported, `error.type = error_category`.

   The semconv version lives in one constant.
4. **One `TracerProvider`** built in `agent.py` and handed to Langfuse and the
   OTLP exporter. Config validation refuses two LLM-level instrumentations at
   once.
5. **Propagation:** inject W3C `traceparent` in `RemoteAgentClient` and extract
   it in the API middleware. Send `request_id`. Studio parity: record and trace
   inside `make_graph` by wrapping the graph's own stream, not callbacks.
6. **Settings:** `OTEL_EXPORTER_OTLP_ENDPOINT`, `TELEMETRY_CAPTURE=none|preview|full`
   (default `none` for OTLP), `TELEMETRY_QUEUE_SIZE`.

**Exit criteria:**
- A two-agent call produces a single trace in Jaeger or Phoenix (via
  `docker compose --profile observability`).
- Token totals are equal in the inspector, OTLP and Langfuse for the same run.
- Killing the collector mid-run leaves the run successful, with
  `events_dropped > 0` reported.
- Engineering-delivery telemetry is untouched (ADR-0009).

## T4 — Configurable agent profiles

**Goal:** deploy the same image as different agents without code changes.

- `profiles/<name>.yaml`, validated by a pydantic `AgentProfile`:
  - `identity` (slug, version, description);
  - `prompts` (name + version, or inline);
  - `model` (provider, model, budgets);
  - `tools` (allowlist);
  - `capabilities`;
  - `peers`;
  - `mcp_servers` (references, no secrets);
  - `policy` (preconditions);
  - `limits` (iterations, tool calls, wall clock);
  - `persistence`;
  - `observability`;
  - `schedules`.
- **Precedence:** explicit kwargs > environment > profile file > defaults, so
  every existing `.env` keeps working. `AGENT_PROFILE=path` selects one.
  **Secrets are never in profiles**: fields typed `SecretRef` (`env:NAME`)
  resolve at load.
- **Validated before activation:** `make profile-check PROFILE=…` resolves the
  model, prompts, tools and peers (dry run, no calls) and prints the
  `configuration_version` hash.
- Every run records `configuration_version` on `run_started`. This already
  exists: `configuration_fingerprint()` in ADR-0011.

**Exit criteria:** two profiles running from one image in
`docker-compose.agents.yml` with different identities and tools; an invalid
profile fails at startup with the field named.

## T5 — Scheduled and proactive execution

ADR-0013 records the full design. Increments:

1. An `InvocationService` plus a `TaskRepository` port with a SQLite adapter,
   holding tasks (id, capability, arguments, schedule, budget, enabled) and
   executions (id, task, mode, idempotency key, status, timing, run_id).
2. An APScheduler 3.11 runner (`make scheduler`, or in-process with
   `SCHEDULER_ENABLED=true` and `--workers 1`), with `max_instances=1` and
   `coalesce=True`.
3. A control API: `POST/PATCH /tasks`, `POST /tasks/{id}:pause|resume|trigger|cancel`,
   `GET /tasks/{id}/executions`. Authenticated (depends on T6 auth).
4. Signed webhook triggers, `POST /triggers/{name}`.
5. Inspector: filter by `invocation_mode`, and link each execution to its run.

**Exit criteria:**
- A recurring task survives a restart without double-firing.
- A manual trigger records a distinct key.
- A task without a policy and budget is refused.
- A failed execution is inspectable end to end.
- Delivery semantics are documented in `docs/`.

## T6 — Interoperability

- **Keep:** `/health`, `/capabilities`, `/invoke`. Add typed `input_schema` and
  `output_schema` to `CapabilitySpec`, plus a capability `version`. These are
  additive fields, so old consumers ignore them.
- **A2A facade:** `a2a-sdk[fastapi]` (1.4, spec 1.0, Apache-2.0) mounted next to
  the contract. Capabilities map to `AgentSkill`s, `SendMessage` to
  `Agent.invoke`, and long runs to tasks (T5 repository). The card is served at
  `/.well-known/agent-card.json`. Claim compliance only after
  `a2aproject/a2a-tck` passes.
- **MCP server facade:** `FastMCP` from `mcp<2` (spec 2025-11-25), mounted at
  `/mcp`. Streamable HTTP, stateless, tools only, with `outputSchema`; each
  tool is a capability.
- **Auth:** an API-key middleware first, declared in the AgentCard
  `securitySchemes`; OAuth 2.1 resource-server mode when needed. Also fix
  Twilio signature validation (B-09).
- **Errors:** the envelope everywhere, including 500 and "not initialised"
  (currently FastAPI's `{"detail"}`).
- **Demonstration:** two independently deployed containers
  (`docker-compose.agents.yml`). Agent B fetches A's card, picks a skill and
  calls it, producing one trace across both (T3).

**Exit criteria:** TCK passing for the declared binding; the two-container demo
scripted in `make interop-demo`; existing `/invoke` tests unchanged.

## T7 — Memory, feedback and evaluation

| Kind | Store | Owner |
|---|---|---|
| Conversation history & checkpoints | LangGraph checkpointer (memory → SQLite → Postgres) | infrastructure |
| Execution history | run store (ADR-0011), and task executions (T5) | infrastructure |
| Operational / domain memory | LangGraph `BaseStore` (`SqliteStore` / `PostgresStore`, TTL) | behind a `MemoryStore` port |
| Knowledge retrieval | per-agent retriever tool (vector DB optional) | tools |
| Human feedback | `feedback` table: run_id, verdict, correction, reviewer, timestamp | application |
| Evaluation datasets | JSONL cases exported from reviewed runs | `evals/` |

- **Feedback:** `POST /runs/{run_id}/feedback` and an inspector panel. Mark a
  run successful or unsuccessful, correct the conclusion, attach a note.
- **Evaluation cases:** a reviewed run exports `{input, expected, tags,
  configuration_version, graph_version}`. `make eval` replays the cases against
  a profile and reports a diff.
- **The improvement cycle:** Observe → Evaluate → Propose → Test → Approve →
  Deploy. A proposal is a profile or prompt version change in a PR; the eval
  suite runs in CI; a human approves the merge. **The agent never edits its own
  prompts, policies, permissions, tools or models**, and nothing in the runtime
  has write access to them.
- **Postgres** stays optional. It becomes a recommendation once T5 durable
  mode or a multi-instance deployment needs it.

## T8 — Readiness for an external reference implementation

The Intelligent Control Room (ICR) lives in **its own repository**, created
with `make init`. This template only has to be ready for it.

- `make init` output passes `make ci` for all three shapes (already guarded by
  `tests/test_init_blueprints.py`). After init, `make graph-export` documents
  the installed graph.
- A domain-agnostic checklist in `docs/`: profile, capabilities, policies,
  schedules, observability backend, deployment.
- Hardened image: install from `uv.lock`, non-root user, health checks that are
  not blocked by runs (B-06, B-15).
- Hard rule: no industrial vocabulary, data or dependencies in the template.
  ICR-specific tools, policies and schedules arrive as profile and plugin code
  in the derived repository.

## T9 — Runtime skills and progressive disclosure

**Goal:** agents that acquire specialised expertise through skills instead of
one agent per specialisation. Design, security model, technology assessment and
evaluation: `docs/runtime-skills.md`. Decision: ADR-0014.

Numbered T9 because it was added after T0–T8, not because it comes last. It
depends on nothing above, and its later increments attach to T4, T5 and T6.

- **Delivered (opt-in, PoC):** `domain/skills/`, `SkillRegistry`, the Agent
  Skills loader, `build_skill_graph`, the `list_skills` and `run_with_skills`
  capabilities, event contract v2, inspector support, `make skills-demo` and
  `make skills-eval`.
- **Evaluated live (2026-11-30)** on two local models through LM Studio, at 2
  and 14 skills, in four arms (`docs/runtime-skills.md` → Evaluation).
  Traditional loading was cheapest and never wrong at 2 skills; explicit
  activation was best at 14; eager loading was worst at 14; automatic
  progressive disclosure saved tokens at 14 and cost calls, time and some
  accuracy. Decision: neither skills nor progressive disclosure becomes a
  default.
- **Next:** repeat on a hosted provider, and replace the phrase-matching
  completion check (backlog B-28).
- **Then, in order:** `Agent(skills=...)` and settings; a `skills:` section in
  profiles (T4); scheduled and event activation through ADR-0013's tasks (T5);
  enforced input/output contracts and A2A skill mapping (T6); skills over the
  MCP Skills extension; skill evaluation in CI (T7).

**Exit criteria for the next increment:** a live evaluation on at least two
providers recorded in `docs/runtime-skills.md`. One provider is recorded so
far, and the decision from it is that neither becomes the default.
