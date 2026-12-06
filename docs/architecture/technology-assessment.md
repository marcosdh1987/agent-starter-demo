# Technology assessment: observability, visualization, interoperability

Sources were checked on 2026-11-30 (vendor docs, GitHub source and tags,
PyPI). Anything not confirmed in a primary source is marked **unverified**.
The question this answers is narrow: *which optional integrations give this
template better visualization, observability and interoperability without
moving its runtime off LangGraph?*

## Summary of recommendations

1. **Keep LangGraph** as the runtime. Nothing assessed justifies a migration;
   every useful capability is reachable through OTLP or an adapter.
2. **Local first:** the built-in inspector (ADR-0011) covers offline graph and
   run inspection. Studio stays an optional developer convenience.
3. **Vendor-neutral export:** emit OTel GenAI (v0.1.0) spans from the
   execution-event contract through one `TracerProvider` (ADR-0012).
   Langfuse, Phoenix, Jaeger/Tempo and NVIDIA Helix all consume that.
4. **Langfuse:** upgrade 3.14.5 → v4/v5 and simplify the adapter. Hand it the
   shared provider.
5. **NVIDIA:** do not adopt the NeMo Agent Toolkit (deprecated, EOL end of
   2026). Re-evaluate NeMo Relay at 1.0 GA as an optional adapter; Helix is
   already reachable via OTLP.
6. **Interop:** add A2A (`a2a-sdk`) and MCP-server facades over `Agent.invoke`;
   claim A2A only after the conformance kit passes.

## Comparison

| Criterion | LangSmith + Studio | Langfuse | OTel + Jaeger/Tempo | Arize Phoenix | NeMo Relay | NeMo Helix / Studio | Built-in inspector |
|---|---|---|---|---|---|---|---|
| Graph visualization | declared topology (Studio) | agent graph inferred from observations | span waterfall only | span tree (graph view unverified in OSS) | none (library) | span tables; no graph documented | recorded topology + run overlay |
| Live inspection | yes (steps, state, re-run) | near real time | after span end | near real time | hooks, no UI | traces/chat (early) | yes (SSE, replay) |
| Local / on-prem | local server; self-hosted UI is Enterprise | yes (6 components) | yes | yes (1 container) | in-process | local or k8s | yes (in repo) |
| Offline | no (hosted UI) | yes | yes | yes (flag) | likely (unverified) | unverified | yes |
| Framework fit | native | CallbackHandler + OTel | needs instrumentation | OpenInference (`langchain>=1`) | LangChain/LangGraph extras | via OTLP | native (graph stream) |
| Provider independence | yes (vendor backend) | yes | yes | yes | yes | yes (NVIDIA-leaning) | yes |
| Data privacy default | SaaS when tracing on | self-host possible | content off by default | **content on by default** | sanitising middleware | guardrails, PII tools | redacted preview, local files |
| Evaluation | yes | yes | no | yes | no | yes (broad) | no (T7 adds feedback) |
| Licence | MIT CLI; **ELv2 `langgraph-api`**; proprietary UI | MIT core + `/ee` | Apache-2.0 (Tempo AGPL-3.0) | **ELv2** | Apache-2.0 | Apache-2.0 + NGC terms | repo licence |
| Maintenance | low | medium–high self-hosted | low–medium | low | low; beta churn | high | low |
| Integration effort | env vars | low–medium | medium | low | medium | high | done |
| Runtime overhead | unverified | batched async; unverified | batched; unverified | unverified | Rust core; unverified | out of process | sync file append (B-16) |

## Findings by technology

**LangGraph Studio / LangSmith.**
- `langgraph dev` runs locally, and with `LANGSMITH_TRACING=false` "no data
  leaves your local server".
- The Studio UI is served from `smith.langchain.com`, so it is not offline.
  The docs disagree on whether a sign-in is required.
- Self-hosted Studio requires self-hosted LangSmith, which is Enterprise-only.
- `langgraph-api` is **Elastic License 2.0**.
- Safari blocks the hosted UI from reaching `localhost`; the documented
  workaround is `--tunnel`, which this template keeps opt-in.

**Langfuse.**
- The current SDK is v5.2.0 (2026-11-05); the template pins 3.14.5.
- The LangChain handler is `langfuse.langchain.CallbackHandler`. The template's
  first attempt, `langfuse.callback`, is a v2 path.
- The v3 constructor takes `public_key`, `update_trace` and `trace_context`,
  not `secret_key`/`host`.
- v3 registers a global `TracerProvider` if none exists. Pass
  `tracer_provider=` instead (ADR-0012).
- Licence and hosting: MIT core. Self-hosting needs web, worker, Postgres,
  ClickHouse, Redis/Valkey and S3-compatible storage.

**OpenTelemetry GenAI.**
- The conventions moved to `open-telemetry/semantic-conventions-genai` (v0.1.0,
  2026-11-21) and are still in Development.
- `invoke_workflow` is specified for app-defined control flow, naming LangGraph
  `StateGraph` as its example.
- `execute_tool` covers tools, with `gen_ai.tool.call.id`.
- `gen_ai.conversation.id` is set only for real identifiers.
- Content capture is opt-in (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`,
  default `NO_CONTENT`).
- v0.1.0 removed `gen_ai.agent.id` from internal agent spans.

**Arize Phoenix.**
- Version 22.1.0, ELv2. One container: UI and OTLP/HTTP on 6006, gRPC on 4317;
  SQLite or Postgres storage.
- Air-gap flags: `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false` and
  `PHOENIX_TELEMETRY_ENABLED=false`.
- Instrumentation is `openinference-instrumentation-langchain`, which captures
  content by default.
- A good optional local OTLP backend, as long as content capture is turned off.

**NVIDIA.**
- The **NeMo Agent Toolkit** docs (1.9) state verbatim that it is "deprecated
  as of October 2026 and will reach end of life (EOL) by end of year 2026".
- The named successors:
  - **NeMo Relay** for observability and middleware: Apache-2.0, beta, PyPI
    0.11.2, 1.0.0-rc.1 on 2026-11-25. It exports OTLP with a `gen_ai`
    projection and OpenInference, and ships LangChain/LangGraph extras.
  - **NeMo Helix** for evaluation, optimization and hardening: Apache-2.0,
    pre-1.0 (0.10.0). It ingests OTLP traces in GenAI or OpenInference
    conventions.
  - **NeMo Fabric** for running agent harnesses: v0.7.0. LangGraph is not
    listed as a harness, so it is not relevant here.
- **NeMo Studio** is Helix's web UI, described as early development/alpha.
- The migration guide gives no LangGraph-specific advice.
- **Implication:** NVIDIA tooling arrives through OTLP. Revisit Relay at GA,
  and don't migrate anything for it.

**A2A and MCP (interop).**
- **A2A:** spec v1.0.1 (2026-05-26), under the Linux Foundation's Agentic AI
  Foundation. The card is at `/.well-known/agent-card.json` (`agent.json` was
  pre-0.3).
  - Methods: `SendMessage`, `GetTask`, `ListTasks`, `CancelTask`, …
  - Binding: at least one of JSON-RPC, gRPC or HTTP+JSON.
  - Python SDK: `a2a-sdk` 1.4.0 (Apache-2.0).
  - Serving a discovery JSON is **not** compliance.
- **MCP:** the latest spec is 2026-07-28: stateless, `server/discover`, tasks as
  an extension.
  - The pinned `mcp` 1.27.1 implements 2025-11-25.
  - `langchain-mcp-adapters` (latest 0.3.2) still requires `mcp<2`.
  - FastMCP mounts into FastAPI via `streamable_http_app()`.
- **Trace context:** W3C Trace Context is a Recommendation. MCP 2026-07-28
  reserves `traceparent`, `tracestate` and `baggage` in `_meta`. Neither the
  pinned MCP SDK nor the adapters propagate it.

**Scheduling** (input to ADR-0013).

| Option | Version | Licence | Notes |
|---|---|---|---|
| APScheduler 3.11.3 | 3.11.3 | MIT | SQLAlchemy job stores; one scheduler per store |
| APScheduler 4 | 4.0.0a6 | MIT | pre-release, "do NOT use in production" |
| huey | 3.5.4 | MIT | SQLite backend; retries, revoke, locks |
| arq | — | — | Redis only |
| procrastinate | 3.12.0 | MIT | Postgres only; locks, retries, cancel |
| Celery | 5.7 | — | broker required |
| Temporal | 1.37 | MIT | requires a cluster |

## Sources

- LangGraph Studio: https://docs.langchain.com/oss/python/langgraph/studio ;
  local server: https://docs.langchain.com/oss/python/langgraph/local-server
- `langgraph-api` licence and versions: https://pypi.org/project/langgraph-api/ ;
  factory classification: `langgraph_api/_factory_utils.py` (0.13.8, read
  locally)
- Langfuse: https://langfuse.com/integrations/frameworks/langchain ;
  https://langfuse.com/docs/observability/sdk/upgrade-path/python-v3-to-v4 ;
  https://langfuse.com/faq/all/existing-otel-setup ; https://langfuse.com/self-hosting
- OTel GenAI: https://github.com/open-telemetry/semantic-conventions-genai
  (CHANGELOG, `gen-ai-agent-spans.md`, `execute-tool.md`)
- Phoenix: https://github.com/Arize-ai/phoenix ;
  https://www.arize.com/docs/phoenix/self-hosting/configuration
- NVIDIA: https://docs.nvidia.com/nemo/agent-toolkit/1.9/resources/migration-guide.html ;
  https://github.com/NVIDIA/NeMo-Relay ;
  https://docs.nvidia.com/nemo-helix/latest/documentation/home.md ;
  https://docs.nvidia.com/nemo/fabric/about-nemo-fabric/overview
- A2A: https://a2a-protocol.org/latest/specification/ ;
  https://github.com/a2aproject/a2a-python ; https://github.com/a2aproject/a2a-tck
- MCP: https://modelcontextprotocol.io/specification/2026-07-28/changelog ;
  https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization ;
  https://github.com/modelcontextprotocol/python-sdk
- W3C Trace Context: https://www.w3.org/TR/trace-context/
- Scheduling: https://apscheduler.readthedocs.io/en/3.x/userguide.html ;
  https://huey.readthedocs.io/ ; https://procrastinate.readthedocs.io/

## Runtime skills (Agent Skills, Deep Agents, MCP Skills extension)

Assessed on 2026-11-30 in `docs/runtime-skills.md` → Technology assessment.
The short version: every LangChain skills mechanism assumes the `create_agent`
middleware loop, Deep Agents would force the stack upgrade tracked as B-07 and
does not enforce `allowed-tools`, and the MCP Skills extension (SEP-2640) is an
official optional extension whose SDK support is still being built.
**Recommendation: a lightweight loader in the existing StateGraph** (ADR-0014).
