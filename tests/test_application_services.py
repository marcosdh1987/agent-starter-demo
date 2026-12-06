"""Application-service tests, driven entirely by fakes.

No API key, no network, no LangGraph. That is the whole point of the port layer:
the interesting behaviour is reachable without any of them.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import BaseModel

from agent_starter_demo.application.batch_service import BatchService
from agent_starter_demo.application.coordinator_service import (
    ContextLeakError,
    CoordinatorService,
)
from agent_starter_demo.application.extraction_service import ExtractionService
from agent_starter_demo.application.hitl_service import HitlService
from agent_starter_demo.application.ports import (
    BatchClient,
    HumanReviewQueue,
    StructuredExtractor,
    SubagentRunner,
)
from agent_starter_demo.application.review_service import ReviewService
from agent_starter_demo.domain.batch.requests import (
    BatchRequest,
    BatchResultItem,
    BatchResultStatus,
)
from agent_starter_demo.domain.evidence.confidence import (
    FieldConfidence,
    ReviewDecision,
    ReviewItem,
    ReviewVerdict,
)
from agent_starter_demo.domain.evidence.coverage import Coverage
from agent_starter_demo.domain.extraction.schemas import (
    DocumentKind,
    ExtractionAttempt,
    InvoiceExtraction,
    LineItem,
)
from agent_starter_demo.domain.orchestration.agents import (
    SubagentResult,
    SubagentTask,
)
from agent_starter_demo.domain.orchestration.failure import SubagentFailure
from agent_starter_demo.domain.review.passes import PassKind, SelfReviewError
from agent_starter_demo.domain.tools.errors import ErrorCategory

# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeExtractor:
    """Returns a scripted sequence of attempts and records the prompts it saw."""

    def __init__(self, attempts: list[ExtractionAttempt]) -> None:
        self._attempts = list(attempts)
        self.prompts: list[str] = []

    def extract(
        self, *, instructions: str, document: str, schema: type[BaseModel]
    ) -> ExtractionAttempt:
        self.prompts.append(instructions)
        return self._attempts.pop(0)


class FakeSubagentRunner:
    """Records how it was called, which is what the fan-out test asserts on."""

    def __init__(self, results: list[SubagentResult] | None = None) -> None:
        self._results = results
        self.parallel_calls: list[list[SubagentTask]] = []
        self.single_calls: list[SubagentTask] = []

    def run(self, task: SubagentTask) -> SubagentResult:
        self.single_calls.append(task)
        return SubagentResult(task=task, output="ok")

    def run_parallel(self, tasks) -> list[SubagentResult]:
        batch = list(tasks)
        self.parallel_calls.append(batch)
        if self._results is not None:
            return self._results
        return [
            SubagentResult(task=task, output=f"{task.agent} done") for task in batch
        ]


class FakeBatchClient:
    """Returns results deliberately out of order."""

    def __init__(self, results: list[BatchResultItem]) -> None:
        self._results = results
        self.submitted: list[list[BatchRequest]] = []

    def submit(self, requests) -> str:
        self.submitted.append(list(requests))
        return f"batch-{len(self.submitted)}"

    def status(self, batch_id: str) -> str:
        return "ended"

    def results(self, batch_id: str):
        return iter(self._results)


class FakeReviewQueue:
    """An in-memory queue that records enqueues and resolutions."""

    def __init__(self) -> None:
        self.items: dict[str, ReviewItem] = {}
        self.decisions: dict[str, ReviewDecision] = {}

    def enqueue(self, item: ReviewItem) -> str:
        self.items[item.item_id] = item
        return item.item_id

    def pending(self) -> list[ReviewItem]:
        return [i for i in self.items.values() if i.item_id not in self.decisions]

    def resolve(self, item_id: str, decision: ReviewDecision) -> None:
        self.decisions[item_id] = decision


def test_the_fakes_satisfy_their_ports():
    """Structural conformance, checked rather than assumed."""
    assert isinstance(FakeExtractor([]), StructuredExtractor)
    assert isinstance(FakeSubagentRunner(), SubagentRunner)
    assert isinstance(FakeBatchClient([]), BatchClient)
    assert isinstance(FakeReviewQueue(), HumanReviewQueue)


# ----------------------------------------------------------------------
# ExtractionService
# ----------------------------------------------------------------------


def _invoice(stated_total: str | None = "20.00") -> InvoiceExtraction:
    return InvoiceExtraction(
        invoice_number="INV-1",
        kind=DocumentKind.INVOICE,
        currency="EUR",
        line_items=(
            LineItem(
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("10.00"),
            ),
        ),
        stated_total=Decimal(stated_total) if stated_total else None,
    )


def test_a_clean_extraction_needs_one_attempt():
    extractor = FakeExtractor([ExtractionAttempt(parsed=_invoice())])
    service = ExtractionService(extractor)

    outcome = service.extract(instructions="Extract it.", document="doc")

    assert outcome.succeeded
    assert len(outcome.attempts) == 1


def test_an_arithmetic_error_earns_exactly_one_targeted_retry():
    """Schema-valid but wrong: the retry carries the specific discrepancy."""
    extractor = FakeExtractor(
        [
            ExtractionAttempt(parsed=_invoice(stated_total="25.00")),
            ExtractionAttempt(parsed=_invoice(stated_total="20.00")),
        ]
    )
    service = ExtractionService(extractor)

    outcome = service.extract(instructions="Extract it.", document="doc")

    assert outcome.succeeded
    assert len(outcome.attempts) == 2
    assert "total_mismatch" in extractor.prompts[1]


def test_an_unrecoverable_gap_is_not_retried_at_all():
    """No re-prompt can conjure a total the document does not contain."""
    extractor = FakeExtractor([ExtractionAttempt(parsed=_invoice(stated_total=None))])
    service = ExtractionService(extractor)

    outcome = service.extract(instructions="Extract it.", document="doc")

    assert outcome.needs_human
    assert len(extractor.prompts) == 1
    assert "human review" in outcome.stopped_because


def test_persistent_schema_violations_stop_at_the_budget():
    extractor = FakeExtractor(
        [ExtractionAttempt(schema_errors=("quantity: not a number",))] * 2
    )
    service = ExtractionService(extractor, max_attempts=2)

    outcome = service.extract(instructions="Extract it.", document="doc")

    assert outcome.needs_human
    assert outcome.extraction is None
    assert "never satisfied the schema" in outcome.stopped_because
    assert "not a number" in extractor.prompts[1]


def test_a_max_attempts_below_one_is_rejected():
    with pytest.raises(ValueError, match="max_attempts must be at least 1"):
        ExtractionService(FakeExtractor([]), max_attempts=0)


# ----------------------------------------------------------------------
# CoordinatorService
# ----------------------------------------------------------------------


def test_the_fan_out_happens_in_a_single_turn():
    """Looping over run() would give identical results at several times the cost."""
    runner = FakeSubagentRunner()
    tasks = [
        SubagentTask(agent="web", instruction="Search for FY26 revenue."),
        SubagentTask(agent="docs", instruction="Read the filings archive."),
        SubagentTask(agent="news", instruction="Check recent coverage."),
    ]

    CoordinatorService(runner).delegate(tasks)

    assert len(runner.parallel_calls) == 1
    assert len(runner.parallel_calls[0]) == 3
    assert runner.single_calls == []


def test_a_task_assuming_inherited_context_is_refused_before_spawning():
    runner = FakeSubagentRunner()
    tasks = [SubagentTask(agent="analyst", instruction="Summarise the findings above.")]

    with pytest.raises(ContextLeakError, match="assumes context"):
        CoordinatorService(runner).delegate(tasks)

    assert runner.parallel_calls == []


def test_all_succeeding_gives_full_coverage():
    report = CoordinatorService(FakeSubagentRunner()).delegate(
        [SubagentTask(agent="web", instruction="Search.")]
    )

    assert report.coverage is Coverage.FULL


def test_one_failure_degrades_coverage_without_aborting_the_run():
    """The other subagents' work survives; the gap is stated, not hidden."""
    good = SubagentTask(agent="web", instruction="Search.")
    bad = SubagentTask(agent="docs", instruction="Read filings.")
    runner = FakeSubagentRunner(
        results=[
            SubagentResult(task=good, output="Revenue 1.2B"),
            SubagentResult(
                task=bad,
                failure=SubagentFailure(
                    agent="docs",
                    category=ErrorCategory.TRANSIENT,
                    attempted="filings archive",
                    message="Timed out after 30s.",
                ),
            ),
        ]
    )

    report = CoordinatorService(runner).delegate([good, bad])
    rendered = report.render()

    assert report.coverage is Coverage.PARTIAL
    assert "Revenue 1.2B" in rendered
    assert "Timed out after 30s." in rendered
    assert "Gaps:" in rendered


def test_a_failure_with_partial_output_is_partial_not_missing():
    task = SubagentTask(agent="docs", instruction="Read filings.")
    runner = FakeSubagentRunner(
        results=[
            SubagentResult(
                task=task,
                output="Found a 2025 figure.",
                failure=SubagentFailure(
                    agent="docs",
                    category=ErrorCategory.TRANSIENT,
                    attempted="filings",
                    message="Timed out.",
                ),
            )
        ]
    )

    report = CoordinatorService(runner).delegate([task])

    assert report.sections[0].coverage is Coverage.PARTIAL


def test_a_total_failure_is_recorded_as_no_coverage():
    task = SubagentTask(agent="docs", instruction="Read filings.")
    runner = FakeSubagentRunner(
        results=[
            SubagentResult(
                task=task,
                failure=SubagentFailure(
                    agent="docs",
                    category=ErrorCategory.PERMISSION,
                    attempted="filings",
                    message="Denied.",
                ),
            )
        ]
    )

    report = CoordinatorService(runner).delegate([task])

    assert report.coverage is Coverage.NONE


def test_duplicate_work_is_rejected():
    task = SubagentTask(agent="web", instruction="Search.")

    with pytest.raises(ValueError, match="Duplicate task"):
        CoordinatorService(FakeSubagentRunner()).delegate([task, task])


# ----------------------------------------------------------------------
# ReviewService
# ----------------------------------------------------------------------


def test_a_self_review_cannot_even_be_planned():
    with pytest.raises(SelfReviewError):
        ReviewService(FakeSubagentRunner()).review(
            ("a.py",), author_id="same", reviewer_id="same"
        )


def test_both_per_file_and_cross_file_passes_run():
    runner = FakeSubagentRunner()

    plan, outputs = ReviewService(runner).review(
        ("a.py", "b.py"),
        author_id="writer",
        reviewer_id="reviewer",
        sources={"a.py": "code a", "b.py": "code b"},
    )

    kinds = [p.kind for p in plan.passes]
    assert kinds == [PassKind.PER_FILE, PassKind.PER_FILE, PassKind.CROSS_FILE]
    assert len(outputs) == 3


def test_review_instructions_ask_for_coverage_not_a_severity_filter():
    """Filtering while finding measurably lowers recall."""
    runner = FakeSubagentRunner()

    ReviewService(runner).review(
        ("a.py", "b.py"), author_id="writer", reviewer_id="reviewer"
    )
    instructions = [task.instruction for task in runner.parallel_calls[0]]

    assert any("every issue you find" in text for text in instructions)
    assert any("how these files fit together" in text for text in instructions)


def test_missing_source_is_marked_rather_than_silently_empty():
    runner = FakeSubagentRunner()

    ReviewService(runner).review(("a.py",), author_id="writer", reviewer_id="reviewer")

    assert "(source not supplied)" in runner.parallel_calls[0][0].payload


# ----------------------------------------------------------------------
# BatchService
# ----------------------------------------------------------------------


def test_results_are_keyed_by_custom_id_even_when_shuffled():
    client = FakeBatchClient(
        [
            BatchResultItem(
                custom_id="doc-3", status=BatchResultStatus.SUCCEEDED, content="third"
            ),
            BatchResultItem(
                custom_id="doc-1", status=BatchResultStatus.SUCCEEDED, content="first"
            ),
            BatchResultItem(
                custom_id="doc-2", status=BatchResultStatus.SUCCEEDED, content="second"
            ),
        ]
    )

    outcome = BatchService(client).collect("batch-1")

    assert outcome.by_custom_id["doc-1"].content == "first"
    assert outcome.all_succeeded


def test_only_the_failures_are_resubmitted():
    requests = [
        BatchRequest(custom_id="doc-1", prompt="a"),
        BatchRequest(custom_id="doc-2", prompt="b"),
        BatchRequest(custom_id="doc-3", prompt="c"),
    ]
    client = FakeBatchClient(
        [
            BatchResultItem(custom_id="doc-1", status=BatchResultStatus.SUCCEEDED),
            BatchResultItem(custom_id="doc-2", status=BatchResultStatus.ERRORED),
            BatchResultItem(custom_id="doc-3", status=BatchResultStatus.EXPIRED),
        ]
    )
    service = BatchService(client)

    service.submit(requests)
    outcome = service.collect("batch-1")
    service.resubmit_failures(requests, outcome)

    resubmitted = [r.custom_id for r in client.submitted[-1]]
    assert resubmitted == ["doc-2", "doc-3"]


def test_nothing_is_resubmitted_when_everything_succeeded():
    client = FakeBatchClient(
        [BatchResultItem(custom_id="doc-1", status=BatchResultStatus.SUCCEEDED)]
    )
    service = BatchService(client)
    outcome = service.collect("batch-1")

    assert service.resubmit_failures([], outcome) is None


def test_a_duplicate_custom_id_is_caught_before_submission():
    client = FakeBatchClient([])

    with pytest.raises(ValueError, match="Duplicate custom_id"):
        BatchService(client).submit(
            [
                BatchRequest(custom_id="doc-1", prompt="a"),
                BatchRequest(custom_id="doc-1", prompt="b"),
            ]
        )

    assert client.submitted == []


# ----------------------------------------------------------------------
# HitlService
# ----------------------------------------------------------------------


def test_fields_route_independently_and_only_the_weak_ones_are_queued():
    queue = FakeReviewQueue()

    summary = HitlService(queue).route_extraction(
        "DOC-1",
        [
            FieldConfidence(field="invoice_number", value="INV-1", confidence=0.99),
            FieldConfidence(field="total", value="1200", confidence=0.72),
            FieldConfidence(field="vat_id", value="??", confidence=0.10),
        ],
    )

    assert summary.auto_accepted == ("invoice_number",)
    assert summary.queued == ("total",)
    assert summary.rejected == ("vat_id",)
    assert set(queue.items) == {"DOC-1:total", "DOC-1:vat_id"}


def test_an_ambiguous_source_is_queued_despite_a_high_score():
    queue = FakeReviewQueue()

    HitlService(queue).route_extraction(
        "DOC-1",
        [
            FieldConfidence(
                field="total",
                value="1200",
                confidence=0.99,
                source_is_ambiguous=True,
            )
        ],
    )

    assert "ambiguous" in queue.items["DOC-1:total"].reason


def test_a_clean_document_queues_nothing():
    queue = FakeReviewQueue()

    summary = HitlService(queue).route_extraction(
        "DOC-1", [FieldConfidence(field="total", value="1200", confidence=0.99)]
    )

    assert summary.needs_attention is False
    assert queue.items == {}


def test_an_explicit_request_for_a_human_queues_the_case():
    queue = FakeReviewQueue()

    decision = HitlService(queue).route_conversation(
        "CASE-1",
        user_requested_human=True,
        policy_covers_request=True,
        failed_attempts=0,
    )

    assert decision.should_escalate
    assert "explicit_request" in queue.items["CASE-1:escalation"].reason


def test_a_resolvable_conversation_queues_nothing():
    queue = FakeReviewQueue()

    decision = HitlService(queue).route_conversation(
        "CASE-1",
        user_requested_human=False,
        policy_covers_request=True,
        failed_attempts=0,
    )

    assert decision.should_escalate is False
    assert queue.items == {}


def test_resolving_clears_an_item_from_pending():
    queue = FakeReviewQueue()
    service = HitlService(queue)
    service.route_extraction(
        "DOC-1", [FieldConfidence(field="total", value="1200", confidence=0.5)]
    )

    assert len(service.pending()) == 1

    service.resolve(
        "DOC-1:total",
        ReviewDecision(verdict=ReviewVerdict.CORRECTED, corrected_value="1250"),
    )

    assert service.pending() == []
