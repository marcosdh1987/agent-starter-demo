# Build an agent with your own tools

From a fresh clone to an agent that answers with a tool you wrote, in six
steps. The walkthrough was run as written on the tool-loop graph this
repository ships: the files below added to it, its quality gate green, and the
agent answering from the CLI, from Python and over HTTP against a local model.

The example is deliberately small: two tools over a folder of Markdown notes.
The shape is the same one a real integration uses (a typed tool module, settings in `config.py`, one line to
register it), so swap "a folder of notes" for your API, database or browser
session and the steps do not change.

If you want to connect tools that already exist somewhere else, you may not
need this page at all: an MCP server is three settings (see
[Tools that already exist](#tools-that-already-exist)).

## 1. Set up the project

```bash
git clone <this-repository-url> agent-starter-demo && cd agent-starter-demo
make install
make check
```

`make check` is the read-only quality gate; run it first so you start from
green. The package is `agent_starter_demo`; the paths below use that name.

## 2. Configure a model

```bash
cp .env.example .env
```

Set a provider and its key in `.env`, for example:

```bash
MODEL_PROVIDER=anthropic
ANTHROPIC_API_KEY=...
```

or a local model, with no key at all:

```bash
MODEL_PROVIDER=lmstudio          # or ollama
MODEL_NAME=<a model your server lists>
```

Check it before going further: `make run-question`.

## 3. Write the tool

Tools reach outside the process, so they live in infrastructure. Create
`src/agent_starter_demo/infrastructure/tools/notes.py`:

```python
"""Tools over a directory of plain-text notes."""

from __future__ import annotations

from pathlib import Path

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent_starter_demo.domain.tools.catalog import ToolDescriptor
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope

SEARCH_NOTES = ToolDescriptor(
    name="search_notes",
    summary="Find notes whose text contains a word or phrase.",
    when_to_use="the user asks what the notes say about a topic",
    boundaries="reading a whole note (use read_note), or anything outside the notes",
    input_format='Key terms, e.g. "budget".',
)
READ_NOTE = ToolDescriptor(
    name="read_note",
    summary="Read one note in full by its file name.",
    when_to_use="search_notes returned the note you need",
    boundaries="searching (use search_notes first); never guess a file name",
    input_format='A file name returned by search_notes, e.g. "budget.md".',
)


class _SearchArgs(BaseModel):
    query: str = Field(description="Word or phrase to look for.")


class _ReadArgs(BaseModel):
    name: str = Field(description="File name of the note, as search_notes returned it.")


def build_notes_tools(notes_dir: str) -> list[StructuredTool]:
    """Build the two notes tools over ``notes_dir``."""
    root = Path(notes_dir).expanduser()

    def search_notes(query: str) -> str:
        if not root.is_dir():
            return ToolResultEnvelope.failed(
                f"The notes directory {str(root)!r} does not exist.",
                category=ErrorCategory.BUSINESS,
                attempted=f"search_notes({query!r})",
            ).model_dump_json()
        terms = query.lower().split()
        matches = sorted(
            path.name
            for path in root.glob("*.md")
            if any(term in path.read_text(encoding="utf-8").lower() for term in terms)
        )
        if not matches:
            return ToolResultEnvelope.empty(
                f"No note mentions {query!r}.", attempted=f"search_notes({query!r})"
            ).model_dump_json()
        return ToolResultEnvelope.ok(
            f"{len(matches)} note(s) mention {query!r}.", {"notes": matches}
        ).model_dump_json()

    def read_note(name: str) -> str:
        path = root / Path(name).name  # a file name only: no walking out of root
        if not path.is_file():
            return ToolResultEnvelope.empty(
                f"There is no note called {name!r}.", attempted=f"read_note({name!r})"
            ).model_dump_json()
        return ToolResultEnvelope.ok(
            f"Read {path.name}.",
            {"name": path.name, "text": path.read_text(encoding="utf-8")},
        ).model_dump_json()

    return [
        StructuredTool.from_function(
            func=search_notes,
            name=SEARCH_NOTES.name,
            description=SEARCH_NOTES.render(),
            args_schema=_SearchArgs,
        ),
        StructuredTool.from_function(
            func=read_note,
            name=READ_NOTE.name,
            description=READ_NOTE.render(),
            args_schema=_ReadArgs,
        ),
    ]
```

Four things in that file are the template's conventions, and they are what
make a tool behave well with a model:

| Convention | Why |
|---|---|
| A `ToolDescriptor` with `when_to_use` and `boundaries` | The description is the only thing the model reads when choosing. Saying what a tool is *not* for is what separates it from its neighbour |
| A pydantic `args_schema` | The model gets typed, described arguments; a wrong call is rejected before your code runs |
| Every return is a `ToolResultEnvelope` | "Nothing matched" (`empty`) and "it broke" (`failed`, with a category) are different answers, and the model retries only what is retryable |
| A factory, `build_notes_tools(...)`, taking plain values | The tool is testable without the agent, and it does not import configuration |

A tool that raises is still handled: the tool node turns the exception into
an envelope. Classifying the failure yourself is better than letting the
safety net guess.

## 4. Give it a setting and register it

Add the setting to `AgentConfig` in `src/agent_starter_demo/config.py`:

```python
    notes_dir: str = Field(
        default="notes",
        validation_alias="NOTES_DIR",
        description="Directory of Markdown notes the agent may search and read",
    )
```

Then list the tool in the one place the agent's own tools are listed,
`build_local_tools` in `src/agent_starter_demo/infrastructure/tools/providers.py`:

```python
from agent_starter_demo.infrastructure.tools.notes import build_notes_tools


def build_local_tools(config: AgentConfig | None = None) -> ToolList:
    if config is None:
        return []
    return build_notes_tools(config.notes_dir)
```

That is the whole registration. The CLI, the API, the Studio server and a
bare `Agent()` all bind what this function returns, so there is no second
place to keep in sync. Remove the Wikipedia tool here if your agent should not
have it; keep it by returning both.

Finally, tell the model what its job is, in
`src/agent_starter_demo/domain/prompts/defaults.py`. Replace the Wikipedia instruction
in `SYSTEM_PROMPT` with one about your tools:

```text
6. Answer questions about the notes only from the notes: search first, then read
   the note. If nothing matches, say so. Cite the file name you read.
```

## 5. Test it

Create `tests/test_notes_tools.py`. No model and no network are needed to test
a tool:

```python
"""The notes tools, with no model and no network."""

import json

from agent_starter_demo.config import AgentConfig
from agent_starter_demo.infrastructure.tools.notes import build_notes_tools
from agent_starter_demo.infrastructure.tools.providers import build_local_tools


def _tools(tmp_path):
    (tmp_path / "budget.md").write_text("The Q3 budget is owned by Ana.")
    search, read = build_notes_tools(str(tmp_path))
    return search, read


def test_search_finds_the_note_that_mentions_the_term(tmp_path):
    search, _ = _tools(tmp_path)

    result = json.loads(search.invoke({"query": "budget"}))

    assert result["status"] == "ok"
    assert result["data"]["notes"] == ["budget.md"]


def test_a_search_that_matches_nothing_is_empty_not_an_error(tmp_path):
    search, _ = _tools(tmp_path)

    assert json.loads(search.invoke({"query": "submarine"}))["status"] == "empty"


def test_a_missing_directory_is_a_categorised_failure(tmp_path):
    search, _ = build_notes_tools(str(tmp_path / "nowhere"))

    result = json.loads(search.invoke({"query": "x"}))

    assert result["error_category"] == "business"
    assert result["is_retryable"] is False


def test_read_cannot_leave_the_notes_directory(tmp_path):
    _, read = _tools(tmp_path)

    assert json.loads(read.invoke({"name": "../secret.md"}))["status"] == "empty"


def test_the_agent_binds_the_notes_tools(tmp_path):
    config = AgentConfig(_env_file=None, notes_dir=str(tmp_path))

    assert [tool.name for tool in build_local_tools(config)] == [
        "search_notes",
        "read_note",
    ]
```

```bash
make format && make check
```

`make check` also runs the architecture test, which fails if the tool was put
in the wrong layer, and the rest of the template's suite, which does not
assume which tools your agent has.

## 6. Run it

```bash
mkdir -p notes
echo "The office move is planned for March. Luis coordinates it." > notes/relocation.md

langchain-agent --question "Who coordinates the office move?"
make run-interactive          # a conversation, with memory across turns
make run-api                  # http://localhost:8008/docs
```

```bash
curl -s -X POST localhost:8008/chat -H 'Content-Type: application/json' \
  -d '{"question": "Is there a note about submarines?"}'
# {"answer":"No, there are no notes about submarines.","escalated":false,"stop_reason":null}
```

From Python it is the same agent:

```python
from agent_starter_demo import Agent

answer = Agent().run("Who coordinates the office move?")
print(answer, answer.escalated)
```

To see what the model did, step by step and offline, set
`INSPECTOR_ENABLED=true`, run a question, and `make inspector`.

## Growing from here

Each of these is optional and independent. `docs/usage-levels.md` says which
level each belongs to.

| When you need | Do this | Read |
|---|---|---|
| A rule the model cannot talk its way past ("never write without approval", "only these pages") | Put the decision in `domain/` as a pure function and enforce it in the tool or with `Agent(policy=...)` | `docs/domain-patterns.md` → Pattern 3 |
| Logic between the tool and the outside world (validation, a preview-then-confirm step) | Add a use case under `application/<area>/` and have the tool call it; define a port in `application/ports.py` for what it talks to | `docs/building-your-agent.md` → The ports |
| Another program to call one operation directly, without a sentence | Register a capability in `build_capability_registry` in `agent.py` | `docs/agent-network.md` |
| Conversations that survive a restart | `CHECKPOINTER=sqlite`, `CHECKPOINTER_PATH=...`, `uv sync --extra sqlite` | `docs/usage-levels.md` |
| A different toolset per request or per entry point (read-only API, read-write CLI) | Build the list yourself and pass it: `Agent(config=config, tools=[...])`. Explicit tools always win over `build_local_tools` | `interface/cli/main.py` |
| Several jobs in one agent, each with its own tools and instructions | Runtime skills (included; compose them as `examples/skills_agent.py` does) | `docs/runtime-skills.md` |
| A tool that reads a website through a real browser (JavaScript-rendered, behind a sign-in) | Browser automation (`make browser-install`), then add `*shared_browser_toolkit().tools` to `build_local_tools` | `docs/browser-automation.md` |
| Your agent's name on the network | `AGENT_NAME`, `AGENT_SLUG`, `AGENT_DESCRIPTION` in `.env` | `docs/agent-network.md` |

## Tools that already exist

**An MCP server.** No code:

```bash
MCP_TOOLS_ENABLED=true
MCP_SERVER_CONFIG_JSON='{"records":{"command":"python","args":["server.py"],"transport":"stdio"}}'
MCP_TOOL_ALLOWLIST=lookup_record,search_records   # keep the list short
```

Every entry point loads them at startup and adds them to your own tools. A
server that cannot be reached is skipped with a logged error, or stops startup
if `MCP_FAIL_FAST=true`.

**Another agent built on this template.** Also no code:

```bash
PEER_AGENTS_JSON='{"notes-agent":"http://notes-agent:8008"}'
```

Each capability the peer declares becomes a tool named `<peer>__<capability>`.

## If something does not work

| Symptom | Cause |
|---|---|
| The model answers without calling your tool | The description does not say when to use it, or the system prompt still talks about Wikipedia |
| `make check` fails in `test_architecture_boundaries` | The tool imports from `interface/`, or a `domain/` module imports a framework |
| The tool works in the CLI and is missing in the API | The tools were built in one entry point instead of in `build_local_tools` |
| `ValidationError` on a tool call | The model sent arguments that do not match `args_schema`; make the field descriptions more specific |
| The answer is cut off | `answer.escalated` is true: read `answer.stop_reason` and raise `MAX_TOKENS` or `MAX_TOOL_CALLS` |
