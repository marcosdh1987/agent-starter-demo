"""Browser tools disclosed only through a runtime skill.

Uses two opt-in features together: runtime skills and the browser tools (the
``browser`` extra, ``make browser-install``).

One skill, ``web-research`` (``examples/browser_skills/``), grants the one
browser tool, ``read_web_page``, and asks for the ``web:read`` permission. The
agent has no base tools, so:

- with no skill active the model sees only the skill catalogue and
  ``activate_skill``; the browser tool is not even described to it;
- once the skill is active, the tool is bound and its instructions are in
  the prompt;
- a call to ``read_web_page`` while the skill is not active is refused by the
  skill gate in code, and the browser is never asked;
- without the ``web:read`` grant, the skill is not offered at all.

Everything here is the existing runtime-skills machinery (``SkillRegistry``,
``build_skill_graph``, the loader, the gate). The browser contributes a tool
and nothing else. ``docs/runtime-skills.md`` explains the machinery.

Run it (needs the browser extra and Chromium)::

    uv run --extra browser python examples/browser_skills_agent.py
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from browser_agent import (
    build_toolkit,
    demo_config,
    page_sections,
    serve_site,
    use_model,
)
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_starter_demo.application.skill_registry import SkillRegistry
from agent_starter_demo.domain.skills.activation import SkillGrants
from agent_starter_demo.infrastructure.graph.skills import (
    ACTIVATE_SKILL,
    build_skill_graph,
)
from agent_starter_demo.infrastructure.skills.loader import register_skills
from agent_starter_demo.infrastructure.tools.browser import READ_WEB_PAGE

if TYPE_CHECKING:
    from agent_starter_demo.application.browser_service import PageSource
    from agent_starter_demo.infrastructure.tools.browser import BrowserToolkit

SKILLS_DIR = Path(__file__).resolve().parent / "browser_skills"
SKILL = "web-research"
PERMISSION = "web:read"


def _message(text: str = "", **call: Any) -> AIMessage:
    if not call:
        return AIMessage(text, response_metadata={"finish_reason": "stop"})
    return AIMessage(
        "",
        tool_calls=[{**call, "id": uuid4().hex}],
        response_metadata={"finish_reason": "tool_calls"},
    )


class ScriptedWebSkillModel(BaseChatModel):
    """Activates ``web-research`` when the browser tool is missing, then reads.

    ``force=True`` makes it call ``read_web_page`` without activating anything:
    a model emitting a call to a tool it was never shown, which is the case
    the skill gate exists for.
    """

    start_url: str
    force: bool = False
    bound: tuple[str, ...] = ()

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedWebSkillModel:  # noqa: ARG002
        names = tuple(convert_to_openai_tool(t)["function"]["name"] for t in tools)
        return self.model_copy(update={"bound": names})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,  # noqa: ARG002 - BaseChatModel's signature
        run_manager: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._decide(messages))])

    def _decide(self, messages: list[BaseMessage]) -> AIMessage:
        read: dict[str, Any] = {"name": READ_WEB_PAGE, "args": {"url": self.start_url}}
        last = messages[-1]
        if isinstance(last, ToolMessage) and last.name == READ_WEB_PAGE:
            result = json.loads(str(last.content))
            if result["status"] == "error":
                return _message(f"Refused: {result['message']}")
            title, _body = page_sections(result["data"]["content"])
            return _message(f"Read {result['data']['url']}: {title}")
        if READ_WEB_PAGE in self.bound or self.force:
            return _message(**read)
        if ACTIVATE_SKILL in self.bound and not isinstance(last, ToolMessage):
            return _message(name=ACTIVATE_SKILL, args={"name": SKILL})
        return _message("No skill could give me a browser.")

    @property
    def _llm_type(self) -> str:
        return "scripted-web-skill"


@dataclass
class BrowserSkillAgent:
    graph: Any
    toolkit: BrowserToolkit
    skills: SkillRegistry

    def ask(self, question: str) -> dict[str, Any]:
        result: dict[str, Any] = self.graph.invoke(
            {"messages": [HumanMessage(question)]}
        )
        return result


def build_browser_skill_agent(
    base_url: str,
    *,
    source: PageSource | None = None,
    grant: bool = True,
) -> BrowserSkillAgent:
    """Wire the browser tool behind the ``web-research`` skill.

    This is the composition a derived agent copies. ``grant=False`` builds the
    same agent without the ``web:read`` permission.
    """
    toolkit = build_toolkit(base_url, source=source)
    skills = SkillRegistry(
        grants=SkillGrants(permissions=frozenset({PERMISSION} if grant else ())),
        available_tools=[tool.name for tool in toolkit.tools],
    )
    register_skills(skills, SKILLS_DIR)
    graph = build_skill_graph(demo_config(), toolkit.tools, skills=skills)
    return BrowserSkillAgent(graph=graph, toolkit=toolkit, skills=skills)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Browser tools behind a skill.")
    parser.parse_args(argv)
    with serve_site() as base_url:
        start = f"{base_url}/index.html"
        for label, model in (
            ("progressive", ScriptedWebSkillModel(start_url=start)),
            ("forced", ScriptedWebSkillModel(start_url=start, force=True)),
        ):
            # The model is bound when the graph is built, so patch only then.
            with use_model(model):
                agent = build_browser_skill_agent(base_url)
            with agent.toolkit:
                result = agent.ask("What does the status page say?")
            print(f"{label}: {result['messages'][-1].content}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
