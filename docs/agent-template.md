# Agent Template - Implementation Documentation

## Summary

- **Change name**: LangChain/LangGraph Agent Template
- **Date**: 2026-03-04
- **Author**: Copilot

## Scope

### Problem addressed
Transform the base ML Python template into a fully featured, reusable
LangChain/LangGraph agent template that can be:
- Extended quickly to build new agents
- Installed as a pip package
- Deployed as a FastAPI server (including Twilio SMS webhook)
- Run from the CLI

### Files/modules changed / created

| File | Purpose |
|------|---------|
| `pyproject.toml` | Updated package name, added LangChain/LangGraph/FastAPI deps |
| `src/agent_starter_demo/__init__.py` | Package entry point |
| `src/agent_starter_demo/config.py` | Pydantic Settings configuration |
| `src/agent_starter_demo/agent.py` | High-level `Agent` class |
| `src/agent_starter_demo/infrastructure/model/__init__.py` | Model sub-package |
| `src/agent_starter_demo/domain/model_catalog.py` | Declarative chat and embeddings model registry |
| `src/agent_starter_demo/infrastructure/model/llm.py` | Provider-aware LLM factory (`build_llm`) |
| `src/agent_starter_demo/infrastructure/model/embeddings.py` | Provider-aware embeddings factory (`build_embeddings`) |
| `src/agent_starter_demo/infrastructure/graph/__init__.py` | Graph sub-package |
| `src/agent_starter_demo/infrastructure/graph/state.py` | `AgentState` TypedDict |
| `src/agent_starter_demo/infrastructure/graph/nodes.py` | `llm_call`, `execute_tools`, `escalate`, routing functions; also an unwired `reflect` node |
| `src/agent_starter_demo/infrastructure/graph/builder.py` | `build_graph()` factory |
| `src/agent_starter_demo/infrastructure/tools/providers.py` | Default tool provider and the process registry |
| `src/agent_starter_demo/application/ports.py` | PromptRepository, ToolProvider, Tracer, GraphRunner |
| `src/agent_starter_demo/application/agent_service.py` | The agent use case (framework-free) |
| `src/agent_starter_demo/application/tool_registry.py` | Tool resolution precedence |
| `src/agent_starter_demo/domain/reflection.py` | Reflection policy (pure); not wired into the installed graph |
| `src/agent_starter_demo/domain/workflows/` | Deterministic, auditable flows |
| `src/agent_starter_demo/infrastructure/tools/wikipedia.py` | Wikipedia search tool |
| `src/agent_starter_demo/domain/prompts/defaults.py` | Default system/reflection prompts |
| `src/agent_starter_demo/infrastructure/prompts/loader.py` | Langfuse loader with local fallback |
| `src/agent_starter_demo/interface/api/app.py` | FastAPI application (chat + Twilio SMS) |
| `src/agent_starter_demo/interface/cli/main.py` | CLI entry point |
| `Dockerfile.api` | Docker image for the API |
| `.env.example` | Environment variable template |
| `langgraph.json` | LangGraph dev server configuration |
| `tests/test_config.py` | Config unit tests |
| `tests/test_prompts.py` | PromptLoader unit tests |
| `tests/test_tools.py` | Tools unit tests |
| `tests/test_graph.py` | Graph/routing unit tests |
| `tests/test_agent.py` | Agent unit tests |
| `tests/test_api.py` | FastAPI endpoint unit tests |
| `README.md` | Updated project documentation |
| `docs/agent-template.md` | This file |

### Out of scope
- Production LLM integration tests (require OPENAI_API_KEY)
- LangSmith/LangFuse tracing configuration
- Authentication/authorization for the API

## Implementation Details

### Architectural decisions

**Pattern boundary (new)**
- **LLM graph pattern** for open-ended questions and conversational reasoning.
- **Deterministic workflow pattern** for structured, auditable, compliance-focused flows.
- Deterministic workflows are intentionally separated under
   `src/agent_starter_demo/domain/workflows/` and do not depend on graph/LLM modules.

**Module layout**
```
src/agent_starter_demo/
    config.py                  # single config object (Pydantic Settings)
    agent.py                   # composition root and public API
    domain/
        model_catalog.py       # declarative provider/model registry
        prompts/defaults.py    # local prompt templates
        reflection.py          # reflection policy (pure, not wired)
        workflows/             # deterministic, auditable flows
    application/
        agent_service.py       # the agent use case
        ports.py               # protocols the use case depends on
    infrastructure/
        model/llm.py           # provider-aware chat factory
        model/embeddings.py    # provider-aware embeddings factory
        prompts/loader.py      # Langfuse + fallback
        tools/wikipedia.py     # Wikipedia tool (extend here)
        graph/state.py         # AgentState TypedDict
        graph/nodes.py         # llm_call, tools, escalate, routing
        graph/builder.py       # build_graph()
    interface/
        api/app.py             # FastAPI application
        cli/main.py            # CLI entry point
```

**LangGraph topology**

The installed graph is a tool loop without a critic. The authoritative diagram
is generated from the compiled graph: `docs/architecture/agent-graphs.md`.

```
START --> begin_run --> llm_call --> route_after_llm (provider stop reason)
                                         |
                                         +-- tool_use ---------> tools --> llm_call (loop)
                                         +-- pause_turn -------> llm_call (resume)
                                         +-- end_turn ---------> END
                                         +-- max_tokens / refusal /
                                             safety valve -----> escalate --> END
```

A finished turn (`end_turn`) is the answer. A turn cut off at `max_tokens`, a
refusal, or a run stopped by the safety valve (`MAX_TOOL_CALLS`,
`MAX_WALL_CLOCK_SECONDS`) ends in `escalate`, which marks the result
`escalated` so it cannot be presented as complete.

**Reflection pattern (available, not wired)**
The building blocks of a critic loop exist but are not part of the installed
graph: `_build_nodes` also returns a `reflect` node, which evaluates the last
answer with a dedicated critique prompt and responds with:
- `DONE` - the answer is satisfactory; the graph terminates.
- `CONTINUE: <feedback>` - the answer needs work; feedback is appended
  as a `HumanMessage` and the LLM is invoked again.

`route_after_reflect` applies the pure policy in `domain/reflection.py`, with
`max_iterations` (`MAX_ITERATIONS`) as the cap on that loop. Wiring it means
adding the node and two edges in `builder.py`.

**Prompt management**
`PromptLoader` first tries to fetch prompts from Langfuse (when keys are
configured). On any error it silently falls back to the local strings in
`domain/prompts/defaults.py`. This means the agent works in development without
Langfuse and in production with full observability.

### Main code changes

1. **`config.py`** - `AgentConfig(BaseSettings)` now supports unified
   runtime selection for chat and embeddings providers while keeping
   backward compatibility with `OPENAI_MODEL` and `OPENAI_API_KEY`.

2. **`domain/model_catalog.py`, `infrastructure/model/llm.py`,
   `infrastructure/model/embeddings.py`** - The
   runtime now resolves model aliases through a declarative registry and
   dispatches to OpenAI, Ollama, LM Studio, AWS Bedrock, or Google adapters.

3. **`infrastructure/graph/nodes.py`** - All nodes are created inside `_build_nodes()`
   factory function. This avoids module-level LLM instantiation (which
   would require an API key at import time) and makes testing trivial.

4. **`interface/api/app.py`** - FastAPI lifespan context manager initialises the agent
   once on startup and stores it as a module-level variable. The
   `/twilio/sms` endpoint accepts Twilio form-encoded POST and replies in
   TwiML. The API also exposes OpenAI-compatible `/v1/models` and
   `/v1/embeddings` routes backed by the shared registry/factory layer.

### Trade-offs

| Decision | Rationale |
|----------|-----------|
| Factory function for nodes | No side effects at import; easy to mock in tests |
| `add_messages` reducer | Allows any node to append without overwriting history |
| Local prompt fallback | Agent works without Langfuse (dev/test friendliness) |
| Runtime tools resolver + registry | Supports async startup preload and MCP integrations |

## Validation

### Commands executed

```bash
PYTHONPATH=src python -m pytest tests/ -v
python -m ruff check src/ tests/ scripts/
```

### Test result summary
- **37 tests, 37 passed**
- Modules covered: config, prompts, tools, graph (state + routing), agent, API

### Lint/security notes
- `ruff check`: All checks passed (0 errors)
- Prints in `interface/cli/main.py` are intentional CLI output; suppressed with `# noqa: T201`
- No security vulnerabilities found in advisory database check

## Risks and Rollback

| Risk | Mitigation |
|------|-----------|
| LLM API key not set | Config defaults to empty string; `build_llm` passes `None` and lets `langchain-openai` raise a clear error |
| Langfuse unavailable | Prompt loader catches all exceptions and falls back to local defaults |
| Infinite agent loops | The safety valve (`MAX_TOOL_CALLS`, `MAX_WALL_CLOCK_SECONDS`) routes a runaway tool loop to `escalate` |
| Twilio form parsing fails | Endpoint catches all exceptions and returns a user-friendly TwiML message |

## Next Steps

As listed when this change was written (2026-03-04). Two have since been done:
development tooling lives in the `dev` dependency group, and conversation
memory ships through the checkpointer (`CHECKPOINTER`, ADR-0015).

- [x] Add `agent_starter_demo[dev]` extras group (`pytest`, `ruff`, `bandit`)
- [ ] Add more tools (DuckDuckGo search, calculator, date/time)
- [x] Implement conversation memory with `InMemoryCheckpointer` or Redis
- [ ] Add LangSmith tracing as an alternative to Langfuse
- [ ] Add streaming support to the `/chat` endpoint (SSE)
- [ ] Add authentication (API key header) to the FastAPI routes
