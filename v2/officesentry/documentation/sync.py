"""Which clients have a record in Hudu or IT Glue, and what becomes of one nobody keeps any more. The writing itself is
in ``work.py``.

Somebody switches a client on after seeing what its record will say. From then on the worker looks after each of the
client's collections, one client at a time, and writes only when the record would say something else, or once a week to
renew its date (``RENEW_AFTER``).

A record left behind (switched off, matched to another company, client deleted) gets one last write from
``documentation_leftovers``: it says when it stopped being updated, or it's emptied. Matching a client to another
company always empties the old record: it's another client's details in the wrong place.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from .. import tasks
from ..db import audit, transaction, utcnow
from . import content, settings

log = logging.getLogger(__name__)

TASK = "documentation"
RENEW_AFTER = timedelta(days=7)
MARK, EMPTY = "mark", "empty"
REPLACING = "replace:"  # in ``sending``, before the fingerprint of the one version that may be written over
# Why a client's record is stopped until a person decides.
RENAMED = "renamed"  # its company isn't called what it was
NO_COMPANY = "no_company"
EDITED, UNMARKED, OTHERS = "edited", "unmarked", "others"
ARCHIVED, MOVED, DELETED, FOUND = "archived", "moved", "deleted", "found"
REPLACE, NEW, AGAIN = "replace", "new", "again"
# What a person may choose for each. Never to write over a record that doesn't say it's ours.
CHOICES = {
    RENAMED: (),  # accept_name
    NO_COMPANY: (AGAIN,),
    EDITED: (REPLACE, NEW, AGAIN),
    OTHERS: (REPLACE, NEW, AGAIN),
    FOUND: (REPLACE, NEW, AGAIN),
    UNMARKED: (NEW, AGAIN),
    ARCHIVED: (NEW, AGAIN),
    MOVED: (NEW, AGAIN),
    DELETED: (NEW,),
}
_SAME = "renamed, and still the same company"
NO_RECORD = dict.fromkeys(
    ("record_id", "record_url", "digest", "seen", "sending", "there", "creating_at", "sent_at", "checked_at", "problem")
    + ("stopped",)
)


def update(conn, tenant_id: int, **values) -> None:
    conn.execute(
        f"UPDATE documentation_clients SET {', '.join(f'{k} = ?' for k in values)} WHERE tenant_id = ?",
        (*values.values(), tenant_id),
    )


def key_of(tenant_id: int) -> str:
    return f"documentation:{tenant_id}"


def leftover_key(leftover_id: int) -> str:
    return f"documentation_leftover:{leftover_id}"


def _running(conn, key: str) -> bool:
    task = tasks.pending(conn, key)
    return task is not None and task["status"] == "running"


def being_written(conn, tenant) -> bool:
    left = left_by(conn, tenant)
    return _running(conn, key_of(tenant["id"])) or (left is not None and _running(conn, leftover_key(left["id"])))


# -- Switching on and off, and matching ----------------------------------------------


class Busy(Exception):
    """The client's record is being written this moment, so nothing about it can change yet."""


def _not_now(conn, tenant) -> None:
    if being_written(conn, tenant):
        raise Busy(f"{tenant['name']}'s record is being written right now. Try again in a minute.")


def switch_on(conn, tenant, by: str) -> None:
    with transaction(conn, immediate=True):
        row = settings.client(conn, tenant["id"])
        if row is None or row["on_at"]:
            return
        _not_now(conn, tenant)
        # Its record's last write isn't wanted any more, if it hasn't gone yet.
        reference = content.reference(settings.install(conn), tenant)
        conn.execute("DELETE FROM documentation_leftovers WHERE reference = ? AND what = ?", (reference, MARK))
        now = {"checked_at": None, "retry_at": None, "attempts": 0}
        if not row["stopped"]:
            now["problem"] = None  # what there was to look at first, after a restore
        update(conn, tenant["id"], on_at=utcnow(), on_by=by, **now)
        audit(conn, by, "documentation_on", tenant["id"], f"{row['company_name']} (#{row['company_id']})")


def switch_off(conn, tenant, by: str, empty: bool = False) -> None:
    """Stop keeping the client's record, and mark it so, or empty it. One that's off already can still be emptied. Its
    match stays."""
    with transaction(conn, immediate=True):
        _not_now(conn, tenant)
        row = settings.client(conn, tenant["id"])
        if row is None or not (row["on_at"] or (empty and row["record_id"])):
            return
        _leave(conn, tenant, row, EMPTY if empty else MARK, by)
        gone = NO_RECORD if empty else {} if row["stopped"] else {"problem": None}
        update(conn, tenant["id"], on_at=None, on_by=None, attempts=0, retry_at=None, **gone)
        audit(conn, by, "documentation_off", tenant["id"], "record emptied" if empty else "last copy left")


def decide(conn, tenant, do: str, by: str) -> bool:
    """What somebody chose for a record that's stopped: ``REPLACE`` what it said when it stopped (if it says something
    else by the time it's written, they're asked again), leave it to them and make a ``NEW`` one, or look at it
    ``AGAIN``. Returns whether that's a choice there is."""
    with transaction(conn, immediate=True):
        row = settings.client(conn, tenant["id"])
        if row is None or not row["on_at"] or do not in CHOICES.get(row["stopped"], ()):
            return False
        # With no digest it's looked at there, even if there's nothing new to say.
        update(conn, tenant["id"], problem=None, stopped=None, digest=None, checked_at=None, retry_at=None, attempts=0)
        if do == REPLACE:
            update(conn, tenant["id"], sending=f"{REPLACING}{row['there']}")
        elif do == NEW:
            ignored = " ".join(filter(None, (row["ignored"], row["record_id"])))
            update(conn, tenant["id"], ignored=ignored, **NO_RECORD)
        elif row["stopped"] == FOUND:
            update(conn, tenant["id"], **NO_RECORD)
        audit(conn, by, "documentation_decided", tenant["id"], f"{row['stopped']}: {do} (record {row['record_id']})")
    return True


def set_company(conn, tenant, company, by: str, empty: bool = False) -> bool:
    """Match a client to a company, or to none. Returns whether anything changed.

    One that's on stays on: its record in the old company is emptied, and then a new one is made in the new company.
    With no company it's switched off, and its last copy is left, marked as no longer updated, or emptied too."""
    with transaction(conn, immediate=True):
        row = settings.client(conn, tenant["id"])
        if company is None:
            if row is None:
                return False
            _not_now(conn, tenant)
            _leave(conn, tenant, row, EMPTY if empty else MARK, by)
            conn.execute("DELETE FROM documentation_clients WHERE tenant_id = ?", (tenant["id"],))
        else:
            if row is not None and row["company_id"] == company["company_id"]:
                return False
            if row is not None:
                _not_now(conn, tenant)
                _leave(conn, tenant, row, EMPTY, by)
                update(conn, tenant["id"], attempts=0, retry_at=None, **NO_RECORD)
            settings.match(conn, tenant["id"], company, by)
        was = f"{row['company_name']} (#{row['company_id']})" if row else "none"
        now = f"{company['name']} (#{company['company_id']})" if company else "none"
        audit(conn, by, "documentation_matched", tenant["id"], f"{was} to {now}")
    return True


def accept_name(conn, tenant, by: str) -> bool:
    """The client's company has another name than when it was matched, and somebody says it's still the right one."""
    with transaction(conn, immediate=True):
        row = settings.client(conn, tenant["id"])
        if row is None or not row["name_now"] or row["name_now"] == row["company_name"]:
            return False
        update(conn, tenant["id"], company_name=row["name_now"], matched_by=by, matched_at=utcnow(), checked_at=None)
        if row["stopped"] == RENAMED:
            update(conn, tenant["id"], stopped=None, problem=None, attempts=0, retry_at=None)
        was, now = (f"{row[k]} (#{row['company_id']})" for k in ("company_name", "name_now"))
        audit(conn, by, "documentation_matched", tenant["id"], f"{was} to {now}: {_SAME}")
    return True


def on_delete(conn, tenant, by: str, empty: bool = False) -> None:
    """The client is being deleted (inside the delete's transaction): its record gets its last write afterwards."""
    row = settings.client(conn, tenant["id"])
    if row is not None:
        _leave(conn, tenant, row, EMPTY if empty else MARK, by)


def disconnect(conn) -> None:
    """Forget the connection, and with it every match and record: none of them means anything to another tool. The
    records stay there as they are."""
    settings.forget_connection(conn)
    conn.execute("DELETE FROM documentation_clients")
    conn.execute("DELETE FROM documentation_leftovers")
    conn.execute("DELETE FROM documentation_emptied")


# -- Records left behind --------------------------------------------------------------


def _leave(conn, tenant, row, what: str, by: str) -> None:
    """Queue the last write for the client's record, if it has one. It may have one whose ID nobody knows, when making
    it was cut off: that's looked up by its reference. A client that's off was marked when it went off."""
    if not (row["record_id"] or row["creating_at"]) or (what == MARK and not row["on_at"]):
        return
    reference = content.reference(settings.install(conn), tenant)
    # What's queued for the same record already. With no ID, that's the one with this reference in this company.
    conn.execute(
        "DELETE FROM documentation_leftovers WHERE record_id = ? OR (? IS NULL AND reference = ? AND company_id = ?)",
        (row["record_id"], row["record_id"], reference, row["company_id"]),
    )
    conn.execute(
        "INSERT INTO documentation_leftovers (record_id, record_url, record_name, company_id, company_name, reference,"
        " seen, sending, what, asked_by, created_at, retry_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["record_id"],
            row["record_url"],
            content.record_name(tenant),
            row["company_id"],
            row["company_name"],
            reference,
            row["seen"],
            row["sending"],
            what,
            by,
            utcnow(),
            utcnow(),
        ),
    )


def leftovers(conn) -> list:
    return conn.execute("SELECT * FROM documentation_leftovers ORDER BY id").fetchall()


def left_by(conn, tenant):
    """The client's own record still waiting for its last write, or None. No new one is made before it's done."""
    # Not settings.install: a page asks this too, and opening one changes nothing.
    reference = content.reference(settings.load(conn)["documentation.install"], tenant)
    sql = "SELECT * FROM documentation_leftovers WHERE reference = ? ORDER BY id LIMIT 1"
    return conn.execute(sql, (reference,)).fetchone()


def dismiss(conn, leftover_id: int, by: str) -> bool:
    row = conn.execute("SELECT * FROM documentation_leftovers WHERE id = ?", (leftover_id,)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM documentation_leftovers WHERE id = ?", (leftover_id,))
    where = f"{row['company_name']} (#{row['company_id']})"
    audit(conn, by, "documentation_leftover_dismissed", detail=f"record {row['record_id']} in {where}")
    return True


def retry_leftover(conn, leftover_id: int) -> bool:
    now = utcnow()
    sql = "UPDATE documentation_leftovers SET retry_at = ?, attempts = 0 WHERE id = ?"
    return conn.execute(sql, (now, leftover_id)).rowcount > 0
