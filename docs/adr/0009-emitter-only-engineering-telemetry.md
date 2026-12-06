# ADR-0009: Ship the Observatory's emitter only; the backend lives in a central collector

- **Status:** Accepted
- **Date:** 2026-09-11
- **Deciders:** Marcos Soto
- **Related:** amends `docs/adr/0008-engineering-delivery-observatory.md`;
  `docs/engineering-delivery-observatory.md`
- **Update 2026-12-06:** for the public release the emitter default changed to
  `OBSERVABILITY_MODE=disabled` (opt-in).

## Context

ADR-0008 built the Engineering Delivery Observatory *inside* this template:
client, FastAPI collector, PostgreSQL schema and projection, Metabase
provisioning, a compose file and six `make observability-*` targets to run it.
That was right for a pilot on one laptop. It is wrong for the thing this
repository is — a template that every new agent project is cloned from.

- **Every project carried a platform.** A team with five agents would have five
  collectors, five databases and five dashboards, or would have to delete the
  stack from each clone. The instruction "run `make observability-up` in each
  project" is the kind of instruction that never gets followed.
- **The analytics half was the heavy half.** The collector, `schema.sql`, the
  projection and the dashboard definitions were ~2,300 of the ~3,900 lines, plus
  Docker images and two coverage exclusions for code that could only be tested
  against live services.
- **The contract was open.** `attributes: dict[str, Any]` was guarded by a
  forbidden-key list, but a bag is a bag: a new caller could add any key that
  was not on the list. Privacy rested on the list being complete.
- **A central AI gateway now exists.** It already fronts LiteLLM, and
  token/cost correlation — the reserved `ai_usage` observation — belongs where
  the usage is seen, not on a developer's machine.

## Decision

1. **This repository is an emitter, not a platform.** `observability/` keeps
   the client (`client/`) and the wire contract (`domain/`) and nothing else.
   The collector, the database, the projection, the provisioning and the
   compose file are removed from the tree (they existed in an earlier
   in-tree version) and move to a central Observatory collector, which is
   not included in this repository.
2. **The schema is closed.** `DevelopmentEvent.attributes` and
   `AiObservation.attributes` are typed pydantic models with `extra="forbid"`.
   There is no free-form dict on the wire. The forbidden-key list stays as a
   second line of defence and as the oracle for a test that walks every model
   reachable from the two families. `schema_version` is bumped to 4.
3. **Capture stays automatic, on every branch.** The git and Claude Code hooks
   are unchanged in principle and gain a `trigger` dimension. `main`, `master`
   and `develop` produce the same evidence as any feature branch; their only
   difference is the daily-window lifecycle from ADR-0008.
4. **Work in flight is named, not inferred.** A dirty working tree is reported
   as `in_progress_activity` (dirty files, untracked files, lines added and
   deleted — counts only), separate from delivered change size.
5. **Active engineering time is the backend's to compute.** The emitter sends
   timestamps and brackets — `trigger` on snapshots, an `activity_observed`
   heartbeat at most every five minutes when a branch is unchanged,
   session start/end, verification start/end with `duration_seconds` — and
   never a time-on-task number of its own.
6. **Configuration stays where it was.** `OBSERVABILITY_MODE`, `_ENDPOINT`,
   `_ORGANIZATION`, `_PROJECT`, `_TIMEOUT_SECONDS`, `_API_KEY` and
   `_TRUNK_BRANCHES` keep their names and defaults. The DB and Metabase keys
   disappear. `repository`, `project` and `organization` are inferred from the
   origin remote's owner and name; the URL is discarded.
7. **The doctor checks the emitter, never a container.** `observability-doctor`
   distinguishes *client configured*, *hooks installed* and *endpoint
   reachable*. A backend that is down is a warning and exit 0; only a missing
   hook is a failure.
8. **No new infrastructure.** No queue, no broker, no OpenTelemetry collector.
   The sink is one `httpx.post` with a two-second timeout, no retries, and a
   `False` on any failure.

## Consequences

**Easier.** `make install && make setup-hooks` is the whole onboarding. The
template is ~2,300 lines and two Docker images lighter, has no coverage
exclusions in `observability/`, and every module in it is unit-tested against a
real git repository. Privacy is a property of the type system rather than of a
list: `tests/observability/test_domain_contract.py` fails the moment a field
named `commit_message` or `path` is declared anywhere on the wire. The contract
a collector must implement is written down in one place, before it is built.

**Harder.** A developer can no longer see a dashboard without a central
Observatory running somewhere. Until a collector implements `POST /events`,
`POST /ai-observations` and `GET /health`, telemetry is emitted into a void —
which is the same as before for anyone who never ran `make observability-up`,
and is what `observability-doctor` says plainly. The old collector, from an
earlier in-tree version, accepts `schema_version` 3, not 4; porting it means
adopting the typed attributes.

**Accepted risks.** Heartbeats are lost if the backend is down at that moment
(only snapshots are retried, because only they are idempotent). Untracked-file
names pass through the emitter's memory to be counted; they are never sent.
`null` fields are sent explicitly, which costs a few bytes per event and buys a
stable shape for the backend's columns.

## Alternatives considered

- **Keep the full stack but make it optional.** Rejected: optional
  infrastructure in a template is infrastructure every clone still carries and
  every sync still has to reconcile. The line between "emits" and "stores" is
  the one worth drawing.
- **Keep `attributes` free-form with the forbidden-key guard.** Rejected: the
  guard is a denylist and a denylist is never complete. A closed schema makes
  an unsafe addition a visible diff to one file.
- **Add a durable client-side queue for outages.** Rejected: a queue is a thing
  to operate, on every developer's machine. Snapshot retry on the next hook
  covers the evidence that matters; a lost heartbeat is a lost five minutes.
- **A separate `commit_observed` event.** Rejected as duplication: a snapshot
  with `trigger = commit` and `new_commits ≥ 1` already says it.
- **Compute active engineering time locally.** Rejected: it needs an idle
  threshold, which is a policy, and policies belong on the backend where they
  can change without redeploying every hook.
