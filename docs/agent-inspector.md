# Local Agent Inspector

A graphical debugger for agent runs that works offline and needs no account.
It shows the graph a run executed, which nodes ran and how often, the
transitions taken, tool calls and their results, checkpoints, escalations,
durations, and token usage when the provider reported it. You can step through
a finished run event by event or follow a live one.

![A completed run, captured on the template's reflection graph: llm_call ran three times and reflect twice](assets/inspector/completed-run-with-loops.jpg)

The screenshots on this page that show a `reflect` node were captured on the
reflection graph of the template this repository was generated from; the
installed tool-loop graph has no such node, so the same run here shows
`llm_call` twice and `tools` once.

## Try it (no API key needed)

```bash
make inspector-demo     # records three runs through the real graph
make inspector          # http://127.0.0.1:8765
```

The demo's chat model is **scripted**, so the result is deterministic. The
graph, routing, tool node, checkpointer, `AgentService` and recorder are the
real ones. It records three runs:

1. A tool loop that finishes: `llm_call` asks for `lookup_city`, `tools` runs
   it, `llm_call` answers from the result, and the finished turn goes straight
   to END. The installed graph has no critic, so nothing revises the answer.
2. A tool returning a `transient` error envelope, on the same thread as the
   first run; `llm_call` then answers that the lookup is unavailable.
3. A `max_tokens` truncation that the graph routes to `escalate`, with no tool
   call.

The scripted model reports no token usage, and the inspector says "not
reported" instead of showing 0.

## Record your own runs

```bash
INSPECTOR_ENABLED=true make run-question     # or the API, or any script using Agent
make inspector
```

| Setting | Default | |
|---|---|---|
| `INSPECTOR_ENABLED` | `false` | wrap the graph with the recorder; nothing is imported when off |
| `INSPECTOR_DIR` | `.inspector` | run store; read from `.env` by the recorder and by `make inspector` alike. Only the default is gitignored: keep a custom directory outside the repository |
| `INSPECTOR_CAPTURE` | `preview` | `none`: structure only · `preview`: redacted and truncated · `full`: redacted only |
| `INSPECTOR_MAX_RUNS` | `200` | older runs are deleted as new ones start |

`examples/inspector_demo.py --live "your question"` records one run with your
configured provider through `Agent` itself.

## What you are looking at

![Step-through replay: event 22 of 29, llm_call executing for the third time](assets/inspector/replay-mid-run.jpg)

- **Graph.** The topology recorded with the run, laid out by the page itself (no
  CDN, works offline). The highlights:
  - visited nodes are tinted, with a ×count badge;
  - the executing node pulses;
  - an escalated `escalate` node is amber, a failed node red;
  - traversed edges are thickened and labelled with counts;
  - dashed edges are conditional.

  Click a node to filter the timeline to it.
- **Replay.** The slider and ◀ ▶ step through events. The server recomputes the
  summary as of that event, using the same projection as the live view.
- **Timeline.** Every recorded event, with its offset, LangGraph superstep,
  node, status, duration and a one-line detail. Click a row to see the full
  event in the details pane.
- **Cards.**
  - status, duration and stop reason (the escalation reason, else the last
    model response's own);
  - model ids, tokens, tool calls and errors;
  - loops (repeat visits), checkpoints, events and dropped events;
  - thread, session and graph version;
  - conversation: whether the run continues a thread or starts one, and where
    its starting messages came from. See the next section.

![A tool failure: the envelope's status and error category, next to the timeline](assets/inspector/tool-failure-event.jpg)

## Reading a multi-turn conversation

In interactive mode (`make run-interactive`) every turn shares one `thread_id`,
so the second question is answered with the first turn in view. Each turn is
still its own run, with its own file. The inspector says what a run started
from, so you do not have to work it out from checkpoint ids:

![The second turn of a conversation: two messages restored, one new, three in the state at the model call](assets/inspector/continued-conversation.jpg)

- **Run list.** A run that began with earlier messages carries `↪ +N prior`;
  one that began a conversation carries `new`.
- **Conversation card.** `continues · 2 restored + 1 new`, or
  `new · 1 msg in input`.
- **Run details.** With no event selected, the details pane shows a
  `conversation` block: the counts, the preview of the earlier messages, and
  how many messages were in the state behind each model response.
- **Timeline.** `model_response` and `node_started` rows end with
  `N msgs in state`.

The numbers come from these attributes:

| Event | Attribute | What it measures |
|---|---|---|
| `run_started` | `input_messages` | Messages handed to the graph for this run. Unchanged, and not what the model saw: with a checkpointer it is 1 on every turn. |
| `run_started` | `input_prior_messages` | Of those, how many come before the question (the last human message). History a caller carried inside the input. `null` when the input has no human message. |
| `run_started` | `input_prior_preview` | The last 6 of them, as `{type, preview}`. Present only when there are any. |
| `run_started` | `checkpointer` | Whether the graph was compiled with a checkpointer, so whether an input checkpoint is to be expected. `null` for a runner that is not a compiled graph. |
| `checkpoint_saved` | `source` | LangGraph's own label for the checkpoint: `input`, `loop`, `update` or `fork`. |
| `checkpoint_saved` (the run's `input` one) | `thread_messages_restored` | Messages the thread already held when the run began. |
| `checkpoint_saved` (the run's `input` one) | `thread_restored_preview` | The last 6 of them, as `{type, preview}`. Recorded once per run, not on every model call. |
| `node_started` | `state_messages_in` | Messages in the state LangGraph handed the node. `null` when the node's input has no `messages`. |
| `node_started` | `state_message_types_in` | The same messages counted by type, for example `{"human": 2, "ai": 1}`. |
| `model_response` | `state_messages_in` | The count from the `node_started` of the node that wrote the response. |

Three things to keep in mind when reading them:

- **Where the history comes from depends on the checkpointer.** With one (the
  default), the graph restores the thread and the service passes only the new
  question: `input_messages` is 1 and `thread_messages_restored` grows turn by
  turn. Without one (`CHECKPOINTER=none`) nothing is restored and no
  checkpoint is recorded. A service given a plain conversation store then
  loads the history into the input: `input_messages` is the whole transcript
  and `input_prior_messages` is the part before the question. The run summary
  adds the two into `prior_messages`, which is what the page uses to tell a
  continued turn from a new one.
- **State messages are not the prompt.** `state_messages_in` counts what the
  node received. The shipped `llm_call` puts the system prompt in front, so
  the model gets one more message; a node of your own may also trim or
  summarise. The inspector does not see the request a node builds.
- **Counts are exact, previews are bounded.** A preview holds the six most
  recent earlier messages, so a longer conversation does not make each run's
  file longer. Each message's text follows the capture policy: redacted and
  cut to 280 characters under `preview`, redacted and whole under `full`.
  Under `INSPECTOR_CAPTURE=none` the counts and message types are still
  recorded and every `preview` is `null`.

`thread_messages_restored` is read from the checkpoint LangGraph writes when it
receives the input. That checkpoint's values are the thread before the run's
own messages are added. A run that recorded no such checkpoint reports the
field as absent, never as 0: every run without a checkpointer, and a graph
resumed without new input (`Command(resume=...)`), which nothing shipped here
does. While a graph with a checkpointer has not recorded it yet, as when a
replay is stopped at event 0, the page says "not reported" instead of "new".

## Guarantees

- **Only recorded facts.** Every event comes from LangGraph's own
  `stream(stream_mode="debug")` (`task`, `task_result`, `checkpoint`) or from
  the messages a node wrote. No node is instrumented and nothing is inferred.
  The one derivation is the entry and exit edge (START→first node, last
  node→END), and it is drawn only when the recorded topology confirms that
  edge exists.
- **Not chain-of-thought.** You see decisions: routing, tool calls, policy
  refusals (`blocked_by`) and escalations, with the evidence they produced
  (and critic verdicts, in a graph that wires the `reflect` node). You do not
  see a model's private reasoning.
- **Never estimated.** Token usage is what the provider put on the message.
  Cost is not computed, because there is no pricing source.
- **Never fatal.** Every recording step is guarded: an unexpected input shape,
  an unparseable payload or a full disk is logged once and counted, and the
  count appears on the run's final event (`events_dropped`). Only the graph's
  own exceptions propagate.
- **Interrupted is not finished.** A run paused by `interrupt()` is recorded as
  `interrupted`, not `ok`.
- **Local and read-only.** The viewer binds `127.0.0.1`, refuses any request
  whose `Host` header is not a loopback name (a DNS-rebinding guard), has no
  write endpoints, and reads files. It can inspect runs from the CLI, the API or any
  other process, even while the agent is down.

## How it works

```
graph.stream(["debug", "values"])  ← RecordingGraphRunner (a GraphRunner)
        │ task / task_result / checkpoint
        ▼
ExecutionEvent v2 (domain/execution)  → redaction (capture policy)
        ▼
.inspector/runs/<run_id>.jsonl + .inspector/graphs/<graph_version>.json
        ▼
interface/inspector (FastAPI, read-only) → summarize() → static page (SSE)
```

The event contract (`domain/execution/events.py`) carries:

- run, thread, session and parent identities, kept separate;
- `agent_id`/`agent_version`;
- `graph_version` (a topology fingerprint) and `configuration_version` (a hash
  of non-secret settings);
- node, task and step; status and duration;
- model or tool identity and `error_category`;
- reported usage, redacted previews and evidence references (tool call ids,
  checkpoint ids);
- in `attributes`, what the run started from and what each node was handed. See
  [Reading a multi-turn conversation](#reading-a-multi-turn-conversation).
  These are attributes on existing event types, so the schema version did not
  change and a store written before them still loads (the page shows
  "not reported").

`trace_id`/`span_id` are reserved for the OpenTelemetry export (ADR-0012).

The contract is at **schema version 2**. Version 2 added four event types
(`skills_available`, `skill_activated`, `skill_deactivated`, `skill_denied`)
and the `skill`, `skill_version` and `skill_digest` fields, for agents built
with runtime skills. It is additive, so a store written at version 1 still
loads. A run that recorded a skill catalogue shows three extra cards: skills
offered, skills active as of the selected event, and denials. See
`docs/runtime-skills.md` → Observability, and `make skills-demo` for runs to
look at.

API, for scripts:

| Endpoint | |
|---|---|
| `GET /api/runs?agent_id=&thread_id=&session_id=&status=&limit=` | run summaries, newest first |
| `GET /api/runs/{run_id}[?upto=N]` | summary, events, topology; `upto` replays to event N |
| `GET /api/runs/{run_id}/stream` | server-sent events, ending after the terminal event |

## Limitations (PoC)

- Runs started from LangGraph Studio are not recorded (the Agent Server bypasses
  `AgentService`), and neither are graphs invoked directly rather than through
  `Agent`.
- Writes are synchronous file appends. A bounded queue is planned (B-16).
- Subgraphs are not requested yet (`subgraphs=True`, B-21).
- Transitions are exact for one node per superstep (the installed graph).
  Parallel branches are filtered against the topology, not reconstructed.
- `INSPECTOR_CAPTURE=full` stores whatever users typed (redacted for secret
  shapes only). Keep the store local; it is gitignored for that reason.
- Redaction is a denylist. It masks secret-named keys (in dicts *and* in
  serialised text such as `"api_key": "…"` or `password=…`) and common token
  shapes (OpenAI/Anthropic, Langfuse, AWS, GitHub, Google, Slack, JWT, PEM keys,
  URL credentials). It errs toward over-masking: `max_tokens=100` is masked in
  free text.
