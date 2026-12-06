# Runtime skills and progressive capability disclosure

A **runtime skill** is a versioned bundle of instructions, reference files and
tool grants that a *deployed* agent discloses to its model only when a task
needs it. It lets one agent carry several specialisations without a separate
agent for each, and without loading every instruction and every tool into
every model call.

Status: **proof of concept, opt-in.** Nothing here is reachable from `Agent()`,
and an agent that does not use skills loads none of this code. Decision record:
[ADR-0014](adr/0014-runtime-skills-as-a-lightweight-loader.md).

## Runtime skills are not development skills

This repository already has skills, and they are a different thing.

| | Development skills | Runtime skills |
|---|---|---|
| Read by | coding assistants working *on* this repository | the model inside a *deployed* agent |
| Live in | `.github/skills/` and `.github/skills-project/`, synced to `.claude/skills/` and others | a directory the deployment chooses; the demo uses `examples/runtime_skills/` |
| Managed by | `skills_sync/` and `make sync-skills` | `SkillRegistry`, built by the composition root |
| Ship in the wheel | never | the code does; the skill directories are the deployment's |

Both use the same `SKILL.md` format, which is why they are easy to confuse.
Nothing in the runtime imports `skills_sync/`, and the sync engine never reads
a runtime skill directory. Keep runtime skills out of `.github/skills/` and
`.claude/skills/`: a coding assistant would pick them up as instructions for
itself.

## Try it (no API key needed)

```bash
make skills-demo     # five runs through the real graph, scripted model
make inspector       # http://127.0.0.1:8765
make skills-eval     # eager loading vs progressive disclosure
```

The demo (`examples/skills_agent.py`) is one tool-loop agent with two skills:

| | Tools granted | Needs |
|---|---|---|
| `record-lookup` | `search_records`, `get_record` | nothing |
| `record-maintenance` | `search_records`, `get_record`, `update_record_status` | permission `records:write` |
| *(base, no skill)* | `workspace_summary` | — |

Two tools are shared by both skills, one belongs to a single skill, and one is
available with no skill at all. The five runs:

1. **Automatic.** The model picks `record-lookup` from the catalogue.
2. **Explicit.** A caller names `record-maintenance` on `run_with_skills`.
3. **Refused.** The model calls `update_record_status` while only
   `record-lookup` is active. The call is blocked and the record is unchanged.
4. **Scheduled.** A task fires and activates a skill; a second tick at the
   same instant fires nothing.
5. **Event-driven.** A trigger activates a skill through the same capability.

As in the inspector demo, the chat model is scripted so the result is
deterministic. The graph, the gate, the registry, the loader, the service
contract and the recorder are the real ones.

## How it works

```mermaid
flowchart TB
    subgraph sources["How a skill becomes active"]
        auto["automatic<br/>model calls activate_skill"]
        manual["manual<br/>run_with_skills on /invoke"]
        sched["scheduled<br/>a task → CapabilityRequest"]
        evt["event<br/>a trigger → CapabilityRequest"]
        conf["configured<br/>pinned by the composition root"]
    end

    reg["SkillRegistry.activate<br/>(application)<br/>the only door"]
    decide["decide_activation<br/>(domain, pure)<br/>source · permissions · capabilities · tools"]
    state[("graph state<br/>active_skills")]
    shape["shape request<br/>catalogue + active instructions<br/>base tools + granted tools"]
    llm["llm_call (existing node)"]
    gate["skill gate<br/>authorize_tool_call (domain, pure)"]
    policy["GuardedToolNode + PolicyEngine<br/>(existing, optional)"]
    tools["ToolNode (existing)"]
    events["ExecutionEvent v2<br/>skills_available · skill_activated<br/>skill_deactivated · skill_denied"]

    auto --> reg
    manual --> reg
    sched --> reg
    evt --> reg
    conf --> reg
    reg --> decide
    reg -->|approved| state
    state --> shape --> llm
    llm -->|tool calls| gate
    gate -->|allowed| policy --> tools
    gate -.->|refused: tool never runs| llm
    state --> events
```

Three levels of disclosure, following the Agent Skills model:

1. **Catalogue.** Each offered skill's name and description, always in the
   prompt. Skills the model cannot activate (a missing permission, a source
   restriction) are left out.
2. **Instructions.** A skill's `SKILL.md` body, in the prompt only while the
   skill is active. Its tools are bound for those model calls only.
3. **Reference files.** One file at a time, through `read_skill_resource`, and
   only for an active skill.

The pieces, by layer:

| Layer | Module | Holds |
|---|---|---|
| Domain | `domain/skills/spec.py` | `SkillSpec`, `SkillResource`, `SkillEvalCase`, the content digest |
| Domain | `domain/skills/activation.py` | `decide_activation`, `authorize_tool_call`, `SkillGrants`, `ActivationSource` |
| Domain | `domain/skills/disclosure.py` | what the model is shown at levels one and two |
| Application | `application/skill_registry.py` | `SkillRegistry`: the catalogue and the only way to activate |
| Application | `application/skill_service.py` | `list_skills` and `run_with_skills` capabilities |
| Infrastructure | `infrastructure/skills/loader.py` | reads Agent Skills directories |
| Infrastructure | `infrastructure/graph/skills.py` | `build_skill_graph`, the skill-aware tool loop |

The graph reuses every existing node. `_build_nodes` gained two optional
hooks, both `None` for the default graph: `shape_request` decides the prompt and
tools per model call, and `wrap_tools` puts a gate outside the policy guard.
Stop-reason routing, the safety valve, escalation and `GuardedToolNode` are
shared, not copied.

## Using it in your agent

```python
from agent_starter_demo.application.skill_registry import SkillRegistry
from agent_starter_demo.application.skill_service import register_skill_capabilities
from agent_starter_demo.domain.skills.activation import SkillGrants
from agent_starter_demo.infrastructure.graph.skills import build_skill_graph
from agent_starter_demo.infrastructure.skills.loader import register_skills

skills = SkillRegistry(
    grants=SkillGrants(permissions=frozenset({"records:write"})),
    available_tools=[tool.name for tool in tools],
)
register_skills(skills, "agent_skills/")

graph = build_skill_graph(config, tools, checkpointer=checkpointer, skills=skills)
service = AgentService(graph, tracer=..., agent_name=..., max_iterations=..., session_id=...)
register_skill_capabilities(capability_registry, service, skills)
```

This repository includes both runtime skills and browser automation, so it
also has `examples/browser_skills_agent.py`: the browser's one read-only tool,
`read_web_page`, granted only by a `web-research` skill that needs the
`web:read` permission. It is this same wiring with a different tool, and
`tests/test_browser_skills.py` shows the gate refusing the browser call when
the skill is not active. See `docs/browser-automation.md`.

`build_skill_agent` in `examples/skills_agent.py` is this wiring in full,
including the inspector recorder. Copy it.

`tools` must contain **every** tool, including those only a skill grants: the
tool node needs them to execute a call once it is authorised. A tool that no
skill lists is a base tool by default. Pass `base_tools=[...]` explicitly when
that default would expose something it should not.

## The skill format

A skill directory follows the [Agent Skills specification](https://agentskills.io/specification):

```
record-maintenance/
├── SKILL.md                      frontmatter + instructions
├── references/status-codes.md    readable on demand
├── contracts/output.schema.json  optional
├── evals/evals.json              optional
└── scripts/                      hashed; never read into context, never executed
```

The specification defines `name`, `description`, `license`, `compatibility`,
`metadata` and the experimental `allowed-tools`. It defines **no** version, no
digest, no permission model, no contracts and no evaluation cases, and names
`metadata` (string to string) as the extension point. This is how each
requirement maps:

| Requirement | Where it lives | In the specification? |
|---|---|---|
| Name, description | `name`, `description` | yes |
| Version | `metadata.version` | no (the spec's own example uses this key) |
| Content digest | computed: SHA-256 over every file in the directory | no |
| Instructions | the `SKILL.md` body | yes |
| Reference resources | `references/` | yes |
| Associated tools | `allowed-tools`, space-separated | yes, experimental |
| Required permissions | `metadata.permissions` | no |
| Required capabilities | `metadata.requires` | no |
| Allowed activation sources | `metadata.activation` | no |
| Input / output contracts | `contracts/input.schema.json`, `contracts/output.schema.json` | no |
| Evaluation cases | `evals/evals.json` | no (an authoring-guide convention) |

The three `metadata` lists (`permissions`, `requires`, `activation`) take a
space-separated string, as the specification's string-to-string `metadata`
implies, or a flat YAML list. A mapping or a nested list is a load error.

`expected_substrings`, `expected_tools` and `forbidden_tools` in `evals.json`
are additions to that convention, so a case can be checked without a judge
model.

A skill can also be authored in Python as a `SkillSpec` and registered
directly. Its digest then covers its fields.

## Activation

| Source | How | Recorded as |
|---|---|---|
| Automatic | the model calls `activate_skill` | `automatic` |
| API request | `POST /invoke` with `run_with_skills` | `manual` |
| Scheduled task | a task whose capability is `run_with_skills`, `activation_source: scheduled` | `scheduled` |
| Event | a trigger that does the same with `event` | `event` |
| Configuration | `build_skill_graph(pinned=[...])` | `configured` |

Explicit activation is not a second execution path. It is a capability
request, so it goes through `CapabilityRegistry` like every other call. That is
what ADR-0013 needs: its scheduler and its webhook both produce a
`CapabilityRequest`, so they will be able to activate a skill without any
change here.

- A request is validated before a model is called. An unknown skill or a
  missing permission fails the request; it does not produce a run that quietly
  did something else. `run_with_skills` returns a failed envelope. A caller
  that seeds graph state directly gets a run that ends at the `skills` node,
  escalated, with `stop_reason: skill_refused` and no model call.
- A request can declare only `manual`, `scheduled` or `event`. `automatic` and
  `configured` describe decisions made elsewhere.
- With a checkpointer, a thread keeps its skills across turns. Each is
  re-approved at the start of every run, so a revoked permission takes effect
  on the next turn.
- **Deactivation:** pass `skill_releases` in the run's state. A pinned skill
  cannot be released. The model has no deactivation tool.
- A skill activated in a turn grants nothing until the next model call. A model
  that activates a skill and calls its tool in the same step has that call
  refused.

## Security model

**A skill's instructions are not a control.** They tell the model what it may
do. What it *can* do is decided in code:

- **Activation is permission-checked.** A skill declares the permissions it
  needs; only `SkillGrants`, built by the composition root, can satisfy them.
  Every activation path ends in `SkillRegistry.activate`, so no path skips the
  check. The default grants nothing.
- **Tool execution is gated.** Before any tool runs, `authorize_tool_call`
  checks it against the base toolset and the active grants. It never reads a
  skill body. A tool that no active skill granted is refused and never
  invoked, including when the model emits a call to a tool it was never shown.
- **Hiding is not gating.** Binding fewer tools is a selection aid. The gate
  is the control, and the two are tested separately.
- **State holds claims, not grants.** `active_skills` in graph state names the
  skills that claim to be active. Before every model call and every tool
  execution each claim is re-approved against the registry, and the tools come
  from the registry, never from the record. Writing a record into a thread's
  state (through `update_state`, the Agent Server API, or a seeded input)
  grants nothing the registry would not grant, and a `configured` claim holds
  only for a skill the graph actually pins.
- **The existing policy still applies.** The skill gate sits outside
  `GuardedToolNode`, so a call must pass the gate and then your `PolicyEngine`.
- **No script execution.** The loader hashes `scripts/` and does nothing else
  with it. No file in a skill is imported or run, and `scripts/` is not
  readable through `read_skill_resource`.
- **No self-modification.** `SkillRegistry` has no update and no remove. A
  reference file is re-hashed when read and refused if it changed since load.
  New revisions arrive through a deployment.
- **Skill text is fenced.** Catalogue entries and bodies are wrapped in tags
  naming their origin, and the prompt states that they grant no permission.
- **No link following.** A symlink inside a skill directory, a skill directory
  that is itself a symlink, and a hard-linked file are all load errors.

What this does not cover:

- **The digest is not a signature.** It identifies which content ran. It says
  nothing about who wrote it. Treat a skill directory like code: review it.
- **Skill text is still trusted input.** A malicious body can try to steer the
  model within the tools the skill was granted. Load skills only from sources
  you would accept code from.
- **The activation source is declared by the caller.** Restricting a skill to
  `scheduled` is only as strong as the authentication in front of `/invoke`,
  which is roadmap T6. Likewise, whoever can write a thread's state can label
  a claim with any source except `configured`. Permissions are still checked;
  the label is not proof.
- **The control tools are outside your `PolicyEngine`.** `activate_skill` and
  `read_skill_resource` are handled by the skill gate and never reach
  `GuardedToolNode`, so a precondition cannot veto them. Restrict activation
  with permissions and `metadata.activation` instead.
- **Filesystem checks are not a sandbox.** They catch mistakes and casual
  tampering. Anyone who can write to the skill directory can change what the
  agent is told, at the next restart.

## Observability

The execution event contract moved to **schema version 2**. It is additive:
four event types and three identity fields (`skill`, `skill_version`,
`skill_digest`). Version 1 stores still load.

| What you asked to see | Where it is |
|---|---|
| Available skills | `skills_available` event: name, version, digest, tools, base tools, disclosure mode |
| Selected and activated skills | `skill_activated` event, one per skill per run |
| Skill version and content digest | `skill_version`, `skill_digest` on that event |
| Activation source | `attributes.activation_source` |
| Tools made available by the skill | `attributes.tools` |
| Tools shown to each model call | `disclosed_tools` in each `llm_call` node's `state_update` |
| Tool execution results | `tool_result` events (unchanged) |
| Validation and policy decisions | `skill_denied`; `tool_result` with `blocked_by: skill_gate` or `precondition` |
| Evidence and final outcome | `evidence_refs`, `run_completed` (unchanged) |

Skill names, tool names, versions and digests are identifiers, so they are
recorded as they are under every `INSPECTOR_CAPTURE` mode, including `none`.
Only free text, such as a refusal reason, goes through the capture policy.

The recorder reads these from what the skill nodes wrote to state. It
instruments nothing and infers nothing: a `skill_activated` event exists
because the registry approved an activation and the node recorded it.

![The refused run: the skill catalogue, a manual activation with its digest, the tools disclosed to the model, and the call blocked by the skill gate](assets/inspector/skill-gate-refusal.jpg)

In the inspector, a run that recorded a catalogue shows three extra cards
(skills offered, skills active as of the selected event, denials), and the
timeline has one row per skill event. Runs without skills look as before.

## Registries: what exists, what was added

The request was to evaluate five registries and reuse before adding.

| Registry | Status | Where |
|---|---|---|
| Tool | **exists**, reused | `application/tool_registry.py`, `infrastructure/tools/providers.py`; descriptions in `domain/tools/catalog.py` |
| Skill | **added** | `application/skill_registry.py` |
| Agent | **exists**, reused | `AgentDefinition` in `domain/orchestration/agents.py` for subagents; `PEER_AGENTS_JSON` and `ServiceManifest` for peers |
| Workflow | **not a registry**, deliberately | `domain/workflows/` are pure functions called directly; nothing selects one at runtime, so a registry would have no consumer |
| Task | **not built**, designed | `TaskRepository` in ADR-0013 (roadmap T5) |

One registry was added. A skill does not own tools or agents: it names tools
the tool registry already has, and it could name an `AgentDefinition` the same
way when delegation is added. Capabilities stay in `CapabilityRegistry`, which
gained two entries rather than a sibling.

## Technology assessment

Checked against official documentation on 2026-11-30.

| Option | New dependencies | Keeps this graph and its guarded tool node? | Where tools are gated |
|---|---|---|---|
| Deep Agents (`create_deep_agent`) | `deepagents` 0.7.43; raises floors to `langchain>=1.5.2`, `langgraph>=1.2.24`; adds two provider packages | No, replaced by its harness | `SkillsMiddleware` hooks, via `metadata.include_tools` |
| `SkillsMiddleware` on `create_agent` | same package | No, needs a `create_agent` loop and `FilesystemMiddleware` | same |
| Hand-written LangChain middleware | none | No, middleware attaches to `create_agent` only | your own `wrap_model_call` and `wrap_tool_call` |
| **Lightweight loader in the existing StateGraph** | none | **Yes** | the tool node, in code |

Findings that decided it:

- **Every LangChain skills mechanism assumes the `create_agent` loop.**
  Middleware is passed to `create_agent`; there is no documented way to attach
  it to hand-written nodes. Adopting any of the first three rows means
  replacing the builders, stop-reason routing and escalation branch this
  template is built around.
- **Deep Agents does not enforce `allowed-tools`.** It prints the field in the
  prompt. Its real gating uses its own `metadata.include_tools` key. Its skill
  body is loaded by the model calling `read_file`, so the filesystem
  middleware is mandatory.
- **Deep Agents would force a stack upgrade.** This repository pins
  `langchain>=1.2.10` and `langgraph>=1.0.9`, and already carries that bump as
  backlog item B-07. A skills feature should not be what forces it.
- **Anthropic's tool search (`defer_loading`) is discovery, not
  authorisation.** Deferred tools are not gated. It is worth adding when the
  tool count is large, because it preserves the prompt cache where re-binding
  does not, but it does not replace the gate and it is Anthropic- and
  OpenAI-only.
- **MCP has an official Skills extension** (SEP-2640, `io.modelcontextprotocol/skills`,
  final as an extension, specification path still `beta`). It serves Agent
  Skills over Resources with `skill://` URIs and per-file SHA-256 digests. SDK
  and host support is still being built. It requires hosts to treat skill
  content as untrusted, to run no code without per-skill approval, and to
  ignore `allowed-tools` from a remote skill unless approved. The security
  model above already matches those rules, so serving or consuming skills over
  MCP is an adapter on `SkillRegistry`, not a redesign.

Sources: [Agent Skills specification](https://agentskills.io/specification),
[client implementation guide](https://agentskills.io/client-implementation/adding-skills-support),
[Deep Agents skills](https://docs.langchain.com/oss/python/deepagents/skills),
[`SkillsMiddleware` reference](https://reference.langchain.com/python/deepagents/middleware/skills/SkillsMiddleware),
[LangChain custom middleware](https://docs.langchain.com/oss/python/langchain/middleware/custom),
[LangChain skills pattern](https://docs.langchain.com/oss/python/langchain/multi-agent/skills),
[Anthropic tool search](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool),
[tool use with prompt caching](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching),
[MCP Skills extension](https://modelcontextprotocol.io/extensions/skills/overview),
[SEP-2640](https://modelcontextprotocol.io/seps/2640-skills-extension).

## Evaluation: traditional tools vs eager, explicit and progressive skills

`examples/skills_eval.py` runs the cases the skills ship in `evals/evals.json`
through four arms of the **same** graph:

- **traditional**: no skills. Every tool bound from the first step, no skill
  instructions. The plain tool loop.
- **eager**: every skill pinned on. All instructions and all tools loaded.
- **explicit**: the caller names the skill, as `run_with_skills` does. Only
  that skill's instructions and tools are loaded.
- **progressive**: catalogue and base tools first; the model activates a skill.

Same tools, same gate, same store, same cases. Only what the model is shown
differs. Every number is read from the run's execution events.
`--distractors N` adds N irrelevant skills with two tools each, to grow the
catalogue without changing the task.

```bash
make skills-eval                            # scripted model, structural only
make skills-eval LIVE=1 REPEAT=2            # the provider in .env, 2 skills / 4 tools
make skills-eval LIVE=1 REPEAT=2 DISTRACTORS=12   # 14 skills / 28 tools
```

### Live results (2026-11-30)

**What ran.** One provider, LM Studio on a laptop, with two local models:
`qwen/qwen3.5-9b` and `google/gemma-4-e4b`. Two catalogue sizes, four arms,
four cases, two repeats: 128 runs, 8 per cell. No hosted provider was
configured, and a third model (`openai/gpt-oss-20b`) did not fit in memory.
This is **one provider, not two**, and small models; read it as a first
measurement, not a verdict.

Mean input tokens per run, as the provider reported them:

| Catalogue | Model | traditional | eager | explicit | progressive |
|---|---|---|---|---|---|
| 2 skills, 4 tools | qwen 9B | **2 752** | 4 371 | 4 712 | 8 661 |
| 2 skills, 4 tools | gemma 4B | **1 501** | 2 931 | 2 716 | 3 685 |
| 14 skills, 28 tools | qwen 9B | 11 251 | 14 854 | **6 141** | 8 154 |
| 14 skills, 28 tools | gemma 4B | 5 932 | 10 070 | **3 818** | 5 006 |

Correct tool selection (expected tools called, no forbidden or distractor
tool), out of 8 runs:

| Catalogue | Model | traditional | eager | explicit | progressive |
|---|---|---|---|---|---|
| 2 skills, 4 tools | qwen 9B | 8 | 8 | 8 | 7 |
| 2 skills, 4 tools | gemma 4B | 8 | 8 | 8 | 8 |
| 14 skills, 28 tools | qwen 9B | 8 | 8 | 8 | 6 |
| 14 skills, 28 tools | gemma 4B | 8 | **6** | 8 | 8 |

Mean model calls and latency per run:

| Catalogue | Model | traditional | eager | explicit | progressive |
|---|---|---|---|---|---|
| 2 skills, 4 tools | qwen 9B | 3.25 calls, 21 s | 3.25, 24 s | 3.50, 30 s | 6.38, 56 s |
| 2 skills, 4 tools | gemma 4B | 2.75, 35 s | 2.75, 32 s | 2.75, 37 s | 3.88, 46 s |
| 14 skills, 28 tools | qwen 9B | 4.00, 30 s | 3.25, 25 s | 3.50, 33 s | 5.00, 45 s |
| 14 skills, 28 tools | gemma 4B | 2.75, 41 s | 2.50, 37 s | 2.75, 32 s | 3.75, 44 s |

### What the numbers say

- **With a small catalogue, skills cost tokens and buy nothing measurable.**
  Traditional loading used the fewest tokens on both models (37% to 68% fewer
  than the next arm) and selected tools correctly every time.
- **With a larger catalogue, naming the skill is the cheapest arm.** At 14
  skills, explicit activation used 36% to 45% fewer input tokens than
  traditional loading and 59% to 62% fewer than eager, with every tool
  selection correct.
- **Loading everything degrades.** Eager loading at 14 skills was the most
  expensive arm on both models, and on the 4B model it was the only arm that
  got a lookup wrong: it stopped after the search and never read the record.
- **Automatic progressive disclosure saves tokens at scale and costs calls
  and time everywhere.** At 14 skills it used 16% to 28% fewer input tokens
  than traditional loading. It was the slowest arm in every cell, by 1 to 3
  extra model calls. On the 9B model it also made the only tool-selection
  errors of the skill arms: an unneeded `workspace_summary` call before
  activating, and a `get_record` on a search that had matched nothing.
- **Skill instructions changed answers.** Without them, the 9B model once
  answered a lookup without citing the record id, which the skill's
  instructions require. That is one run; it is the direction to test next.
- **A transient tool failure was retried, not reported at once.** The 9B model
  called the failing update 2 to 6 times per run before reporting it, in every
  arm. The envelope marks the failure retryable, so this is the model taking
  the hint; `MAX_TOOL_CALLS` is what bounds it.

### What the numbers do not say

- **"Task completion" is not usable from this run.** Two of the four cases
  expect phrases the scripted model emits ("No matching record", "Could
  not"). Real models said the same thing in other words ("There is no record
  about submarines") and were scored as failures in every arm. Completion was
  4 of 8 almost everywhere for that reason alone. The cases need
  model-independent checks before completion means anything (backlog B-28).
  Tool selection, tokens, calls and latency do not depend on those phrases.
- **Eight runs per cell.** A difference of one or two runs is not a finding.
- **Latency is a laptop's.** Compare arms, not absolute values.
- **No hosted model.** Larger models choose from long tool lists better than
  these do, and prompt caching changes the token economics for eager loading.

### Decision

Nothing here justifies making skills, or progressive disclosure, a default:

1. **Traditional tool loading stays the default.** For an agent with a handful
   of tools it is the cheapest and it was never wrong.
2. **Use skills when one agent covers several jobs, and name the skill when
   the caller knows it.** Explicit activation (`run_with_skills`, a scheduled
   task, a profile's pinned skill) was the best arm at 14 skills on every
   measure.
3. **Automatic progressive disclosure stays opt-in and unproven.** It pays for
   itself in tokens only once the catalogue is large, and it cost accuracy on
   one of two models.
4. **Do not pin a large catalogue.** Eager loading was the worst arm at scale.

Tool permission is independent of all of this. In every arm the gate and any
`PolicyEngine` run in the tool node; which instructions the model was shown
never decides whether a call executes.

## Trade-offs

- **Instructions live in the system prompt, not in the `activate_skill`
  result.** State is then the single source of truth: a released skill really
  leaves the context, and trimming the transcript cannot drop a skill that is
  still granting tools. The cost is the prompt cache. On Anthropic the cached
  prefix is tools, then system, then messages, so an activation invalidates
  it once. Explicit and pinned activations change nothing mid-run.
- **Re-binding tools per step, not `defer_loading`.** Re-binding works on all
  six providers. `defer_loading` keeps the cache but is provider-specific.
- **One extra node and one extra state schema**, in a separate builder. The
  default graph and the `build_graph` contract are untouched.
- **A custom loader, not `skills-ref`.** The reference validator describes
  itself as for demonstration only. The loader is about 250 lines and enforces
  what the runtime depends on.

## Limitations

- **The live evaluation is narrow.** One provider, two small local models,
  eight runs per cell, and a completion metric that does not work yet. See
  above.
- **`Agent()` does not take skills.** You compose `build_skill_graph` and
  `AgentService` yourself, as the example does. First-class wiring is step 2
  of the plan below.
- **Contracts are carried, not enforced.** `input_schema` and `output_schema`
  are loaded, advertised and covered by the digest. Nothing validates against
  them. That needs typed capability schemas (roadmap T6).
- **The scheduler in the demo is a stand-in.** `TaskRunner` keeps ADR-0013's
  idempotency key and its "a task is only a capability request" rule. It has
  no persistence, no missed-run policy and no concurrency control. T5 builds
  the real one.
- **Active skills belong to a thread.** A run without a `thread_id` has a
  thread of its own (ADR-0015), so it starts with only the pinned skills. Pass
  a `thread_id` to keep a skill active across turns.
- **Skills are loaded once, at start.** There is no reload. A new revision
  needs a restart.
- **One skill source.** There is no namespacing across origins and no
  consuming of skills over MCP.
- **Studio does not record skill events**, for the same reason it records no
  events at all (ADR-0011): the Agent Server bypasses the recorder.
- **`required_capabilities` is a string match** against what the composition
  root declares. It is not yet tied to the service manifest.

## Incremental adoption plan

Each step is independently shippable and leaves existing agents unchanged.

1. **Done: opt-in library and proof of concept.** Domain rules, registry,
   loader, skill graph, two capabilities, event contract v2, inspector
   support, demo and evaluation harness.
2. **Partly done: a first live evaluation**, on local models (see
   Evaluation). Its decision is to keep traditional loading as the default and
   prefer explicit activation. Still owed: a hosted provider, more cases, and
   completion checks that do not depend on the scripted model's wording.
3. **First-class composition.** `SKILLS_DIR` and `SKILL_PERMISSIONS` settings,
   and `Agent(skills=...)`. This widens the `build_graph` contract for every
   graph shape, so it should follow the evaluation, not precede it.
4. **Profiles (T4).** A `skills:` section in `AgentProfile`: directory, pinned
   skills, granted permissions. The skill digests join `configuration_version`.
5. **Scheduled and event-driven activation (T5).** Nothing to add here:
   ADR-0013's tasks invoke `run_with_skills`. Add `invocation_mode` alongside
   `activation_source` in the inspector.
6. **Typed contracts (T6).** Validate skill input and output against the
   carried schemas, and map skills to A2A `AgentSkill` entries.
7. **Skills over MCP.** An adapter that serves `SkillRegistry` through the
   Skills extension, and one that consumes remote skills with per-origin
   namespacing and digest-bound approval. Wait for SDK support.
8. **Provider tool search.** `defer_loading` for Anthropic and OpenAI when a
   deployment has enough tools for the cache cost of re-binding to matter.
9. **Skill evaluation in CI (T7).** `make eval` runs every skill's cases
   against a profile, so a skill revision is tested before it is deployed.
