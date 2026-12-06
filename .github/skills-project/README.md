# Project-owned development skills

Skills in this directory belong to **this repository**, not to the upstream
governance template (`ml-python-base`).

| Directory | Owner | Overwritten by `make template-sync`? |
|---|---|---|
| `.github/skills/` | upstream governance template | **yes**, the whole directory |
| `.github/skills-project/` | this repository | **no**: absent from `governance_paths` |
| `.github/skills-external/` | vendored third parties | yes |

`make sync-skills` projects all three into `.claude/skills/`, `.codex/skills/`,
`.opencode/skills/` and `.agents/skills/`, and lists project skills with the
internal ones in every adapter. A project skill wins over a governed skill of
the same name.

Put a skill here when it carries knowledge this repository earned and upstream
does not have, such as `build_browser_agent`. Same formats as `.github/skills/`:
a flat `<name>.md`, or a `<name>/` folder whose entry point is `SKILL.md`.

See `docs/skills-management.md` → Project-owned skills, and
`tests/test_project_skills_ownership.py` for the guarantee.
