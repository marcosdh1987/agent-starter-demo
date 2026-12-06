"""Record a few real graph runs for the local Agent Inspector.

Everything here is the production path except one thing: the chat model is
**scripted**, so the demonstration needs no API key and gives the same result
every time. The compiled graph, its routing, the tool node, the safety valve,
the checkpointer, ``AgentService`` and the recorder are the real ones — the
inspector shows events LangGraph actually emitted while executing them.

The scripted model reports no token usage, and the inspector says "not
reported" rather than inventing a number. Run ``--live`` to use the provider
configured in ``.env`` through ``Agent`` itself, usage and all.

Run it::

    make inspector-demo   # record three runs
    make inspector        # open http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from agent_starter_demo.application.agent_service import AgentService
from agent_starter_demo.config import AgentConfig
from agent_starter_demo.domain.execution.redaction import CaptureMode
from agent_starter_demo.domain.prompts.defaults import REFLECTION_SYSTEM_PROMPT
from agent_starter_demo.domain.reflection import FEEDBACK_TEMPLATE
from agent_starter_demo.domain.tools.errors import ErrorCategory, ToolResultEnvelope
from agent_starter_demo.infrastructure.graph.builder import build_graph
from agent_starter_demo.infrastructure.inspector import (
    JsonlRunStore,
    RecordingGraphRunner,
    configuration_fingerprint,
)
from agent_starter_demo.infrastructure.observability import NullTracer

# Where the installed graph shape may bind `build_llm` (see tests/test_graph.py).
_LLM_BINDINGS = (
    "agent_starter_demo.infrastructure.graph.nodes.build_llm",
    "agent_starter_demo.infrastructure.graph.builder.build_llm",
)

_CITIES = {"paris": {"country": "France", "population_millions": 2.1}}


_FEEDBACK_PREFIX = FEEDBACK_TEMPLATE.split("{", 1)[0]


def _is_feedback(message: BaseMessage) -> bool:
    return str(message.content).startswith(_FEEDBACK_PREFIX)


def _answer(text: str, *, finish: str = "stop") -> AIMessage:
    return AIMessage(
        text, response_metadata={"finish_reason": finish, "model_name": "scripted"}
    )


@tool
def lookup_city(city: str) -> str:
    """Look up facts about a city by name. Input: a city name, e.g. "Paris"."""
    facts = _CITIES.get(city.strip().lower())
    if city.strip().lower() == "atlantis":
        envelope = ToolResultEnvelope.failed(
            "The city registry timed out.",
            category=ErrorCategory.TRANSIENT,
            attempted=f"lookup_city({city!r})",
        )
    elif facts is None:
        envelope = ToolResultEnvelope.empty(
            f"No city named {city!r}.", attempted=f"lookup_city({city!r})"
        )
    else:
        envelope = ToolResultEnvelope.ok(f"Found {city}.", data=facts)
    return envelope.model_dump_json()


class ScriptedChatModel(BaseChatModel):
    """A chat model that decides from the transcript, deterministically.

    It reacts to what the graph sends it rather than replaying a fixed list, so
    it stays in step with whichever graph shape is installed: a tool call when
    the question names a city and no tool has answered, an answer once one has,
    and a verdict when the reflection prompt asks for one.
    """

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,  # noqa: ARG002 - BaseChatModel's signature
        run_manager: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._decide(messages))])

    @staticmethod
    def _current_turn(messages: list[BaseMessage]) -> list[BaseMessage]:
        """Messages since the user's latest question.

        A checkpointed thread carries earlier turns; deciding from the whole
        transcript would answer the previous question again. Reflection
        feedback arrives as a human message too, so it is recognised by the
        template the graph builds it from and does not start a new turn.
        """
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, HumanMessage) and not _is_feedback(message):
                return messages[index:]
        return messages[1:]

    def _decide(self, messages: list[BaseMessage]) -> AIMessage:
        system = messages[0].content if isinstance(messages[0], SystemMessage) else ""
        turn = self._current_turn(messages)
        transcript = " ".join(str(m.content) for m in turn).lower()
        last = messages[-1]
        if system == REFLECTION_SYSTEM_PROMPT:
            # Ask for one revision, then accept: shows a reflection loop.
            if "population" in transcript and "source" not in transcript:
                return AIMessage(
                    "CONTINUE: say where the population figure comes from."
                )
            return AIMessage("DONE")
        if "essay" in transcript:
            # A provider truncating at its token limit: the graph must escalate.
            return _answer("The history of Paris begins with", finish="length")
        if isinstance(last, ToolMessage):
            result = json.loads(str(last.content))
            if result.get("status") == "error":
                return _answer(
                    "The city registry is unavailable right now; please retry."
                )
            data = result.get("data", {})
            return _answer(
                f"Paris is the capital of {data.get('country')}, with about "
                f"{data.get('population_millions')} million residents."
            )
        if isinstance(last, HumanMessage) and _is_feedback(last):
            return _answer(
                "Paris is the capital of France, with about 2.1 million residents "
                "(source: the city registry tool)."
            )
        city = "atlantis" if "atlantis" in transcript else "Paris"
        return AIMessage(
            "",
            tool_calls=[
                {"name": "lookup_city", "args": {"city": city}, "id": uuid4().hex[:12]}
            ],
            response_metadata={"finish_reason": "tool_calls", "model_name": "scripted"},
        )

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:  # noqa: ARG002
        """Tools are visible to the graph, not to a scripted model."""
        return self

    @property
    def _llm_type(self) -> str:
        return "scripted"


@contextmanager
def scripted_model():
    """Bind the scripted model wherever the installed graph builds its LLM."""
    model = ScriptedChatModel()
    with ExitStack() as stack:
        for target in _LLM_BINDINGS:
            try:
                stack.enter_context(patch(target, return_value=model))
            except AttributeError:
                continue
        yield


QUESTIONS = (
    ("What is the capital of France, and its population?", "demo-thread"),
    ("Is there a city called Atlantis?", "demo-thread"),
    ("Write a long essay on the history of Paris.", "demo-escalation"),
)


def record_scripted(directory: str) -> list[str]:
    config = AgentConfig(
        _env_file=None,  # type: ignore[call-arg]
        model_provider="openai",
        model_name="",
        openai_api_key="demo-placeholder",
        agent_slug="inspector-demo",
        checkpointer="memory",
    )
    with scripted_model():
        graph = build_graph(config, [lookup_city], checkpointer=InMemorySaver())
    runner = RecordingGraphRunner(
        graph,
        JsonlRunStore(directory),
        agent_id=config.agent_slug,
        agent_version=config.agent_version,
        session_id=f"demo-{uuid4().hex[:8]}",
        configuration_version=configuration_fingerprint(config),
        capture=CaptureMode.PREVIEW,
    )
    service = AgentService(
        runner,
        tracer=NullTracer(),
        agent_name="Inspector demo",
        max_iterations=config.max_iterations,
        session_id="demo",
    )
    answers = []
    for question, thread in QUESTIONS:
        answers.append(str(service.run(question, thread_id=thread)))
    return answers


def record_live(directory: str, question: str) -> str:
    from agent_starter_demo.agent import Agent

    agent = Agent(AgentConfig(inspector_enabled=True, inspector_dir=directory))
    return str(agent.run(question))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record demo runs for the inspector.")
    parser.add_argument(
        "--dir", default=None, help="Run store (default: INSPECTOR_DIR from .env)"
    )
    parser.add_argument(
        "--live", metavar="QUESTION", help="Use the configured provider instead."
    )
    args = parser.parse_args(argv)
    args.dir = args.dir or AgentConfig().inspector_dir
    if args.live:
        print(record_live(args.dir, args.live))
    else:
        for answer in record_scripted(args.dir):
            print(f"- {answer}")
    print(f"\nRecorded under {args.dir}/. View with: make inspector", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
