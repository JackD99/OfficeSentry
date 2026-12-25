"""Which of a client's reports have nothing to say, so its menus keep them in one closed line at the end.

A report is only put there for one of two reasons, and each has to be shown to be true:

* ``LICENCE``: its builder said that a missing licence is why it's empty, by giving ``NoLicence`` as the reason
  (``report.unavailable``). Any other reason (not collected yet, refused, waiting for the client's approval, broken)
  keeps the report in view, marked as not read. So does a licence the client is known to hold: then something else is
  wrong.
* ``EMPTY``: every table is empty, everything it needed was read, and it's one of ``THINGS``: a report about something
  a client may simply not have, such as administrative units.

**An empty report that isn't in** ``THINGS`` **stays in view**, because there "none" is the answer somebody opens it
for: no risky users, no mailbox forwarding outside, no guests. It's also why a new report stays in view until somebody
adds it here. Add one only when nobody would open it to be reassured, or to find out that something should be set up
(access reviews with none set up says to start some).

``judge`` decides for one report as it's built, and its row in ``summary_cache`` holds the result (``rollups``). The
worker then keeps each client's places in one row (``keep``), which also remembers what was put away, so a report that
gets something to show is marked as new for ``NEW_DAYS``. ``places`` reads them back, and never trusts one judged on an
earlier reading: from the moment a data source is read again, or fails, until the worker has looked at it, the report
is in view.

This only arranges lists. Every report still opens from a link, a search, a favourite or a saved view, and nothing here
says who may open one (``web/set_aside.py`` asks that first).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .. import capabilities, store
from ..db import utcnow

log = logging.getLogger(__name__)

KIND = "places"  # the summary_cache kind
NEW_DAYS = 14  # how long a report that came back says so

SHOWS = "shows"  # it has something to say, "none" among them
UNSURE = "unsure"  # it's empty, but part of what it needs is missing: in view, and never called new
UNREAD = "unread"  # it couldn't be built, for any reason but a licence
LICENCE = "licence"
EMPTY = "empty"
ASIDE = (LICENCE, EMPTY)


class NoLicence(str):
    """Why a report has nothing to show, when that's a licence the client doesn't have. It reads as any other text."""

    __slots__ = ()


@dataclass(frozen=True)
class Thing:
    none: str  # said beside the report when there are none
    needs: str = ""  # the licence they come with, where the report can be empty for want of it (capabilities.py)


THINGS: dict[str, Thing] = {
    "admin-units": Thing("No administrative units"),
    "cloud-pcs": Thing("No Cloud PCs"),
    "distribution-lists": Thing("No distribution lists"),
    "mobile-devices": Thing("No phones or tablets sync mail"),
    "phone-calls": Thing("No calls"),
    "phone-numbers": Thing("No phone numbers"),
    "pim-activations": Thing("No role activations", needs="entra_p2"),
    "teams": Thing("No teams"),
}


def judge(report) -> str:
    """Where a report just built belongs. ``report`` is a whole ``DataReport``, of the latest data."""
    caps = _capabilities(report.tenant)
    if report.unavailable:
        held = any(caps.get(flag) for flag in capabilities.report_needs(report.key)[0])
        return LICENCE if isinstance(report.unavailable, NoLicence) and not held else UNREAD
    thing = THINGS.get(report.key)
    if thing is None or any(s.rows for s in report.sections):
        return SHOWS
    if report.gaps or report.notice or any(state != "read" for state in report.parts.values()):
        return UNSURE
    return LICENCE if thing.needs and caps.get(thing.needs) is False else EMPTY


def _capabilities(tenant) -> dict:
    try:
        return store.tenant_capabilities(tenant)
    except (KeyError, IndexError, TypeError, ValueError):  # a client without them, or not readable
        return {}


def source(key: str) -> str:
    """The data source a report is about: the first it's declared with (``capabilities.report_needs``)."""
    from .registry import DECLARED

    return next(iter(DECLARED[key].collectors), "")


@dataclass(frozen=True)
class Place:
    state: str
    since: str = ""  # the day a report that had nothing to say got something, while that's news


# -- Kept for each client ----------------------------------------------------------------------------


def _stored(conn, tenant_id: int) -> dict:
    row = conn.execute("SELECT data FROM summary_cache WHERE tenant_id = ? AND kind = ?", (tenant_id, KIND)).fetchone()
    return json.loads(row["data"]) if row else {}


def keep(conn, tenant, judged: dict[str, str], runs: dict, now: datetime | None = None) -> None:
    """Store where each report belongs, given what ``judge`` said of it and the ``runs`` (``TenantSnapshot.runs``) it
    was built from."""
    today = f"{now or datetime.now(UTC):%Y-%m-%d}"
    before, out = _stored(conn, tenant["id"]), {}
    for key, state in judged.items():
        old, run = before.get(key, {}), runs.get(source(key))
        entry = {"state": state, "run": run["id"] if run is not None else None}
        if state in ASIDE or (old.get("away") and state != SHOWS):
            entry["away"] = True  # until it has something to say: a night it couldn't be read doesn't count
        elif old.get("away"):
            entry["since"] = today
        elif old.get("since"):
            entry["since"] = old["since"]
        out[key] = entry
    try:
        conn.execute(
            "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, '', ?, ?)"
            " ON CONFLICT(tenant_id, kind) DO UPDATE SET data = excluded.data, built_at = excluded.built_at",
            (tenant["id"], KIND, json.dumps(out), utcnow()),
        )
    except sqlite3.OperationalError:  # busy: the last ones stay, and only those still true are used
        log.warning("Couldn't store where the reports of tenant %s belong", tenant["id"], exc_info=True)


def places(conn, tenant_id: int, now: datetime | None = None) -> dict[str, Place]:
    """Report key: where it belongs on this client now. One that isn't here is in view, with nothing to say of it."""
    from .registry import DECLARED

    stored = _stored(conn, tenant_id)
    if not stored:
        return {}
    last = {
        r["collector"]: r
        for r in conn.execute(store.latest_runs_sql("finished_at IS NOT NULL"), {"tenant": tenant_id}).fetchall()
    }
    if not last:  # nothing read yet, which the page says of all of them at once
        return {}
    news = f"{(now or datetime.now(UTC)) - timedelta(days=NEW_DAYS):%Y-%m-%d}"
    out = {}
    for key, entry in stored.items():
        if key not in DECLARED:
            continue
        state, run = entry["state"], last.get(source(key))
        if state in ASIDE and (run["id"] if run is not None else None) != entry["run"]:
            if run is None or run["status"] != "failed":
                continue  # read again since: the worker is about to look at it
            state = UNREAD
        since = entry.get("since", "")
        out[key] = Place(state, since if state == SHOWS and since > news else "")
    return out
