# ml-langchain-agent

A reusable **LangChain/LangGraph agent template** designed for rapid development of new AI agents.

## Start here

Pick the path that matches why you are reading:

| I want to… | Go to |
|---|---|
| **Start a new agent project** | [`docs/project-init.md`](docs/project-init.md) — `make init NAME=x TYPE=y` |
| **Give the agent my own tools** | [`docs/adding-tools.md`](docs/adding-tools.md) — clone to working agent in six steps |
| **Know how much of this I need** | [`docs/usage-levels.md`](docs/usage-levels.md) — simple, specialized, autonomous |
| **Measure how the work goes** | [`docs/engineering-delivery-observatory.md`](docs/engineering-delivery-observatory.md) — `make observability-doctor` |
| **Understand the base before building on it** | [`docs/building-your-agent.md`](docs/building-your-agent.md) |
| **Study for the Claude Certified Architect exam** | [`docs/certification-map.md`](docs/certification-map.md) |

```bash
# 1. Create your repo from this template on GitHub, then clone it.
git clone git@github.com:<you>/my-agent.git && cd my-agent

# 2. One command: renames the package, installs, wires the hooks, verifies.
make init NAME=my_agent TYPE=tool_loop

# 3. Choose a model, then ask it something.
cp .env.example .env            # set MODEL_PROVIDER and its key
make run-question

# 4. Delivery telemetry is already wired; confirm it (no local stack needed).
make observability-doctor
```

That is a working agent. To make it *yours*, write a tool and list it in one
function: [`docs/adding-tools.md`](docs/adding-tools.md) walks through it with
code that was run as written.

`TYPE` is `reflection` (default), `tool_loop`, or `minimal` — see
[`blueprints/README.md`](blueprints/README.md). Init renames the package, installs
the chosen graph, and removes the blueprints and the exam study material. You end
up with one package and one agent.

A new project starts small. The run inspector, runtime skills and browser
automation are left out unless you ask:
`make init NAME=my_agent TYPE=tool_loop WITH=inspector` (or `WITH=skills`,
`WITH=browser`, or several, comma-separated). See
[`docs/project-init.md`](docs/project-init.md#optional-features-with).

`make init` also installs the git and Claude Code hooks, so the
[Engineering Delivery Observatory](docs/engineering-delivery-observatory.md)
emitter is capturing from the first branch — no command to remember later. This
repository only *sends* telemetry; the collector and dashboard live in the
central `ai-gateway`. Set `OBSERVABILITY_ENDPOINT` in `.env` to point at it;
`OBSERVABILITY_TRUNK_BRANCHES` must name the branch you merge into.

## What is this?

This template provides a production-ready starting point with:

- **LangGraph graph** whose loop terminates on the provider's `stop_reason`
  rather than on an iteration counter, with a terminal `escalate` branch so a
  truncated or refused turn is never returned as an answer
- **Langfuse prompt management** with automatic local fallback
- **One place to list your tools** — `build_local_tools(config)` feeds the CLI, the API,
  Studio and `Agent()` alike. It ships with a Wikipedia tool as the example to replace
  ([docs/adding-tools.md](docs/adding-tools.md))
- **MCP servers and peer agents as tools**, by configuration alone
- **FastAPI server** with a `/chat` endpoint and a Twilio SMS webhook
- **Agent service contract** — `GET /health`, `GET /capabilities`, `POST /invoke`, so the
  agent is addressable by another program and not only by a person
  ([docs/agent-network.md](docs/agent-network.md))
- **OpenAI-compatible API routes** (`/v1/models`, `/v1/chat/completions`) for Open WebUI
- **OpenAI-compatible embeddings route** (`/v1/embeddings`)
- **Provider-agnostic chat and embeddings factories** for Anthropic, OpenAI, Ollama, LM Studio, AWS Bedrock, and Google Gemini
- **Conversation persistence** — `thread_id`, resume, and `fork()` via a LangGraph checkpointer
  (in memory by default, SQLite with `CHECKPOINTER=sqlite`). A call without a `thread_id`
  is isolated from every other call
- **A local, offline run inspector** and **opt-in runtime skills**
  ([docs/agent-inspector.md](docs/agent-inspector.md), [docs/runtime-skills.md](docs/runtime-skills.md))
- **An opt-in capability library** — preconditions, escalation, provenance, confidence routing,
  structured extraction with validation and retry, subagent orchestration, batch processing,
  multi-pass review. None of it is loaded unless you import it.
- **CLI** for local testing and interactive sessions
- **Pip-installable package** - use it as a dependency in other projects
- **Docker** support, with a healthcheck and a Compose file for a network of agents

## Project Structure

The package follows clean architecture layering.

```
src/langchain_agent/          # The package. `make init` renames this.
    config.py                 # Pydantic Settings — shared kernel, any layer may import
    agent.py                  # Composition root: binds ports to concrete adapters

    domain/                   # stdlib + pydantic only. No config, no framework.
        orchestration/        #   Loop policy (stop_reason), agents, failure propagation
        tools/                #   Error taxonomy, descriptions, tool_choice
        policy/               #   Preconditions, escalation, disambiguation
        evidence/             #   Provenance, confidence routing, coverage
        context/              #   Case facts, trimming, finding order
        extraction/           #   Schemas and semantic validation
        batch/ review/        #   custom_id correlation; multi-pass review plans
        model_catalog.py      #   Model aliases and per-model capability flags
        reflection.py         #   Should the agent answer, or try again?
        prompts/ workflows/   #   Prompt content; deterministic auditable flows

    application/              # Use cases. Depends on domain, config, and Protocols.
        ports.py              #   Ten Protocols — the whole contract surface
        agent_service.py      #   The agent use case (history, resume, fork)
        *_service.py          #   Extraction, coordinator, review, batch, HITL

    infrastructure/           # Adapters. Anything touching a framework or the network.
        graph/                #   Builder, nodes, checkpointing, hooks, subagents
        model/                #   Provider factories, structured output
        tools/ persistence/   #   Wikipedia, MCP, scoping; scratchpad, review queue
        batch/                #   Anthropic Message Batches
        conversation.py       #   ConversationStore over a checkpointer
        observability.py      #   Langfuse tracing, degrading to a no-op

    interface/                # Transport only. FastAPI and the CLI.
    skills_sync/              # Harness tooling. Not product code; not in the wheel.

blueprints/                   # Agent shapes for `make init TYPE=`. Deleted at init.
examples/                     # Runnable, linted, tested. Start from minimal_agent.py.
learning/                     # Exam study material. Outside src/; deleted at init.
```

The dividing line is simple, and it is the one to apply to your own code: **if it
imports the framework, it is infrastructure.** `tests/test_architecture_boundaries.py`
enforces it by walking the AST — it is not advisory.

The rules are written in `.github/domain-boundaries.md` and enforced by
`tests/test_architecture_boundaries.py` plus ruff — they are not advisory.

## Graph Topology

The default (`TYPE=reflection`) shape is `begin_run → llm_call`, then a router
reading the provider's stop reason (normalised by `domain/orchestration/loop.py`):

- `tool_use` goes to `tools` and back to `llm_call`;
- `end_turn` goes to `reflect`, which ends or sends the answer back for revision;
- `pause_turn` resumes `llm_call`;
- `max_tokens`, `refusal` or a tripped safety valve go to `escalate`.

The diagrams of all three shapes are **generated from the compiled graphs** in
[`docs/architecture/agent-graphs.md`](docs/architecture/agent-graphs.md)
(`make graph-export`). A test fails when they drift, so they are never
hand-drawn here.

`escalate` is terminal on purpose: a response cut off at `max_tokens` or declined
by the model is not an answer to improve, and the state records `escalated: True`
so a caller cannot present it as complete. See
[`docs/adr/0003-stop-reason-driven-agent-loop.md`](docs/adr/0003-stop-reason-driven-agent-loop.md).

The other two shapes drop parts of this: `tool_loop` has no critic, `minimal` has
neither critic nor tools. All three keep `escalate`.

## Quick Start

### 1. Setup Development Environment

```bash
make install
source .venv/bin/activate
```

### 2. Configure Environment

```bash
cp .env.example .env
# Edit .env and choose MODEL_PROVIDER / MODEL_NAME as needed
```

### 3. Use the Agent Programmatically

```python
from langchain_agent import Agent

agent = Agent()
answer = agent.run("What is the Eiffel Tower?")
print(answer)
```

### 4. Run the CLI

```bash
# Single question
make run-question

# Or directly (the package installs a console script):
langchain-agent --question "Who built the Eiffel Tower?"

# Interactive mode
make run-interactive
```

### 5. Run the API Server

```bash
make run-api
# API docs: http://localhost:8008/docs
```

### 6. Call the API

```bash
curl -X POST http://localhost:8008/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "What is the capital of France?"}'
```

### 7. Call it as a service

`/chat` takes a sentence. A calling program instead asks what the agent offers
and invokes one named capability:

```bash
curl -s http://localhost:8008/capabilities | jq

curl -s -X POST http://localhost:8008/invoke \
  -H "Content-Type: application/json" \
  -d '{"capability": "answer_question",
       "arguments": {"question": "What is the capital of France?"}}' | jq
```

The same contract is reachable from the CLI (`langchain-agent --list-capabilities`,
`--capability NAME --arguments JSON`) and as a package (`agent.manifest()`,
`agent.invoke(...)`) — one implementation, three transports.

To run several agents that call each other, see
[docs/agent-network.md](docs/agent-network.md):

```bash
make dc-agents-up
```

## Langfuse Integration (optional)

Set the Langfuse keys in your `.env` file to load prompts from Langfuse.
If the keys are missing or the fetch fails, the agent silently falls back
to the local prompt templates in `src/langchain_agent/domain/prompts/defaults.py`.

Langfuse is disabled by default via feature flags, so new projects do not
produce confusing connection/prompt logs until explicitly enabled.

```
LANFUSE_ENABLED=false
LANGFUSE_PROMPT_ENABLE=false
LANGFUSE_SECRET_KEY=sk-...
LANGFUSE_PUBLIC_KEY=pk-...
LANGFUSE_HOST=https://cloud.langfuse.com
```

Expected Langfuse prompt names:
- `agent-system` - main system prompt
- `agent-reflection` - critique/reflection prompt

For end-to-end Langfuse tracing setup and verification, see:

- `docs/langfuse-tracing.md`

Quick trace smoke test:

```bash
make trace-smoke
```

Custom question:

```bash
make trace-smoke TRACE_SMOKE_QUESTION="What is retrieval-augmented generation?"
```

## Extending the Template

### Architecture patterns

This template is intentionally multipurpose and supports two patterns:

- LLM graph for open-ended questions and conversational reasoning.
- Deterministic workflows for structured data, compliance, and auditability.

Read the boundary guide before extending:

- `docs/domain-patterns.md`
- `docs/api-patterns.md`

Learning path and references:

- `docs/implementation-guide.md`
- `docs/langchain-chain-tutorial.md`
- `docs/course-references.md`
- https://docs.langchain.com/

### Add a new tool

1. Create `src/langchain_agent/infrastructure/tools/my_tool.py` — tools reach the
   network, so they are infrastructure. Return a `ToolResultEnvelope`.
2. If it needs a setting, add a field to `AgentConfig` in `config.py`.
3. Return it from `build_local_tools(config)` in
   `src/langchain_agent/infrastructure/tools/providers.py`. Every entry point
   (CLI, API, Studio, `Agent()`) binds what that function returns.

Pass `Agent(tools=[...])` instead when one entry point needs a different
toolset; explicit tools always win.

The full walkthrough, with a tool, its test and the commands to run it, is
[`docs/adding-tools.md`](docs/adding-tools.md).

### Customise the prompts

Edit `src/langchain_agent/domain/prompts/defaults.py`, or create prompts in
Langfuse using the names above. Prompt *content* is domain; prompt *loading*
(`infrastructure/prompts/loader.py`) is infrastructure.

### Swap the LLM provider

Set `MODEL_PROVIDER` and `MODEL_NAME` in `.env`. Supported providers:

- `openai`
- `anthropic`
- `ollama`
- `lmstudio`
- `bedrock`
- `google`

Examples:

```bash
MODEL_PROVIDER=openai
MODEL_NAME=gpt-4o-mini

MODEL_PROVIDER=ollama
MODEL_NAME=llama3.1
OLLAMA_BASE_URL=http://192.168.0.15:11434

MODEL_PROVIDER=bedrock
MODEL_NAME=claude-3-5-sonnet
AWS_REGION=us-east-1

MODEL_PROVIDER=google
MODEL_NAME=gemini-2.5-flash
GOOGLE_API_KEY=...

MODEL_PROVIDER=lmstudio
MODEL_NAME=qwen/qwen3.6-35b-a3b
LMSTUDIO_BASE_URL=http://192.168.0.223:1234/v1
```

Legacy `OPENAI_MODEL` / `OPENAI_API_KEY` settings still work.

#### LM Studio

LM Studio serves an OpenAI-compatible API, so it reuses `langchain-openai` with a
different `base_url` — no extra dependency. Two things differ from the other
providers, both deliberate:

- **`MODEL_NAME` is required.** The served ids belong to whoever runs the server,
  so the template ships no default. Run `make lmstudio-doctor` to list them; an
  unset `MODEL_NAME` fails when the config is parsed, not on the first call.
- **`ToolChoice.forced(name)` is refused.** LM Studio accepts only the bare
  `auto` / `required` / `none` strings and answers the named-function object with
  HTTP 400, so forcing a *specific* tool has no wire form there.
  `ToolChoice.any_tool()` — the mode that guarantees a tool call — works.

A bare `LMSTUDIO_BASE_URL=http://host:1234` gains the `/v1` suffix automatically.

Raise `MAX_TOKENS` well above the hosted-provider default — a reasoning model
spends hundreds to thousands of tokens thinking before it emits anything, and a
turn that runs out is returned truncated and flagged `escalated`:

```bash
MAX_TOKENS=8000
```

The reflection loop needs no special setting. A reasoning model frequently
answers the critic with **empty** content (measured with `qwen/qwen3.6-35b-a3b`:
`finish_reason: stop`, one completion token, no text); `parse_verdict` reads that
as `ReflectionVerdict.EMPTY` and ends the loop, because another turn cannot act
on silence. See `docs/local-model-runtime-config.md`.

### Use embeddings

Set `EMBEDDING_PROVIDER` and `EMBEDDING_MODEL` in `.env`, then call:

```bash
curl -X POST http://localhost:8008/v1/embeddings \
    -H "Content-Type: application/json" \
    -d '{"input": "hello world", "model": "text-embedding-3-small"}'
```

### Load MCP tools asynchronously at startup

MCP tools need no code: the adapter is already installed, and three settings
connect a server. They are loaded at startup and added to the agent's own
tools.

#### Step 1 - Configure startup env vars

```bash
MCP_TOOLS_ENABLED=true
MCP_FAIL_FAST=false
MCP_SERVER_CONFIG_JSON='{"my-server":{"url":"http://localhost:8931/sse","transport":"sse"}}'
```

For stdio transport, provide command-based config in the same JSON mapping:
`{"my-server":{"command":"python","args":["server.py"],"transport":"stdio"}}`.
Use `MCP_TOOL_ALLOWLIST=name1,name2` to keep the toolset small.

#### Step 2 - Understand the runtime flow

- `infrastructure/tools/mcp.py` builds MCP tools asynchronously.
- `interface/api/app.py` preloads them during FastAPI lifespan startup and
  injects them explicitly with `Agent(config=..., tools=...)`.
- `infrastructure/graph/nodes.py` resolves tools at runtime, falling back to
  `build_local_tools(config)` only when nothing was injected. MCP tools are
  coroutines; the tool node runs them through
  `infrastructure/tools/sync_bridge.py`.
- `infrastructure/tools/dynamic.py` is the one loader the API, the CLI and the
  Studio entrypoint (`infrastructure/graph/studio.py`) share, so all three bind
  the same toolset from the same `.env`.

This avoids `asyncio.run(...)` at import time and works cleanly with async
application startup.

#### Summary of files touched (MCP pattern)

| File | What to do |
|------|-----------|
| `infrastructure/tools/mcp.py` | Async MCP loader |
| `infrastructure/tools/providers.py` | `build_local_tools` (your own tools) + the one process registry |
| `application/tool_registry.py` | Resolution rule: explicit > override > default |
| `interface/api/app.py` | Async startup preload in lifespan |
| `interface/cli/main.py` | Sync bootstrap helper for the CLI |

## Twilio SMS Integration

Set your Twilio phone number's **Messaging Webhook** to:

```
https://<your-domain>/twilio/sms
```

The endpoint accepts the Twilio form-encoded POST and replies with TwiML.

## Running Tests

```bash
make test
```

## Code Quality

```bash
make check       # read-only gate: ruff + bandit + mypy + pytest (what CI runs)
make ci          # check + harness drift gate
make format      # auto-format (mutates)
make fix         # auto-fix linting issues (mutates)
make lint        # ruff + bandit only
make typecheck   # mypy only
```

`make check` never writes to the working tree, which is what makes it safe to run
mid-refactor and correct to run in CI. `make format` / `make fix` do write, so
they belong in your local loop, not in the pipeline.

## Docker

```bash
make build-api
make run-api-docker
```

## Docker Compose (API + Open WebUI)

This repository includes a `docker-compose.yml` that runs:

- `api` on `http://localhost:8008`
- `open-webui` on `http://localhost:3001`

Open WebUI is preconfigured to call the internal API URL:

`http://api:8008/v1`

Start the full stack:

```bash
make dc-up
```

Stop it:

```bash
make dc-down
```

Rebuild API after dependency/code changes:

```bash
make dc-rebuild
```

Follow API logs:

```bash
make dc-logs
```

Reset everything (including volumes):

```bash
make dc-reset
```

For details and troubleshooting, see `docs/open-webui-docker.md`.

## Environment Variables

The ones most projects set. `.env.example` lists every setting with its
default, and `config.py` documents each one.

| Variable | Default | Description |
|----------|---------|-------------|
| `MODEL_PROVIDER` | `openai` | `anthropic`, `openai`, `ollama`, `lmstudio`, `bedrock` or `google` |
| `MODEL_NAME` | _(provider default)_ | Model id or alias for the active provider |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` | _(none)_ | Only the active provider's key is needed; local providers need none |
| `OLLAMA_BASE_URL` / `LMSTUDIO_BASE_URL` | local defaults | Where a local model server listens |
| `TEMPERATURE`, `MAX_TOKENS` | `0.7`, provider default | Sampling and output budget |
| `MAX_ITERATIONS` | `3` | Reflection loop cap (`TYPE=reflection`) |
| `MAX_TOOL_CALLS`, `MAX_WALL_CLOCK_SECONDS` | see `.env.example` | Safety valve: a run past either escalates |
| `CHECKPOINTER` | `memory` | Conversation memory: `none`, `memory` or `sqlite` (`uv sync --extra sqlite`) |
| `CHECKPOINTER_PATH` | `checkpoints.sqlite` | Database file for `CHECKPOINTER=sqlite` |
| `AGENT_NAME`, `AGENT_SLUG`, `AGENT_DESCRIPTION` | `LangChain Agent`, `langchain-agent`, … | How the agent names itself to people and to other programs |
| `MCP_TOOLS_ENABLED`, `MCP_SERVER_CONFIG_JSON`, `MCP_TOOL_ALLOWLIST` | off | Tools from MCP servers |
| `PEER_AGENTS_JSON` | _(empty)_ | Other agents to call as tools |
| `INSPECTOR_ENABLED` | `false` | Record runs for `make inspector` |
| `LANFUSE_ENABLED` | `false` | Master switch for Langfuse tracing (legacy-compatible spelling) |
| `LANGFUSE_PROMPT_ENABLE` | `false` | Load prompts from Langfuse |
| `LANGFUSE_SECRET_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_HOST` | _(optional)_ | Langfuse credentials and host |
| `API_HOST`, `API_PORT` | `0.0.0.0`, `8008` | API bind address |

## Available Commands

| Command | Description |
|---------|-------------|
| `make install` | Setup environment and install dependencies |
| `make format` | Auto-format code (ruff) |
| `make lint` | Quality analysis (ruff + bandit) |
| `make fix` | Auto-fix linting issues |
| `make typecheck` | Static type checking (mypy) |
| `make test` | Run tests with coverage |
| `make check` | Read-only quality gate (ruff + bandit + mypy + pytest) |
| `make ci` | `check` + harness drift gate |
| `make run-api` | Start FastAPI server |
| `make studio` | Start the LangGraph Agent Server for Studio (`run-dev` is an alias) |
| `make studio-doctor` | Diagnose the Studio workflow before it fails in a browser |
| `make graph-export` | Regenerate graph diagrams from the compiled graphs (`CHECK=1` verifies) |
| `make inspector` | Local, offline Agent Inspector over recorded runs (`:8765`) |
| `make inspector-demo` | Record three demo runs (scripted model, real graph) |
| `make skills-demo` | Runtime skills demo (scripted model, no key needed) |
| `make skills-eval` | Compare tool loading against skills (`LIVE=1`, `DISTRACTORS=n`) |
| `make footprint` | Install size, startup time and memory of a default agent |
| `make run-question` | Run with a predefined question |
| `make trace-smoke` | Run one question to generate a Langfuse trace |
| `make run-interactive` | Start interactive CLI mode |
| `make build-api` | Build Docker image |
| `make run-api-docker` | Run API in Docker |
| `make dc-up` | Start API + Open WebUI with docker compose |
| `make dc-down` | Stop docker compose services |
| `make dc-rebuild` | Rebuild API service in compose |
| `make dc-logs` | Follow API logs in compose |
| `make dc-reset` | Full reset of compose stack and volumes |
| `make sync-skills` | Regenerate every AI tool's native skills and adapters |
| `make check-sync` | Fail if any generated harness artifact drifted |
| `make template-sync` | Adopt the latest upstream governance release |
| `make init NAME=x [TYPE=…] [WITH=inspector,skills]` | Bootstrap a new project from this template |

## AI Harness

Governance lives in `.github/` and is projected into each tool's native format by
a declarative engine. Everything under `.claude/`, `.opencode/`, `.codex/`,
`.agents/` and the root adapter files is **generated** — edit the source, then run
`make sync-skills`.

### Source of truth

- `.github/architecture.md` — layering and module rules
- `.github/standards.md` — language, tooling, import policy
- `.github/domain-boundaries.md` — boundaries **specific to this repository**
  (LLM graph vs deterministic workflow, clean-architecture layer map). This is the
  one governance file that survives an upstream sync; put project rules here.
- `.github/sdlc.md`, `.github/orchestration.md`, `.github/automation.md`,
  `.github/portability.md` — process, orchestration, CI and model-tier policy
- `.github/skills/` — 17 governed internal skills
- `.github/skills-external/` — 11 vendored external skills
- `.github/agents/` — 6 tool-neutral agent definitions
- `adapters/registry.toml` — the tool registry; adding a tool is one entry here

### Supported tools

Claude Code · OpenCode · Codex · Antigravity/Gemini · GitHub Copilot — each with
native skills, and native subagents where the tool supports them.

### Upstream governance

This repository is a downstream consumer of the `ml-python-base` governance
template. The release in force is recorded in `.template-version`; adopt the next
one with `make template-sync`. See [docs/harness-adoption.md](docs/harness-adoption.md).

## Engineering Delivery Observatory (emitter)

A separate, opt-in system that observes **how software is delivered** — throughput,
flow, local verification and change characteristics — with observed AI assistance
as an added dimension. This repository ships only the **emitter**: it lives in
`observability/`, outside the package, touches nothing in `src/langchain_agent/`,
and sends aggregate telemetry to a central Observatory (`ai-gateway`). The
collector, database and dashboard are not here. (The agent's own runtime is traced
by Langfuse; these are different planes.)

```bash
make install
make setup-hooks           # automatic capture: git + Claude Code hooks
make observability-doctor  # is the emitter wired up? — no containers involved
```

Then work normally. Work units are **derived from git branches** — a commit, a
branch change or a Claude Code session sends aggregate evidence on its own, and a
merge closes the unit. Every branch counts, `main` and `develop` included. No
developer has to remember a command. `make work-start` and friends remain as a
fallback for what git cannot infer: a task id, or closing before a squash merge.

It answers how much work completes per week, how long a unit takes end to end, how
often local verification passes first time, how large the changes are, how much
work is in flight, and how much work carries an observed AI signal. It
deliberately cannot answer "which developer is better at AI": neither contract has
an identity field and the schema is closed, so several developers can share one
backend without it becoming a leaderboard.

Pointing the emitter at the central Observatory is one variable:

```bash
OBSERVABILITY_MODE=remote
OBSERVABILITY_ENDPOINT=https://ai-gateway.company.internal/observability
```

No prompts, completions, source code, diffs, file paths, commit messages or
developer identity are ever collected — only aggregate operational metadata. See
`docs/engineering-delivery-observatory.md` → Privacy & Data Collection.

## Documentation

- `docs/adding-tools.md` — build an agent with your own tools, step by step
- `docs/usage-levels.md` — simple, specialized, autonomous: what each needs
- `docs/building-your-agent.md` — the defaults, the opt-in library, the four seams
- `docs/runtime-skills.md` — opt-in skills, with live evaluation results
- `docs/agent-network.md` — the service contract and agents calling agents
- `docs/architecture/README.md` — AS-IS / TO-BE diagrams, verified baseline,
  roadmap (T0–T8), backlog, technology assessment
- `docs/langgraph-studio.md` — Studio startup and troubleshooting
- `docs/agent-inspector.md` — the local Agent Inspector
- `docs/engineering-delivery-observatory.md` — measuring how software is delivered
- `docs/harness-adoption.md` — how this repo consumes the governance template
- `docs/template-sync.md` — adopting a new governance release
- `docs/skills-management.md` — adding and ingesting skills
- `docs/agent-template.md` — detailed implementation notes
