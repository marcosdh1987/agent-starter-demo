# Learnings

> Non-obvious facts discovered while working: gotchas, why-it-is-this-way, dead ends
> to avoid. Append new entries at the top. One fact per entry.

## The `input` checkpoint holds the thread before the run's input — 2026-12-06

Measured on LangGraph 1.2.24 while making the inspector show continued
conversations. With a checkpointer, the first `debug` chunk of every run that
is given input is a `checkpoint` whose `metadata.source` is `input`, written
with `__start__` still pending (a `Command(resume=...)` run has none; its first
checkpoint is a `loop` one): its `values` are the thread as restored, **without** this run's
messages (`[]` on turn one, `[human, ai]` on turn two). The next checkpoint
(`source: loop`) is the first to include the new question. Without a
checkpointer the stream has no `checkpoint` chunks at all. A `task` chunk's
`payload.input` is the state handed to the node, narrowed to its input schema,
whether or not the node uses it.
**How to apply:** to know what a run started from, read that one checkpoint;
do not subtract `input_messages` from a later state, because `add_messages`
replaces by id and `AgentService` may carry history in the input instead
(`CHECKPOINTER=none`, where `Agent` itself wires no conversation store).
`tests/test_inspector_recorder.py::TestConversationContext` runs both paths on
the real graph, so a LangGraph change in either payload fails there.

## A thread-bound resource needs an owner thread, not a graph patch — 2026-12-01

Sync Playwright objects belong to the thread that created them, and the stock
LangGraph `ToolNode` (1.2.24 here) runs sync tools on executor threads, two
calls on two threads, even when a guard submits them one at a time.
`bot-notion-v1` patched the graph (`SequentialToolNode`) and then the API (a
single-thread actor) separately. The template fixes it once at the resource:
`infrastructure/browser/worker.py` gives the browser its own thread, and
callers submit jobs that return plain data. **How to apply:** for any
thread-affine client (sync Playwright, some GUI or COM bindings), own it on a
dedicated thread and test *thread identity* with a fake that raises off its
thread, through the real `Agent`. Ordering tests pass while the bug is live.
`tests/test_browser_tools.py` keeps the hazard itself as a test, so a LangGraph
change is noticed. Sync Playwright also refuses to start inside a running
event loop (Studio, `async def` handlers); the owner thread avoids that too.

## Playwright routing does not see HTTP redirect hops — 2026-12-01

Measured with Playwright 1.65 against a local server: a `context.route` guard
aborts a navigation started by a script, a meta refresh or an iframe before the
request is sent, but a 302 from an allowed origin to a refused one **is
requested** by the browser; only the post-navigation URL check stops its
content reaching the model. `tests/test_browser_live.py` pins each case. Also:
right after a meta refresh fires, `page.content()` raises "the page is
navigating", and `wait_for_load_state("load")` returns at once because the page
still reports its old state; `render_page` pauses and retries a bounded number
of times. And a guard sees iframe and popup navigations too, so record a block
as a refusal only for the page's own main frame. **How to apply:** never rely on
routing alone for an origin allowlist; re-check `page.url` after navigation,
block service workers (routing cannot see their requests), and do not
allowlist origins with open redirects.

## `make check` strips extras from the environment — 2026-12-01

`make check` runs `uv sync --locked --exact`, which removes anything not in the
default resolution, including an installed extra such as `browser`. That makes
the gate a proof that an opt-in feature's offline tests need no extra, but a
live test run right after `make check` fails on import. **How to apply:** run
extra-dependent commands with `uv run --extra <name> ...` (the `browser-*`
targets do), recognise the extra's package by module name rather than importing
it in code the gate covers, and skip live tests with `pytest.importorskip`.

## `ruff --select X --fix` strips `noqa` comments for rules outside X — 2026-12-01

Running `ruff check --fix --unsafe-fixes --select TC,RUF100,...` treats every
`# noqa` for a rule not in the selection as unused and deletes it; the next
full `ruff check` then fails on the `ARG002` suppressions it removed. **How to
apply:** never include `RUF100` in a narrowed `--select`; apply targeted fixes
with the narrow selection, then run the full `ruff check`.

## A blueprint's bugs only show in a generated project — 2026-11-30

The suite runs against the *installed* shape (`reflection`), so a defect in
`blueprints/minimal` or `blueprints/tool_loop` is invisible here even when a
test for it exists. Generating all three found that `minimal` carried its
iteration count across turns of a checkpointed thread, and that three new
tool tests failed on a shape with no tool node. **How to apply:** for any
change to `graph/nodes.py`, a blueprint, or a graph-level test, generate each
`TYPE` in a scratch copy and run its `make ci`:
`python3 scripts/init_project.py --name x --type T --force && make install
format sync-skills ci` (`--force` because the copy is uncommitted; `make init`
itself refuses a dirty tree). Tests that need a tool node skip on capability,
read from the installed graph (`requires_tools` in `tests/test_graph.py`).

## A checkpointed graph and the service must not both store a turn — 2026-11-30

Fixing backlog B-01 and B-02 (ADR-0015). With a checkpointer, the graph
persists the thread itself; `AgentService` also prepended the loaded history
and appended the exchange, so every threaded turn was stored twice, and
thread-less runs all shared the session id as their thread. Every
service-level test used a fake graph and a fake store, where neither can
happen. **How to apply:** a conversation behaviour is only proven against the
compiled graph with a real checkpointer (`tests/test_conversation_isolation.py`).
A store over a checkpointed graph sets `persists_runs = True` and implements
`discard`; both are optional members read with `getattr`, on purpose, so
stores in derived projects still satisfy the protocol.

## Opt-in is not a module count; and `langchain` caps `langgraph` — 2026-11-30

Two facts from measuring the footprint and probing the upgrade. First: the
package's own module count was right while the Langfuse SDK loaded at import
with tracing off (40% of import time, 500 third-party modules), because the
count only looks at `langchain_agent.*`. Import an optional SDK where it is
used, keep the module-level name patchable (`_resolve` in `observability.py`,
module `__getattr__` in `prompts/loader.py`), and trust
`tests/test_default_footprint.py` and `make footprint`, not the count.
Second: `uv lock --upgrade-package langgraph` alone stops at 1.0.10, because
`langchain 1.2.10` requires `langgraph<1.1`. Upgrade `langchain` in the same
command. A full `uv lock --upgrade` fails the suite at collection:
`langchain-community` 0.4.2 warns that it is being sunset, and the suite turns
that warning into an error by design.

## LangGraph filters a node's state by its parameter annotation — 2026-11-30

Found building the skill graph (ADR-0014). A node receives only the keys of the
type its first parameter is annotated with, not the graph's full state. The
shared nodes in `graph/nodes.py` are annotated `AgentState`, so in a graph
built on a wider schema they never saw the extra keys: `active_skills` was
written, checkpointed and visible in the stream, yet the gate read it as
empty and refused every skill tool. Nothing raised. **How to apply:** when a
builder reuses those nodes with a state schema that adds keys, register them
with `graph.add_node(name, node, input_schema=WiderState)`.
`tests/test_skill_graph.py` covers it end to end. A gate that fails closed
hides this kind of bug as "the model was refused", so check the state the node
actually received before suspecting the policy.

## The LangGraph Agent Server is not "just call build_graph" — 2026-11-30

Found restoring `make run-dev` (ADR-0010). `langgraph-api` (0.13) classifies a
graph factory by arity: 0, 1 (`config` *or* a `ServerRuntime`) or 2 params, and
refuses anything else with `GraphLoadError ... must take 0, 1, or 2 arguments`.
With one parameter it passes its own `RunnableConfig` positionally, so a
builder whose first parameter is an `AgentConfig` is wrong even when it loads.
It also calls the factory **on every request, on its event loop**, warns over
100 ms, and `blockbuster` rejects blocking I/O there (client construction, a
Langfuse prompt fetch). And it refuses graphs compiled with a checkpointer.
**Why it matters:** the old contract test only asserted the attribute existed,
so ADR-0004's new keyword parameters broke Studio with the suite green.
**How to apply:** `langgraph.json` names `infrastructure/graph/studio.py:make_graph`
(async, zero-arg, builds once off-loop, no checkpointer); the contract test and
`make studio-doctor` apply the server's arity rule. Don't lock `langgraph-cli`:
`langgraph-api` needs `starlette>=1.3.1` vs FastAPI's locked 0.52 — run it via
`uv run --with`. And read the server source, not only the docs: the docs never
state the arity rule.

## A killed `langgraph dev` leaves an orphan holding the port — 2026-11-30

After a failed graph load the dev server's reloader stays alive. `kill -9` on
it orphans the uvicorn worker (`multiprocessing.spawn`, parent PID 1) with the
port still bound, and the next `langgraph dev` **silently** picks a random port
(`Port 2024 is already in use, using port 51675 instead`), so the Studio URL in
the docs points at nothing. **How to apply:** stop it with one Ctrl+C;
`lsof -nP -iTCP:2024 -sTCP:LISTEN` finds the orphan. `make studio` runs the
doctor's port check first so the failure is loud.

## Service-seeded state hides KeyErrors from raw callers — 2026-11-30

`AgentService._initial_state` seeds `iteration`, `max_iterations` and the
counters, so every service-level test passed while `llm_call` read
`state["iteration"]` directly — and Studio, which sends only `messages`,
crashed with `KeyError: 'iteration'` on its first run. **How to apply:** nodes
read optional state with `.get(..., default)` (defaults from `config`, not
literals); `tests/test_graph_messages_only_input.py` invokes the installed
graph with a messages-only input. Any new state key needs the same treatment.

## Mermaid reserves lower-case `end`; pydantic needs `JsonValue` on 3.11 — 2026-11-30

Two small traps from the graph export and the event contract. Stripping
LangGraph's `__end__` to `end` produces a node id Mermaid parses as a keyword,
breaking the whole diagram (`domain/execution/topology.py::_mermaid_id` maps
terminals to `START`/`END` and prefixes reserved words). And a hand-written
recursive alias (`JsonValue = ... | list["JsonValue"]`) sends pydantic into
`RecursionError` on Python 3.11; use `pydantic.JsonValue`, which is a proper
`TypeAliasType`.

## Governance sync silently clobbers locally-improved governed files — 2026-08-23

`make template-sync` pulls whole directories: `.github/skills` is one entry in
`governance_paths`, so a release overwrites **every** file under it. Adopting
v0.8.0 destroyed `.github/skills/create_mle_agent_package.md`, which this repo had
improved locally on 2026-08-22 (the tool-contract work — descriptor-generated
descriptions, `ToolResultEnvelope`, the shared exception mapper, toolset-size
check, `tool_choice`, MCP tools, the escalation contract, the precondition seam).
The upstream copy carries none of it and is 366 lines shorter.

The escape hatch that exists — omitting a path from `governance_paths`, as
`.github/domain-boundaries.md` does — works at *directory* granularity only. There
is no per-file exclusion.

**So:** after every `make template-sync`, diff the governed files whose git log
postdates the previous `.template-version` stamp, not just the ones you expected to
change. `git log -1 --format=%ad --date=short -- <file>` against the stamped sync
date is the cheap test. The exception is recorded as a comment above
`governance_paths` in `adapters/registry.toml`, because the registry is the one
governance file the sync never overwrites.

Corollary: the preview (`PREVIEW=1`) renders `git diff HEAD..<ref>`, so it shows
deletions for files that exist only locally. Those are an artifact of the diff
view — `template_sync.py` uses `git checkout <ref> -- <path>`, which overwrites but
never deletes. Local-only skills are safe; locally-*modified* governed files are not.

## A tested domain module is not a wired one — 2026-08-22

The Domain 2 audit found six modules that were defined, tested, documented, and
reachable from nothing on the request path: `GuardedToolNode`, `PolicyEngine`,
`SafetyValve`, `ToolChoice`, `ToolDescriptor`, and `to_mcp_payload`. Every one
had passing tests, so the suite was green while the running agent used none of
them. The escalation signal was the costliest instance: the graph wrote
`escalated: True` and `AgentService.run` returned only the answer string, so the
API and the CLI presented truncated answers as complete ones for as long as the
feature had existed.

**Why it matters:** unit tests prove a module works, not that anything calls it.
In a template that doubles as study material, the pull toward "implement the
concept, test the concept, stop" is strong, and the gap is invisible to
`make check`.

**How to apply:** for any capability that must hold at runtime, write one test
against the *compiled graph* or the *service*, not only against the unit — see
`tests/test_graph.py::TestBuildGraph::test_a_policy_denial_stops_the_tool_in_the_compiled_graph`
and `test_a_truncated_turn_escalates_through_the_production_graph`. Grepping a
symbol for callers under `src/` is the cheap version of the same check.

## `ToolNode` cannot be invoked standalone in this LangGraph — 2026-08-22

`ToolNode(...).invoke({"messages": [...]})` raises
`ValueError: Missing required config key 'N/A' for 'tools'` outside a graph, and
passing `config={"configurable": {}}` does not help. It works when called from
inside a node function of a compiled graph (the ambient runtime context is
present) or when the node itself is compiled into a minimal `StateGraph`.

**Why it matters:** it silently shapes how the tool layer can be tested, and the
error message names neither `ToolNode` nor the real cause.

**How to apply:** test tool-node behaviour through a two-node throwaway graph —
`tests/test_graph.py::TestToolNodeErrorContract` does this. The production
wrapper `_run_tools` in `infrastructure/graph/nodes.py` relies on the same fact:
it calls `tool_node.invoke(state)` from within a node, which is legal.

## `json.JSONDecodeError` subclasses `ValueError` — 2026-08-22

A shared exception→category mapper that sends `ValueError` to `VALIDATION` will
classify a malformed API *response* as a malformed *argument*, telling the model
to fix input that was never wrong.

**Why it matters:** the two categories differ in retryability, so the
misclassification changes what the agent does next, not just what it reports.

**How to apply:** catch `json.JSONDecodeError` before calling
`categorise_exception` — `infrastructure/tools/wikipedia.py` does, with the
reason in a comment so the ordering is not "cleaned up" later.

## A blank `.env` value crashes an int|None setting — 2026-07-30

`.env.example` carries `MAX_TOKENS=` and `MAX_RETRIES=` to document the settings
without choosing values. Pydantic reads the empty string and fails to parse it as
an integer, so `AgentConfig()` raises at import time. `make init` copies
`.env.example` to `.env`, which means every freshly-initialized project was
broken until the first import — and the template itself never showed it, because
its own `.env` predates those keys.

**Why it matters:** it is invisible in the repository where the setting was
added, and it hits every downstream user who copies the example file. Any future
`int | None` or `float | None` setting has the same trap.

**How to apply:** `AgentConfig.empty_means_unset` (a `mode="before"` validator)
converts a blank string to `None`. Add new optional numeric settings to that
validator's field list. Regression tests:
`tests/test_config.py::test_blank_optional_settings_are_treated_as_unset`.

## The current Claude generation rejects `temperature` — 2026-07-30

Claude Opus 5 and Sonnet 5 return HTTP 400 if the request carries `temperature`,
`top_p` or `top_k`; the sampling parameters were removed. Haiku 4.5 still accepts
them. `build_llm` used to pass `temperature` to every provider unconditionally,
so a naive Anthropic branch fails on exactly the two models most worth using.

**Why it matters:** it is a property of the *model*, not of the factory, and it
changes as models ship. Branching on the model id inside `build_llm` puts that
knowledge in the wrong place and rots silently.

**How to apply:** `ModelSpec.supports_sampling_params` carries it, and
`_tuning_kwargs` consults the flag. Unregistered Anthropic ids default to
`False` — omitting `temperature` never fails, sending it can. See
`docs/adr/0002-anthropic-native-dual-track.md`.

## `langchain-anthropic` is coupled to a `langchain-core` floor — 2026-07-30

Each `langchain-anthropic` release pins a `langchain-core` minimum, and the jump
is not always small: 1.5.3 needs `>=1.5.2`, while 1.4.8 needs only `>=1.4.7`.
The lock is pinned at `>=1.4.8,<1.5` deliberately, to keep the resolution diff to
a handful of packages rather than a cascade through nine.

**Why it matters:** `uv` resolves to the newest compatible release, so an
unpinned add silently bumps the whole LangChain stack mid-project and makes any
regression hard to attribute.

**How to apply:** run `uv lock` and `make check` as a standalone commit before
writing any code that depends on the new package. Reasoning and the follow-up
debt: `docs/adr/0002-anthropic-native-dual-track.md`.

## `make init` rewrites only what is on its allowlist — 2026-07-30

`scripts/init_project.py` renames the package and rewrites references across an
explicit allowlist plus two globs. Anything outside it keeps importing
`langchain_agent`, and the breakage only appears in the *initialized* project,
never in the template.

`examples/**/*.py` and `blueprints/**/*.py` were both missing when they were
added, so the runnable example shipped broken into every new project.

**Why it matters:** the template's own `make check` cannot catch this. Only
running the init end to end can.

**How to apply:** when adding a top-level directory that imports the package, add
its glob to `REWRITE_GLOBS`. Verify by initializing a throwaway copy and running
its test suite — `tests/test_init_blueprints.py` covers the mechanism but not the
allowlist's completeness.

## `.github/skills` is overwritten by template-sync — 2026-07-30

`.github/skills` is listed in `governance_paths` in `adapters/registry.toml`, so
`make template-sync` replaces the whole directory from upstream. A skill written
for *this* repository — currently `.github/skills/certification_audit.md` — is
deleted by the next governance sync, silently, and the loss only shows up when
someone notices the skill is gone from `make sync-skills` output.

**Why it matters:** the same trap applies to any future project-local skill, and
the failure is quiet. `skills-lock.json` does not protect it either; that file
tracks *external* synced skills only.

**How to apply:** after every `make template-sync`, check that
`.github/skills/certification_audit.md` still exists and re-run `make sync-skills`
if it does not. **Update 2026-12-01:** `.github/skills-project/` now exists
(ADR-0018), absent from `governance_paths` and read by `skills_sync` as a third
source; new project-local skills go there. `git checkout <ref> -- .github/skills`
does not touch the sibling `.github/skills-project/` (verified, and held by
`tests/test_project_skills_ownership.py`). Moving `certification_audit.md` and
the two local exceptions there is a separate, open decision.

Related: a hand-written `.claude/skills/<name>/` directory is deleted by
`make sync-skills` itself (`skills_sync/linker.py` reconciles destructively).
`.github/skills/` is the only source of truth for an internal skill.

## Governed workflow hardened from harness audit evidence (issue #35) — 2026-07-24

The three core governance docs (`.github/architecture.md`, `standards.md`,
`domain-boundaries.md`) were tightened to close five recurring failure patterns
found across a batch of agent runs (Claude harness × Haiku/Opus, cases:
tetris-v1 + several qutebrowser/ansible/openlibrary instances). The added rules:
(1) a concrete pre-edit plan stating fix + files/symbols + verification target;
(2) a mandatory `memory/` + governance read *before* the first edit; (3) a
mandatory reproduce→isolate→hypothesize→fix→verify loop for bug fixes; (4) run
the narrowest relevant target test first, with syntax/manual only as supplements;
(5) a deterministic edge-case recipe for stateful flows (game-over/restart) plus
no lateral git/setup chores at branch finishing.

**Why it matters:** this is the baseline for the *next* improvement-cycle run. If
the changes worked, re-running the same cases through the harness should surface
fewer (ideally zero) proposals on these patterns; any that reappear mark what did
not get internalized.
**How to apply:** before re-running the cycle, diff current governance against this
entry's date. When auditing a new run, check these five behaviors first — they are
the known-weak spots. Source evidence: HEP-2026-000 →
`marcosdh1987/ml-langchain-agent#35`.

## Claude Code gateway model names must match native alias resolution — 2026-07-07

Claude Code reads the generated `.claude/agents/*.md` `model:` frontmatter for
subagents. To make gateway-routed Claude Code behave like direct Claude Code, use
Claude Code's native aliases in agent frontmatter (`opus`, `sonnet`, `haiku`,
`fable`) and pin them with `ANTHROPIC_DEFAULT_OPUS_MODEL`,
`ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, and
`ANTHROPIC_DEFAULT_FABLE_MODEL`. The gateway must expose the exact full model IDs
Claude Code resolves to (`claude-opus-4-8`, `claude-sonnet-5`,
`claude-haiku-4-5-20251001`, `claude-fable-5`). Nonstandard local aliases such as
`claude-opus-4.8-oauth` may work as legacy LiteLLM names, but they bypass Claude
Code's native alias/capability model and can produce misleading entitlement or
model-selection behavior.

## OpenCode gateway model ids mirror LiteLLM aliases — 2026-06-23

When LiteLLM exposes a model as `model_name: nim-*`, OpenCode should list the key
under `provider.gateway.models` without the provider prefix and select it as
`gateway/<model_name>` in `.env`. The NVIDIA API key stays in the gateway config;
the repo only needs `GATEWAY_BASE_URL` and `GATEWAY_TOKEN`.

## Antigravity skill manifest tracks generated ownership — 2026-06-29

`.agents/skills/.generated-manifest.tsv` is the skills_sync ownership list, not a
complete inventory of every local `.agents/skills/*/SKILL.md` directory. Runtime or
local-only skill dirs can sit beside generated skills; manifest/hash tests should
iterate manifest entries, not every local skill directory.

## How this template is wired for agents — 2026-06-22

The single source of truth for governance and skills lives in `.github/`; native
tool layouts (`.claude/`, `.opencode/`, `.agents/`, `.codex/`) are **generated** by
the `skills_sync` engine. Never hand-edit generated skill links or the region
between the `BEGIN/END GENERATED SKILLS` sentinels in adapter files — run
`make sync-skills` instead, and `make check-sync` to verify nothing is stale.

**Why it matters:** hand-edits to generated artifacts are silently overwritten and
break the CI drift gate.
**How to apply:** edit `.github/skills/*.md` (source) and regenerate.

## LM Studio is not "OpenAI with a different base_url" — 2026-09-07

Measured against a live LM Studio server (`qwen/qwen3.6-35b-a3b`) while adding the
`lmstudio` runtime provider. Four assumptions the OpenAI-compatible label invites,
all false:

- **`tool_choice` support is partial.** The bare `auto` / `required` / `none`
  strings work; the named-function object returns HTTP 400 `Invalid tool_choice
  type: 'object'`. This also breaks `with_structured_output(method="function_calling")`,
  which builds that object internally. `json_schema` (the installed default) works;
  `json_mode` returns 400.
- **An empty `api_key` fails at client construction**, not at request time —
  `OpenAIError`, before any network call.
- **`OpenAIEmbeddings` needs `check_embedding_ctx_length=False`.** The default
  posts locally tokenised ids; LM Studio answers 400 `'input' field must be a
  string or an array of strings`.
- **There is no placeholder model id.** `local-model` returns "No models loaded";
  the served ids belong to whoever runs the server.

**Why it matters:** three of the four fail at construction or with a 400 that
names the wrong culprit, and the fourth reads as a server outage rather than an
incomplete config.
**How to apply:** see `docs/adr/0006-lmstudio-as-a-runtime-provider.md`. Run
`make lmstudio-doctor` to list served ids; `make test-lmstudio` re-measures all of
the above against a live server.

## "Not DONE" and "said nothing" are different verdicts — 2026-09-07

Found while verifying the LM Studio provider end to end, but the gap was in
`domain/reflection.py`, not in any provider. `parse_verdict` classified anything
not starting with `DONE` as CONTINUE, on the stated reasoning that erring towards
another turn is the safe direction. That reasoning covers a critic who said the
*wrong* thing; it does not extend to one who said *nothing*. A reasoning model
answered the reflection prompt with `finish_reason: stop`, one completion token
and empty content, so `build_feedback("")` produced "Please improve your answer
based on this feedback:" with nothing after the colon. The run spent its
remaining iterations asking about the missing feedback and ended flagged
`stop_reason=max_tokens`, even though the first answer was complete.

**Why it matters:** the answer was labelled truncated when it was not — the exact
signal the stop-reason loop exists to keep trustworthy — and the two wasted turns
cost real tokens.
**How to apply:** fixed by `ReflectionVerdict.EMPTY`, a third member distinct
from DONE (which asserts the answer is good) and from `""` (the initial state
value, meaning the critic has not run). `should_stop` stops on it and
`build_feedback` now raises rather than formatting a template around nothing. The
general lesson outlives this bug: when a parser folds an *absent* signal into a
*negative* one, the resulting action is taken on evidence that was never given.

## An argparse option can silently eat its own subcommand — 2026-09-09

Found the first time the delivery-observatory CLI was run end to end, not by
its 99 unit tests. `add_subparsers(dest="command")` and the `verify`
subparser's own `--command` flag write to the same `Namespace` attribute, so
`verify --command "make check"` left `args.command == "make check"`. The
`match` fell through to the unreachable default branch and returned exit 2
having printed nothing — no exception, no traceback, no clue.

**Why it matters:** every lifecycle command shared one code path, and the suite
tested the lifecycle object rather than the command surface, so the collision
was invisible to a green `make check`. A CLI that exits non-zero in silence is
also the hardest kind of failure to report a bug about.
**How to apply:** the subcommand dest is now `action`, and
`tests/observability/test_cli.py` asserts every subcommand survives parsing
alongside its own options. The general lesson: when a tool's public surface is
argparse, test through `main(argv)`, because the object underneath can be
perfect while the surface is not.

## Trunk is its own ancestor — the merge detector closed `develop` — 2026-09-09

The Engineering Delivery Observatory closes a work unit when a remembered
branch's head becomes reachable from trunk (`git merge-base --is-ancestor`).
Integration branches are snapshotted too — their commits feed the throughput
trend — so `develop` sat in the remembered set, and `is_ancestor(develop_head,
develop)` is trivially true. Every run emitted `branch_merged` for `develop`,
and because that event carried no `is_trunk` flag the projection happily built
and closed a work unit for the trunk itself.

**Why it matters:** 352 unit tests were green. The bug appeared in the first
end-to-end pilot, and it would have quietly inflated completed-work-unit counts
and poisoned median cycle time with a unit that has no meaningful start.
**How to apply:** `RepoContext` now carries `trunk_names` and `detect_merges`
skips them; `test_snapshot.py` has the regression. The general lesson: when a
predicate is *reflexive* (ancestor-of, contains, depends-on), the set you apply
it to must exclude the subject, and a fixture that only ever contains feature
branches will never tell you.

## The template's gate did not cover what the template ships — 2026-09-09

`make init TYPE=tool_loop` and `TYPE=minimal` both failed their first `make ci`,
while `TYPE=reflection` was green. Three independent causes, one theme: the
gate ran against the shape this repository happens to install, never against
the other two it ships.

- `tests/test_graph.py` mocked the LLM with a script cycling on
  `call_count % 3` — three calls per turn, which is `reflection`'s shape.
  `tool_loop` makes two, so the script desynchronised.
- The same file patched `graph.nodes.build_llm`. `minimal` imports `build_llm`
  into its own builder module, so the patch missed and four tests made real
  OpenAI calls, failing on a 401.
- `blueprints/` was excluded from ruff, so `minimal`'s unused
  `facts_from_state` parameter only became an error after `init` copied the
  builder into `src/`.

**Why it matters:** every one of these reached a *generated project* rather
than this repository, which is the worst place to find them — someone else's
first five minutes with the template.
**How to apply:** tests now skip on *capability* read from the installed graph
(`"tools" in build_graph(...).get_graph().nodes`), not on an assumed shape;
`patched_llm` covers every binding site; `blueprints/` is linted here via
`LINT_PATHS`, which uses `$(wildcard blueprints)` so a generated project does
not fail on the directory `init` deleted. `test_init_blueprints.py` now fails
loudly if a blueprint reaches the model by a route the suite cannot patch.
The general lesson: when a repository ships variants, its gate has to exercise
the variants, not just the one checked out.
## A forbidden-key denylist collides with your own field names — 2026-09-11

Closing the telemetry schema (ADR-0009) meant declaring every attribute as a
typed field and keeping the forbidden-key list as a second guard. The first
draft declared `source: WorkUnitSource` while `source` (as in source code) was
on the forbidden list, so the model refused its own field at validation time.
**Why:** a denylist checks names, not meaning; once it runs *before* pydantic
sees the field, every declared name must survive it.
**How to apply:** the field is `work_unit_source`, and
`tests/observability/test_domain_contract.py::test_no_declared_field_anywhere_in_the_schema_is_a_forbidden_key`
walks every wire model so the collision is caught at test time rather than on
the first emitted event. When adding a field, pick the name the denylist would
never match (`commit_sha`, not `commit`; `dirty_files_count`, not `files`).

## A default argument bound to `httpx.get` cannot be monkeypatched — 2026-09-11

`doctor.run_checks(bundle, *, http_get=httpx.get)` captured the function object
at import, so the CLI tests' `monkeypatch.setattr(httpx, "get", ...)` stubbed a
name the doctor no longer looked up, and the probe hit the real network.
**How to apply:** default to `None` and resolve `http_get or httpx.get` inside
the function — the same reason the sink calls `httpx.post` at call time. The
general rule: a dependency you want tests to replace must be looked up when
called, not when defined.

## A LangGraph checkpointer does not lock a thread — 2026-11-30

Two runs overlapping on one `thread_id` both start from the same checkpoint,
and the turn of whichever finishes first disappears from the transcript.
Moving API runs to the worker pool (B-06) is what exposed it (PR #16 review).
`AgentService._exclusive` serialises per thread, in this process only.
**How to apply:** test overlap with a `threading.Barrier` in the fake model,
never with sleeps; anything that makes runs concurrent needs a same-thread test.

## A read-only browser tool is not a read-only browser — 2026-12-01

The navigation guard judged only navigation requests. An allowed page's own
scripts still sent a same-origin `fetch` POST, a `GET` to a refused origin, a
beacon, a WebSocket and a worker POST, all with the agent's cookies (measured
with Playwright 1.65; PR #17 review). Dedicated-worker requests are routed;
`SharedWorker` requests never are (strict mode launches Chromium with
`--disable-blink-features=SharedWorker`); `route_web_socket` covers pages and
frames, not workers; WebRTC is out of reach. And installing *any* route makes
Playwright answer CORS preflights itself, so routing is more permissive than
a plain browser for cross-origin `PUT`s.
**How to apply:** `BROWSER_NETWORK_POLICY=strict` for signed-in agents, and
never describe the allowlist or the read-only tool as network confinement. The
boundary for a safety-sensitive deployment is a read-only account plus egress
control; pin each "what is sent" claim with a live test that counts what the
local server received.

## `page.goto` to a fragment of the current URL loads nothing — 2026-12-01

Same document plus a fragment is a same-document navigation: `goto` returns
`None`, the old screen is read, and re-reading the same `#/route` never
fetches fresh data, which silently breaks polling a hash-routed dashboard.
`goto` also returns normally for a 401/404/503.
**How to apply:** go through `about:blank` before a fragment-only navigation,
check `response.status`, and treat a missing ready selector as a failed read,
never as an observation with a digest.

## A downstream change to an upstream-owned platform path needs an end-to-end guard — 2026-12-01

`.github/skills-project/` survived sync, but only because this repository's
`skills_sync` engine reads it; upstream's engine does not, and adopting it
would silently re-point `build_browser_agent` at an upstream namesake. A test
that called a helper extracted into `scripts/template_sync.py` would also have
broken on adopting upstream's script.
**How to apply:** test the invariant (discovered and projected after a real
sync, by the script's command line, against a fixture upstream release), not
a helper; and record each downstream-only platform change in
`docs/template-sync.md` until it lands upstream.

<!-- Add new learnings above this line -->
