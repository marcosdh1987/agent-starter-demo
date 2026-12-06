# Governance sync (optional)

This repository is complete without an upstream. The governance layer under
`.github/` (rules, skills, agents) is the shipped source of truth, and nothing
in the build, the tests or CI depends on any other repository.

`make template-sync` exists for one situation: a team keeps **several
repositories on the same governance layer** and maintains that layer in a
governance repository of its own. The command pulls only the governance paths
from a release of that repository and regenerates the tool adapters, so a rule
or skill improved once reaches every consumer without a manual copy.

If that is not your situation, you never need this page: edit `.github/`
directly and run `make sync-skills`.

There is no default upstream. This repository was itself generated from a
private template; `.template-version` records which governance release it
started from, as provenance, and that template is not needed for anything.

## Point it at your governance repository

```bash
make template-remote-setup TEMPLATE_REPO=git@github.com:<your-org>/<your-governance>.git
```

This adds (or updates) a git remote named `template`. Without `TEMPLATE_REPO`
the target does nothing and says so. The remote name and fallback branch are
`TEMPLATE_REMOTE=template` and `TEMPLATE_BRANCH=main`.

## Sync

```bash
make template-sync PREVIEW=1                # show the incoming governance diff, write nothing
make template-sync                          # latest v* tag, regenerate all tools
make template-sync REF=v0.2.0               # pin a specific release
make template-sync TOOL=opencode            # regenerate only one tool's adapter/view
```

Without a `template` remote the command stops and explains how to add one.

What it pulls is the `governance_paths` list in `adapters/registry.toml`:

- `.github/skills/`, `.github/skills-external/`, `.github/agents/`
- `.github/architecture.md`, `standards.md`, `sdlc.md`, `orchestration.md`,
  `automation.md`, `portability.md`
- `adapters/templates/`

It then runs the skills-sync engine to regenerate the native views and
adapters, and records the release in `.template-version`.

What it never touches: `src/`, `tests/`, `docs/`, `memory/`, `Makefile`,
`scripts/`, `adapters/registry.toml`, `.github/domain-boundaries.md` and
`.github/skills-project/`.

If the upstream's governance files mention the upstream's own package (a path
such as `src/<upstream_package>/`), name it so the pulled files end up
mentioning this project's package instead:

```bash
make template-sync TEMPLATE_PACKAGE=<upstream_package> TEMPLATE_DIST=<upstream-dist>
```

Without those two variables nothing is rewritten.

Afterwards, review with `git diff`, run `make check-sync && make check`, and
commit on a branch.

## What is governed and what is yours

`adapters/registry.toml` declares the contract under `[template_sync]`:

| Channel | What it holds | How it changes |
|---|---|---|
| `governance_paths` | Rules, skills, agents, governance documents and adapter templates | Overwritten by `make template-sync` from a release |
| `platform_paths` | The sync engine, `scripts/template_sync.py`, `Makefile`, `adapters/registry.toml`, `pyproject.toml`, `uv.lock` | Never copied by a sync; change them in a normal pull request |

Two paths are deliberately outside `governance_paths` and survive every sync:

- `.github/domain-boundaries.md`, this repository's own layer rules. Put
  repository-specific rules there.
- `.github/skills-project/`, the development skills this repository owns
  ([ADR-0018](adr/0018-project-owned-skills-survive-governance-sync.md)). Put a
  repository-specific skill there, never in `.github/skills/`.

`tests/test_project_skills_ownership.py` runs the real
`scripts/template_sync.py` against a fixture upstream release in a copy of the
repository and fails unless the project-owned skills are still discovered and
projected afterwards.

Generated native views (`.claude/`, `.opencode/`, `.codex/`, `.agents/` and the
generated block in the adapter files) are derived artefacts: regenerate them
with `make sync-skills`, never edit them by hand.

## Post-sync checklist

A sync replaces every path in `governance_paths`, including the whole of
`.github/skills/`. A file you improved locally in a governed path is
overwritten, and `git diff` is the only thing that tells you.

1. `git diff --stat .github/` and read what changed in files you had edited.
2. `.github/skills-project/` needs nothing: the sync never touches it. Check
   whether the release added a governed skill with the same name as a project
   skill; the project skill wins, which may hide an upstream improvement worth
   merging by hand.
3. `make check-sync` confirms the generated layouts match the sources.
4. `make check` is the ordinary gate.
