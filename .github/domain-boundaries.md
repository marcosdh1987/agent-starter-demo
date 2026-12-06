# Domain Boundaries

This document defines module and data boundaries for consistent generation.

> **This file is project-specific and is deliberately excluded from
> `governance_paths` in `adapters/registry.toml`.** It is the only governance
> document that survives `make template-sync`. Put rules that are specific to
> this repository here — anything written into `architecture.md` or
> `standards.md` is destroyed by the next upstream sync.

## Repository Zones

- `src/`: production code only.
- `tests/`: automated tests.
- `notebooks/`: exploratory work and prototyping.
- `src/agent_starter_demo/skills_sync/`: repository tooling, not product code. It is
  excluded from the wheel, from coverage, and from the layering rules below.

## Data Zones

- `data/raw/`: immutable source data (read-only for pipelines).
- `data/processed/`: transformed/feature-ready data.

Rules:

- Never overwrite raw data in-place.
- Write transformations to processed artifacts.

## Layer Map

`src/agent_starter_demo/` follows the clean architecture layering prescribed by
`.github/architecture.md`. The dividing line is deliberately simple, because it
is the one a reader will apply to their own code:

> **If it imports the framework, it is infrastructure.**

| Layer | Path | May import | Must not import |
|---|---|---|---|
| Domain | `domain/` | stdlib, `pydantic` | everything else, **including `config`** |
| Application | `application/` | `domain`, `config`, `langchain_core` messages | `infrastructure`, `interface`, LangGraph, Langfuse, FastAPI, provider SDKs |
| Infrastructure | `infrastructure/` | `domain`, `application`, `config`, any framework | `interface` |
| Interface | `interface/` | every layer | — |

Two modules sit outside the layering on purpose:

- **`config.py` is a shared kernel.** Any layer may import it; it imports nothing
  from the package. It is the highest-fan-in module in the repository and moving
  it buys nothing. `domain/` is still forbidden from importing it — domain
  functions take primitives (`max_iterations: int`, not `AgentConfig`), and that
  is what keeps the layer honest.
- **`agent.py` is the composition root.** It is the one place allowed to bind the
  protocols in `application/ports.py` to concrete infrastructure adapters.

Rules:

- Domain must not depend on infrastructure.
- Application depends on the protocols in `application/ports.py`, never on a
  concrete adapter.
- Nothing depends on `interface/`.
- Prompt *content* (`domain/prompts/defaults.py`) is domain; prompt *loading*
  (`infrastructure/prompts/loader.py`) is infrastructure.

These rules are enforced mechanically by `tests/test_architecture_boundaries.py`
and by ruff's `TID` rules. They are not advisory.

## Prompt and Agent Zones

- Prompt content lives under `src/agent_starter_demo/domain/prompts/`.
- Prompt retrieval and Langfuse integration live under
  `src/agent_starter_demo/infrastructure/prompts/`.
- Keep prompt templates separate from execution/runtime code.

## LLM Graph vs Deterministic Workflow Zones

Use two explicit implementation patterns:

- LLM graph pattern (`src/agent_starter_demo/infrastructure/graph/`):
	- For open-ended questions, reasoning loops, and tool-assisted conversation.
	- Non-deterministic. May call LLMs and external tools.
- Deterministic workflow pattern (`src/agent_starter_demo/domain/workflows/`):
	- For structured data processing, compliance checks, and auditable flows.
	- Uses pure functions, schema validation, and explicit state transitions.
	- No LLM, no network, no database — by design.

Rules:

- Deterministic workflows must not import from the graph modules.
- Deterministic workflows must not depend on the model factories
  (`infrastructure/model/llm.py`).
- Audit events for deterministic workflows should be serializable and timestamped.
- Keep workflow input/output contracts in dedicated validators.

Because the workflows live in `domain/`, these rules are a consequence of the
generic layering rule rather than a separate convention to remember.

## Dependency Boundaries

- Domain/application modules should not depend directly on notebook code.
- Test helpers should not leak into production modules.
- Infrastructure concerns should stay out of domain core.

## Change Boundaries

When implementing tasks:

- Change only files related to the requested scope.
- Avoid cross-cutting refactors unless explicitly requested.
