# agent-starter-demo

A reference implementation of a production-shaped AI agent on **LangChain 1.x
and LangGraph**: a tool-calling agent loop that escalates instead of returning
a truncated answer, conversation memory, a typed service contract, six
interchangeable model providers, and a clean-architecture layout that is
enforced by tests rather than by convention.

It is a generic demonstration project, not a product. Clone it to study how the
pieces fit, or use it as the base for your own agent: replace the example tool,
keep the structure.

- **Runs offline first.** Two demos use a scripted model and need no API key.
- **One agent by default.** Everything beyond the core loop is opt-in and is
  not even imported unless you ask for it.
- **Nothing phones home.** No telemetry is sent unless you enable it
  ([details](#observability)).

## Contents

- [Maturity at a glance](#maturity-at-a-glance)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Quickstart](#quickstart)
- [Model configuration](#model-configuration)
- [Tools: registration and extension](#tools-registration-and-extension)
- [MCP integration](#mcp-integration)
- [Runtime skills](#runtime-skills)
- [Browser automation](#browser-automation)
- [Observability](#observability)
- [Calling the agent as a service](#calling-the-agent-as-a-service)
- [Testing and CI](#testing-and-ci)
- [Docker deployment](#docker-deployment)
- [Configuration reference](#configuration-reference)
- [AI harness and governance](#ai-harness-and-governance)
- [Known limitations](#known-limitations)
- [Documentation](#documentation)
- [Provenance, licence and attribution](#provenance-licence-and-attribution)

## Maturity at a glance

Not everything here is equally finished, and the labels below say so. **Stable**
means: on the default path, covered by the quality gate, no open defect known.
It does not mean "safe to expose to the internet as is" — read
[Known limitations](#known-limitations) first.

| Capability | Status | Where |
|---|---|---|
| Agent graph: tool loop driven by the provider's stop reason, terminal `escalate` on truncation, refusal or a tripped safety valve | **Stable** | `infrastructure/graph/`, [ADR-0003](docs/adr/0003-stop-reason-driven-agent-loop.md) |
| Reflection (critic) pass: pure policy, node and prompt | **Included, not wired** into the default graph | `domain/reflection.py`, `infrastructure/graph/nodes.py` |
| Model layer: Anthropic, OpenAI, Google Gemini, AWS Bedrock, Ollama, LM Studio | **Stable** | `infrastructure/model/`, `domain/model_catalog.py` |
| Tool contract: typed result envelope, error taxonomy, safety valve | **Stable** | `domain/tools/`, [ADR-0004](docs/adr/0004-tool-contract-enforced-end-to-end.md) |
| Conversation memory: `thread_id`, resume, `fork()`; in-memory or SQLite | **Stable** | `infrastructure/conversation.py`, [ADR-0015](docs/adr/0015-private-threads-for-threadless-runs.md) |
| Service contract: `/health`, `/capabilities`, `/invoke`; CLI and package parity | **Stable** | `domain/service_contract.py`, [ADR-0005](docs/adr/0005-agent-service-contract.md) |
| FastAPI server, OpenAI-compatible `/v1/*` routes, CLI | **Stable**, unauthenticated | `interface/` |
| MCP servers as tools; peer agents as tools | **Optional** (off by default) | `infrastructure/tools/mcp.py`, `remote_agent.py` |
| Capability library: preconditions, escalation policy, provenance, extraction with validation and retry, subagent coordination, batch, multi-pass review, deterministic workflows | **Optional** (import to use) | `domain/`, `application/*_service.py` |
| Langfuse prompt management and tracing | **Optional**, adapter needs an upgrade | `infrastructure/observability.py` |
| Browser automation (read-only, Playwright) | **Optional** (extra dependency) | `infrastructure/browser/`, [ADR-0017](docs/adr/0017-opt-in-browser-capability-on-a-browser-owned-thread.md) |
| Local Agent Inspector | **Proof of concept** | `infrastructure/inspector/`, [ADR-0011](docs/adr/0011-execution-events-and-local-inspector.md) |
| Runtime skills (progressive disclosure) | **Proof of concept** | `infrastructure/graph/skills.py`, [ADR-0014](docs/adr/0014-runtime-skills-as-a-lightweight-loader.md) |
| Twilio SMS webhook | **Proof of concept** (unsigned) | `interface/api/` |
| Engineering delivery telemetry emitter | **Optional**, off by default, no backend included | `observability/` |
| OpenTelemetry tracing, scheduler / proactive runs | **Designed, not built** | [ADR-0012](docs/adr/0012-runtime-observability-over-opentelemetry.md), [ADR-0013](docs/adr/0013-proactive-execution-runtime.md) |

[`docs/usage-levels.md`](docs/usage-levels.md) sorts the same capabilities into
three adoption levels (simple, specialized, autonomous) and says what each one
requires.

## Architecture

The package follows clean-architecture layering. The dividing line is one
sentence, and it is the one to apply to your own code: **if it imports the
framework, it is infrastructure.**

```mermaid
flowchart TB
    subgraph interface["interface/ — transport"]
        direction LR
        cli["CLI"] ~~~ api["FastAPI"] ~~~ ui["Inspector UI"]
    end

    root["agent.py — composition root<br/>the only place ports bind to adapters"]

    subgraph application["application/ — use cases"]
        direction LR
        service["AgentService<br/>and opt-in services"] --> ports["ports.py<br/>Protocols"]
    end

    subgraph infrastructure["infrastructure/ — adapters (anything that imports a framework)"]
        direction LR
        agentgraph["LangGraph<br/>agent graph"] ~~~ models["model factories<br/>6 providers"] ~~~ tools["tools: Wikipedia<br/>MCP · peers · browser"] ~~~ state["checkpointer<br/>tracer · inspector"]
    end

    subgraph domain["domain/ — stdlib and pydantic only"]
        direction LR
        loop["loop policy<br/>stop reasons"] ~~~ contract["tool and service<br/>contracts"] ~~~ policy["policy · evidence<br/>workflows"]
    end

    interface --> root
    root --> application
    root -. "builds and injects" .-> infrastructure
    infrastructure -. "implements ports" .-> application
    application --> domain
    infrastructure --> domain
```

| Layer | May import | Must not import |
|---|---|---|
| `domain/` | stdlib, `pydantic` | everything else, including `config` |
| `application/` | `domain`, `config`, `langchain_core` messages | `infrastructure`, `interface`, LangGraph, FastAPI, provider SDKs |
| `infrastructure/` | `domain`, `application`, `config`, any framework | `interface` |
| `interface/` | every layer | — |

These rules are not advisory: `tests/test_architecture_boundaries.py` walks the
AST of every module and fails the build on a violation, and ruff's `TID` rules
catch the common cases earlier. The full rule set is in
[`.github/domain-boundaries.md`](.github/domain-boundaries.md).

**The agent graph** is a tool loop without a critic. `begin_run → llm_call`,
then a router that reads the provider's stop reason (normalised by
`domain/orchestration/loop.py`):

```mermaid
flowchart LR
    START((start)) --> begin_run --> llm_call
    llm_call -. "tool_use" .-> tools --> llm_call
    llm_call -. "pause_turn" .-> llm_call
    llm_call -. "end_turn" .-> DONE((end))
    llm_call -. "max_tokens · refusal · safety valve" .-> escalate --> DONE
```

`escalate` is terminal on purpose: a response cut off at `max_tokens` or
declined by the model is not an answer to improve, and the state records
`escalated: True` so a caller cannot present it as complete. The authoritative
diagram, [`docs/architecture/agent-graphs.md`](docs/architecture/agent-graphs.md),
is generated from the compiled graph (`make graph-export`), and
`tests/test_graph_export.py` fails when it drifts.

A reflection pass (a second model call that critiques the answer and may ask
for one revision) is included as building blocks but not wired in: it roughly
doubles the model calls and earns that on open-ended questions more than on
tool work. `infrastructure/graph/builder.py` says where the node and its two
edges go.

**Extension points.** Four seams carry every customisation: the graph
(`build_graph`), the ports (`application/ports.py`), the layer rule, and the
capability registry (`build_capability_registry` in `agent.py`).
[`docs/building-your-agent.md`](docs/building-your-agent.md) walks through each.

```
src/agent_starter_demo/
    agent.py            composition root
    config.py           settings (pydantic-settings); a shared kernel
    domain/             pure decisions: orchestration, tools, policy, evidence,
                        context, extraction, skills, browser, workflows, prompts
    application/        use cases and ports
    infrastructure/     graph, model, tools, persistence, browser, inspector, skills
    interface/          api/ (FastAPI), cli/, inspector/ (local web UI)
    skills_sync/        AI-harness tooling; not product code, not in the wheel
examples/               runnable, linted and tested
observability/          delivery-telemetry emitter (opt-in), outside the package
tests/                  the suite, including the architecture boundary test
docs/                   guides, ADRs, architecture notes
```

## Technology stack

| Area | Choice |
|---|---|
| Language and packaging | Python 3.11+, [`uv`](https://docs.astral.sh/uv/), `hatchling`, locked with `uv.lock` |
| Agent framework | LangChain 1.5, LangGraph 1.2 (`StateGraph`, checkpointers) |
| Model providers | `langchain-anthropic` (plus the native `anthropic` SDK), `langchain-openai`, `langchain-google-genai`, `langchain-aws`, `langchain-ollama`; LM Studio through the OpenAI-compatible client |
| Tools | LangChain tools, `langchain-mcp-adapters` for MCP, `httpx` for peer agents, `wikipedia` for the example tool |
| API and CLI | FastAPI, Uvicorn, `argparse` |
| Configuration | `pydantic-settings`, `.env` |
| Persistence | LangGraph checkpointer: in-memory, or SQLite (`sqlite` extra) |
| Observability | Langfuse (optional), local Agent Inspector, LangGraph Studio |
| Browser | Playwright with Chromium (`browser` extra) |
| Quality | ruff (lint and format), mypy, bandit, pytest with coverage, pre-commit |
| Delivery | Docker, Docker Compose, GitHub Actions |

## Quickstart

Requirements: Python 3.11, `make`, and `git`. `make install` installs `uv` if
it is missing and creates `.venv` from the lockfile.

```bash
git clone <this-repository-url> agent-starter-demo
cd agent-starter-demo
make install
cp .env.example .env
```

**See it run without any API key.** Both demos drive the real graph, tool node
and checkpointer with a scripted model, so the result is deterministic:

```bash
make inspector-demo     # records three runs: a tool call, a tool error, an escalation
make inspector          # browse them at http://127.0.0.1:8765
```

**Ask a real model.** Set a provider in `.env` (see
[Model configuration](#model-configuration)), then:

```bash
make run-question                                        # one predefined question
uv run langchain-agent --question "Who built the Eiffel Tower?"
make run-interactive                                     # chat in the terminal
make run-api                                             # http://localhost:8008/docs
```

**Use it as a library.**

```python
from agent_starter_demo import Agent

agent = Agent()
answer = agent.run("What is the Eiffel Tower?", thread_id="demo")

if answer.escalated:            # truncated, refused, or stopped by the safety valve
    print("incomplete:", answer.stop_reason)
print(answer)
```

`Agent.run` returns a string that also carries `escalated` and `stop_reason`.
Read them before presenting the answer; the flag is the only thing that
distinguishes a cut-off response from a complete one.

## Model configuration

Two variables select the model: `MODEL_PROVIDER` and `MODEL_NAME`. Only the
active provider needs credentials. A blank `MODEL_NAME` uses that provider's
default, except for LM Studio, which has none.

### Cloud providers

```bash
# Anthropic
MODEL_PROVIDER=anthropic
ANTHROPIC_API_KEY=...

# OpenAI
MODEL_PROVIDER=openai
MODEL_NAME=gpt-4o-mini
OPENAI_API_KEY=...

# Google Gemini
MODEL_PROVIDER=google
MODEL_NAME=gemini-2.5-flash
GOOGLE_API_KEY=...

# AWS Bedrock (credentials come from the standard AWS chain)
MODEL_PROVIDER=bedrock
AWS_REGION=us-east-1
```

### Local models

```bash
# Ollama
MODEL_PROVIDER=ollama
MODEL_NAME=llama3.1
OLLAMA_BASE_URL=http://localhost:11434

# LM Studio (OpenAI-compatible server; MODEL_NAME is required)
MODEL_PROVIDER=lmstudio
MODEL_NAME=<an id from `make lmstudio-doctor`>
LMSTUDIO_BASE_URL=http://localhost:1234/v1
```

Notes that save time with local models:

- **Raise `MAX_TOKENS`** (for example `8000`) for reasoning models. They spend
  tokens thinking before they answer, and a turn that runs out is returned
  flagged `escalated`, not silently truncated.
- **LM Studio cannot force a named tool.** `ToolChoice.forced(name)` is refused
  there; `ToolChoice.any_tool()` works.
- Both base URLs accept another machine on your network, e.g.
  `http://192.168.1.50:1234/v1`.

Embeddings are configured the same way with `EMBEDDING_PROVIDER` and
`EMBEDDING_MODEL` and served at `POST /v1/embeddings`. Background and tuning:
[`docs/local-model-mac-setup.md`](docs/local-model-mac-setup.md),
[`docs/local-model-runtime-config.md`](docs/local-model-runtime-config.md),
[ADR-0006](docs/adr/0006-lmstudio-as-a-runtime-provider.md).

## Tools: registration and extension

An agent's own tools are listed in **one function**:
`build_local_tools(config)` in
`src/agent_starter_demo/infrastructure/tools/providers.py`. The CLI, the API,
LangGraph Studio and a bare `Agent()` all bind what it returns. It ships with a
Wikipedia tool as the example to replace.

To add a tool:

1. Create `infrastructure/tools/my_tool.py`. Tools reach the outside world, so
   they are infrastructure. Return a `ToolResultEnvelope`, so a failure carries
   a category (`transient`, `validation`, `business`, `permission`) instead of
   an apology the model has to interpret.
2. Write a description that states the input format and what the tool is *not*
   for. `wikipedia.py` and its `WIKIPEDIA_DESCRIPTOR` are the worked example.
3. If it needs a setting, add a field to `AgentConfig` in `config.py`.
4. Return it from `build_local_tools(config)`.

A tool that raises instead of returning an envelope still reaches the model as
one, because the tool node wraps it. Pass `Agent(tools=[...])` when a single
entry point needs a different toolset; explicit tools always win.

If a rule must hold whatever the model decides ("no refund before the order is
verified"), it is a precondition in `domain/policy/`, passed as
`Agent(policy=...)`, not a sentence in a prompt.

Full walkthrough with a tool, its test and the commands to run it:
[`docs/adding-tools.md`](docs/adding-tools.md).

## MCP integration

There are two different MCP stories here, and they are easy to confuse.

**MCP servers as tools for the agent (runtime).** No code is needed; the
adapter is installed and three settings connect a server:

```bash
MCP_TOOLS_ENABLED=true
MCP_SERVER_CONFIG_JSON='{"docs":{"url":"http://localhost:8931/sse","transport":"sse"}}'
MCP_TOOL_ALLOWLIST=search_docs,read_page      # optional; keeps the toolset small
```

For stdio, use `{"docs":{"command":"python","args":["server.py"],"transport":"stdio"}}`.
Tools are loaded once at startup (with a timeout, `MCP_LOAD_TIMEOUT_SECONDS`)
and added to the agent's own tools; the API, the CLI and Studio share one
loader, so all three see the same toolset. `MCP_FAIL_FAST=true` turns an
unreachable server into a startup error instead of a warning. MCP tools are
coroutines; the tool node runs them through
`infrastructure/tools/sync_bridge.py`.

Every server's tools reach the model as one flat list, so scope it with the
allowlist. The agent consumes MCP *tools* only: MCP resources are not
implemented, and the agent is not itself an MCP server.

**MCP servers for your coding assistant (development).** `.mcp.json` configures
two servers for tools such as Claude Code: Context7 (library documentation) and
a local git server. `.mcp.example.json` lists optional ones, all disabled.
These never run inside the agent.

Hands-on notebook: `notebooks/MCPTool_Tutorial.ipynb`.

## Runtime skills

*Proof of concept, opt-in.* A runtime skill is a versioned bundle of
instructions, reference files and tool grants that a deployed agent discloses
to its model only when a task needs it, so one agent can carry several
specialisations without loading every instruction and tool into every call.

```bash
make skills-demo     # five runs through the real graph, scripted model, no key
make skills-eval     # eager loading vs progressive disclosure (LIVE=1 for a real model)
make inspector       # watch the activations
```

Skills use the `SKILL.md` format and are loaded by a small registry inside the
existing graph (`build_skill_graph`); nothing is reachable from `Agent()`
unless you compose it, as `examples/skills_agent.py` does. The demo skills live
in `examples/runtime_skills/`.

Do not confuse these with the *development* skills under `.github/skills/`,
which instruct coding assistants working on this repository. Guide, design
trade-offs and measured results: [`docs/runtime-skills.md`](docs/runtime-skills.md).

## Browser automation

*Optional, read-only.* One tool, `read_web_page`, lets the agent read pages in
real Chromium (Playwright): JavaScript-rendered pages, pages behind a manual
sign-in, pages worth watching over time. Where the browser may go is decided in
code, by an origin allowlist, never by the model.

```bash
make browser-install     # installs the `browser` extra and Chromium
make browser-demo        # scripted model against a bundled local site
make browser-smoke       # real Chromium, local app, no credentials (not part of CI)
```

To give the agent the tool, set `BROWSER_ALLOWED_ORIGINS` in `.env` and return
`shared_browser_toolkit().tools` from `build_local_tools`. The browser lives on
its own thread, because sync Playwright objects belong to the thread that
created them and LangGraph runs tools on executor threads. There is no write
tool: the agent can read, not click "submit".

Playwright is never a base dependency; a test fails if it becomes one. Use the
cheapest thing that works first: an API or MCP server, then plain HTTP, and a
browser only when the content needs one. Guide and security model:
[`docs/browser-automation.md`](docs/browser-automation.md).

## Observability

Three separate planes, all off or local by default.

**Agent Inspector (local, offline; proof of concept).** A graphical debugger
for runs: the graph that executed, which nodes ran and how often, tool calls
and results, checkpoints, escalations, durations and token usage.

```bash
INSPECTOR_ENABLED=true make run-question
make inspector           # http://127.0.0.1:8765
```

Runs are stored under `.inspector/` (gitignored) and never leave the machine.
`INSPECTOR_CAPTURE` chooses `none`, `preview` (redacted and truncated, the
default) or `full`. See [`docs/agent-inspector.md`](docs/agent-inspector.md).

**Langfuse (hosted or self-hosted; optional).** Prompt management with a local
fallback, and one trace per run.

```bash
LANFUSE_ENABLED=true            # the spelling is historical and kept for compatibility
LANGFUSE_PROMPT_ENABLE=true
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com
```

```bash
make trace-smoke         # one question, one trace
```

Without keys the tracer degrades to a no-op and prompts come from
`domain/prompts/defaults.py`. The prompt name Langfuse is asked for is
`agent-system` (and `agent-reflection`, used only if you wire the critic). See [`docs/langfuse-tracing.md`](docs/langfuse-tracing.md),
and the note on the adapter under [Known limitations](#known-limitations).

**LangGraph Studio.** `make studio` serves the same graph to Studio;
`make studio-doctor` diagnoses the setup first. LangSmith tracing stays off
unless you set `LANGSMITH_TRACING`. See
[`docs/langgraph-studio.md`](docs/langgraph-studio.md).

**Engineering delivery telemetry (not agent telemetry; off by default).** The
repository also carries an emitter in `observability/` that can report
aggregate *delivery* metadata (branch activity, change size, local verification
outcomes) to a collector **you run**. Nothing is sent unless you opt in, by
setting the mode yourself in your own `.env`:

```bash
# The default is `disabled`. Keep comments on their own lines in `.env`.
OBSERVABILITY_MODE=remote
# A collector you operate.
OBSERVABILITY_ENDPOINT=https://observatory.example.com
```

Once enabled, the emitter is triggered by the Claude Code hooks in
`.claude/settings.json` and, after `make setup-hooks`, by git post-commit and
post-checkout hooks. `make observability-doctor` shows what is wired and
whether anything is being sent.

No collector is included or hosted, and the emitter has no field for prompts,
code, diffs, file paths or developer identity. While the mode is `disabled` the
hooks run and send nothing. See
[`docs/engineering-delivery-observatory.md`](docs/engineering-delivery-observatory.md).

## Calling the agent as a service

`/chat` takes a sentence. A calling program instead asks what the agent offers
and invokes one named capability:

```bash
curl -s http://localhost:8008/capabilities | jq

curl -s -X POST http://localhost:8008/invoke \
  -H "Content-Type: application/json" \
  -d '{"capability": "answer_question",
       "arguments": {"question": "What is the capital of France?"}}' | jq
```

The same contract is reachable from the CLI (`--list-capabilities`,
`--capability NAME --arguments JSON`) and as a package (`agent.manifest()`,
`agent.invoke(...)`): one implementation, three transports. Declare your own
capabilities in `build_capability_registry` in `agent.py`.

| Route | Purpose |
|---|---|
| `GET /health`, `GET /capabilities`, `POST /invoke` | The service contract |
| `POST /chat` | One question, optional `thread_id` |
| `GET /v1/models`, `POST /v1/chat/completions`, `POST /v1/embeddings` | OpenAI-compatible, for Open WebUI and similar clients |
| `POST /twilio/sms` | TwiML reply to a Twilio webhook (proof of concept) |

Setting `PEER_AGENTS_JSON={"notes-agent": "http://notes-agent:8008"}` makes
another agent's capabilities available as tools. Several agents on one Docker
network: [`docs/agent-network.md`](docs/agent-network.md).

## Testing and CI

```bash
make check       # read-only gate: lockfile sync, ruff format --check, ruff, bandit, mypy, pytest + coverage
make ci          # check + harness drift gate + docs-coverage gate
make test        # tests with coverage
make format      # auto-format (writes)
make fix         # auto-fix lint findings (writes)
make typecheck   # mypy only
```

`make check` never writes to the working tree, which makes it safe to run
mid-refactor and correct to run in CI.

### What the gate verifies, and what it does not

Measured on this revision (2026-12-06, Python 3.11, macOS, no `.env`, no API key):

| | Result |
|---|---|
| `make check` | 1,820 passed, 24 skipped, 0 failed |
| Line coverage (`src/` and `observability/`) | 97.1% (floor: 88%) |
| mypy | clean on 166 source files |
| ruff, bandit | clean |
| `make ci` | passes: the gate above, no harness drift, docs-coverage rule satisfied |

**Offline verification (the default, and all that CI runs).** None of the
1,820 passing tests needs a network service, a model or a credential. Model
calls are faked or scripted; the graph, routing, tool node, checkpointer,
service contract, API routes (through FastAPI's test client), MCP loading
(against a local stdio server started by the test), the browser capability
(against fakes that enforce thread identity) and the telemetry emitter (against
a stubbed transport) are the real code. `tests/test_default_footprint.py`
fails if a default agent loads an opt-in dependency or opens a socket. This
proves the wiring and the contracts. It does **not** prove that any model
provider, Langfuse, a remote MCP server or a real website behaves as assumed.

**Live integration tests (opt-in, skipped by default, not part of CI).** The
24 skipped tests are exactly these:

| Tests | What they need | How to run |
|---|---|---|
| 20 in `tests/test_browser_live.py` | Chromium via Playwright; they drive a real browser against a bundled local site, no credentials | `make browser-install && make browser-smoke` |
| 4 in `tests/test_lmstudio_live.py` | A running LM Studio server with a model loaded | `make test-lmstudio`, with `LMSTUDIO_BASE_URL` and `MODEL_NAME` set in `.env` |

There are no automated live tests for the hosted providers (Anthropic, OpenAI,
Google, Bedrock), Ollama, Langfuse or Docker. Check those by hand:
`make run-question` with a provider configured, `make trace-smoke` with
Langfuse keys, `make build-api && make run-api-docker`. They were not exercised
for this release.

Three properties are enforced mechanically rather than by review: the layer
rules (`tests/test_architecture_boundaries.py`), the generated graph diagram
(`tests/test_graph_export.py`), and the generated AI-harness files
(`make check-sync`).

### GitHub Actions

- **`docs-quality-guardrails.yml`** is the standard CI. It runs on every pull
  request: the docs-coverage rule (a change under `src/` or `tests/` must
  update `docs/`), `make check`, and `make check-sync`. It uses **no secrets**
  and works on forks.
- **`claude-review.yml`** is an **opt-in**, advisory, non-blocking architecture
  review by headless Claude Code. It is skipped unless a maintainer sets the
  repository variable `CLAUDE_REVIEW_ENABLED=true` and adds an
  `ANTHROPIC_API_KEY` repository secret; each run is billed to that key. It
  never runs for forks and never fails a build.

`make setup-hooks` installs the pre-commit hooks (ruff, notebook output
stripping, basic file checks).

## Docker deployment

```bash
make build-api           # image `agent-starter-demo:latest` from Dockerfile.api
make run-api-docker      # runs it with --env-file .env on port 8008
```

The image installs the package, exposes `8008`, starts `langchain-agent-api`,
and carries a `HEALTHCHECK` against `/health`. Configuration is environment
only, so one image serves any number of differently-configured agents.

```bash
make dc-up               # API on :8008 + Open WebUI on :3001, preconfigured to call it
make dc-logs
make dc-down             # dc-reset also removes volumes

make dc-agents-up        # three agents on one network, calling each other by service name
```

When the model runs on the host (Ollama, LM Studio), point the container at
`http://host.docker.internal:<port>`. Before exposing a container beyond
localhost, read the next section: the API has no authentication. Details:
[`docs/open-webui-docker.md`](docs/open-webui-docker.md),
[`docs/agent-network.md`](docs/agent-network.md).

## Configuration reference

The settings most projects touch. `.env.example` lists every one with its
default, and `config.py` documents each.

| Variable | Default | Description |
|---|---|---|
| `MODEL_PROVIDER` | `openai` | `anthropic`, `openai`, `google`, `bedrock`, `ollama` or `lmstudio` |
| `MODEL_NAME` | provider default | Model id or alias for the active provider |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` | — | Only the active provider's key is needed |
| `OLLAMA_BASE_URL`, `LMSTUDIO_BASE_URL` | localhost | Where a local model server listens |
| `TEMPERATURE`, `MAX_TOKENS` | `0.7`, provider default | Sampling and output budget |
| `MAX_ITERATIONS` | `3` | Cap for a reflection loop; unused until you wire the critic |
| `MAX_TOOL_CALLS`, `MAX_WALL_CLOCK_SECONDS` | `50`, `300` | Safety valve: a run past either escalates |
| `CHECKPOINTER`, `CHECKPOINTER_PATH` | `memory`, `checkpoints.sqlite` | `none`, `memory` or `sqlite` (`uv sync --extra sqlite`) |
| `AGENT_NAME`, `AGENT_SLUG`, `AGENT_DESCRIPTION` | see `.env.example` | How the agent names itself to people and programs |
| `MCP_TOOLS_ENABLED`, `MCP_SERVER_CONFIG_JSON`, `MCP_TOOL_ALLOWLIST` | off | Tools from MCP servers |
| `PEER_AGENTS_JSON` | `{}` | Other agents to call as tools |
| `INSPECTOR_ENABLED`, `INSPECTOR_CAPTURE` | `false`, `preview` | Record runs for `make inspector` |
| `LANFUSE_ENABLED`, `LANGFUSE_PROMPT_ENABLE`, `LANGFUSE_*` | off | Langfuse tracing and prompts |
| `OBSERVABILITY_MODE` | `disabled` | Delivery telemetry: `disabled`, `local` or `remote` |
| `API_HOST`, `API_PORT` | `0.0.0.0`, `8008` | API bind address |

`make help` lists every command.

## AI harness and governance

The repository is also set up to be worked on *with* AI coding assistants, under
written rules. Governance lives in `.github/` and is projected into each tool's
native format by a small declarative engine, so the tools cannot drift apart.

- `.github/architecture.md`, `standards.md`, `domain-boundaries.md` — the rules.
- `.github/sdlc.md`, `orchestration.md`, `automation.md`, `portability.md` —
  process, CI policy and model tiers.
- `.github/skills/` (governed), `.github/skills-project/` (owned by this
  repository), `.github/skills-external/` (vendored, see
  [Third-party notices](THIRD_PARTY_NOTICES.md)) and `.github/agents/`.
- Everything under `.claude/`, `.opencode/`, `.codex/`, `.agents/` and the
  generated block in `CLAUDE.md`, `AGENTS.md` and `OPENCODE.md` is produced by
  `make sync-skills`; `make check-sync` fails on drift.
- Decisions are recorded as ADRs in [`docs/adr/`](docs/adr/README.md), and
  durable lessons in `memory/`.
- Optional: a team that keeps several repositories on one governance layer can
  sync it from a governance repository of its own
  ([`docs/template-sync.md`](docs/template-sync.md)). There is no default
  upstream and nothing here needs one.

Supported tools: Claude Code, OpenCode, Codex, Antigravity/Gemini, GitHub
Copilot. See [`docs/harness-architecture.md`](docs/harness-architecture.md) and
[`docs/agentic-workflow.md`](docs/agentic-workflow.md).

## Known limitations

Stated plainly, because a reference implementation that hides its gaps teaches
the wrong thing. The full, prioritised list with evidence is
[`docs/architecture/backlog.md`](docs/architecture/backlog.md).

- **The API has no authentication.** `/invoke`, `/chat` and `/v1/*` are open,
  and the Twilio webhook does not verify signatures. Run it on localhost or
  behind a gateway that authenticates, until you add your own.
- **The container is not hardened.** `Dockerfile.api` installs with `pip`
  (ignoring `uv.lock`) and runs as root.
- **The Langfuse adapter targets an older SDK shape** and needs an upgrade;
  the caller's `thread_id` does not reach traces.
- **All providers are base dependencies.** A default install is about 150 MB
  for an agent that uses roughly a quarter of it; splitting into extras is
  planned.
- **`langchain-community` is being sunset** upstream; only the Wikipedia
  example tool uses it.
- **`/v1/chat/completions` streaming is nominal**: one chunk after the run
  finishes.
- **No checkpoint retention.** SQLite threads grow until you prune them.
- **A hung MCP call is bounded only by the wall-clock safety valve**, which is
  checked between steps; there is no per-call timeout.
- **The Inspector and runtime skills are proofs of concept**: the Inspector
  writes synchronously, and the skills evaluation scores some correct answers
  as failures because it matches phrases.
- **OpenTelemetry tracing and scheduled or proactive runs are designed, not
  built.**
- **CI runs on pull requests only.** There is no workflow for pushes to the
  default branch.

## Documentation

| Topic | Document |
|---|---|
| Using this as a base: defaults, opt-ins, the four seams | [`docs/building-your-agent.md`](docs/building-your-agent.md) |
| Adding your own tools, step by step | [`docs/adding-tools.md`](docs/adding-tools.md) |
| How much of this you need | [`docs/usage-levels.md`](docs/usage-levels.md) |
| LLM graph, deterministic workflow, and the hybrid | [`docs/domain-patterns.md`](docs/domain-patterns.md) |
| Endpoint shapes, sessions and fork | [`docs/api-patterns.md`](docs/api-patterns.md) |
| Service contract and agent networks | [`docs/agent-network.md`](docs/agent-network.md) |
| Runtime skills | [`docs/runtime-skills.md`](docs/runtime-skills.md) |
| Browser automation | [`docs/browser-automation.md`](docs/browser-automation.md) |
| Agent Inspector | [`docs/agent-inspector.md`](docs/agent-inspector.md) |
| Langfuse tracing | [`docs/langfuse-tracing.md`](docs/langfuse-tracing.md) |
| LangGraph Studio | [`docs/langgraph-studio.md`](docs/langgraph-studio.md) |
| Local models | [`docs/local-model-mac-setup.md`](docs/local-model-mac-setup.md), [`docs/local-model-runtime-config.md`](docs/local-model-runtime-config.md) |
| Architecture baseline, roadmap, backlog, footprint | [`docs/architecture/README.md`](docs/architecture/README.md) |
| Decision records | [`docs/adr/README.md`](docs/adr/README.md) |
| AI harness | [`docs/harness-architecture.md`](docs/harness-architecture.md), [`docs/skills-management.md`](docs/skills-management.md) |
| Delivery telemetry (opt-in) | [`docs/engineering-delivery-observatory.md`](docs/engineering-delivery-observatory.md) |

Notebooks in `notebooks/` cover the agent, a plain LangChain chain, and MCP
tools.

## Provenance, licence and attribution

Released under the [MIT License](LICENSE). Copyright (c) 2026 Marcos Esteban
Soto.

This repository was generated from the author's private agent template and then
prepared as a standalone project. It needs no access to that template or to any
private service: every command above works from a fresh clone. The inherited
decision records in `docs/adr/` are kept as written; where one mentions a
template-only mechanism, [`docs/adr/README.md`](docs/adr/README.md) says so.

Third-party material is not covered by the licence above and keeps its own
terms: the vendored development skills under `.github/skills-external/` (MIT
and public domain, with their copyright notices) and the dependency licences
are recorded in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
