# Architecture Decision Records (ADRs)

An ADR captures a single significant decision: the context that forced a choice, the
choice made, and its consequences. ADRs are immutable once accepted — if a decision
changes, write a new ADR that supersedes the old one rather than editing history.

> **Provenance.** These records were inherited from the template this
> repository was generated from, and they are kept as history. Some mention
> template-only mechanisms that are not part of this repository: several graph
> shapes ("blueprints"), a `make init` step, and flags that left optional
> features out of a new project. This repository installs one graph, the tool
> loop without a critic (`docs/architecture/agent-graphs.md`), and keeps every
> optional feature (the inspector, runtime skills and browser automation), each
> inert until used. Where a record mentions a `reflect` node, the reflection
> building blocks still exist but are not wired into the installed graph.

## When to write an ADR

Write one whenever you make a decision that is **hard to reverse** or that future
contributors (human or agent) would otherwise have to reverse-engineer:

- Choosing a framework, library, datastore, or external service.
- Defining or changing an architectural boundary or module layout.
- A non-obvious trade-off (performance vs. simplicity, build vs. buy).
- A convention everyone must follow.

Skip an ADR for routine, easily reversible changes — that is what `memory/` and
commit messages are for.

## How to write one

1. Copy `0000-template.md` to `NNNN-short-kebab-title.md` (next number, zero-padded).
2. Fill in Context, Decision, Consequences, and Alternatives considered.
3. Set status to `Proposed`; change to `Accepted` once agreed, or `Superseded by
   ADR-XXXX` when replaced.
4. Keep it short — one page is plenty. Link related ADRs and `memory/` entries.

The `/adr` slash command (Claude Code) scaffolds a new record from the template.

## Index

- [0001 — Record architecture decisions](0001-record-architecture-decisions.md)
- [0002 — Anthropic-native dual track](0002-anthropic-native-dual-track.md)
- [0003 — Drive the agent loop with stop_reason](0003-stop-reason-driven-agent-loop.md)
- [0004 — Enforce the tool contract end to end](0004-tool-contract-enforced-end-to-end.md)
- [0005 — A capability contract, so an agent is addressable by a program](0005-agent-service-contract.md)
- [0006 — Add LM Studio as a runtime provider without shipping a default model](0006-lmstudio-as-a-runtime-provider.md)
- [0007 — Observe the development process, not the agent runtime](0007-ai-delivery-observatory-scope.md) *(superseded by 0008)*
- [0008 — Derive work units from git; treat AI as an added dimension](0008-engineering-delivery-observatory.md) *(amended by 0009)*
- [0009 — Ship the Observatory's emitter only; the backend lives in a central collector](0009-emitter-only-engineering-telemetry.md)
- [0010 — Serve Studio from a dedicated entrypoint and a pinned CLI overlay](0010-langgraph-studio-as-a-pinned-overlay.md)
- [0011 — Record execution events from LangGraph's own stream; inspect them locally](0011-execution-events-and-local-inspector.md)
- [0012 — Export runtime telemetry through one OpenTelemetry provider](0012-runtime-observability-over-opentelemetry.md) *(proposed)*
- [0013 — Run proactive agents through a deterministic scheduler, not an LLM loop](0013-proactive-execution-runtime.md) *(proposed)*
- [0014 — Add runtime skills as a lightweight loader in the existing graph, not through Deep Agents](0014-runtime-skills-as-a-lightweight-loader.md)
- [0015 — Give a run without a thread a private one; let the store say who persists](0015-private-threads-for-threadless-runs.md)
- [0016 — Describe progressive complexity as three usage levels, not three frameworks](0016-progressive-complexity-as-usage-levels.md)
- [0017 — Offer browser automation as an opt-in capability whose browser owns its thread](0017-opt-in-browser-capability-on-a-browser-owned-thread.md)
- [0018 — Keep project-owned development skills in a directory governance sync never touches](0018-project-owned-skills-survive-governance-sync.md)

## Why ADRs exist

Decisions are the highest-value context to preserve: code shows *what*, ADRs explain
*why*. They make reviews faster, prevent re-litigating settled questions, and give
agents the rationale they need to extend the system consistently. See
`docs/agentic-workflow.md`.
