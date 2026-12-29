"""The bar over a client's Changes tab: one set of dates and one row of choices for everything that happened there.

The parts keep their own addresses and their own access (What changed compares two days, the timeline lists what is
dated, the logs are Microsoft's sign-ins and admin changes), and all of them read the same dates from the address:
``days``, ``from`` and ``to`` (``as_of.span``), or ``months`` for the timeline's own longer periods.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from flask import request, url_for

from ..reports.month_changes import PERIODS
from . import as_of
from .access import can, is_staff

CHANGES, TIMELINE, LOGS = "across.tenant_changes", "timeline.page", "history.activity"
LONGER = ((12, "Last 12 months"), (24, "Last 24 months"))


@dataclass(frozen=True)
class Choice:
    label: str
    href: str
    on: bool = False
    n: int | None = None
    about: str = ""


@dataclass(frozen=True)
class Bar:
    said: str  # the dates shown, in words: "Last 30 days"
    periods: list[Choice]
    since: date
    until: date
    earliest: date | None
    today: date
    action: str  # where the two dates are sent
    kept: list[tuple[str, str]]  # what the form carries beside them
    beside: list[Choice]  # the parts of the tab on other pages, on the same dates


def _back(today: date, months: int) -> date:
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    return date(year, month + 1, min(today.day, 28))


def build(conn, tenant_id: int, page: str, said: str, since: date, until: date, dates: dict, **stays) -> Bar:
    """``page`` is the part shown, ``dates`` the query it was opened with for its period, ``stays`` what its own
    choices add to the address (a kind of entry, by day)."""
    today = datetime.now(UTC).date()
    first = as_of.earliest(conn, tenant_id)

    def href(**query) -> str:
        return url_for(page, tenant_id=tenant_id, **query, **stays)

    periods = [Choice(f"Last {n} days", href(days=n), dates.get("days") == n) for n in PERIODS]
    if page == TIMELINE:
        months = dates.get("months")
        periods += [Choice(label, href(months=n), months == n) for n, label in LONGER]
        periods.append(Choice("Everything kept", href(months="all"), months == "all"))
    else:
        started = dates.get("from") if "to" not in dates else None
        for n, label in LONGER:
            if first and (start := _back(today, n)) > first:
                periods.append(Choice(label, href(**{"from": start.isoformat()}), started == start.isoformat()))
        if first:
            periods.append(Choice("Everything kept", href(**{"from": first.isoformat()}), started == first.isoformat()))
    said = next((p.label for p in periods if p.on), said)
    return Bar(
        said,
        periods,
        since,
        until,
        first,
        today,
        url_for(page, tenant_id=tenant_id),
        [(k, str(v)) for k, v in stays.items()],
        _beside(tenant_id, page, _carried(dates, since)),
    )


def _carried(dates: dict, since: date) -> dict:
    """The same period for the other parts: the timeline's months as the day they start."""
    return {"from": since.isoformat()} if "months" in dates else dict(dates)


def _beside(tenant_id: int, page: str, dates: dict) -> list[Choice]:
    """The parts of the tab that are pages of their own, for whoever may open each."""
    found, own = [], request.full_path.rstrip("?")
    if page != CHANGES and can("reports.changes", tenant_id):
        found.append(Choice("What changed", url_for(CHANGES, tenant_id=tenant_id, **dates)))
    if not is_staff():
        return found
    if can("reports.changes", tenant_id):
        about = "Everything with a day: findings, admin changes, reports sent, notes and collections"
        found.append(
            Choice(
                "Day by day",
                own if page == TIMELINE else url_for(TIMELINE, tenant_id=tenant_id, **dates),
                page == TIMELINE,
                None,
                about,
            )
        )
    if can("reports.activity", tenant_id):
        about = "How far back the sign-in and admin logs go, and what's in them"
        found.append(
            Choice(
                "Sign-in and admin logs",
                own if page == LOGS else url_for(LOGS, tenant_id=tenant_id, **dates),
                page == LOGS,
                None,
                about,
            )
        )
    return found


def timeline_dates(months: int, span) -> dict:
    """The timeline's own dates, as the bar reads them."""
    return span.query if span else {"months": months or "all"}


__all__ = ["CHANGES", "LOGS", "TIMELINE", "Bar", "Choice", "build", "timeline_dates"]
