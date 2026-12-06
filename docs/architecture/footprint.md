# Footprint baseline (2026-11-30)

What a default agent costs to install, start and hold in memory, measured on
the locked environment. It exists because the template's "opt-in" rule used to
be stated as a count of imported modules, and that count missed real costs.

Reproduce the runtime half with `make footprint`. Hardware: Apple silicon
macOS, Python 3.11.9. Times are medians of five fresh interpreters on an idle
machine; treat them as relative, not absolute.

## 1. Installation

A production-style install: the locked dependencies without the dev group.

```bash
uv venv /tmp/fp --python 3.11
uv export --locked --no-dev --no-emit-project --format requirements-txt -o /tmp/fp.txt
uv pip install --python /tmp/fp/bin/python -r /tmp/fp.txt
uv pip install --python /tmp/fp/bin/python --no-deps .
uv run python scripts/footprint.py --python /tmp/fp/bin/python \
  --site-packages /tmp/fp/lib/python3.11/site-packages
```

| Measure | Value |
|---|---|
| Installed size | **200 MB** (217 MB on disk) |
| Distributions | **144** |
| Direct dependencies declared | 22 |
| This package | 0.8 MB |

The largest entries, and what brings each in:

| Entry | MB | Brought in by | Needed by a default agent |
|---|---|---|---|
| cryptography | 24.0 | google-auth, langfuse | no |
| numpy | 22.4 | langchain-community, langchain-aws | no |
| botocore + boto3 | 20.3 | langchain-aws | only with Bedrock |
| debugpy | 12.5 | ipykernel | no |
| langchain_community | 9.1 | declared directly | only with the Wikipedia tool |
| sqlalchemy | 8.9 | langchain-community | no |
| google | 7.4 | langchain-google-genai | only with Gemini |
| openai | 6.7 | langchain-openai | only with OpenAI or LM Studio |
| anthropic | 6.5 | declared directly | only with Anthropic |
| zmq, jedi, IPython, tornado, prompt_toolkit, pygments | about 21 | ipykernel | no |
| langfuse + opentelemetry | 6.1 | declared directly | only with Langfuse on |

### What a narrower install would weigh

Installed into clean environments at the locked versions, sized with `du`:

| Dependency set | On disk | Distributions |
|---|---|---|
| Today: everything | 217 MB | 144 |
| Today minus `ipykernel` and `nbstripout` | 172 MB | 113 |
| Core + OpenAI provider + FastAPI | 39 MB | 49 |
| Core + OpenAI provider | 37 MB | 43 |
| Core + Anthropic provider | 31 MB | 41 |

"Core" is `langchain`, `langgraph`, `httpx`, `pydantic-settings` and
`python-dotenv`. These sets were measured, not shipped: the package still
declares every provider and integration as a base dependency. See §4.

## 2. Startup and memory

Each step in a fresh interpreter, with one provider configured (OpenAI, a
placeholder key), no `.env`, and every outbound socket refused.

| Step | Before | After | Change |
|---|---|---|---|
| `import agent_starter_demo.agent`: time | 0.36 s | **0.20 s** | −44% |
| `import agent_starter_demo.agent`: peak RSS | 88 MB | **70 MB** | −18 MB |
| `import agent_starter_demo.agent`: modules loaded | 1 394 | **895** | −499 |
| Import and build `Agent()`: time | 0.60 s | **0.43 s** | −28% |
| Import and build `Agent()`: peak RSS | 119 MB | **99 MB** | −20 MB |
| Import the HTTP app: time | 0.42 s | **0.26 s** | −38% |
| Import the HTTP app: peak RSS | 96 MB | **78 MB** | −18 MB |
| Bare interpreter, for scale | 0.00 s, 19 MB | | |

"Before" is the tree immediately before the change. "After" is the same tree with one change:
the Langfuse SDK is imported when Langfuse is enabled, where it used to be
imported at module top by `infrastructure/observability.py` and
`infrastructure/prompts/loader.py`. With tracing off it accounted for 145 ms of
a 383 ms import, and it pulled in numpy and the OpenTelemetry SDK.

The first start after an install is slower (about 4 s to build an agent) while
Python writes bytecode caches. That is a property of the install, not of the
template.

Network: zero connection attempts in every step. Building an agent constructs
a provider client and does not call it.

## 3. What a default agent loads

Third-party packages of interest, after `Agent()` with the OpenAI provider:

| Loaded | Not loaded |
|---|---|
| langchain_core, langgraph, pydantic, httpx | langfuse (since this change), mcp, langchain_mcp_adapters |
| openai, langchain_openai (the configured provider) | fastapi, starlette, uvicorn |
| langsmith, and through it the OpenTelemetry *API* package | anthropic, boto3, langchain_aws, langchain_google_genai, langchain_ollama |
| langchain_community (import of the Wikipedia tool module) | numpy, sqlalchemy, wikipedia, IPython, ipykernel |

Modules of this package loaded by `from agent_starter_demo.agent import Agent`:
**39** (28 with code, 11 package `__init__` files). None belongs to an opt-in
capability: no inspector, skills, subagents, MCP, peer-agent, batch or
interface module.

`tests/test_default_footprint.py` turns this section into a guard. It builds
and runs a default agent in a fresh interpreter with sockets refused and fails
if an opt-in package or subpackage is imported.

## 3a. After the dependency changes (same day)

Two later changes moved these numbers. `ipykernel` and `nbstripout` left the
base dependencies for the dev group, and the lock moved to `langchain` 1.5 and
`langgraph` 1.2 (`dependency-upgrade-plan.md`, U1).

| Measure | Before | After |
|---|---|---|
| Installed size (no dev group) | 200 MB | **150 MB** |
| Distributions | 144 | **117** |
| Modules loaded building a default `Agent` | 1 822 | 2 118 |
| Peak RSS, default `Agent` | 99 MB | 110 MB |
| Peak RSS, package import | 70 MB | 82 MB |
| Time to import the package | 0.20 s | about 0.30 s |
| Time to import and build `Agent()` | 0.43 s | about 0.52 s |

The install shrank by a quarter. The runtime grew: the newer `langchain-core`
imports more, and that gave back about half of what the lazy Langfuse import
had saved. Memory and import time are still below the original 119 MB and
0.36 s. The "after" times were measured twice with other jobs running on the
machine, so treat them as an upper bound and re-run `make footprint` on an
idle one before quoting them.

## 4. Findings

1. **Runtime cost was mostly one eager import.** Fixed in this change; see §2.
2. **Install cost is where a simple agent overpays.** It installs 144
   distributions and 200 MB to use about 42 and 35 MB. Nothing is loaded that
   should not be, but everything is installed. Backlog B-23.
3. **The notebook kernel was a runtime dependency.** `ipykernel` and
   `nbstripout` were in `[project] dependencies`, so an image built from the
   wheel carried debugpy, Jupyter and ZeroMQ. Moved to the dev group; see §3a.
4. **Module counts mislead.** The package's own count was correct at 38 while
   500 third-party modules loaded behind one import.

## 4a. Browser automation (2026-12-01)

The opt-in browser capability (ADR-0017, `docs/browser-automation.md`) was
measured against this baseline with `make footprint`, before and after, on the
same machine:

| Measure | Before | After |
|---|---|---|
| Installed distributions (development environment) | 175 | 175 |
| `import agent_starter_demo.agent`: package modules / all modules | 39 / 1 337 | 39 / 1 337 |
| Import and build `Agent()`: package modules / all modules / peak RSS | 39 / 2 228 / 117.7 MB | 39 / 2 228 / 117.7 MB |
| Import the HTTP app: package modules / all modules | 46 / 1 409 | 46 / 1 409 |
| Network attempts | none | none |

Timings moved by 0.02 s or less, within single-run noise. Playwright is the
`browser` extra and absent from the default install;
`tests/test_default_footprint.py` now also fails if Playwright or a browser
module is imported by a default agent, or if Playwright becomes a base
dependency. What a project that opts in pays is in
`docs/browser-automation.md` → What it costs.

## 5. Limits of these numbers

- One machine, one Python version, one provider. Other providers load their
  own SDKs; Bedrock's is the heaviest.
- Peak RSS is `ru_maxrss` of the probe process: a high-water mark that
  includes the interpreter.
- Per-run memory growth and request latency under load were not measured. The
  only concurrency evidence is functional: `tests/test_api.py` shows `/health`
  answering during a run and two runs overlapping.
- Container image size was not measured; no image was built.
