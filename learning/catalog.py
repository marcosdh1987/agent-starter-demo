"""The exam's shape, as data.

The Claude Certified Architect — Foundations exam presents four of eight narrative
scenarios at random, but it scores against five weighted domains. Encoding that
here rather than only in prose lets a test assert that ``docs/certification-map.md``
still matches the code, so the map cannot rot into a lie while the modules move.

Scenario 8 is deliberately empty: the public study guide records it as reported by
candidates but not yet documented. Representing that as an empty ``domains`` tuple
is honest; inventing coverage for it would not be.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final


class ExamDomain(str, Enum):
    """The five scored domains."""

    AGENT_ARCHITECTURE = "D1"
    TOOL_DESIGN_MCP = "D2"
    CLAUDE_CODE_CONFIG = "D3"
    PROMPT_STRUCTURED_OUTPUT = "D4"
    CONTEXT_RELIABILITY = "D5"


DOMAIN_TITLES: Final[dict[ExamDomain, str]] = {
    ExamDomain.AGENT_ARCHITECTURE: "Agent architecture and orchestration",
    ExamDomain.TOOL_DESIGN_MCP: "Tool design and MCP integration",
    ExamDomain.CLAUDE_CODE_CONFIG: "Claude Code configuration and workflows",
    ExamDomain.PROMPT_STRUCTURED_OUTPUT: "Prompt engineering and structured output",
    ExamDomain.CONTEXT_RELIABILITY: "Context management and reliability",
}

DOMAIN_WEIGHTS: Final[dict[ExamDomain, int]] = {
    ExamDomain.AGENT_ARCHITECTURE: 27,
    ExamDomain.TOOL_DESIGN_MCP: 18,
    ExamDomain.CLAUDE_CODE_CONFIG: 20,
    ExamDomain.PROMPT_STRUCTURED_OUTPUT: 20,
    ExamDomain.CONTEXT_RELIABILITY: 15,
}

PASSING_SCORE: Final[int] = 720
SCORE_RANGE: Final[tuple[int, int]] = (100, 1000)
SCENARIOS_PRESENTED: Final[int] = 4


@dataclass(frozen=True, slots=True)
class Objective:
    """One assessable objective within a domain."""

    code: str
    domain: ExamDomain
    title: str

    def __post_init__(self) -> None:
        """Keep the code prefix and the domain from disagreeing."""
        if not self.code.startswith(f"{self.domain.value}."):
            raise ValueError(
                f"Objective '{self.code}' does not belong to {self.domain.value}."
            )


@dataclass(frozen=True, slots=True)
class Scenario:
    """One of the eight narrative scenarios the exam draws from."""

    number: int
    title: str
    domains: tuple[ExamDomain, ...]

    @property
    def documented(self) -> bool:
        """False for scenarios the public study guide does not yet cover."""
        return bool(self.domains)


_D1 = ExamDomain.AGENT_ARCHITECTURE
_D2 = ExamDomain.TOOL_DESIGN_MCP
_D3 = ExamDomain.CLAUDE_CODE_CONFIG
_D4 = ExamDomain.PROMPT_STRUCTURED_OUTPUT
_D5 = ExamDomain.CONTEXT_RELIABILITY

OBJECTIVES: Final[tuple[Objective, ...]] = (
    Objective("D1.1", _D1, "Design agentic loops driven by stop_reason"),
    Objective("D1.2", _D1, "Orchestrate coordinator and subagents (hub-and-spoke)"),
    Objective("D1.3", _D1, "Pass context explicitly to isolated subagents"),
    Objective("D1.4", _D1, "Configure AgentDefinition and spawn subagents"),
    Objective("D1.5", _D1, "Enforce multi-step workflows and structured handoff"),
    Objective("D1.6", _D1, "Intercept and normalise tool calls with hooks"),
    Objective("D1.7", _D1, "Block downstream calls with programmatic preconditions"),
    Objective("D1.8", _D1, "Choose fixed pipelines or dynamic decomposition"),
    Objective("D1.9", _D1, "Manage session state, resuming and forking"),
    Objective("D2.1", _D2, "Write tool descriptions that disambiguate"),
    Objective("D2.2", _D2, "Return structured MCP errors with isError"),
    Objective("D2.3", _D2, "Categorise errors and mark retryability"),
    Objective("D2.4", _D2, "Distinguish access failure from a valid empty result"),
    Objective("D2.5", _D2, "Scope toolsets per agent to protect selection"),
    Objective("D2.6", _D2, "Configure tool_choice: auto, any, forced"),
    Objective("D2.7", _D2, "Integrate MCP servers at project and user scope"),
    Objective("D2.8", _D2, "Use MCP resources as content catalogues"),
    Objective("D3.1", _D3, "Configure the CLAUDE.md hierarchy"),
    Objective("D3.2", _D3, "Modularise instructions with @path imports"),
    Objective("D3.3", _D3, "Load rules conditionally with glob path scoping"),
    Objective("D3.4", _D3, "Create project and user slash commands"),
    Objective("D3.5", _D3, "Configure skills with context: fork and allowed-tools"),
    Objective("D3.6", _D3, "Choose planning mode over direct execution"),
    Objective("D3.7", _D3, "Run Claude Code headless in CI with JSON output"),
    Objective("D3.8", _D3, "Constrain CI output with a JSON schema"),
    Objective("D3.9", _D3, "Isolate session context for independent review"),
    Objective("D4.1", _D4, "Replace vague instructions with explicit criteria"),
    Objective("D4.2", _D4, "Use few-shot examples for ambiguous cases"),
    Objective("D4.3", _D4, "Enforce structured output with tool_use and JSON Schema"),
    Objective("D4.4", _D4, "Recognise that schemas stop syntax, not semantic, errors"),
    Objective("D4.5", _D4, "Validate extractions semantically"),
    Objective("D4.6", _D4, "Design required, optional, nullable and enum fields"),
    Objective("D4.7", _D4, "Retry with error feedback, and know when not to"),
    Objective("D4.8", _D4, "Track detected_pattern for false-positive analysis"),
    Objective("D4.9", _D4, "Self-detect discrepancies via calculated vs stated"),
    Objective("D4.10", _D4, "Design batch processing with custom_id"),
    Objective("D4.11", _D4, "Use independent and multi-pass review"),
    Objective("D5.1", _D5, "Preserve facts against progressive summarisation"),
    Objective("D5.2", _D5, "Order findings first against lost-in-the-middle"),
    Objective("D5.3", _D5, "Trim verbose tool output to relevant fields"),
    Objective("D5.4", _D5, "Design escalation triggers and resolve ambiguity"),
    Objective("D5.5", _D5, "Annotate coverage in multi-source synthesis"),
    Objective("D5.6", _D5, "Propagate subagent errors with structured context"),
    Objective("D5.7", _D5, "Preserve provenance and attribute conflicts"),
    Objective("D5.8", _D5, "Calibrate confidence and route to human review"),
    Objective("D5.9", _D5, "Use scratchpad files across context boundaries"),
)

SCENARIOS: Final[tuple[Scenario, ...]] = (
    Scenario(1, "Customer Support Agent", (_D1, _D2, _D5)),
    Scenario(2, "Code Generation with Claude Code", (_D3, _D4)),
    Scenario(3, "Multi-Agent Research System", (_D1, _D5)),
    Scenario(4, "Developer Productivity Tools", (_D2, _D3)),
    Scenario(5, "Claude Code for Continuous Integration", (_D3, _D4)),
    Scenario(6, "Structured Data Extraction", (_D4, _D5)),
    Scenario(7, "Conversational AI Architecture Patterns", (_D5, _D1)),
    # Reported by candidates, not documented in the public study guide.
    Scenario(8, "Agentic AI Tools", ()),
)


def objectives_for(domain: ExamDomain) -> tuple[Objective, ...]:
    """Return every objective in one domain, in declaration order."""
    return tuple(obj for obj in OBJECTIVES if obj.domain is domain)


def objective_by_code(code: str) -> Objective:
    """Look up a single objective.

    Raises:
        KeyError: if no objective carries that code.
    """
    for objective in OBJECTIVES:
        if objective.code == code:
            return objective
    raise KeyError(f"Unknown objective code '{code}'.")


__all__ = [
    "DOMAIN_TITLES",
    "DOMAIN_WEIGHTS",
    "OBJECTIVES",
    "PASSING_SCORE",
    "SCENARIOS",
    "SCENARIOS_PRESENTED",
    "SCORE_RANGE",
    "ExamDomain",
    "Objective",
    "Scenario",
    "objective_by_code",
    "objectives_for",
]
