---
paths:
  - "notebooks/**"
---

# Notebooks

You are editing a tutorial notebook. It is a consumer of the package, exactly
like a downstream user, so reaching into `infrastructure` to show a concrete
adapter is the point rather than a violation.

## Never install from a cell

Do not shell out to `uv add`, `pip install`, or anything that mutates
`pyproject.toml` or `uv.lock`. Every dependency is declared in `pyproject.toml`
and locked; a notebook that installs its own is a lockfile drift waiting to
happen.

For an optional dependency, *check* for it and degrade — see
`notebooks/MCPTool_Tutorial.ipynb` section 1, which prints the `uv add` command
to run in a shell rather than running it.

## Run without credentials wherever possible

Guard anything needing an API key and print `[SKIPPED] <label>: <reason>` instead
of raising. The pattern is in `LangChainChain_UsageTutorial.ipynb` cell 6 —
`provider_package_status`, `check_*_ready`, `run_provider_demo`. Reuse it.

A reader without keys should still get value from most of the notebook.

## Conventions

- Numbered `## N. Title` sections, markdown and code alternating ~1:1
- A cell 0 with prerequisites (`make install`) and a numbered outline
- Print-driven output with aligned labels; ASCII or Mermaid diagrams, not images
- A closing "Architecture summary" cell
- Outputs stripped — `nbstripout` runs in `make format` and pre-commit

## What linting applies

`make check` does not lint notebooks. Pre-commit does, with `T20`, `E402`,
`F401`, `ARG001`, `RUF005` and `TID251` relaxed. Nothing executes them in CI, so
correctness is on you.
