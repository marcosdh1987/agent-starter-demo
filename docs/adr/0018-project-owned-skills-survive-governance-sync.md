# ADR-0018: Keep project-owned development skills in a directory governance sync never touches

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Marcos Soto
- **Related:** `.github/skills-project/README.md`, `docs/skills-management.md`,
  `docs/template-sync.md`, `adapters/registry.toml`, ADR-0017,
  `memory/learnings.md` (".github/skills is overwritten by template-sync",
  "Governance sync silently clobbers locally-improved governed files")

## Context

This repository is a downstream consumer of the `ml-python-base` governance
template. `make template-sync` checks out every path in `governance_paths`
from an upstream release, and `.github/skills` is one of them, so a release
overwrites every file in it. That has already destroyed local improvements
twice. The only protection was a comment in the registry listing the files to
restore by hand.

The browser work (ADR-0017) produces a development skill whose value is
knowledge this repository earned and upstream does not have. It must survive
every sync without a manual step, and without a second synchronization
engine.

`memory/learnings.md` already named the fix: if project-local skills become a
pattern, introduce `.github/skills-project/` and leave it out of
`governance_paths`, the same carve-out that protects `.github/domain-boundaries.md`.

## Decision

1. **`.github/skills-project/` holds skills this repository owns.** It is
   absent from `governance_paths`, and a test fails if a governance path ever
   covers it, in the registry or in `template_sync.py`'s built-in default.
2. **The existing engine reads it.** `skills_sync/discovery.py` gains it as a
   third source. Its skills are ordinary internal skills (same formats,
   projected to every tool, listed in every adapter); no template or adapter
   changes. On a name collision the project skill wins over the governed
   copy, mirroring internal-over-external precedence.
3. **The guarantee is tested end to end, not assumed.** The test runs the
   real `scripts/template_sync.py` by its command line, in a copy of the
   repository, against a fixture upstream release spelled with the upstream
   package name that changes a governed skill and ships a namesake of a
   project skill. It then runs the copy's own engine and `check`, and asserts
   what matters: the project skill is still discovered, projected and
   listed, and wins over the namesake. It calls no helper of the sync script,
   which is upstream-owned and may be replaced.
4. **`make init` rewrites the package name** inside project skills, so a
   skill in a renamed project does not point at `langchain_agent`.

## Consequences

- A project skill survives `make template-sync` with no manual step.
- `.github/skills/` keeps meaning "upstream owns this". Moving the two
  existing local exceptions (`bootstrap_project.md`,
  `create_mle_agent_package.md`) here is now possible and left for a separate
  change, since it changes which copy wins.
- A project skill silently shadows an upstream skill of the same name. That is
  the intended meaning of ownership, and it is documented; check for
  collisions when adopting a new upstream release.
- `skills_sync/` is a platform path, so governance sync does not overwrite
  the engine change. **Adopting an upstream engine release can**, though:
  upstream's `discovery.py` does not read `.github/skills-project/` (checked
  against `ml-python-base` main on 2026-12-01), and with it a project skill
  silently disappears from every tool, or is replaced by an upstream
  namesake. The end-to-end test fails in exactly that case. Before adopting
  an upstream engine, land the project source upstream or carry it across;
  landing it upstream is the durable fix.
- The browser skill travels into every new project, browser or not: it costs
  one line in each tool's skill list and nothing at runtime, and it is how an
  assistant in a project created without the feature learns that the
  capability exists. Its body tells the assistant to check for the feature
  before relying on its modules.

## Alternatives considered

- **A per-file exclusion list in `template_sync.py`.** Protects modified
  governed files too, but then those files never receive upstream fixes, and
  the list has to be maintained by hand. It solves a different problem.
- **Keep the skill in `.github/skills/` and document a restore step.** That is
  the status quo, and it has failed twice.
- **Remove the skill with the browser feature.** Keeps non-browser projects one
  skill-list line lighter, but an assistant asked to build a browser agent in
  such a project would not know the knowledge exists until someone re-added
  the feature by hand.
