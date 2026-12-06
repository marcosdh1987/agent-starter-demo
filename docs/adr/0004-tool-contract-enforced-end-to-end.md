# ADR-0004: Enforce the tool contract end to end, not just in the domain

- **Status:** Accepted
- **Date:** 2026-08-22
- **Deciders:** Marcos Soto
- **Related:** `docs/adr/0003-stop-reason-driven-agent-loop.md`,
  `docs/domain-patterns.md`, `docs/certification-map.md`

## Context

An audit of this template against the Claude Certified Architect Domain 2
material (tool schema design, structured error responses, tool distribution,
MCP integration) found the theory modelled well and enforced weakly. The domain
layer held the right abstractions, each with tests; the running agent used
almost none of them.

Four gaps mattered, in descending order of harm:

1. **The escalation signal died at the service boundary.** The graph wrote
   `escalated: True` for a turn truncated at `max_tokens`, and
   `AgentService.run` returned only the answer text. Every real caller — the
   API, the CLI, `Agent.run` — presented half an answer as a complete one.
   Only `examples/minimal_agent.py` read the flag, and only its test covered it.
2. **`GuardedToolNode` and `PolicyEngine` were unreachable.** Both were tested
   and documented as the repository's headline pattern (a deterministic
   guarantee where a prompt gives only probabilistic compliance), and no builder
   wired either one. No fact extractor existed beyond one returning `()`.
3. **Error classification was degenerate in practice.** `wikipedia.py` mapped
   every exception to `TRANSIENT`, so a `PermissionError` was reported as worth
   retrying. No tool anywhere produced a `VALIDATION` envelope — the template
   contained no example of a tool validating its own input. Meanwhile
   `ToolNode`'s default error handling rendered any escaped exception as prose,
   the exact failure `ToolResultEnvelope` exists to prevent.
4. **MCP tools bypassed every one of these guarantees** and had no tests at all,
   despite being the one tool path that is a network dependency configured by an
   environment variable.

`SafetyValve`, `ToolChoice`, and `ToolDescriptor` were in the same position:
defined, tested, and never constructed by anything on the request path.

## Decision

The contract the domain layer defines is enforced on the path the agent
actually runs.

- **Escalation reaches the caller.** `AgentService.run` returns
  `AgentRunResult` — a `str` subclass carrying `escalated` and `stop_reason`, so
  every existing caller keeps working while the ones that care can read the
  signal. `QueryResponse` gains the two fields, the OpenAI-compatible endpoint
  reports truncation as `finish_reason: "length"`, and the CLI warns on stderr.
- **One exception→category mapper.** `categorise_exception` lives in
  `domain/tools/errors.py` with a caller-chosen default; the subagent runner and
  the Wikipedia tool both delegate to it. `TRANSIENT` is a classification, not a
  fallback.
- **No free-text error path remains.** `ToolNode` is constructed with
  `handle_tool_errors=_tool_exception_to_envelope`, so a tool that raises rather
  than returning an envelope — an MCP tool, a future local one — still reaches
  the model as structured JSON.
- **`retry_after_seconds` is a field, not a convention.** Only a retryable error
  may set it; the validator rejects the contradiction.
- **The policy is wirable and off by default.** `build_graph(..., policy=...)`
  installs `GuardedToolNode`; without it the tool node runs unguarded exactly as
  before. `envelope_facts` is the reference `FactExtractor`, deriving
  `"<tool>:succeeded"` from successful envelopes, so a precondition can be
  expressed without bespoke tracking code. A refusal now carries the decision's
  own category and its `escalate_to` target.
- **The safety valve runs.** `AgentState` gains `tool_call_count` and
  `run_started_at`; a run past `MAX_TOOL_CALLS` or `MAX_WALL_CLOCK_SECONDS`
  escalates with `stop_reason: "safety_valve"`.
- **`pause_turn` resumes, bounded.** `LoopAction.RESUME` routes back to
  `llm_call` instead of falling into the `reflect` catch-all. That edge is a
  self-loop with no other stopping condition, so `SafetyValve` gained
  `max_resumes` (default 5) and `AgentState` gained `resume_count`: a provider
  stuck on `pause_turn` escalates after a handful of calls instead of running to
  LangGraph's recursion limit and crashing.
- **The description is generated from a descriptor.** `WIKIPEDIA_DESCRIPTOR`
  renders purpose, input format, boundaries, and examples, replacing the
  upstream one-liner.
- **MCP is bounded and scoped.** Discovery honours
  `MCP_LOAD_TIMEOUT_SECONDS`, results are filtered by `MCP_TOOL_ALLOWLIST`, and
  the CLI honours `MCP_FAIL_FAST` the way the API always did.

## Consequences

Easier: a truncated run is detectable by every caller; a non-retryable failure
is no longer retried; the precondition pattern can be switched on with one
argument; an unreachable MCP server degrades instead of hanging startup.

Harder: `AgentState` now has nine keys and `TypedDict` still supplies no
defaults, so the `state.get(...)` discipline from ADR-0003 matters more, not
less. Three of them (`tool_call_count`, `resume_count`, `run_started_at`) bound
*a run* while living in state that is checkpointed *per thread*, which is why
`begin_run` zeroes them at run entry rather than trusting the caller to seed
them — a second turn that inherited the first turn's budget would escalate a
question that did nothing wrong, permanently. `_build_nodes` returns `execute_tools` (a counting wrapper) where it used
to return the raw `ToolNode`; anything that unpacked it and expected a
`ToolNode` gets a function instead.

`AgentRunResult` subclasses `str`, which is a deliberate compatibility choice
rather than a clean one. A caller that does `type(answer) is str` will now see
`False`. The alternative — a dataclass — would have broken every existing
caller's `print`, comparison, and serialisation.

## Alternatives considered

- **Return a dataclass or tuple from `run`.** Rejected: it breaks every caller
  for a signal most of them will not read, and the point is that the ones who
  do read it are not required to opt in.
- **Wire the policy on by default with a shipped ruleset.** Rejected: this is a
  template. A default policy would encode business rules no downstream project
  shares, and preconditions bite hardest when they are wrong.
- **Validate tool inputs with a JSON Schema layer in the hook.** Rejected for
  now: LangChain already validates arguments against each tool's `args_schema`,
  and a second validator would disagree with the first eventually.
- **Raise on an allow-listed MCP tool that no server exposes.** Rejected: the
  servers decide what they expose, and a typo in an environment variable must
  not take startup down. It logs instead.
- **Leave `pause_turn` collapsing into `reflect`.** Rejected: it is the one
  stop reason whose mapped action the graph silently ignored, which made
  `next_action` total in the domain and partial in practice.
