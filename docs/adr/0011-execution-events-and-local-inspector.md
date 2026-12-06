# ADR-0011: Record execution events from LangGraph's own stream; inspect them locally

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** `docs/agent-inspector.md`; `docs/architecture/to-be.md` §10;
  ADR-0010; ADR-0012 (the OpenTelemetry export this contract feeds)

## Context

The template had two ways to watch an agent run, and neither works offline or
without an account. Langfuse needs a server (self-hosting it means six
components). Studio's UI is hosted by LangSmith and needs a sign-in. Neither
shows the graph a run actually executed overlaid with what happened in it,
from data that stays on the machine.

The requirement was a "graphical debugger" for an agent with three hard rules:

- show only **observed** facts (no invented events, reasoning or metrics);
- explainability means decisions, evidence, policies, tool results and state
  transitions, **not** private chain-of-thought;
- observability failures must **never** stop the agent.

LangGraph 1.0.9 already emits most of what is needed. Its
`stream(stream_mode="debug")` yields `task` (node start: task id, triggers,
timestamp), `task_result` (writes, error, interrupts, timestamp) and
`checkpoint` (checkpoint id, parent, next nodes) for every superstep. This was
verified against the compiled reflection graph before the design was settled.

## Decision

1. **A provider-independent event contract in `domain/execution/`**
   (`ExecutionEvent`, schema v1). It covers run and node lifecycle,
   `model_response`, `tool_result` and `checkpoint_saved`. Its identity fields
   are kept separate: `run_id`, `parent_run_id`, `thread_id` and `session_id`.
   It carries `agent_id`/`agent_version`, `graph_version` (the topology
   fingerprint) and `configuration_version` (a hash of non-secret settings).
   Usage and cost are `None` unless the provider reported them, and `trace_id`
   and `span_id` are reserved for ADR-0012.
2. **Capture is a redaction policy.** `none | preview | full`. Secret-looking
   keys and token shapes are masked at every level, and `preview` (the default)
   also truncates.
3. **Recording reuses an existing port.** `RecordingGraphRunner` is a
   `GraphRunner`: its `invoke` drives `graph.stream(["debug", "values"])`,
   LangGraph's documented equivalent, and translates each native event. It
   adds no node instrumentation and no callbacks. `AgentService` is unchanged,
   and the composition root wraps the graph only when `INSPECTOR_ENABLED=true`
   (default off; nothing is imported otherwise).
4. **Storage is JSON Lines** under a gitignored `.inspector/` directory, one
   file per run plus one topology file per graph version, keeping the newest
   `INSPECTOR_MAX_RUNS`. Writes are synchronous and guarded: a failure is
   counted and logged once, and the drop count appears on the run's final event.
5. **The viewer is a separate, read-only app** (`interface/inspector/`,
   `make inspector`, `127.0.0.1:8765`). It is one static HTML page with no CDN,
   no build step and no framework. Live updates arrive over SSE, and step-through
   replay is served by the same pure projection (`summarize`) as the live view.

## Consequences

- Any run from the CLI, the API or a script can be inspected offline, with no
  account. `make inspector-demo` reproduces three runs with no API key: the
  model is scripted, but the graph, tools, checkpointer and service are real.
- The event contract is the seam for T3. An OTel exporter maps the same events
  to spans, and a Langfuse or Phoenix adapter consumes the same stream. None of
  them changes the graph.
- **Limits accepted:** recording is per process and synchronous (a slow disk
  slows the run); there is no bounded queue yet (T3); runs started from Studio
  are not recorded, because the Agent Server calls the graph directly;
  subgraph events are not yet requested (`subgraphs=True`); and cost is never
  computed, because there is no pricing source.
- Transitions are exact for graphs with one node per superstep, which covers
  every shipped shape. Parallel branches are filtered against the recorded
  topology rather than guessed.

## Alternatives considered

- **A LangChain callback handler** (Langfuse's mechanism). It gets LLM and tool
  callbacks but no checkpoint ids or supersteps, and it would double-record
  wherever Langfuse is also attached.
- **Mount the viewer in the agent's FastAPI app.** It would only see that
  process's runs, die with the agent and add endpoints to the production
  surface.
- **Phoenix or Jaeger as the local UI.** Good span trees, but no overlay on the
  graph topology. Phoenix is ELv2 and captures content by default. They stay as
  optional OTLP backends under ADR-0012.
- **Mermaid from a CDN for the graph.** That breaks offline use. The page lays
  the graph out itself from the recorded topology instead.
