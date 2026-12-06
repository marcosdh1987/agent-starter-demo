# Template Repository Sync Workflow

This document explains how repositories created from this template can keep receiving template updates over time.

> Starting a brand-new project? Run `make init NAME=my_project` first — it
> renames the package and configures this template remote automatically. See
> `docs/project-init.md`. Note that after the rename, upstream changes to
> renamed lines (e.g. imports under `src/langchain_agent/`) can surface as
> merge conflicts; resolve them keeping your package name.

## Why

GitHub template repositories do not provide automatic post-creation sync. This workflow keeps the generated repository connected to the original template through a Git remote.

## Configure Template Remote

Use the Make target once per repository:

```bash
make template-remote-setup
```

Default values are defined in `Makefile`:

- `TEMPLATE_REMOTE=template`
- `TEMPLATE_REPO=git@github.com:marcosdh1987/ml-python-base.git`
- `TEMPLATE_BRANCH=main`

Override them when needed:

```bash
make template-remote-setup TEMPLATE_REPO=git@github.com:your-org/your-template.git TEMPLATE_BRANCH=main
```

## Preview Incoming Changes

Before applying updates, fetch and inspect what is coming from the template:

```bash
make template-sync-preview
```

This fetches `template/main` and shows incoming commits not yet present in your current branch.

## Selective governance sync (recommended for adopting rule/skill improvements)

`make template-sync` pulls **only the governance layer** from the template at a tag
(or branch) and regenerates the tool adapters — without touching your code, `Makefile`,
`data/`, or the `skills_sync` engine. Use it to adopt rule/skill improvements quickly and
reproducibly. For a full-repo update, use the merge/rebase options below instead.

```bash
make template-sync                          # latest v* tag, regenerate all tools
make template-sync REF=v0.2.0               # pin a specific template version
make template-sync TOOL=opencode            # regenerate only one tool's adapter/view
make template-sync PREVIEW=1                # show the incoming governance diff, write nothing
```

What it syncs (the governance layer):

- `.github/skills/`, `.github/skills-external/`, `.github/agents/`
- `.github/*.md` governance: `architecture`, `standards`, `domain-boundaries`, `sdlc`,
  `orchestration`, `automation`, `portability`
- `adapters/templates/`

It then re-applies your package rename to the pulled files (so e.g. `.github/portability.md`
keeps your package name) and runs the skills-sync engine to regenerate native views/adapters.
The synced version is recorded in `.template-version`.

What it does NOT touch: `src/`, `tests/`, `benchmarks/`, `data/`, `memory/`, `Makefile`,
`scripts/`, `adapters/registry.toml` (local tool config — review it by hand if the template
changes its tool set). `TOOL` accepts `all` (default) or `opencode | claude | antigravity |
codex | copilot`. Override the manifest via `[template_sync] governance_paths` in
`adapters/registry.toml` if needed.

After it runs, review with `git diff`, then `make check-sync && make check`, and commit
(ideally on a branch). If your project locally customized a governance file, the overwrite
surfaces in `git diff` for you to reconcile.

## Synchronization ownership and protocol

`adapters/registry.toml` declares the versioned synchronization contract under
`[template_sync]`. A registry without this block is a legacy protocol `0`
consumer; this template currently declares protocol `1`.

The contract separates two channels that must never be applied together:

| Channel | Ownership | Update method |
|---|---|---|
| `governance_paths` | Rules, skills, agents, governance documents, and adapter templates owned by the upstream template `ml-python-base` | Selective sync from an immutable release, followed by generated adapter refresh and review |
| `platform_paths` | Sync engine, bootstrap/release scripts, Make targets, registry structure, package metadata, and locks | Separate compatibility review and pull request; never copied by governance sync |

The registry is the machine-readable inventory. The current governance channel
contains only:

- `.github/skills/`, `.github/skills-external/`, and `.github/agents/`;
- `.github/architecture.md`, `standards.md`, `sdlc.md`, `orchestration.md`,
  `automation.md`, and `portability.md`;
- `adapters/templates/`.

Two paths are deliberately outside it and survive every sync:
`.github/domain-boundaries.md`, which carries this repository's layer rules,
and `.github/skills-project/`, which holds the development skills this
repository owns (ADR-0018). `git checkout <ref> -- .github/skills` touches
`.github/skills/` and what is under it, never a sibling that merely shares the
prefix. `tests/test_project_skills_ownership.py` runs the real
`scripts/template_sync.py` against a fixture upstream release in a copy of the
repository, then the copy's engine and `check`, and fails unless the project
skills are still discovered and projected afterwards.

The platform inventory contains `src/langchain_agent/skills_sync/`, template
bootstrap/sync scripts, `Makefile`, `adapters/registry.toml`, `pyproject.toml`,
and `uv.lock`. Listing a platform path does not authorize automatic copying.

### Consumer-specific behavior

A consumer may keep operational configuration outside the governance allowlist.
It must not edit a governed path and treat that edit as a second authoritative
copy. A useful experiment can temporarily override generated views at runtime,
but promotion requires an issue and pull request back to `ml-python-base`.

The initial lab audit found three relevant differences:

| Path | Classification | Resolution |
|---|---|---|
| `src/langchain_agent/skills_sync/renderer.py` | Shared platform improvement required for skill ablation | Promoted to this template with compatibility tests in the shared-engine alignment change |
| `.github/automation.md` | Consumer is behind the authoritative dependency drift guard | Reconcile through a future tagged governance sync |
| `.github/portability.md` | Mix of shared guidance and lab-specific gateway configuration | Keep shared provider guidance here; move lab-only runtime details outside governed paths before adoption |
| `src/langchain_agent/skills_sync/discovery.py` | Downstream-only platform change: reads `.github/skills-project/` (ADR-0018). Upstream's engine does not | Propose upstream. Until it lands, carry it across when adopting an upstream engine; `tests/test_project_skills_ownership.py` fails if project skills stop being projected |

Generated native views remain derived artifacts. A consumer must regenerate
them with `make sync-skills` after governance sync and must not promote a manual
edit from `.claude/`, `.opencode/`, `.codex/`, `.agents/`, or generated adapter
regions back into the source channel.

### Bootstrapping an older project (first adoption)

A project created before `make template-sync` existed has no `scripts/template_sync.py` yet,
so it cannot pull the command that pulls everything else. Do the first adoption once via the
full sync (`make template-sync-merge`), or copy `scripts/template_sync.py` plus the
`template-sync` Makefile target across by hand. After that, `make template-sync` works on every
later update.

## Releasing the template (maintainers)

Downstream projects pin to **semver tags** (`vX.Y.Z`). To cut a release from the template:

1. Add a `## [X.Y.Z]` section to `CHANGELOG.md` describing what changed.
2. Run `make template-release VERSION=X.Y.Z` — bumps `pyproject.toml`, commits, and creates an
   annotated tag `vX.Y.Z`.
3. Push: `git push origin main --tags`.

Downstream then adopts it with `make template-sync REF=vX.Y.Z` (or `make template-sync` for the
latest tag).

## Apply full template changes

Choose one strategy depending on your repository history policy.

### Option A: Merge (safer for shared branches)

```bash
make template-sync-merge
```

Behavior:

- Requires a clean working tree.
- Creates a merge commit (`--no-ff`).
- Stops on conflicts and prints next steps.

### Option B: Rebase (linear history)

```bash
make template-sync-rebase
```

Behavior:

- Requires a clean working tree.
- Replays local commits on top of template branch.
- Stops on conflicts and prints next steps (`git rebase --continue` / `git rebase --abort`).

## Conflict Resolution Recommendations

When conflicts happen:

1. Check conflicted files:

```bash
git status
git diff --name-only --diff-filter=U
```

2. Resolve each file manually or with your merge tool.
3. Continue according to strategy:
   - Merge: `git add <files>` then `git commit`
   - Rebase: `git add <files>` then `git rebase --continue`

Optional (recommended) to reuse repeated resolutions in future syncs:

```bash
git config rerere.enabled true
```

## Notes

- These targets intentionally fail on dirty working trees to avoid accidental mixing of unrelated local changes with template sync changes.
- You can run them from any branch, but typically this is done from your default branch before feature work.

## Post-sync checklist

`make template-sync` replaces every path in `governance_paths`, which includes
`.github/skills`. Anything project-local in there is gone until you restore it.

After each sync:

1. `ls .github/skills/certification_audit.md` — this repository's own skill. If
   the sync removed it, restore it from git history and re-run `make sync-skills`.
2. `.github/skills-project/` needs nothing: the sync never touches it. Do
   check whether the release added a governed skill with the same name as a
   project skill; the project skill wins, which may hide an upstream
   improvement worth merging by hand.
3. `make check-sync` — confirms the generated native layouts match the sources.
4. `make check` — the ordinary gate.

See `memory/learnings.md` for why this is a checklist rather than something the
tooling prevents.
