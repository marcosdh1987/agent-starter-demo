# AS-IS architecture (verified 2026-11-30)

These diagrams describe the code as it is, including the parts that are
broken. Components added by this change (Studio entrypoint, inspector) are
drawn because they now exist; everything proposed lives in `to-be.md`. Known
defects are tagged with their backlog id (`B-nn`, see `backlog.md`).

Legend used throughout: **blue** = this system, **grey** = external, **dashed
border** = optional or off by default, **red text** = verified defect.

## 1. System context

```mermaid
flowchart LR
    dev(["Developer"])
    user(["End user"])
    caller(["Calling program /<br/>peer agent"])

    subgraph sys["Agent service (this repository)"]
        agent["LangGraph agent<br/>CLI · FastAPI · Agent Server"]
    end

    llm["LLM providers<br/>OpenAI · Anthropic · Bedrock · Google<br/>Ollama · LM Studio"]
    wiki["Wikipedia API"]
    lf["Langfuse<br/>(traces, prompts)"]
    mcp["MCP servers"]
    peers["Peer agents<br/>(same contract)"]
    ls["LangSmith Studio UI<br/>(hosted, dev only)"]
    owui["Open WebUI"]
    edo["Observatory collector<br/>delivery-telemetry backend<br/>(not included, opt-in)"]

    dev -->|CLI, make studio| agent
    user --> owui -->|/v1/chat/completions| agent
    user -->|SMS via Twilio| agent
    caller -->|GET /capabilities · POST /invoke| agent
    agent --> llm
    agent --> wiki
    agent -.->|callbacks| lf
    agent -.->|tools| mcp
    agent -.->|POST /invoke| peers
    ls -.->|browser → localhost:2024| agent
    dev -.->|git / AI-session events| edo

    classDef ext fill:#eef0f4,stroke:#98a2b3,color:#1d2330
    classDef opt fill:#eef0f4,stroke:#98a2b3,stroke-dasharray:4 3,color:#1d2330
    classDef me fill:#e3ecfd,stroke:#2f6fed,color:#1d2330
    class llm,wiki,owui ext
    class lf,mcp,peers,ls,edo opt
    class agent me
```

Every external dependency except an LLM provider is optional and off by
default. Langfuse's default host is the cloud (`cloud.langfuse.com`). The
Engineering Delivery Observatory sees how software is *delivered* (git, AI
sessions), never agent runs (ADR-0009).

## 2. Containers and components

```mermaid
flowchart TB
    subgraph procs["Processes"]
        cli["CLI<br/>interface/cli/main.py"]
        api["FastAPI · uvicorn :8008<br/>interface/api/app.py"]
        lgs["LangGraph Agent Server :2024<br/>(dev; make studio)"]
        insp["Inspector :8765<br/>interface/inspector (new)"]
    end

    subgraph core["Agent (one per process)"]
        root["agent.py · Agent<br/>composition root"]
        svc["AgentService<br/>application/agent_service.py"]
        caps["CapabilityRegistry<br/>application/capability_service.py"]
        rec["RecordingGraphRunner<br/>(INSPECTOR_ENABLED)"]
        agentgraph["Compiled StateGraph<br/>infrastructure/graph/{builder,nodes,hooks}"]
        studio["make_graph()<br/>infrastructure/graph/studio.py"]
    end

    subgraph adapters["Infrastructure adapters"]
        llmf["build_llm<br/>model/llm.py"]
        tools["dynamic.py → mcp.py · remote_agent.py<br/>providers.py → wikipedia.py"]
        prompts["PromptLoader<br/>prompts/loader.py"]
        tracer["LangfuseTracer<br/>observability.py"]
        ckpt["Checkpointer<br/>memory | none | sqlite (extra)"]
        conv["LangGraphConversationStore"]
        store[(".inspector/ JSONL")]
    end

    cli --> root
    api --> root
    lgs --> studio --> agentgraph
    root --> caps --> svc
    root --> conv
    svc -->|GraphRunner port| rec --> agentgraph
    svc -.->|inspector off| agentgraph
    svc --> tracer
    agentgraph --> llmf
    agentgraph --> tools
    agentgraph --> prompts
    agentgraph --> ckpt
    rec --> store
    insp --> store

    classDef new fill:#e1f3e8,stroke:#1f8a4c,color:#1d2330
    class insp,rec,studio,store new
```

- The **API and the CLI** share `Agent.manifest()` and `Agent.invoke()`, so the
  two transports cannot advertise different things (ADR-0005).
- The **Agent Server** imports `make_graph`, which builds with the same
  `AgentConfig`, tool loader and `build_graph` but **no checkpointer**. It
  bypasses `AgentService`, so it gets no Langfuse callbacks and no inspector
  recording (ADR-0010).
- **Prompts** are fetched once, at graph build, and silently fall back to
  `domain/prompts/defaults.py` on any error.

## 3. Clean Architecture dependency boundaries

```mermaid
flowchart BT
    domain["domain/<br/>stdlib + pydantic only<br/>loop · reflection (unwired) · tools/errors · policy<br/>service_contract · execution (new)"]
    app["application/<br/>use cases + ports.py (10 Protocols)<br/>AgentService · CapabilityRegistry"]
    infra["infrastructure/<br/>LangGraph · LangChain · Langfuse · httpx · MCP<br/>graph · model · tools · inspector (new)"]
    iface["interface/<br/>FastAPI · CLI · inspector app (new)"]
    root["agent.py<br/>composition root"]
    cfg["config.py<br/>shared kernel"]

    app --> domain
    infra --> app
    infra --> domain
    iface --> infra
    iface --> app
    root --> infra
    root --> app
    app -.-> cfg
    infra -.-> cfg
    iface -.-> cfg

    classDef layer fill:#e3ecfd,stroke:#2f6fed,color:#1d2330
    class domain,app,infra,iface layer
```

Arrows point at what a layer may import. `domain/` may not import `config`.
**Nothing imports `interface/`.** `agent.py` is the only place ports bind to
adapters. The rules are enforced by `tests/test_architecture_boundaries.py`
(AST walk) and ruff `TID251`. The new `domain/execution` package is
stdlib + pydantic; the recorder and store are infrastructure; the viewer is
interface.

## 4. The agent graph

Not drawn here, on purpose: **see `agent-graphs.md`**, which `make graph-export`
generates from `graph.get_graph()` on the compiled graph.
`tests/test_graph_export.py` fails if that file drifts from the code. A
hand-drawn copy is exactly what goes stale.

| Graph | Nodes | Distinctive edges |
|---|---|---|
| Tool loop (installed, `infrastructure/graph/builder.py`) | begin_run, llm_call, tools, escalate | `tools → llm_call`, `llm_call → llm_call` (pause_turn resume), `llm_call → END` on a finished turn, `llm_call → escalate` |

There is no `reflect` node. The parts of a reflection loop exist and are not
wired: `domain/reflection.py`, and the `reflect` node and
`route_after_reflect` that `_build_nodes` returns. Wiring them is one node and
two edges in `builder.py`. `examples/minimal_agent.py` builds a different
shape on the same base: one `answer` node, no tools and no safety valve.

## 5. Invocation sequence (`POST /invoke answer_question`)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant API as FastAPI /invoke
    participant A as Agent
    participant R as CapabilityRegistry
    participant S as AgentService
    participant G as GraphRunner (graph or RecordingGraphRunner)
    participant M as LLM provider
    participant T as Tool node

    C->>API: {capability, arguments, request_id?}
    Note over API: the run executes in the worker thread pool
    API->>A: invoke(CapabilityRequest)
    A->>R: invoke
    R->>S: run(question, thread_id?)
    opt thread_id given
        S->>S: ConversationStore.load(thread)
    end
    S->>S: config = tracer callbacks + configurable.thread_id<br/>(a private run-uuid thread when none was given)
    S->>G: invoke(state, config)
    G->>G: begin_run (zero the safety-valve counters)
    loop until END or escalate
        G->>M: llm_call (system prompt + messages)
        M-->>G: AIMessage + stop_reason
        alt stop_reason = tool_use and valve open
            G->>T: execute (GuardedToolNode if policy)
            T-->>G: ToolMessage(ToolResultEnvelope)
        else end_turn
            G->>G: finished turn is the answer (no critic wired)
        else pause_turn and valve open
            G->>M: llm_call again (resume)
        else max_tokens / refusal / valve tripped
            G->>G: escalate (escalated = true)
        end
    end
    G-->>S: final state
    S->>S: _remember is skipped (the checkpointer stored the turn),<br/>and a private thread is discarded
    S-->>R: AgentRunResult(answer, escalated, stop_reason)
    R-->>API: ToolResultEnvelope
    API-->>C: 200 | 409 | 422 | 503 (status from error_category)
```

## 6. Agent-to-agent communication

```mermaid
sequenceDiagram
    autonumber
    participant Co as Coordinator agent
    participant P as Peer agent (same image)
    participant PM as Peer's model

    Note over Co: startup: PEER_AGENTS_JSON = {name: base_url}
    Co->>P: GET /capabilities
    P-->>Co: manifest {capability_details[]}
    Co->>Co: one StructuredTool per capability: peer__cap<br/>schema = the declared argument names
    Note over Co: during a run, the model picks peer__cap
    Co->>P: POST /invoke {capability, arguments}<br/>no auth · no traceparent · 30 s · no retry
    P->>PM: its own graph run
    PM-->>P: answer
    P-->>Co: ToolResultEnvelope (status from error_category)
    Co->>Co: envelope → ToolMessage → its model
```

Discovery is a static name→URL map; there is no registry. The `/.well-known/agent.json`
document has the same contents as `/capabilities` plus endpoint paths. It is
**not** an A2A AgentCard (no `skills`, `supportedInterfaces` or
`protocolVersion`), and it sits on A2A's pre-0.3 path. Correlation ends at each
process: every agent has its own Langfuse session.

## 7. Persistence and checkpoint lifecycle

```mermaid
flowchart TB
    start(["Agent()"]) --> kind{"CHECKPOINTER"}
    kind -->|none| stateless["no checkpointer<br/>fork() raises, history() = []"]
    kind -->|"memory (default)"| mem["InMemorySaver<br/>per process, lost on restart"]
    kind -->|sqlite| broken["SqliteSaver on an owned connection<br/>(CHECKPOINTER_PATH, sqlite extra)"]

    mem --> run{"run(question, thread_id?)"}
    run -->|no thread_id| shared["thread = run-uuid<br/>private, discarded after the run"]
    run -->|thread_id| load["get_state(thread) → history"]
    load --> invoke["invoke([*history, question])<br/>add_messages appends"]
    shared --> invoke
    invoke --> steps["checkpoint per superstep<br/>(ids visible in the inspector)"]
    steps --> remember["stored once by the checkpointer<br/>(no second append)"]
    remember --> forkq{"fork(thread, n)?"}
    forkq -->|yes| fork["copy first n messages to<br/>thread-fork-xxxxxxxx"]

    studio(["make studio"]) --> lgp[".langgraph_api/ pickles<br/>(server-owned; CHECKPOINTER ignored)"]

    classDef bad fill:#fbe3e5,stroke:#c62f3a,color:#1d2330
```

There is no retention: `InMemorySaver` grows with the process, and nothing
trims or prunes threads.

## 8. Observability architecture

```mermaid
flowchart LR
    subgraph runtime["Agent runtime plane"]
        svc["AgentService<br/>run config"] -->|"callbacks (per invocation)"| cb["Langfuse CallbackHandler<br/>session = process UUID<br/>metadata.question_preview"]
        svc -->|INSPECTOR_ENABLED| rec["RecordingGraphRunner<br/>graph.stream(debug)"]
        rec --> jsonl[(".inspector/ JSONL")]
        jsonl --> ui["make inspector :8765"]
        lgs["Agent Server (Studio)"] -.->|"LANGSMITH_TRACING=true only"| lsm["LangSmith"]
        pl["PromptLoader (at build)"] -.-> lfp["Langfuse prompts"]
    end
    cb -.-> lf["Langfuse server"]

    subgraph delivery["Engineering delivery plane (separate, ADR-0009)"]
        hooks["git hooks · Claude hooks"] --> emitter["observability/ client<br/>schema v4, closed"] --> gw["Observatory collector<br/>(not included, opt-in)"]
    end

    classDef new fill:#e1f3e8,stroke:#1f8a4c,color:#1d2330
    classDef opt fill:#eef0f4,stroke:#98a2b3,stroke-dasharray:4 3,color:#1d2330
    class rec,jsonl,ui new
    class lf,lfp,lsm opt
```

The planes share no code and no data. Runtime gaps that T3 closes: Studio runs
are neither traced nor recorded; the caller's `thread_id` never reaches
Langfuse; no trace context crosses agent boundaries; and there is no
vendor-neutral (OTLP) export.
