"""The domain-level service contract: capabilities, manifests, invocation input.

These tests are pure — no fakes, no framework, no network. That is the point of
putting the contract in ``domain/``: the shape of what an agent offers can be
asserted exhaustively without starting a server.
"""

import pytest
from pydantic import ValidationError

from agent_starter_demo.domain.service_contract import (
    CapabilityArgumentError,
    CapabilityRequest,
    CapabilitySpec,
    ServiceManifest,
    UnknownCapabilityError,
)
from agent_starter_demo.domain.tools.errors import (
    ErrorCategory,
    ResultStatus,
    ToolResultEnvelope,
    categorise_exception,
)

SEARCH_CARDS = CapabilitySpec(
    name="search_cards",
    summary="Find Trello cards matching a text query.",
    required_arguments=("query",),
    optional_arguments=("board_id",),
)
CREATE_CARD = CapabilitySpec(
    name="create_card",
    summary="Create a card on a board.",
    required_arguments=("board_id", "title"),
)

MANIFEST = ServiceManifest(
    name="trello-agent",
    version="1.0.0",
    description="Trello operations for the agent network.",
    capabilities=(SEARCH_CARDS, CREATE_CARD),
    metadata=(("team", "platform"),),
)


class TestCapabilitySpec:
    def test_the_api_dict_names_the_arguments_a_caller_must_supply(self):
        assert SEARCH_CARDS.to_api_dict() == {
            "name": "search_cards",
            "summary": "Find Trello cards matching a text query.",
            "required_arguments": ["query"],
            "optional_arguments": ["board_id"],
        }

    def test_a_complete_argument_set_validates_silently(self):
        SEARCH_CARDS.validate_arguments({"query": "roadmap", "board_id": "b1"})

    def test_optional_arguments_may_be_omitted(self):
        SEARCH_CARDS.validate_arguments({"query": "roadmap"})

    def test_every_missing_argument_is_named_at_once(self):
        """One round trip to fix a request, not one per missing field."""
        with pytest.raises(CapabilityArgumentError) as caught:
            CREATE_CARD.validate_arguments({})

        message = str(caught.value)
        assert "board_id" in message
        assert "title" in message

    def test_an_undeclared_argument_is_rejected_rather_than_ignored(self):
        with pytest.raises(CapabilityArgumentError, match="unexpected"):
            SEARCH_CARDS.validate_arguments({"query": "roadmap", "colour": "blue"})

    def test_a_capability_with_no_declared_arguments_accepts_an_empty_payload(self):
        CapabilitySpec(name="ping", summary="Ping.").validate_arguments({})


class TestServiceManifest:
    def test_the_three_contract_keys_are_exactly_as_specified(self):
        payload = MANIFEST.to_api_dict()

        assert payload["name"] == "trello-agent"
        assert payload["version"] == "1.0.0"
        assert payload["capabilities"] == ["search_cards", "create_card"]

    def test_declaration_order_is_preserved(self):
        """A manifest is a list, not a set: a reader sees a stable order."""
        assert MANIFEST.capability_names() == ("search_cards", "create_card")

    def test_capability_details_carry_what_a_peer_needs_to_build_a_tool(self):
        details = MANIFEST.to_api_dict()["capability_details"]

        assert [item["name"] for item in details] == ["search_cards", "create_card"]
        assert details[0]["summary"].startswith("Find Trello cards")

    def test_metadata_pairs_render_as_a_json_object(self):
        assert MANIFEST.to_api_dict()["metadata"] == {"team": "platform"}

    def test_a_manifest_is_hashable_because_metadata_is_not_a_dict(self):
        """The reason metadata is a tuple of pairs, asserted rather than argued."""
        assert hash(MANIFEST) == hash(MANIFEST)

    def test_find_returns_the_declared_spec(self):
        assert MANIFEST.find("search_cards") is SEARCH_CARDS

    def test_an_unknown_capability_raises_and_lists_what_is_offered(self):
        with pytest.raises(UnknownCapabilityError) as caught:
            MANIFEST.find("delete_board")

        message = str(caught.value)
        assert "delete_board" in message
        assert "search_cards" in message

    def test_an_empty_manifest_says_so_rather_than_listing_nothing(self):
        empty = ServiceManifest(name="bare-agent", version="0.1.0")

        with pytest.raises(UnknownCapabilityError, match="none"):
            empty.find("anything")


class TestCapabilityRequest:
    def test_arguments_default_to_an_empty_mapping(self):
        request = CapabilityRequest(capability="ping")

        assert request.arguments == {}
        assert request.request_id is None

    def test_an_unknown_field_is_rejected_rather_than_silently_dropped(self):
        """A typo in a request body must fail loudly, not run the wrong thing."""
        with pytest.raises(ValidationError):
            CapabilityRequest(capability="ping", argument={"a": 1})

    def test_a_request_is_frozen(self):
        request = CapabilityRequest(capability="ping")

        with pytest.raises(ValidationError):
            request.capability = "pong"


class TestTheContractErrorsClassifyThemselves:
    """The load-bearing coupling: these errors are ValueErrors on purpose.

    Every adapter turns an exception into an envelope through
    ``categorise_exception``. Because both contract errors subclass
    ``ValueError``, they arrive as VALIDATION with no special case anywhere —
    which is invisible from the contract module and relied on by all three
    transports.
    """

    def test_an_unknown_capability_categorises_as_validation(self):
        error = UnknownCapabilityError("no such capability")

        assert categorise_exception(error) is ErrorCategory.VALIDATION

    def test_a_bad_argument_set_categorises_as_validation(self):
        error = CapabilityArgumentError("missing query")

        assert categorise_exception(error) is ErrorCategory.VALIDATION

    def test_neither_is_retryable(self):
        """Sending the same malformed request again cannot help."""
        envelope = ToolResultEnvelope.failed(
            "bad request",
            category=categorise_exception(CapabilityArgumentError("x")),
            attempted="search_cards",
        )

        assert envelope.is_retryable is False


def test_a_capability_result_renders_as_an_mcp_call_tool_result():
    """The MCP seam, kept honest without taking the dependency.

    An MCP server would be a fourth transport over the same envelope. This
    asserts the payload it would return is already well-formed, so the seam
    cannot rot while it is unimplemented.
    """
    envelope = ToolResultEnvelope.ok("Found 2 cards.", {"cards": ["a", "b"]})

    payload = envelope.to_mcp_payload()

    assert payload["isError"] is False
    assert payload["content"] == [{"type": "text", "text": "Found 2 cards."}]
    assert payload["_meta"]["status"] == ResultStatus.OK.value
    assert payload["_meta"]["data"] == {"cards": ["a", "b"]}


def test_a_failed_capability_renders_as_an_mcp_error():
    envelope = ToolResultEnvelope.failed(
        "Trello is unreachable.",
        category=ErrorCategory.TRANSIENT,
        attempted="search_cards",
        retry_after_seconds=30,
    )

    payload = envelope.to_mcp_payload()

    assert payload["isError"] is True
    assert payload["_meta"]["errorCategory"] == ErrorCategory.TRANSIENT.value
    assert payload["_meta"]["isRetryable"] is True
    assert payload["_meta"]["retryAfterSeconds"] == 30
