# Architecture migration: flat package → clean architecture layers

Running log of the migration of `src/langchain_agent/` from a flat, technical
package layout to the `domain` / `application` / `infrastructure` / `interface`
layering that `.github/architecture.md` has always prescribed.

## Why

The template preached clean architecture and shipped four skills about it
(`create_domain_contract`, `refactor_to_clean_architecture`,
`validate_module_structure`, `create_use_case`) while its own `src/` had no
layers, no ports, and no dependency direction to speak of. For a *template*, that
gap is the defect: the layout is the lesson. Users copy the structure they see,
not the structure the docs describe.

The second reason is mechanical. The one boundary the repo did enforce —
"deterministic workflows must not import `graph/` or `model/llm.py`" — was a
sentence in a Markdown file. Nothing checked it. Moving `workflows/` into
`domain/` turns that hand-written rule into a free consequence of the generic
one, and `tests/test_architecture_boundaries.py` makes it fail the build.

## Rules of engagement

- **One phase per commit.** Every phase leaves `make check` green on its own.
- **Verify with `make check`, never `make test`.** `make test` runs `make format`
  and `make fix` first, so it rewrites files mid-verification.
- **Every phase touches `docs/`.** The CI guardrail fails any PR that changes
  `src/` or `tests/` without a documentation change. This file is that change.
- **`config.py` is out of scope.** It is the highest-fan-in module in the repo
  and it carries the `LANFUSE_ENABLED` typo alias that users' `.env` files
  depend on. Any diff to it is a review blocker.

## The trap: `mock.patch` does not follow re-export shims

Each move phase leaves a deprecation shim at the old path so the suite stays
green without editing tests in the same commit. That works for imports. It does
**not** work for patch targets.

`patch("langchain_agent.graph.nodes.build_llm")` rebinds the name inside the
*shim's* namespace. The real module keeps its own global and is untouched — the
test passes its patch and then makes a live provider call. So each of these
moves in the same commit as its module:

| Test | Patch target | Phase |
|---|---|---|
| `tests/test_prompts.py` | `langchain_agent.prompts.loader.Langfuse` | C3 |
| `tests/test_graph.py` | `langchain_agent.graph.nodes.build_llm` | C4 |
| `tests/test_api.py` | `api`, `api._agent`, `api.build_embeddings`, `api.embed_input` | C5 |
| `tests/test_agent.py` | `langchain_agent.agent.build_langfuse_callbacks` | C6 |

`tests/test_models.py` patches `sys.modules` against third-party names and is
immune. `tests/test_tools.py` only calls functions and passes through the shim
unchanged.

After C3 and C4, run the suite with no credentials in the environment — if a
patch silently stopped applying, it hangs or fails there:

```bash
env -u OPENAI_API_KEY -u GOOGLE_API_KEY uv run pytest -q
```

## Phases

| # | Scope | Status |
|---|---|---|
| C0 | Safety net: `conftest.py`, tests for `observability.py` and `workflows/`, `langgraph.json` contract test, `TID` lint rules | ✅ done |
| C1 | Layer skeleton, `py.typed`, `tests/test_architecture_boundaries.py`, governance layer map | ✅ done |
| C2 | Domain moves: `workflows/*`, `model/catalog.py`, `prompts/defaults.py` | ✅ done |
| C3 | Infrastructure moves (non-graph): `observability.py`, `model/{llm,embeddings}`, `prompts/loader.py`, `tools/{wikipedia,mcp}` | ✅ done |
| C4 | Graph moves + `langgraph.json` — the only phase with an external contract | ✅ done |
| C5 | Interface: `api.py` and `main.py` into the package, plus deployment config | ✅ done |
| C6 | Ports, `AgentService`, and the end of the mutable tools global | ✅ done |
| C7 | Extract `domain/reflection.py`; tighten mypy per layer | ✅ done |
| C8 | Separate PR: delete the shims | ✅ done |

Test count over the migration: **58 → 133**. Coverage 70% → 72% against a
denominator that grew by ~370 lines when `api.py` and `main.py` entered `src/`.

## C0 — safety net (done)

No production code moved. The point of this phase is that you cannot safely move
code that has no tests, and 282 lines had none.

Added:

- `tests/conftest.py` — puts `src/` and the repo root on `sys.path` so the suite
  runs under a bare `pytest`, not only under the Makefile's `PYTHONPATH`.
- `tests/test_observability.py` (13 tests) — pins the graceful-degradation
  contract: disabled, missing keys, handler class absent, signature fallback,
  client failure, per-host client caching, env export, and `build_run_config`
  including the `configurable.thread_id` that groups a LangGraph trace.
- `tests/test_workflows.py` (13 tests) — pins the purity of the deterministic
  actions, including that they never mutate their input state.
- `tests/test_langgraph_contract.py` — parses `langgraph.json`, resolves each
  `path.py:attribute` target and imports it. Nothing covered this before, so
  moving `builder.py` in C4 would have broken `langgraph dev` silently.
- Ruff `TID` rules with `ban-relative-imports = "all"`, which makes the
  "absolute imports only" rule in `.github/standards.md` mechanical.

Findings worth recording — all three surfaced from adding mypy, and all three
were real:

1. `graph/nodes.py` called `response.content.strip()`. `content` is
   `str | list[str | dict]`; Bedrock and Gemini return content blocks, so
   reflection crashed with `AttributeError` on half the supported providers.
   Fixed with a `message_text()` normalizer.
2. `model/embeddings.py` passed `google_api_key=` to
   `GoogleGenerativeAIEmbeddings`, whose field is aliased to `api_key`. It works
   at runtime only because `populate_by_name` is on.
3. API keys were passed as bare `str` where the SDKs declare `SecretStr`.

## C1–C7 — the migration (done)

Everything landed as planned. The parts worth remembering:

**C1.** `tests/test_architecture_boundaries.py` walks the package AST and
enforces four rules: no relative imports, layer dependency direction, no
frameworks in `domain`/`application`, and workflows free of the graph. It counts
`TYPE_CHECKING` imports too — a boundary is a boundary. The
`MIGRATION_TOLERANT_LAYERS` allowance is *derived* from `DEPRECATED_SHIMS`, so
emptying that set in C8 tightens the rules automatically; there is no second
list to remember. The pure layers never get the allowance, or the migration
could hide a real violation.

**C5.** Three things surfaced that had nothing to do with the move:

- The eight `assert _agent is not None` guards became `HTTPException(503)`.
  Assertions are stripped under `python -O`, which turned "not ready yet" into
  an `AttributeError` and a 500.
- `docker-compose.yml` set `PYTHONPATH=/app/src` *and* pip-installed the
  package. Harmless while the app lived at the repo root; once it moved inside
  the package that is two module objects and therefore two independent `_agent`
  globals. Removed.
- Ruff's `docstring-code-format` parses a bare `::` block as Python and
  reformatted `--interactive` into `- -interactive` in the CLI docstring. The
  usage blocks are now tagged `.. code-block:: bash`.

**C6.** `_TOOLS_REGISTRY` is gone. `ToolRegistry` + `ToolProvider` are injected,
and exactly one process-level seam remains — `_DEFAULT_REGISTRY` in
`infrastructure/tools/providers.py` — because `langgraph.json` calls
`build_graph()` with no arguments. The API and CLI now pass
`Agent(config=..., tools=...)` explicitly and never touch it.

Four ports were built (`PromptRepository`, `ToolProvider`, `Tracer`,
`GraphRunner`) and several were deliberately *not* — see the module docstring of
`application/ports.py` for the reasoning. `GraphRunner` has zero adapters:
`CompiledStateGraph` satisfies it structurally.

**C7.** `domain/reflection.py` is what makes the domain layer more than a
folder. The rule "is the answer good enough, and is there budget left?" was
inlined in the LangGraph nodes, tangled with message construction and routing
constants. It is now three pure functions over primitives, with 20 tests that
previously required compiling a graph and mocking a chat model to reach.

mypy strictness is applied per layer, not globally: `disallow_untyped_defs`,
`disallow_any_generics` and `warn_return_any` for `domain.*` and
`application.*` only. The layers that wrap third-party SDKs cannot carry that
without a wall of unavoidable ignores.

### Verified end to end

- `make check` and `make ci` green.
- `pytest` green with every provider credential unset — the anti-trap check for
  patch targets that silently stopped applying.
- `langgraph.json` resolves by file path exactly as `langgraph-cli` does it.
- `docker build` + `docker run` + `curl` against `/health`,
  `/.well-known/agent.json` and `/v1/models`.
- The `langchain-agent` console script and `uvicorn` against both the real
  module path and the root `api.py` shim.

## C8 — deleting the shims (done)

All 21 shim modules plus the root `api.py` are gone. `DEPRECATED_SHIMS` in
`tests/test_architecture_boundaries.py` is now empty, so all four boundary rules
apply to the whole package with **no exemptions** — and because the migration
allowance was derived from that set, it disappeared automatically.

The `pytest` `filterwarnings` entry flipped from ignoring the shims'
`DeprecationWarning` to `error::DeprecationWarning:langchain_agent`: a
deprecation raised from inside this package is now a build failure rather than
expected noise.

The migration also enabled the second half of the boundary enforcement that C1
deferred: `[tool.ruff.lint.flake8-tidy-imports.banned-api]` now bans
`langchain_agent.infrastructure` and `langchain_agent.interface`, with `TID251`
ignored for the layers legitimately allowed to reach them (infrastructure,
interface, and `agent.py` as the composition root). Ruff gives the fast,
editor-integrated signal; the AST test remains authoritative.

Both halves were checked against a planted violation rather than trusted to pass
silently — a boundary rule that has never failed is a boundary rule you have no
evidence works:

```bash
echo 'from langchain_agent.infrastructure.observability import NullTracer' \
  > src/langchain_agent/domain/_probe.py
uv run ruff check src/langchain_agent/domain/_probe.py   # TID251 ✓
uv run pytest tests/test_architecture_boundaries.py       # 1 failed ✓
rm src/langchain_agent/domain/_probe.py
```

Cleanups that came with it:

- `tests/conftest.py` no longer puts the repository root on `sys.path`. Nothing
  needs it now that every module lives inside the package, and leaving it off
  means a stray top-level module can never shadow a packaged one.
- The README project-structure block and every `docs/` file map were rewritten
  to the layered paths. This file is the exception: its old paths are the
  historical record and are correct as written.
- `docs/project-init.md` carried a note, inherited from the upstream template,
  claiming this repository ships no API or CLI entrypoint. It does.
