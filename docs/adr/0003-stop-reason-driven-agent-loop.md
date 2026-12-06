# ADR-0003: Drive the agent loop with stop_reason, not an iteration cap

- **Status:** Accepted
- **Date:** 2026-07-30
- **Deciders:** Marcos Soto
- **Related:** `docs/adr/0002-anthropic-native-dual-track.md`,
  `docs/certification-map.md`, `docs/domain-patterns.md`

## Context

The agent loop terminated on two conditions: a critic answering `DONE`, or
`iteration >= max_iterations`. The second one is the problem.

An iteration counter cannot distinguish "the model finished" from "the model was
cut off mid-task". A run that hits the cap returns whatever it had, and the
caller receives it as an answer — there is no signal that the work was
truncated. The Claude Certified Architect study guide names this directly:
*"arbitrary iteration limits as the primary stopping mechanism"* is listed among
the anti-patterns for Domain 1.

Every provider already reports why it stopped. They spell it differently —
Anthropic `stop_reason`, OpenAI `finish_reason`, and LangChain surfaces whichever
it received under `response_metadata` — but the signal is there and it is more
informative than a counter.

Two cases in particular were being mishandled. A response truncated at
`max_tokens` has no tool calls, so the old routing sent it to the reflection
node, which asked a critic to judge half a sentence. A refusal was treated as a
poor answer to improve, which it is not.

## Decision

We will route the graph on a normalised stop reason.

- `domain/orchestration/loop.py` defines `StopReason` in Anthropic's vocabulary
  and `normalize_stop_reason`, which maps every provider's spelling onto it. An
  unknown or missing value normalises to `END_TURN`: a loop that cannot classify
  why it stopped should stop, not spin.
- `next_action` is total over `StopReason`, so a new member cannot silently fall
  through to a default.
- `MAX_TOKENS` and `REFUSAL` route to a new terminal `escalate` node rather than
  to `reflect`. Neither is an answer, and the state records `escalated: True` so
  a caller cannot present one as complete.
- `max_iterations` survives as a **circuit breaker**, and `SafetyValve` names
  that role explicitly. Tripping it means something went wrong, never that the
  work is finished.
- Tool calls remain the fallback signal when a provider reports nothing usable,
  so the graph keeps working against providers that omit the field.

`domain/reflection.parse_verdict` stays callable and unchanged. It is the
free-text-parsing anti-pattern the D4 material contrasts against structured
output, and removing it would remove the exhibit. `pyproject.toml` turns
`DeprecationWarning` into an error inside this package, so it is deprecated in
prose only.

## Consequences

Easier: a caller can now tell a finished run from a truncated one. Routing is a
pure function of a normalised enum, so every branch is testable without a model —
`tests/test_loop_policy.py` covers all six stop reasons and every provider alias.

Harder: `AgentState` gains `stop_reason` and `escalated`, and `TypedDict`
supplies no defaults. Every reader uses `state.get(...)` and routing tolerates
their absence, so an older caller keeps working, but the asymmetry is a trap for
anyone who adds a third key and reads it directly.

The `_build_nodes` factory now returns six values instead of five. That is a
breaking change for anything unpacking it positionally; `tests/test_graph.py`
was updated in the same commit.

## Alternatives considered

- **Keep the iteration cap as the primary condition.** Rejected: it is the
  anti-pattern the change exists to remove, and it silently mislabels truncated
  work as complete.
- **Route truncation and refusal to `reflect` anyway.** Rejected: asking a critic
  to improve half a sentence wastes a turn, and a refusal is not a quality
  problem a rewrite can fix.
- **Read `stop_reason` directly in the routing function.** Rejected: the mapping
  from four provider vocabularies onto one is exactly the kind of decision that
  belongs in `domain/`, where it can be tested exhaustively against a table.
- **Drop `max_iterations` entirely.** Rejected: a runaway loop still needs a
  bound. The fix is to be honest about what the bound is for, not to remove it.
