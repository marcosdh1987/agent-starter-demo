"""Browser tools behind a runtime skill: disclosed on demand, gated in code.

Kept only in a project created with both ``WITH=skills`` and ``WITH=browser``.
It proves the two features compose without either knowing about the other:
the browser contributes a tool, the existing skill registry, disclosure and
gate decide when the model may see and call it.

As in ``tests/test_skill_graph.py``, the assertions that matter are on what
did *not* happen: the browser source that was never asked.
"""

from __future__ import annotations

from browser_skills_agent import (
    PERMISSION,
    SKILL,
    ScriptedWebSkillModel,
    build_browser_skill_agent,
)
from langchain_core.messages import ToolMessage

from langchain_agent.infrastructure.tools.browser import READ_WEB_PAGE
from tests.test_browser_example import SITE_DIR, StaticFileSource

BASE = "http://127.0.0.1:8765"
START = f"{BASE}/index.html"


def _agent(model, *, grant=True):
    from browser_agent import use_model

    source = StaticFileSource(SITE_DIR)
    with use_model(model):
        agent = build_browser_skill_agent(BASE, source=source, grant=grant)
    return agent, source


def _tool_messages(result):
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


def test_the_skill_is_loaded_with_its_tool_and_permission():
    agent, _ = _agent(ScriptedWebSkillModel(start_url=START))

    (spec,) = [agent.skills.get(name) for name in agent.skills.names()]

    assert spec.name == SKILL
    assert spec.tools == (READ_WEB_PAGE,)
    assert PERMISSION in spec.permissions


def test_the_browser_tool_is_shown_only_after_the_skill_is_active():
    agent, source = _agent(ScriptedWebSkillModel(start_url=START))

    result = agent.ask("What does the status page say?")

    names = [m.name for m in _tool_messages(result)]
    assert names == ["activate_skill", READ_WEB_PAGE]
    assert {item["name"] for item in result["active_skills"]} == {SKILL}
    assert READ_WEB_PAGE in result["disclosed_tools"]
    assert source.calls == [START]
    assert result["messages"][-1].content == f"Read {START}: Service status"


def test_a_browser_call_without_the_skill_is_refused_and_never_runs():
    agent, source = _agent(ScriptedWebSkillModel(start_url=START, force=True))

    result = agent.ask("What does the status page say?")

    (refusal,) = _tool_messages(result)
    assert refusal.name == READ_WEB_PAGE
    assert '"blocked_by":"skill_gate"' in refusal.content
    assert source.calls == []


def test_without_the_permission_the_skill_is_not_offered_and_nothing_runs():
    agent, source = _agent(ScriptedWebSkillModel(start_url=START), grant=False)

    result = agent.ask("What does the status page say?")

    assert result["active_skills"] == []
    assert READ_WEB_PAGE not in result["disclosed_tools"]
    assert source.calls == []
