"""Timeline: what happened to the account, for a suspected compromise. Read from ``happenings.py``."""

from __future__ import annotations

from datetime import timedelta

from ... import happenings
from ...happenings import AUDIT_LOG, SOURCES, Found, Happening  # noqa: F401 (the page's tests and finding sheets)
from ...text import plural as _plural
from ..data_reports import Section
from .base import CLOSED, Part, Person, part

TIMELINE_DAYS = 90
TIMELINE_LIMIT = 50


def found(p: Person) -> Found:
    """What happened to the account in the last ``TIMELINE_DAYS`` days, in the reports the reader can open."""
    who = happenings.Who(p.id, frozenset(p.keys))
    return happenings.person(p.snap, p.repeats, who, p.now - timedelta(days=TIMELINE_DAYS), p.end + timedelta(days=1))


def timeline(p: Person) -> list[Happening]:
    """The newest ``TIMELINE_LIMIT`` of those, oldest first."""
    return found(p).events[-TIMELINE_LIMIT:]


@part(95, "timeline", "Timeline")
def timeline_part(p: Person) -> Part:
    result = Part("timeline", "Timeline")
    got = found(p)
    events = p.happened = got.events[-TIMELINE_LIMIT:]
    result.partly = bool(got.unread or got.left_out)
    if p.repeats is None or p.repeats("sign-ins"):
        happenings.name_networks(p.snap.conn, p.snap.tenant["id"], events)
    if not events and got.left_out:
        result.summary, result.empty = "Nothing to show", "Nothing dated in the reports you can open."
    elif not events:
        result.summary, result.empty = "Nothing recorded", f"Nothing dated in the last {TIMELINE_DAYS} days."
    else:
        table = Section("Timeline", ["When", "Area", "What happened"], compare=False)
        for e in events:
            table.add([e.when, e.area, e.text], {"bad": "high", "warn": "medium"}.get(e.tone))
        result.tables = [table]
        result.summary = _plural(len(events), "event")
        result.tone = "bad" if any(e.tone == "bad" for e in events) else None
    result.note = " ".join(s for s in _note(got, len(events)) if s)
    return result


def _note(got: Found, shown: int) -> list[str]:
    """What was looked at to make the list, and what wasn't."""
    cut = len(got.events) - shown
    signed_in = got.counted["sign-ins"]
    return [
        f"Oldest first, the last {TIMELINE_DAYS} days"
        + (f": the newest {shown} events, with {_plural(cut, 'earlier one')} left out." if cut else "."),
        f"Looked at: {', '.join(got.read)}." if got.read else "",
        f"Not read for this client: {', '.join(got.unread)}." if got.unread else "",
        f"Of {_plural(signed_in, 'sign-in')}, only the ones worth a look are listed." if signed_in else "",
        '"Between" two days means that a nightly read noticed it.',
        CLOSED if got.left_out else "",
    ]
