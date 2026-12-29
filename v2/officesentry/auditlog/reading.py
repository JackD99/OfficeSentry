"""Reading a client's audit log feed, for the nightly collection (``collectors/audit_activity.py``) and the reads
through the day (``day.py``) alike.

Per content type, the batches Microsoft made available since the last read, newest first, six hours at a time, from the
cursor the sign-in and directory audit logs use (``event_cursors``, source ``activity:<content type>``). Each batch is
downloaded, the records ``operations.py`` keeps are stored and the rest dropped. After every six hours the alerts the
new records call for are kept (``watch.py``) and only then the cursor is saved, so whatever stops a read, the next one
carries on and nothing is lost. Microsoft lists batches for 7 days: anything older that wasn't read (the worker was
down) is ``lost``, and the report says so.

A crash can come between storing records and keeping their alerts, and then the records aren't new any more. So a read
marks the client while it's going (``audit_feeds.reading_since``), and one that finds the mark looks at every record it
reads, stored already or not.

Only one read of a client goes on at a time (``only_one``): two would each save how far they got, over the other's.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from .. import events, extra_data, own_checks
from ..adminlogs import addon_records, entries
from ..backups import database_file
from ..db import transaction
from ..devices import parse_ts
from . import feed, operations, watch
from .ledger import iso

try:
    import fcntl
except ImportError:  # Windows
    import msvcrt

    fcntl = None

log = logging.getLogger(__name__)

SLICE = 6 * 3600  # the feed is listed six hours at a time, and the cursor saved after each
OVERLAP = 15 * 60  # each read lists again from 15 minutes before where the last one stopped
MARGIN = 15 * 60  # Microsoft lists 7 days back; the oldest 15 minutes of that are left alone
EVERY = timedelta(minutes=30)  # between a client's reads by day. Microsoft takes 60 to 90 minutes itself
LOCKS = "reading"  # the folder beside the database with a lock file per client


@contextmanager
def only_one(conn, tenant_id: int, wait: bool = True) -> Iterator[bool]:
    """Hold the client's reading (and the sending of its alerts), or, without ``wait``, say whether it was free. The
    system lets go of it if the worker dies."""
    database = database_file(conn)
    if database is None:
        yield True
        return
    folder = database.parent / LOCKS
    folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder / f"{int(tenant_id)}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        yield _lock(fd, wait)
    finally:
        os.close(fd)


def _lock(fd: int, wait: bool) -> bool:
    """Take the lock on ``fd``, until it's closed. False without ``wait`` when somebody else has it."""
    if fcntl:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    while True:  # Windows can only wait ten seconds by itself
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except PermissionError:
            if not wait:
                return False
            time.sleep(0.1)


def _at(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC)


def _made(listed: dict) -> int | None:
    when = parse_ts(listed.get("contentCreated"))
    return int(when.timestamp()) if when else None


class Reading:
    """One read of a client's feed, across content types. Use it inside ``only_one``."""

    def __init__(
        self,
        conn,
        tenant,
        row,  # its audit_feeds row
        client: feed.FeedClient,
        now: datetime,
        *,
        enough: Callable[[int], bool],  # (batches read): stop here, and leave the rest to the next read
        seen: dict[str, float] | None = None,  # batches read lately, by ID, that needn't be downloaded again
        note: Callable[[str], None] = lambda message: None,
    ):
        base = events.root(conn)
        if base is None:
            raise RuntimeError("The activity history needs the database in a file")
        self.conn, self.tenant_id, self.client, self.now = conn, tenant["id"], client, now
        self.base, self.key = base, events.tenant_key(conn, tenant["id"], create=True)
        self.started = parse_ts(row["started_at"]) or now
        self.enough, self.note = enough, note
        self.watch = watch.Watch(conn, tenant["id"], now)
        self.again = row["reading_since"] is not None  # the last read was cut short
        self.seen = {} if seen is None or self.again else seen
        self.batches = self.kept = self.new = self.dropped = self.expired = self.alerts = 0
        self.stopped_early = False

    def read(self) -> dict[str, events.Coverage]:
        """Read every content type from where the last read stopped, and say how far each has got."""
        extra_data.ensure(self.conn, self.tenant_id, iso(self.now))
        floor = max(
            int((self.now - feed.KEPT_FOR).timestamp()) + MARGIN,
            int(self.started.timestamp()) - MARGIN,
        )
        self.conn.execute(
            "UPDATE audit_feeds SET reading_since = COALESCE(reading_since, ?) WHERE tenant_id = ?",
            (iso(self.now), self.tenant_id),
        )
        covered = {c: self._content_type(c, int(self.now.timestamp()), floor) for c in feed.CONTENT_TYPES}
        self.conn.execute(
            "UPDATE audit_feeds SET reading_since = NULL, read_at = ?, next_read_at = ?, read_error = NULL,"
            " read_failures = 0, refused_since = NULL WHERE tenant_id = ?",
            (iso(self.now), iso(self.now + EVERY), self.tenant_id),
        )
        return covered

    def _content_type(self, content_type: str, now: int, floor: int) -> events.Coverage:
        """Read one content type's batches. On the first read, what the feed made available since it started that
        Microsoft no longer lists is lost, not merely not there."""
        cov = events.coverage(self.conn, self.tenant_id, f"activity:{content_type}")
        first = cov.read_to is None
        events.extend(cov, now, floor, overlap=OVERLAP)
        started = int(self.started.timestamp())
        if first and cov.since is not None and started < cov.since:
            cov.lost = [*cov.lost, [started, cov.since]][: events.MAX_LOST]
        events.save_coverage(self.conn, self.tenant_id, cov)
        while cov.gaps:
            if self.enough(self.batches):
                self.stopped_early = True
                break
            lo, hi = cov.gaps[0]
            start = max(lo, hi - SLICE)
            listed, cut = self.client.content(content_type, _at(start), _at(hi))
            done = {}
            for item in sorted(listed, key=lambda b: str(b.get("contentCreated") or "")):
                name = str(item.get("contentId") or item["contentUri"])
                if name not in self.seen:
                    self._batch(item, name)
                    done[name] = _made(item) or now
            newest = max((m for b in listed if (m := _made(b)) is not None), default=None)
            if cut and newest is not None and newest > start:
                # More batches in six hours than one listing follows: the rest are read next.
                self.note(f"More {content_type} batches than one listing holds; the rest are read next")
                cov.gaps[0] = [newest, hi]
                if start > lo:
                    cov.gaps.insert(1, [lo, start])
            elif start > lo:
                cov.gaps[0] = [lo, start]
            else:
                del cov.gaps[0]
            self.alerts += self.watch.save()
            events.save_coverage(self.conn, self.tenant_id, cov)
            self.seen.update(done)
        return cov

    def _batch(self, listed: dict, name: str) -> None:
        """Download one batch and store what's kept of it."""
        try:
            records = self.client.blob(listed["contentUri"])
        except feed.FeedExpired:
            self.expired += 1
            return
        self.batches += 1
        self._beside(records)
        kept, counted, whole = [], Counter(), {}

        def watch(a: events.Activity) -> None:
            # Told of the record as it was read: whether a rule looks like an intruder's takes more than is stored.
            self.watch(dataclasses.replace(a, record=whole[a.id]))

        for record in records:
            op = operations.operation(record)
            if op is None:
                self.dropped += 1
                continue
            ts = parse_ts(record.get("CreationTime"))
            rid = record.get("Id")
            if ts is None or not isinstance(rid, str) or not rid:
                continue
            who = operations.actor(record)
            if op.counted:
                counted[(ts.strftime("%Y-%m-%d"), who, op.name)] += 1
                continue
            whole[rid] = record
            owner, about = operations.subject(record, op)
            kept.append(
                events.Activity(
                    rid,
                    int(ts.timestamp()),
                    op.name,
                    who,
                    owner,
                    about,
                    str(record.get("ClientIP") or "")[:64],
                    operations.summary(record, op),
                    operations.attention(record, op),
                    operations.stored(record),
                )
            )
        added = events.add_activity(
            self.base,
            self.key,
            kept,
            [(*k, n) for k, n in counted.items()],
            name,
            noted=None if self.again else watch,
        )
        if self.again:
            for a in kept:
                watch(a)
        self.kept += added.rows
        self.new += added.new

    def _beside(self, records: list) -> None:
        """Keep the admin changes the timeline itself leaves out, unless they're switched off for the client. Nothing
        else here knows of them. The client may be switched off meanwhile, so it's asked before and after."""
        store, item = addon_records.STORE, addon_records.ITEM
        since = parse_ts(extra_data.since(self.conn, self.tenant_id, item))
        if since is None:
            return
        found = []
        for record in records:
            if (at := parse_ts(record.get("CreationTime"))) is None or at < since:
                continue
            try:
                e = addon_records.entry(record)
            except Exception as exc:  # its text could hold what was in the record, so only its type is noted
                log.warning("An admin change in the audit log couldn't be read: %s", type(exc).__name__)
                continue
            if e is not None:
                found.append(e)
        if found:
            entries.add(self.base, store, self.key, found)
        if not extra_data.keeps(self.conn, self.tenant_id, item):
            row = extra_data.last_for(self.conn, self.tenant_id)
            if row is None or row["forget_at"] is not None:
                events.delete_log(self.conn, self.tenant_id, store)


def forget_state(conn, tenant_id: int) -> None:
    """The feed was started again: what went wrong with it before is over."""
    conn.execute(
        "UPDATE audit_feeds SET next_read_at = NULL, read_error = NULL, read_failures = 0, refused_since = NULL"
        " WHERE tenant_id = ?",
        (tenant_id,),
    )


def delete_all(conn, tenant_id: int) -> int:
    """Delete everything read from the client's audit log, once no read of it is going on. Returns how many events."""
    with only_one(conn, tenant_id):
        with transaction(conn):
            conn.execute("DELETE FROM audit_alerts WHERE tenant_id = ?", (tenant_id,))
            own_checks.forget_read(conn, tenant_id, ("audit_activity",))
        return events.delete_activity(conn, tenant_id)
