# ADR-0006: Add LM Studio as a runtime provider without shipping a default model

- **Status:** Accepted
- **Date:** 2026-09-07
- **Deciders:** Marcos Soto
- **Related:** [ADR-0002](0002-anthropic-native-dual-track.md), [ADR-0004](0004-tool-contract-enforced-end-to-end.md), `docs/local-model-mac-setup.md`, `docs/local-model-runtime-config.md`

## Context

LM Studio already existed in this repository on one axis only: the **coding agent**
(OpenCode and the LiteLLM gateway read `LMSTUDIO_BASE_URL`, and `opencode.json`
declares an `lmstudio` provider). On the **application runtime** axis it did not
exist — `MODEL_PROVIDER=lmstudio` failed validation — even though the common
workflow is to run LM Studio on a LAN machine and point the agent at it.

LM Studio serves an OpenAI-compatible API, which invites the assumption that it is
simply "OpenAI with a different `base_url`". Measured against a live server
(`qwen/qwen3.6-35b-a3b`) with the installed `langchain-openai`, three of those
assumptions are false:

1. **A placeholder model id does not work.** `local-model` returns
   `No models loaded`. The served ids are whatever the operator downloaded
   (`qwen/qwen3.6-35b-a3b`, `openai/gpt-oss-20b`), so no id this template ships
   would resolve on any machine but the one it was written on.
2. **`tool_choice` support is partial.** The bare strings `auto` / `required` /
   `none` work. The named-function object — what `ToolChoice.forced(name)`
   serializes to, and what OpenAI accepts — returns HTTP 400
   `Invalid tool_choice type: 'object'. Supported string values: none, auto, required`.
3. **Two kwargs are load-bearing, not cosmetic.** An empty `api_key` makes the
   OpenAI client raise `OpenAIError` at *construction*, and
   `check_embedding_ctx_length=True` (the default) makes it post token ids, which
   LM Studio rejects with `'input' field must be a string or an array of strings`.

## Decision

We will add `lmstudio` to both `SUPPORTED_CHAT_PROVIDERS` and
`SUPPORTED_EMBEDDING_PROVIDERS`, backed by `langchain-openai`'s `ChatOpenAI` and
`OpenAIEmbeddings` with an explicit `base_url`. **No new dependency is added** —
adding a package for a server that speaks a protocol we already implement would
buy nothing.

Three decisions follow from the measurements:

- **We will ship no default model for `lmstudio`.** It is deliberately absent from
  `DEFAULT_CHAT_MODELS` and `DEFAULT_EMBEDDING_MODELS`, and the absence raises a
  named error at config-parse time pointing at `make lmstudio-doctor`. A latent
  `KeyError` or a placeholder that reports "No models loaded" would both blame the
  server for an incomplete config.
- **We will refuse `ToolChoiceMode.REQUIRED` for `lmstudio`, and support the other
  three modes.** The refusal lives in a second frozenset,
  `_NAMED_TOOL_CHOICE_UNSUPPORTED`, beside the existing `_TOOL_CHOICE_UNSUPPORTED`,
  because the constraint belongs to OpenAI-compatible *local servers* generally —
  vLLM and llama.cpp will want the same row. `domain/tools/choice.py` stays a pure
  serializer with no provider knowledge.
- **We will not add a `method=` argument to `structured.py`.** The installed
  adapter already defaults to `json_schema`, the one method LM Studio supports;
  `function_calling` and `json_mode` both return 400. A test pins that default so
  an upstream change fails in CI rather than at a user's first extraction.

## Consequences

- A sixth provider works with no new dependency, and `LMSTUDIO_BASE_URL` now drives
  two consumers: the doctors and the agent runtime.
- `AgentConfig` gains a `model_validator` that resolves both active models at parse
  time. It is a no-op for the five existing providers, but any code constructing an
  `lmstudio` config must now supply a model name.
- `lmstudio` appears in no model registry, so `/v1/models` learned to append the
  resolved active models. This also fixes the pre-existing case of
  `MODEL_NAME=<unregistered openai id>` showing an empty `active` catalog.
- `build_embeddings` now falls back to the configured provider for **unregistered**
  ids only, which is what makes `POST /v1/embeddings` reachable for a locally served
  model. A registered alias still wins, so `nomic-embed-text` keeps routing to Ollama.
- The repository gains its first live test file, `tests/test_lmstudio_live.py`,
  skipped unless `LMSTUDIO_LIVE_TESTS` is set. The offline suite pins the kwargs we
  send; only a live run proves the server honours them.
- Accepted risk: the `tool_choice` and `response_format` limits are properties of
  the LM Studio build measured on 2026-09-07. If a later version accepts the named
  object, the refusal becomes over-strict — a loud, easily removed row rather than
  a silent wrong answer.

## Alternatives considered

- **Fold `lmstudio` into the existing `openai` arm with a configurable `base_url`** —
  rejected. The two are not interchangeable downstream: one accepts a named
  `tool_choice` and the other 400s on it, and their model ids come from different
  places. A shared arm would have to branch on provider anyway, further from the
  code that reads it.
- **Ship `local-model` as the default id** — rejected. It is not accepted by the
  server, and its error message describes an outage rather than a missing setting.
- **Discover the loaded model by querying `/v1/models` at build time** — rejected.
  It puts a network call in a path that is pure today and makes the resolved
  configuration depend on whichever model happened to be loaded.
- **Add `lmstudio` to `_TOOL_CHOICE_UNSUPPORTED` outright** — rejected. `ANY` is the
  mode that guarantees parseable output and it demonstrably works; refusing it would
  discard a working guarantee.
- **Silently downgrade `REQUIRED` to `ANY`** — rejected, and it is the failure ADR-0004
  exists to prevent: `ANY` guarantees *a* tool call, not *that* tool.
