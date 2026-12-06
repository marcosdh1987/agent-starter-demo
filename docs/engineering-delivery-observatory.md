# Engineering Delivery Observatory — the emitter

This repository ships the **client half** of the Engineering Delivery
Observatory: an emitter that sends aggregate delivery telemetry from a
developer's machine to a central backend. It contains no collector, no
database and no dashboard, and none is publicly hosted.

> **Telemetry is opt-in.** The emitter's default is
> `OBSERVABILITY_MODE=disabled`, in the code and in `.env.example`. With it
> disabled the git and Claude Code hooks still run, but nothing is sent and
> nothing leaves the machine. To receive the data you run your own collector
> implementing the [`POST /events` contract](#the-central-observatory-what-a-collector-must-implement)
> and then set `OBSERVABILITY_MODE=local` or `OBSERVABILITY_MODE=remote`; see
> [Configuration](#configuration). What is sent once you opt in is listed
> under [Privacy & Data Collection](#privacy--data-collection).

```text
This repository
    -> Engineering Telemetry Client      (observability/, hooks, make targets)
        |
        |  git / AI-session / verification telemetry, HTTP, best-effort
        v
Central Engineering Delivery Observatory   (your collector, not included)
    +-> LiteLLM                 tokens and cost per work unit
    +-> Engineering Collector   POST /events, POST /ai-observations
    +-> PostgreSQL              events + work-unit projection
    +-> Engineering Dashboard   throughput, flow, quality, efficiency
```

The question the whole system answers is unchanged:

> **How efficiently are we developing and delivering software?**
> and: is observed AI-assisted development associated with better or worse outcomes?

It observes the *development process*. It does not observe the agent that
happens to live in this repository — Langfuse owns that plane, and nothing in
`src/agent_starter_demo/` is touched by any of this.

## What this repository does and does not contain

| Here (emitter) | A central Observatory collector (not included in this repository) |
|---|---|
| `observability/client/` — git snapshot, AI-session recorder, verification wrapper, HTTP sink, doctor, CLI | collector HTTP API |
| `observability/domain/` — the closed wire contract | PostgreSQL schema, work-unit projection, analytics views |
| `.claude/hooks/observability_hook.sh` + `.claude/settings.json` | dashboards |
| pre-commit `post-commit` / `post-checkout` hooks | correlation with LiteLLM usage |
| `.observability/` — ephemeral local state (git-ignored) | retention, auth, multi-repository aggregation |

Previous versions of this template shipped the right-hand column too. See
[Migration from the local stack](#migration-from-the-local-stack).

## Developer experience

```bash
make install
make setup-hooks        # pre-commit + post-commit + post-checkout + Claude Code hooks
# work normally
make observability-doctor   # is the emitter wired up? (no containers involved)
```

Nothing has to be started, and by default nothing is sent: with
`OBSERVABILITY_MODE=disabled` the hooks run and drop every event locally. Once
you opt in (see [Configuration](#configuration)), telemetry goes to
`OBSERVABILITY_ENDPOINT`; if the backend is down, the hooks still exit 0 and
the next snapshot retries.

## What is captured

### The Development Work Unit

The unit of measurement is one span of development work with a delivery outcome.
It is **derived from artifacts** — pull request → branch → issue → explicit
declaration — and this emitter derives from **branches**:

```python
work_unit_id = uuid5(NAMESPACE, f"{repository}:{branch}")
```

Every emitter computes the same key independently, so an AI session lands on the
same unit as the git evidence with no timestamp matching. The backend needs no
coordination step.

### Every branch counts

Work on `main`, `master` or `develop` is captured exactly like work on a feature
branch: commits, files changed, lines added and deleted, dirty working tree, AI
observations, verification activity and activity timestamps.

**The only difference is lifecycle.** A feature branch completes when its head
becomes an ancestor of trunk (`branch_merged`, `completion_source =
merge_detected`). Trunk never completes that way, so its work unit is a daily
window — `work_unit_source = trunk`, `activity_window = 2026-09-11` — that
closes because the day ended (`work_unit_completed`, `completion_source =
window_closed`). Merge ancestry is never used to close a trunk branch.

Trunk change size counts only commits made *directly* on trunk (`git log
--first-parent --no-merges --shortstat`), so merged work is not counted twice;
merges themselves are reported as `merge_commits_count`.

### Work in flight vs delivered work

A dirty working tree is activity, not a delivery. The snapshot reports it under
an explicit name so the two are never confused:

```json
"in_progress_activity": {
  "dirty_files_count": 3,
  "untracked_files_count": 1,
  "lines_added": 42,
  "lines_deleted": 7
}
```

Counts only — no file names, no paths, no diff. The branch-level
`files_changed_count` / `lines_added` / `lines_deleted` remain what git holds
between the merge base and the working tree.

### Active engineering time

The emitter does **not** compute time on task. It sends enough timestamps for
the backend to reconstruct activity windows:

- every event carries `occurred_at`;
- every snapshot carries a `trigger` (`commit`, `checkout`,
  `ai_session_start`, `ai_turn`, `ai_session_end`, `manual`);
- when a branch is *unchanged* but a hook fires, the emitter sends a small
  `activity_observed` heartbeat — at most one per branch per 5 minutes — whose
  `previous_activity_at … occurred_at` interval chains into windows;
- AI sessions bracket themselves with `ai_session_started` / `ai_session_ended`;
- verification brackets itself with `verification_started` and
  `verification_passed|failed` plus `duration_seconds`.

### Events

| Event | Emitted when | Notable fields |
|---|---|---|
| `branch_snapshot` | branch state changed (commit, checkout, session start/end, AI turn, manual) | `trigger`, `git_base_sha`, `git_head_sha`, `commits_count`, `new_commits`, `files_changed_count`, `lines_added`, `lines_deleted`, `first_commit_at`, `last_commit_at`, `in_progress_activity`, `is_trunk`, `activity_window`, `merge_commits_count`, `trunk_resolved`, `ai_instrumented`, `instrumentation` |
| `activity_observed` | branch unchanged, heartbeat interval elapsed | `trigger`, `previous_activity_at`, `git_head_sha`, `in_progress_activity` |
| `branch_merged` | a remembered feature branch became an ancestor of trunk | `completion_source = merge_detected`, `git_head_sha` |
| `work_unit_completed` | a trunk window rolled over, or `make work-end` | `completion_source`, change counts, `verification_attempts`, `verification_failures` |
| `work_unit_declared` / `work_unit_abandoned` | manual fallback | `work_unit_source = manual`, `task_id`, `issue_id`, `declared_ai_status`, `ai_tool`, `ai_model` |
| `verification_started` / `verification_passed` / `verification_failed` | `make work-verify` | `attempt`, `duration_seconds` |
| `ai_session_started` / `ai_session_ended` | Claude Code `SessionStart` / `SessionEnd` | `tool`, opaque `session_id`, `model` when the hook payload carries it |

"Commit observed" is not a separate event: it is a `branch_snapshot` with
`trigger = commit` and `new_commits ≥ 1`.

Every event carries the envelope: `event_id`, `schema_version` (currently
**4**), `telemetry_scope`, `occurred_at`, `organization`, `project`,
`repository`, `branch`, `work_unit_id`. Unset fields are sent as `null`, so the
backend sees one stable shape per family. The wire contract is
`observability/domain/events.py`; the vocabulary (`WorkUnitSource`,
`CompletionSource`, `AiObservationStatus`, `VerificationStatus`) is
`observability/domain/work_unit.py`.

### Project inference

With no further configuration, a clone whose origin is
`git@github.com:acme/checkout-api.git` reports:

```text
repository   = checkout-api
project      = checkout-api
organization = acme
```

The remote URL itself is parsed for those two segments and discarded; the host
and any embedded credentials never leave the machine. `OBSERVABILITY_PROJECT`
and `OBSERVABILITY_ORGANIZATION` override the inference when a project spans
several repositories.

## Automatic capture

| Hook | Fires | Sends |
|---|---|---|
| `.claude/hooks/observability_hook.sh session-start` | Claude Code `SessionStart` | `ai_session_started` + snapshot (`trigger = ai_session_start`) |
| `.claude/hooks/observability_hook.sh snapshot` | Claude Code `Stop` (every turn) | snapshot or heartbeat (`trigger = ai_turn`) |
| `.claude/hooks/observability_hook.sh session-end` | Claude Code `SessionEnd` | `ai_session_ended` + snapshot (`trigger = ai_session_end`) |
| pre-commit `post-commit` | after a commit exists | snapshot (`trigger = commit`) |
| pre-commit `post-checkout` | after a branch change | snapshot (`trigger = checkout`) |

Both are committed to the repository, so a developer who clones has the hooks
in place; they send nothing until `OBSERVABILITY_MODE` is `local` or `remote`.
`make setup-hooks` installs the git side (`pre-commit install` plus
`--hook-type post-commit --hook-type post-checkout`); the Claude Code side is
`.claude/settings.json`, already versioned.

**Non-blocking, by construction.** The Claude hook runs detached and silent and
always exits 0. The git hooks run *after* the commit and checkout — never on
`pre-commit` — and end in `|| true`. An unreachable backend, a broken venv, a
malformed hook payload: none of them can fail a commit, a checkout or a chat
turn. `tests/observability/test_emitter_only.py` pins these properties.

State is remembered in `.observability/` only on successful delivery, so an
outage costs a retry on the next hook rather than a lost snapshot.

## The manual fallback

Telemetry does not depend on any of these; they cover what git cannot infer.

```bash
make work-start TASK=ABC-123   # attach a task id to this branch's unit
make work-status               # what is being observed here
make work-verify               # run local checks, record attempt + duration
make work-end                  # close before a squash merge hides it
make work-abandon              # drop it (recorded, not erased)
make observability-snapshot    # send a snapshot now (FORCE=1 to resend)
```

`work-verify` wraps `make check` (or `VERIFY_COMMAND=...`), forwards its exit
code, and records `verification_started` → `verification_passed|failed` with
`duration_seconds` and the attempt number. It never records the command's
output. **Verification is local checks, not CI** — CI is a future source on the
backend side, and naming a local run "CI" would make the two indistinguishable.

## Configuration

Nothing is sent unless you opt in. The default is `disabled`:

```env
# disabled (default) | local | remote
OBSERVABILITY_MODE=disabled
# blank falls back to http://localhost:8095
OBSERVABILITY_ENDPOINT=
# blank: the origin remote's owner
OBSERVABILITY_ORGANIZATION=
# blank: the repository name
OBSERVABILITY_PROJECT=
OBSERVABILITY_TIMEOUT_SECONDS=2.0
# sent as a bearer token when set
OBSERVABILITY_API_KEY=
OBSERVABILITY_TRUNK_BRANCHES=main,master,develop
```

| `OBSERVABILITY_MODE` | What happens |
|---|---|
| `disabled` (default) | Every command and hook keeps working; nothing is sent. |
| `local` | Events go to `http://localhost:8095`, unless `OBSERVABILITY_ENDPOINT` is set. |
| `remote` | Events go to `OBSERVABILITY_ENDPOINT=<your collector>`. |

`local` and `remote` behave identically — only the destination differs. A real
environment variable beats `.env`, so `OBSERVABILITY_MODE=disabled make
work-verify` turns telemetry off for one command even after you have opted in.

This repository ships the emitter only. Enabling a mode sends events to an
endpoint; it does not give you a collector. To keep the data, run a service
that implements the contract in
[what a collector must implement](#the-central-observatory-what-a-collector-must-implement).

Hooks inherit no shell profile, so the client reads `OBSERVABILITY_*` from the
repository's `.env` itself (stdlib parsing, only its own keys).

### Local pilot endpoint

With `OBSERVABILITY_MODE=local`, the default destination
`http://localhost:8095` is where a collector listens when you run one on your
own machine. Nothing in this repository listens there. For a quick look at
what the emitter sends without any backend, a stub is enough:

```bash
uv run python - <<'PY'
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Echo(BaseHTTPRequestHandler):
    def do_GET(self):  # /health
        self.send_response(200); self.end_headers()
    def do_POST(self):  # /events, /ai-observations
        body = self.rfile.read(int(self.headers["content-length"]))
        print(self.path, json.dumps(json.loads(body), indent=2))
        self.send_response(202); self.end_headers()

HTTPServer(("127.0.0.1", 8095), Echo).serve_forever()
PY
```

Then `OBSERVABILITY_MODE=local make observability-snapshot FORCE=1` in another
terminal.

### Pointing at a central Observatory

```env
OBSERVABILITY_MODE=remote
OBSERVABILITY_ENDPOINT=https://observatory.example.com
OBSERVABILITY_API_KEY=...
```

One endpoint serves many repositories: `organization`, `project` and
`repository` are dimensions, not deployments.

## The central Observatory: what a collector must implement

No collector ships with this repository and none is publicly hosted. This is
the contract the emitter speaks, so you can build your own against it:

| Route | Body | Response |
|---|---|---|
| `GET /health` | — | `200` when ready (used by `observability-doctor`) |
| `POST /events` | one `DevelopmentEvent` (`observability/domain/events.py`) | `2xx` accepted; `4xx` rejected (the emitter logs and moves on) |
| `POST /ai-observations` | one `AiObservation` | same |

- Optional bearer auth: `Authorization: Bearer <OBSERVABILITY_API_KEY>`.
- Validate with the same models — `extra="forbid"` and the forbidden-key list
  — so a tampered or outdated emitter cannot widen the schema from the outside.
- Own the work-unit projection (fold events into one row per `work_unit_id`),
  the storage schema and the dashboards. An earlier in-tree version of this
  template carried such an implementation (collector, `schema.sql`,
  projection, Metabase provisioning); it is not part of this repository, and
  it predated `schema_version = 4` (typed attributes, `activity_observed`,
  `in_progress_activity`, `trigger`).
- Reconstruct active engineering time from `occurred_at`, `trigger`,
  `activity_observed.previous_activity_at`, and the session/verification
  brackets. Choose the idle threshold on the backend; the emitter sends a
  5-minute heartbeat grain.
- Correlate LiteLLM usage (`ai_usage`, reserved in `AiObservationType`) to
  work units by `repository` + `branch` → `work_unit_id`, or by `session_id`
  when the gateway sees it.
- Never add a developer identity. The emitter has no field for one, and the
  backend must not derive one from request metadata.

## Privacy & Data Collection

**Nothing is collected unless you opt in.** With the default
`OBSERVABILITY_MODE=disabled`, the hooks run and send nothing. When you set
`local` or `remote`, the emitter sends two record families, `DevelopmentEvent`
(`POST /events`) and `AiObservation` (`POST /ai-observations`), to the one
endpoint you configured and to nowhere else. There is no third-party
destination and no hosted collector behind this repository.

What those records may carry is the **Allowed** list below; the per-event
fields are in the [Events](#events) table and the complete, closed schema is
`observability/domain/events.py`. Everything under **Forbidden** has no field
to travel in.

### Allowed

```text
organization, project, repository, branch
commit SHAs, timestamps
counts: commits, merges, files changed, lines added / deleted
dirty files count, untracked files count
verification status, attempt, duration
AI tool name, opaque session id, provider and model when the tool reports them
task id, issue id (only when you declare one, e.g. make work-start TASK=ABC-123)
```

The schema also reserves `input_tokens`, `output_tokens` and `cost_usd` on
`AiObservation` for a gateway-side `ai_usage` observation. This emitter does
not populate them.

### Forbidden

```text
prompts, completions, transcripts
source code, diffs, file contents
file names, file paths
commit messages
developer name, email, username, employee id
API keys, secrets, tokens, environment variables
remote URLs
terminal output (stdout / stderr)
```

### How the boundary is enforced

- **The schema is closed.** `DevelopmentEvent.attributes` is a typed
  `DevelopmentAttributes` model and `AiObservation.attributes` a typed
  `AiAttributes` model, both `extra="forbid"`. There is no free-form
  `dict[str, Any]` anywhere on the wire; what is not declared cannot be sent.
- **Forbidden keys are refused by name** before they are refused as unknown —
  an exact list (`prompt`, `diff`, `path`, `email`, `commit_message`, `stdout`,
  `remote_url`, …) plus substring markers (`email`, `secret`, `password`,
  `api_key`, `bearer`, `credential`, `*_token` credential shapes) — applied
  recursively to every sub-model. `input_tokens` is legitimate usage data and
  survives that guard by design.
- **The tests walk the schema.** `tests/observability/test_domain_contract.py`
  enumerates every pydantic model reachable from the two families and asserts
  that no declared field name is forbidden, that no field is `Any` or a dict,
  and that every model forbids extras. Adding `commit_message: str` to any
  model fails the suite.
- **Git is read with `--shortstat`, not `--numstat`**; merge detection uses
  `merge-base --is-ancestor`, whose answer is an exit code; untracked files are
  counted and the names discarded. No git command in
  `observability/client/git.py` can write.
- **The repository name is derived, not the URL.** Owner and repository segments
  are parsed out; the host never leaves the machine.
- **AI instrumentation is detected from committed configuration only** —
  whether `.claude/settings.json` references the hook. Never a transcript, never
  the user's home directory.
- **No identity field exists** in either family. Not unused — absent. A shared
  backend therefore cannot become a leaderboard.

## Health semantics

With the default `OBSERVABILITY_MODE=disabled`, `make observability-doctor`
reports telemetry as disabled, as a warning rather than a failure, and skips
the endpoint probe. Once you opt in it reports three separate things:

```text
✅ client configured    telemetry enabled, endpoint chosen, dimensions inferred, branch and trunk detected
✅ hooks installed      git post-commit + post-checkout, Claude Code SessionStart/Stop/SessionEnd
⚠️  endpoint reachable  GET {endpoint}/health answered
```

A backend that is down is a **warning**: nothing on this machine is wrong and
the next snapshot retries. The command exits `1` only for a ❌ — hooks missing,
settings not wired — i.e. when *this* repository needs fixing. It never inspects
containers, because there are none to inspect.

## Migration from the local stack

Previous versions of this template included the whole Observatory locally:
collector (FastAPI) + PostgreSQL + Metabase, started with
`make observability-up`. The template now ships **emitter-only**; central
analytics lives in a separate collector, which is not included in this
repository.

If you ran the old stack, remove it:

```bash
docker compose -p engineering-delivery-observatory down -v   # containers + volume
docker rmi observatory-collector 2>/dev/null || true
```

Then, if you run a collector, set `OBSERVABILITY_MODE=remote` and point
`OBSERVABILITY_ENDPOINT` at it (or use `OBSERVABILITY_MODE=local` while you run
one on your own machine). `.env` keys that
no longer exist — `OBSERVABILITY_DB_*`, `OBSERVABILITY_COLLECTOR_PORT`,
`METABASE_*` — can be deleted; the client ignores them.

Removed Make targets: `observability-up`, `observability-down`,
`observability-logs`, `observability-reset`, `observability-provision`,
`observability-status`. Kept: `observability-doctor`, `observability-snapshot`,
`work-*`.

The wire format moved from `schema_version` 3 (free-form `attributes`) to 4
(typed `attributes`). A backend built from the old collector accepts v4 payloads
only after its models are updated to the typed shape.

## Troubleshooting

| Symptom | Meaning | Fix |
|---|---|---|
| doctor: `❌ git post-commit hook missing` | pre-commit stages not installed | `make setup-hooks` |
| doctor: `❌ Claude Code hooks missing` | `.claude/settings.json` lost the hook entries | restore from git |
| doctor: `⚠️ telemetry disabled (the default)` | you have not opted in; nothing is sent | expected; set `OBSERVABILITY_MODE=local` or `remote` if you run a collector |
| doctor: `⚠️ endpoint not configured` | running against the pilot default | set `OBSERVABILITY_ENDPOINT` |
| doctor: `⚠️ telemetry backend unavailable` | backend down or unreachable | nothing local to fix; snapshots retry |
| doctor: `⚠️ no integration branch found` | change size cannot be measured | set `OBSERVABILITY_TRUNK_BRANCHES` to the branch you merge into |
| snapshot: `· No change since the last snapshot.` | fingerprint unchanged, heartbeat not due | expected; `FORCE=1` to resend |
| organization is `unknown` | no origin remote | set `OBSERVABILITY_ORGANIZATION` |

## See also

- `docs/adr/0009-emitter-only-engineering-telemetry.md` — why the backend left this repository
- `docs/adr/0008-engineering-delivery-observatory.md` — work units derived from git; AI as a dimension
- `docs/adr/0007-ai-delivery-observatory-scope.md` — development process, not agent runtime
- `docs/langfuse-tracing.md` — the agent's runtime plane
