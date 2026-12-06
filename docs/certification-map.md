# Claude Certified Architect — Foundations: repository map

This template doubles as a study laboratory for the **Claude Certified Architect —
Foundations** certification. This page maps every exam objective to the module that
implements it, the notebook section that teaches it, and the test that proves it.

The study material lives in `learning/`, a non-product
package excluded from the wheel for the same reason `skills_sync` is: it is about
the exam, not about building agents. Nothing in the agent code imports it.

The map is kept honest by `tests/test_certification_map.py`: every objective code in
`learning/catalog.py` must appear here, and every module path
referenced here must exist on disk.

## How to use this map

Work by domain, not by scenario. The exam presents four of eight narrative scenarios
at random, but it scores against five weighted domains, and the scenarios reuse the
same underlying knowledge.

- **Short on time?** Read the anti-pattern index below, then run the notebook
  sections marked offline.
- **Preparing properly?** Follow the domains in weight order: D1, then D3 and D4,
  then D2, then D5.

## Exam format

| Parameter | Value |
|---|---|
| Question type | Multiple choice, one correct of four |
| Scoring | 100–1000, passing at **720** |
| Guessing penalty | None — answer every question |
| Scenarios | 4 of 8, selected at random |

## Domains and weights

| Domain | Weight | Notebook |
|---|---|---|
| D1 — Agent architecture and orchestration | **27%** | `D1_AgentArchitecture_Orchestration.ipynb` |
| D2 — Tool design and MCP integration | **18%** | `D2_ToolDesign_MCP.ipynb` |
| D3 — Claude Code configuration and workflows | **20%** | `D3_ClaudeCodeConfiguration.ipynb` |
| D4 — Prompt engineering and structured output | **20%** | `D4_PromptEngineering_StructuredOutput.ipynb` |
| D5 — Context management and reliability | **15%** | `D5_ContextManagement_Reliability.ipynb` |

## The eight scenarios

| # | Scenario | Draws on |
|---|---|---|
| 1 | Customer Support Agent | D1, D2, D5 |
| 2 | Code Generation with Claude Code | D3, D4 |
| 3 | Multi-Agent Research System | D1, D5 |
| 4 | Developer Productivity Tools | D2, D3 |
| 5 | Claude Code for Continuous Integration | D3, D4 |
| 6 | Structured Data Extraction | D4, D5 |
| 7 | Conversational AI Architecture Patterns | D5, D1 |
| 8 | Agentic AI Tools | *(not documented in the public study guide)* |

Scenario 8 is reported by candidates but carries no published content. It is recorded
in `learning/catalog.py` with an empty domain tuple rather than given invented
coverage.

## Domain 1 — Agent architecture and orchestration (27%)

Notebook: [`notebooks/D1_AgentArchitecture_Orchestration.ipynb`](../notebooks/D1_AgentArchitecture_Orchestration.ipynb)

| Code | Objective | Module | Test |
|---|---|---|---|
| D1.1 | Loop driven by `stop_reason`, not an iteration cap | `domain/orchestration/loop.py` | `tests/test_loop_policy.py` |
| D1.2 | Coordinator and subagents (hub-and-spoke) | `domain/orchestration/agents.py` | `tests/test_orchestration.py` |
| D1.3 | Explicit context passing to isolated subagents | `domain/orchestration/agents.py` | `tests/test_orchestration.py` |
| D1.4 | `AgentDefinition` and subagent spawning | `domain/orchestration/agents.py` | `tests/test_orchestration.py` |
| D1.5 | Multi-step enforcement and structured handoff | `domain/policy/escalation.py` | `tests/test_policy.py` |
| D1.6 | Tool-call interception and normalisation | `domain/policy/preconditions.py` | `tests/test_policy.py` |
| D1.7 | Programmatic preconditions | `domain/policy/preconditions.py` | `tests/test_policy.py` |
| D1.8 | Fixed pipelines vs dynamic decomposition | `domain/orchestration/agents.py` | `tests/test_orchestration.py` |
| D1.9 | Session state, resuming and forking | `infrastructure/graph/checkpointing.py`, `infrastructure/conversation.py` | `tests/test_infrastructure_graph.py` |

## Domain 2 — Tool design and MCP integration (18%)

Notebook: [`notebooks/D2_ToolDesign_MCP.ipynb`](../notebooks/D2_ToolDesign_MCP.ipynb)

| Code | Objective | Module | Test |
|---|---|---|---|
| D2.1 | Tool descriptions that disambiguate | `domain/tools/catalog.py`, `infrastructure/tools/wikipedia.py` | `tests/test_tool_catalog.py`, `tests/test_tools.py` |
| D2.2 | Structured MCP errors with `isError` | `domain/tools/errors.py` | `tests/test_tool_errors.py` |
| D2.3 | Error categories and retryability | `domain/tools/errors.py`, `infrastructure/graph/nodes.py` | `tests/test_tool_errors.py`, `tests/test_graph.py` |
| D2.4 | Access failure vs valid empty result | `domain/tools/errors.py` | `tests/test_tool_errors.py` |
| D2.5 | Scoped toolsets per agent | `domain/tools/catalog.py`, `infrastructure/tools/mcp.py` | `tests/test_tool_catalog.py`, `tests/test_mcp.py` |
| D2.6 | `tool_choice`: auto, any, forced | `domain/tools/choice.py`, `infrastructure/graph/nodes.py` | `tests/test_tool_catalog.py`, `tests/test_graph.py` |
| D2.7 | MCP servers at project and user scope | `.mcp.json`, `.mcp.example.json`, `infrastructure/tools/mcp.py` | `tests/test_mcp.py` |
| D2.8 | MCP resources as content catalogues | **not implemented** | — |

## Domain 3 — Claude Code configuration and workflows (20%)

Notebook: [`notebooks/D3_ClaudeCodeConfiguration.ipynb`](../notebooks/D3_ClaudeCodeConfiguration.ipynb)

| Code | Objective | Module | Test |
|---|---|---|---|
| D3.1 | CLAUDE.md hierarchy | `CLAUDE.md` | `tests/test_claude_config.py` |
| D3.2 | `@path` imports | `CLAUDE.md` | `tests/test_claude_config.py` |
| D3.3 | Glob-scoped conditional rules | `.claude/rules/*.md` | `tests/test_claude_config.py` |
| D3.4 | Project and user slash commands | `.claude/commands/` | — |
| D3.5 | Skills with `context: fork` | `.github/skills/certification_audit.md` | `tests/test_claude_config.py` |
| D3.6 | Planning mode vs direct execution | `docs/agentic-workflow.md` | — |
| D3.7 | Headless CI with JSON output | `.github/workflows/claude-review.yml` | `tests/test_claude_config.py` |
| D3.8 | Constraining CI output with a JSON schema | `schemas/review-finding.schema.json` | `tests/test_claude_config.py` |
| D3.9 | Session context isolation for review | `domain/review/passes.py` | `tests/test_batch_and_review.py` |

## Domain 4 — Prompt engineering and structured output (20%)

Notebook: [`notebooks/D4_PromptEngineering_StructuredOutput.ipynb`](../notebooks/D4_PromptEngineering_StructuredOutput.ipynb)

| Code | Objective | Module | Test |
|---|---|---|---|
| D4.1 | Explicit criteria over vague instructions | `domain/review/passes.py` | `tests/test_batch_and_review.py` |
| D4.2 | Few-shot examples for ambiguity | **not implemented** | — |
| D4.3 | Structured output via `tool_use` and JSON Schema | `domain/extraction/schemas.py` | `tests/test_extraction.py` |
| D4.4 | Schemas stop syntax errors, not semantic ones | `domain/extraction/validation.py` | `tests/test_extraction.py` |
| D4.5 | Semantic validation | `domain/extraction/validation.py` | `tests/test_extraction.py` |
| D4.6 | Required, optional, nullable, enum-with-other | `domain/extraction/schemas.py` | `tests/test_extraction.py` |
| D4.7 | Retry with feedback, and when not to | `domain/extraction/validation.py` | `tests/test_extraction.py` |
| D4.8 | `detected_pattern` for false-positive analysis | `domain/review/passes.py` | `tests/test_batch_and_review.py` |
| D4.9 | Calculated vs stated self-detection | `domain/extraction/schemas.py` | `tests/test_extraction.py` |
| D4.10 | Batch processing with `custom_id` | `domain/batch/requests.py` | `tests/test_batch_and_review.py` |
| D4.11 | Independent and multi-pass review | `domain/review/passes.py` | `tests/test_batch_and_review.py` |

## Domain 5 — Context management and reliability (15%)

Notebook: [`notebooks/D5_ContextManagement_Reliability.ipynb`](../notebooks/D5_ContextManagement_Reliability.ipynb)

| Code | Objective | Module | Test |
|---|---|---|---|
| D5.1 | Facts preserved against summarisation | `domain/context/facts.py` | `tests/test_context_shaping.py` |
| D5.2 | Findings first, against lost-in-the-middle | `domain/context/facts.py` | `tests/test_context_shaping.py` |
| D5.3 | Trimming verbose tool output | `domain/context/trimming.py` | `tests/test_context_shaping.py` |
| D5.4 | Escalation triggers and ambiguity | `domain/policy/escalation.py` | `tests/test_policy.py` |
| D5.5 | Coverage annotations in synthesis | `domain/evidence/coverage.py` | `tests/test_evidence.py` |
| D5.6 | Structured subagent error propagation | `domain/orchestration/failure.py` | `tests/test_orchestration.py` |
| D5.7 | Provenance and attributed conflicts | `domain/evidence/provenance.py` | `tests/test_evidence.py` |
| D5.8 | Confidence calibration and human routing | `domain/evidence/confidence.py` | `tests/test_evidence.py` |
| D5.9 | Scratchpad files across context boundaries | `infrastructure/persistence/scratchpad.py` | `tests/test_infrastructure_persistence.py` |

## Known gaps

Two objectives have no module behind them, and the map says so rather than
pointing at something adjacent:

- **D2.8 — MCP resources as content catalogues.** `infrastructure/tools/mcp.py`
  loads MCP *tools*; it does not read MCP *resources*. The distinction is the
  objective, so claiming the tool loader covers it would be false.
- **D4.2 — Few-shot examples for ambiguity.** `domain/prompts/defaults.py` holds
  static system prompts with no few-shot structure.

Both are covered in the notebooks as concepts. Neither has code here.

## Rosetta index

The exam names Anthropic primitives directly; LangChain renames every one of them.
`learning/rosetta.py` holds the mapping as data. Render it with:

```python
from learning.rosetta import render_rosetta
print(render_rosetta())
```

## Anti-pattern index

Each of these is something the exam asks you to recognise as wrong, and each is a
failing test here rather than a paragraph of prose.

| Anti-pattern | Why it is wrong | Where |
|---|---|---|
| Ending an agent loop on an iteration counter | Truncates work mid-task and hides the real termination signal | `domain/orchestration/loop.py` |
| Parsing a structured decision out of free text | `str.startswith("DONE")` cannot express uncertainty or fail loudly | `domain/reflection.py` *(rewritten in phase 2b)* |
| Returning tool errors as prose | Destroys the category, so the caller cannot decide about retrying | `domain/tools/errors.py`, `infrastructure/graph/nodes.py` |
| Treating an empty result as a failure | Makes a correct, answered query look like an outage | `domain/tools/errors.py` |
| Retrying a failure that will repeat identically | A permission or validation error fails the same way every time | `domain/tools/errors.py` |
| Giving one agent 18 tools | Selection reliability degrades with toolset size | `domain/tools/catalog.py` |
| Returning a truncated answer as a complete one | The caller cannot tell half an answer from a whole one | `application/agent_service.py` |
| Keying batch results by position | Results arrive in any order, so position mis-attributes them | `domain/batch/requests.py` |
| Assuming a subagent inherits your context | It starts with only what its prompt contains | `domain/orchestration/agents.py` |
| Filtering review findings by severity while finding them | Measurably lowers recall; filter afterwards | `domain/review/passes.py` |
| Reviewing your own output in the same session | The generating context suppresses disagreement | `domain/review/passes.py` |
| Picking one value when sources conflict | Discards the disagreement the reader needs to see | `domain/evidence/provenance.py` |

## Sources

- Study guide: `~/Documents/trainings/claude-certified-architect/guide_en.md`
- Design spec: `docs/superpowers/specs/2026-07-30-certification-alignment-design.md`
- Provider decision: `docs/adr/0002-anthropic-native-dual-track.md`

Model identifiers age. For live capability and context-window data, query the Models
API (`client.models.list()`) rather than trusting the catalogue in
`domain/model_catalog.py`.
