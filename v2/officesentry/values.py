"""Reading values whose type can't be taken for granted: what Microsoft sent, and what's stored from it.

Each gives the value when it's the type it should be, and a harmless one otherwise, so odd data can't break a
collector or a report.
"""

from __future__ import annotations


def as_text(value) -> str:
    """Text as it is; "" for anything else."""
    return value if isinstance(value, str) else ""


def text_or_none(value) -> str | None:
    """Text as it is; None for "" and anything else."""
    return value if isinstance(value, str) and value else None


def trimmed(value) -> str:
    """Text without the spaces round it; "" for anything else."""
    return value.strip() if isinstance(value, str) else ""


def trimmed_or_none(value) -> str | None:
    """Text without the spaces round it; None when that leaves nothing, and for anything else."""
    return value.strip() or None if isinstance(value, str) else None


def as_count(value) -> int:
    """A whole number as it is; 0 for anything else, True and False included."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def positive(value) -> int:
    """A whole number above 0 as it is; 0 for anything else, True and False included."""
    return max(as_count(value), 0)


def to_int(value) -> int:
    """A number, or text that holds one, as a whole number; 0 for anything else."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def int_or_none(value) -> int | None:
    """A number, or text that holds one, as a whole number; None for a blank and anything else. For a count or a size
    that can be left out, where 0 would say there's nothing."""
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def sum_or_none(counts) -> int | None:
    """Counts added up, or None when one of them isn't known: the rest would be too low a total."""
    counts = list(counts)
    return None if any(n is None for n in counts) else sum(counts)
