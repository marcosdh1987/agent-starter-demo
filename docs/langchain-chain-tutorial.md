# LangChain Chain Tutorial

This guide accompanies the notebook `notebooks/LangChainChain_UsageTutorial.ipynb`.

It demonstrates how to use the repository's provider-agnostic factories directly in LangChain chains instead of going through the high-level `Agent` wrapper.

## What the notebook covers

The notebook uses the same import surface across providers:

- `AgentConfig`
- `build_llm`
- `build_embeddings`
- `embed_input`
- `PromptLoader`

It then repeats the same flow for each provider:

1. Instantiate the provider-specific config.
2. Ask a simple direct question with the chat model.
3. Build a prompt-driven chain with LCEL.
4. Build embeddings and run a tiny similarity ranking.

The notebook also includes one extra minimal smoke-test cell that mirrors a classic `MODEL_CORE -> factory -> llm.invoke()` workflow, but adapted to this repository's API:

- `MODEL_CORE`
- `config_from_model_core(...)`
- `build_llm(config)`
- one sanity-check invocation

## Prerequisites

Install the project and activate the virtual environment:

```bash
make install
source .venv/bin/activate
```

Open the notebook in VS Code or Jupyter and use the project kernel.

## Provider prerequisites

### OpenAI

Required environment variables:

```bash
OPENAI_API_KEY=...
MODEL_PROVIDER=openai
MODEL_CORE=gpt-4o-mini
```

Notes:

- `MODEL_CORE` is kept for backward compatibility and maps to `openai_model` inside `AgentConfig`.
- The notebook reads `MODEL_CORE` explicitly in the OpenAI section to make that compatibility visible.

## Minimal example

If you want the shortest path in this template, use the minimal cell in the notebook.

It follows this structure:

```python
MODEL_CORE = "llama3.1"

minimal_config = config_from_model_core(MODEL_CORE, temperature=0.0)
ready, reason = check_provider_ready(minimal_config)

if ready:
	llm = build_llm(minimal_config)
	test_resp = llm.invoke("Respond with exactly: OK")
```

That is the closest equivalent here to a dedicated `ModelFactory` example, except this repository exposes the pair `AgentConfig + build_llm()` as the public instantiation path.

### Ollama

Typical environment variables:

```bash
MODEL_PROVIDER=ollama
MODEL_NAME=llama3.1
OLLAMA_BASE_URL=http://localhost:11434
```

Notes:

- The notebook checks `OLLAMA_BASE_URL` before running the Ollama demo.
- If the server is unavailable, the section prints a skip message instead of failing the whole notebook.

### LM Studio

Typical environment variables:

```bash
MODEL_PROVIDER=lmstudio
MODEL_NAME=qwen/qwen3.6-35b-a3b
LMSTUDIO_BASE_URL=http://localhost:1234/v1
```

Notes:

- LM Studio serves an OpenAI-compatible API, so `build_llm` returns a `ChatOpenAI`
  pointed at `LMSTUDIO_BASE_URL`. No extra dependency is involved.
- `MODEL_NAME` is **required**: the served ids belong to whoever runs the server.
  `make lmstudio-doctor` lists them, and an unset name fails when the config is parsed.
- The notebook probes `LMSTUDIO_BASE_URL/models` before running the demo, and skips
  the section when nothing answers.

### AWS Bedrock

Typical environment variables:

```bash
MODEL_PROVIDER=bedrock
MODEL_NAME=claude-3-5-sonnet
AWS_REGION=us-east-1
```

Notes:

- The notebook checks for AWS credentials before running the Bedrock demo.
- Credentials can come from environment variables, shared config files, or an attached IAM role.

## Execution model

The notebook is intentionally guarded.

Each provider section checks whether the required credential or service is available before invoking remote resources. This keeps the notebook executable even when only one provider is configured locally.

## Why this matters

The notebook shows the portability of the model layer in this template:

- same imports
- same chain composition
- same embeddings API
- different provider config only

That makes it easier to switch between hosted APIs, local inference, and cloud-managed platforms without rewriting application-level chain code.
