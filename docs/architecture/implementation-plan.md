# Implementation plan: profiles, authenticated APIs, distributed observability, proactive execution

Status: plan, 2026-11-30. `roadmap.md` says *what* each milestone is and how
"done" is checked. This document says in *what order* to build them, cut into
changes small enough to review one at a time, and what each change must leave
untouched.

Nothing here is implemented. The stabilisation that had to come first is:
backlog B-01 to B-06 are fixed, and the default path has a measured contract
(`footprint.md`, `tests/test_default_footprint.py`).

## Guardrails for every change below

A change is not mergeable if it breaks one of these. They are the same rules as
`docs/usage-levels.md`, stated as checks.

| Guardrail | Check |
|---|---|
| A default agent needs no service and loads no opt-in dependency | `tests/test_default_footprint.py` |
| All three blueprints generate a project that passes its own gate | `make init` for each `TYPE`, then `make ci`; `tests/test_init_blueprints.py` |
| The Agent Service Contract keeps its shapes | `tests/test_api_service_contract.py` unchanged |
| Existing `.env` files keep working | new settings default to today's behaviour; `tests/test_config.py` |
| `Agent(...)` and `build_graph(...)` keep their signatures | `tests/test_agent.py`, `tests/test_init_blueprints.py` |
| Layering holds | `tests/test_architecture_boundaries.py` |
| New third-party dependencies are extras, never base | `pyproject.toml` review; `make footprint` |
| Nothing domain-specific | review |

## Order

```
U1 lock bump ──► U2 Langfuse ──► O-series (observability)
      │
      └──► U3 FastAPI/Starlette ──► A-series (auth) ──► S3/S4 (task API, triggers)
                                         │
P-series (profiles) ─────────────────────┴──► S-series (scheduler)
```

Profiles do not depend on the upgrades and can start at once. Auth comes
before the scheduler's control API, because an unauthenticated endpoint that
creates unattended runs is worse than no endpoint.

## U: dependency upgrades

Detailed in `dependency-upgrade-plan.md`. Three lock-only changes, each with
`make check` as its whole diff of behaviour:

| ID | Change | Unblocks |
|---|---|---|
| U1 | `langchain` 1.2 → 1.5, `langgraph` 1.0 → 1.2, `langchain-core` 1.5 → 1.8 | a supported Studio server (B-07) |
| U2 | `langfuse` 3 → 5 and the adapter rewrite (B-08) | O-series |
| U3 | `fastapi` 0.133 → 0.165, `starlette` 0.52 → 1.x; lock `langgraph-cli` as a dev group | reproducible Studio; A-series |
| U4 | move `ipykernel` and `nbstripout` to the dev group (B-23, first step) | smaller images |

## P: configurable profiles (T4)

Goal: the same image runs as different agents. A profile is a file that
supplies defaults; it never becomes mandatory.

| ID | Change | Exit check |
|---|---|---|
| P1 | `AgentProfile` (pydantic, `extra="forbid"`) with `identity`, `model`, `limits`, `persistence`. A loader in `infrastructure/` reads YAML; `AGENT_PROFILE=path` selects it. Precedence: explicit kwargs > environment > profile > defaults | With no `AGENT_PROFILE`, `AgentConfig()` is byte-for-byte what it is today. An invalid profile fails at startup naming the field |
| P2 | `tools` (allowlist over the tools the composition root offers), `mcp_servers` and `peers` as references. `SecretRef` (`env:NAME`) for anything secret | A secret written literally into a profile is rejected. A profile cannot name a tool the code did not register |
| P3 | `policy` (named preconditions from a registry in `agent.py`), `skills` (directory, pinned names, permissions) | A profile selects among rules that exist in code; it cannot define one. Skills stay off unless the section is present |
| P4 | `make profile-check PROFILE=...`: dry-run resolution, prints `configuration_version`. Two profiles from one image in `docker-compose.agents.yml` | Two containers, one image, different `/capabilities` |

Design constraints:

- **A profile selects; code defines.** Tools, policies and capabilities are
  registered in the composition root. A profile enables a subset by name. That
  keeps "tool permission enforcement independent from skill instructions" true
  for profiles too: a YAML file cannot grant what the code did not offer.
- **`config.py` stays the shared kernel.** The profile loader produces
  overrides for `AgentConfig`; it does not replace it, and `domain/` still
  never imports configuration.
- **YAML needs a parser.** `pyyaml` is already present transitively; declare it
  in an extra (`profiles`) so the base install does not gain a dependency.
  Without the extra, `AGENT_PROFILE` fails with a message naming it.

## A: authenticated agent APIs (T6, first slice; backlog B-09)

Goal: an agent can be exposed beyond localhost without a reverse proxy doing
all the work, and a peer can call it with a credential.

| ID | Change | Exit check |
|---|---|---|
| A1 | API-key dependency on `/invoke`, `/chat`, `/v1/*`. Keys from `AGENT_API_KEYS` (hashed comparison, constant time). `/health` and `/.well-known/*` stay open. **Off when no key is configured**, with a startup warning if the bind address is not loopback | A request without a key gets 401 with a `ToolResultEnvelope` of category `permission`. With no key configured, every existing API test passes unchanged |
| A2 | `RemoteAgentClient` sends a per-peer key and a `request_id` (B-12). `PEER_AGENTS_JSON` accepts `{"name": {"url": ..., "api_key_env": ...}}` next to today's `{"name": "url"}` | Both shapes parse. The key never appears in logs or in an envelope |
| A3 | Twilio: validate `X-Twilio-Signature`, escape TwiML, stop logging phone numbers and bodies at INFO | A forged request gets 403. A reply containing `<` renders as text |
| A4 | The envelope on every failure of `/invoke`, including 500 and "not initialised" 503 | The contract test gains two cases; none changes |
| A5 | Declare the scheme: `securitySchemes` in the discovery document; typed `input_schema` / `output_schema` on `CapabilitySpec` (additive) | Old consumers ignore the new fields. The peer tool already honours `input_schema` when a manifest carries one |
| A6 | OAuth 2.1 resource-server mode, behind an `auth` extra | Only when a deployment needs it |

Compatibility: authentication is opt-in by configuration, so a derived project
that upgrades sees no behavioural change until it sets a key. The warning in
A1 is the only new output.

## O: distributed observability (T3, ADR-0012)

Goal: one trace across two agents, one instrumentation path, and a run that
never fails because telemetry did.

| ID | Change | Exit check |
|---|---|---|
| O1 | U2: Langfuse v5 adapter. `CallbackHandler()` with no arguments, session and user through metadata. Caller `thread_id` reaches the trace (B-13) | Traces group by conversation. The handler is still not imported when Langfuse is off |
| O2 | Event bus: bounded queue and one worker thread in `infrastructure/inspector/`; drops counted and reported on the final event (B-16) | A slow sink does not slow a run. `events_dropped` is visible |
| O3 | `OtelEventSink`: `ExecutionEvent` → OTel GenAI spans. One `TracerProvider` built in `agent.py`. `OTEL_EXPORTER_OTLP_ENDPOINT`, `TELEMETRY_CAPTURE`. Behind an `otel` extra | With the endpoint unset, no OTel SDK module is imported. Token totals match the inspector's |
| O4 | W3C `traceparent`: injected by `RemoteAgentClient`, extracted by API middleware | Two agents, one trace, in Jaeger via `docker compose --profile observability` |
| O5 | Studio parity: record and trace inside `make_graph` (B-17) | A Studio run appears in the inspector |

O2 and O3 are independent of O1 and can be built in parallel with it.

## S: proactive execution (T5, ADR-0013)

Goal: an agent that runs on a schedule or a trigger, deterministically, with a
budget, and leaves a record.

| ID | Change | Exit check |
|---|---|---|
| S1 | Pure domain rules: task, execution, idempotency key, "is it due". `InvocationService` in `application/`. `TaskRepository` port with a SQLite adapter | Exhaustive unit tests with no clock and no database. A task without a budget and a policy is refused |
| S2 | Runner: `make scheduler` (separate process) or in-process with `SCHEDULER_ENABLED=true`. APScheduler behind a `scheduler` extra | A recurring task survives a restart without double-firing |
| S3 | Control API: create, pause, resume, trigger, cancel; list executions. Requires A1 | Refuses to mount without authentication configured |
| S4 | Signed webhook triggers, `POST /triggers/{name}` | An unsigned or replayed request is rejected |
| S5 | Inspector: filter by invocation mode, link execution to run | A failed execution is inspectable end to end |

A scheduled task is only a stored capability request. The scheduler therefore
goes through `Agent.invoke`, the same door as HTTP and the CLI, and gains
nothing the contract does not already allow. `examples/skills_agent.py` has a
stand-in `TaskRunner` that already keeps this rule.

## What this plan deliberately leaves out

- **A2A and MCP server facades** (T6, second slice). They sit on A5's typed
  schemas and are worth doing only against the conformance kit.
- **Memory, feedback and evaluation** (T7). It depends on S1's execution
  records and O-series identifiers.
- **Postgres.** Optional until a durable scheduler or several instances need
  shared state.
- **`Agent(skills=...)`.** Decide from the live evaluation in
  `docs/runtime-skills.md` first; it widens the `build_graph` contract for
  all three blueprints.

## Risks

| Risk | Mitigation |
|---|---|
| A profile file becomes the only documented way to configure an agent | The four-step quick start in `usage-levels.md` uses `.env` only; P1's exit check is "no profile, no change" |
| Extras fragment the install matrix | One CI job installs with no extras and runs the default-footprint test and the blueprint gate |
| Auth defaults to off and someone exposes an agent | A1's startup warning on a non-loopback bind; B-09 stays open until A1 ships |
| Scheduler and API in one process double-fire under several workers | S2 documents `--workers 1` for in-process mode and makes the separate runner the default |
| Upgrades land together and a regression cannot be attributed | U1 to U4 are separate lock-only changes |
