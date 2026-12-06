# ADR-0007: Observe the development process, not the agent runtime

> **Superseded by ADR-0008.** The boundary drawn here — development process, not
> agent runtime — still holds and is unchanged. What ADR-0008 replaces is the
> decision below that a work unit is *declared* by the developer: that made
> adoption depend on remembering two commands, and made AI adoption the headline
> rather than delivery. Work units are now derived from git.

- **Status:** Superseded by ADR-0008
- **Date:** 2026-09-09
- **Deciders:** Marcos Soto
- **Related:** `docs/adr/0008-engineering-delivery-observatory.md`,
  `docs/engineering-delivery-observatory.md`, `docs/langfuse-tracing.md`

## Context

We want to know how much of our development work has an observable AI signal,
how long that work takes, how often local verification succeeds, and how large
the resulting changes are — the kind of thing an engineering manager or a PM
asks about a project.

An earlier framing of this drifted toward runtime observability: instrumenting
`AgentService`, LangGraph node execution, tool calls, retries and escalation.
That is a different question, it is largely covered by Langfuse already, and
it answers nothing about how software gets built.

There is a second force. Any system that measures development work can become
a system that ranks developers. Once identity is in the contract, removing it
later is a migration and a political argument; keeping it out is free.

## Decision

We will build an `AI Delivery Observatory` as a bounded context in
`observability/`, outside `src/agent_starter_demo/`, that emits exactly one
telemetry scope: `development`.

1. **The unit of measurement is a declared `DevelopmentWorkUnit`** — an
   explicit span opened with `make work-start` and closed with `make work-end`.
   Declared rather than inferred, because an inferred unit of work is a guess.
2. **AI usage is modelled as an observation, not a fact.**
   `ai_observation_status` is `observed | no_observed_signal | unknown`. We do
   not read anything on the machine to narrow that down.
3. **The event contract carries no developer identity, and refuses to.**
   `TelemetryEvent` forbids extra fields and rejects attributes named or
   containing identity, content or secret markers, recursively.
4. **Local verification is not CI.** `verification_*` events describe local
   checks. CI, PR and review events are reserved in the enum but unemitted, so
   a future GitHub source needs no migration.
5. **`.observability/` is ephemeral local state only.** It exists so
   `work-start` and `work-end` can refer to the same unit. The analytical store
   always lives behind the collector.
6. **The client is destination-agnostic.** Local pilot and central team
   collector differ by `OBSERVABILITY_ENDPOINT` and nothing else.
7. **Telemetry is best-effort.** No sink raises; local state is written before
   any event is emitted; a downed collector never blocks a developer.
8. **The runtime plane is deferred.** `TelemetryScope.AGENT_RUNTIME` exists in
   the contract and nothing emits it.

## Consequences

**Easier.** The agent package is untouched, so this cannot regress it. The
domain fold is a pure function, so verification counting is tested without a
database. The absence of identity is what makes it safe to point several
developers at one collector. Adding a GitHub source later is additive.

**Harder.** Work units must be declared, so coverage depends on developers
running two commands — undeclared work shows up as `unknown`, which is honest
but is not the same as complete. Best-effort delivery means an unreachable
collector loses events; there is no retry queue. And several natural questions
("did AI make this faster?") stay unanswerable until there is an experimental
design, which is the point rather than a gap.

**Accepted risks.** Metabase provisioning talks to a moving API; it is
idempotent and degrades to a printed instruction rather than a traceback. The
`unknown` bucket may dominate early, and the dashboard must keep showing it as
its own category rather than folding it into "no AI".

## Alternatives considered

- **Instrument `AgentService` and LangGraph.** Rejected: it answers a runtime
  question, Langfuse covers most of it, and it would have coupled a delivery
  metric to this repository's own agent.
- **Infer work units from git branches or commits.** Rejected: it removes the
  declaration burden but replaces a fact with a guess, and the resulting
  metrics cannot be defended when someone disagrees with them.
- **`ai_used: bool`.** Rejected: not observing a signal is not evidence of
  absence, and a two-valued field forces a claim we cannot support.
- **Include a developer id "for filtering only".** Rejected: the dashboard's
  audience makes per-person breakdown the path of least resistance, and the
  cheapest way to prevent a ranking is to make one impossible to compute.
- **A custom frontend instead of Metabase.** Rejected: a pilot does not need a
  frontend to maintain.
