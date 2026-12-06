# Design: Align the template with the Claude Certified Architect exam

Status: approved (2026-07-30)
Supersedes: nothing
Related: `docs/course-references.md`, `docs/implementation-guide.md`, `docs/domain-patterns.md`

## Problem

This template is meant to be a study laboratory for the **Claude Certified Architect —
Foundations** certification. It is not one yet.

The exam presents four of eight narrative scenarios at random, but it scores against five
weighted domains: agent architecture and orchestration (27%), Claude Code configuration
and workflows (20%), prompt engineering and structured output (20%), tool design and MCP
integration (18%), and context management and reliability (15%). The passing score is 720
of 1000.

The template covers roughly a quarter of that surface. Worse, in three places it
demonstrates the exact anti-pattern the exam tests:

1. **The agentic loop terminates on an iteration counter.** `MAX_ITERATIONS` drives
   termination through `domain/reflection.should_stop`. The official guide names
   "arbitrary iteration limits as the primary stopping mechanism" an anti-pattern; the
   exam expects control flow driven by `stop_reason` (`"tool_use"` versus `"end_turn"`).
2. **The reflection verdict is parsed from free text.** `domain/reflection.parse_verdict`
   calls `raw.startswith("DONE")`. Objective D4.3 asks how to avoid precisely this:
   `tool_use` with a JSON Schema.
3. **Tool errors are flattened into prose.** `_SafeWikipediaQueryRun._run` catches
   exceptions and returns a friendly string, destroying the error category. Objective
   D2.2 requires structured MCP errors carrying `isError`, `errorCategory`, and
   `isRetryable`.

Two capabilities are absent outright. There is no direct Anthropic provider — Claude is
reachable only through Bedrock via `langchain-aws`. And `build_graph` calls
`graph.compile()` with no arguments, so there is no checkpointer: `thread_id` is set in
the run config but persists nothing, which means no memory, no `--resume`, and no
`fork_session`.

## Goal

Cover all five exam domains with real, importable code; ship five notebooks (one per
domain) that show each Anthropic-native primitive beside its LangChain equivalent; and
turn the repository itself into the artifact that teaches Domain 3. Every anti-pattern
becomes a failing test rather than a paragraph of prose.

## Design decisions

### 1. Dual-track "Rosetta" presentation

The exam names Anthropic primitives directly: `stop_reason`, `tool_choice: "any"`,
`isError`, `custom_id`. LangChain abstracts these and renames them. A learner who only
sees the abstraction cannot answer the question.

Every teaching artifact therefore shows both tracks side by side. This requires adding
`langchain-anthropic` and the `anthropic` SDK, which also fills the missing-provider gap.
A pure `domain/rosetta.py` renders the mapping table; `domain/orchestration/loop.py`
carries the functional core of it — `normalize_stop_reason` maps LangChain's
`finish_reason` onto the Anthropic vocabulary.

Rejected: teaching in LangChain terms only (leaves the learner unable to recognize the
exam's vocabulary) and a separate native-SDK appendix (duplicates effort and hides the
mapping, which is the thing worth learning).

### 2. Five notebooks, one per exam domain

The exam scores by domain, not by scenario, and the eight scenarios reuse the same
underlying knowledge. Domain-shaped notebooks avoid the heavy duplication that
scenario-shaped notebooks would produce. Three scenarios (Code Generation, Developer
Productivity Tools, Claude Code for CI) are pure Claude Code and yield no meaningful
notebook at all.

`docs/certification-map.md` restores the scenario view: it maps each of the eight
scenarios to the domains it draws on and to the notebook sections that cover them.

### 3. Close the gaps in `src/`, not in the notebooks

Notebooks import from `langchain_agent.*` rather than redefining helpers. This is the
difference between study material and a template that is actually better. The capabilities
the exam tests — persistence, orchestration, structured output, error taxonomy — are real
gaps in this template independent of any certification.

### 4. The repository teaches Domain 3

Domain 3 is 20% of the exam and has no LangChain equivalent. The repository already has
`CLAUDE.md`, `.claude/commands/`, `.claude/skills/`, and `.mcp.json`. It gains
`.claude/rules/` with glob-scoped `paths:` frontmatter, `@path` imports, a skill declaring
`context: fork`, and a CI job running `claude -p --output-format json --json-schema`.
Nearly every cell of the D3 notebook reads a file that actually exists in the tree.

## Architecture

The placement rule is the one already in force: **if it imports the framework, it is
infrastructure.** Domain functions take primitives, never `AgentConfig`.

This is not ceremony here. The exam's central distinction in D1.4 — *programmatic
enforcement* (a deterministic guarantee) versus *prompt guidance* (probabilistic
compliance) — is the same line this repository draws between `domain/` and
`infrastructure/`, and `tests/test_architecture_boundaries.py` already enforces it
mechanically. The policy is pure and exhaustively testable; the hook that executes it is
a LangGraph node.

### Domain (stdlib and `pydantic` only)

| Concern | Module | Objectives |
|---|---|---|
| Loop policy driven by `stop_reason`; `SafetyValve` as a circuit breaker | `domain/orchestration/loop.py` | D1.1 |
| `AgentDefinition`, isolated subagent prompts, parallel batch planning | `domain/orchestration/agents.py` | D1.2–D1.4 |
| Structured subagent failure propagation | `domain/orchestration/failure.py` | D5.6 |
| `ErrorCategory`, `ResultStatus`, `ToolResultEnvelope` | `domain/tools/errors.py` | D2.2–D2.4 |
| Tool descriptors, confusable-tool detection, `assess_toolset_size` | `domain/tools/catalog.py` | D2.1, D2.5 |
| `ToolChoice.to_anthropic()` / `.to_openai()` | `domain/tools/choice.py` | D2.6 |
| Preconditions and hook decisions | `domain/policy/preconditions.py` | D1.6–D1.7 |
| Escalation triggers and `UNRELIABLE_PROXIES` | `domain/policy/escalation.py` | D5.4 |
| `needs_more_identifiers` for multiple matches | `domain/policy/disambiguation.py` | D5.4 |
| Claim-to-source provenance; attributed conflicts | `domain/evidence/provenance.py` | D5.7 |
| Confidence thresholds and stratified sampling | `domain/evidence/confidence.py` | D5.8 |
| FULL / PARTIAL coverage annotations | `domain/evidence/coverage.py` | D5.5 |
| Persistent case-facts block; output trimming; finding order | `domain/context/facts.py`, `trimming.py` | D5.1–D5.3 |
| Extraction schemas: required, optional, nullable, enum with `"other"` | `domain/extraction/schemas.py` | D4.3, D4.6 |
| Semantic validation and retry policy | `domain/extraction/validation.py` | D4.5, D4.7–D4.9 |
| Batch request shaping, `custom_id`, `BATCH_CONSTRAINTS` | `domain/batch/requests.py` | D4.10 |
| Multi-pass plan and `assert_independent` | `domain/review/passes.py` | D4.11, D3.9 |
| `paths:` frontmatter parser and `rules_for()` | `domain/claude_config/rules.py` | D3.3 |
| Rosetta table renderer | `domain/rosetta.py` | cross-cutting |
| `ExamDomain`, `Objective`, `SCENARIOS` | `domain/certification.py` | cross-cutting |

`T20` (flake8-print) is active on `src/`, so teaching helpers return strings. The
notebooks print.

### Application (`domain`, `config`, `langchain_core`; Protocols only)

Five new services — extraction, coordinator, review, batch, HITL — plus an extension to
`agent_service` for history, resume, and fork. Each depends on a Protocol, never on a
concrete adapter.

Six new Protocols in `application/ports.py`: `ConversationStore`, `StructuredExtractor`,
`SubagentRunner`, `BatchClient`, `HumanReviewQueue`, `ScratchpadStore`. Each ships with
two implementations — a real adapter and a fake — so none is speculative. Imports stay
under `if TYPE_CHECKING:`, matching the file's current shape.

Four things are deliberately **not** ports, and the module docstring will say why,
following the doctrine already established there:

- **The checkpointer.** Only `build_graph` touches it, and `build_graph` is
  infrastructure. `ConversationStore` is the application-facing view.
- **The hook runner.** The policy is domain; the execution is a LangGraph node. No
  application consumer exists.
- **The MCP client.** Already behind `build_mcp_tools`, which produces LangChain tools —
  covered by the existing `ToolProvider`.
- **A subagent tracer.** The existing `Tracer` port suffices.

### Infrastructure

`graph/checkpointing.py`, `graph/hooks.py` (`GuardedToolNode`), `graph/subagents.py`,
`model/anthropic_native.py` (the native track), `model/structured.py`, `tools/errors.py`,
`tools/scoped.py`, `batch/anthropic_batches.py`, `persistence/scratchpad.py`,
`persistence/review_queue.py`, `conversation.py`.

Network-facing modules take an injected client so the logic is testable with a fake.
`# pragma: no cover` is reserved for the literal client-construction line.

### Changes to existing modules

`pyproject.toml` gains the two Anthropic packages and an optional SQLite-checkpointer
extra. `config.py` splits `SUPPORTED_CHAT_PROVIDERS` from `SUPPORTED_EMBEDDING_PROVIDERS`
with two validators and gains `anthropic_api_key`, `max_tokens`, `max_retries`, and
`checkpointer`. `model_catalog.py` gains native Anthropic specs. `llm.py` gains the
`anthropic` branch plus `max_tokens`, `max_retries`, and `tool_choice`. `builder.py`
accepts an optional checkpointer. `nodes.py` routes on a normalized `stop_reason` and
`reflect` uses structured output. `state.py` gains a `stop_reason` key. `wikipedia.py`
returns a serialized `ToolResultEnvelope`. `agent.py` binds the new ports. The interface
layer stops discarding conversation history and gains session-fork, extraction, and review
endpoints.

`parse_verdict` stays callable. The D4 notebook contrasts it with the structured
replacement, and `pyproject.toml` sets `filterwarnings = ["error::DeprecationWarning:langchain_agent"]`,
so it is deprecated in the docstring only — a `warnings.warn` call would turn every test
touching it into an error.

## Notebooks

Shared conventions: cell 0 carries prerequisites (`make install`; never `uv add`) and a
numbered outline; sections are `## N. Title`; markdown and code alternate roughly one to
one; output is printed and column-aligned; one ASCII or Mermaid diagram per notebook; a
closing "Architecture summary" cell; outputs stripped by `nbstripout`.

Each Rosetta section is a triple: a markdown cell with a two-column
*Anthropic-native | LangChain/LangGraph* table tagged with its objective; a native-track
code cell guarded by `check_anthropic_ready()`, which prints `[SKIPPED] …` rather than
raising; and a LangChain-track cell followed by `render_rosetta(...)`. The
`check_*_ready` / `run_provider_demo` pattern from `LangChainChain_UsageTutorial.ipynb`
is reused as-is, extended with an `anthropic` entry.

| Notebook | Weight | Offline sections |
|---|---|---|
| `D1_AgentArchitecture_Orchestration.ipynb` | 27% | 10 of 12 |
| `D2_ToolDesign_MCP.ipynb` | 18% | 10 of 12 |
| `D3_ClaudeCodeConfiguration.ipynb` | 20% | 12 of 12 |
| `D4_PromptEngineering_StructuredOutput.ipynb` | 20% | 10 of 13 |
| `D5_ContextManagement_Reliability.ipynb` | 15% | 13 of 14 |

Two sections carry disproportionate weight:

- **D4 section 6** runs `InvoiceExtraction.model_validate(payload)`, which passes, then
  `validate_invoice(...)`, which reports `total_mismatch`. Two calls, one lesson: strict
  schemas eliminate syntax errors, not semantic ones.
- **D1 section 6** proves that subagent context is isolated, rather than asserting it —
  `validate_task_is_self_contained` flags a prompt that assumes inherited history.

D5 is roughly 90% offline, making it the strongest notebook for a learner without an API
key.

## Documentation

`docs/certification-map.md` is new: domain weights, the eight scenarios mapped to domains
and notebook sections, a per-domain table of `code | objective | module | notebook § | test`,
a Rosetta index, an anti-pattern index, an offline-versus-key matrix, and study paths of
0.5, 2, and 6 hours.

The map stays honest through a test. `test_certification_map_covers_every_objective`
asserts that every `Objective.code` in `domain/certification.py` appears in the document
and that every module path the document references exists on disk.

Existing documents are updated: `course-references.md` (levels 6–8),
`implementation-guide.md` (levels 5–8), `domain-patterns.md` (a third pattern —
deterministic policy inside a non-deterministic loop — and a correction to the stale
`src/langchain_agent/tools/` path), `api-patterns.md` (session-scoped, extraction, and
human-review endpoint patterns), and `agentic-workflow.md`. Two ADRs record the decisions:
`0002-anthropic-native-dual-track.md` and `0003-stop-reason-driven-agent-loop.md`.

## Testing

`tests/test_architecture_boundaries.py` needs no structural change — `_layer_of` reads
`relative.parts[0]`, so `domain/tools/errors.py` reports layer `domain` and every existing
rule applies unchanged. Three additions: `anthropic` and `langchain_anthropic` join
`FORBIDDEN_THIRD_PARTY` for domain and application; `test_every_package_documents_itself`
requires a docstring on every subpackage `__init__.py`; and
`test_anthropic_sdk_only_appears_in_infrastructure` enforces the dual-track invariant.

The literal `"Import rule"` check stays scoped to the four layers. An import rule is a
property of a layer, not of a subpackage.

Roughly twenty domain test files target 100% coverage. They are stdlib and Pydantic with
no I/O, and they carry the coverage floor. Application tests use fakes only — no keys, no
network. `FakeSubagentRunner` asserts that `run_parallel` was called exactly once with N
tasks, which is what proves single-turn fan-out.

Five existing test files change: `test_models.py` (four `assert_called_once_with` calls
break the moment `max_tokens` is added), `test_tools.py` (the Wikipedia contract),
`test_graph.py`, `test_agent_service.py`, and `test_api.py`.

The coverage floor is never lowered — the comment at `pyproject.toml:209` forbids it. It
rises to 78 in the final phase, once the pure-module mass has landed.

## Phasing

Each phase ends green on `make check` and `make check-sync`, includes a `docs/` change
(CI fails any pull request touching `src/` or `tests/` without one), and is one reviewable
commit.

| # | Phase | Depends on |
|---|---|---|
| 0 | Dependencies, `config.py`, model catalog, Anthropic provider, `llm.py` | — |
| 1 | Domain: loop, tools, rosetta, certification | 0 |
| 2a | Domain: policy, evidence, context | 0 |
| 2b | Domain: extraction, orchestration, batch, review, rules, reflection | 0 |
| 3 | Application: six Protocols and five services | 1, 2a, 2b |
| 4 | Infrastructure: graph, model, tools | 3 |
| 5 | Infrastructure: persistence and batch; interface; composition root | 4 |
| 6 | The repository teaches Domain 3 | — |
| 7 | The five notebooks | 5, 6 |
| 8 | Documentation consolidation; raise the coverage floor to 78 | 7 |

Critical path: 0 → 2b → 3 → 4 → 5 → 7 → 8. Phases 1, 2a, and 2b run in parallel after 0;
phase 6 is independent of `src/` and can run at any time; the five notebooks are
independent of each other.

**Phase 0 is a gate.** Nothing else starts until `make check` is green after `uv lock`. A
`langchain-core` bump surfaces there or nowhere, and every later phase inherits the
resolved environment.

**Phase 6 has a required order**: write `.github/skills/certification_audit.md`, run
`make sync-skills`, *then* hand-edit the `@path` imports into `CLAUDE.md` outside the
`BEGIN/END GENERATED SKILLS` block, verify with `make check-sync`, and commit every
regenerated file together. A skill written directly into `.claude/skills/` is deleted by
the next sync; the source of truth is `.github/skills/`.

## Risks

**A `langchain-core` bump (high likelihood, high blast radius).** `langchain-anthropic`
1.5.3 requires `langchain-core>=1.5.2`; the lock pins 1.4.0. The bump cascades through
nine packages. All pin `<2.0.0`, so it is legal, but the lock diff is large and behavior
can shift mid-project.

**Decision: pin `langchain-anthropic>=1.4.8,<1.5`.** It requires only
`langchain-core>=1.2.19`, which the current lock already satisfies, holding the diff to
about two packages. The cost is owing a follow-up bump, tracked in ADR 0002. Take the
unpinned 1.5.3 instead only if phase 0 shows that 1.4.8 lacks a primitive the notebooks
need; in that case run `make check` immediately after `uv lock` and before writing any new
code, so a regression is attributable to the bump rather than to the work. Either way,
`uv lock` plus `make check` lands as an isolated commit at the head of phase 0.

**`TypedDict` supplies no defaults (high, medium).** Adding `stop_reason` to `AgentState`
and reading it in `route_after_llm` raises `KeyError` unless the initial state seeds it.
Three call sites move together: `agent_service._initial_state`, the `builder.py` docstring
example, and cell 14 of `LangChainAgent_UsageTutorial.ipynb`. Routing reads defensively
via `state.get(...)`.

**`make template-sync` deletes the new skill (medium, medium).** `.github/skills` is in
`governance_paths`. Mitigation: record it in `memory/learnings.md` and add a post-sync
checklist line to `docs/template-sync.md`. If project-local skills become a pattern,
introduce a `.github/skills-project/` directory excluded from `governance_paths`, mirroring
the carve-out that already protects `.github/domain-boundaries.md`.

**The provider-set split (high, medium; easy to miss).** One validator currently guards
both `model_provider` and `embedding_provider`. Adding `"anthropic"` to the shared
frozenset lets `EMBEDDING_PROVIDER=anthropic` validate and then raise `KeyError` from
`DEFAULT_EMBEDDING_MODELS`. Anthropic ships no embeddings API. `SUPPORTED_MODEL_PROVIDERS`
survives as an alias because `tests/test_config.py` imports it.

**SQLite checkpointing pulls a dependency bump (low, low).**
`langgraph-checkpoint-sqlite` 3.1.0 requires `langgraph-checkpoint>=4.1.0`; the lock has
4.0.0. Avoided entirely by defaulting to `InMemorySaver`, which is already locked
transitively and costs nothing. SQLite becomes an optional extra with a graceful
`ImportError`, mirroring `infrastructure/tools/mcp.py`.

Lesser risks, tracked but not blocking: the four `test_models.py` assertions break with
certainty; `make check-sync` drifts if phase 6's order is not followed; `filterwarnings`
traps any attempt to deprecate `parse_verdict` with a warning; mypy strictness on domain
and application forbids bare generics and trips `warn_return_any` on `json.loads`;
coverage requires each module and its tests in the same commit; the Wikipedia contract
change ripples into one existing test file and one existing notebook cell; and model IDs
drift over time, so the map points at `client.models.list()` for live discovery.

## Verification

Per phase:

```bash
make check        # ruff format --check, ruff, bandit, mypy, pytest --cov (floor 75)
make check-sync   # harness drift; mandatory in phase 6
```

End to end, at close:

```bash
# Offline notebook sections run without an API key
uv run jupyter nbconvert --execute --to notebook --stdout notebooks/D5_*.ipynb

# The certification map is in sync with the code
uv run pytest tests/test_certification_map.py -v

# The anti-patterns are tests, not prose
uv run pytest tests/domain/test_extraction_validation.py::test_schema_valid_but_semantically_wrong
uv run pytest tests/test_hooks.py::test_denied_precondition_never_calls_the_tool
uv run pytest tests/application/test_review_service.py::test_self_review_is_rejected

# Sessions actually persist and fork
make run-interactive   # two turns; the second must remember the first

# Headless CI emits schema-conformant JSON
claude -p "Review src/ against .github/domain-boundaries.md" \
  --output-format json --json-schema schemas/review-finding.schema.json
```

## What changed during implementation

This spec records the design as approved. Four things moved while it was being
built, and the sections above still describe the original plan — they are kept as
the historical record rather than rewritten.

| Spec said | Shipped as | Why |
|---|---|---|
| `domain/certification.py`, `domain/rosetta.py`, `domain/claude_config/rules.py` | top-level `learning/catalog.py`, `rosetta.py`, `claude_rules.py` | Anything under `src/` is renamed into a downstream project by `make init`. Excluding it from the wheel was not enough; the study material had to leave the package entirely. |
| `langchain-anthropic 1.4.8` needs `langchain-core>=1.2.19` | it needs `>=1.4.7` | The spec's figure was wrong. The pin still holds — the bump is patch-level rather than the minor-version cascade 1.5.x would have caused. |
| `SUPPORTED_MODEL_PROVIDERS` kept as an alias because `tests/test_config.py` imports it | kept as an alias for API stability | No test imports it. The alias is still right, for a different reason. |
| Coverage floor raised to 78 in the final phase | raised to **88** | The pure-domain modules pulled the aggregate to 92%, so 78 would have left fourteen points of regression uncovered. |

Two additions were made outside this spec, at Marcos's request, once it became
clear the template's primary use is as a base rather than as study material:

- `blueprints/` and `make init TYPE=reflection|tool_loop|minimal`, so a new
  project starts from the agent shape it needs. The blueprints are copied into
  the package and the directory is deleted.
- `make init` now removes the study material — `learning/`, the `D1`–`D5`
  notebooks, `docs/certification-map.md`, this spec, and the tests covering
  them. See `docs/project-init.md`.

## Scope note

Nine phases is a large body of work. A smaller cut carrying most of the value is phases
0, 1, 2a, 2b, and 6: the complete pure domain (four knowledge domains testable at 100%),
the native Anthropic provider, and the repository teaching Domain 3 — without touching the
graph or the API. Phases 3 through 5 turn that into an agent that genuinely orchestrates,
persists, and scales. Phase 7 is the study material itself.
