"""Tests for subagent execution, scratchpad notes, the review queue, batches."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from agent_starter_demo.application.ports import (
    BatchClient,
    HumanReviewQueue,
    ScratchpadStore,
    SubagentRunner,
)
from agent_starter_demo.domain.batch.requests import BatchRequest, BatchResultStatus
from agent_starter_demo.domain.evidence.confidence import (
    ReviewDecision,
    ReviewItem,
    ReviewVerdict,
)
from agent_starter_demo.domain.orchestration.agents import SubagentTask
from agent_starter_demo.domain.tools.errors import ErrorCategory
from agent_starter_demo.infrastructure.batch.anthropic_batches import (
    AnthropicBatchClient,
)
from agent_starter_demo.infrastructure.graph.subagents import (
    ThreadedSubagentRunner,
    graph_invoker,
)
from agent_starter_demo.infrastructure.persistence.review_queue import (
    InMemoryReviewQueue,
)
from agent_starter_demo.infrastructure.persistence.scratchpad import (
    FileScratchpadStore,
    InMemoryScratchpadStore,
)

# ----------------------------------------------------------------------
# Subagent runner
# ----------------------------------------------------------------------


def test_the_runner_satisfies_its_port():
    assert isinstance(ThreadedSubagentRunner(lambda p: p), SubagentRunner)


def test_the_subagent_sees_the_payload_and_is_told_it_has_no_history():
    seen: list[str] = []
    runner = ThreadedSubagentRunner(lambda prompt: seen.append(prompt) or "done")

    runner.run(
        SubagentTask(
            agent="analyst",
            instruction="Extract the revenue figure.",
            payload="FY26 revenue was 1.2B.",
        )
    )

    assert "FY26 revenue was 1.2B." in seen[0]
    assert "no other history" in seen[0]


def test_results_come_back_in_task_order():
    """Concurrency must not reorder results out from under the caller."""
    runner = ThreadedSubagentRunner(lambda prompt: prompt.split()[-1])
    tasks = [SubagentTask(agent=f"a{i}", instruction=f"Do thing {i}") for i in range(6)]

    results = runner.run_parallel(tasks)

    assert [r.task.agent for r in results] == [f"a{i}" for i in range(6)]


def test_one_failure_does_not_take_the_batch_down():
    def flaky(prompt: str) -> str:
        if "boom" in prompt:
            raise TimeoutError("upstream timed out")
        return "ok"

    runner = ThreadedSubagentRunner(flaky)
    results = runner.run_parallel(
        [
            SubagentTask(agent="good", instruction="Do fine"),
            SubagentTask(agent="bad", instruction="Do boom"),
            SubagentTask(agent="also-good", instruction="Do fine too"),
        ]
    )

    assert [r.succeeded for r in results] == [True, False, True]
    assert results[1].failure is not None
    assert results[1].failure.category is ErrorCategory.TRANSIENT


@pytest.mark.parametrize(
    ("exception", "category"),
    [
        (TimeoutError("t"), ErrorCategory.TRANSIENT),
        (ConnectionError("c"), ErrorCategory.TRANSIENT),
        (PermissionError("p"), ErrorCategory.PERMISSION),
        (ValueError("v"), ErrorCategory.VALIDATION),
        (RuntimeError("r"), ErrorCategory.BUSINESS),
    ],
)
def test_exceptions_are_categorised_so_retry_can_be_decided(exception, category):
    def raiser(_prompt: str) -> str:
        raise exception

    result = ThreadedSubagentRunner(raiser).run(
        SubagentTask(agent="a", instruction="Do it")
    )

    assert result.failure is not None
    assert result.failure.category is category


def test_a_failure_records_what_was_attempted():
    def raiser(_prompt: str) -> str:
        raise TimeoutError("gone")

    result = ThreadedSubagentRunner(raiser).run(
        SubagentTask(agent="a", instruction="Search the filings archive")
    )

    assert result.failure is not None
    assert result.failure.attempted == "Search the filings archive"
    assert "TimeoutError" in result.failure.message


def test_an_empty_batch_returns_nothing():
    assert ThreadedSubagentRunner(lambda p: p).run_parallel([]) == []


def test_a_single_task_skips_the_thread_pool():
    runner = ThreadedSubagentRunner(lambda _p: "only")

    results = runner.run_parallel([SubagentTask(agent="a", instruction="Do it")])

    assert len(results) == 1
    assert results[0].output == "only"


def test_a_worker_count_below_one_is_rejected():
    with pytest.raises(ValueError, match="max_workers must be at least 1"):
        ThreadedSubagentRunner(lambda p: p, max_workers=0)


def test_the_graph_invoker_starts_each_subagent_from_an_empty_transcript():
    from langchain_core.messages import AIMessage

    graph = MagicMock()
    graph.invoke.return_value = {"messages": [AIMessage(content="the answer")]}

    assert graph_invoker(graph)("a prompt") == "the answer"
    seeded = graph.invoke.call_args.args[0]
    assert len(seeded["messages"]) == 1
    assert seeded["iteration"] == 0


def test_the_graph_invoker_tolerates_a_graph_that_answered_nothing():
    graph = MagicMock()
    graph.invoke.return_value = {"messages": []}

    assert graph_invoker(graph)("a prompt") == ""


# ----------------------------------------------------------------------
# Scratchpad
# ----------------------------------------------------------------------


def test_both_scratchpads_satisfy_the_port(tmp_path):
    assert isinstance(InMemoryScratchpadStore(), ScratchpadStore)
    assert isinstance(FileScratchpadStore(tmp_path), ScratchpadStore)


@pytest.mark.parametrize("store_name", ["memory", "file"])
def test_a_note_round_trips(tmp_path, store_name):
    store = (
        InMemoryScratchpadStore()
        if store_name == "memory"
        else FileScratchpadStore(tmp_path)
    )
    store.write("findings", "Revenue rose 12%.")

    assert store.read("findings") == "Revenue rose 12%."


@pytest.mark.parametrize("store_name", ["memory", "file"])
def test_an_unwritten_note_reads_as_none(tmp_path, store_name):
    store = (
        InMemoryScratchpadStore()
        if store_name == "memory"
        else FileScratchpadStore(tmp_path)
    )

    assert store.read("never-written") is None


@pytest.mark.parametrize("store_name", ["memory", "file"])
def test_rewriting_replaces_rather_than_appends(tmp_path, store_name):
    store = (
        InMemoryScratchpadStore()
        if store_name == "memory"
        else FileScratchpadStore(tmp_path)
    )
    store.write("k", "first")
    store.write("k", "second")

    assert store.read("k") == "second"


@pytest.mark.parametrize("store_name", ["memory", "file"])
def test_keys_are_listed_sorted(tmp_path, store_name):
    store = (
        InMemoryScratchpadStore()
        if store_name == "memory"
        else FileScratchpadStore(tmp_path)
    )
    store.write("beta", "b")
    store.write("alpha", "a")

    assert store.keys() == ["alpha", "beta"]


@pytest.mark.parametrize("key", ["../escape", "a/b", "", "   ", ".", "with space"])
def test_unsafe_keys_are_rejected(tmp_path, key):
    """Keys come from model output, so path traversal has to be impossible."""
    with pytest.raises(ValueError, match="scratchpad key"):
        FileScratchpadStore(tmp_path).write(key, "content")


def test_notes_survive_a_new_store_over_the_same_directory(tmp_path):
    """That persistence is the whole point: the note outlives the context."""
    FileScratchpadStore(tmp_path).write("findings", "Revenue rose 12%.")

    assert FileScratchpadStore(tmp_path).read("findings") == "Revenue rose 12%."


# ----------------------------------------------------------------------
# Review queue
# ----------------------------------------------------------------------


def _item(item_id: str = "DOC-1:total") -> ReviewItem:
    return ReviewItem(
        item_id=item_id,
        document_id="DOC-1",
        field="total",
        value="1200",
        confidence=0.72,
        reason="Confidence 0.72 is short of auto-accept.",
    )


def test_the_queue_satisfies_its_port():
    assert isinstance(InMemoryReviewQueue(), HumanReviewQueue)


def test_a_queued_item_is_pending_until_it_is_ruled_on():
    queue = InMemoryReviewQueue()
    queue.enqueue(_item())

    assert len(queue.pending()) == 1

    queue.resolve("DOC-1:total", ReviewDecision(verdict=ReviewVerdict.ACCEPTED))

    assert queue.pending() == []


def test_a_resolved_item_keeps_its_decision_for_calibration():
    """ "Who accepted this and why" is the trail a calibration review needs."""
    queue = InMemoryReviewQueue()
    queue.enqueue(_item())
    decision = ReviewDecision(verdict=ReviewVerdict.CORRECTED, corrected_value="1250")

    queue.resolve("DOC-1:total", decision)

    assert queue.decision_for("DOC-1:total") == decision
    assert queue.resolved() == [(_item(), decision)]


def test_resolving_an_unknown_item_fails_loudly():
    with pytest.raises(KeyError, match="No queued review item"):
        InMemoryReviewQueue().resolve("nope", ReviewDecision(ReviewVerdict.ACCEPTED))


def test_requeuing_the_same_id_replaces_the_item():
    queue = InMemoryReviewQueue()
    queue.enqueue(_item())
    queue.enqueue(
        ReviewItem(
            item_id="DOC-1:total",
            document_id="DOC-1",
            field="total",
            value="1300",
            confidence=0.8,
            reason="Re-extracted.",
        )
    )

    assert len(queue.pending()) == 1
    assert queue.pending()[0].value == "1300"


def test_an_unresolved_item_has_no_decision():
    queue = InMemoryReviewQueue()
    queue.enqueue(_item())

    assert queue.decision_for("DOC-1:total") is None


# ----------------------------------------------------------------------
# Anthropic batch adapter
# ----------------------------------------------------------------------


def _sdk_result(custom_id: str, kind: str, text: str = "", error: str = "") -> Any:
    block = MagicMock()
    block.type = "text"
    block.text = text

    outcome = MagicMock()
    outcome.type = kind
    outcome.message.content = [block]
    outcome.error = error

    entry = MagicMock()
    entry.custom_id = custom_id
    entry.result = outcome
    return entry


def _client(results: list[Any] | None = None) -> Any:
    client = MagicMock()
    client.messages.batches.create.return_value = MagicMock(id="batch-1")
    client.messages.batches.retrieve.return_value = MagicMock(processing_status="ended")
    client.messages.batches.results.return_value = iter(results or [])
    return client


def test_the_adapter_satisfies_its_port():
    assert isinstance(AnthropicBatchClient(_client()), BatchClient)


def test_submission_carries_the_custom_id_through():
    client = _client()

    batch_id = AnthropicBatchClient(client).submit(
        [
            BatchRequest(custom_id="doc-1", prompt="a"),
            BatchRequest(custom_id="doc-2", prompt="b"),
        ]
    )

    payload = client.messages.batches.create.call_args.kwargs["requests"]
    assert batch_id == "batch-1"
    assert [entry["custom_id"] for entry in payload] == ["doc-1", "doc-2"]
    assert payload[0]["params"]["messages"] == [{"role": "user", "content": "a"}]


def test_the_status_is_passed_through():
    assert AnthropicBatchClient(_client()).status("batch-1") == "ended"


def test_a_succeeded_result_carries_its_text():
    client = _client([_sdk_result("doc-1", "succeeded", text="the answer")])

    items = list(AnthropicBatchClient(client).results("batch-1"))

    assert items[0].custom_id == "doc-1"
    assert items[0].status is BatchResultStatus.SUCCEEDED
    assert items[0].content == "the answer"


def test_a_failed_result_carries_its_error_and_is_resubmittable():
    client = _client([_sdk_result("doc-2", "errored", error="overloaded")])

    item = next(iter(AnthropicBatchClient(client).results("batch-1")))

    assert item.status is BatchResultStatus.ERRORED
    assert item.error == "overloaded"
    assert item.is_resubmittable
