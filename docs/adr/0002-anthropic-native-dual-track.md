# ADR-0002: Add a native Anthropic provider alongside Bedrock

- **Status:** Accepted
- **Date:** 2026-07-30
- **Deciders:** Marcos Soto
- **Related:** `docs/superpowers/specs/2026-07-30-certification-alignment-design.md`,
  `docs/certification-map.md`, `.github/domain-boundaries.md`

## Context

This template is the study laboratory for the Claude Certified Architect —
Foundations certification. The exam names Anthropic primitives directly:
`stop_reason`, `tool_choice: "any"`, MCP `isError`, Message Batches `custom_id`.
LangChain abstracts each of these and renames it, so a learner who only ever sees
the abstraction cannot recognize the vocabulary the exam uses.

Until now Claude was reachable only through Bedrock (`langchain-aws`), which adds an
AWS credential requirement and an `anthropic.`-prefixed model-id scheme on top of
every Claude interaction. There was no way to run a plain Claude call, and no way to
show a native primitive beside its LangChain equivalent.

Two constraints shaped the decision:

1. **Dependency resolution.** `langchain-anthropic` 1.5.3 requires
   `langchain-core>=1.5.2`; the lock pinned `langchain-core` at 1.4.0. Version 1.4.8
   requires only `langchain-core>=1.4.7` — a patch-level move rather than a minor
   one.
2. **The current Claude generation removed the sampling parameters.** Sending
   `temperature`, `top_p`, or `top_k` to `claude-opus-5` or `claude-sonnet-5`
   returns HTTP 400. `build_llm` passed `temperature` to every provider
   unconditionally, so a naive Anthropic branch would have failed on the two models
   most worth demonstrating.

## Decision

We will add `langchain-anthropic>=1.4.8,<1.5` and `anthropic>=0.96.0,<1.0.0` as
runtime dependencies and support `anthropic` as a first-class chat provider,
alongside — not instead of — the existing Bedrock path.

Three supporting changes follow from it:

- **`ModelSpec` gains `supports_sampling_params`.** The model catalog, not the
  factory, records which models reject sampling parameters. `build_llm` consults the
  flag and omits `temperature` when it is `False`. Unregistered Anthropic ids
  default to `False`, because omitting `temperature` never fails while sending it
  can.
- **The provider sets split.** `SUPPORTED_CHAT_PROVIDERS` gains `anthropic`;
  `SUPPORTED_EMBEDDING_PROVIDERS` does not, because Anthropic ships no embeddings
  API. A single shared set would let `EMBEDDING_PROVIDER=anthropic` pass validation
  and then raise `KeyError` at first use.
- **Optional tuning is omitted, not defaulted.** `max_tokens` and `max_retries` are
  passed only when set, so a default-configured call is byte-identical to the
  pre-change one. The one exception is Anthropic, where `ChatAnthropic` defaults
  `max_tokens` to 1024 and truncates most agent answers mid-sentence; that branch
  applies a floor of 8192.

## Consequences

Easier: teaching artifacts can show the Anthropic-native primitive and its
LangChain/LangGraph equivalent side by side, and a learner can run Claude with only
`ANTHROPIC_API_KEY` set. The catalog now carries provider-drift knowledge that was
previously implicit, which is the right home for it — it is a domain fact about the
model, not a detail of the factory.

Harder: the pin at `<1.5` is a debt. Moving to 1.5.x requires `langchain-core>=1.5.2`
and should be its own commit, verified against `make check` before any other change
rides along. The `supports_sampling_params` flag also has to be maintained as models
ship and deprecate; the catalog docstring points at `client.models.list()` for live
discovery.

Accepted risk: the lock resolved `langchain-core` from 1.4.0 to 1.5.3 anyway (uv
takes the newest compatible release, and nothing pins an upper bound below 2.0.0).
The gate was run before any code was written so the bump is attributable on its own.
Five packages changed in total, not the nine a 1.5.x pin would have moved.

## Alternatives considered

- **LangChain-only teaching, no native SDK.** Rejected: leaves the learner unable to
  recognize `stop_reason` or `tool_choice` by name, which is what the exam asks
  about.
- **A separate native-SDK appendix, parallel to the LangChain notebooks.** Rejected:
  duplicates effort and hides the mapping between the two, which is the thing
  actually worth learning.
- **`langchain-anthropic>=1.5.3` unpinned.** Rejected for the initial commit: a
  nine-package lock diff mid-project makes any regression hard to attribute. Worth
  revisiting as a standalone bump.
- **Branching on the model id inside `build_llm` to decide about `temperature`.**
  Rejected: puts a fact about the model in the factory. The catalog already exists to
  hold exactly this kind of provider metadata, and a flag there is testable without
  constructing a client.
