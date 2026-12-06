# ADR-0014: Add runtime skills as a lightweight loader in the existing graph, not through Deep Agents

- **Status:** Accepted (proof of concept; opt-in)
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** `docs/runtime-skills.md`; ADR-0004 (tool contract and policy
  enforcement); ADR-0005 (the capability contract); ADR-0011 (execution
  events); ADR-0013 (the scheduler that will activate skills)

## Context

Agents built on this template specialise by adding tools and prompt text. Both
are loaded into every model call, so each new specialisation makes every call
larger and tool selection harder, and the alternative so far has been a
separate agent per specialisation.

Runtime skills (the open Agent Skills format) package instructions, reference
files and tool grants so they can be disclosed only when needed. The question
was how to add them: adopt LangChain's Deep Agents, which supports them, or
build a loader.

The forces:

- **The template's graph is hand-written.** Stop-reason routing, the
  escalation branch, the safety valve and `GuardedToolNode` are its core, and
  three blueprints share one `build_graph` contract.
- **A skill must not become a permission.** ADR-0004 separates what a prompt
  asks from what code enforces. Skills are prompt text.
- **The base template must stay light.** A minimal agent loads 38 modules.
- **Library state, checked 2026-11-30:**
  - Every LangChain skills mechanism (`create_deep_agent`, `SkillsMiddleware`,
    custom `AgentMiddleware`) attaches to the `create_agent` loop. None attaches
    to hand-written StateGraph nodes.
  - `deepagents` 0.7.43 requires `langchain>=1.5.2` and `langgraph>=1.2.24`
    (this repository: 1.2.10 and 1.0.9) and two provider packages.
  - Deep Agents parses `allowed-tools` and prints it; it does not enforce it.
  - The Agent Skills specification has no version, digest, permission,
    contract or evaluation field. `metadata` is its extension point.

## Decision

1. **Build a lightweight loader; do not adopt Deep Agents.** No new
   dependency. Skills are read from Agent Skills directories by
   `infrastructure/skills/loader.py`; extensions the specification lacks are
   read from `metadata` and from conventional subdirectories.
2. **Rules in the domain, pure.** `domain/skills/` holds `decide_activation`
   and `authorize_tool_call`. Neither reads a skill's instructions.
3. **One registry, one door.** `application/skill_registry.py` is the only new
   registry. Every activation source goes through `SkillRegistry.activate`.
4. **Reuse the nodes through two optional hooks.** `_build_nodes` gains
   `shape_request` and `wrap_tools`, both `None` by default. A separate
   builder, `build_skill_graph`, adds one node. `build_graph` and the three
   blueprints are unchanged.
5. **Disclosure and enforcement are separate.** The model is bound to the base
   tools plus active grants. Independently, the tool node refuses any call no
   active skill granted. The gate sits outside the policy guard. Graph state
   holds activation *claims*; grants are re-derived from the registry on every
   model call and every tool execution, so a record written into state cannot
   widen them.
6. **Active instructions go in the system prompt**, derived from state, not in
   the `activate_skill` tool result.
7. **Explicit activation is a capability request** (`run_with_skills`), so
   scheduled and event-driven activation need nothing beyond ADR-0013.
8. **Bundled scripts are never executed**, and the registry has no write path.
9. **The event contract becomes schema version 2**, additively: four skill
   event types and `skill`, `skill_version`, `skill_digest`.

## Consequences

- An agent that does not use skills is unaffected: it imports none of this,
  and the default `Agent()` still loads 38 modules.
- The graph, routing, escalation and policy guard are shared with every other
  shape, so a fix to one reaches the skill graph.
- We own the loader and the gate, including keeping up with the
  specification. That is about 1,800 lines across three layers, docstrings included.
- An automatic activation invalidates the provider's prompt cache once,
  because the tool list and system prompt change. Explicit and pinned
  activations do not.
- **The benefit is not yet demonstrated.** With a scripted model the only
  measurable difference is structural, and at two skills and four tools
  progressive disclosure sends more per run than eager loading (one extra
  model call). Whether a real model selects better is unmeasured.
  `Agent(skills=...)` and configuration settings are deferred until
  `make skills-eval LIVE=1` has been run.
- LangGraph gives a node only the state keys of the type its first parameter
  is annotated with. The shared nodes are annotated `AgentState`, so the skill
  builder registers them with `input_schema=SkillAgentState`. Without that the
  gate fails closed and refuses every skill tool.

## Alternatives considered

- **Deep Agents (`create_deep_agent`).** Replaces the graph with its harness,
  forces a stack upgrade already tracked as B-07, makes the filesystem
  middleware mandatory, and gates tools through its own metadata key. The
  demonstrable benefit would have to outweigh a framework migration, and none
  has been measured.
- **`SkillsMiddleware` on a `create_agent` subgraph.** Keeps the outer graph
  but puts the model loop, and therefore stop-reason routing and escalation,
  inside a prebuilt agent.
- **Skill gating as `PolicyEngine` preconditions.** Expressible ("tool X
  requires fact `skill:Y`"), but a tool shared by two skills needs an "any of"
  rule the engine does not have, and it would mix deployment policy with
  disclosure state.
- **Deliver instructions as the `activate_skill` tool result.** Friendlier to
  the prompt cache and what most clients do. Rejected because transcript
  trimming could then drop a skill that is still granting tools, and
  deactivation could not remove it.
- **Provider tool search (`defer_loading`).** Discovery, not authorisation,
  and limited to two providers. Kept as a later optimisation.
