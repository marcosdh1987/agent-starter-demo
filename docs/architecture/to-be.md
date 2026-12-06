# TO-BE architecture (proposed)

Nothing on this page exists yet unless it is marked **existing**. These are
designs for milestones T3–T7 (`roadmap.md`), drawn so each can be built
incrementally on today's seams. None of them replaces LangGraph, the
Clean Architecture layering, or the Agent Service Contract.

Legend: **green** = existing, **amber** = proposed, **grey** = external,
**dashed** = optional deployment.

## 9. Autonomous agent runtime (T4 + T5)

All four invocation modes collapse into one path. The scheduler decides
*when*; the policy engine and budgets decide *what is allowed*; the model
decides neither.

```mermaid
flowchart TB
    subgraph triggers["Invocation modes"]
        inter["Interactive<br/>CLI · /chat · /invoke"]
        sched["Scheduled<br/>APScheduler 3 + SQLite job store"]
        evt["Event-driven<br/>POST /triggers/{name} (signed)"]
        deleg["Delegated<br/>peer /invoke · A2A SendMessage"]
    end

    inv["InvocationService (application)<br/>mode · trigger id · idempotency key<br/>budget & concurrency check"]
    prof["ProfileLoader<br/>versioned YAML → AgentConfig<br/>validated before activation"]
    agent["Agent.invoke → CapabilityRegistry<br/>(existing)"]
    gate["PolicyEngine + SafetyValve<br/>(existing, made mandatory for<br/>non-interactive modes)"]
    agentgraph["Compiled graph (existing)"]
    repo[("TaskRepository<br/>tasks · executions · history<br/>SQLite → Postgres")]
    events["ExecutionEvent sink (existing)"]

    inter --> inv
    sched --> inv
    evt --> inv
    deleg --> inv
    prof --> agent
    inv -->|dedupe by key| repo
    inv --> agent --> gate --> agentgraph
    agentgraph --> events
    inv -->|execution record| repo

    classDef ok fill:#e1f3e8,stroke:#1f8a4c,color:#1d2330
    classDef todo fill:#fbefd9,stroke:#b26b00,color:#1d2330
    class agent,gate,agentgraph,events,inter ok
    class sched,evt,deleg,inv,prof,repo todo
```

Key properties (ADR-0013):

- At-most-once in single-instance mode. Idempotency key =
  `task_id + scheduled_fire_time`.
- A crash mid-run is recorded as `abandoned`, not silently retried.
- Cancellation is cooperative: a flag checked between supersteps, plus the
  wall-clock valve.
- Non-interactive modes refuse to run without a policy and a budget. Autonomy
  is not authority.

## 10. Execution events and visualization (T2 existing → T3)

```mermaid
flowchart LR
    agentgraph["graph.stream(debug, values)<br/>(LangGraph native)"] --> rec["RecordingGraphRunner<br/>(existing)"]
    rec --> ev["ExecutionEvent v2<br/>domain/execution (existing)"]
    ev --> bus["Bounded queue + worker<br/>drop count on final event"]
    bus --> jsonl[("JSONL run store<br/>(existing)")]
    bus --> otel["OtelEventSink<br/>GenAI semconv v0.1.0"]
    bus --> fb["Feedback & eval-case store"]
    jsonl --> insp["Inspector UI<br/>SSE · replay (existing)"]
    otel --> prov["One TracerProvider<br/>(composition root)"]
    prov --> otlp["OTLP → Phoenix · Jaeger · Tempo<br/>NVIDIA Helix"]
    prov --> lf["Langfuse (tracer_provider=)"]
    insp -->|review: correct / mark| fb

    classDef ok fill:#e1f3e8,stroke:#1f8a4c,color:#1d2330
    classDef todo fill:#fbefd9,stroke:#b26b00,color:#1d2330
    classDef ext fill:#eef0f4,stroke:#98a2b3,stroke-dasharray:4 3,color:#1d2330
    class agentgraph,rec,ev,jsonl,insp ok
    class bus,otel,prov,fb todo
    class otlp,lf ext
```

- **One source, many projections.** Spans, Langfuse observations and the
  inspector all derive from the same events, so token usage is counted once.
  Only one LLM-level instrumentation may be enabled per process (ADR-0012).
- **Correlation:** `trace_id`/`span_id` are filled from the active span;
  `gen_ai.conversation.id = thread_id`; W3C `traceparent` is injected on every
  peer call.
- **Privacy:** capture defaults to `preview` (redacted) for the local store
  and `NO_CONTENT` for OTLP. Retention is per sink.

## 11. Interoperability and deployment (T6 + T8)

```mermaid
flowchart TB
    subgraph edge["Edge"]
        auth["API keys / OAuth 2.1<br/>(gateway or middleware)"]
    end

    subgraph agentA["Agent container A (one image, N deployments)"]
        contract["Agent Service Contract<br/>/health · /capabilities · /invoke (existing)"]
        a2a["A2A facade · a2a-sdk<br/>/.well-known/agent-card.json · SendMessage · GetTask"]
        mcps["MCP server facade<br/>Streamable HTTP, tools only"]
        oai["OpenAI-compatible<br/>/v1/chat/completions (existing)"]
        core["Agent.invoke (existing)"]
        contract --> core
        a2a --> core
        mcps --> core
        oai --> core
    end

    agentB["Agent container B<br/>(discovers A via card, invokes a skill)"]
    llmgw["LLM gateway / LiteLLM<br/>(model routing, cost)"]
    pg[("Postgres (optional)<br/>checkpoints · store · tasks")]
    otelc["OTel collector (optional)"]

    agentB -->|"GET agent-card · SendMessage<br/>traceparent"| auth --> a2a
    agentB -->|"POST /invoke (legacy path)"| auth --> contract
    core --> llmgw
    core -.-> pg
    core -.-> otelc

    classDef ok fill:#e1f3e8,stroke:#1f8a4c,color:#1d2330
    classDef todo fill:#fbefd9,stroke:#b26b00,color:#1d2330
    classDef ext fill:#eef0f4,stroke:#98a2b3,stroke-dasharray:4 3,color:#1d2330
    class contract,oai,core ok
    class a2a,mcps,auth todo
    class llmgw,pg,otelc ext
```

- **Adapters, not replacements.** A2A and MCP are facades over the same
  `Agent.invoke`. `/invoke` stays for existing consumers, with
  `/.well-known/agent.json` kept as a deprecated alias for one release (B-11).
- **A2A compliance is claimed only after `a2aproject/a2a-tck` passes.** A
  discovery document alone is not compliance (spec v1.0, §3).
- **MCP** server exposure targets spec 2025-11-25 via `mcp<2`, the version
  langchain-mcp-adapters allows. It is stateless and tools-only, with
  `outputSchema`, so moving to the 2026-07-28 stateless model is cheap.
- **Long-running jobs** map to A2A tasks (`GetTask`, `CancelTask`) backed by
  the TaskRepository of diagram 9.
