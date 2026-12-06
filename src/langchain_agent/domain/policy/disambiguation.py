"""Ambiguous lookups: ask for another identifier rather than guessing.

When a customer lookup returns three people named J. Smith, picking the most
recent one is a coin flip dressed as a decision — and the cost of being wrong is
acting on a stranger's account. The correct move is to ask for one more
identifier, naming which ones would settle it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def needs_more_identifiers(match_count: int, *, expected: int = 1) -> bool:
    """Whether a lookup was too ambiguous to act on.

    Raises:
        ValueError: if ``match_count`` is negative or ``expected`` < 1.
    """
    if match_count < 0:
        raise ValueError(f"match_count cannot be {match_count}.")
    if expected < 1:
        raise ValueError(f"expected must be at least 1, got {expected}.")
    return match_count > expected


def request_identifiers(field_names: Sequence[str], match_count: int) -> str:
    """Compose the question that would narrow the result.

    Raises:
        ValueError: if no candidate fields are offered.
    """
    if not field_names:
        raise ValueError("Asking for more identifiers requires at least one field.")

    fields = list(field_names)
    if len(fields) == 1:
        joined = fields[0]
    else:
        joined = f"{', '.join(fields[:-1])} or {fields[-1]}"
    return (
        f"I found {match_count} matching records. "
        f"Could you provide your {joined} so I can identify the right one?"
    )


__all__ = ["needs_more_identifiers", "request_identifiers"]
