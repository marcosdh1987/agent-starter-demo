"""Unit tests for agent definitions, context isolation, failure propagation."""

import pytest

from agent_starter_demo.domain.orchestration.agents import (
    AgentDefinition,
    SubagentTask,
    build_isolated_prompt,
    plan_parallel_batch,
    validate_task_is_self_contained,
)
from agent_starter_demo.domain.orchestration.failure import (
    SubagentFailure,
    partition_failures,
    should_recover_locally,
)
from agent_starter_demo.domain.tools.errors import ErrorCategory


def test_an_agent_definition_needs_a_description_to_be_selectable():
    with pytest.raises(ValueError, match="needs a description"):
        AgentDefinition(name="researcher", description="  ", system_prompt="x")


def test_an_agent_definition_needs_a_name():
    with pytest.raises(ValueError, match="needs a name"):
        AgentDefinition(name=" ", description="Researches.", system_prompt="x")


def test_an_allow_list_scopes_the_toolset():
    agent = AgentDefinition(
        name="researcher",
        description="Searches the web.",
        system_prompt="You research.",
        allowed_tools=("web_search", "load_document"),
    )

    assert agent.may_use("web_search")
    assert agent.may_use("process_refund") is False


def test_an_empty_allow_list_means_unrestricted_not_forbidden():
    agent = AgentDefinition(
        name="generalist", description="Does anything.", system_prompt="x"
    )

    assert agent.may_use("anything")


@pytest.mark.parametrize(
    "instruction",
    [
        "Summarise the findings above.",
        "As mentioned earlier, focus on revenue.",
        "Continue where you left off.",
        "Use the same as before.",
        "Recall that the customer is a reseller.",
        "Refine the previous agent's output.",
    ],
)
def test_context_leaks_are_detected(instruction):
    """A subagent inherits nothing; these phrases point at history it lacks."""
    leaks = validate_task_is_self_contained(
        SubagentTask(agent="analyst", instruction=instruction)
    )

    assert leaks


def test_a_self_contained_instruction_passes():
    task = SubagentTask(
        agent="analyst",
        instruction="Extract the FY26 revenue figure from the document provided.",
    )

    assert validate_task_is_self_contained(task) == ()


def test_a_task_must_name_its_agent_and_its_work():
    with pytest.raises(ValueError, match="must name the agent"):
        SubagentTask(agent="  ", instruction="Do a thing.")
    with pytest.raises(ValueError, match="has no instruction"):
        SubagentTask(agent="analyst", instruction="   ")


def test_the_isolated_prompt_fences_the_payload():
    prompt = build_isolated_prompt(
        SubagentTask(
            agent="analyst",
            instruction="Extract the revenue figure.",
            payload="FY26 revenue was 1.2B.",
        )
    )

    assert "Extract the revenue figure." in prompt
    assert "<context>" in prompt
    assert "FY26 revenue was 1.2B." in prompt
    assert "no other history" in prompt


def test_a_payload_free_task_renders_as_its_instruction():
    prompt = build_isolated_prompt(
        SubagentTask(agent="analyst", instruction="Say hello.")
    )

    assert prompt == "Say hello."


def test_a_parallel_batch_rejects_duplicate_work():
    task = SubagentTask(agent="searcher", instruction="Search for X.")

    with pytest.raises(ValueError, match="Duplicate task"):
        plan_parallel_batch((task, task))


def test_distinct_tasks_for_the_same_agent_are_allowed():
    tasks = (
        SubagentTask(agent="searcher", instruction="Search for X."),
        SubagentTask(agent="searcher", instruction="Search for Y."),
    )

    assert plan_parallel_batch(tasks) == tasks


def test_an_empty_batch_is_rejected():
    with pytest.raises(ValueError, match="at least one task"):
        plan_parallel_batch(())


def test_transient_failures_are_recovered_by_the_subagent():
    assert should_recover_locally(ErrorCategory.TRANSIENT) is True


@pytest.mark.parametrize(
    "category",
    [ErrorCategory.VALIDATION, ErrorCategory.BUSINESS, ErrorCategory.PERMISSION],
)
def test_everything_else_reaches_the_coordinator(category):
    assert should_recover_locally(category) is False


def test_a_propagated_failure_must_say_what_was_attempted():
    with pytest.raises(ValueError, match="must record what was attempted"):
        SubagentFailure(
            agent="searcher",
            category=ErrorCategory.PERMISSION,
            attempted="  ",
            message="Denied.",
        )


def test_the_coordinator_gets_all_four_parts_it_needs():
    """ "Search unavailable" gives a coordinator nothing to route around."""
    rendered = SubagentFailure(
        agent="web_searcher",
        category=ErrorCategory.TRANSIENT,
        attempted="site:example.test FY26 revenue",
        message="Upstream timed out after 30s.",
        partial_results=("Found a 2025 figure: 1.0B",),
        alternatives=("Try the filings archive",),
    ).render_for_coordinator()

    assert "web_searcher" in rendered
    assert "transient" in rendered
    assert "site:example.test" in rendered
    assert "Found a 2025 figure" in rendered
    assert "Try the filings archive" in rendered


def test_a_failure_with_nothing_partial_says_so_explicitly():
    rendered = SubagentFailure(
        agent="searcher",
        category=ErrorCategory.PERMISSION,
        attempted="internal wiki",
        message="Denied.",
    ).render_for_coordinator()

    assert "Partial results: none" in rendered


def test_retryability_follows_the_shared_taxonomy():
    failure = SubagentFailure(
        agent="searcher",
        category=ErrorCategory.TRANSIENT,
        attempted="query",
        message="Timed out.",
    )

    assert failure.is_retryable is True


def test_failures_partition_into_local_and_propagated():
    transient = SubagentFailure(
        agent="a", category=ErrorCategory.TRANSIENT, attempted="q", message="m"
    )
    business = SubagentFailure(
        agent="b", category=ErrorCategory.BUSINESS, attempted="q", message="m"
    )

    local, propagate = partition_failures((transient, business))

    assert local == (transient,)
    assert propagate == (business,)
