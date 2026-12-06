# Project-owned development skills

Skills in this directory belong to **this repository**. They are never
replaced by the optional governance sync (`make template-sync`, see
`docs/template-sync.md`), which pulls the governance layer from a governance
repository you own; there is no default upstream.

| Directory | Owner | Overwritten by `make template-sync`? |
|---|---|---|
| `.github/skills/` | the governance layer (your governance repository, if you sync from one) | **yes**, the whole directory |
| `.github/skills-project/` | this repository | **no**: absent from `governance_paths` |
| `.github/skills-external/` | vendored third parties | yes |

`make sync-skills` projects all three into `.claude/skills/`, `.codex/skills/`,
`.opencode/skills/` and `.agents/skills/`, and lists project skills with the
internal ones in every adapter. A project skill wins over a governed skill of
the same name.

Put a skill here when it carries knowledge this repository earned and the
governance layer does not have, such as `build_browser_agent`. Same formats as `.github/skills/`:
a flat `<name>.md`, or a `<name>/` folder whose entry point is `SKILL.md`.

See `docs/skills-management.md` → Project-owned skills, and
`tests/test_project_skills_ownership.py` for the guarantee.
