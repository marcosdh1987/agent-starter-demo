# ADR-0013: Run proactive agents through a deterministic scheduler, not an LLM loop

- **Status:** Proposed
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** `docs/architecture/roadmap.md` T5; `docs/architecture/to-be.md` §9;
  ADR-0005 (the capability contract every mode reuses); ADR-0004 (policy
  enforcement)

## Context

Agents built on this template are invoked by a person (CLI, `/chat`, Open
WebUI) or by a program (`POST /invoke`). The next step is agents that act on a
schedule or in response to events: for example, an operations agent that
summarises overnight alarms at 06:00, or one that reacts to a webhook. Four
invocation modes are needed: interactive, scheduled, event-driven and
delegated.

The forces:

- **Autonomy is not authority.** A scheduled run must be bounded by the same
  tool policies, budgets and permissions as an interactive one, enforced in
  code (ADR-0004's `PolicyEngine`, the safety valve), whatever the model
  decides.
- **No new infrastructure for basic use.** The template runs with
  `uv sync` and nothing else. Redis, Celery, Temporal, Kafka or Kubernetes
  would have to earn their place.
- **Library state, checked 2026-11-30:**
  - APScheduler 3.11.3 (MIT) persists schedules in SQLite or Postgres through
    SQLAlchemy; it is a scheduler, not a queue. 4.0 is still a pre-release
    marked "do NOT use in production".
  - huey 3.5 has a SQLite backend with retries.
  - Procrastinate 3.12 (Postgres-only, MIT) provides durable at-least-once
    jobs with locks.

## Decision (proposed)

1. **One execution path.** Every mode becomes a `CapabilityRequest` executed by
   `Agent.invoke`. A new application-layer `InvocationService` stamps the mode,
   the trigger id and an idempotency key, and enforces budgets. Nothing
   schedules the LLM; the scheduler only decides *when* to call a capability.
2. **Single-instance mode first.** APScheduler 3.x with a SQLAlchemy job store
   on SQLite (`TASKS_DB`):
   - It runs in exactly one process (the API with `--workers 1`, or a dedicated
     `make scheduler`).
   - Each job has an explicit id, `replace_existing=True`, `max_instances=1`
     and `coalesce=True`.
   - Task definitions (input, capability, budget, enabled flag) and execution
     history live in our own SQLite tables, behind a `TaskRepository` port.
3. **Semantics stated, not implied.** Delivery is at most once in
   single-instance mode. A run that was executing when the process died is
   recorded as `abandoned` and not retried unless the task opts in. The
   idempotency key is `task_id + scheduled_fire_time`, so a manual re-trigger
   is explicit and distinguishable.
4. **Event-driven** triggers are a `POST /triggers/{name}` webhook. It
   validates a signed payload, maps it to a task and goes through the same
   path. It does not grow a separate execution route.
5. **Durable mode later.** When multi-instance or at-least-once delivery is
   required, the same ports get a Procrastinate adapter on the Postgres that
   will also hold `PostgresSaver`/`PostgresStore`.
6. **Control surface.** Create, update, pause, resume, trigger and cancel tasks
   through a small authenticated API, with execution history shown in the
   inspector (`invocation_mode` on `run_started`).

## Consequences

- Proactive agents need no new service for a single deployment, and a
  scheduled run is just a capability invocation: observable, budgeted and
  policy-checked like any other.
- Running more than one scheduler on the same job store duplicates work
  (APScheduler's documented constraint). The deployment docs must say "one
  scheduler per store" until durable mode exists.
- Cancellation of a run already in flight is cooperative: the safety valve's
  wall clock plus a cancel flag checked between supersteps. It cannot preempt
  a provider call mid-request.

## Alternatives considered

- **An agent that "decides when to act" in a loop.** Unbounded cost, no audit
  trail, no idempotency. Rejected on the autonomy-is-not-authority principle.
- **LangGraph Platform cron jobs** (`/runs/crons`). They require the Agent
  Server/LangSmith deployment, which is ELv2-licensed infrastructure with
  undocumented missed-run behaviour. Not a fit for a self-contained template.
- **Celery, arq or Temporal now.** They need Redis or a Temporal cluster on day
  one. Temporal is the right answer only when multi-step durable workflows
  appear.
- **APScheduler 4.** Not production-ready as of 2026-11-30.
