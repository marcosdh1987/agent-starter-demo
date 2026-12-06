# Usage levels: simple, specialized, autonomous

This template is meant to be equally usable for a single-purpose agent and for
an autonomous one. It gets there by **progressive adoption**: there is one
package and one composition root, and each capability beyond the default is
switched on by a setting or by one explicit line of composition.

The three levels below are **composition and deployment profiles**. They are
not three frameworks, three packages or three code paths, and nothing in the
code knows which level it is running at. A level is a name for "which opt-in
capabilities this deployment turned on". An agent moves up by adding
capabilities, one at a time, and can stop anywhere.

Decision record: `docs/adr/0016-progressive-complexity-as-usage-levels.md`.

## At a glance

| | Simple | Specialized | Autonomous |
|---|---|---|---|
| What it is | One agent answering requests | One agent with its own tools, skills and memory | An agent that also acts on its own and works with other agents |
| Typical blueprint | `minimal` or `tool_loop` | `tool_loop` or `reflection` | `tool_loop` or `reflection` |
| Runs as | a script, the CLI, or one API process | one API process | API process plus a scheduler; several agents on a network |
| Model provider | one | one | one or more |
| Conversation memory | in-process (default) or off | SQLite file | SQLite, or Postgres when several instances share state |
| Tools | none, or a few local ones | local tools, MCP servers, runtime skills | the same, plus peer agents |
| Policy on tool calls | none | preconditions where a rule must hold | preconditions and budgets on every unattended run |
| Observability | logs | local inspector, or Langfuse | OpenTelemetry across agents |
| HTTP exposure | none, or localhost | `/chat`, `/invoke` | authenticated `/invoke`, A2A and MCP facades |
| Runs without being asked | no | no | yes: schedules and triggers |
| External services required | **the model provider only** | the model provider, plus whatever you connect | the model provider, plus the services you enable |

The last row is the rule the rest follows from: **a capability you did not turn
on must not require a service, and must not be loaded.**

A project created with `make init` also starts at the small end in what it
*contains*: the run inspector, runtime skills and browser automation are not
copied in unless you pass `WITH=inspector`, `WITH=skills` or `WITH=browser`
(`docs/project-init.md` → Optional features).

## Level 1: simple agent

A simple agent needs four steps and nothing else:

```bash
make init NAME=my_agent TYPE=minimal      # 1. initialize the project
echo "MODEL_PROVIDER=anthropic" >> .env   # 2. configure a model
echo "ANTHROPIC_API_KEY=..."    >> .env
# 3. define tools and prompts (see below)
make run-question                         # 4. run the agent
```

Step 3 is two files:

- **Prompts:** `src/<package>/domain/prompts/defaults.py`.
- **Tools:** write a module under `src/<package>/infrastructure/tools/` and
  return its tools from `build_local_tools(config)` in
  `infrastructure/tools/providers.py`. `docs/adding-tools.md` shows every line.
  `TYPE=minimal` calls no tools, so with that blueprint this step is the
  prompt alone.

In code that is the whole agent:

```python
from my_agent.agent import Agent

agent = Agent()                       # or Agent(tools=[my_tool])
answer = agent.run("What is the Eiffel Tower?")
if answer.escalated:                  # truncated, refused or stopped
    ...
```

What a simple agent does **not** need, checked by
`tests/test_default_footprint.py` in a fresh interpreter with every outbound
socket refused:

| Not required | Why it is absent |
|---|---|
| Scheduler | Not implemented in the default path; proactive runs are level 3 (ADR-0013) |
| External database | The default checkpointer is in-process memory; `CHECKPOINTER=none` removes even that |
| Message broker | Nothing in the template uses one |
| Skills engine | `domain/skills`, `infrastructure/skills` and `graph/skills.py` are not imported unless you build a skill graph |
| Observability backend | Langfuse is off by default and its SDK is not imported until it is on |
| Remote agent infrastructure | `PEER_AGENTS_JSON` is empty by default; the HTTP client module is not imported |
| MCP servers | `MCP_TOOLS_ENABLED=false` by default; the client is not imported |
| A browser | Playwright is the `browser` extra and not installed by default; no browser module is imported unless you build a browser toolkit |
| Web framework | `Agent()` does not import FastAPI; only `interface/api` does |

Concurrency and isolation are already correct at this level. A call without a
`thread_id` is isolated from every other call and leaves nothing behind; a call
with one continues that conversation. See `docs/api-patterns.md`.

## Level 2: specialized agent

A specialized agent is a simple agent that has been given a job. Each row is
independent; take the ones the job needs.

| To add | Turn on | Requires |
|---|---|---|
| Durable conversations | `CHECKPOINTER=sqlite`, `CHECKPOINTER_PATH=...`, `uv sync --extra sqlite` | a writable file |
| Local tools | `build_local_tools(config)`, or `Agent(tools=[...])` per entry point | nothing |
| MCP tools | `MCP_TOOLS_ENABLED=true`, `MCP_SERVER_CONFIG_JSON`, `MCP_TOOL_ALLOWLIST` | the MCP servers you name |
| A rule the model cannot talk its way past | `Agent(policy=PolicyEngine(...))` | nothing |
| Several specialisations in one agent | create the project with `WITH=skills`; `build_skill_graph(...)`, see `docs/runtime-skills.md` | a directory of skills |
| Named operations for other programs | `build_capability_registry` in `agent.py` | nothing |
| Structured extraction, review, batch, human-in-the-loop | import the service, see `docs/building-your-agent.md` | per capability |
| Watching runs locally | create the project with `WITH=inspector`; `INSPECTOR_ENABLED=true`, `make inspector` | a local directory |
| Reading web pages in a real browser | create the project with `WITH=browser`; `make browser-install`, `BROWSER_ALLOWED_ORIGINS`, add `shared_browser_toolkit().tools` to `build_local_tools`; see `docs/browser-automation.md` | the `browser` extra and Chromium |
| Hosted traces and prompt management | `LANGFUSE_ENABLED=true` and keys | a Langfuse instance |
| An HTTP API | `make run-api` | a port |

Two of these are decisions as much as features:

- **Tool permissions are enforced by code, not by instructions.** A policy
  precondition and the skill gate both run in the tool node. A skill's text can
  tell the model what to do; it cannot grant a tool. A deployment that needs a
  guarantee uses `Agent(policy=...)` whether or not it uses skills.
- **Runtime skills are optional and so is progressive disclosure.** A
  specialized agent with a handful of tools should bind them directly. Skills
  earn their place when one agent covers several jobs with different tools; see
  the measurements in `docs/runtime-skills.md` before adopting them.

## Level 3: autonomous agent

An autonomous agent runs without a person asking and cooperates with other
agents. Part of this level exists today and part is designed and not built;
the table says which.

| Capability | Status | Turn on |
|---|---|---|
| Calling other agents as tools | **available** | `PEER_AGENTS_JSON='{"name": "http://host:8008"}'` |
| Being called by other agents | **available**, unauthenticated | `/capabilities`, `/invoke` |
| Budgets on unattended runs | **available** | `MAX_TOOL_CALLS`, `MAX_WALL_CLOCK_SECONDS`, `Agent(policy=...)` |
| Parallel subagents | **available** as a library | `application/coordinator_service.py` |
| Deployment profiles in a file | designed (T4) | `AGENT_PROFILE=profiles/x.yaml` |
| Authenticated agent APIs | designed (T6) | API key, then OAuth 2.1 resource server |
| One trace across agents | designed (T3, ADR-0012) | `OTEL_EXPORTER_OTLP_ENDPOINT` |
| Schedules and triggers | designed (T5, ADR-0013) | `SCHEDULER_ENABLED=true` or `make scheduler` |
| A2A and MCP server facades | designed (T6) | mounted next to the service contract |

The order these will be built in, and what each increment must leave
unchanged, is in `docs/architecture/implementation-plan.md`.

Until authentication ships, an agent that exposes `/invoke` beyond localhost
must sit behind a network boundary you control. That is backlog item B-09.

## Rules every level keeps

These are the invariants that make the levels one framework. A change that
breaks one is a regression at level 1, whatever it adds at level 3.

1. **Off means absent.** A disabled capability is not imported, opens no
   connection and needs no service. `tests/test_default_footprint.py` enforces
   it for the default agent.
2. **Configuration turns things on; composition wires them.** Settings in
   `.env` cover what is a deployment choice. What needs an object, such as a
   policy or a skill registry, is passed to `Agent(...)` or built in `agent.py`.
   There is no plugin loader.
3. **Every existing `.env` keeps working.** New settings are additive and
   default to the previous behaviour.
4. **The Agent Service Contract is stable.** `/health`, `/capabilities` and
   `/invoke` keep their shapes; new fields are additive (ADR-0005).
5. **`build_graph` keeps its signature** across all three blueprints, so a
   derived project can change shape without touching `agent.py`.
6. **Nothing domain-specific.** Tools, policies, schedules and vocabulary for a
   particular industry belong in the derived repository.

## What each level costs

Measured, not estimated; method and full numbers are in
`docs/architecture/footprint.md`.

| | Today | Note |
|---|---|---|
| Time to import the package | about 0.30 s | was 0.36 s; 0.20 s before the LangChain 1.5 upgrade |
| Time to build a default `Agent` | about 0.52 s in total | no network |
| Peak memory, default `Agent` | about 110 MB | was 119 MB |
| Installed size | about 150 MB, 117 distributions | every provider and every optional integration is a base dependency |
| Installed size, one provider and no extras | about 35 MB, 42 distributions | not yet selectable: backlog B-23 |

The runtime cost of level 1 is already small. The **install** cost is not:
today a simple agent installs all six providers, the Langfuse SDK, FastAPI and
the MCP client. Splitting those into extras is the one
piece of progressive adoption that is planned and not done, because it changes
what `pip install` gives an existing derived project.
