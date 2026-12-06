# Project Initialization (`make init`)

How to turn a fresh clone of this template into a new, named project. The
AI-facing counterpart of this document is the internal skill
`bootstrap_project` (`.github/skills/bootstrap_project.md`), which guides any
supported AI tool through the same flow.

## Quickstart

```bash
# GitHub → "Use this template" → your new repo, then:
git clone git@github.com:<you>/my_project.git && cd my_project
make init NAME=my_project TYPE=tool_loop
# or, keeping optional features:  make init NAME=my_project TYPE=tool_loop WITH=inspector,browser

# Delivery telemetry, already wired by init — confirm it (no local stack).
make observability-doctor
```

`TYPE` picks the shape of the agent graph you start from. It defaults to
`reflection`, which is what the template has always shipped.

| `TYPE` | Shape | Good for |
|---|---|---|
| `reflection` | model → tools → critic → model | Open-ended questions where a second pass helps |
| `tool_loop` | model → tools → model | Most agents. Tools without a critic on every turn |
| `minimal` | model → answer | Classification, extraction, routing |

See `blueprints/README.md`. The choice is not a one-way door: the graph is one
file, and swapping it later is copying a different builder.

## Optional features (`WITH=`)

A new project starts small. Three capabilities of the template are **left out
unless you ask for them**, the same way the blueprints you did not choose and
the exam study material are:

| `WITH=` | What you get | Files it adds to your project |
|---|---|---|
| _(nothing, the default)_ | The agent, its tools, memory, the API and the CLI | — |
| `inspector` | A local, offline viewer of what each run did, step by step (`make inspector`). See `docs/agent-inspector.md` | 10 modules, 5 test files, 1 example, 1 doc |
| `skills` | Runtime skills: several specialisations in one agent, disclosed on demand (`make skills-demo`). See `docs/runtime-skills.md` | 5 more modules, 4 test files, 2 examples and their skill folders, 1 doc. **Also keeps `inspector`**, which its demo and tests record through |
| `browser` | Read web pages in a real browser: one read-only tool, an origin allowlist, a thread that owns Chromium (`make browser-demo`). See `docs/browser-automation.md` | 14 modules, 7 test files, 1 example and its local web app, 1 doc. Playwright stays an extra: run `make browser-install` |

```bash
make init NAME=my_project TYPE=tool_loop                  # neither: the small agent
make init NAME=my_project TYPE=tool_loop WITH=inspector   # plus the run viewer
make init NAME=my_project TYPE=tool_loop WITH=skills      # plus skills (and the inspector)
make init NAME=my_project TYPE=tool_loop WITH=browser     # plus browser automation
make init NAME=my_project TYPE=tool_loop WITH=skills,browser  # both, and the example that joins them
```

Some files belong to a *combination* of features rather than to one
(`COMBINED_FEATURE_PATHS` in `scripts/init_project.py`). The browser tool
behind a runtime skill (`examples/browser_skills_agent.py`, its skill folder
and its test) is kept only when both `skills` and `browser` are.

Three things are worth knowing before choosing:

- **Leaving a feature out removes code, not behaviour.** Both are off at
  runtime by default even in this template, and an agent that does not enable
  them never imports them. `WITH=` decides how much code your project carries
  to read, test and maintain: a generated project has 95 Python modules
  without them, 105 with the inspector and 110 with both, and about 220
  fewer tests to run.
- **Nothing else changes.** The agent, `build_local_tools`, MCP and peer
  tools, conversation memory, the service contract, the API and Studio are
  the same either way, and the project passes the same `make ci`.
- **A left-out feature fails loudly, not strangely.** `make inspector`,
  `make skills-demo` and the `browser-*` targets say the feature was not
  included, and setting `INSPECTOR_ENABLED=true` without the inspector stops
  at startup with the same message.
- **The browser needs one more step.** `WITH=browser` keeps the code, but
  Playwright is the `browser` extra and Chromium a separate download, so
  neither is installed by `make init`. Run `make browser-install`. The
  development skill `build_browser_agent` travels into every project either
  way: a coding assistant asked for a browser agent learns from it that the
  feature exists and how to add it.

### Adding one later

The choice is not permanent, but there is no command for it: the files come
from a copy of this template, with the package name replaced. From your
project's root, with `T` pointing at a checkout of `ml-langchain-agent`:

```bash
T=/path/to/ml-langchain-agent
PKG=my_project
FEATURE=inspector

while IFS= read -r p; do
  dest=$(echo "$p" | sed "s/langchain_agent/$PKG/")
  mkdir -p "$(dirname "$dest")"
  rsync -a --exclude __pycache__ "$T/$p" "$(dirname "$dest")/"
  grep -rl langchain_agent "$dest" | xargs sed -i '' "s/langchain_agent/$PKG/g"   # GNU sed: drop the ''
done < <(cd "$T" && python3 -c "
import sys; sys.path.insert(0, 'scripts')
from init_project import OPTIONAL_FEATURES
print('\n'.join(OPTIONAL_FEATURES['$FEATURE']))")

make format && make check
```

For skills, run it twice: once with `FEATURE=inspector` and once with
`FEATURE=skills`. For the browser, run it with `FEATURE=browser`, then
`make browser-install`; if the project also has skills, copy the paths listed
under `COMBINED_FEATURE_PATHS[("browser", "skills")]` the same way. The list
of paths comes from the template itself, so the recipe stays right when a
feature gains a file.
Take the template at the same version your project was created from, or expect
to reconcile differences in the shared modules.

## What `make init` chains

`make init` runs `scripts/init_project.py` and then chains:

1. `make install` — recreates `.venv` and regenerates `uv.lock` under the new
   package name (the lock file is never text-rewritten).
2. `make setup-hooks` — installs the pre-commit hook plus the `post-commit` and
   `post-checkout` hooks that feed the Engineering Delivery Observatory. Chained
   here on purpose: telemetry that has to be switched on later is telemetry that
   never gets switched on.
3. `make sync-skills` — rebuilds native skill/agent views and adapter regions,
   proving the renamed sync engine (`python -m <name>.skills_sync`) resolves.
4. `make template-remote-setup` — adds the `template` git remote so the
   project can keep receiving template updates (see `docs/template-sync.md`).
5. `make ci` — read-only quality gate (`make check` + `make check-sync`).

## Delivery telemetry from the first branch

After `init`, the git hooks and the Claude Code hooks are in place, so work units
are derived from branches with no further action. Two settings in `.env` decide
where the data goes and what it is measured against:

| Setting | Why it matters |
|---|---|
| `OBSERVABILITY_ENDPOINT` | The central Engineering Delivery Observatory (`ai-gateway`). This template only *emits*; there is no local collector to start. `project` and `repository` are dimensions, so one endpoint serves many repositories. Leave the `localhost:8095` default only while running the Observatory locally. |
| `OBSERVABILITY_TRUNK_BRANCHES` | The branch you merge into. Change size is measured from the merge base with it; without it, size cannot be measured and the snapshot says so rather than reporting zero. |

`make observability-doctor` confirms all of it, including which integration
branch resolved, and reports a backend that is down as a warning rather than a
failure. The first commits of a new project land on trunk, which is measured
like any other branch as a daily activity window. See
`docs/engineering-delivery-observatory.md`.

Preview everything without writing a byte:

```bash
python3 scripts/init_project.py --name my_project --dry-run
```

## What the script does

`scripts/init_project.py` is stdlib-only so it runs on a fresh clone before
any virtual environment exists. Steps:

- Validates the name (lowercase snake_case, not a Python keyword or reserved
  word) and derives the dist name (`my_project` → `my-project`).
- Refuses to run if the git tree is dirty (override with `--force`) or if
  `src/langchain_agent` no longer exists (already initialized).
- Purges stale `__pycache__` directories under `src/` and `tests/`.
- Renames `src/langchain_agent` → `src/<name>`.
- Removes the optional features not named in `WITH=` (see above).
- Copies the chosen blueprint over
  `src/<name>/infrastructure/graph/builder.py`, then **deletes `blueprints/`**.
  The blueprints are a menu, not a dependency; once you have chosen, the rest
  are dead weight.
- **Deletes the certification study material**: `learning/`, the `D1`–`D5`
  notebooks, `docs/certification-map.md`, the design spec, and the tests that
  cover them. A new project should not carry exam material — the template
  repository keeps all of it.
- Rewrites `langchain_agent` / `ml-langchain-agent` across an explicit allowlist
  (`pyproject.toml`, `Makefile`, `adapters/registry.toml`, docs, agents
  README, notebook kernel name, devcontainer name, and all Python sources).
- **Preserves every line containing the upstream template URL**
  (`git@github.com:...ml-python-base.git`): `TEMPLATE_REPO` in the `Makefile`
  and the example in `docs/template-sync.md` must keep pointing at the
  governance template or `make template-sync` breaks.
- Creates `.env` from `.env.example` if absent. Review it afterwards — model
  endpoints default to localhost and are machine-specific. `.env` is
  gitignored; never commit it.

## After init

- Review the diff and commit the initialization as a single commit.
- Point `origin` at your new project's repository.
- Start work through the governed flow: `brainstorm_quick` (scoped ideation)
  or the external `brainstorming` skill (design-gated work), then
  `plan_and_execute_feature`. See `docs/skills-management.md` for the
  ideation routing table.

## Template-sync caveat after rename

Future `make template-sync-merge` runs pull upstream changes that still live
under `src/langchain_agent/`. Git's rename detection usually maps them onto
`src/<name>/`, but upstream edits to lines the rename rewrote (e.g. import
statements) will surface as merge conflicts — resolve them keeping your
package name.

## What init does not rewrite

The `run-api` / `run-question` / `run-interactive` Makefile targets and the
`[project.scripts]` console script all reference the packaged entrypoints
(`langchain_agent.interface.api.app:app` and
`langchain_agent.interface.cli.main`). `make init` rewrites the package name in
them like everywhere else, so they keep working under the new name — but the
console script itself is still called `langchain-agent`. Rename it in
`pyproject.toml` if you want it to match your project.
