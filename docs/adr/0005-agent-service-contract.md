# ADR-0005: A capability contract, so an agent is addressable by a program

- **Status:** Accepted
- **Date:** 2026-08-23
- **Deciders:** Marcos Soto
- **Related:** `docs/adr/0004-tool-contract-enforced-end-to-end.md`,
  `docs/agent-network.md`, `docs/building-your-agent.md`,
  `.github/domain-boundaries.md`

## Context

This repository is a template for building one standalone agent. The goal is to
also support a maintainable network of agents deployed as services —
`trello-agent`, `github-agent`, `documents-agent` — each independently runnable
as a Python package, a CLI, an HTTP API, a container, and eventually MCP.

Two things blocked that, and both were symptoms of the same gap: **nothing
described what an agent can do in a form another program could act on.**

1. `GET /.well-known/agent.json` returned `capabilities: ["tool_use",
   "reflection"]` — a literal list inside a route handler. Those are *traits*,
   not invocable operations. A peer reading them could not act on either.
2. The only way to ask the agent to do something over HTTP was `POST /chat`,
   which takes free-form natural language. A caller needing `search_cards` had
   to hope a sentence would route to the right tool, and had no stable contract
   to depend on.

The constraint that shaped the answer: the agent's logic must exist **once**.
HTTP, the CLI and MCP are transports. A contract defined in FastAPI terms would
already have failed that test.

## Decision

### 1. The capability contract is domain, and framework-free

`domain/service_contract.py` holds `CapabilitySpec`, `ServiceManifest`,
`CapabilityRequest` and two errors. It imports the standard library, `pydantic`,
and `domain/tools/errors.py` — nothing else. It is modelled directly on
`domain/model_catalog.py`, which already solves this shape of problem for
models: a frozen registry authored in Python, rendered to a stable API dict at
the edge.

`application/capability_service.py` binds specs to handlers and dispatches.
`Agent.manifest()` and `Agent.invoke()` are what every transport calls.

**A capability handler is not a port.** It is
`Callable[[Mapping[str, Any]], ToolResultEnvelope]`, a type alias. A port exists
to invert a dependency on infrastructure; handlers are supplied *downward* by
the composition root and the application never reaches for one it was not given.
A one-method Protocol whose method is `__call__` is a type alias in costume.
Recorded in the "Deliberately NOT ports" list in `application/ports.py`, together
with the same verdict for `RemoteAgentClient`.

### 2. `ToolResultEnvelope` is the invocation result

ADR-0004 established the envelope as the tool contract. This extends it to the
service boundary rather than inventing a second result type.

It already distinguishes empty from failed and retryable from not, and already
renders itself as an MCP `CallToolResult` via `to_mcp_payload()`. Three
transports therefore share one result shape for free — and, more importantly,
none of them **can** disagree about what "failed" means.

Consequence worth stating: **an escalated run stays `ok`**, with `escalated` in
`data`. Mapping it to an error reads well in isolation, but `POST /chat` already
returns 200 with `escalated: true`, and two endpoints in one process disagreeing
about whether a truncated answer is an error is worse than either choice alone.
The rule from ADR-0004 is that an incomplete answer must be *detectable*;
`data["escalated"]` is machine-readable and satisfies it.

### 3. `POST /invoke` always returns an envelope; the status code is derived

The response body is a `ToolResultEnvelope` on every path, **including 404 and
422**. The status code is a lossless function of `error_category`:

| Category | Status | Why that one |
|---|---|---|
| (routing) unknown capability | 404 | The request never reached a handler |
| (routing) bad arguments | 422 | Same, and distinct from "the capability failed" |
| `VALIDATION` | 422 | |
| `PERMISSION` | 403 | What an operator greps for |
| `BUSINESS` | 409 | Understood and refused, not malformed |
| `TRANSIENT` | 503 + `Retry-After` | What HTTP clients and proxies already retry |

The status never carries information the body lacks. A client reading only the
body is correct; a proxy, dashboard or load balancer reading only the status is
also correct. The rejected alternative — always 200, failure only in the body —
is simpler to consume and makes every failure invisible to infrastructure.

This is what lets `RemoteAgentClient.invoke` parse the body **regardless of
status code**: one parse path, and the peer's own categorisation survives the
hop instead of being re-guessed from a number.

### 4. Discovery is DNS

Peers are configured as `PEER_AGENTS_JSON`, a name-to-URL map. Under Docker
Compose a service name is already a hostname, so `http://trello-agent:8008`
resolves with no registry, no broker and no mesh. `build_remote_agent_tools`
turns each peer's capabilities into LangChain tools named `<peer>__<capability>`,
described from the peer's own manifest — which is what `/capabilities` is for.

## Consequences

**Behaviour change to notice.** `/.well-known/agent.json` now renders the same
manifest as `/capabilities`. Its `capabilities` field changes meaning: it lists
invocable operations rather than the traits `["tool_use", "reflection"]`. That
is the intended fix, but a consumer parsing the old values sees different data.

`/health` gains `name` and `version`. `{"status": "ok"}` survives as a subset, so
no client breaks, but `tests/test_api.py` asserted exact dict equality and was
updated.

**A pre-existing bug this surfaced and fixed.** `configurable.thread_id` reached
the graph only inside the *tracer's* run config. A compiled graph carrying a
checkpointer requires that key, so with Langfuse disabled — the default —
**every** run against the default in-memory checkpointer raised
`Checkpointer requires one or more of the following 'configurable' keys`. `POST
/chat` and `POST /twilio/sms` returned 500 on a stock configuration, and with
Langfuse enabled an explicit `thread_id` never reached the checkpointer either,
because the tracer writes the *session* id there — so two conversations shared
one checkpoint namespace and `run(question, thread_id=...)` kept no history.

`AgentService._graph_config` now sets the key where the caller's intent is known
and merges the tracer's config over it. Tracing stays a side concern that may be
absent; thread identity does not. Four tests asserted the old behaviour and were
rewritten. This was not part of the capability contract, but the default
`answer_question` capability was dead without it.

`API_HOST` and `API_PORT` were declared in `AgentConfig` and read by nothing.
The new `langchain-agent-api` console script reads them, and `Dockerfile.api`
uses it — two configuration fields that configured nothing were a documentation
bug in a template.

Nothing existing was replaced: `/chat`, the OpenAI-compatible API, `/twilio/sms`,
the CLI's `--question` and `--interactive`, MCP tool loading, LangGraph and
Langfuse all behave exactly as before. With `PEER_AGENTS_JSON` at its `{}`
default, the single-agent path costs nothing for any of this.

## Alternatives considered

**A separate composition object rather than methods on `Agent`.** All three
transports already hold an `Agent`. A second object means every transport wires
two things and can wire them inconsistently — the precise failure "the logic
exists once" is meant to prevent.

**JSON Schema for arguments.** `validate_arguments` checks required and
undeclared *names* only. That removes a required-key check from every handler in
every derived agent while staying a pure function over primitives. Types, ranges
and cross-field rules belong in the handler, where the domain knowledge is.

**Shipping an MCP server now.** Deferred. The expensive half already exists —
`to_mcp_payload()` renders a `CallToolResult`, and `ServiceManifest` is the
`list_tools` payload minus a rename. What remains is roughly forty lines of glue,
against the cost of a new runtime dependency, a second server process with its
own transport, and its own container story. An MCP server is a fourth adapter
over `Agent.manifest()` / `Agent.invoke()` and lands without touching domain,
application or HTTP. `tests/test_service_contract.py` asserts the payload shape
so the seam cannot rot while unimplemented.

**A plugin loader for capabilities.** Rejected. This repository is a template you
clone, so the honest extension point is one clearly-marked function —
`build_capability_registry` in `agent.py` — not an entry-point scan or an
environment-variable import hook.

## Explicitly out of scope

Streaming or async job semantics on `/invoke`; authentication between peers;
retries, back-off or circuit breaking in `RemoteAgentClient` (the envelope tells
the caller whether to retry — deciding *for* them is a policy this template does
not own); service discovery, Kubernetes, message brokers; and any
`trello_agent`/`github_agent` package inside this repository. **The template
ships the contract, not the domain agents.**
