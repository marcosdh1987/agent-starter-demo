# Harness adoption: how this repository consumes `ml-python-base`

This template used to carry its own, older copy of the engineering harness:
skill projection was a few hundred lines of inline `bash` in the `Makefile`, only
Claude Code had a native layout, and there was no way to pull governance
improvements from anywhere. This document records what replaced it and, more
importantly, **which decisions are load-bearing** — the ones that will silently
break things if a future change undoes them.

## The relationship

`ml-python-base` is the governance template. This repository is a **downstream
consumer**: it does not publish governance, it adopts it.

```
ml-python-base ──(git tag v0.8.0)──►  ml-langchain-agent
   .github/skills                        make template-sync REF=v0.8.0
   .github/agents                              │
   .github/*.md governance                     ├─► pulls the governance layer only
   adapters/templates                          ├─► rewrites ml_python_base → langchain_agent
                                               ├─► regenerates every tool adapter
                                               └─► stamps .template-version
```

The version in force is recorded in [`.template-version`](../.template-version).
Adopting the next release is one command; see [template-sync.md](template-sync.md).

## Two channels, and why the distinction matters

`adapters/registry.toml` splits the template surface in two:

| Channel | Contents | How it moves |
|---|---|---|
| **Governance** | `.github/skills`, `.github/skills-external`, `.github/agents`, the `.github/*.md` rule documents, `adapters/templates` | Projected automatically from a release tag by `make template-sync` |
| **Platform** | `src/langchain_agent/skills_sync`, `scripts/template_sync.py`, `scripts/init_project.py`, `Makefile`, `adapters/registry.toml`, `pyproject.toml`, `uv.lock` | Never synced. Changing any of these can change the sync engine or the repository structure itself, so it requires a deliberate branch and review. |

## Load-bearing decisions

**1. `.github/domain-boundaries.md` is excluded from `governance_paths`.**

Every other governance document is overwritten wholesale on sync. This one is
not, because it carries the rules that only make sense here: the LLM-graph vs
deterministic-workflow split, and the clean-architecture layer map.

> Project-specific governance goes in `domain-boundaries.md`. Anything written
> into `architecture.md` or `standards.md` will be destroyed by the next sync.

The exclusion works because `governance_paths` is read from the **local**
`adapters/registry.toml`, which is a platform path and therefore never synced.
That is the designed escape hatch, not a workaround.

**2. The harness engine lives inside the product package.**

`src/langchain_agent/skills_sync/` looks like an odd place for repository
tooling, and it is — but it is not arbitrary. `scripts/template_sync.py`
resolves the package by looking for the one that ships `skills_sync/`, then
regenerates adapters by running `python -m <package>.skills_sync sync`. Moving
the engine outside `src/<package>/` breaks both.

The cost is contained deliberately:

- excluded from the wheel (`[tool.hatch.build.targets.wheel] exclude`),
- excluded from coverage,
- excluded from the architecture boundary test — it is tooling, not product code,
- its only dependency, `jinja2`, is a dev dependency.

**3. `scripts/init_project.py` tracks two package names, not one.**

Upstream can conflate them because it *is* the template. Here they differ:

| Constant | Value | Used by |
|---|---|---|
| `UPSTREAM_PACKAGE` / `UPSTREAM_DIST` | `ml_python_base` / `ml-python-base` | `template_sync.py`, to rewrite pulled governance files to reference *this* package |
| `OLD_PACKAGE` / `OLD_DIST` | `langchain_agent` / `ml-langchain-agent` | `make init NAME=x`, to rename this package for a new downstream project |

`rewrite_text()` takes the pair as keyword arguments and defaults to the local
one. Collapsing the two constants back into one breaks whichever flow loses.

## What the harness covers now

| Tool | Native skills | Native agents | Adapter | Extras |
|---|---|---|---|---|
| Claude Code | `.claude/skills/` (symlinks) | `.claude/agents/` | `CLAUDE.md` | `settings.json`, `hooks/`, 6 slash commands |
| OpenCode | `.opencode/skills/` (symlinks) | `.opencode/agents/` | `OPENCODE.md` | `opencode.json`, `plugin/verify-gate.ts` |
| Codex | `.codex/skills/` (symlinks) | `.codex/agents/` (TOML) | `AGENTS.md` | `config.toml`, `hooks.json`, `hooks/` |
| Antigravity / Gemini | `.agents/skills/` (copies + manifest) | — | `.agents/rules/GEMINI.md` | copies because symlinks are not followed |
| GitHub Copilot | reads `.github/skills/` directly | — | `.github/copilot-instructions.md` | — |

17 governed internal skills, 11 external. All generated views are verified by
`make check-sync`, which runs in CI — drift fails the build instead of rotting
silently, which is what happened to the previous `.agent/rules/GEMINI.md` (it
listed 7 of 10 skills and nobody noticed).

## Verifying

```bash
make check-sync    # fail if any generated view or adapter drifted
make check         # read-only quality gate: ruff, bandit, mypy, pytest
make ci            # both
```

## Related

- [template-sync.md](template-sync.md) — adopting the next governance release
- [harness-architecture.md](harness-architecture.md) — how the projection engine works
- [skills-management.md](skills-management.md) — adding and ingesting skills
- [project-init.md](project-init.md) — bootstrapping a new project from this template
