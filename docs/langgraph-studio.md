# LangGraph Studio

Run the agent graph under the LangGraph Agent Server and inspect it in Studio:
step through nodes, view state, and re-run from a checkpoint.

## Quick start

```bash
cp .env.example .env        # once; set MODEL_PROVIDER and its key
make studio-doctor          # checks everything below; fix what it flags
make studio                 # Agent Server on http://127.0.0.1:2024
```

Then open
`https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024`.

- `make run-dev` is an alias for `make studio`.
- Stop the server with **Ctrl+C**, once. A `kill -9` orphans the worker and
  leaves the port bound (see troubleshooting).

Nothing needs installing beyond `uv`. `make studio` runs the CLI as a pinned,
ephemeral overlay (`uv run --with "langgraph-cli[inmem]==0.4.44"`), so
`uv.lock` and your production dependencies are untouched. ADR-0010 explains
why.

## What runs

| | |
|---|---|
| Graph | `src/agent_starter_demo/infrastructure/graph/studio.py:make_graph`, named in `langgraph.json` |
| Built from | the same `AgentConfig` (`.env`), tool loader and `build_graph` as the API and the CLI |
| Persistence | the server's own, under `.langgraph_api/` (gitignored); `CHECKPOINTER` is ignored here |
| Binding | `127.0.0.1` only; no tunnel; no browser auto-open |
| Tracing | `LANGSMITH_TRACING=false` unless you set it, so no run data leaves the machine. A value in `.env` wins over this default (the server applies `.env` over the shell); the doctor reads both |

Settings, all overridable on the command line:

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_HOST` | `127.0.0.1` | bind address |
| `STUDIO_PORT` | `2024` | port |
| `STUDIO_FLAGS` | — | extra `langgraph dev` flags, e.g. `--tunnel`, `--allow-blocking`, `--no-reload` |
| `LANGGRAPH_CLI_SPEC` | `langgraph-cli[inmem]==0.4.44` | the CLI version to run |

## Differences from the API and CLI

- **No Langfuse traces.** Langfuse callbacks are attached by `AgentService`,
  and the Agent Server calls the graph directly. Use `make run-question` or the
  API for a traced run. The doctor warns about this when Langfuse is enabled.
- **No inspector recording**, for the same reason. Use `INSPECTOR_ENABLED=true`
  with the CLI or API, then `make inspector`.
- **Policy and `tool_choice`.** If your `agent.py` passes a `policy=` or
  `tool_choice=`, pass the same ones in `build_studio_graph`, or Studio runs a
  less-guarded graph than production does.
- **Input shape.** Studio sends the graph's raw state. The `messages` field is
  enough; `iteration`, `max_iterations` and the counters default safely.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `langgraph: command not found` | running `langgraph dev` directly without the CLI | use `make studio` |
| `GraphLoadError ... must take 0, 1, or 2 arguments` | `langgraph.json` points at `build_graph` | point it at `studio.py:make_graph` (the doctor checks this) |
| `Port 2024 is already in use, using port NNNNN instead` | a previous server's worker still holds the port. After a failed graph load the reloader stays up, and `kill -9` orphans the worker | `lsof -nP -iTCP:2024 -sTCP:LISTEN`, then `kill <pid>`; or `STUDIO_PORT=2025 make studio` |
| Studio page loads but cannot reach the server | **Safari** blocks `https://` → `http://localhost`; Chrome may show a local-network-access prompt | use Chrome or Firefox and allow local network access; for Safari, `STUDIO_FLAGS=--tunnel make studio` (exposes the server publicly: don't use it with real data) |
| Studio asks you to sign in | the Studio UI is LangSmith-hosted | sign in, or use the fully local `make inspector` |
| Runs fail with `401` / `AuthenticationError` | the provider key is missing or wrong | set it in `.env`; the doctor reports *present* or *missing*, never the value |
| `Slow graph load ... took 300ms` on the first request | the one-time build (provider client, prompts, MCP) | expected once; later requests use the cached graph |
| `BlockingError` from blockbuster | a node or tool does blocking I/O on the event loop | report it. As a stopgap, `STUDIO_FLAGS=--allow-blocking` |
| `Ignoring local data from an older format` at startup | `.langgraph_api/` holds threads written by the previous server line (0.13) | harmless; delete `.langgraph_api/` to silence it. Old Studio threads are not migrated |

## Graph diagrams without Studio

`make graph-export` writes `docs/architecture/agent-graphs.md` from the compiled
graph. It works offline, with no credentials, and is drift-tested.
