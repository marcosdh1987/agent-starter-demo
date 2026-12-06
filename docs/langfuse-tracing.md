# Langfuse Tracing (End-to-End)

This project supports full Langfuse tracing for LangChain/LangGraph runs.

## 1) Configure environment

Add these variables to your `.env`:

```env
OPENAI_API_KEY=sk-...
LANFUSE_ENABLED=true
LANGFUSE_PROMPT_ENABLE=true
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com
```

Tracing is enabled only when the feature flag is true and both keys are present.

## 2) Run the agent

Use any normal execution path:

```bash
make run-interactive
```

or a single-command smoke test:

```bash
make trace-smoke
```

You can override the question:

```bash
make trace-smoke TRACE_SMOKE_QUESTION="Summarize the water cycle"
```

or

```bash
make run-api
```

Then send one or more questions.

## 3) What you should see in Langfuse

- One trace per agent run.
- Tags: `langchain-agent`, `langgraph`.
- Metadata:
  - `agent_name`
  - `session_id`
  - `question_preview`

The trace includes model/tool execution from the LangChain/LangGraph run.

## 4) Prompt management + tracing together

Prompt loading from Langfuse remains active (prompt names `agent-system` and
`agent-reflection`) and now runs are also traced. Both prompts are fetched when
the graph is built, but only `agent-system` is used: `agent-reflection` belongs
to the `reflect` node, which the installed tool-loop graph does not wire.

## Troubleshooting

- If traces are not visible, verify the three Langfuse env vars and host.
- If credentials are invalid/unreachable, the app continues without tracing.
- Check application logs for Langfuse initialization warnings.
