# Building your agent on this repository

This repository ships one agent — a tool loop with escalation and memory, and
no critic — plus a library of optional capabilities around it. This page is about
using it as a **base** rather than as a finished product: what you actually need,
what is opt-in, and where to cut.

The short version: `from agent_starter_demo.agent import Agent` pulls in 39 modules
of this package, 28 of them actual code and the rest package `__init__` files.
Everything beyond that is a library you import when you want it.

If you are deciding how much of this repository you need, start with
`docs/usage-levels.md`: it sorts every capability into three levels (simple,
specialized, autonomous) and says what each one requires.

Check it yourself rather than trusting the number. A module count is also the
weakest measure available; `make footprint` reports install size, startup time
and memory, and `tests/test_default_footprint.py` fails if a default agent
loads an opt-in dependency or reaches for the network.

```bash
uv run python -c "
import sys
before = set(sys.modules)
from agent_starter_demo.agent import Agent
loaded = {m for m in set(sys.modules) - before if m.startswith('agent_starter_demo')}
print(len(loaded)); print(*sorted(loaded), sep='\n')
"
```

## What you get by default

`Agent()` wires exactly this much:

| Piece | Module | Why it is default |
|---|---|---|
| The compiled graph | `infrastructure/graph/builder.py` | The agent itself |
| A checkpointer | `infrastructure/graph/checkpointing.py` | Makes `thread_id` mean something |
| A conversation store | `infrastructure/conversation.py` | Multi-turn, resume, fork |
| A tracer | `infrastructure/observability.py` | Degrades to a no-op when unconfigured |
| A safety valve | `domain/orchestration/loop.py` | Bounds a run that keeps calling tools |
| A capability registry | `application/capability_service.py` | Makes the agent addressable by a program, not only a person |

Nothing else is constructed. No coordinator, no extraction service, no policy
engine, no review queue.

**What a run returns.** `Agent.run` gives back a string that also carries
`escalated` and `stop_reason`. Read them before presenting the answer: a turn cut
off at `max_tokens`, refused, or stopped by the safety valve is not a complete
response, and the flag is the only thing that distinguishes it from one.

**Turning memory off** is one environment variable: `CHECKPOINTER=none`. The
agent goes back to being stateless and `fork()` raises rather than pretending.
**Making it durable** is two: `CHECKPOINTER=sqlite` and `CHECKPOINTER_PATH`,
after `uv sync --extra sqlite`.

**A run without a `thread_id` is isolated.** It starts from an empty
transcript, on a thread no other run can read, and leaves nothing in the
checkpointer. Pass a `thread_id` to continue a conversation (ADR-0015).

## What is opt-in

These are libraries. They are imported only if you import them, and none of them
is reachable from `Agent()`. The last three rows of the table, runtime skills,
the inspector and the browser, are optional features: this repository keeps all
three, and each can be deleted as a unit (see "What to delete if you want
less").

| Want to… | Import |
|---|---|
| Refuse a tool call until a fact is established | `domain/policy/preconditions.py` — pass the engine as `Agent(policy=...)` |
| Decide when to hand off to a human | `domain/policy/escalation.py` |
| Run subagents in parallel with isolated context | `application/coordinator_service.py` + `infrastructure/graph/subagents.py` |
| Extract structured data with validation and retry | `application/extraction_service.py` |
| Keep claim→source attribution through synthesis | `domain/evidence/provenance.py` |
| Route low-confidence fields to a person | `application/hitl_service.py` |
| Process documents at half price overnight | `application/batch_service.py` |
| Review code in independent multi-pass runs | `application/review_service.py` |
| Survive a context window with notes | `infrastructure/persistence/scratchpad.py` |
| Keep exact values out of summarisation | `domain/context/facts.py` |
| Call another agent over HTTP | `infrastructure/tools/remote_agent.py` — or just set `PEER_AGENTS_JSON` |
| Give one agent several specialisations, disclosed on demand | `infrastructure/graph/skills.py` + `application/skill_registry.py` — see `docs/runtime-skills.md` and `examples/skills_agent.py` |
| Watch runs as a graph, offline | set `INSPECTOR_ENABLED=true`, then `make inspector` — `infrastructure/inspector/`, see `docs/agent-inspector.md` |
| Read web pages in a real browser (JavaScript-rendered, signed-in, watched over time) | `infrastructure/tools/browser.py` (`build_browser_toolkit`) — see `docs/browser-automation.md` and the `build_browser_agent` development skill |

One subpackage is **not product code at all** and never ships in the wheel:

- `skills_sync/` — the harness engine that generates `.claude/`, `.opencode/`, etc.

## The four seams worth knowing

Everything above hangs off four extension points. If you understand these, you
can build a differently-shaped agent without touching the base.

### 1. The graph — your agent's shape

`AgentService` accepts anything satisfying `GraphRunner`: an object with
`invoke(input, config)` and `stream(input, config)`. LangGraph's
`CompiledStateGraph` satisfies it structurally, with no adapter.

That means your graph can have its own nodes, its own edges, and its own state
keys. `examples/minimal_agent.py` is a working one — a single model call, no
tool loop — that reuses the config, the model factory, the tracer and
the stop-reason policy unchanged.

```bash
uv run python examples/minimal_agent.py "What is the Eiffel Tower?"
```

Start there when your agent's shape differs from the default.

**Adding a critic.** The installed graph ends a finished turn at END; nothing
judges the answer. The building blocks of a reflection loop are in the
repository and deliberately not wired: the pure policy in
`domain/reflection.py`, the `reflect` node and `route_after_reflect` that
`_build_nodes` returns (`infrastructure/graph/nodes.py`), the reflection prompt
in `domain/prompts/defaults.py` (Langfuse name `agent-reflection`), and
`MAX_ITERATIONS`, which caps a reflection loop and has no effect on the tool
loop. Wiring them is one node and two edges in `builder.py`: add `reflect`,
send a finished turn to it instead of END, and route out of it with
`route_after_reflect`. It roughly doubles the model calls per turn.

**The `build_graph` contract.** `agent.py` imports `build_graph` from
`infrastructure/graph/builder.py` and calls it one way, whatever shape sits
behind it:

```python
build_graph(config, tools, checkpointer=..., policy=..., tool_choice=...)
```

So every builder — the shipped tool-loop graph, and any you write — must
accept `policy`, `facts_from_state` and `tool_choice` as **keyword-only
parameters defaulting to `None`**, even when the shape has no use for them. A
graph that makes no tool calls ignores all three; it still declares them,
because the alternative is `Agent` special-casing each shape. A builder missing
one raises `TypeError` the first time the agent is constructed.
`tests/test_graph.py` calls the shipped builder directly, so a broken contract
fails in CI rather than at runtime.

`langgraph.json` does **not** name `build_graph`: the LangGraph Agent Server
accepts factories of at most two parameters and calls them on every request.
It names `infrastructure/graph/studio.py:make_graph`, an async zero-argument
factory that builds the same graph once. If your composition root passes a
`policy` or `tool_choice`, pass them there too. See `docs/langgraph-studio.md`.

### 2. The ports — your agent's collaborators

`application/ports.py` holds ten Protocols. Depend on them, not on concrete
adapters, and your use case stays testable without a model, a network, or
LangGraph. Every one of them has a fake in the test suite you can copy.

The module also documents what is deliberately **not** a port and why — worth
reading before you add one, because a port with no implementations is
speculative generality the governance forbids.

### 3. The layer rule — where new code goes

> If it imports the framework, it is infrastructure.

- `domain/` — stdlib and `pydantic` only. Pure decisions, exhaustively testable.
- `application/` — use cases. Depends on `domain`, `config`, and Protocols.
- `infrastructure/` — adapters. Anything that touches a framework or the network.
- `interface/` — transport. FastAPI, the CLI.
- `agent.py` — the composition root, and the only place ports bind to adapters.

`tests/test_architecture_boundaries.py` enforces this by walking the AST. It is
not advisory, which is the point: the rule survives you forgetting it.

### 4. The capability registry — what your agent offers other programs

`Agent.run` takes a sentence. That is right for a person and wrong for a caller
that needs `search_cards` specifically, so an agent also declares *capabilities*:
named operations, with named arguments, that another program can discover and
invoke.

`build_capability_registry` in `agent.py` is where a derived agent declares its
own. It is one marked function rather than a plugin loader, because this is a
template you clone:

```python
registry = build_default_registry(service, name=config.agent_slug, ...)
register_trello_capabilities(registry, TrelloClient(...))
return registry
```

Every agent starts with `answer_question`, so a fresh clone already answers
`POST /invoke`. The definition of a capability lives in
`domain/service_contract.py` and imports neither FastAPI nor LangChain, which is
what lets HTTP, the CLI and (eventually) MCP be three adapters over one
`Agent.invoke`.

Read `docs/agent-network.md` when you want several agents talking to each other.

## A worked path: your own agent

1. **Copy `examples/minimal_agent.py`.** It is about 120 lines and already correct.
2. **Change the graph.** Add your nodes, your edges, your state keys. Keep the
   escalation branch — a response truncated at `max_tokens` must not be returned
   as though it were complete.
3. **Add tools** in `infrastructure/tools/`, returning `ToolResultEnvelope` so
   failures carry a category rather than an apology, and list them in
   `build_local_tools(config)` in `infrastructure/tools/providers.py`, the one
   function every entry point reads. `docs/adding-tools.md` is the full
   walkthrough. See also `wikipedia.py`, which
   also shows the two things a tool description must do beyond naming itself:
   state the input format, and say what the tool is *not* for
   (`WIKIPEDIA_DESCRIPTOR`). A tool that raises instead of returning an
   envelope still reaches the model as one — the tool node wraps it — but
   classifying the failure yourself is better than letting the safety net guess.
4. **Put decisions in `domain/`.** If a rule must hold regardless of what the
   model decided, it is a precondition, not a prompt. See
   `docs/domain-patterns.md` → Pattern 3.
5. **Reach for the optional packages** only when you hit the problem they solve.

## What to delete if you want less

Nothing is load-bearing beyond the four defaults. If a capability is noise for
your project, delete its `domain/` package, its `application/` service, its
`infrastructure/` adapter and its test file together — they are self-contained
by construction, and `make check` will tell you immediately if you were wrong.

The one caveat: `domain/orchestration/loop.py` and `domain/tools/errors.py` are
no longer optional. The graph routes on the first and the Wikipedia tool returns
the second. `domain/reflection.py` is imported by `infrastructure/graph/nodes.py`
even though the installed graph does not wire the critic, so deleting it means
deleting the `reflect` node function with it.

## Where to read next

- `docs/domain-patterns.md` — LLM graph vs deterministic workflow vs the hybrid
- `docs/agent-network.md` — the service contract, and several agents on one network
- `docs/api-patterns.md` — endpoint shapes, including sessions and fork
- `.github/domain-boundaries.md` — the layer rules in full
