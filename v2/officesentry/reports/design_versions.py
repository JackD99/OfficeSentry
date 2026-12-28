"""The earlier versions of a custom report (``reports/designs.py``), so a change nobody wanted can be taken back days
later, not only with Undo while the editor is open.

The editor saves after every change, which would be hundreds of versions of one afternoon. So a version is a stretch
of editing: one person's saves go into the same version until ``STRETCH`` has passed since it began, somebody else
saves, or somebody gives it a name. The newest version is always the report as it is now.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ..db import utcnow

STRETCH = timedelta(minutes=30)
KEPT = 40  # versions without a name; named ones stay until the report goes
LABEL_MAX = 80


def _time(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _insert(conn, design_id: int, name: str, settings: str, blocks: str, user: str | None, at: str) -> int:
    return conn.execute(
        "INSERT INTO report_design_versions (design_id, name, settings, blocks, saved_by, started_at, saved_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (design_id, name, settings, blocks, user, at, at),
    ).lastrowid


def newest(conn, design_id: int):
    return conn.execute(
        "SELECT * FROM report_design_versions WHERE design_id = ? ORDER BY id DESC LIMIT 1", (design_id,)
    ).fetchone()


def keep(conn, before, after, user: str | None, apart: bool = False) -> None:
    """Keeps a save: ``before`` and ``after`` are the report's row on each side of it. ``apart`` starts a version of its
    own whatever came before (going back to an earlier one)."""
    now = utcnow()
    last = newest(conn, after["id"])
    if last is None:  # made before versions were kept, or never changed since: how it was is the first one
        was_by, was_at = before["updated_by"] or before["created_by"], before["updated_at"] or before["created_at"]
        _insert(conn, before["id"], before["name"], before["settings"], before["blocks"], was_by, was_at)
        last = newest(conn, after["id"])
    same = (last["name"], last["settings"], last["blocks"]) == (after["name"], after["settings"], after["blocks"])
    if same:
        return
    goes_on = last["saved_by"] == user and not last["label"] and _time(now) - _time(last["started_at"]) < STRETCH
    if goes_on and not apart:
        conn.execute(
            "UPDATE report_design_versions SET name = ?, settings = ?, blocks = ?, saved_at = ? WHERE id = ?",
            (after["name"], after["settings"], after["blocks"], now, last["id"]),
        )
        return
    _insert(conn, after["id"], after["name"], after["settings"], after["blocks"], user, now)
    conn.execute(
        "DELETE FROM report_design_versions WHERE design_id = ? AND label = '' AND id NOT IN"
        " (SELECT id FROM report_design_versions WHERE design_id = ? AND label = '' ORDER BY id DESC LIMIT ?)",
        (after["id"], after["id"], KEPT),
    )


def of(conn, row) -> list:
    """The report's versions, newest first. One nobody has changed since versions were kept has none yet."""
    return conn.execute(
        "SELECT * FROM report_design_versions WHERE design_id = ? ORDER BY id DESC", (row["id"],)
    ).fetchall()


def get(conn, design_id: int, version_id: int):
    """One version, only as a version of that report."""
    return conn.execute(
        "SELECT * FROM report_design_versions WHERE id = ? AND design_id = ?", (version_id, design_id)
    ).fetchone()


def name_it(conn, row, version_id: int | None, label: str, user: str | None) -> bool:
    """Gives a version a name, or takes it away (""). No ``version_id`` is the report as it is now, which is kept as a
    version first if it has none."""
    if version_id is None:
        last = newest(conn, row["id"])
        version_id = (
            last["id"]
            if last
            else _insert(conn, row["id"], row["name"], row["settings"], row["blocks"], user, utcnow())
        )
    done = conn.execute(
        "UPDATE report_design_versions SET label = ? WHERE id = ? AND design_id = ?",
        (label.strip()[:LABEL_MAX], version_id, row["id"]),
    )
    return done.rowcount == 1
