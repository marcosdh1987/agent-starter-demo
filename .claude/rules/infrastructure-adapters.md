---
paths:
  - "src/agent_starter_demo/infrastructure/**/*.py"
---

# Infrastructure layer

You are editing an adapter. This is where the framework lives.

## Import rule

May import `domain`, `application`, `config`, and any framework. Must **not**
import `interface` — nothing depends on the transport layer.

## What belongs here

Anything that touches LangChain, LangGraph, Langfuse, a provider SDK, the
filesystem, or the network. If it imports the framework, it is infrastructure —
that is the whole rule.

## The shape that keeps this testable

Inject the client; do not construct it inline. A module whose only untestable
line is the one that builds an SDK client can be exercised end to end with a
fake. `infrastructure/batch/anthropic_batches.py` isolates that line in
`build_anthropic_client` for exactly this reason.

Reserve `# pragma: no cover` for the literal construction line, never for logic.

## Failures

Tools return a `ToolResultEnvelope`, not prose. A caller needs the category to
decide about retrying, and "something went wrong" destroys it. See
`infrastructure/tools/wikipedia.py`.

Optional dependencies degrade with a message naming what to install — see
`infrastructure/graph/checkpointing.py` — rather than raising `ModuleNotFoundError`.
