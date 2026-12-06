# Current context

> Living snapshot of where the project is right now. Update at the start and end of
> a working session. Keep it short — archive stale items to `learnings.md` or delete.

## Project

- **agent-starter-demo**: a public reference implementation of a LangChain /
  LangGraph agent, MIT licensed. One package (`agent_starter_demo`), one agent
  shape (a tool loop without a critic; the reflection building blocks exist but
  are not wired), and a library of opt-in capabilities around it. It is a
  generic demonstration project; nothing domain-specific belongs here.
- The default agent: a compiled graph whose loop terminates on the provider's
  `stop_reason`, six model providers (anthropic / bedrock / google / lmstudio /
  ollama / openai), conversation persistence via a LangGraph checkpointer, a
  Wikipedia example tool, MCP and peer-agent tools by configuration, a FastAPI
  surface (including OpenAI-compatible `/v1/*` routes) and a CLI.
- Opt-in and never reachable from `Agent()`: policy, evidence, context shaping,
  extraction, orchestration, batch, review, runtime skills, the local Agent
  Inspector, browser automation. See `docs/building-your-agent.md` and
  `docs/usage-levels.md`.
- Two execution patterns live side by side by governance, not preference: the
  **LLM graph** and **deterministic workflows**. See
  `.github/domain-boundaries.md`.

## Active focus

- **Public release preparation (2026-12-06).** Private project names,
  infrastructure references and home-network addresses were removed; the
  template-initialisation tooling (`make init`, blueprints) and three obsolete
  development skills were dropped; the README was rewritten for an external
  reader; `LICENSE` (MIT) and `THIRD_PARTY_NOTICES.md` were added.
- _No feature work in flight._

## Constraints & decisions in force

- **Telemetry is opt-in.** The delivery-telemetry emitter (`observability/`)
  defaults to `OBSERVABILITY_MODE=disabled`; the git and Claude Code hooks send
  nothing until someone sets it. No collector ships with this repository
  (ADR-0009, updated 2026-12-06). Never reintroduce a default endpoint.
- **No upstream is required.** The repository was generated from a private
  template and is now standalone. `make template-sync` is an optional tool for
  teams that keep their own governance repository; `TEMPLATE_REPO` has no
  default (`docs/template-sync.md`). Nothing in the build, the tests or the
  docs may depend on a private repository or service.
- **Standard CI needs no secrets.** `claude-review.yml` is opt-in behind the
  repository variable `CLAUDE_REVIEW_ENABLED`; `tests/test_claude_config.py`
  fails if the standard workflow ever references a secret.
- `.github/domain-boundaries.md` is the project-specific governance file; put
  repository-specific rules there.
- `src/agent_starter_demo/config.py` is a shared kernel: any layer may import
  it, it imports nothing from the package. It carries the `LANFUSE_ENABLED`
  alias that existing `.env` files depend on.
- The harness engine (`src/agent_starter_demo/skills_sync/`) is repository
  tooling: excluded from the wheel, from coverage, and from the architecture
  boundary test.
- An agent's own tools are listed in one function, `build_local_tools(config)`
  in `infrastructure/tools/providers.py`. Tests must never assume the tool is
  Wikipedia.
- The default path is guarded by `tests/test_default_footprint.py` (no opt-in
  dependency loaded, no socket opened). No default module may import an
  optional one at module level.
- The coverage floor is **88** (`pyproject.toml`). Raise it when the number
  moves up; never lower it to make a build pass.
- `make check` syncs the environment exactly to the lock without extras; run
  extra-dependent commands with `uv run --extra <name> ...`.

## Open threads / next steps

- Backlog (`docs/architecture/backlog.md`): open P1 items are B-08 (Langfuse
  adapter upgrade), B-09 (no auth on the API), B-23 (every provider is a base
  dependency) and B-24 (`langchain-community` is being sunset).
- Designed, not built: OpenTelemetry tracing (ADR-0012) and the proactive
  execution runtime (ADR-0013).
