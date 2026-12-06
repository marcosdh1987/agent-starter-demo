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
| `src/langchain_agent/__init__.py` | Package entry point |
| `src/langchain_agent/config.py` | Pydantic Settings configuration |
| `src/langchain_agent/agent.py` | High-level `Agent` class |
| `src/langchain_agent/infrastructure/model/__init__.py` | Model sub-package |
| `src/langchain_agent/domain/model_catalog.py` | Declarative chat and embeddings model registry |
| `src/langchain_agent/infrastructure/model/llm.py` | Provider-aware LLM factory (`build_llm`) |
| `src/langchain_agent/infrastructure/model/embeddings.py` | Provider-aware embeddings factory (`build_embeddings`) |
| `src/langchain_agent/infrastructure/graph/__init__.py` | Graph sub-package |
| `src/langchain_agent/infrastructure/graph/state.py` | `AgentState` TypedDict |
| `src/langchain_agent/infrastructure/graph/nodes.py` | `llm_call`, `reflect`, routing functions |
| `src/langchain_agent/infrastructure/graph/builder.py` | `build_graph()` factory |
| `src/langchain_agent/infrastructure/tools/providers.py` | Default tool provider and the process registry |
| `src/langchain_agent/application/ports.py` | PromptRepository, ToolProvider, Tracer, GraphRunner |
| `src/langchain_agent/application/agent_service.py` | The agent use case (framework-free) |
| `src/langchain_agent/application/tool_registry.py` | Tool resolution precedence |
| `src/langchain_agent/domain/reflection.py` | Reflection policy (pure) |
| `src/langchain_agent/domain/workflows/` | Deterministic, auditable flows |
| `src/langchain_agent/infrastructure/tools/wikipedia.py` | Wikipedia search tool |
| `src/langchain_agent/domain/prompts/defaults.py` | Default system/reflection prompts |
| `src/langchain_agent/infrastructure/prompts/loader.py` | Langfuse loader with local fallback |
| `src/langchain_agent/interface/api/app.py` | FastAPI application (chat + Twilio SMS) |
| `src/langchain_agent/interface/cli/main.py` | CLI entry point |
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
   `src/langchain_agent/domain/workflows/` and do not depend on graph/LLM modules.

**Module layout**
```
src/langchain_agent/
    config.py          # single config object (Pydantic Settings)
    agent.py           # thin public API wrapper
   model/catalog.py   # declarative provider/model registry
   model/llm.py       # provider-aware chat factory
   model/embeddings.py # provider-aware embeddings factory
    prompts/
        defaults.py    # local prompt templates
        loader.py      # Langfuse + fallback
    tools/
        wikipedia.py   # Wikipedia tool (extend here)
    graph/
        state.py       # AgentState TypedDict
        nodes.py       # llm_call, reflect, routing
        builder.py     # build_graph()
```

**LangGraph topology**
```
START
  |
  v
llm_call --> route_after_llm --> [tool_calls?] --> tools --> llm_call (loop)
                     |
                     v
                  reflect --> route_after_reflect --> [DONE?] --> END
                                       |
                                       v
                                 [CONTINUE + iter < max] --> llm_call (loop)
```

**Reflection pattern**
After the LLM produces an answer (without tool calls), a separate
`reflect` node evaluates it using a dedicated critique prompt.
The reflection LLM responds with:
- `DONE` - the answer is satisfactory; the graph terminates.
- `CONTINUE: <feedback>` - the answer needs work; feedback is appended
  as a `HumanMessage` and the LLM is invoked again.

A `max_iterations` guard prevents infinite loops.

**Prompt management**
`PromptLoader` first tries to fetch prompts from Langfuse (when keys are
configured). On any error it silently falls back to the local strings in
`prompts/defaults.py`. This means the agent works in development without
Langfuse and in production with full observability.

### Main code changes

1. **`config.py`** - `AgentConfig(BaseSettings)` now supports unified
   runtime selection for chat and embeddings providers while keeping
   backward compatibility with `OPENAI_MODEL` and `OPENAI_API_KEY`.

2. **`model/catalog.py`, `model/llm.py`, `model/embeddings.py`** - The
   runtime now resolves model aliases through a declarative registry and
   dispatches to OpenAI, Ollama, LM Studio, AWS Bedrock, or Google adapters.

3. **`graph/nodes.py`** - All nodes are created inside `_build_nodes()`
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
| Infinite agent loops | `max_iterations` guard in `route_after_reflect` |
| Twilio form parsing fails | Endpoint catches all exceptions and returns a user-friendly TwiML message |

## Next Steps

- [ ] Add `langchain_agent[dev]` extras group (`pytest`, `ruff`, `bandit`)
- [ ] Add more tools (DuckDuckGo search, calculator, date/time)
- [ ] Implement conversation memory with `InMemoryCheckpointer` or Redis
- [ ] Add LangSmith tracing as an alternative to Langfuse
- [ ] Add streaming support to the `/chat` endpoint (SSE)
- [ ] Add authentication (API key header) to the FastAPI routes
