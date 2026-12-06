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
- `src/langchain_agent/infrastructure/graph/state.py`
- `src/langchain_agent/infrastructure/graph/nodes.py`
- `src/langchain_agent/infrastructure/graph/builder.py`
- `notebooks/LangChainAgent_UsageTutorial.ipynb`

Exercise:
- Change `max_iterations` in config and observe loop behavior.

## Level 1.5 (20 min): Understand Provider-Agnostic Chains

Read:
- `notebooks/LangChainChain_UsageTutorial.ipynb`
- `docs/langchain-chain-tutorial.md`
- `src/langchain_agent/infrastructure/model/llm.py`
- `src/langchain_agent/infrastructure/model/embeddings.py`

Exercise:
- Run one provider section end to end and compare how only `AgentConfig` changes while the chain code stays the same.

## Level 2 (30 min): Understand Runtime Tool Loading

Read:
- `src/langchain_agent/infrastructure/tools/providers.py`
- `src/langchain_agent/infrastructure/tools/mcp.py`
- `interface/api/app.py` lifespan startup

Exercise:
- Enable MCP startup loading and confirm API starts with fallback when disabled.

## Level 3 (45 min): Build a Deterministic Workflow

Read:
- `src/langchain_agent/domain/workflows/state.py`
- `src/langchain_agent/domain/workflows/actions.py`
- `src/langchain_agent/domain/workflows/validators.py`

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

## Level 5: The certification track (optional, ~6 hours)

The template doubles as a study laboratory for the Claude Certified Architect —
Foundations exam. Five notebooks, one per scored domain, weighted the way the
exam is:

| Notebook | Domain | Weight | Offline sections |
|---|---|---|---|
| `D1_AgentArchitecture_Orchestration.ipynb` | Agent architecture | 27% | 12 of 14 |
| `D2_ToolDesign_MCP.ipynb` | Tool design and MCP | 18% | 12 of 13 |
| `D3_ClaudeCodeConfiguration.ipynb` | Claude Code config | 20% | all |
| `D4_PromptEngineering_StructuredOutput.ipynb` | Structured output | 20% | 13 of 14 |
| `D5_ContextManagement_Reliability.ipynb` | Context and reliability | 15% | 15 of 16 |

Work by domain rather than by scenario: the exam presents four of eight
narrative scenarios at random, but it scores against the five domains, and the
scenarios reuse the same underlying knowledge.

Start with `docs/certification-map.md`.

## Building your own agent instead

If you are here to build agents rather than to study, read
`docs/building-your-agent.md` and start from `examples/minimal_agent.py`.
