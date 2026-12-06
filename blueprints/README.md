# Agent blueprints

Three starting shapes for the agent graph. `make init` copies the one you choose
into `src/<your project>/infrastructure/graph/builder.py` and **deletes this
directory** — you end up with one package, one shape, no leftovers.

```bash
make init NAME=chatbot TYPE=tool_loop
```

`TYPE` chooses the shape. `WITH=inspector,skills` separately chooses whether
the project keeps the run inspector and runtime skills; by default it keeps
neither. See `docs/project-init.md`.

| Type | Shape | Good for |
|---|---|---|
| `reflection` | model → tools → critic → model | Open-ended questions where a second pass improves the answer |
| `tool_loop` | model → tools → model | Most agents. Tools without the cost of a critic on every turn |
| `minimal` | model → answer | Classification, extraction, routing — anything one call settles |

`reflection` is the default, because it is what this template has always shipped.

## What is actually different

Only the graph. Every blueprint keeps the same config, model factory, tools,
tracer, checkpointer, ports and services — that is the point of the layering.
Each one also keeps the `escalate` branch, because a response truncated at
`max_tokens` must not be returned as though it were complete, whatever the shape.

## The signature every blueprint shares

`agent.py` calls the builder the same way whatever shape is behind it:

```python
build_graph(config, tools, checkpointer=..., policy=..., tool_choice=...)
```

Every `build_graph` therefore declares `policy`, `facts_from_state` and
`tool_choice` as keyword-only parameters defaulting to `None` — `minimal`
included, which ignores all three because it calls no tools. Dropping one turns
into a `TypeError` the first time a generated project builds its agent, so
`tests/test_init_blueprints.py` asserts the signature and calls each builder for
real.

## Choosing later

Nothing here is a one-way door. The graph is one file; swapping it afterwards is
copying a different builder and adjusting the nodes it wires. See
`docs/building-your-agent.md`.
