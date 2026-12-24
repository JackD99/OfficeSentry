"""Reading what a PSA answers (``connectwise.py``, ``halopsa.py``): its reasons for refusing, and its lists."""

from __future__ import annotations

from .ticketing import NAME_MAX, TicketError, clean

PAGES = 40  # pages of companies read at most
PAGE_SIZE = 1000


def shortened(reasons) -> str:
    """A PSA's own reasons for refusing, safe to show and store."""
    return clean("; ".join(str(r) for r in reasons if r), 300)


def refused(name: str, status: int, reasons: str) -> TicketError:
    """The error for an answer that isn't a success and has no words of its own."""
    if status == 429:
        return TicketError(f"{name}'s limit on requests was reached (HTTP 429).", retry=True)
    said = f": {reasons}" if reasons else "."
    fault = status >= 500
    brief = f"{name} answered HTTP {status}." if reasons else ""
    return TicketError(f"{name} answered HTTP {status}{said}", retry=fault, unsure=fault, brief=brief)


def rows(data, name: str) -> list[dict]:
    """An answer that should be a list of objects."""
    if not isinstance(data, list):
        raise TicketError(f"{name}'s answer wasn't what its documentation describes.")
    return [r for r in data if isinstance(r, dict)]


def by_reference(found: list[dict], field: str, reference: str, name: str) -> int | None:
    """The ID of the ticket with exactly this reference, from a search for it. Tickets that all have another one, or
    don't say, mean the search didn't look at it, which isn't the same as there being none: raises."""
    for row in found:
        if row.get(field) == reference and isinstance(row.get("id"), int):
            return row["id"]
    if found:
        raise TicketError(f"{name} can't search for a ticket by its reference.")
    return None


def choice(row: dict, id_key: str = "id", default_key: str = "") -> list | None:
    """One choice for a ticket field, [value, label, is_default], or None for a row without a usable ID."""
    value = row.get(id_key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return [value, clean(row.get("name") or value, NAME_MAX), bool(default_key and row.get(default_key))]


def listed(found: list[dict], id_key: str = "id", default_key: str = "") -> list[list]:
    """The choices in ``found``, in its order, each ID once."""
    out: dict[int, list] = {}
    for row in found:
        if made := choice(row, id_key, default_key):
            out.setdefault(made[0], made)
    return list(out.values())
