# Dependency upgrade plan: a supported LangGraph Studio runtime (B-07)

Status, 2026-11-30: **U1 is applied** to this repository's lock, and the
notebook tooling moved to the dev group. U2 to U4 are still plans. The
"What was tried" results come from a scratch copy; "U1 as applied" below is
what happened here.

## The problem

`make studio` runs `langgraph dev` as an ephemeral overlay (ADR-0010). Against
the locked `langgraph 1.0.9` the newest server that resolves is
`langgraph-api 0.13.8`, which reports itself end of life. A supported server
needs a newer LangGraph.

## What was tried

| Attempt | Command | Result |
|---|---|---|
| A. Upgrade only the LangGraph family | `uv lock --upgrade-package langgraph --upgrade-package langgraph-checkpoint --upgrade-package langgraph-prebuilt --upgrade-package langgraph-sdk` | `langgraph` moves to **1.0.10** only. `langchain 1.2.10` caps it below 1.1 |
| B. Upgrade `langchain` with it (**U1**) | the same, plus `--upgrade-package langchain` | resolves; see below |
| C. Upgrade everything | `uv lock --upgrade` | resolves, 122 packages move; the test suite fails at collection |

### U1 resolves and passes the gate

| Package | Locked | After U1 |
|---|---|---|
| langchain | 1.2.10 | 1.5.2 |
| langchain-core | 1.5.3 | 1.8.5 |
| langgraph | 1.0.9 | 1.2.24 |
| langgraph-checkpoint | 4.0.0 | 4.3.2 |
| langgraph-prebuilt | 1.0.8 | 1.1.3 |
| langgraph-sdk | 0.3.9 | 0.4.14 |
| langsmith | 0.7.7 | 0.16.3 |
| langchain-protocol | 0.0.18 | 0.0.22 |
| certifi | 2026.2.25 | 2026.11.20 |
| added | | httpx2, httpcore2, truststore |

Unchanged by U1: `langchain-anthropic 1.4.8` (the `<1.5` cap from ADR-0002
still resolves), `fastapi 0.133.1`, `starlette 0.52.1`, `langfuse 3.14.5`,
`mcp 1.27.1`, `langgraph-checkpoint-sqlite 3.0.3`.

Verified in the scratch copy:

- `make check`: ruff, bandit, mypy and **1575 passed, 4 skipped**. No source
  change was needed.
- `uv run --with "langgraph-cli[inmem]==0.4.44"` then resolves
  **`langgraph-api 0.19.1`** with `langgraph 1.2.24`, the current server line.

Not verified: a live `langgraph dev` session against 0.19.1 (graph load,
`/assistants/{id}/graph`, a run). ADR-0010 did that for 0.13.8 and it must be
repeated; the server's factory rules have changed between minor versions
before.

### C fails, and the reason is worth knowing

`langchain-community 0.4.2` emits at import:

> `langchain-community` is being sunset and is no longer actively maintained.

The suite turns a `DeprecationWarning` raised under this package into an error,
so every test module that imports the agent fails to collect (38 errors). The
only importer is `infrastructure/tools/wikipedia.py`. This is a real signal,
not noise to filter: the Wikipedia tool needs to stop depending on
`langchain-community` (backlog B-24).

C also moves `openai` 2 → 3, `langfuse` 3 → 5, `mcp` 1.27 → 1.30, `fastapi`
0.133 → 0.165 and `starlette` 0.52 → 1.10 in one step, which is exactly the
kind of change that cannot be attributed when something breaks.

## U1 as applied

Recorded on the template this repository was generated from, which compiled
three graph shapes ("blueprints") at the time. This repository installs one of
them, the tool loop, whose export has six nodes.

- `uv.lock`: exactly the table above. `pyproject.toml`: floors raised to
  `langchain>=1.5.2` and `langgraph>=1.2.24`. No source change.
- `make ci`: **1576 passed, 4 skipped**, coverage 96.76%.
- `make graph-export CHECK=1`: the three topologies are unchanged.
- `make studio`, live: `/info` reports `langgraph-api 0.19.1` on
  `langgraph 1.2.24`; the assistant is registered; `/assistants/{id}/graph`
  serves the same seven nodes as the export; a run reaches the provider (a
  placeholder key produced the expected authentication error). The server
  stopped on one interrupt and released its port.
- All three blueprints generate a project whose `make ci` passes on this lock.
- One visible change: the new server ignores threads the old one stored in
  `.langgraph_api/` and says so at startup.
- One cost: `langchain-core` 1.8 loads more at import. A default agent now
  imports about 2 100 modules against 1 800, and peaks near 110 MB against
  99 MB. See `footprint.md`.

## The plan

Four changes, in order. Each is one commit that touches `pyproject.toml` and
`uv.lock` and, where stated, the minimum code. Run `make check` after each.

### U1. LangChain and LangGraph (lock only)

```bash
uv lock --upgrade-package langchain --upgrade-package langgraph \
  --upgrade-package langgraph-checkpoint --upgrade-package langgraph-prebuilt \
  --upgrade-package langgraph-sdk
make check
make studio-doctor && make studio      # then load the graph and run once
make graph-export CHECK=1              # topology must not have drifted
```

Also raise the declared floors (`langgraph>=1.2`, `langchain>=1.5`) so a
derived project cannot resolve back into the unsupported range, and widen the
SQLite pin if `langgraph-checkpoint-sqlite` has a release for checkpoint 4.3.

Exit: `make check` green; a Studio run completes on `langgraph-api` 0.19.x;
ADR-0010's "accepted limitation" paragraph is removed.

Risk: low. The gate already passes. The residual risk is behavioural change
in LangGraph 1.1 and 1.2 that no test here exercises: durability modes,
streaming event shapes read by the inspector's recorder, and `ToolNode`
internals. The recorder's tests (`tests/test_inspector_recorder.py`) passed.

### U2. Langfuse 3 → 5 with the adapter (B-08)

Not lock-only: `infrastructure/observability.py` tries a v2 import path first
and passes constructor arguments v3 already rejects. Rewrite it for the v5
handler, keep the lazy import added in this change, and pass session and user
through metadata. This is change O1 in `implementation-plan.md`.

Exit: a trace appears with Langfuse on; `tests/test_default_footprint.py`
still shows the SDK absent with Langfuse off.

### U3. FastAPI and Starlette, then lock the Studio CLI

`fastapi` 0.133 → 0.165 brings `starlette` 1.x. Once the production HTTP stack
is on Starlette 1.x, the reason ADR-0010 gave for the overlay is gone, and
`langgraph-cli[inmem]` can become a locked `studio` dependency group. Studio is
then reproducible from `uv.lock`.

Exit: `tests/test_api.py` and `tests/test_api_service_contract.py` unchanged
and green; `make studio` runs from the lock; ADR-0010 is amended.

Risk: medium. Starlette 1.0 removed deprecated APIs. The app uses
`run_in_threadpool`, `TestClient`, form parsing and streaming responses, all
of which exist in 1.x, but this is the one step that changes the deployed
server.

### U4. Retire `langchain-community` (B-24), then upgrade the rest

Replace the two imports in `wikipedia.py` with a direct call to the
`wikipedia` package (already a declared dependency) behind the same
`ToolResultEnvelope`. That removes `langchain-community`, and with it
`sqlalchemy`, `numpy` and `aiohttp` from the default install: about 45 MB.
Then `uv lock --upgrade` for what remains (`openai` 3, `mcp` 1.30, provider
packages), reviewing `langchain-anthropic` against ADR-0002 separately.

Exit: `make check` green on a fully upgraded lock; `make footprint` shows the
install shrink.

## What not to do

- **Do not upgrade everything at once.** Attempt C shows why.
- **Do not lock `langgraph-cli` before U3.** It forces Starlette 1.x onto
  FastAPI through the back door.
- **Do not silence the `langchain-community` warning.** The filter that
  catches it is there on purpose.

## Derived projects

A derived project inherits none of this automatically: `pyproject.toml` and
`uv.lock` are not governance paths, so the optional governance sync
(`make template-sync`, `docs/template-sync.md`) does not touch them. Each step
needs a migration note with the exact `uv lock --upgrade-package` command, so
a project can take U1 without taking U3.
