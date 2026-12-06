# ADR-0012: Export runtime telemetry through one OpenTelemetry provider

- **Status:** Proposed
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** ADR-0011 (the event contract); `docs/architecture/roadmap.md` T3;
  `docs/architecture/technology-assessment.md`; ADR-0009 (delivery telemetry
  is a separate plane)

## Context

Runtime tracing today is one Langfuse `CallbackHandler`, attached per
invocation by `AgentService` (`infrastructure/observability.py`). Sources
checked 2026-11-30 found:

- **The adapter only works through its fallbacks.** On the pinned
  `langfuse 3.14.5`, the first import path (`langfuse.callback`) is a v2 path,
  and the first constructor call passes `secret_key`/`host`, which v3 does not
  accept. The `public_key`-only fallback works because the module writes the
  keys into `os.environ` first. The current SDK is v5.2.
- **Langfuse v3 claims the global `TracerProvider`** when none is set. An OTLP
  exporter registered afterwards is silently ignored ("Overriding of current
  TracerProvider is not allowed"). Langfuse v3 also forwards every span on that
  provider.
- **The OTel GenAI semantic conventions** moved to
  `open-telemetry/semantic-conventions-genai` (v0.1.0, 2026-11-21) and are still
  in Development. They name `invoke_workflow` for application-defined control
  flow, with LangGraph's `StateGraph` as the example; `execute_tool` for tools;
  and `gen_ai.conversation.id` only for a real identifier, such as a
  `thread_id`. Content capture is off by default.
- **Correlation stops at the process boundary.** Peer-agent calls carry no
  `traceparent`, the Langfuse session is the process-wide agent UUID, and the
  caller's `thread_id` is never sent.

## Decision (proposed)

1. **The composition root owns one `TracerProvider`.** Langfuse receives it
   (`Langfuse(tracer_provider=...)`), and any OTLP exporter is added to the same
   provider. Nothing may claim the global provider implicitly.
2. **ExecutionEvents are the source and spans are a projection.** An
   `OtelEventSink` maps ADR-0011 events onto GenAI v0.1.0 names: a run becomes
   `invoke_workflow {agent}`, a node an internal span, a tool `execute_tool
   {tool}`, and a model response is a chat span only where no LLM
   instrumentation already produced one. The semconv version is pinned in code.
3. **One LLM-level instrumentation per process.** The Langfuse handler,
   OpenInference and NeMo Relay each record model calls. Enabling two
   double-counts tokens, so configuration validation refuses the combination.
4. **Propagation.** The peer-agent HTTP client injects W3C `traceparent` and
   `tracestate` headers (and MCP `_meta`, once the SDK supports it), and the
   API extracts them. Baggage carries no personal data.
5. **Failure isolation.** Export goes through a bounded queue drained by a
   background worker. On overflow the event is dropped, counted, and the count
   is reported on the run's final event. Export never blocks or fails a run.
6. **Privacy defaults.** No content capture by default: `INSPECTOR_CAPTURE` and
   the OTel content flag are independent, and both default to the safe value.
   Retention belongs to the backend.

## Consequences

- One instrumentation path serves the inspector, Langfuse, Phoenix, Jaeger and
  NVIDIA Helix (which ingests OTLP GenAI). Choosing a backend becomes
  configuration, not code.
- It requires the Langfuse upgrade (backlog B-08) and a small application-layer
  change so the service can pass `run_id`/`thread_id` to the tracer.
- **Risk:** GenAI conventions are pre-stable. Pinning the version in one module
  contains the churn.

## Alternatives considered

- **Keep Langfuse callbacks only.** No vendor-neutral export, no cross-agent
  correlation, and Studio runs stay invisible.
- **LangSmith OTEL mode** (`LANGSMITH_OTEL_ENABLED`). Its documented example
  registers a global provider (the same conflict), and it ties the format to
  one vendor's SDK.
- **NeMo Relay as the instrumentation layer.** Promising (Apache-2.0, OTLP with
  a `gen_ai` projection), but in beta (1.0.0-rc.1, 2026-11-25). Revisit at GA
  as an optional adapter.
