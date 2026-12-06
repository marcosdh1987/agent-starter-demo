# Patterns

> Recurring conventions and idioms specific to this codebase. New code should match
> what is documented here. One pattern per entry.

## Code & commands

- **CLI-first workflow.** Prefer `make` targets and `uv` over ad-hoc commands; check
  the `Makefile` before suggesting a command. See `.github/standards.md`.
- **Absolute imports only.** No relative imports inside `src/`.
- **English-only code artifacts.** Identifiers, docstrings, comments, and docs are in
  English regardless of conversation language.
- **src-layout + clean architecture.** Code lives under `src/`; respect the
  domain / application / infrastructure boundaries in `.github/architecture.md` and
  `.github/domain-boundaries.md`.

## Structure

- **Two audiences, one tree.** Product code lives under `src/`; study material
  lives in top-level `learning/` and is deleted by `make init`. Anything under
  `src/` is renamed into a downstream project, so nothing that should not travel
  belongs there. `skills_sync/` is the other non-product subpackage — harness
  tooling, excluded from the wheel and from the layer rules.
- **Blueprints are consumed, not shipped.** `blueprints/<type>/builder.py` holds
  an alternative agent graph. `make init TYPE=x` copies one into the package and
  deletes the directory. A blueprint is a menu item, never a runtime dependency.
- **Capabilities are opt-in.** Only the graph, the checkpointer, the conversation
  store and the tracer are wired by `Agent()`. Everything in `domain/policy`,
  `domain/evidence`, `domain/extraction`, `domain/batch`, `domain/review` and the
  services around them is imported by the caller or not at all.

- **An opt-in feature with an external runtime ships as an extra.** Its
  package is a `[project.optional-dependencies]` extra, never a base
  dependency; its settings live in the feature (`BROWSER_*` in
  `infrastructure/browser/settings.py`), not in `config.py`, so removing the
  feature removes them; its Make targets check the feature exists.
- **Thread-bound resources get an owner thread.** One job per call, plain data
  out (`BrowserWorker`). Never hand a page, locator or session to a caller.
- **Development skills this repository owns go in `.github/skills-project/`**,
  never in `.github/skills/` (overwritten by `make template-sync`).

## Testing

- **Ports get fakes, not mocks of the world.** Every Protocol in
  `application/ports.py` has a fake in the suite; application services are tested
  with no key, no network and no LangGraph in the process. Copy the nearest fake
  rather than reaching for `MagicMock` on a whole subsystem.
- **Assert the call, not only the result.** Some behaviour is invisible in the
  output: a fan-out and a serial loop return identical results, and a blocked
  tool call and a failed one both produce an error message. Those tests assert on
  `run_parallel` being called once, and on the tool mock never being called.
- **Anti-patterns are failing tests.** Where the exam asks you to recognise a
  mistake, this repository encodes it as a test rather than a paragraph — see the
  anti-pattern index in `docs/certification-map.md`.
- **Examples and scripts are tested like code.** `examples/` and `scripts/` are on
  `sys.path` via `tests/conftest.py` and are linted and type-checked by
  `make check`. An example that does not run is worse than no example.

## Quality

- **Read-only CI.** CI never mutates the tree. Run `make fix` and `make format`
  locally before pushing; CI runs `make check` + `make check-sync`.
- **Docs follow code.** Changes under `src/` or `tests/` must come with a `docs/`
  update (enforced by `.github/workflows/docs-quality-guardrails.yml`).

<!-- Add new patterns above this line -->
