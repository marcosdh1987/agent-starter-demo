---
name: create_mle_agent_package
description: Use when designing a reusable pip-installable MLE agent package with governed scaffolding, runtime adapters, and validation plans.
---

# Skill: create_mle_agent_package

## Purpose

Generate a reusable, pip-installable MLE agent package aligned with this repository governance, suitable for FastAPI, serverless runtimes, CLI, or chatbot adapters.

When `prediction_type` is `llm` or `hybrid`, default to a provider-agnostic LangChain-style architecture where model selection is driven by a model catalog and a `model_core` selector instead of hard-coding OpenAI, Google, Ollama, or other vendors inside chains, workflows, or business logic.

This skill produces a deterministic specification and file plan only. It must not generate full business implementation when the request scope is only package scaffolding/specification.

## Governance References (Mandatory)

- `.github/architecture.md`
- `.github/standards.md`
- `.github/domain-boundaries.md`
- `.github/automation.md`

## Required Input

- `agent_name` (string, snake_case package name).
- `prediction_type` (enum: `classification` | `regression` | `llm` | `hybrid`).
- `runtime_target` (enum: `fastapi` | `lambda` | `cloud_function` | `cli` | `hybrid`).
- `include_chat_adapter` (boolean).
- `include_data_endpoint` (boolean).
- `include_healthcheck` (boolean).
- `enabled_model_providers` (list of enum: `openai` | `google` | `ollama` | `lmstudio` | `bedrock`).
- `default_model_core` (string, optional; canonical provider-agnostic model selector such as `qwen3:8b` or `gemini-2.5-flash`).
- `include_embeddings_factory` (boolean, default `true` when `prediction_type` is `llm` or `hybrid`).
- `include_chain_factory` (boolean, default `true` when `prediction_type` is `llm` or `hybrid`).
- `include_workflow_scaffold` (boolean, default `true` when `prediction_type` is `llm` or `hybrid`).
- `tool_names` (list of snake_case tool names the agent exposes; empty when the agent calls no tools).
- `tool_descriptors` (optional map from each `tool_names` entry to its `summary`, `when_to_use`, `boundaries`, `input_format`, `examples`, and the `failure_categories` it can return; when absent the generator drafts them and marks them `DRAFT` in the report).
- `accept_toolset_size` (boolean, default `false`; explicit override for a toolset above the reliable-selection threshold).
- `include_mcp_tools` (boolean, default `false`).
- `include_policy_engine` (boolean, default `false`; generate the precondition seam that makes a rule binding rather than advisory).

### Input Coherence (Resolve Before Emitting)

Flags depend on other flags. Resolve these first and `FAIL` on a contradiction rather
than emitting a module whose dependencies were never generated:

- Tools are executed by the graph, and no graph is generated outside `llm`/`hybrid`. So
  non-empty `tool_names`, `include_mcp_tools`, and `include_policy_engine` each require
  `prediction_type` in `{llm, hybrid}`.
- `include_embeddings_factory`, `include_chain_factory` and `include_workflow_scaffold`
  require `prediction_type` in `{llm, hybrid}`: each depends on `domain/model_catalog.py`
  or `build_llm()`, which only that branch generates.
- `include_mcp_tools=true` **implies** the tool-contract artifacts even when `tool_names`
  is empty — an MCP tool is still a tool, and §4's error handler needs the envelope.
- `include_policy_engine=true` **implies** the tool-contract artifacts: a refusal is
  rendered with the taxonomy in `domain/tools/errors.py`.

## Output Format

- `package_name`: resolved from `agent_name`.
- `runtime_profile`: resolved from `runtime_target`.
- `artifact_tree`: ordered list of paths to create.
- `constraints_report`: pass/fail checklist for architecture and standards.
- `test_plan`: minimal deterministic unit test list.
- `runbook`: install/run/test commands.
- `provider_strategy`: catalog-driven summary of enabled providers, default `model_core`, and fallback behavior.
- `tool_contract_report`: per tool, its descriptor fields (flagged `DRAFT` when not supplied as input) and the failure categories it can return; plus the toolset-size assessment and any confusable pairs.
- `usage_examples`: minimal deterministic examples for LLM creation, chain creation, and workflow creation when `prediction_type` is `llm` or `hybrid`.

### Required Artifact Tree

The tree is layered, not flat. `.github/domain-boundaries.md` states the rule it
enforces: **if it imports the framework, it is infrastructure.** A package whose
`graph/` or `model/` sits at the package root has no boundary left to enforce.

Every generated directory under `src/` also gets an `__init__.py`; the lists below
name only the modules that carry content.

Always include, in this order:

- `src/{agent_name}/agent.py` (composition root: the only module allowed to bind protocols to concrete adapters)
- `src/{agent_name}/config.py` (shared kernel: every layer except `domain/` may import it; it imports nothing from the package)
- `src/{agent_name}/application/agent_service.py`
- `src/{agent_name}/application/ports.py`
- `src/{agent_name}/infrastructure/observability.py`
- `tests/test_{agent_name}_config.py`
- `docs/{agent_name}-implementation.md`

Conditional on `prediction_type` in `{llm, hybrid}`:

- `src/{agent_name}/domain/model_catalog.py`
- `src/{agent_name}/domain/orchestration/loop.py`
- `src/{agent_name}/domain/prompts/defaults.py`
- `src/{agent_name}/infrastructure/graph/builder.py`
- `src/{agent_name}/infrastructure/graph/nodes.py`
- `src/{agent_name}/infrastructure/graph/state.py`
- `src/{agent_name}/infrastructure/model/llm.py`
- `src/{agent_name}/infrastructure/model/readiness.py`
- `src/{agent_name}/infrastructure/prompts/loader.py`
- `tests/test_{agent_name}_catalog.py`
- `tests/test_{agent_name}_graph.py`
- `tests/test_{agent_name}_llm_factory.py`
- `tests/test_{agent_name}_loop.py`

Conditional on `prediction_type` in `{classification, regression, hybrid}`:

- `src/{agent_name}/infrastructure/model/predictor.py`
- `tests/test_{agent_name}_predictor.py`

Other conditional artifacts:

- `src/{agent_name}/domain/tools/catalog.py`, `.../domain/tools/choice.py`, `.../domain/tools/errors.py`, and one module per entry in `tool_names` under `src/{agent_name}/infrastructure/tools/` — when tool artifacts are required (see Input Coherence); plus `tests/test_{agent_name}_tools.py`.
- `src/{agent_name}/infrastructure/tools/mcp.py` — when `include_mcp_tools=true`; plus `tests/test_{agent_name}_mcp.py`.
- `src/{agent_name}/domain/policy/preconditions.py` and `src/{agent_name}/infrastructure/graph/hooks.py` — when `include_policy_engine=true`; plus `tests/test_{agent_name}_policy.py`.
- `src/{agent_name}/interface/api/app.py` and `.../interface/api/schemas.py` — when `runtime_target` includes `fastapi`; plus `tests/test_{agent_name}_api.py`.
- `src/{agent_name}/interface/cli/main.py` — when `runtime_target` includes `cli`.
- Adapter module(s) under `src/{agent_name}/interface/adapters/` — only when requested by runtime flags.
- Chat adapter module — only when `include_chat_adapter=true`.
- Data endpoint schema/router — only when `include_data_endpoint=true` and runtime includes `fastapi`.
- Healthcheck endpoint — only when `include_healthcheck=true` and runtime includes `fastapi`.
- `src/{agent_name}/infrastructure/model/embeddings.py` — when `include_embeddings_factory=true`.
- `src/{agent_name}/infrastructure/chains/factory.py` — when `include_chain_factory=true`; plus `tests/test_{agent_name}_chains.py`.
- `src/{agent_name}/infrastructure/workflows/builder.py` — when `include_workflow_scaffold=true`; plus `tests/test_{agent_name}_workflows.py`.

Chains and orchestration builders assemble framework runnables, so they are
infrastructure. `domain/workflows/` is reserved for the *other* pattern named in
`.github/domain-boundaries.md`: deterministic, auditable flows built from pure
functions over primitives, with no LLM, no network, and no dependency on the model
factories. Generate that only when the caller asks for it, and never give it `config`.

## Provider-Agnostic LLM Pattern (Mandatory For `llm` And `hybrid`)

1. `config.py`
   - Pydantic settings with normalized provider validation.
   - Canonical `model_core`-style selector support.
   - Resolved properties such as `active_model_provider`, `active_model_name`, and embedding equivalents.
2. `domain/model_catalog.py`
   - Declarative `ModelSpec`-style registry for chat and embedding models, and resolvers mapping aliases or provider-native IDs onto stable specs.
   - Pure data and pure functions: it names models, it does not build them, so it stays testable without a network or an SDK.
   - Carries per-model capability flags — at minimum whether the model accepts sampling parameters, since that is a property of the model and changes as models ship. Branching on a model ID anywhere else rots silently.
3. `infrastructure/model/readiness.py`
   - Readiness helpers such as `config_from_model_core()` and `check_provider_ready()`.
   - Must distinguish *missing credentials* and *unreachable local endpoint* from a valid configuration, without coupling the package to one vendor.
4. `infrastructure/model/llm.py`
   - `build_llm(config)` provider factory with lazy, provider-specific imports isolated inside the factory.
5. `infrastructure/chains/factory.py` when enabled
   - `build_chain(config, ...)` depending on `build_llm()` and prompts, never on a vendor SDK directly.
6. `infrastructure/workflows/builder.py` when enabled
   - `build_workflow(config, ...)`, switchable across enabled `model_core` targets without changing assembly logic.

The design goal is to let a caller enable a model through a single selector and reuse the same chain or workflow shape regardless of whether the runtime uses OpenAI, Google, Bedrock, Ollama, or LM Studio-compatible endpoints.

## Tool Contract (Mandatory When `tool_names` Is Non-Empty)

A tool's description is the mechanism the model uses to choose. A tool that reports
failure as prose destroys the one thing the caller needs in order to recover.

### 1. Descriptions are generated from a descriptor

`domain/tools/catalog.py` defines a `ToolDescriptor`-style value object with `name`,
`summary`, `when_to_use`, `boundaries`, `input_format`, `examples`. Each tool's
model-facing `description` is **rendered from its descriptor** — never hand-written at
the call site, never left as a library default.

- Declare `boundaries` and `input_format` **without defaults**, so an incomplete
  descriptor cannot be constructed. `boundaries` states what the tool is not for and
  names the sibling to use instead ("Do NOT use for order lookups — use
  `lookup_order`"); it is what separates a tool from its near-neighbour. (This is
  deliberately stricter than this repository's own `ToolDescriptor`, which defaults both
  to `""` and omits the empty sections when rendering — a default that lets the field
  most worth filling go missing quietly.)
- `input_format` states the accepted shape including identifier formats
  (`order_id: string, format #NNNNN`).
- Names must be specific: `analyze_content` is ambiguous, `extract_web_results` is not.
- Scope beats breadth: prefer a constrained tool over a generic one (`load_document`
  that validates document URLs, never a bare `fetch_url`). Least privilege applies to
  tool design, and a narrow tool is easier to describe.

### 2. Every tool result is a structured envelope

`domain/tools/errors.py` defines the taxonomy and the envelope, using these exact
category names:

| Category | Retryable | Recovery the caller should take |
|---|---|---|
| `transient` | yes | retry, honouring `retry_after_seconds` when present |
| `validation` | no | fix the arguments and resubmit |
| `business` | no | a policy refused it; escalate, do not retry |
| `permission` | no | obtain different credentials; do not retry |

The module must **enforce** these, not merely document them:

- Retryability is derived from the category, never asserted independently; a validator
  rejects an envelope whose flag contradicts its category.
- Three outcomes, not two: `ok`, `empty`, `error`. A query that ran and matched nothing
  is a success — collapsing it into `error` makes the model retry a question that is
  already answered.
- A retry delay may accompany only a retryable failure.
- Every failure carries what was attempted and a message including the recovery
  guidance for its category.
- Provide an MCP rendering (`isError` plus structured detail under `_meta`) so one
  envelope serves a direct caller and an MCP client.

### 3. One exception mapper, shared

A single `categorise_exception(exc, *, default)` in `domain/tools/errors.py`, and every
adapter that turns an exception into an envelope delegates to it. Two adapters
disagreeing about what a `TimeoutError` means is a defect no type checker will catch.

- Callers pass the `default` that suits what they wrap: `transient` for a
  network-backed tool, a non-retryable default for an orchestrator judging unknown
  failures.
- `json.JSONDecodeError` subclasses `ValueError`: a malformed *response* is transient, a
  malformed *argument* is validation. Catch the former before delegating.

### 4. No free-text error path may remain

Tools validate their own input before doing work and return `validation` on bad input.
The node that executes tools is constructed with an error handler that renders any
escaped exception as an envelope; a framework default that stringifies exceptions into
prose reintroduces exactly what this contract removes. That handler is the safety net
for tools that raise — including MCP-loaded ones — not the primary path.

### 5. Toolset size is a generation-time check

Selection reliability degrades as a toolset grows. Assess `len(tool_names)` on three
bands and report the result:

| Tools | Assessment |
|---|---|
| ≤ 5 | good |
| 6–9 | strained |
| ≥ 10 | degraded |

Above `good`, state the remedy rather than proceeding silently — split by role (4–5
tools each), consolidate near-duplicates behind one parameterized tool with an enum
selector, or constrain over-broad tools.

Also flag confusable pairs: any two tools whose `summary` + `when_to_use` word sets
(words longer than three characters, lowercased) have a Jaccard overlap of 0.5 or
more. Overlapping descriptions mean the model is choosing on wording, not meaning.

### 6. `tool_choice` is available and provider-correct

`domain/tools/choice.py` holds a provider-agnostic value object (`auto`, `any`,
`required`/forced, `none`); serialisation happens where the tools are bound. `auto` is
the default; `any` guarantees a tool call when a pipeline depends on structured output;
forced selection enforces a mandatory first step.

Providers disagree on the wire format, and the difference is not cosmetic: one rejects
another's shape outright, and at least one **accepts and silently discards**
`tool_choice`. Where the guarantee cannot be honoured, raise — a caller told "yes" and
handed a free-form answer is worse off than one told "no".

### 7. MCP tools (`include_mcp_tools=true`)

- **Server boundaries are invisible to the model.** Every connected server's tools
  arrive as one flat list, so a second server does not partition anything — it
  lengthens the list. Provide an allow-list setting; it is the only place that list can
  be scoped back to a reliable size.
- A server is a network dependency: bound discovery with a timeout, and let an
  unreachable server degrade to "no MCP tools" unless a fail-fast flag says otherwise.
  Every runtime entry point must honour that flag **identically**.
- Server definitions come from configuration, never committed literals; credentials
  resolve from the environment.
- MCP tool results are **not** your envelopes — the contract in §2 covers tools this
  package writes. Say so in the generated docs: a server that reports failure in prose
  stays prose.

## Loop and Termination Contract (Mandatory When `prediction_type` Is `llm` Or `hybrid`)

`domain/orchestration/loop.py` owns termination as a pure function of the provider's own
stop reason.

- **An iteration counter is not a stop condition.** It cannot distinguish "the model
  finished" from "the model was cut off", so a run that hits the cap returns partial
  work as though it were an answer. Generate it as a circuit breaker and say so.
- Normalise every provider spelling — `stop`/`end_turn`, `length`/`max_tokens`,
  `tool_calls`/`tool_use`, `content_filter`/`refusal`, `stop_sequence`, `pause_turn` —
  onto one enum, and make the stop-reason → action mapping **total** so a new member
  cannot fall through to a default. Unknown or missing normalises to "finished": a loop
  that cannot classify why it stopped should stop, not spin.
- `max_tokens` and `refusal` route to a terminal escalation node, never to a critic or a
  retry. `stop_sequence` is a *finished* turn — the caller's own sequence fired — so it
  ends the run like `end_turn`, not like a fault.
- **Every action the mapping can return must have a real branch.** An action mapped to
  nothing is a silent no-op: if `pause_turn` means resume, wire the resume edge.
- **Bound every loop that can re-enter itself** — tool calls, wall clock, and resumes. A
  self-loop with no other stopping condition runs to the framework's recursion limit and
  crashes. A run stopped by that valve is incomplete, and is recorded as escalated with
  the valve as the reason, not the model's own.
- **Reset run-scoped counters at run entry, inside the graph.** Graph state is
  checkpointed per thread while the counters bound a run; without a reset node the
  second turn inherits the first turn's budget and eventually escalates a request that
  did nothing wrong — permanently. Monotonic-clock stamps restored from a checkpoint are
  meaningless across processes, which the same reset fixes.

### Escalation must reach the caller

The graph recording `escalated` is worth nothing if the service returns only text.
`application/agent_service.py` surfaces it and every transport carries it:

- a typed result exposing the answer plus `escalated` and `stop_reason`;
- an HTTP response with those fields;
- an OpenAI-compatible surface that maps known reasons to their equivalents
  (`refusal` → `content_filter`, `max_tokens` → `length`) and, for any other escalation,
  falls back on the `escalated` flag reported as `length` — the only value in that
  vocabulary meaning "cut short". Never branch on an unrecognised reason string, or a
  valve-stopped run reports `stop`;
- any CLI the package ships, warning on the incomplete answer;
- a stream, which has no field for a flag, emitting a final marked chunk.

## Optional: The Precondition Seam (`include_policy_engine=true`)

A rule that must hold regardless of what the model decided does not belong in a prompt.
A prompt buys probabilistic compliance; a precondition that refuses the call buys a
deterministic guarantee.

- The **decision** is pure and lives in `domain/policy/preconditions.py`: a function of
  the tool name, its arguments, and the facts established so far.
- The **enforcement** wraps the tool-executing node in `infrastructure/graph/hooks.py`.
  On a denial the wrapped tool is never invoked and the model receives a structured
  refusal carrying the decision's own category (`business` for a policy verdict,
  `validation` for a malformed argument) and any escalation target.
- Facts fall out of the error contract rather than needing bespoke tracking: a result
  that parses as a successful envelope establishes that tool's fact; an empty result
  establishes nothing.
- Ship it **off by default**. A generated package cannot know the caller's business
  rules, and a wrong precondition bites hard.

## Required Usage Example Pattern

When `prediction_type` is `llm` or `hybrid`, the output must include a minimal example similar to the following in `docs/{agent_name}-implementation.md`:

```python
MODEL_CORE = "qwen3:8b"
# MODEL_CORE = "claude-3-5-sonnet"
# MODEL_CORE = "gpt-4o-mini"
# MODEL_CORE = "gemini-2.5-flash"

minimal_config = config_from_model_core(MODEL_CORE, temperature=0.0)
ready, reason = check_provider_ready(minimal_config)
print(f"{MODEL_CORE} -> {minimal_config.active_model_provider} ready={ready} ({reason})")

if ready:
    minimal_chain = build_chain(minimal_config)  # build_llm() underneath
    response = minimal_chain.invoke("Respond with exactly: OK")
    print(f"Sanity check: {getattr(response, 'content', response)!r}")
else:
    print("Sanity check skipped until that provider is available in this environment.")
```

`config_from_model_core()` and `check_provider_ready()` are the two helpers this pattern
turns on; `readiness.py` is where the generator implements them. Switching `MODEL_CORE`
between the commented lines must be the only edit needed to change provider.

If workflow scaffolding is enabled, include a second short example showing `build_workflow(minimal_config)` or the equivalent orchestration entrypoint.

The docs must also show a caller reading the run's outcome, not only its text:

```python
result = agent.run("...")
if result.escalated:
    print(f"Incomplete answer (stop_reason={result.stop_reason}); do not present as final.")
```

## Architectural Constraints (Hard Rules)

1. `domain/` may import only the standard library and `pydantic` — not the LLM framework, not a transport SDK, and not `config`. Domain functions take primitives (`max_iterations: int`), never the settings object.
2. `application/` depends on `domain`, `config`, and the protocols in `application/ports.py` — never on a concrete adapter and never on the graph framework.
3. `infrastructure/` may import any framework and both inner layers; it must not import `interface/`.
4. `interface/` may import every layer; nothing imports `interface/`.
5. `config.py` is a shared kernel: every layer except `domain/` may import it, and it imports nothing from the package.
6. `agent.py` is the composition root and the only module allowed to bind protocols to concrete adapters.
7. No business logic inside adapters (only translation, validation, orchestration wiring).
8. All imports must be absolute.
9. All public interfaces must have type hints.
10. If FastAPI is included, request/response schemas must use Pydantic.
11. Provider-specific SDK imports live only in provider factories (`infrastructure/model/llm.py`, `infrastructure/model/embeddings.py`).
12. Chains and workflows depend on provider-agnostic builders and config contracts, never directly on `langchain_openai`, `langchain_google_genai`, `langchain_aws`, `langchain_ollama`, or equivalents.
13. Model aliasing and provider resolution are centralized in `domain/model_catalog.py`; provider or model-ID conditionals must not spread across nodes, prompts, chains, or workflows.
14. Tool failure classification lives in `domain/tools/errors.py`; no adapter invents its own category names or hard-codes one category for every exception.
15. Prompt *content* is domain (`domain/prompts/defaults.py`); prompt *loading* is infrastructure (`infrastructure/prompts/loader.py`).

## Quality Guardrails

- Generate minimal unit tests for config loading, for graph construction when a graph is generated, and for selected adapter wiring.
- **Test the wiring, not only the unit.** A module with passing tests and no production
  caller looks exactly like working code until someone looks for the guarantee it was
  meant to provide. For every capability that must hold at runtime, generate at least
  one test exercising the **compiled graph or the service** rather than the pure
  function. Which guarantees apply follows the artifacts generated: that a truncated
  turn reaches the caller as escalated and that the loop terminates on the stop reason
  when a graph exists; that a denied tool call never executes when a policy exists.
- Include English docstrings in all public modules and functions.
- Include structured logging hooks in the service layer (`infrastructure/observability.py`, orchestration boundaries).
- Include one minimal usage snippet in docs showing package import and invocation path.
- Same input yields the same artifact tree and checklist.
- For `llm` or `hybrid`: tests for catalog resolution, `config_from_model_core()`, `check_provider_ready()`, and `build_llm()`.
- For chain-enabled packages: one deterministic chain-construction test that swaps `model_core` without changing assembly logic. Same for workflow-enabled packages.
- For tool-enabled packages: tests pinning a successful call, an **empty result that is not an error**, one failure per category the tool can raise, and rejection of an envelope whose retryability contradicts its category.
- For MCP-enabled packages: tests for allow-list filtering and for the discovery timeout.
- Prefer `make install` or `uv`-based setup instructions over raw `pip` commands in the runbook.

## Execution Steps (Runbook)

1. Install locally:
   - `make install`
   - `uv sync` (only when a lower-level environment step is explicitly required)
2. If FastAPI runtime is included, run locally:
   - `uvicorn api:app --reload`
3. Run tests with project workflow:
   - `make test`

## Determinism and Reproducibility Rules

- The Always and Conditional lists above define the canonical emission order; reproduce it. Sort only within a group the generator adds to itself (for example one module per `tool_names` entry, in the caller's given order).
- Keep stable naming conventions from `agent_name` without random suffixes.
- Do not infer optional components unless explicitly enabled by input flags.
- Emit a fixed-order compliance checklist.
- For `llm` or `hybrid`, list enabled providers and catalog aliases in a fixed order.
- Determinism binds the artifact tree, the checklist, and the test plan. Descriptor text drafted for a tool without a supplied `tool_descriptors` entry is advisory and marked `DRAFT`.

## Failure Conditions (Must Fail)

Return `FAIL` and stop generation when any of the following is detected. Each points at
the rule it enforces rather than restating it.

Layering — violates Architectural Constraints:

- Core layers (`domain`, `application`) import FastAPI, a cloud runtime SDK, the graph framework, or an adapter module (1, 2).
- `domain/` imports `config` or receives the settings object instead of primitives (1).
- `infrastructure/` imports `interface/`, or anything imports `interface/` (3, 4).
- `config.py` imports from the package, creating a cycle through the shared kernel (5).
- A module other than `agent.py` binds a protocol to a concrete adapter (6).
- Adapter contains business rules instead of transport translation/wiring (7).
- Relative imports, or missing type hints on public interfaces (8, 9).
- FastAPI runtime selected but schemas are not Pydantic-based (10).
- Provider SDK imported outside a provider factory, or a chain/workflow wired to one provider (11, 12).
- Provider or model-ID conditionals inside nodes, prompts, chains, or workflows (13). `config.py`'s own default-model table is exempt: it may not import the catalog, so it resolves defaults locally.
- Tool failure categories defined outside `domain/tools/errors.py`, or an adapter inventing its own category names (14).
- Prompt loading placed in `domain/`, or prompt content placed in `infrastructure/` (15).
- Requested artifact tree violates repository boundaries (`src/`, `tests/`, `docs/`).
- A flag is enabled whose dependencies were not generated (see Input Coherence).
- Required governance checks are skipped.

Model layer — violates Provider-Agnostic LLM Pattern:

- LLM-enabled scaffolding without a catalog-driven provider abstraction (2).
- No readiness helper distinguishing missing credentials from an unavailable local endpoint (3).
- No deterministic `model_core` example in the docs.

Tools — violates Tool Contract:

- A tool the package writes returns a plain string or raw exception text instead of an envelope (§2, §4).
- A descriptor is constructible without `boundaries` or `input_format`, or a tool ships a library-default description (§1).
- Retryability asserted independently of the category, or an empty result reported as an error (§2).
- More than one exception→category mapper, or an adapter hard-coding one category for every exception (§3).
- The tool-executing node constructed without a structured error handler (§4).
- `len(tool_names) > 5` and `accept_toolset_size` is not `true` (§5).
- Two tools exceed the confusable threshold and the output does not resolve the overlap (§5).
- `tool_choice` serialised in one provider's format for every provider, or silently dropped for a provider that ignores it (§6).
- MCP loading without an allow-list setting or without a bounded discovery timeout, or a runtime entry point that does not honour the fail-fast flag the others honour (§7).

Loop — violates Loop and Termination Contract:

- A routing function returns a terminal branch from an iteration count without consulting the normalised stop reason.
- The stop-reason mapping is not total, or an action it can return has no branch.
- A loop that can re-enter itself has no bound, or run-scoped counters are not reset at run entry.
- The escalation signal is recorded in graph state but not surfaced by the service and its transports.

## Compliance Checklist Template

- `architecture_governance`: PASS/FAIL
- `standards_governance`: PASS/FAIL
- `domain_boundaries_governance`: PASS/FAIL
- `automation_governance`: PASS/FAIL
- `provider_abstraction`: PASS/FAIL/NA (NA when `prediction_type` is neither `llm` nor `hybrid`)
- `tool_contract`: PASS/FAIL/NA (NA only when no tool artifacts are generated — see Input Coherence)
- `loop_and_escalation_contract`: PASS/FAIL/NA (NA when `prediction_type` is neither `llm` nor `hybrid`)
- `determinism_reproducibility`: PASS/FAIL

## Execution Rules

1. Apply all governance files before proposing artifacts.
2. Generate only scoped outputs required by input flags.
3. Prefer minimal structure that satisfies architecture and testability.
4. Keep all code artifacts and technical docs in English.
5. Require a PASS checklist before declaring completion; `NA` is valid only where the template allows it.
