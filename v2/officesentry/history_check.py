"""Whether a backup's activity history is all there: every month that was backed up, and none missing in between.

The activity history (``events.py``) is a folder of monthly files beside the database, and a backup copies each
beside its own (``backups.mirror_events``). A database that opens says nothing about them: a month can be gone from
the copy, or was gone from the server already when the copy was made, and the copy followed. Two things tell:

* The list the worker made of the files as it copied them (signed, ``backup_copies.signed_events``, or else the
  folder's manifest). A file on it that isn't there, or isn't the one it lists, is ``missing`` or ``changed``: the
  check fails.
* The database, which says how far each client's logs were read (``event_cursors``). A whole month that was read,
  with files for months on both sides of it and none of its own, is ``unexplained``. A very small install can have
  had a month without one event, so that's said, and doesn't fail the check. In the restore drill, though, a copy with
  no history at all, or without the worker's list of it, is ``gone`` when any client's log was read: that is what
  somebody who deleted it from the off-site storage would leave.

``check-backup`` (the restore drill's last step) and every kind of restore use it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import backup_copies, backups, events
from .text import plural

NAMES = {
    "signins": "sign-ins",
    "daily": "daily sign-in summaries",
    "audits": "directory changes",
    "activity": "files and mailbox events",
    "intune": "Intune changes",
    "provisioning": "accounts in other systems",
    "cloudpcs": "Cloud PC changes",
    "adminrecords": "SharePoint and Exchange admin changes",
}
# Stores whose name is also the log's in ``event_cursors``. Not the admin logs': a month without a change is ordinary.
READ = ("signins", "audits")
FILE = re.compile(rf"(?:^|/)({'|'.join(events.STORES)})/(\d{{4}}-\d{{2}})\.db(?:{re.escape(backups.COMPRESSED)})?$")

Month = tuple[str, str]  # (store, "2026-09")


@dataclass
class Found:
    files: int = 0  # months there are files for
    listed: bool = False  # the worker's list of them came with the copy
    missing: tuple[Month, ...] = ()
    changed: tuple[Month, ...] = ()
    unexplained: tuple[Month, ...] = ()
    gone: bool = False  # the drill found none of it, or no list to check it with

    @property
    def problem(self) -> str | None:
        """Why the history isn't whole, or None."""
        if self.gone:
            what = "the worker's list of the activity history" if self.files else "any activity history"
            return (
                f"The off-site copy doesn't have {what}, though the database says Microsoft's logs were read. "
                "If nobody took it out of the backups on purpose, find out who could have deleted it"
            )
        parts = []
        if self.missing:
            parts.append(f"The activity history isn't all there. Missing: {named(self.missing)}")
        if self.changed:
            parts.append(f"Not as they were backed up: {named(self.changed)}")
        return ". ".join(parts) or None

    @property
    def note(self) -> str:
        """What to say about it beside the check's answer."""
        if not self.files and not self.listed:
            return "No activity history came with this copy, so only the database was checked."
        said = f"Activity history: {plural(self.files, 'monthly file')}"
        said += ", all of those backed up." if self.listed and not self.problem else "."
        if self.unexplained:
            said += (
                f" There's nothing for {named(self.unexplained)}, though Microsoft's logs for then were read and the "
                "months around it are there. If your clients weren't silent then, look for it in an older copy."
            )
        return said


def named(months: Iterable[Month]) -> str:
    """ "sign-ins for August and September 2026"-like, short: every month of each kind of history."""
    by_store: dict[str, list[str]] = {}
    for store, month in sorted(months):
        by_store.setdefault(store, []).append(datetime.strptime(month, "%Y-%m").strftime("%B %Y"))
    return "; ".join(f"{NAMES[store]} for {', '.join(when)}" for store, when in by_store.items())


def months_in(names: Iterable[str]) -> set[Month]:
    """The months some file names are for: paths in a folder or in the off-site storage's listing."""
    return {(m[1], m[2]) for name in names if (m := FILE.search(name.strip()))}


def check(conn, copy: Path, cfg, names: Iterable[str] | None = None) -> Found:
    """Look over the history beside the backup ``copy``, whose database is open as ``conn``. ``names`` are the files
    the off-site storage lists, for the drill: it has the list beside the copy, but doesn't fetch every month."""
    folder = copy.parent / backups.EVENTS
    signed = backup_copies.signed_events(copy, cfg)
    listed = months_in(signed or backups._read_manifest(folder))
    there = months_in(names) if names is not None else on_disk(folder)
    changed = set()
    if signed and names is None:
        for store, month in there & listed:
            path = folder / store / f"{month}.db{backups.COMPRESSED}"
            if backups.digest(path) != signed.get(f"{store}/{month}.db"):
                changed.add((store, month))
    unlisted = not listed or signed == {}  # {}: this worker signs its lists, and this one isn't there or isn't its own
    return Found(
        gone=names is not None and (not there or unlisted) and _was_read(conn),
        files=len(there),
        listed=bool(listed),
        missing=tuple(sorted(listed - there)),
        changed=tuple(sorted(changed)),
        unexplained=tuple(sorted(unexplained(conn, there) - listed)),
    )


def not_back(conn, listed: Iterable[str], *folders: Path) -> tuple[Month, ...]:
    """The months of activity history a restored database (``conn``) should have beside it and doesn't: those the
    backup lists, and those its clients' logs were read for, that none of ``folders`` has a file for."""
    there = set().union(*(on_disk(f) for f in folders))
    return tuple(sorted((months_in(listed) - there) | unexplained(conn, there)))


def on_disk(folder: Path) -> set[Month]:
    """The months a history folder has files for, live (``.db``) or in a backup (``.db.gz``)."""
    return months_in(f"{p.parent.name}/{p.name}" for p in folder.glob("*/*.db*")) if folder.is_dir() else set()


def _has_cursors(conn) -> bool:
    """Whether the database is from since the activity history."""
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'event_cursors'").fetchone())


def _was_read(conn) -> bool:
    if not _has_cursors(conn):
        return False
    marks = ", ".join("?" * len(READ))
    rows = conn.execute(f"SELECT tenant_id, source FROM event_cursors WHERE source IN ({marks})", READ).fetchall()
    return any(events.coverage(conn, tenant_id, source).read_to is not None for tenant_id, source in rows)


def unexplained(conn, there: set[Month]) -> set[Month]:
    """Whole months some client's log was read for, with files before and after but none of their own."""
    if not _has_cursors(conn):
        return set()
    out = set()
    for store in READ:
        have = sorted(month for s, month in there if s == store)
        holes = _between(have) - set(have)
        if not holes:
            continue
        for (tenant_id,) in conn.execute("SELECT tenant_id FROM event_cursors WHERE source = ?", (store,)).fetchall():
            cov = events.coverage(conn, tenant_id, store)
            out |= {(store, month) for month in holes if _read_whole(cov, month)}
    return out


def _between(have: list[str]) -> set[str]:
    if not have:
        return set()
    (year, month), last, out = map(int, have[0].split("-")), have[-1], set()
    while (name := f"{year:04}-{month:02}") < last:
        out.add(name)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def _read_whole(cov: events.Coverage, month: str) -> bool:
    year, number = map(int, month.split("-"))
    start = int(datetime(year, number, 1, tzinfo=UTC).timestamp())
    end = int(datetime(year + number // 12, number % 12 + 1, 1, tzinfo=UTC).timestamp())
    if cov.since is None or cov.read_to is None or cov.since > start or cov.read_to < end:
        return False
    return not any(lo < end and hi > start for lo, hi in (*cov.gaps, *cov.lost))
