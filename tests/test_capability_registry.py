"""The capability registry: registration, dispatch, and failure shape.

Hand-written fakes rather than ``Mock``: the assertions here are about what the
registry *does* with a handler's result, and a mock that returns a mock would
let every one of them pass vacuously.
"""

import pytest

from agent_starter_demo.application.agent_service import AgentRunResult
from agent_starter_demo.application.capability_service import (
    ANSWER_QUESTION,
    CapabilityRegistry,
    build_default_registry,
    envelope_from_error,
)
from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilityRequest,
    CapabilitySpec,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
)

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeAgentService:
    """Stands in for AgentService, recording how it was called."""

    def __init__(
        self, answer: str = "42", *, escalated: bool = False, stop_reason: str = ""
    ) -> None:
        self._answer = answer
        self._escalated = escalated
        self._stop_reason = stop_reason
        self.calls: list[tuple[str, str | None]] = []

    def run(self, question: str, *, thread_id: str | None = None) -> AgentRunResult:
        self.calls.append((question, thread_id))
        return AgentRunResult(
            self._answer,
            escalated=self._escalated,
            stop_reason=self._stop_reason,
        )


SEARCH = CapabilitySpec(
    name="search_cards",
    summary="Find cards.",
    required_arguments=("query",),
)


def _registry() -> CapabilityRegistry:
    return CapabilityRegistry(name="trello-agent", version="1.0.0")


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


class TestRegistration:
    def test_a_registered_capability_appears_in_the_manifest(self):
        registry = _registry()
        registry.register(SEARCH, lambda args: ToolResultEnvelope.ok("ok", {}))

        assert registry.manifest().capability_names() == ("search_cards",)

    def test_capabilities_keep_their_registration_order(self):
        registry = _registry()
        for name in ("first", "second", "third"):
            registry.register(
                CapabilitySpec(name=name, summary=name),
                lambda args: ToolResultEnvelope.ok("ok", {}),
            )

        assert registry.manifest().capability_names() == ("first", "second", "third")

    def test_registering_the_same_name_twice_is_refused(self):
        """A silent replacement makes the manifest and the behaviour disagree."""
        registry = _registry()
        registry.register(SEARCH, lambda args: ToolResultEnvelope.ok("ok", {}))

        with pytest.raises(ValueError, match="already registered"):
            registry.register(SEARCH, lambda args: ToolResultEnvelope.ok("no", {}))

    def test_the_decorator_form_registers_and_returns_the_handler(self):
        registry = _registry()

        @registry.capability(
            "create_card", summary="Create a card.", required_arguments=("title",)
        )
        def create_card(arguments):
            return ToolResultEnvelope.ok(f"Created {arguments['title']}.", {})

        assert registry.manifest().capability_names() == ("create_card",)
        assert create_card({"title": "x"}).message == "Created x."

    def test_the_manifest_carries_the_service_identity(self):
        registry = CapabilityRegistry(
            name="trello-agent",
            version="1.2.0",
            description="Trello operations.",
            metadata=(("team", "platform"),),
        )

        manifest = registry.manifest()

        assert manifest.name == "trello-agent"
        assert manifest.version == "1.2.0"
        assert manifest.to_api_dict()["metadata"] == {"team": "platform"}


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


class TestDispatch:
    def test_the_request_reaches_the_matching_handler(self):
        registry = _registry()
        seen: list[dict] = []

        @registry.capability("a", summary="A.")
        def handler_a(arguments):
            seen.append({"handler": "a", **arguments})
            return ToolResultEnvelope.ok("from a", {})

        @registry.capability("b", summary="B.")
        def handler_b(arguments):
            seen.append({"handler": "b", **arguments})
            return ToolResultEnvelope.ok("from b", {})

        result = registry.invoke(CapabilityRequest(capability="b"))

        assert result.message == "from b"
        assert seen == [{"handler": "b"}]

    def test_an_unknown_capability_raises_rather_than_returning_an_envelope(self):
        """Routing failures raise: the request never reached a handler."""
        registry = _registry()

        with pytest.raises(UnknownCapabilityError):
            registry.invoke(CapabilityRequest(capability="nope"))

    def test_a_missing_required_argument_raises_before_the_handler_runs(self):
        registry = _registry()
        ran = []
        registry.register(SEARCH, lambda args: ran.append(args))

        with pytest.raises(CapabilityArgumentError):
            registry.invoke(CapabilityRequest(capability="search_cards"))

        assert ran == []

    def test_a_handler_failure_becomes_a_categorised_envelope(self):
        """Execution failures return: the capability ran and could not finish."""
        registry = _registry()

        @registry.capability("flaky", summary="Flaky.")
        def flaky(arguments):
            raise TimeoutError("upstream timed out")

        result = registry.invoke(CapabilityRequest(capability="flaky"))

        assert result.status is ResultStatus.ERROR
        assert result.error_category is ErrorCategory.TRANSIENT
        assert result.is_retryable is True
        assert result.attempted == "flaky"
        assert "timed out" in result.message

    def test_a_permission_failure_is_not_retryable(self):
        registry = _registry()

        @registry.capability("locked", summary="Locked.")
        def locked(arguments):
            raise PermissionError("no access to that board")

        result = registry.invoke(CapabilityRequest(capability="locked"))

        assert result.error_category is ErrorCategory.PERMISSION
        assert result.is_retryable is False

    def test_an_unclassifiable_failure_defaults_to_business(self):
        registry = _registry()

        @registry.capability("odd", summary="Odd.")
        def odd(arguments):
            raise RuntimeError("something specific to this domain")

        result = registry.invoke(CapabilityRequest(capability="odd"))

        assert result.error_category is ErrorCategory.BUSINESS
        assert result.is_retryable is False

    def test_a_request_id_is_echoed_into_the_failure_detail(self):
        """What makes a call chain across containers traceable."""
        registry = _registry()

        @registry.capability("flaky", summary="Flaky.")
        def flaky(arguments):
            raise TimeoutError("nope")

        result = registry.invoke(
            CapabilityRequest(capability="flaky", request_id="req-7")
        )

        assert result.detail == {"request_id": "req-7"}

    def test_a_handler_returning_the_wrong_type_fails_loudly(self):
        """A bare string would serialise into a response no caller can branch on."""
        registry = _registry()
        registry.register(
            CapabilitySpec(name="sloppy", summary="Sloppy."),
            lambda arguments: "just a string",
        )

        with pytest.raises(TypeError, match="not a ToolResultEnvelope"):
            registry.invoke(CapabilityRequest(capability="sloppy"))

    def test_an_empty_result_is_not_an_error(self):
        registry = _registry()

        @registry.capability("search", summary="Search.", required_arguments=("q",))
        def search(arguments):
            return ToolResultEnvelope.empty("No matches.", attempted=arguments["q"])

        result = registry.invoke(
            CapabilityRequest(capability="search", arguments={"q": "zzz"})
        )

        assert result.status is ResultStatus.EMPTY
        assert result.error_category is None


# ---------------------------------------------------------------------------
# The default capability
# ---------------------------------------------------------------------------


class TestTheDefaultCapability:
    def test_a_fresh_registry_can_already_answer_a_question(self):
        """A cloned template is a working service before anyone writes a handler."""
        service = FakeAgentService("Paris.")
        registry = build_default_registry(service, name="a", version="1.0.0")

        assert registry.manifest().capability_names() == ("answer_question",)

        result = registry.invoke(
            CapabilityRequest(
                capability="answer_question",
                arguments={"question": "Capital of France?"},
            )
        )

        assert result.status is ResultStatus.OK
        assert result.data == {
            "answer": "Paris.",
            "escalated": False,
            "stop_reason": None,
        }

    def test_the_optional_thread_id_reaches_the_use_case(self):
        service = FakeAgentService()
        registry = build_default_registry(service, name="a", version="1.0.0")

        registry.invoke(
            CapabilityRequest(
                capability="answer_question",
                arguments={"question": "Hi", "thread_id": "t-1"},
            )
        )

        assert service.calls == [("Hi", "t-1")]

    def test_an_escalated_run_stays_ok_with_the_flag_in_the_data(self):
        """POST /chat already returns 200 with escalated: true. One process,
        one answer to "is a truncated response an error?" -- it is detectable,
        not an error."""
        service = FakeAgentService(
            "Half an ans", escalated=True, stop_reason="max_tokens"
        )
        registry = build_default_registry(service, name="a", version="1.0.0")

        result = registry.invoke(
            CapabilityRequest(
                capability="answer_question", arguments={"question": "Long one"}
            )
        )

        assert result.status is ResultStatus.OK
        assert result.data["escalated"] is True
        assert result.data["stop_reason"] == "max_tokens"

    def test_the_question_argument_is_required(self):
        service = FakeAgentService()
        registry = build_default_registry(service, name="a", version="1.0.0")

        with pytest.raises(CapabilityArgumentError, match="question"):
            registry.invoke(CapabilityRequest(capability="answer_question"))

        assert service.calls == []

    def test_a_derived_agent_registers_alongside_the_default(self):
        service = FakeAgentService()
        registry = build_default_registry(service, name="trello-agent", version="1.0.0")

        @registry.capability(
            "search_cards", summary="Find cards.", required_arguments=("query",)
        )
        def search_cards(arguments):
            return ToolResultEnvelope.ok("Found 2.", {"count": 2})

        assert registry.manifest().capability_names() == (
            ANSWER_QUESTION.name,
            "search_cards",
        )


# ---------------------------------------------------------------------------
# The shared exception mapping
# ---------------------------------------------------------------------------


class TestEnvelopeFromError:
    def test_a_contract_error_becomes_a_validation_envelope(self):
        envelope = envelope_from_error(
            UnknownCapabilityError("no such thing"), attempted="nope"
        )

        assert envelope.status is ResultStatus.ERROR
        assert envelope.error_category is ErrorCategory.VALIDATION
        assert envelope.is_retryable is False
        assert envelope.attempted == "nope"

    def test_the_default_category_is_overridable_for_network_adapters(self):
        """An adapter wrapping a flaky network passes TRANSIENT."""
        envelope = envelope_from_error(
            RuntimeError("connection reset"),
            attempted="peer",
            default=ErrorCategory.TRANSIENT,
        )

        assert envelope.error_category is ErrorCategory.TRANSIENT
        assert envelope.is_retryable is True

    def test_an_exception_with_no_message_still_says_something_useful(self):
        envelope = envelope_from_error(RuntimeError(), attempted="x")

        assert envelope.message == "RuntimeError"
