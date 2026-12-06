# Agents as services: the contract, and a network of them

This template builds one agent. This page is about building several — a
`trello-agent`, a `github-agent`, a `documents-agent` — each deployed
independently and each able to call the others without knowing anything about
how they are implemented.

The whole mechanism is three HTTP endpoints and Docker Compose's internal DNS.
There is no service registry, no message broker, no mesh and no Kubernetes. If
you find yourself needing one, this page is the wrong starting point.

The rationale for every decision below is in
[ADR-0005](adr/0005-agent-service-contract.md).

## The contract

Every agent built on this template answers three endpoints. They are the same
three whatever the agent does, which is what makes a network of them tractable.

### `GET /health`

```json
{ "status": "ok", "name": "trello-agent", "version": "1.0.0" }
```

A liveness probe, and the target of the container `HEALTHCHECK`. It reads
configuration, never the agent — that is deliberate, so it cannot quietly become
a readiness probe. Uvicorn does not serve a request until startup finishes, so
readiness is already implied by the socket being open.

### `GET /capabilities`

What the agent can do, in a form a program can act on:

```json
{
  "name": "trello-agent",
  "version": "1.0.0",
  "capabilities": ["search_cards", "create_card", "move_card"],
  "description": "Trello board and card operations.",
  "capability_details": [
    {
      "name": "search_cards",
      "summary": "Find Trello cards matching a text query.",
      "required_arguments": ["query"],
      "optional_arguments": ["board_id"]
    }
  ],
  "metadata": {}
}
```

`capabilities` is a flat list of names, because that is what a caller routing a
request needs. `capability_details` carries the rest, and is what lets a peer
build a tool description from this manifest instead of hardcoding one that can
drift.

`GET /.well-known/agent.json` renders the same manifest plus an `endpoints` map,
so A2A discovery and `/capabilities` cannot disagree.

### `POST /invoke`

```bash
curl -X POST localhost:8011/invoke -H 'content-type: application/json' -d '{
  "capability": "search_cards",
  "arguments": {"query": "roadmap"},
  "request_id": "req-7"
}'
```

`request_id` is optional and echoed back in a failure's `detail`. It is the
first thing you want when debugging a call chain across four containers.

## The result envelope

`POST /invoke` **always** returns a `ToolResultEnvelope` as its body — on 200,
on 404, on 503. This is the same contract tools already use
([ADR-0004](adr/0004-tool-contract-enforced-end-to-end.md)), extended to the
service boundary, so a remote capability failure and a local tool failure have
one shape.

```json
{
  "status": "error",
  "message": "Trello is unreachable.",
  "data": null,
  "error_category": "transient",
  "is_retryable": true,
  "attempted": "search_cards",
  "retry_after_seconds": 30,
  "detail": {"request_id": "req-7"}
}
```

`status` is `ok`, `empty` or `error`. **`empty` is not an error** — a search that
matched nothing succeeded.

The HTTP status code is a lossless function of `error_category`. It never
carries information the body lacks, so a client that reads only the body is
correct, and a proxy that reads only the status is also correct:

| Situation | Status | `error_category` | Retryable |
|---|---|---|---|
| Success | 200 | — | — |
| No matches (`empty`) | 200 | — | — |
| Unknown capability | 404 | `validation` | no |
| Missing/undeclared argument | 422 | `validation` | no |
| Handler validation failure | 422 | `validation` | no |
| Refused by policy | 403 | `permission` | no |
| Understood and refused | 409 | `business` | no |
| Upstream down or timed out | 503 + `Retry-After` | `transient` | **yes** |
| Agent not started yet | 503 | — | yes |

**An escalated answer is still `ok`.** A run truncated at `max_tokens` returns
`status: "ok"` with `data.escalated: true` and `data.stop_reason`. `POST /chat`
already behaves this way; the rule is that an incomplete answer must be
*detectable*, not that it must be an error. Read the flag before presenting the
answer.

## Configuring an agent's identity

One image, N deployments. Everything that distinguishes a `trello-agent` from a
`github-agent` at the service level is environment:

| Variable | Default | What it is |
|---|---|---|
| `AGENT_SLUG` | `langchain-agent` | Machine-readable service id → `manifest.name` |
| `AGENT_VERSION` | `0.1.0` | Advertised on `/health` and `/capabilities` |
| `AGENT_DESCRIPTION` | `LangChain/LangGraph agent.` | One line, for a human reading the manifest |
| `AGENT_METADATA_JSON` | `{}` | Free-form `{"team": "platform"}` |
| `AGENT_NAME` | `LangChain Agent` | **Display** name; feeds Langfuse trace names |
| `PEER_AGENTS_JSON` | `{}` | `{"trello-agent": "http://trello-agent:8008"}` |
| `API_HOST` / `API_PORT` | `0.0.0.0` / `8008` | Where `langchain-agent-api` binds |

`AGENT_NAME` and `AGENT_SLUG` are separate on purpose: one is what a human
reads, the other is what a program addresses. Merging them would silently rename
every historical Langfuse trace.

## Adding a capability

The seam is one function — `build_capability_registry` in
[`src/agent_starter_demo/agent.py`](../src/agent_starter_demo/agent.py). No plugin
loader, no entry-point scan: this is a template you clone, so the honest
extension point is a marked function.

```python
# In your derived agent, e.g. src/trello_agent/capabilities.py
from agent_starter_demo.application.capability_service import CapabilityRegistry
from agent_starter_demo.domain.tools.errors import ToolResultEnvelope


def register_trello_capabilities(registry: CapabilityRegistry, client) -> None:
    @registry.capability(
        "search_cards",
        summary="Find Trello cards matching a text query.",
        required_arguments=("query",),
        optional_arguments=("board_id",),
    )
    def search_cards(arguments):
        cards = client.search(arguments["query"], board=arguments.get("board_id"))
        if not cards:
            return ToolResultEnvelope.empty(
                "No cards matched.", attempted=arguments["query"]
            )
        return ToolResultEnvelope.ok(f"Found {len(cards)} cards.", {"cards": cards})
```

Then wire it in `build_capability_registry`:

```python
registry = build_default_registry(service, name=config.agent_slug, ...)
register_trello_capabilities(registry, TrelloClient(...))
return registry
```

Three things you never write: the required-argument check (the spec does it), the
exception-to-category mapping (the registry does it), and the HTTP layer.

A raised exception becomes a categorised envelope automatically — `TimeoutError`
and `ConnectionError` become retryable `transient`, `PermissionError` becomes
`permission`, `ValueError` and `TypeError` become `validation`, anything else
becomes `business`. Return an envelope yourself when you know better.

Every agent starts with one capability, `answer_question`, which wraps the
agent's tool loop. That is what makes a fresh clone a working service
before you have written anything. Delete it from `build_capability_registry` if
free-form questions are not part of what your agent offers.

## Every transport, one implementation

The logic lives once, in `Agent.manifest()` and `Agent.invoke()`. HTTP, the CLI
and (eventually) MCP are adapters over it.

```text
Python package ─┐
CLI ────────────┤
HTTP ───────────┼──► Agent.manifest() / Agent.invoke() ──► CapabilityRegistry
MCP ────────────┘
```

As a package:

```python
from agent_starter_demo import Agent
from agent_starter_demo.domain.service_contract import CapabilityRequest

agent = Agent()
print(agent.manifest().capability_names())
envelope = agent.invoke(
    CapabilityRequest(capability="answer_question", arguments={"question": "Hi"})
)
```

From a shell — both print JSON, and a failed invocation exits non-zero, because
`set -e` cannot read a JSON body:

```bash
langchain-agent --list-capabilities
langchain-agent --capability answer_question \
    --arguments '{"question": "What is the Eiffel Tower?"}'
```

`--question` and `--interactive` are unchanged.

## Running a network

```bash
make dc-agents-up      # build and start
make dc-agents-logs    # follow every agent
make dc-agents-down    # stop
```

[`docker-compose.agents.yml`](../docker-compose.agents.yml) runs three services
**from the same image**, differing only by environment — that is the
demonstration:

| Service | Host port | In-network URL |
|---|---|---|
| `trello-agent` | 8011 | `http://trello-agent:8008` |
| `github-agent` | 8012 | `http://github-agent:8008` |
| `coordinator-agent` | 8010 | `http://coordinator-agent:8008` |

**Discovery is DNS, and nothing else.** Compose puts every service on a default
network and registers each service *name* as a hostname. `http://trello-agent:8008`
resolves from inside any container in the file. There is no `networks:` block
because the default network is the whole mechanism.

Health checks make `depends_on` meaningful:

```yaml
depends_on:
  trello-agent:
    condition: service_healthy
```

`service_healthy`, not `service_started`: the coordinator reads its peers'
manifests at startup, so a peer that is merely running is not yet useful to it.
The check lives in `Dockerfile.api` and uses the interpreter rather than `curl`,
which `python:3.11-slim` does not ship. Its `--start-period` is 40s because
startup imports LangChain and LangGraph, and a check failing in that window would
make `depends_on` flap.

Verify:

```bash
docker compose -f docker-compose.agents.yml ps      # all three (healthy)
curl -s localhost:8011/capabilities | jq -r .name   # trello-agent
```

## One agent calling another

### As a script

[`examples/agent_network.py`](../examples/agent_network.py) is the minimal
version — it knows a URL and a capability name, and imports nothing from the
callee:

```bash
uv run python examples/agent_network.py http://localhost:8011
uv run python examples/agent_network.py http://localhost:8011 \
    answer_question '{"question": "What is the Eiffel Tower?"}'
```

```python
from agent_starter_demo.infrastructure.tools.remote_agent import RemoteAgentClient

peer = RemoteAgentClient("http://trello-agent:8008")
peer.manifest()                                    # what it offers
envelope = peer.invoke("search_cards", {"query": "roadmap"})
if envelope.is_retryable:
    ...                                            # your retry policy, not ours
```

`RemoteAgentClient.invoke` returns an envelope for **every** outcome, including
an unreachable peer — which arrives as retryable `transient`. It parses the
response body regardless of status code, so the peer's own categorisation
survives the hop instead of being re-guessed from a number.

It does not retry, back off or break a circuit. The envelope says whether a
failure is worth retrying; deciding *for* the caller is a policy this template
does not own.

### As tools the model can choose

Set `PEER_AGENTS_JSON` and each peer's capabilities become LangChain tools at
startup, named `<peer>__<capability>` and described from the peer's own manifest:

```bash
PEER_AGENTS_JSON='{"trello-agent": "http://trello-agent:8008"}'
```

The coordinator in `docker-compose.agents.yml` is configured this way. An
unreachable peer is skipped with a warning, or is fatal under `MCP_FAIL_FAST` —
one flag for "a remote catalogue could not be read", governing MCP servers and
peers alike rather than two that can disagree.

With `PEER_AGENTS_JSON` at its `{}` default this costs a single agent nothing.

## Exposing the same capabilities over MCP

Not implemented, and deliberately so — but the seam is real and tested. The
expensive half already exists: `ToolResultEnvelope.to_mcp_payload()` renders an
MCP `CallToolResult`, and `ServiceManifest` is the `list_tools` payload minus a
rename. An MCP server is a fourth adapter over the same two methods:

```python
from mcp.server import Server                    # not a dependency of this repo

from agent_starter_demo import Agent
from agent_starter_demo.domain.service_contract import CapabilityRequest

agent = Agent()
server = Server(agent.manifest().name)


@server.list_tools()
async def list_tools():
    return [
        {
            "name": spec.name,
            "description": spec.summary,
            "inputSchema": {
                "type": "object",
                "properties": dict.fromkeys(
                    spec.required_arguments + spec.optional_arguments,
                    {"type": "string"},
                ),
                "required": list(spec.required_arguments),
            },
        }
        for spec in agent.manifest().capabilities
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    request = CapabilityRequest(capability=name, arguments=arguments)
    return agent.invoke(request).to_mcp_payload()
```

That is the whole of it, and it touches neither `domain/`, `application/` nor the
HTTP layer. It is left out of v1 because it costs a new runtime dependency, a
second server process with its own transport, and its own container story —
against a requirement marked "optional".
`tests/test_service_contract.py::test_a_capability_result_renders_as_an_mcp_call_tool_result`
pins the payload shape so the seam cannot rot while unimplemented.

Note that this is unrelated to the MCP **client** in
`infrastructure/tools/mcp.py`, which consumes other servers' tools and already
works.

## What this does not do

Deliberately absent, each because the simplest thing that works is a Compose
file and a DNS name:

- **Service discovery.** A name-to-URL map in an environment variable.
- **Authentication between peers.** Restrict at the network layer.
- **Retries, back-off, circuit breaking.** The envelope tells you; you decide.
- **Streaming or async jobs on `/invoke`.** Synchronous request/response only.
- **Kubernetes, brokers, queues, meshes.**

## See also

- [ADR-0005](adr/0005-agent-service-contract.md) — why the contract is shaped this way
- [ADR-0004](adr/0004-tool-contract-enforced-end-to-end.md) — the result envelope
- [building-your-agent.md](building-your-agent.md) — the seams, including this one
- [api-patterns.md](api-patterns.md) — the rest of the HTTP surface
