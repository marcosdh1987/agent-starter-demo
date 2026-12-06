# Skills Management

## Engine overview

Skill/adapter/agent projection is handled by a single declarative engine —
`src/agent_starter_demo/skills_sync` — driven by the registry at
`adapters/registry.toml`. **Adding a new AI tool is one `[[tool]]` entry** in that
registry (plus a Jinja2 template under `adapters/templates/`); no Makefile edit is
needed. The Makefile targets are thin wrappers:

| Target | Engine command | Purpose |
|---|---|---|
| `make setup-claude-skills` | `link --tool claude` | Symlink native Claude skills |
| `make setup-opencode-skills` | `link --tool opencode` | Symlink native OpenCode skills |
| `make setup-antigravity-skills` | `link --tool antigravity` | Copy native Antigravity skills + manifest |
| `make render-adapters` | `render` | Regenerate the managed skill region in each adapter |
| `make sync-agents` | `agents` | Project governed agents into native formats |
| `make sync-skills` | `sync` | ingest + link + agents + render (one-shot) |
| `make check-sync` | `check` | Fail if any generated artifact is stale (CI gate) |
| `make purge-external-skills` | `purge` | Reset external skills + native views |

This project supports these skill sources:

- Internal/governed skills: `.github/skills/`. If you adopt the optional
  governance sync (`docs/template-sync.md`), this directory belongs to your
  governance repository and is overwritten by `make template-sync`
- Project-owned skills: `.github/skills-project/`, owned by this repository and
  never touched by `make template-sync` (see Project-owned skills below)
- External ad-hoc skills (installed by CLI tools): `.agents/skills/` (fallback: `.agent/skills/`)

Claude Code uses a generated native adapter layout for internal and synced external skills:

- `.claude/skills/<skill-name>/SKILL.md`

Antigravity uses a generated native workspace layout for the same governed skills:

- `.agents/skills/<skill-name>/SKILL.md`
- `.agents/rules/GEMINI.md`

Generate it from governed skills with:

```bash
make setup-claude-skills
make setup-antigravity-skills
```

The generated Claude files are symlinks back into `.github/skills/`, `.github/skills-project/` and `.github/skills-external/<skill-name>/`. The generated Antigravity files are copied into `.agents/skills/` together with a hidden manifest used to distinguish governed output from newly installed ad-hoc skills. Governed folders remain the source of truth.

## Internal skill shapes

A skill is either only prose, or prose plus the files it runs. Both shapes live in
`.github/skills/`, and the engine discovers them uniformly:

| The skill is… | On disk | `Skill.is_bundle` |
|---|---|---|
| A single `.md`, no helper files | `.github/skills/<name>.md` | `False` |
| Prose plus scripts, templates or references | `.github/skills/<name>/SKILL.md` with the helpers beside it | `True` |

The skill **name** comes from the file stem or the folder name, never from the
frontmatter. A folder without `SKILL.md` is not a skill and is skipped silently, so
supporting directories cannot be mistaken for one. Internal and external skills are
ordered independently of shape — internal skills sort by name, then external ones.

Shape and provenance are independent axes. External skills
(`.github/skills-external/`) are always bundles because that is how vendors ship
them; internal skills choose. Code that cares about the on-disk layout must branch on
`Skill.is_bundle`, never on `Skill.kind` — an internal bundle projects exactly like an
external one.

Projection covers both shapes:

- **Symlink tools** (Claude Code, OpenCode, Codex) get `SKILL.md` linked for a flat
  skill, and one link per top-level entry for a bundle.
- **The copy tool** (Antigravity) copies the tree with `shutil.copy2`, preserving the
  executable bit, so a bundled `.sh` stays runnable in the projected view. Folder
  digests hash content only, so file modes never move a manifest hash.

When a skill invokes a bundled script, point the agent at the **governed** path
(`.github/skills/<name>/<script>`), never at a native copy — native views are torn
down and rebuilt on every `make sync-skills`.

Internal skills in `.github/skills/`:

- `brainstorm_quick`
- `create_domain_contract`
- `create_mle_agent_package`
- `create_repository_interface`
- `create_use_case`
- `execute_engineering_task`
- `generate_e2e_tests`
- `generate_implementation_docs`
- `generate_migration_plan`
- `plan_and_execute_feature`
- `refactor_to_clean_architecture`
- `research_current_info`
- `retrospective`
- `systematic_debugging`
- `validate_module_structure`
- `verify_changes`

## Project-owned skills

The optional governance sync (`make template-sync`, see
`docs/template-sync.md`) overwrites `.github/skills/` with the release of the
governance repository you point it at, so a skill written for this repository
and kept there is lost at the next sync. Skills this repository owns live in
**`.github/skills-project/`** instead (ADR-0018):

- The directory is deliberately absent from `governance_paths` in
  `adapters/registry.toml`, the same carve-out that protects
  `.github/domain-boundaries.md`.
- `skills_sync` discovers it as a third source. Its skills are ordinary
  internal skills: same two shapes as above, projected to every tool, listed
  under "Internal skills" in every adapter.
- On a name collision a project skill wins over a governed one, as an
  internal skill wins over an external one.
- `tests/test_project_skills_ownership.py` runs the sync's own checkout step
  against a real Git repository and fails if a project skill would be
  touched, or if a governance path ever covers the directory.

Current project skills:

| Skill | What it carries |
|---|---|
| `build_browser_agent` | How to build a browser-backed agent: when a browser is needed, enabling the capability (`make browser-install`), threading, sessions, extraction, security, testing, proactive observation. Learned in a production browser agent built from this template; see `docs/browser-automation.md` |

## Ideation routing: `brainstorm_quick` vs external `brainstorming`

Two ideation skills coexist on purpose. Route between them explicitly:

| Situation | Skill | Why |
|---|---|---|
| Scoped feature, quick exploration, no formal spec needed | `brainstorm_quick` (internal) | Lightweight: diverge → weigh → converge → hand off to `plan_and_execute_feature`. Nothing persisted. |
| New feature, creative work, or design-impacting change | `brainstorming` (external) | Hard design gate: written spec under `docs/`, explicit user approval, then hand off to `writing-plans`. |

Start with `brainstorm_quick` when unsure and escalate to `brainstorming` if
design-impacting decisions emerge. The routing criteria also live in the
`brainstorm_quick` skill itself ("When to use which ideation skill") so every AI
tool sees them natively.

Caveats of the external `brainstorming` skill (do **not** edit it in
`.github/skills-external/` — changes are overwritten on the next sync):

- Its optional **visual companion** runs a local Node.js server
  (`scripts/` inside the skill). Node.js is not a repo dependency; the skill
  falls back to text-only brainstorming when it is unavailable or declined.
- It references sibling skills with the `superpowers:` namespace prefix
  (e.g. `superpowers:writing-plans`). Not every tool resolves that prefix —
  the same skills are available here without the prefix (`writing-plans`,
  `executing-plans`, etc.).

## Sync external skills to governed layout

Use:

```bash
make sync-skills
```

Example external install before sync:

```bash
npx skills add https://github.com/wshobson/agents --skill langchain-architecture
```

What it does:

1. Detects external source in this order:
   - `.agents/skills/`
   - `.agent/skills/`
2. Copies each valid skill directory (`SKILL.md` plus any supporting files) to:
   - `.github/skills-external/<skill-name>/`
3. Skips invalid folders without `SKILL.md`
4. Keeps existing `.github/skills-external/` entries unless explicitly purged
5. Regenerates a governed `skills-lock.json` from synced skills (hash + timestamp)
6. Cleans installer artifacts after sync:
   - removes `.agent/skills/`
7. Refreshes `.claude/skills/`, `.opencode/skills/`, and `.agents/skills/` so Claude
   Code, OpenCode, and Antigravity discover internal and external skills natively
8. Regenerates the managed skill region inside every adapter file (`CLAUDE.md`,
   `OPENCODE.md`, `AGENTS.md`, `.github/copilot-instructions.md`,
   `.agents/rules/GEMINI.md`) so the skill lists never drift
9. Projects governed agents (`.github/agents/`) into `.claude/agents/` (markdown),
   `.opencode/agents/` (markdown + `permission` map), and `.codex/agents/` (TOML)

## Adapter skill regions and the drift gate

Each adapter file carries a machine-managed block between sentinels:

```
<!-- BEGIN GENERATED SKILLS (managed by skills_sync; do not edit) -->
...generated skill list...
<!-- END GENERATED SKILLS -->
```

Only that block is generated; the surrounding governance prose stays hand-written.
`make check-sync` (run in CI) fails if any adapter region, native view, manifest,
lock file, or projected agent is stale relative to the governed sources — so the
lists can never silently drift. Fix drift with `make sync-skills`.

## Safety behavior

- If no external source exists, command exits successfully (`0`) without failing CI.
- If source exists but has no skill folders, command exits successfully.
- If a skill folder is malformed, it is skipped and reported.
- `skills-lock.json` is always refreshed from `.github/skills-external/`.
- Generated Antigravity skills are skipped on re-sync by comparing against `.agents/skills/.generated-manifest.tsv`.
- Cleanup only removes legacy `.agent/skills/`; `.agents/skills/` is now preserved as native Antigravity output.

## Recommended workflow

1. Keep internal curated skills in `.github/skills/`.
2. Run `make setup-claude-skills` after internal skill changes so Claude Code can discover them natively.
3. Run `make setup-antigravity-skills` after internal skill changes so Antigravity can discover them natively.
4. Install/update external skills via your CLI tool (for example `npx skills ...`).
5. Run `make sync-skills` to normalize external vendor skills into `.github/skills-external/` and refresh both `.claude/skills/` and `.agents/skills/`.

## Purge external skills (reset template)

Use:

```bash
make purge-external-skills
```

What it does:

1. Removes all synced external skills from `.github/skills-external/`
2. Removes temporary legacy installer folders (`.agent/skills/`) and resets generated `.agents/skills/`
3. Removes governed lock metadata (`skills-lock.json`)
4. Recreates `.github/skills-external/` as an empty folder
5. Refreshes `.claude/skills/` so external native links are removed
6. Refreshes `.agents/skills/` so only governed internal skills remain available to Antigravity
