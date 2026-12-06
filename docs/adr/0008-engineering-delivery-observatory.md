# ADR-0008: Derive work units from git; treat AI as an added dimension

> **Amended by ADR-0009.** The decisions below — work units derived from git,
> automatic committed capture, AI as a dimension, no identity — all stand. What
> ADR-0009 changes is *where the backend lives*: the collector, storage,
> projection and dashboards this ADR describes are no longer in this repository.
> They move to a central Observatory collector (not included in this
> repository); this template ships the emitter only, with a closed (typed)
> attribute schema.

- **Status:** Accepted, amended by ADR-0009
- **Date:** 2026-09-09
- **Deciders:** Marcos Soto
- **Related:** supersedes `docs/adr/0007-ai-delivery-observatory-scope.md`;
  amended by `docs/adr/0009-emitter-only-engineering-telemetry.md`;
  `docs/engineering-delivery-observatory.md`

## Context

ADR-0007 built an observatory whose work units existed only when a developer ran
`make work-start` and `make work-end`. Two problems surfaced immediately.

**It would not be adopted.** No team reliably runs two extra commands around
every piece of work. DORA and GitHub do not ask anyone to: they derive
everything from artifacts that already exist — commits, branches, pull requests,
CI runs. A measurement system that needs discipline measures discipline.

**It asked the wrong headline question.** "How much AI are we using?" is a
vendor's question. The question worth answering is how efficiently software is
delivered, with AI assistance as one explanatory dimension among several.

There is an asymmetry that shapes the design: delivery leaves artifacts, and AI
use does not. Git records that a branch gained four commits; it does not record
what wrote them. Every vendor solves this the same way — Copilot metrics come
from the IDE plugin's telemetry, not from the repository — so the two halves of
the system necessarily have different mechanisms.

## Decision

We will build an **Engineering Delivery Observatory** with delivery as the
subject and AI as a dimension.

1. **Work units are derived, not declared.** Preference order: pull request →
   branch → issue → explicit declaration. This slice derives from branches.
   `derive_work_unit_id(repository, branch)` is a uuid5 under a fixed namespace,
   so every emitter computes the same key with no coordination — that shared
   derivation *is* the correlation strategy.
2. **Capture is automatic and committed, not remembered.** A `post-commit` /
   `post-checkout` git hook and the Claude Code `SessionStart` / `Stop` /
   `SessionEnd` hooks are checked into the repository. A developer clones and is
   instrumented; there is nothing to recall.
3. **Four dimensions, no composite.** Throughput, Flow, Quality, Efficiency are
   modelled and shown separately. There is no single productivity score, and
   change size is labelled as a change characteristic, never as output.
4. **Delivery evidence and AI evidence are separate contracts.**
   `DevelopmentEvent` and `AiObservation`, separate endpoints, separate tables.
   They meet only in the work-unit projection.
5. **`ai_observation_status` is derived with an explicit precedence**: an
   explicit declaration, then any observed session, then instrumented-and-silent
   (`no_observed_signal`), then `unknown`. The last two are distinct because a
   repository that was not watching is not evidence of an absence of AI.
6. **Comparisons are shown, never interpreted.** A period comparison (last 30
   days vs the previous 90) and an AI-observed vs no-signal cohort, each
   carrying its own disclaimer, and the cohort gated on a minimum sample.
7. **DORA and Copilot metrics are references, not claims.** Columns for PR lead
   time, review latency, CI outcomes and change failure rate exist in the views
   and stay NULL until the source exists. Nothing is estimated in the meantime,
   and no metric is called "DORA" until it matches the definition.
8. **The manual commands survive as a fallback**, for a task id, for work on
   trunk, and for closing before a squash merge hides it.

## Consequences

**Easier.** Telemetry accumulates while someone simply works. `no_observed_signal`
becomes meaningful for the first time — an instrumented branch with no session
is now real evidence, where previously it required someone to type `TOOL=none`,
which nobody would have. Adding GitHub later is additive: the reserved event
types and the NULL columns are already in place.

**Harder.** Branch names are reused, so a reused name maps onto the same unit
until the pull-request source disambiguates it. Merge detection via
`git merge-base --is-ancestor` misses squash merges. `git rev-list` after a
rebase cannot produce a reliable delta, so the snapshot falls back to the branch
total. Work not on a branch is invisible unless declared. And every one of these
is a reason the GitHub source is the next slice rather than an optional extra.

**Accepted risks.** The hooks run on every commit and every chat turn, so the
snapshot must be cheap and deduplicated — it is, by fingerprint — and must never
fail a commit, which is why it runs detached and always exits 0. Cycle time
measured from first commit to merge is not lead time, and the docs say so.

## Alternatives considered

- **Keep the declared lifecycle.** Rejected: it measures who remembers to run
  commands. This was ADR-0007's decision and the reason for this ADR.
- **Infer AI use from local files or transcripts.** Rejected outright: it would
  mean reading exactly the content this system promises never to read. Tool
  hooks and official APIs are the only accepted sources.
- **Auto-open a unit per Claude session and close it at session end.** Rejected:
  it measures Claude Code sessions, not units of work — a task spanning three
  sessions becomes three units, and every unit is AI-observed by construction,
  which makes the adoption denominator meaningless.
- **A single productivity score.** Rejected: it collapses four dimensions that
  move independently, and it is indefensible the first time someone asks how it
  is computed.
- **Start with the GitHub App.** Rejected for this slice only: it needs an app
  registration, an exposed collector and signature verification. Git-derived
  units work today on a laptop, and the schema is shaped so GitHub claims the
  same units later.
