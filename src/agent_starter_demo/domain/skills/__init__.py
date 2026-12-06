"""Runtime skills: expertise a deployed agent acquires on demand.

A *runtime* skill is a versioned bundle of instructions, reference material and
tool grants that a running agent discloses to its model only when the task
needs it. It follows the open Agent Skills format (https://agentskills.io): a
``SKILL.md`` whose frontmatter is the catalogue entry and whose body is loaded
on activation.

These are not the *development* skills under ``.github/skills/`` that coding
assistants read while working on this repository. Those are synced by
``skills_sync/`` and never reach a deployed agent; nothing here imports them.

Three rules shape the package, and all three are about what a skill is **not**:

- **A skill is not a permission.** Instructions tell the model what it may do;
  :func:`~agent_starter_demo.domain.skills.activation.authorize_tool_call` decides
  what it can. A tool whose skill is inactive is refused in code, whatever the
  transcript says.
- **A skill is not code.** Nothing in this package, or in the loader, executes
  a bundled script.
- **A skill is not self-modifying.** The registry is built once by the
  composition root; no decision here writes to it.

Everything is stdlib-only and pure, so the guarantees are testable without a
model, a graph or a filesystem.
"""

from agent_starter_demo.domain.skills.activation import (
    ActivationDecision,
    ActivationSource,
    SkillActivation,
    SkillGrants,
    authorize_tool_call,
    decide_activation,
    disclosed_tools,
)
from agent_starter_demo.domain.skills.disclosure import (
    render_active_skills,
    render_catalog,
)
from agent_starter_demo.domain.skills.spec import (
    SkillEvalCase,
    SkillResource,
    SkillSpec,
    content_digest,
)

__all__ = [
    "ActivationDecision",
    "ActivationSource",
    "SkillActivation",
    "SkillEvalCase",
    "SkillGrants",
    "SkillResource",
    "SkillSpec",
    "authorize_tool_call",
    "content_digest",
    "decide_activation",
    "disclosed_tools",
    "render_active_skills",
    "render_catalog",
]
