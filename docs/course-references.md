# LangChain Learning Map for This Template

This document maps template modules to learning paths in LangChain docs so you can build new features and understand the architecture.

## Learning Path Level 1: Core Concepts

Read first:
- https://docs.langchain.com/
- https://docs.langchain.com/oss/python/langchain/overview

Then inspect in the template:
- `src/langchain_agent/infrastructure/model/llm.py`
- `src/langchain_agent/agent.py`

Focus:
- Model setup
- Agent invocation lifecycle

## Learning Path Level 2: Graph Thinking

Read:
- https://docs.langchain.com/oss/python/langgraph/overview

Then inspect:
- `src/langchain_agent/infrastructure/graph/state.py`
- `src/langchain_agent/infrastructure/graph/nodes.py`
- `src/langchain_agent/infrastructure/graph/builder.py`

Focus:
- State-driven orchestration
- Node routing and loop control

## Learning Path Level 3: Tools and MCP

Read:
- https://docs.langchain.com/oss/python/langchain/tools
- https://docs.langchain.com/oss/python/langchain/mcp

Then inspect:
- `src/langchain_agent/infrastructure/tools/providers.py`
- `src/langchain_agent/infrastructure/tools/wikipedia.py`
- `src/langchain_agent/infrastructure/tools/mcp.py`

Focus:
- Runtime tool resolution
- Async tool preload at startup
- MCP integration points

## Learning Path Level 4: Production APIs and Observability

Read:
- https://docs.langchain.com/oss/python/langchain/observability

Then inspect:
- `interface/api/app.py`
- `src/langchain_agent/infrastructure/observability.py`
- `docs/langfuse-tracing.md`

Focus:
- Startup lifecycle
- Tracing and metadata
- API integration patterns

## Learning Path Level 5: Deterministic Workflows

Read:
- `docs/domain-patterns.md`

Then inspect:
- `src/langchain_agent/domain/workflows/`

Focus:
- Structured state transitions
- Compliance-ready audit trails
- Separation from LLM graph concerns

## Learning Path Level 6: Anthropic-Native Primitives

The exam behind `docs/certification-map.md` names Anthropic primitives directly.
LangChain abstracts and renames each of them, so this level reads both columns.

Read:
- https://platform.claude.com/docs/en/api/messages
- https://platform.claude.com/docs/en/build-with-claude/tool-use
- `docs/adr/0002-anthropic-native-dual-track.md`

Then inspect:
- `src/langchain_agent/domain/model_catalog.py`
- `src/langchain_agent/infrastructure/model/llm.py`

Focus:
- Where a Claude call differs from an OpenAI or Gemini call, and where it does not
- Why the model catalog — not the factory — records that the current Claude
  generation rejects `temperature`
- Provider selection across five chat providers against a single `AgentConfig`

## Learning Path Level 7: Structured Output and Validation

Read:
- https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- `docs/certification-map.md` → Domain 4

Then inspect:
- `src/langchain_agent/domain/extraction/schemas.py`
- `src/langchain_agent/domain/extraction/validation.py`
- `src/langchain_agent/application/extraction_service.py`

Focus:
- Why a strict schema eliminates syntax errors and nothing else
- Extracting a figure twice so a pure function can detect the discrepancy
- When a retry is worth a turn, and when the answer is a human

Notebook: `notebooks/D4_PromptEngineering_StructuredOutput.ipynb`, section 5.

## Learning Path Level 8: Context and Reliability

Read:
- `docs/certification-map.md` → Domain 5

Then inspect:
- `src/langchain_agent/domain/context/`
- `src/langchain_agent/domain/evidence/`
- `src/langchain_agent/domain/orchestration/failure.py`

Focus:
- What survives summarisation, and what has to be kept out of it
- What a coordinator needs to be told when a subagent dies
- Saying which parts of a report are thin, rather than presenting gaps as answers

Notebook: `notebooks/D5_ContextManagement_Reliability.ipynb`.

## Studying for the certification

Levels 6–8 above, `docs/certification-map.md`, the `D1`–`D5` notebooks and the
`learning/` package are **study material for the template repository**.
`make init` removes all of it when you start a project, so if these files are
absent you are in an initialized project — the material is still in the
template.
