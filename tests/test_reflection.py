"""Unit tests for the reflection policy.

Pure domain: no LangGraph, no LLM, no config. Every case here used to require
building a compiled graph and mocking a chat model to reach.
"""

from __future__ import annotations

import pytest

from agent_starter_demo.domain.reflection import (
    ReflectionVerdict,
    build_feedback,
    parse_verdict,
    should_stop,
)


class TestParseVerdict:
    @pytest.mark.parametrize(
        "raw",
        ["DONE", "done", "  DONE  ", "Done.", "DONE - the answer is complete"],
    )
    def test_recognises_done_in_any_casing_or_padding(self, raw):
        assert parse_verdict(raw) is ReflectionVerdict.DONE

    @pytest.mark.parametrize(
        "raw",
        [
            "CONTINUE: add a source",
            "continue",
            "The answer is nearly done",  # 'done' but not a DONE verdict
            "Not done yet",
        ],
    )
    def test_anything_else_means_continue(self, raw):
        """Erring towards another turn is safe: the iteration cap bounds it."""
        assert parse_verdict(raw) is ReflectionVerdict.CONTINUE

    @pytest.mark.parametrize("raw", ["", "   ", "\n\t "])
    def test_a_critic_that_said_nothing_is_not_a_request_to_continue(self, raw):
        """Silence is its own verdict; another turn cannot act on it.

        Reasoning models return empty content here often enough to matter --
        measured on LM Studio, `finish_reason: stop` with one completion token
        and no text. Reading that as CONTINUE spends the remaining budget
        asking the model to improve on feedback that was never given.
        """
        assert parse_verdict(raw) is ReflectionVerdict.EMPTY

    def test_an_empty_verdict_is_not_a_verdict_of_done(self):
        """The answer may well be poor; the critic simply did not say."""
        assert ReflectionVerdict.EMPTY is not ReflectionVerdict.DONE


class TestBuildFeedback:
    def test_embeds_the_critique(self):
        assert "add a source" in build_feedback("CONTINUE: add a source")

    def test_strips_surrounding_whitespace(self):
        assert build_feedback("  needs work  ").endswith("needs work")

    @pytest.mark.parametrize("raw", ["", "   "])
    def test_refuses_to_build_an_instruction_with_no_feedback_in_it(self, raw):
        """ "...based on this feedback:" with nothing after it is not an instruction.

        The next turn reads it as a malformed prompt and spends itself asking
        what the feedback was, which is exactly the loop this guard breaks.
        """
        with pytest.raises(ValueError, match="not feedback"):
            build_feedback(raw)


class TestShouldStop:
    def test_stops_on_a_done_verdict(self):
        assert should_stop(ReflectionVerdict.DONE, iteration=0, max_iterations=5)

    def test_accepts_a_bare_string_verdict(self):
        """Callers holding a serialized state value need not convert first."""
        assert should_stop("DONE", iteration=0, max_iterations=5)

    def test_continues_while_the_budget_lasts(self):
        assert not should_stop(
            ReflectionVerdict.CONTINUE, iteration=1, max_iterations=3
        )

    def test_stops_when_the_budget_is_exactly_spent(self):
        assert should_stop(ReflectionVerdict.CONTINUE, iteration=3, max_iterations=3)

    def test_stops_when_the_budget_is_overrun(self):
        assert should_stop(ReflectionVerdict.CONTINUE, iteration=9, max_iterations=3)

    def test_a_zero_budget_stops_immediately(self):
        assert should_stop(ReflectionVerdict.CONTINUE, iteration=0, max_iterations=0)

    def test_an_unrecognised_verdict_does_not_stop_early(self):
        assert not should_stop("", iteration=0, max_iterations=3)

    def test_stops_when_the_critic_produced_nothing_to_act_on(self):
        """EMPTY ends the loop; there is no feedback for another turn to use."""
        assert should_stop(ReflectionVerdict.EMPTY, iteration=0, max_iterations=5)

    def test_the_empty_verdict_is_distinct_from_the_unset_state_value(self):
        """``reflection_notes`` starts as "", meaning the critic has not run.

        Both are falsy strings and they must not be conflated: one stops the
        loop, the other must let it start.
        """
        assert should_stop("EMPTY", iteration=0, max_iterations=3)
        assert not should_stop("", iteration=0, max_iterations=3)
