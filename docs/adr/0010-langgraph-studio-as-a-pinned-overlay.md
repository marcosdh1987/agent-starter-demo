# ADR-0010: Serve Studio from a dedicated entrypoint and a pinned CLI overlay

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** `docs/langgraph-studio.md`; `docs/architecture/baseline.md` §3;
  ADR-0004 (the keyword parameters that broke the old target)

## Context

`make run-dev` (`langgraph dev`) had stopped working. Reproduced on
2026-11-30, three independent causes:

1. **The CLI was not installed.** `langgraph-cli` was never a dependency, so
   the target died with `/bin/sh: langgraph: command not found` (exit 127).
2. **The graph target was rejected.** `langgraph.json` named
   `infrastructure/graph/builder.py:build_graph`. Since ADR-0004 it takes six
   parameters, and `langgraph-api` classifies a factory by arity: 0, 1
   (`config` or `ServerRuntime`) or 2. Startup failed with
   `GraphLoadError: Graph factory ... must take 0, 1, or 2 arguments. Got 6`.
   With fewer parameters it would have passed its `RunnableConfig` where
   `build_graph` expects an `AgentConfig`.
3. **The contract test checked existence, not loadability.**
   `tests/test_langgraph_contract.py` asserted that the attribute existed, so
   the suite stayed green while the server could not load the graph.

Two constraints shaped the fix. `langgraph-api` (resolved: 0.13.8) requires
`starlette>=1.3.1`, but the lock carries `starlette 0.52.1` through FastAPI.
Locking the CLI as a dependency group would bump the production HTTP stack for
a developer tool. The server also calls the factory **on every request, on its
event loop**: it logs anything over 100 ms, and its `blockbuster` guard rejects
blocking I/O such as provider-client construction or a Langfuse prompt fetch.

## Decision

1. **A dedicated entrypoint.** `langgraph.json` names
   `infrastructure/graph/studio.py:make_graph`. That is an async, zero-argument
   factory: it builds the graph once in a worker thread and returns the cached
   compiled object from then on. It reuses `AgentConfig`, the shared tool
   loader and `build_graph`, and it compiles **without a checkpointer**, because
   the server owns persistence.
2. **One tool loader for every process.** The FastAPI app and the CLI each had
   a private copy of "load MCP, then peer tools". It now lives in
   `infrastructure/tools/dynamic.py`, and the API, the CLI and Studio share it.
3. **The CLI runs as a pinned, ephemeral overlay.** `make studio` runs
   `uv run --with "langgraph-cli[inmem]==0.4.44" langgraph dev`, so `uv.lock` is
   untouched and `make check`'s `uv sync --locked --exact` stays valid.
   `LANGGRAPH_CLI_SPEC` overrides the pin.
4. **Safe defaults.** The server binds `127.0.0.1:2024`, opens no tunnel and
   no browser, and defaults `LANGSMITH_TRACING=false`.
5. **The failure modes are checked, not documented.** `make studio-doctor`
   checks the manifest, the factory's arity, credentials (presence only), the
   graph build, a busy port and the tracing caveats. `make studio` runs its
   quick subset first. The contract test now asserts loadability by the
   server's rules.

## Consequences

- `make studio` works on a fresh clone with nothing installed beyond `uv`.
  Verified against `langgraph-api` 0.13.8: the graph loads, `/assistants/{id}/graph`
  serves the same topology as `make graph-export`, and runs execute.
- **Limitation, since lifted (2026-11-30).** The overlay first resolved
  `langgraph-api 0.13.8`, which reports itself end of life, because nothing
  newer resolved against `langgraph 1.0.9`. Backlog B-07 raised the lock to
  `langgraph 1.2.24`; the same overlay now resolves `langgraph-api 0.19.1`.
  Re-verified on that server: health, the assistant, the served topology and
  a run reaching the provider. Threads stored by the old server under
  `.langgraph_api/` are ignored by the new one.
- **Studio runs are not traced in Langfuse.** Callbacks are attached by
  `AgentService`, which the Agent Server bypasses. The doctor says so whenever
  Langfuse is enabled. T3 (`docs/architecture/roadmap.md`) moves tracing to a
  level both paths share.
- The Studio UI itself is LangSmith-hosted (`smith.langchain.com/studio`) and
  needs a browser sign-in, so it is not an offline tool. `make inspector`
  (ADR-0011) is the offline alternative.
- A derived agent that wires a `policy` or `tool_choice` in `agent.py` must
  also wire it in `build_studio_graph`, or Studio runs a less-guarded graph
  than production. The module docstring says so.

## Alternatives considered

- **A `studio` dependency group in `uv.lock`.** Reproducible, but it forces
  starlette 0.52 → 1.x for FastAPI too. Rejected until the LangGraph and
  FastAPI stacks are upgraded together.
- **Shrinking `build_graph` to two parameters.** It would break the composition
  root's keyword contract across all three blueprints (ADR-0004,
  `blueprints/README.md`) for one consumer's benefit.
- **A synchronous zero-arg factory.** The server calls it on its event loop for
  every request, so building there trips `blockbuster` and the slow-load
  warning. Building at import time instead couples import to the network.
- **`--tunnel` by default** for Safari. It exposes the local server publicly.
  It stays opt-in through `STUDIO_FLAGS=--tunnel`.
