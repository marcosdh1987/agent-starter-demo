"""Unit tests for the stop_reason-driven loop policy."""

import pytest

from agent_starter_demo.domain.orchestration.loop import (
    ITERATION_CAP_ANTIPATTERN,
    LoopAction,
    SafetyValve,
    StopReason,
    next_action,
    normalize_stop_reason,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("tool_calls", StopReason.TOOL_USE),
        ("tool_use", StopReason.TOOL_USE),
        ("function_call", StopReason.TOOL_USE),
        ("stop", StopReason.END_TURN),
        ("end_turn", StopReason.END_TURN),
        ("complete", StopReason.END_TURN),
        ("length", StopReason.MAX_TOKENS),
        ("max_tokens", StopReason.MAX_TOKENS),
        ("model_context_window_exceeded", StopReason.MAX_TOKENS),
        ("stop_sequence", StopReason.STOP_SEQUENCE),
        ("pause_turn", StopReason.PAUSE_TURN),
        ("content_filter", StopReason.REFUSAL),
        ("refusal", StopReason.REFUSAL),
    ],
)
def test_every_provider_spelling_normalizes(raw, expected):
    assert normalize_stop_reason(raw) is expected


@pytest.mark.parametrize("raw", ["TOOL_CALLS", "  End_Turn  ", "Refusal"])
def test_normalization_ignores_case_and_padding(raw):
    assert normalize_stop_reason(raw) is normalize_stop_reason(raw.strip().lower())


@pytest.mark.parametrize("raw", [None, "", "   ", "something-nobody-emits"])
def test_unknown_or_missing_stop_reasons_end_the_turn(raw):
    """An unclassifiable stop must halt the loop, never keep it spinning."""
    assert normalize_stop_reason(raw) is StopReason.END_TURN


def test_next_action_is_total_over_stop_reason():
    """Every member must map, so a new one cannot silently fall through."""
    for reason in StopReason:
        assert isinstance(next_action(reason), LoopAction)


@pytest.mark.parametrize(
    ("reason", "action"),
    [
        (StopReason.TOOL_USE, LoopAction.EXECUTE_TOOLS),
        (StopReason.END_TURN, LoopAction.FINISH),
        (StopReason.STOP_SEQUENCE, LoopAction.FINISH),
        (StopReason.PAUSE_TURN, LoopAction.RESUME),
        (StopReason.MAX_TOKENS, LoopAction.ESCALATE),
        (StopReason.REFUSAL, LoopAction.ESCALATE),
    ],
)
def test_next_action_mapping(reason, action):
    assert next_action(reason) is action


def test_truncation_and_refusal_are_never_reported_as_success():
    """Both end the turn without a usable answer, so neither may FINISH."""
    for reason in (StopReason.MAX_TOKENS, StopReason.REFUSAL):
        assert next_action(reason) is not LoopAction.FINISH


def test_safety_valve_does_not_trip_below_both_bounds():
    valve = SafetyValve(max_tool_calls=10, max_wall_clock_seconds=60.0)
    assert not valve.tripped(tool_calls=9, elapsed_seconds=59.9)


@pytest.mark.parametrize(
    ("tool_calls", "elapsed"),
    [(10, 0.0), (11, 0.0), (0, 60.0), (0, 60.1), (10, 60.0)],
)
def test_safety_valve_trips_at_either_boundary(tool_calls, elapsed):
    valve = SafetyValve(max_tool_calls=10, max_wall_clock_seconds=60.0)
    assert valve.tripped(tool_calls=tool_calls, elapsed_seconds=elapsed)


def test_safety_valve_defaults_are_generous_enough_to_be_a_breaker():
    """Defaults must not be tight enough to double as control flow."""
    valve = SafetyValve()
    assert not valve.tripped(tool_calls=20, elapsed_seconds=120.0)


def test_the_valve_bounds_resumes_too():
    """`pause_turn` hands the turn back to the model, so it needs a bound.

    A provider reporting `pause_turn` every time has no other stopping
    condition -- the loop would run to the graph's recursion limit.
    """
    valve = SafetyValve(max_resumes=3)

    assert not valve.tripped(tool_calls=0, elapsed_seconds=0.0, resumes=2)
    assert valve.tripped(tool_calls=0, elapsed_seconds=0.0, resumes=3)


def test_resumes_default_to_zero_for_callers_that_do_not_track_them():
    """The parameter is optional, so an older caller keeps working."""
    valve = SafetyValve()

    assert not valve.tripped(tool_calls=0, elapsed_seconds=0.0)


def test_the_antipattern_is_documented_in_the_module():
    assert "anti-pattern" in ITERATION_CAP_ANTIPATTERN
    assert "stop_reason" in ITERATION_CAP_ANTIPATTERN
