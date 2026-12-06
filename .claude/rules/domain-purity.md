---
paths:
  - "src/agent_starter_demo/domain/**/*.py"
---

# Domain layer

You are editing the domain layer. It holds decisions, not machinery.

## Import rule

Standard library and `pydantic`. Nothing else — not LangChain, not LangGraph, not
FastAPI, not a provider SDK, and **not `agent_starter_demo.config`**.

Domain functions take primitives: `max_iterations: int`, never an `AgentConfig`.
That constraint is what keeps this layer testable without a model, a network, or
a framework in the process.

## What belongs here

A rule that must hold regardless of what the model decided. If you can write it
as a pure function over primitives and assert it exhaustively, it is domain.

If it needs the framework to *decide* — not to execute, to decide — it is not
domain, and the split usually means you have two things: a pure policy here and
an adapter in `infrastructure/`. See `docs/domain-patterns.md` → Pattern 3.

## Type checking

`disallow_untyped_defs`, `disallow_any_generics` and `warn_return_any` all apply
here. No bare `dict`, `list`, `tuple` or `Callable` annotations; every `def`
carries a full signature including `-> None`.

## Enforcement

`tests/test_architecture_boundaries.py` walks the AST and fails the build on a
violation. It is not advisory.
