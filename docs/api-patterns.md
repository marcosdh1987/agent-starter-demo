# API Patterns: Conversational Graph vs Deterministic Workflow

This template currently exposes conversational endpoints. Use this guide to design a clear API boundary when adding deterministic workflows.

## Pattern A: Conversational Endpoints (LLM Graph)

Current endpoints:
- `POST /chat`
- `POST /v1/chat/completions`
- `GET /v1/models`

Properties:
- Natural language input
- Open-ended output
- A tool loop behind each request

These take a sentence, which is right for a person and wrong for a calling
program. See Pattern F for the endpoints a program uses.

## Pattern B: Deterministic Workflow Endpoints

Recommended endpoint shape:
- `POST /workflows/{workflow_id}/execute`
- `GET /workflows/{workflow_id}/status`
- `GET /workflows/{workflow_id}/audit`

Properties:
- Strict schema validation
- Explicit transitions and statuses
- Immutable audit trail per execution

## Boundary Rules

- Do not put compliance decisions only in prompt text.
- Do not expose deterministic workflow internals through chat responses only.
- Keep workflow payload models independent from chat message models.

## Suggested Payload Contract

Input:
- `workflow_id`
- `payload`
- `request_id`

Output:
- `workflow_id`
- `status`
- `result_payload`
- `errors`
- `audit_events`

---

## Pattern C: Session-Scoped Conversational Endpoints

Pattern A is stateless: every request starts from an empty transcript, on a
checkpoint thread created for that request and discarded when it ends, so two
callers can never see each other's turns (ADR-0015). That is correct for a
one-shot question and wrong for a conversation, and today both `POST /chat` and
`POST /v1/chat/completions` discard prior turns.

A session-scoped endpoint takes a `thread_id` and threads it through to
`AgentService.run(question, thread_id=...)`. The run then sees the prior turns
and the exchange is stored once, by the checkpointer.

Runs execute in the server's worker thread pool, not on the event loop, so
`/health` answers during a run and several runs proceed at once.

Two requests for the **same** `thread_id` do not proceed at once: the second
waits for the first and then sees its turn. A checkpointer does not lock a
thread, so without this both would start from the same checkpoint and one turn
would be lost. The lock is per process. If you run several server processes
over one checkpoint store, route a conversation to one process or serialise it
in front of them.

Proposed surface:

| Endpoint | Purpose |
|---|---|
| `POST /v1/sessions` | Start a thread; returns its `thread_id` |
| `POST /v1/sessions/{thread_id}/messages` | One turn, with history |
| `GET /v1/sessions/{thread_id}` | The transcript so far |
| `POST /v1/sessions/{thread_id}/fork` | Branch from a checkpoint |

Fork is the one worth explaining. It exists so two approaches can be explored
from a shared prefix without either disturbing the other — the same capability
Claude Code exposes as `fork_session`. The application-facing contract is
`ConversationStore` in `application/ports.py`; the checkpointer that backs it is
an infrastructure detail the endpoint never sees.

Boundary rules:

- The `thread_id` is a transport-level identifier. Do not overload it as the
  tracing `session_id`; they have different lifetimes.
- A request without a `thread_id` must keep working, statelessly. Multi-turn is
  an addition, not a migration.

## Pattern D: Structured Extraction Endpoints

Extraction is not a conversation, so it should not borrow the chat contract. The
caller sends a document and gets back either a validated object or the reasons it
could not be produced — never prose about the difficulty.

```
POST /v1/extract
  { "document": "...", "schema": "invoice" }
->
  { "extraction": {...} | null,
    "issues": [{ "code": "total_mismatch", "message": "...",
                 "recoverable_from_source": true }],
    "attempts": 2,
    "needs_human": false }
```

`ExtractionService` owns the retry loop, so the endpoint stays a translation
layer. Two response details carry the point of the pattern:

- **`issues` is populated even on success-shaped responses.** A schema-valid
  extraction can still be arithmetically wrong; hiding that behind a 200 with a
  clean body is the failure this whole path exists to prevent.
- **`recoverable_from_source` tells the caller whether to retry or route to a
  human.** Retrying for a figure the document does not contain burns budget to
  arrive at the same gap.

## Pattern E: Human-in-the-Loop Review Endpoints

Anything routed to a person needs a surface for that person. The queue is a port
(`HumanReviewQueue`), so the endpoints are thin.

| Endpoint | Purpose |
|---|---|
| `GET /v1/review` | Items waiting on a human |
| `POST /v1/review/{item_id}` | Record a verdict |

The verdict is `accepted`, `corrected`, or `rejected`, and a `corrected` verdict
must carry the corrected value — `ReviewDecision` rejects one that does not,
because a correction without the correction is just a rejection with extra steps.

Boundary rules:

- Route per **field**, not per document. One weak total should not send an
  otherwise clean invoice to a human.
- Queue the reason alongside the item. "Confidence 0.72" is actionable;
  "low confidence" is not.

---

## Pattern F: The Service Contract (agent-to-agent)

A sentence is the wrong input when the caller is another program: it knows it
wants `search_cards`, and hoping a sentence routes there is not a contract.
Three endpoints make an agent addressable by a program rather than only a person.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness, plus which agent and which version answered |
| `GET /capabilities` | Machine-readable list of invocable operations |
| `POST /invoke` | Run one named capability with named arguments |

Properties:

- **Named operations, named arguments.** No routing by prose.
- **One result shape.** The body is always a `ToolResultEnvelope`, on every
  status code, so a caller has one parse path.
- **The status code is derived from `error_category`,** losslessly: 404 unknown
  capability, 422 bad arguments or validation failure, 403 permission, 409
  business, 503 + `Retry-After` transient. A client reading only the body is
  correct; so is a proxy reading only the status.
- **`empty` is not an error.** A search that matched nothing succeeded.
- **An escalated answer is still `ok`,** with `escalated` in `data` — matching
  `POST /chat`, which already returns 200 with `escalated: true`.

`GET /.well-known/agent.json` renders the same manifest plus an `endpoints` map.
Its `capabilities` field previously held `["tool_use", "reflection"]` — traits
rather than invocable operations — and now lists what `POST /invoke` accepts.

Boundary rules:

- The capability contract lives in `domain/service_contract.py` and imports
  neither FastAPI nor LangChain. HTTP, the CLI and MCP are adapters over one
  `Agent.invoke`; a contract expressed in FastAPI terms would not be.
- Declare argument *names*, not JSON Schema. Types and cross-field rules belong
  in the handler.
- Do not add retry or circuit-breaking policy to the endpoint. The envelope says
  whether a failure is retryable; the caller decides.

Full contract, deployment and agent-to-agent calls: `docs/agent-network.md`.
Rationale: `docs/adr/0005-agent-service-contract.md`.
