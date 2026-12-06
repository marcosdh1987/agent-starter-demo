# ADR-0015: Give a run without a thread a private one; let the store say who persists

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Marcos Soto
- **Related:** backlog B-01, B-02, B-05, B-06 (`docs/architecture/backlog.md`),
  ADR-0005, `docs/api-patterns.md`, `tests/test_conversation_isolation.py`

## Context

A compiled graph with a checkpointer requires a `thread_id` on every call. A
caller that passes none wants a stateless run. `AgentService` satisfied the
requirement by using the agent's session id, which is one value per process.

Two defects followed, both reproduced against the compiled graph:

- **B-01.** Every thread-less run wrote to the same thread. The checkpointer
  merged each question into one transcript, so the second caller's model was
  shown the first caller's question. `/chat`, `/v1/chat/completions` and
  `/twilio/sms` all call without a thread. The transcript also grew without
  bound.
- **B-02.** On a named thread the checkpointer stored the turn during the run,
  and then the service appended the question and answer again. Every turn was
  stored twice.

Neither showed in the service's own tests, which use a fake graph and a fake
store: both defects exist only when the graph itself checkpoints.

The fix also had to hold for the next change, B-06, which moves runs off the
event loop and so makes them concurrent.

## Decision

1. **A run without a `thread_id` gets a thread minted for that run**
   (`run-<uuid>`), and the service discards it when the run ends, including
   when it raises and when a stream is abandoned. Stateless runs are isolated
   from each other and leave nothing in the checkpointer.
2. **The conversation store says whether the graph persists its own runs.**
   `LangGraphConversationStore.persists_runs` is true when the graph has a
   checkpointer. The service then neither prepends the history to the input
   nor appends the exchange afterwards; the checkpointer does both. A store
   that does not say so keeps the previous behaviour, where the service loads
   and appends.
3. **Both additions are optional members, read with `getattr`.**
   `persists_runs` and `discard(thread_id)` are documented on the
   `ConversationStore` port and not declared in the protocol, so a store a
   derived project wrote against the four existing methods still satisfies it.
4. **Trace grouping is unchanged.** The tracer still receives the session id;
   only the checkpoint thread is private.

## Consequences

- `/chat` and the other thread-less endpoints are stateless in fact, which is
  what `docs/api-patterns.md` already said.
- Concurrent thread-less runs cannot interfere, which is what made B-06 safe
  to fix by moving runs to the worker pool.
- Concurrent runs on one named thread would still interfere: a checkpointer
  does not lock a thread, and the later writer drops the other's turn. So
  `AgentService.run` holds a per-thread lock for the length of a run. It is
  in-process only; several server processes over one store are not serialised.
- A run costs one `delete_thread` call on the checkpointer. With the in-memory
  saver that is a dictionary operation; with SQLite it is one small
  transaction per thread-less request.
- The inspector records a thread-less run under its private thread id, where
  it used to show the session id. The id is unique per run and resolves to no
  stored conversation.
- A derived project with its own store over a checkpointed graph keeps the
  duplication until its store sets `persists_runs = True`. Nothing else it
  wrote changes behaviour.
- A named thread still grows without limit. Retention is backlog B-18.

## Alternatives considered

- **Compile a second graph without a checkpointer for stateless runs.** It
  doubles graph construction, and it does not work for a caller-supplied
  graph, which `AgentService` accepts through the `GraphRunner` port.
- **Detect persistence by re-reading the thread after the run.** No store
  would need to declare anything, but every threaded run would pay a second
  state read, and the redundant history prepend would remain.
- **Add `persists_runs` and `discard` to the protocol.** A runtime-checkable
  protocol would then reject every existing store in a derived project for
  lacking members it had no reason to have.
- **Keep the session thread and clear it before each run.** It is correct for
  one caller at a time and wrong as soon as two runs overlap.
