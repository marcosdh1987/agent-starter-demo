# Implementation Guide (Template as Course)

This guide is organized as a progressive course so the template can be used for delivery and learning.

## Level 0 (10 min): Run the Template

1. `make install`
2. `make run-question`
3. `make run-api`

Goal:
- Confirm local environment and base behavior.

## Level 1 (20 min): Understand the LLM Graph

Read:
- `src/agent_starter_demo/infrastructure/graph/state.py`
- `src/agent_starter_demo/infrastructure/graph/nodes.py`
- `src/agent_starter_demo/infrastructure/graph/builder.py`
- `notebooks/LangChainAgent_UsageTutorial.ipynb`

Exercise:
- Lower `MAX_TOOL_CALLS` in `.env` and observe a run that keeps calling tools
  escalate instead of looping. (`MAX_ITERATIONS` caps a reflection loop, which
  the installed tool-loop graph does not wire.)

## Level 1.5 (20 min): Understand Provider-Agnostic Chains

Read:
- `notebooks/LangChainChain_UsageTutorial.ipynb`
- `docs/langchain-chain-tutorial.md`
- `src/agent_starter_demo/infrastructure/model/llm.py`
- `src/agent_starter_demo/infrastructure/model/embeddings.py`

Exercise:
- Run one provider section end to end and compare how only `AgentConfig` changes while the chain code stays the same.

## Level 2 (30 min): Understand Runtime Tool Loading

Read:
- `src/agent_starter_demo/infrastructure/tools/providers.py`
- `src/agent_starter_demo/infrastructure/tools/mcp.py`
- `interface/api/app.py` lifespan startup

Exercise:
- Enable MCP startup loading and confirm API starts with fallback when disabled.

## Level 3 (45 min): Build a Deterministic Workflow

Read:
- `src/agent_starter_demo/domain/workflows/state.py`
- `src/agent_starter_demo/domain/workflows/actions.py`
- `src/agent_starter_demo/domain/workflows/validators.py`

Exercise:
- Add one new validation step and one new audit event.

## Level 4 (60 min): Integrate Both Patterns

Goal:
- Keep open-ended reasoning in graph nodes.
- Move compliance-critical transitions to workflows.

Suggested architecture:
1. `/chat` for open-ended interaction.
2. Dedicated workflow endpoint for strict payloads.
3. Persist workflow audit events in your storage layer.

## References

- `docs/domain-patterns.md`
- `docs/course-references.md`
- https://docs.langchain.com/

## Building your own agent instead

If you are here to build an agent rather than to follow the course, read
`docs/building-your-agent.md` and start from `examples/minimal_agent.py`.
