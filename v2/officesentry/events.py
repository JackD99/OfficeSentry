"""Activity history: sign-ins and directory audit events kept for months or years, not Microsoft's 30 days.

Where it lives
  ``<data dir>/events/<store>/<YYYY-MM>.db``: one SQLite file per store and calendar month (UTC), outside
  the main database, so the main file and its nightly backups don't grow with the logs, a closed month
  never changes again, and dropping a month is deleting a file. The stores:

  * ``signins``: every sign-in the sign-in log returned, one row each;
  * ``daily``: per tenant, account, day, app and country: successes, failures, MFA, first and last time
    and the top addresses, rebuilt from the raw rows of each day a run touched, and kept much longer;
  * ``audits``: every directory audit event, its full text compressed;
  * ``activity``: the audit log's records (``auditlog/``): the file, sharing and mailbox events it keeps,
    one row each with its full text compressed, and OneDrive sync traffic counted per person and day
    (``activity_count``, one row per batch Microsoft delivered it in, so reading a batch twice counts it once);
  * ``intune``, ``provisioning`` and ``cloudpcs``: who changed what in Intune, in the systems Entra creates accounts in,
    and on Cloud PCs; and ``adminrecords``: admin changes from the add-on's log beyond ``activity``'s. Only for clients
    who have been told (``extra_data.py``), cleaned before they're written, and all laid out alike (``adminlogs/``).

  A sign-in's ``ca`` label holds its Conditional Access result and, on lines after it, which policies applied and how
  each came out (``policy_results.py``): sign-ins share a few hundred combinations, so it costs next to nothing, and
  the files are laid out as before for an older version put back by a rollback.

  What Microsoft says about a sign-in's session, device, browser and network (``SIGNIN_DETAILS``) is in a table beside,
  ``signin_more``, one row for each sign-in it was asked about: an older version goes on writing to ``signin``, and a
  month from before 2.15 opens as it is. It's kept as long as its sign-in and deleted with it. Ask for it with
  ``signins_between(..., details=True)``; nothing else reads it.

  Rows are keyed ``(tenant, time, id)`` in ``WITHOUT ROWID`` tables and written with ``INSERT OR IGNORE``, so
  reading the same event twice stores it once. What Microsoft settles on after a sign-in is first listed
  (whether MFA was used, its risk) is brought up to date when it's read again (``_settle``). Repeated text
  (names, apps, places) goes in a small per-tenant ``label`` table. ``tenant`` is the tenant's key in
  ``event_tenants`` (never reused, unlike ``tenants.id``) and every read filters on it, so one tenant's events
  never show under another.

How collection works (``ingest``)
  ``event_cursors`` says how far each tenant's log has been read: everything from ``since`` to
  ``read_to`` except its ``gaps``. Each run adds ``[read_to - OVERLAP, now]`` as the newest gap (Microsoft
  adds some events late, and re-reading a few hours costs little since duplicates are ignored), then reads
  the gaps newest first, each newest first. After every page the gap shrinks to what is still unread and
  the cursor is saved, after the page's events are, so a run that stops for any reason (a crash, the
  worker restarting, Microsoft timing out, the per-run page budget) loses nothing and the next run carries
  on from there. A range that times out is read again a day at a time; a day that still times out stays a
  gap; after the deadline the rest waits for the next run. The first run reads back as far as Microsoft
  keeps the log. A gap older than that is gone for good: it moves to ``lost``, which pages show.

Retention, deletion and backups are in ``retention.py``, ``lifecycle.py`` and ``backups.py``; the
helpers they use are at the bottom of this file.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sqlite3
import time
import uuid
import zlib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import plainfile, policy_results, signins
from .backups import database_file
from .db import is_locked, transaction
from .devices import parse_ts
from .graph import GraphError, LicenseRequired, PermissionMissing, is_transient

log = logging.getLogger(__name__)

ADMIN_STORES = ("intune", "provisioning", "cloudpcs", "adminrecords")  # ``adminlogs/entries.py`` reads and writes them
STORES = ("signins", "daily", "audits", "activity", *ADMIN_STORES)
TABLE = {
    "signins": "signin",
    "daily": "daily",
    "audits": "audit",
    "activity": "activity",
    **dict.fromkeys(ADMIN_STORES, "entry"),
}
# A table beside a store's own that also holds tenants' rows, by ``tenant`` and ``day``.
COUNTS = {"activity": "activity_count"}
# A table beside a store's own with more about some of its rows, by the same key. Older files don't have it.
MORE = {"signins": "signin_more"}
DAY = 86400
OVERLAP = 6 * 3600  # each run re-reads the last six hours: Microsoft can add an event an hour or two late
SLICE = DAY  # a range that times out is read again a day at a time
MAX_LOST = 20  # lost ranges remembered per log
LAST_KEY = "events.last_key"  # settings: the highest key of a database that a restore replaced
MONTH = re.compile(r"^\d{4}-\d{2}$")


def clock() -> datetime:
    """Now, in UTC. Tests replaying fixed data set it to when the data was recorded."""
    return datetime.now(UTC)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(value) -> int | None:
    dt = parse_ts(value)
    return int(dt.timestamp()) if dt else None


def _month(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m")


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d")


def _month_bounds(month: str) -> tuple[int, int]:
    """First second of the month and first second of the next one."""
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return int(start.timestamp()), int(nxt.timestamp())


def _months(start: int, end: int) -> list[str]:
    """Every month from the one holding ``start`` to the one holding ``end``, newest first."""
    out, month = [], _month(end)
    first = _month(max(start, 0))
    while month >= first:
        out.append(month)
        month = _month(_month_bounds(month)[0] - 1)
    return out


# -- Files ----------------------------------------------------------------------------------------

_LABEL = (
    "CREATE TABLE IF NOT EXISTS label (id INTEGER PRIMARY KEY, tenant INTEGER NOT NULL, value TEXT NOT NULL,"
    " UNIQUE (tenant, value))"
)
SCHEMA = {
    "signins": (
        _LABEL,
        """CREATE TABLE IF NOT EXISTS signin (
        tenant INTEGER NOT NULL, ts INTEGER NOT NULL, id NOT NULL,
        user INTEGER NOT NULL, user_id INTEGER NOT NULL, name INTEGER NOT NULL,
        app INTEGER NOT NULL, app_id INTEGER NOT NULL, client INTEGER NOT NULL, ip TEXT,
        country INTEGER NOT NULL, city INTEGER NOT NULL, os INTEGER NOT NULL,
        code INTEGER NOT NULL, reason INTEGER NOT NULL, mfa INTEGER, ca INTEGER NOT NULL,
        risk INTEGER NOT NULL, risk_state INTEGER NOT NULL, risk_detail INTEGER NOT NULL, risk_types TEXT,
        interactive INTEGER NOT NULL,
        PRIMARY KEY (tenant, ts, id)) WITHOUT ROWID""",
        # told: 0 when Microsoft refused SIGNIN_DETAILS and only the device is known. 1 when it answered but nothing
        # says whose the thing signed in to was, as for every sign-in stored before 2.22. Else HERE or ELSEWHERE.
        """CREATE TABLE IF NOT EXISTS signin_more (
        tenant INTEGER NOT NULL, ts INTEGER NOT NULL, id NOT NULL,
        told INTEGER NOT NULL, session, correlation, token, network INTEGER, agent INTEGER NOT NULL,
        protocol INTEGER NOT NULL, transfer INTEGER NOT NULL,
        device INTEGER NOT NULL, managed INTEGER, compliant INTEGER,
        PRIMARY KEY (tenant, ts, id)) WITHOUT ROWID""",
    ),
    "daily": (
        _LABEL,
        """CREATE TABLE IF NOT EXISTS daily (
        tenant INTEGER NOT NULL, day TEXT NOT NULL, user INTEGER NOT NULL, app INTEGER NOT NULL,
        country INTEGER NOT NULL, user_id INTEGER NOT NULL,
        succeeded INTEGER NOT NULL, failed INTEGER NOT NULL, interrupted INTEGER NOT NULL,
        mfa INTEGER NOT NULL, single_factor INTEGER NOT NULL, first_ts INTEGER NOT NULL, last_ts INTEGER NOT NULL,
        ips TEXT NOT NULL,
        PRIMARY KEY (tenant, day, user, app, country)) WITHOUT ROWID""",
    ),
    "audits": (
        _LABEL,
        """CREATE TABLE IF NOT EXISTS audit (
        tenant INTEGER NOT NULL, ts INTEGER NOT NULL, id NOT NULL,
        category INTEGER NOT NULL, activity INTEGER NOT NULL, result INTEGER NOT NULL,
        initiator INTEGER NOT NULL, target INTEGER NOT NULL, detail BLOB NOT NULL,
        PRIMARY KEY (tenant, ts, id)) WITHOUT ROWID""",
    ),
    "activity": (
        _LABEL,
        """CREATE TABLE IF NOT EXISTS activity (
        tenant INTEGER NOT NULL, ts INTEGER NOT NULL, id NOT NULL,
        operation INTEGER NOT NULL, actor INTEGER NOT NULL, owner INTEGER NOT NULL, object TEXT NOT NULL,
        ip TEXT, summary TEXT NOT NULL, attention TEXT NOT NULL, detail BLOB NOT NULL,
        PRIMARY KEY (tenant, ts, id)) WITHOUT ROWID""",
        """CREATE TABLE IF NOT EXISTS activity_count (
        tenant INTEGER NOT NULL, day TEXT NOT NULL, actor INTEGER NOT NULL, operation INTEGER NOT NULL,
        batch TEXT NOT NULL, n INTEGER NOT NULL,
        PRIMARY KEY (tenant, day, actor, operation, batch)) WITHOUT ROWID""",
    ),
    **dict.fromkeys(
        ADMIN_STORES,
        (
            _LABEL,
            """CREATE TABLE IF NOT EXISTS entry (
        tenant INTEGER NOT NULL, ts INTEGER NOT NULL, id NOT NULL,
        area INTEGER NOT NULL, action INTEGER NOT NULL, result INTEGER NOT NULL,
        who INTEGER NOT NULL, target INTEGER NOT NULL, detail BLOB NOT NULL,
        PRIMARY KEY (tenant, ts, id)) WITHOUT ROWID""",
        ),
    ),
}


def root(conn) -> Path | None:
    """The event folder beside the database file, or None for an in-memory database."""
    db = database_file(conn)
    return db.parent / "events" if db else None


def _path(base: Path, store: str, month: str) -> Path:
    return base / store / f"{month}.db"


def months(base: Path | None, store: str) -> list[str]:
    """The months a store has a file for, oldest first."""
    folder = base / store if base else None
    if folder is None or not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.db") if MONTH.match(p.stem))


@contextmanager
def _open(path: Path, store: str, create: bool = False) -> Iterator[sqlite3.Connection | None]:
    """A connection to one month file (None when it doesn't exist and ``create`` is false)."""
    if not path.exists():
        if not create:
            yield None
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(plainfile.plain(path, os.O_CREAT | os.O_WRONLY))
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        db.execute("PRAGMA busy_timeout = 30000")
        if create:
            _write_ahead(db)
            for sql in SCHEMA[store]:
                db.execute(sql)
        elif not db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (TABLE[store],)).fetchone():
            yield None  # created but never written: nothing to read
            return
        db.execute("PRAGMA secure_delete = FAST")
        yield db
    finally:
        db.close()


def _has(db: sqlite3.Connection, table: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _beside(db: sqlite3.Connection, store: str) -> tuple[str, ...]:
    """The table with more about a store's rows, if this file has it."""
    return tuple(t for t in (MORE.get(store),) if t and _has(db, t))


def _write_ahead(db: sqlite3.Connection) -> None:
    """Let the portal read the file while the worker writes. Turning that on in a new month's file is refused at
    once, whatever the busy timeout, while another thread has the file open, so it's tried again for a while."""
    deadline = time.monotonic() + 30
    while True:
        try:
            db.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if not is_locked(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def _remove(path: Path) -> None:
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        p.unlink(missing_ok=True)


class _Labels:
    """Text to its id in a file's label table, for one tenant."""

    def __init__(self, db: sqlite3.Connection, tenant: int):
        self.db, self.tenant, self.cache = db, tenant, {}

    def __call__(self, value) -> int:
        text = value if isinstance(value, str) else ("" if value is None else str(value))
        found = self.cache.get(text)
        if found is None:
            self.db.execute("INSERT OR IGNORE INTO label (tenant, value) VALUES (?, ?)", (self.tenant, text))
            found = self.cache[text] = self.db.execute(
                "SELECT id FROM label WHERE tenant = ? AND value = ?", (self.tenant, text)
            ).fetchone()[0]
        return found


def _names(db: sqlite3.Connection, tenant: int) -> dict[int, str]:
    return dict(db.execute("SELECT id, value FROM label WHERE tenant = ?", (tenant,)).fetchall())


def _pack_id(value: str):
    """GUIDs as 16 bytes; anything else (directory audit ids) as text."""
    try:
        return uuid.UUID(value).bytes
    except ValueError:
        return value


def _unpack_id(value) -> str:
    if isinstance(value, bytes) and len(value) == 16:  # as uuid.UUID spells it, which takes three times as long
        h = value.hex()
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
    return str(value)


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


# -- Tenants and cursors (in the main database) ---------------------------------------------------


def tenant_key(conn, tenant_id: int, create: bool = False) -> int | None:
    """The tenant's key in the event files; None when it has none yet (and ``create`` is false)."""
    row = conn.execute("SELECT id FROM event_tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
    if row or not create:
        return row[0] if row else None
    on_disk = _last_key_on_disk(root(conn))
    with transaction(conn, immediate=True):
        # A restored database doesn't know the keys handed out since its backup, but their rows are still on disk.
        conn.execute(
            "INSERT OR IGNORE INTO event_tenants (id, tenant_id, created_at) VALUES (?, ?, ?)",
            (max(on_disk, last_key(conn)) + 1, tenant_id, _iso(int(clock().timestamp()))),
        )
    return conn.execute("SELECT id FROM event_tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]


def last_key(conn) -> int:
    """The highest key handed out, 0 when none was. The tenant that had it may be gone, and so may the database it
    was handed out in: ``restore_command.py`` notes that one's in ``LAST_KEY``."""
    row = conn.execute("SELECT CAST(value AS INTEGER) FROM settings WHERE key = ?", (LAST_KEY,)).fetchone()
    last = int(row[0] or 0) if row else 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'event_tenants'").fetchone():  # not before 2.1
        row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'event_tenants'").fetchone()
        last = max(last, int(row[0]) if row else 0)
    return last


def _last_key_on_disk(base: Path | None) -> int:
    """The highest key that any file has rows of. A file that can't be read is left out: it would stop every new
    tenant's history, and its rows can't be shown either."""
    last = 0
    for store in STORES:
        for month in months(base, store):
            path = _path(base, store, month)
            try:
                with _open(path, store) as db:
                    if db is not None:
                        last = max(last, db.execute("SELECT MAX(tenant) FROM label").fetchone()[0] or 0)
            except sqlite3.OperationalError:  # locked, say: the run is tried again
                raise
            except sqlite3.DatabaseError as exc:
                log.warning("Couldn't read %s/%s: %s", store, path.name, exc)
    return last


@dataclass
class Coverage:
    """How far one tenant's log has been read. Times are seconds since 1970 (UTC)."""

    source: str
    since: int | None = None  # the oldest time the history starts from
    read_to: int | None = None  # read up to here, apart from the gaps
    gaps: list[list[int]] = field(default_factory=list)  # [from, to] still to read, newest first
    lost: list[list[int]] = field(default_factory=list)  # gone from Microsoft before they were read
    pending: list[str] = field(default_factory=list)  # days whose daily summary needs rebuilding
    updated_at: str | None = None

    @property
    def detailed_from(self) -> int | None:
        """Where the unbroken history starts: ``since``, moved past any gap at the very bottom."""
        if self.since is None or self.read_to is None:
            return None
        start = self.since
        for lo, hi in sorted(self.gaps):
            if lo > start:
                break
            start = max(start, hi)
        return start if start < self.read_to else None

    @property
    def up_to_date(self) -> bool:
        return self.read_to is not None and not self.gaps

    def missing(self, start: int, end: int) -> list[tuple[int, int]]:
        """The parts of ``[start, end]`` that haven't been read, oldest first."""
        holes = [tuple(g) for g in self.gaps + self.lost]
        first = self.detailed_from
        holes.append((start, first if first is not None else end))
        if self.read_to is not None and self.read_to < end:
            holes.append((self.read_to, end))
        clipped = sorted((max(lo, start), min(hi, end)) for lo, hi in holes if hi > start and lo < end)
        merged: list[tuple[int, int]] = []
        for lo, hi in clipped:
            if lo >= hi:
                continue
            if merged and lo <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        return merged


def _times(raw: str) -> list[list[int]]:
    out = []
    for lo, hi in json.loads(raw or "[]"):
        a, b = _epoch(lo), _epoch(hi)
        if a is not None and b is not None:
            out.append([a, b])
    return out


def coverage(conn, tenant_id: int, source: str) -> Coverage:
    row = conn.execute("SELECT * FROM event_cursors WHERE tenant_id = ? AND source = ?", (tenant_id, source)).fetchone()
    if row is None:
        return Coverage(source)
    return Coverage(
        source,
        _epoch(row["since_at"]),
        _epoch(row["read_to"]),
        _times(row["gaps"]),
        _times(row["lost"]),
        json.loads(row["pending"] or "[]"),
        row["updated_at"],
    )


def save_coverage(conn, tenant_id: int, cov: Coverage) -> None:
    def times(ranges):
        return json.dumps([[_iso(lo), _iso(hi)] for lo, hi in ranges])

    cov.updated_at = _iso(int(clock().timestamp()))
    with transaction(conn, immediate=True):
        conn.execute(
            "INSERT INTO event_cursors (tenant_id, source, since_at, read_to, gaps, lost, pending, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (tenant_id, source) DO UPDATE SET"
            " since_at = excluded.since_at, read_to = excluded.read_to, gaps = excluded.gaps,"
            " lost = excluded.lost, pending = excluded.pending, updated_at = excluded.updated_at",
            (
                tenant_id,
                cov.source,
                None if cov.since is None else _iso(cov.since),
                None if cov.read_to is None else _iso(cov.read_to),
                times(cov.gaps),
                times(cov.lost),
                json.dumps(sorted(set(cov.pending))),
                cov.updated_at,
            ),
        )


def _merge(gaps: list[list[int]]) -> list[list[int]]:
    """Overlapping or touching ranges joined, newest first."""
    out: list[list[int]] = []
    for lo, hi in sorted((list(g) for g in gaps if g[0] <= g[1]), key=lambda g: -g[1]):
        if out and hi >= out[-1][0]:
            out[-1][0] = min(out[-1][0], lo)
        else:
            out.append([lo, hi])
    return out


# A read by day (``daytime.py``) looks back this far, for what Microsoft listed late. The night after covers the rest.
DAY_OVERLAP = 6 * 3600


def _by_day(source: str) -> str:
    """The cursor of a log's reads by day. They keep their own, so that the night still reads the whole day again, and
    the six hours before it: an event Microsoft adds hours late would otherwise be missed for good."""
    return f"{source}:day"


def _day_coverage(conn, tenant_id: int, source: str, now: int, back_to: int | None = None) -> Coverage | None:
    """What a read by day has to read: what came since the last one, or since the night, and what's listed late, from
    ``back_to`` (``DAY_OVERLAP`` before it when not given). None before a first night."""
    night, cov = coverage(conn, tenant_id, source), coverage(conn, tenant_id, _by_day(source))
    if night.read_to is None:
        return None
    if cov.read_to is None or cov.read_to < night.read_to:  # a night has been since
        cov = Coverage(cov.source, since=night.read_to, read_to=night.read_to)
    start = cov.read_to - DAY_OVERLAP if back_to is None else min(back_to, cov.read_to)
    cov.gaps = _merge([[start, now], *cov.gaps])
    cov.read_to = max(now, cov.read_to)
    return cov


def so_far(conn, tenant_id: int, source: str) -> Coverage:
    """How far a log has been read, by night and since by day: for what's shown now. The night's own reading goes on
    from ``coverage``."""
    cov, day = coverage(conn, tenant_id, source), coverage(conn, tenant_id, _by_day(source))
    if cov.read_to is not None and day.read_to is not None and day.read_to > cov.read_to:
        cov.gaps = _merge([*cov.gaps, *day.gaps])
        cov.read_to, cov.updated_at = day.read_to, day.updated_at
    return cov


def extend(cov: Coverage, now: int, floor: int, overlap: int = OVERLAP) -> None:
    """Add this run's range (from ``overlap`` before where the last one read to), and move what Microsoft no
    longer keeps (before ``floor``) out of the gaps."""
    if cov.read_to is None:
        cov.since, cov.gaps = floor, [[floor, now]]
    else:
        cov.gaps = _merge([[cov.read_to - overlap, now], *cov.gaps])
    cov.read_to = max(now, cov.read_to or now)
    kept = []
    for lo, hi in cov.gaps:
        if lo < floor:
            gone = [lo, min(hi, floor)]
            if cov.since is not None and gone[0] <= cov.since:
                cov.since = max(cov.since, gone[1])  # never read at the start: the history just starts later
            else:
                cov.lost = _merge([gone, *cov.lost])[:MAX_LOST]
        if hi > floor:
            kept.append([max(lo, floor), hi])
    cov.gaps = kept


# -- Writing --------------------------------------------------------------------------------------


@dataclass
class Added:
    rows: int = 0  # events with a time and an id
    new: int = 0  # of those, not stored before
    oldest: int | None = None
    days: set[str] = field(default_factory=set)
    changed: set[str] = field(default_factory=set)  # of those, the days with a new or an updated event


SAME, NEW, UPDATED = 0, 1, 2  # what storing one event did


def _write(base: Path, store: str, key: int, items, time_key: str, put: Callable) -> Added:
    """Store ``items`` by month with ``put(db, label, (tenant key, time, id), item)``, which returns ``NEW`` when it
    added a row, ``UPDATED`` when it changed one, and ``SAME`` otherwise."""
    added = Added()
    by_month: dict[str, list[tuple[int, object, dict]]] = {}
    for item in items:
        if not isinstance(item, dict) or not _text(item.get("id")):
            continue
        ts = _epoch(item.get(time_key))
        if ts is None:
            continue
        added.rows += 1
        added.oldest = ts if added.oldest is None else min(added.oldest, ts)
        added.days.add(_day(ts))
        by_month.setdefault(_month(ts), []).append((ts, _pack_id(item["id"]), item))
    for month, rows in by_month.items():
        with _open(_path(base, store, month), store, create=True) as db, transaction(db, immediate=True):
            label = _Labels(db, key)
            for ts, eid, item in rows:
                did = put(db, label, (key, ts, eid), item)
                added.new += did == NEW
                if did != SAME:
                    added.changed.add(_day(ts))
    return added


def _insert(db: sqlite3.Connection, table: str, values: tuple) -> int:
    return db.execute(f"INSERT OR IGNORE INTO {table} VALUES ({', '.join('?' * len(values))})", values).rowcount


MFA = "multiFactorAuthentication"
SINGLE = "singleFactorAuthentication"
SIGNIN_COLUMNS = (
    "ts",
    "id",
    "user",
    "user_id",
    "name",
    "app",
    "app_id",
    "client",
    "ip",
    "country",
    "city",
    "os",
    "code",
    "reason",
    "mfa",
    "ca",
    "risk",
    "risk_state",
    "risk_detail",
    "risk_types",
    "interactive",
)


def _ca_label(label: _Labels, s: dict) -> int:
    """The sign-in's Conditional Access result, then the policies that applied: a letter for how each came out after
    the number of the label that names it. With no second line, Microsoft didn't say which applied."""
    status, results = _text(s.get("conditionalAccessStatus")), policy_results.read(s)
    if results is None:
        return label(status)
    applied = (f"{label(f'{policy}{chr(9)}{name}')}{letter}" for policy, name, letter in results)
    return label(f"{status}\n{' '.join(applied)}")


def _ca_results(value: str, names: dict[int, str]) -> tuple[policy_results.Result, ...]:
    """What ``_ca_label`` wrote on its second line."""
    out = []
    for part in value.partition("\n")[2].split():
        if part[:-1].isdecimal():  # a failure reason can have two lines as well
            policy, _, name = names.get(int(part[:-1]), "").partition("\t")
            out.append((policy, name, part[-1]))
    return tuple(out)


def _signin_row(label: _Labels, s: dict) -> tuple:
    status, where, device = _dict(s.get("status")), _dict(s.get("location")), _dict(s.get("deviceDetail"))
    mfa = signins.mfa_used(s)
    types = s.get("riskEventTypes_v2") or s.get("riskEventTypes") or []
    types = [t for t in types if isinstance(t, str)] if isinstance(types, list) else []
    return (
        label(s.get("userPrincipalName")),
        label(s.get("userId")),
        label(s.get("userDisplayName")),
        label(s.get("appDisplayName")),
        label(s.get("appId")),
        label(s.get("clientAppUsed")),
        _text(s.get("ipAddress")) or None,
        label(where.get("countryOrRegion")),
        label(where.get("city")),
        label(device.get("operatingSystem")),
        signins.code(status.get("errorCode")),
        label(status.get("failureReason")),
        None if mfa is None else int(mfa),
        _ca_label(label, s),
        label(s.get("riskLevelDuringSignIn")),
        label(s.get("riskState")),
        label(s.get("riskDetail")),
        json.dumps(types) if types else None,
        0 if s.get("isInteractive") is False else 1,
    )


MORE_COLUMNS = (
    "session",
    "correlation",
    "token",
    "network",
    "agent",
    "protocol",
    "transfer",
    "device",
    "managed",
    "compliant",
)
HERE, ELSEWHERE = 2, 3  # signed in to something of this client's own, or to something across two organisations
AGENT_LENGTH = 512  # whoever signs in chooses this text, and a browser's own is under 300 characters
ID_LENGTH = 128


def _pack_text_id(value):
    return _pack_id(value[:ID_LENGTH]) if _text(value) else None


def _pack_token(value):
    """Microsoft's token identifier: 16 bytes written as 22 characters of base64. Anything else stays text."""
    if not _text(value):
        return None
    try:
        raw = base64.urlsafe_b64decode(f"{value}==")
    except ValueError:
        raw = b""
    return raw if len(raw) == 16 and _unpack_token(raw) == value else value[:ID_LENGTH]


def _unpack_token(value) -> str | None:
    return base64.urlsafe_b64encode(value).decode().rstrip("=") if isinstance(value, bytes) else value


def _yes_or_no(value) -> int | None:
    return int(value) if isinstance(value, bool) else None


def _more_row(label: _Labels, s: dict) -> tuple | None:
    """``told`` and ``MORE_COLUMNS`` for one sign-in, or None when Microsoft said nothing of them."""
    device, network = _dict(s.get("deviceDetail")), s.get("autonomousSystemNumber")
    told = any(name in s for name in SIGNIN_DETAILS)
    if not told and not (_text(device.get("deviceId")) or isinstance(device.get("isManaged"), bool)):
        return None
    across = _text(s.get("crossTenantAccessType"))
    return (
        (HERE if across == "none" else ELSEWHERE if across else 1) if told else 0,
        _pack_text_id(s.get("sessionId")),
        _pack_text_id(s.get("correlationId")),
        _pack_token(s.get("uniqueTokenIdentifier")),
        network if type(network) is int and 0 < network < 2**32 else None,
        label(_text(s.get("userAgent"))[:AGENT_LENGTH]),
        label(_text(s.get("authenticationProtocol"))[:ID_LENGTH]),
        label(_text(s.get("originalTransferMethod"))[:ID_LENGTH]),
        label(_text(device.get("deviceId"))[:ID_LENGTH]),
        _yes_or_no(device.get("isManaged")),
        _yes_or_no(device.get("isCompliant")),
    )


def add_signins(base: Path, key: int, items) -> Added:
    return _write(base, "signins", key, items, "createdDateTime", _put_signin)


def _put_signin(db: sqlite3.Connection, label: _Labels, at: tuple, s: dict) -> int:
    row = _signin_row(label, s)
    did = NEW if _insert(db, "signin", (*at, *row)) else _settle(db, label, at, row, s)
    if did != NEW:  # stored already, maybe before its policies were asked for
        did = UPDATED if _put_policies(db, label, at, s) else did
    _put_details(db, label, at, s)
    return did


# What can still change after Microsoft first lists a sign-in: it adds how MFA went, and what it thinks of the risk,
# minutes to hours later. Who signed in, to what and from where doesn't.
SETTLES = ("code", "reason", "mfa", "risk", "risk_state", "risk_detail", "risk_types")
_SETTLED = tuple(SIGNIN_COLUMNS.index(c) - 2 for c in SETTLES)  # where they are in ``_signin_row``
_SETTLES_SQL = f"SELECT {', '.join(SETTLES)} FROM signin WHERE tenant = ? AND ts = ? AND id = ?"


def _settle(db: sqlite3.Connection, label: _Labels, at: tuple, row: tuple, s: dict) -> int:
    """Bring a sign-in that's stored up to what Microsoft says of it now. Something it doesn't say, or hides for want of
    a licence, never replaces what's known."""
    old = db.execute(_SETTLES_SQL, at).fetchone()
    if old is None:
        return SAME
    unsaid = {None, label(""), label("hidden")}
    new = {c: row[i] for c, i in zip(SETTLES, _SETTLED, strict=True)}
    said = {c for c in SETTLES[2:] if new[c] not in unsaid}
    if type(_dict(s.get("status")).get("errorCode")) is int:  # how it ended: the code and its reason go together
        said |= {"code"} | ({"reason"} if new["reason"] not in unsaid or new["code"] != old[0] else set())
    fresh = [(c, new[c]) for c, was in zip(SETTLES, old, strict=True) if c in said and new[c] != was]
    if not fresh:
        return SAME
    db.execute(
        f"UPDATE signin SET {', '.join(f'{c} = ?' for c, _ in fresh)} WHERE tenant = ? AND ts = ? AND id = ?",
        (*(value for _, value in fresh), *at),
    )
    return UPDATED


def _put_policies(db: sqlite3.Connection, label: _Labels, at: tuple, s: dict) -> int:
    """Note which policies applied to a sign-in that's already stored. Returns 1 when that changed it."""
    if policy_results.read(s) is None:
        return 0
    ca = _ca_label(label, s)
    return db.execute(
        "UPDATE signin SET ca = ? WHERE tenant = ? AND ts = ? AND id = ? AND ca <> ?", (ca, *at, ca)
    ).rowcount


def _put_details(db: sqlite3.Connection, label: _Labels, at: tuple, s: dict) -> int:
    """Note what else Microsoft says of a sign-in that's stored: once, or again after a night when it refused to.
    Returns 1 when that changed something."""
    row = _more_row(label, s)
    if row is None:
        return 0
    marks = ", ".join("?" * (len(at) + len(row)))
    fresh = ", ".join(f"{c} = excluded.{c}" for c in ("told", *MORE_COLUMNS))
    return db.execute(
        f"INSERT INTO signin_more SELECT {marks}"
        " WHERE EXISTS (SELECT 1 FROM signin WHERE tenant = ? AND ts = ? AND id = ?)"
        f" ON CONFLICT (tenant, ts, id) DO UPDATE SET {fresh} WHERE excluded.told > told",
        (*at, *row, *at),
    ).rowcount


def add_details(base: Path, key: int, items) -> Added:
    return _write(base, "signins", key, items, "createdDateTime", _put_details)


def add_policies(base: Path, key: int, items) -> Added:
    return _write(base, "signins", key, items, "createdDateTime", _put_policies)


def _initiator(e: dict) -> str:
    by = _dict(e.get("initiatedBy"))
    user, app = _dict(by.get("user")), _dict(by.get("app"))
    return (
        _text(user.get("userPrincipalName"))
        or _text(user.get("displayName"))
        or _text(app.get("displayName"))
        or _text(app.get("servicePrincipalName"))
        or _text(app.get("appId"))
    )


def _target(e: dict) -> str:
    for t in e.get("targetResources") or []:
        t = _dict(t)
        name = _text(t.get("userPrincipalName")) or _text(t.get("displayName"))
        if name:
            return name
    return ""


def _audit_row(label: _Labels, e: dict) -> tuple:
    detail = zlib.compress(json.dumps(e, separators=(",", ":"), sort_keys=True).encode(), 6)
    return (
        label(e.get("category")),
        label(e.get("activityDisplayName")),
        label(e.get("result")),
        label(_initiator(e)),
        label(_target(e)),
        detail,
    )


def add_audits(base: Path, key: int, items) -> Added:
    return _write(
        base,
        "audits",
        key,
        items,
        "activityDateTime",
        lambda db, label, at, e: _insert(db, "audit", (*at, *_audit_row(label, e))),
    )


@dataclass(frozen=True, slots=True)
class Activity:
    """One audit record the audit log keeps (``auditlog/operations.py``), as stored and read back."""

    id: str
    ts: int
    operation: str  # Microsoft's ``Operation``
    actor: str  # who did it
    owner: str  # whose mailbox, or who a file was shared with
    object: str  # the file, folder, link, rule or mailbox
    ip: str
    summary: str  # the detail worth a table cell
    attention: str  # why it needs a look, or ""
    record: dict | None = None  # what's stored of the record (``operations.stored``), when read with ``records=True``

    @property
    def when(self) -> str:
        return _iso(self.ts)


def add_activity(
    base: Path,
    key: int,
    kept: Iterable[Activity],
    counts: Iterable[tuple],
    batch: str,
    noted: Callable[[Activity], None] | None = None,
) -> Added:
    """Store one batch's kept records, and its counted sync traffic ``(day, actor, operation, n)`` in place of
    whatever was counted for ``batch`` before, so a batch read twice is counted once. ``noted`` is called with
    each record stored for the first time (``auditlog/watch.py`` picks what to alert on from them)."""
    added = Added()
    by_month: dict[str, list[Activity]] = {}
    for a in kept:
        added.rows += 1
        added.oldest = a.ts if added.oldest is None else min(added.oldest, a.ts)
        added.days.add(_day(a.ts))
        by_month.setdefault(_month(a.ts), []).append(a)
    counted: dict[str, list[tuple]] = {}
    for day, actor, operation, n in counts:
        counted.setdefault(day[:7], []).append((day, actor, operation, n))
    for month in sorted(set(by_month) | set(counted)):
        with _open(_path(base, "activity", month), "activity", create=True) as db, transaction(db, immediate=True):
            label = _Labels(db, key)
            for a in by_month.get(month, []):
                detail = zlib.compress(json.dumps(a.record or {}, separators=(",", ":"), sort_keys=True).encode(), 6)
                fresh = db.execute(
                    "INSERT OR IGNORE INTO activity VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        a.ts,
                        _pack_id(a.id),
                        label(a.operation),
                        label(a.actor),
                        label(a.owner),
                        a.object,
                        a.ip or None,
                        a.summary,
                        a.attention,
                        detail,
                    ),
                ).rowcount
                added.new += fresh
                if fresh and noted is not None:
                    noted(a)
            db.execute("DELETE FROM activity_count WHERE tenant = ? AND batch = ?", (key, batch))
            for day, actor, operation, n in counted.get(month, []):
                db.execute(
                    "INSERT INTO activity_count VALUES (?, ?, ?, ?, ?, ?)",
                    (key, day, label(actor), label(operation), batch, n),
                )
    return added


# -- Reading --------------------------------------------------------------------------------------


def _where(conn, tenant_id: int) -> tuple[Path, int] | None:
    base = root(conn)
    key = tenant_key(conn, tenant_id) if base else None
    return (base, key) if key is not None else None


def _signin_dict(row, names: dict[int, str]) -> dict:
    (
        ts,
        sid,
        user,
        user_id,
        name,
        app,
        app_id,
        client,
        ip,
        country,
        city,
        os_,
        code,
        reason,
        mfa,
        ca,
        risk,
        risk_state,
        risk_detail,
        risk_types,
        interactive,
    ) = row

    def n(i):
        return names.get(i) or None

    return {
        "id": _unpack_id(sid),
        "createdDateTime": _iso(ts),
        "userPrincipalName": n(user),
        "userId": n(user_id),
        "userDisplayName": n(name),
        "appDisplayName": n(app),
        "appId": n(app_id),
        "clientAppUsed": n(client),
        "ipAddress": ip,
        "location": {"countryOrRegion": n(country), "city": n(city)},
        "deviceDetail": {"operatingSystem": n(os_)},
        "status": {"errorCode": code, "failureReason": n(reason)},
        "authenticationRequirement": {1: MFA, 0: SINGLE}.get(mfa),
        "conditionalAccessStatus": (n(ca) or "").partition("\n")[0] or None,
        "riskLevelDuringSignIn": n(risk),
        "riskState": n(risk_state),
        "riskDetail": n(risk_detail),
        "riskEventTypes_v2": json.loads(risk_types) if risk_types else [],
        "isInteractive": bool(interactive),
    }


def _with_details(sign_in: dict, more: tuple, names: dict[int, str]) -> dict:
    """The sign-in with ``SIGNIN_DETAILS`` and its device, None for each one that isn't known."""
    session, correlation, token, network, agent, protocol, transfer, device, managed, compliant = more

    def said(value: int | None) -> bool | None:
        return None if value is None else bool(value)

    return {
        **sign_in,
        "sessionId": None if session is None else _unpack_id(session),
        "correlationId": None if correlation is None else _unpack_id(correlation),
        "uniqueTokenIdentifier": _unpack_token(token),
        "autonomousSystemNumber": network,
        "userAgent": names.get(agent) or None,
        "authenticationProtocol": names.get(protocol) or None,
        "originalTransferMethod": names.get(transfer) or None,
        "deviceDetail": {
            **sign_in["deviceDetail"],
            "deviceId": names.get(device) or None,
            "isManaged": said(managed),
            "isCompliant": said(compliant),
        },
    }


def _ids_of(names: dict[int, str], people: Iterable[str]) -> list[int]:
    """The labels that hold one of ``people`` (sign-in names, addresses or object IDs, in any case)."""
    wanted = {p.lower() for p in people if isinstance(p, str) and p}
    return [i for i, name in names.items() if name and name.lower() in wanted]


def signins_between(
    conn,
    tenant_id: int,
    start: datetime,
    end: datetime,
    oldest_first: bool = False,
    details: bool = False,
    people: Iterable[str] | None = None,
) -> Iterator[dict]:
    """Stored sign-ins from ``start`` to ``end`` (inclusive), newest first (or oldest first), in the sign-in
    log's own shape. Rows are read as they're used, so a month's download never holds the month in memory. With
    ``people`` (sign-in names or object IDs, any case), only theirs, picked by the database. With
    ``details``, each also has its session, device, browser and network: they're kept from 2.15 on, so None before."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    order = "ts, id" if oldest_first else "ts DESC, id"
    for month in (reversed if oldest_first else list)(_months(lo, hi)):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            sql, ids = "", []
            if people is not None:
                ids = _ids_of(names, people)
                if not ids:
                    continue
                marks = ", ".join("?" * len(ids))
                sql = f" AND (user IN ({marks}) OR user_id IN ({marks}))"
            if details:
                yield from _detailed(db, names, (key, lo, hi, *ids, *ids), sql, order)
                continue
            yield from (
                _signin_dict(r, names)
                for r in db.execute(
                    f"SELECT {', '.join(SIGNIN_COLUMNS)} FROM signin WHERE tenant = ? AND ts BETWEEN ? AND ?{sql}"
                    f" ORDER BY {order}",
                    (key, lo, hi, *ids, *ids),
                )
            )


def alike(
    conn,
    tenant_id: int,
    start: datetime,
    end: datetime,
    limit: int,
    *,
    people: Iterable[str] = (),
    ip: str = "",
    country: str = "",
    app: str = "",
    code: int | None = None,
    outcome: str = "",
    single_factor: bool = False,
    policy: tuple[str, str] | None = None,
) -> tuple[list[dict], int]:
    """The newest ``limit`` interactive sign-ins from ``start`` to ``end`` (inclusive) that have all of what's asked
    for, and how many there are. ``people`` are sign-in names or object IDs, ``outcome`` is ``signins.outcome``'s and
    ``policy`` a Conditional Access policy's ID with how it came out (``policy_results.LETTERS``). Picked and counted
    by the database, so it's quick for a large client."""
    where = _where(conn, tenant_id)
    if where is None:
        return [], 0
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    rules, fixed = ["tenant = ?", "ts BETWEEN ? AND ?", "interactive = 1"], [key, lo, hi]
    if ip:
        rules.append("ip = ?")
        fixed.append(ip)
    if code is not None:
        rules.append("code = ?")
        fixed.append(code)
    if outcome == "success":
        rules.append("code = 0")
    elif outcome:
        prompts = ", ".join(str(int(c)) for c in signins.INTERRUPTS)
        rules.append(f"code <> 0 AND code {'IN' if outcome == 'interrupted' else 'NOT IN'} ({prompts})")
    if single_factor:
        rules.append("mfa = 0")
    wanted = {p for p in people if p}
    found: list[dict] = []
    total = 0
    for month in _months(lo, hi):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            labels = []  # (columns, the labels one of them has to have)
            if wanted:
                labels.append((("user", "user_id"), _ids_of(names, wanted)))
            for column, name in (("country", country), ("app", app)):
                if name:
                    labels.append(((column,), [i for i, n in names.items() if n == name]))
            if policy:
                known = [i for (i,) in db.execute(_KNOWN, (key,))]
                came_out = [i for i in known if any((p, how) == policy for p, _, how in _ca_results(names[i], names))]
                labels.append((("ca",), came_out))
            if not all(ids for _, ids in labels):
                continue
            sql, args = list(rules), list(fixed)
            for columns, ids in labels:
                marks = ", ".join("?" * len(ids))
                sql.append("(" + " OR ".join(f"{c} IN ({marks})" for c in columns) + ")")
                args += ids * len(columns)
            asked = f"FROM signin WHERE {' AND '.join(sql)}"
            total += db.execute(f"SELECT COUNT(*) {asked}", args).fetchone()[0]
            if len(found) < limit:
                newest = f"SELECT {', '.join(SIGNIN_COLUMNS)} {asked} ORDER BY ts DESC, id LIMIT ?"
                found += [_signin_dict(r, names) for r in db.execute(newest, (*args, limit - len(found)))]
    return found, total


def _detailed(db: sqlite3.Connection, names: dict[int, str], args: tuple, only: str, order: str) -> Iterator[dict]:
    """One file's sign-ins for ``signins_between``, with their details. ``only`` is SQL that picks whose."""
    n = len(SIGNIN_COLUMNS)
    if _beside(db, "signins"):
        more, joined = ", ".join(MORE_COLUMNS), " LEFT JOIN signin_more USING (tenant, ts, id)"
    else:
        more, joined = ", ".join(["NULL"] * len(MORE_COLUMNS)), ""
    for r in db.execute(
        f"SELECT {', '.join(SIGNIN_COLUMNS)}, {more} FROM signin{joined} WHERE tenant = ? AND ts BETWEEN ? AND ?{only}"
        f" ORDER BY {order}",
        args,
    ):
        yield _with_details(_signin_dict(r[:n], names), r[n:], names)


def policy_months(conn, tenant_id: int, start: datetime, end: datetime) -> Iterator[policy_results.Month]:
    """The interactive sign-ins from ``start`` to ``end``, a month at a time and newest first, with which Conditional
    Access policies applied to each."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    for month in _months(lo, hi):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            known = [i for (i,) in db.execute(_KNOWN, (key,))]
            yield policy_results.Month(
                names,
                {i: _ca_results(names[i], names) for i in known},
                db.execute(
                    "SELECT ts, user, user_id, app, os, country, code, ca FROM signin"
                    " WHERE tenant = ? AND ts BETWEEN ? AND ? AND interactive = 1 ORDER BY ts DESC, id",
                    (key, lo, hi),
                ),
            )


@dataclass(frozen=True, slots=True)
class GotIn:
    """A sign-in that succeeded, with what tells whether a policy should have stopped it (``past_policy.py``)."""

    ts: int
    user: str
    user_id: str
    app: str
    app_id: str
    client: str
    mfa: bool | None  # whether it asked for MFA, or False when a password (or other single factor) was enough
    policies: frozenset[str] | None  # the policies that applied; None when Microsoft didn't say
    here: bool | None  # signed in to something of this client's own; None when that wasn't asked for or answered
    code: bool  # with a device code
    managed: bool | None
    compliant: bool | None


DEVICE_CODE = ("deviceCode", "deviceCodeFlow")  # as the protocol, and as how a session began


def got_in(conn, tenant_id: int, start: datetime, end: datetime) -> Iterator[GotIn]:
    """The interactive sign-ins from ``start`` to ``end`` that succeeded, newest first."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())

    def said(value: int | None) -> bool | None:
        return None if value is None else bool(value)

    for month in _months(lo, hi):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            applied = {
                i: frozenset(policy for policy, _, _ in _ca_results(names[i], names))
                for (i,) in db.execute(_KNOWN, (key,))
            }
            beside = _beside(db, "signins")
            more = "told, protocol, transfer, managed, compliant" if beside else "NULL, NULL, NULL, NULL, NULL"
            joined = " LEFT JOIN signin_more USING (tenant, ts, id)" if beside else ""
            for (
                ts,
                user,
                user_id,
                app,
                app_id,
                client,
                mfa,
                ca,
                told,
                protocol,
                transfer,
                managed,
                compliant,
            ) in db.execute(
                f"SELECT ts, user, user_id, app, app_id, client, mfa, ca, {more} FROM signin{joined}"
                " WHERE tenant = ? AND ts BETWEEN ? AND ? AND interactive = 1 AND code = 0 ORDER BY ts DESC, id",
                (key, lo, hi),
            ):
                yield GotIn(
                    ts,
                    names.get(user) or "",
                    names.get(user_id) or "",
                    names.get(app) or "",
                    names.get(app_id) or "",
                    names.get(client) or "",
                    said(mfa),
                    applied.get(ca),
                    {HERE: True, ELSEWHERE: False}.get(told),
                    names.get(protocol) in DEVICE_CODE or names.get(transfer) in DEVICE_CODE,
                    said(managed),
                    said(compliant),
                )


# The labels of sign-ins whose policies are known (``_ca_label``).
_KNOWN = "SELECT l.id FROM label l WHERE l.tenant = ? AND instr(l.value, char(10)) > 0"


def _policies_told(db: sqlite3.Connection, key: int) -> tuple[str, tuple]:
    return f"ca IN ({_KNOWN})", (key,)


def _details_told(db: sqlite3.Connection, key: int) -> tuple[str, tuple]:
    if not _beside(db, "signins"):
        return "0", ()
    return (
        "EXISTS (SELECT 1 FROM signin_more m WHERE m.tenant = signin.tenant AND m.ts = signin.ts AND m.id = signin.id"
        " AND m.told > 0)",
        (),
    )


def _newest_untold(base: Path, key: int, start: int, end: int, told_by: Callable) -> int | None:
    """The time of the newest stored sign-in without its policies (or its details: ``told_by`` is the SQL that says
    whether it has them, for one file), once any since ``start`` has them; 0 when they all do, and None when none does
    (this app may not read them here, or there's been no sign-in since)."""
    newest, told = 0, False
    for month in _months(start, end):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            sql, args = told_by(db, key)
            for known, ts in db.execute(
                f"SELECT {sql} AS known, MAX(ts) FROM signin WHERE tenant = ? AND ts BETWEEN ? AND ? GROUP BY known",
                (*args, key, start, end),
            ):
                told = told or bool(known)
                newest = newest if known else max(newest, ts)
    return newest if told else None


def _names_one_of(people: Iterable[str]) -> Callable[[bytes], bool]:
    """Whether an audit event's stored text has one of ``people`` in it, without reading it as JSON. A name with
    letters outside ASCII is stored escaped, so with one of those every event may have it."""
    wanted = [p.lower() for p in people if isinstance(p, str) and p]
    if not all(p.isascii() for p in wanted):
        return lambda text: True
    needles = [json.dumps(p)[1:-1].encode() for p in wanted]

    def named(text: bytes) -> bool:
        lowered = text.lower()
        return any(n in lowered for n in needles)

    return named


def audits_between(
    conn,
    tenant_id: int,
    start: datetime,
    end: datetime,
    keep: Callable[[str, str], bool] | None = None,
    people: Iterable[str] | None = None,
) -> Iterator[dict]:
    """Stored directory audit events from ``start`` to ``end``, newest first, as Graph returned them.
    ``keep(category, activity)`` picks events before their text is unpacked. With ``people`` (sign-in names or
    addresses, any case), only events that name one of them somewhere: whether as who did it, what it was done to
    or in the detail is the caller's to check."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    about = None if people is None else _names_one_of(people)
    for month in _months(lo, hi):
        with _open(_path(base, "audits", month), "audits") as db:
            if db is None:
                continue
            names = _names(db, key)
            chosen: dict[tuple[int, int], bool] = {}
            for category, activity, detail in db.execute(
                "SELECT category, activity, detail FROM audit WHERE tenant = ? AND ts BETWEEN ? AND ?"
                " ORDER BY ts DESC, id",
                (key, lo, hi),
            ):
                if keep is not None:
                    pair = (category, activity)
                    if pair not in chosen:
                        chosen[pair] = keep(names.get(category, ""), names.get(activity, ""))
                    if not chosen[pair]:
                        continue
                try:
                    text = zlib.decompress(detail)
                    if about is not None and not about(text):
                        continue
                    yield json.loads(text)
                except (zlib.error, ValueError):
                    log.warning("Unreadable directory audit event in %s", month)


def audits_counted(conn, tenant_id: int, start: datetime, end: datetime) -> Iterator[tuple[str, str, str, int]]:
    """(category, activity, who did it, how many) of the stored directory audit events from ``start`` to ``end``,
    a month at a time."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    for month in _months(lo, hi):
        with _open(_path(base, "audits", month), "audits") as db:
            if db is None:
                continue
            names = _names(db, key)
            for category, activity, initiator, n in db.execute(
                "SELECT category, activity, initiator, COUNT(*) FROM audit WHERE tenant = ? AND ts BETWEEN ? AND ?"
                " GROUP BY category, activity, initiator",
                (key, lo, hi),
            ):
                yield names.get(category, ""), names.get(activity, ""), names.get(initiator, ""), n


def activity_between(
    conn, tenant_id: int, start: datetime, end: datetime, records: bool = False, people: set[str] | None = None
) -> Iterator[Activity]:
    """The audit log's stored records from ``start`` to ``end`` (inclusive), newest first; with
    ``records``, each with what is stored of its record. With ``people`` (sign-in names or addresses, any case),
    only the records one of them did or that were about them (their mailbox, or something shared with them)."""
    where = _where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    wanted = None if people is None else {p.lower() for p in people if p}
    full = "detail" if records else "NULL"  # the record is most of what's stored, so read it only when it's wanted
    for month in _months(lo, hi):
        with _open(_path(base, "activity", month), "activity") as db:
            if db is None:
                continue
            names = _names(db, key)
            sql, args = "", []
            if wanted is not None:
                ids = [i for i, name in names.items() if name and name.lower() in wanted]
                if not ids:
                    continue
                marks = ", ".join("?" * len(ids))
                sql, args = f" AND (actor IN ({marks}) OR owner IN ({marks}))", ids + ids
            for ts, aid, operation, actor, owner, obj, ip, summary, attention, detail in db.execute(
                f"SELECT ts, id, operation, actor, owner, object, ip, summary, attention, {full} FROM activity"
                f" WHERE tenant = ? AND ts BETWEEN ? AND ?{sql} ORDER BY ts DESC, id",
                (key, lo, hi, *args),
            ):
                record = None
                if records:
                    try:
                        record = json.loads(zlib.decompress(detail))
                    except (zlib.error, ValueError):
                        log.warning("Unreadable audit record in %s", month)
                        record = {}
                yield Activity(
                    _unpack_id(aid),
                    ts,
                    names.get(operation, ""),
                    names.get(actor, ""),
                    names.get(owner, ""),
                    obj,
                    ip or "",
                    summary,
                    attention,
                    record,
                )


def activity_counts(conn, tenant_id: int, first_day: str, last_day: str) -> list[tuple[str, str, str, int]]:
    """The add-on's counted sync traffic from ``first_day`` to ``last_day`` (inclusive): ``(day, person,
    operation, count)``, oldest first."""
    where = _where(conn, tenant_id)
    if where is None:
        return []
    base, key = where
    lo, hi = datetime.fromisoformat(first_day).replace(tzinfo=UTC), datetime.fromisoformat(last_day).replace(tzinfo=UTC)
    out = []
    for month in reversed(_months(int(lo.timestamp()), int(hi.timestamp()))):
        with _open(_path(base, "activity", month), "activity") as db:
            if db is None:
                continue
            names = _names(db, key)
            out.extend(
                (day, names.get(actor, ""), names.get(operation, ""), n)
                for day, actor, operation, n in db.execute(
                    "SELECT day, actor, operation, SUM(n) FROM activity_count WHERE tenant = ? AND day BETWEEN ? AND ?"
                    " GROUP BY day, actor, operation ORDER BY day",
                    (key, first_day, last_day),
                )
            )
    return out


@dataclass
class DayRow:
    """One account's sign-ins on one day, from one app and country."""

    day: str
    user: str
    user_id: str | None
    app: str
    country: str | None
    succeeded: int
    failed: int
    interrupted: int
    mfa: int
    single_factor: int
    first: str
    last: str
    ips: list[str]

    @property
    def sign_ins(self) -> int:
        return self.succeeded + self.failed + self.interrupted


def daily_between(conn, tenant_id: int, first_day: str, last_day: str) -> list[DayRow]:
    """Daily sign-in summaries from ``first_day`` to ``last_day`` (YYYY-MM-DD, inclusive), oldest first."""
    where = _where(conn, tenant_id)
    if where is None:
        return []
    base, key = where
    out: list[DayRow] = []
    start = int(datetime.fromisoformat(first_day).replace(tzinfo=UTC).timestamp())
    end = int(datetime.fromisoformat(last_day).replace(tzinfo=UTC).timestamp())
    for month in reversed(_months(start, end)):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            names = _names(db, key)
            for day, user, user_id, app, country, ok, failed, interrupted, mfa, single, first, last, ips in db.execute(
                "SELECT day, user, user_id, app, country, succeeded, failed, interrupted, mfa, single_factor,"
                " first_ts, last_ts, ips FROM daily WHERE tenant = ? AND day BETWEEN ? AND ? ORDER BY day",
                (key, first_day, last_day),
            ):
                out.append(
                    DayRow(
                        day,
                        names.get(user) or "Unknown",
                        names.get(user_id) or None,
                        names.get(app) or "Unknown app",
                        names.get(country) or None,
                        ok,
                        failed,
                        interrupted,
                        mfa,
                        single,
                        _iso(first),
                        _iso(last),
                        json.loads(ips),
                    )
                )
    return out


def people_between(conn, tenant_id: int, first_day: str, last_day: str) -> set[str]:
    """The sign-in names (lower case) with a daily summary from ``first_day`` to ``last_day``, without reading the
    summaries themselves: a large client has hundreds of thousands."""
    where = _where(conn, tenant_id)
    if where is None:
        return set()
    base, key = where
    out: set[str] = set()
    start = int(datetime.fromisoformat(first_day).replace(tzinfo=UTC).timestamp())
    end = int(datetime.fromisoformat(last_day).replace(tzinfo=UTC).timestamp())
    for month in _months(start, end):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            names = _names(db, key)
            for (user,) in db.execute(
                "SELECT DISTINCT user FROM daily WHERE tenant = ? AND day BETWEEN ? AND ?", (key, first_day, last_day)
            ):
                out.add((names.get(user) or "Unknown").lower())
    return out


def daily_for(conn, tenant_id: int, names: Iterable[str], first_day: str, last_day: str) -> list[DayRow]:
    """``daily_between`` for one person: rows whose sign-in name or object ID is one of ``names``."""
    wanted = {n.lower() for n in names if isinstance(n, str) and n}
    where = _where(conn, tenant_id)
    if where is None or not wanted:
        return []
    base, key = where
    out: list[DayRow] = []
    start = int(datetime.fromisoformat(first_day).replace(tzinfo=UTC).timestamp())
    end = int(datetime.fromisoformat(last_day).replace(tzinfo=UTC).timestamp())
    for month in reversed(_months(start, end)):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            names_of = _names(db, key)
            ids = [i for i, v in names_of.items() if v.lower() in wanted]
            if not ids:
                continue
            marks = ",".join("?" * len(ids))
            for day, user, user_id, app, country, ok, failed, interrupted, mfa, single, first, last, ips in db.execute(
                "SELECT day, user, user_id, app, country, succeeded, failed, interrupted, mfa, single_factor,"
                f" first_ts, last_ts, ips FROM daily WHERE tenant = ? AND day BETWEEN ? AND ?"
                f" AND (user IN ({marks}) OR user_id IN ({marks})) ORDER BY day",
                (key, first_day, last_day, *ids, *ids),
            ):
                out.append(
                    DayRow(
                        day,
                        names_of.get(user) or "Unknown",
                        names_of.get(user_id) or None,
                        names_of.get(app) or "Unknown app",
                        names_of.get(country) or None,
                        ok,
                        failed,
                        interrupted,
                        mfa,
                        single,
                        _iso(first),
                        _iso(last),
                        json.loads(ips),
                    )
                )
    return out


@dataclass
class Visit:
    """When one person signed in from one country, either side of a moment (``visits``)."""

    user: str
    user_id: str | None
    country: str
    before: date | None = None  # the last day they did before it
    first: int | None = None  # the first time they did from it on


def visits(conn, tenant_id: int, countries: Iterable[str], since: datetime, until: datetime) -> list[Visit]:
    """Everyone who signed in from one of ``countries``: the last day they did before ``since`` and the first time
    they did from then to ``until``. Days before come from the daily summaries, which are kept for longest, and
    the rest from the sign-ins themselves. Counted by the database, so it's quick for a large client."""
    where, wanted = _where(conn, tenant_id), sorted(set(countries))
    if where is None or not wanted:
        return []
    base, key = where
    lo, hi = int(since.timestamp()), int(until.timestamp())
    midnight = lo - lo % DAY
    found: dict[tuple[str, str], Visit] = {}

    def note(names: dict[int, str], user: int, user_id: int, country: int, before: date | None, first: int | None):
        upn, uid = names.get(user) or "", names.get(user_id) or None
        visit = found.setdefault((uid or upn.lower(), names[country]), Visit(upn, uid, names[country]))
        visit.before = max(filter(None, (visit.before, before)), default=None)
        visit.first = min((t for t in (visit.first, first) if t is not None), default=None)

    for month in (m for m in months(base, "daily") if m <= _month(lo)):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            names = _names(db, key)
            ids = [i for i, name in names.items() if name in wanted]
            for user, user_id, country, last in db.execute(
                "SELECT user, user_id, country, MAX(day) FROM daily WHERE tenant = ? AND day < ? AND succeeded > 0"
                f" AND country IN ({', '.join('?' * len(ids))}) GROUP BY user, user_id, country",
                (key, _day(lo), *ids),
            ):
                note(names, user, user_id, country, date.fromisoformat(last), None)
    for month in _months(midnight, hi):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            ids = [i for i, name in names.items() if name in wanted]
            for user, user_id, country, before, first in db.execute(
                "SELECT user, user_id, country, MAX(CASE WHEN ts < ? THEN ts END), MIN(CASE WHEN ts >= ? THEN ts END)"
                " FROM signin WHERE tenant = ? AND ts BETWEEN ? AND ? AND interactive = 1 AND code = 0"
                f" AND country IN ({', '.join('?' * len(ids))}) GROUP BY user, user_id, country",
                (lo, lo, key, midnight, hi, *ids),
            ):
                earlier = None if before is None else datetime.fromtimestamp(before, UTC).date()
                note(names, user, user_id, country, earlier, first)
    return list(found.values())


@dataclass
class Entrance:
    """Somebody's successful sign-ins of one kind over some days."""

    user: str
    user_id: str | None
    by: str  # the app they signed in to, or the old protocol they used
    count: int
    last: datetime


def entrances(
    conn, tenant_id: int, start: datetime, end: datetime, *, clients: Iterable[str] = (), no_mfa: bool = False
) -> list[Entrance]:
    """Who signed in successfully from ``start`` to ``end`` with one of ``clients`` (by the client), or without being
    asked for MFA (by the app), most often first. Counted by the database, so it's quick for a large client."""
    where, wanted = _where(conn, tenant_id), set(clients)
    if where is None or not (wanted or no_mfa):
        return []
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    column = "client" if wanted else "app"
    found: dict[tuple[str, str], Entrance] = {}
    for month in _months(lo, hi):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is None:
                continue
            names = _names(db, key)
            ids = [i for i, name in names.items() if name in wanted]
            rule = f"client IN ({', '.join('?' * len(ids))})" if wanted else "interactive = 1 AND mfa = 0"
            for user, user_id, by, n, last in db.execute(
                f"SELECT user, user_id, {column}, COUNT(*), MAX(ts) FROM signin WHERE tenant = ? AND ts BETWEEN ? AND ?"
                f" AND code = 0 AND {rule} GROUP BY user, user_id, {column}",
                (key, lo, hi, *ids),
            ):
                upn, uid, at = names.get(user) or "", names.get(user_id) or None, datetime.fromtimestamp(last, UTC)
                one = found.setdefault((uid or upn.lower(), names[by]), Entrance(upn, uid, names[by], 0, at))
                one.count, one.last = one.count + n, max(one.last, at)
    return sorted(found.values(), key=lambda g: (-g.count, g.user, g.by))


NETWORK_BEFORE, NETWORK_AFTER = DAY, 3600  # how long before and after something a sign-in shows its address's network


def networks_at(conn, tenant_id: int, seen: Iterable[tuple[datetime, str]]) -> dict[str, int]:
    """The number of the network each address was on, by address, from a sign-in here with it around the time it was
    seen. Without the addresses no sign-in then came from, or whose network wasn't kept (before 2.15)."""
    where = _where(conn, tenant_id)
    found: dict[str, int] = {}
    if where is None:
        return found
    base, key = where
    for at, ip in dict.fromkeys(seen):
        if not ip or ip in found:
            continue
        lo, hi = int(at.timestamp()) - NETWORK_BEFORE, int(at.timestamp()) + NETWORK_AFTER
        for month in _months(lo, hi):
            with _open(_path(base, "signins", month), "signins") as db:
                row = (
                    db
                    and db.execute(
                        "SELECT m.network FROM signin s JOIN signin_more m USING (tenant, ts, id) WHERE s.tenant = ?"
                        " AND s.ts BETWEEN ? AND ? AND s.ip = ? AND m.network > 0 ORDER BY s.ts DESC LIMIT 1",
                        (key, lo, hi, ip),
                    ).fetchone()
                )
            if row:
                found[ip] = row[0]
                break
    return found


def daily_from(conn, tenant_id: int) -> date | None:
    """The first day in the tenant's daily summaries, which go back further than the sign-ins themselves."""
    where = _where(conn, tenant_id)
    if where is None:
        return None
    base, key = where
    for month in months(base, "daily"):
        with _open(_path(base, "daily", month), "daily") as db:
            row = db and db.execute("SELECT MIN(day) FROM daily WHERE tenant = ?", (key,)).fetchone()
        if row and row[0]:
            return date.fromisoformat(row[0])
    return None


@dataclass
class Totals:
    """Sign-ins over a day or a month, from the daily summaries."""

    period: str  # YYYY-MM-DD or YYYY-MM
    succeeded: int = 0
    failed: int = 0
    interrupted: int = 0
    mfa: int = 0
    single_factor: int = 0
    people: int = 0
    countries: list[str] = field(default_factory=list)

    @property
    def sign_ins(self) -> int:
        return self.succeeded + self.failed + self.interrupted


_TOTALS = "SUM(succeeded), SUM(failed), SUM(interrupted), SUM(mfa), SUM(single_factor), COUNT(DISTINCT user)"


def totals(conn, tenant_id: int, first_day: str, last_day: str) -> tuple[list[Totals], list[Totals]]:
    """Per day and per month (oldest first) from ``first_day`` to ``last_day``: what the daily summaries hold."""
    where = _where(conn, tenant_id)
    if where is None:
        return [], []
    base, key = where
    days: list[Totals] = []
    by_month: list[Totals] = []
    start = int(datetime.fromisoformat(first_day).replace(tzinfo=UTC).timestamp())
    end = int(datetime.fromisoformat(last_day).replace(tzinfo=UTC).timestamp())
    for month in reversed(_months(start, end)):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            args = (key, first_day, last_day)
            for day, *numbers in db.execute(
                f"SELECT day, {_TOTALS} FROM daily WHERE tenant = ? AND day BETWEEN ? AND ? GROUP BY day ORDER BY day",
                args,
            ):
                days.append(Totals(day, *numbers))
            row = db.execute(f"SELECT {_TOTALS} FROM daily WHERE tenant = ? AND day BETWEEN ? AND ?", args).fetchone()
            if row[0] is None:
                continue
            names = _names(db, key)
            countries = sorted(
                names.get(c) or ""
                for (c,) in db.execute(
                    "SELECT DISTINCT country FROM daily WHERE tenant = ? AND day BETWEEN ? AND ?", args
                )
            )
            by_month.append(Totals(month, *row, countries=[c for c in countries if c]))
    return days, by_month


def countries_by_day(conn, tenant_id: int, first_day: str, last_day: str) -> list[tuple[str, str]]:
    """(day, country) for each country somebody signed in from on each day, oldest first."""
    where = _where(conn, tenant_id)
    if where is None:
        return []
    base, key = where
    out: list[tuple[str, str]] = []
    start = int(datetime.fromisoformat(first_day).replace(tzinfo=UTC).timestamp())
    end = int(datetime.fromisoformat(last_day).replace(tzinfo=UTC).timestamp())
    for month in reversed(_months(start, end)):
        with _open(_path(base, "daily", month), "daily") as db:
            if db is None:
                continue
            names = _names(db, key)
            out += [
                (day, names[country])
                for day, country in db.execute(
                    "SELECT DISTINCT day, country FROM daily WHERE tenant = ? AND day BETWEEN ? AND ?"
                    " AND succeeded > 0 ORDER BY day",
                    (key, first_day, last_day),
                )
                if names.get(country)
            ]
    return out


def months_with_signins(conn, tenant_id: int) -> list[str]:
    """Months holding stored sign-ins for the tenant, newest first."""
    where = _where(conn, tenant_id)
    if where is None:
        return []
    base, key = where
    found = []
    for month in reversed(months(base, "signins")):
        with _open(_path(base, "signins", month), "signins") as db:
            if db is not None and db.execute("SELECT 1 FROM signin WHERE tenant = ? LIMIT 1", (key,)).fetchone():
                found.append(month)
    return found


def rebuild_daily(base: Path, key: int, days: Iterable[str]) -> int:
    """Rebuild the daily summaries of ``days`` from the raw sign-ins. Returns the rows written."""
    written = 0
    for day in sorted(set(days)):
        start = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())
        groups: dict[tuple[str, str, str], dict] = {}
        with _open(_path(base, "signins", _month(start)), "signins") as db:
            names = _names(db, key) if db else {}
            rows = (
                db.execute(
                    "SELECT ts, user, user_id, app, country, code, mfa, ip FROM signin"
                    " WHERE tenant = ? AND ts BETWEEN ? AND ? AND interactive = 1 ORDER BY ts",
                    (key, start, start + DAY - 1),
                ).fetchall()
                if db
                else []
            )
        for ts, user, user_id, app, country, code, mfa, ip in rows:
            upn = names.get(user) or names.get(user_id) or "Unknown"
            k = (upn.lower(), names.get(app) or "Unknown app", names.get(country) or "")
            g = groups.get(k)
            if g is None:
                g = groups[k] = {
                    "user": upn,
                    "user_id": names.get(user_id) or "",
                    "succeeded": 0,
                    "failed": 0,
                    "interrupted": 0,
                    "mfa": 0,
                    "single": 0,
                    "first": ts,
                    "last": ts,
                    "ips": Counter(),
                }
            result = signins.outcome(code)
            g[{"success": "succeeded", "failure": "failed"}.get(result, "interrupted")] += 1
            if result == "success":
                g["mfa"] += mfa == 1
                g["single"] += mfa == 0
            g["first"], g["last"] = min(g["first"], ts), max(g["last"], ts)
            if ip:
                g["ips"][ip] += 1
        path = _path(base, "daily", _month(start))
        if not groups and not path.exists():
            continue
        with _open(path, "daily", create=True) as db, transaction(db, immediate=True):
            label = _Labels(db, key)
            db.execute("DELETE FROM daily WHERE tenant = ? AND day = ?", (key, day))
            for (_, app, country), g in groups.items():
                db.execute(
                    "INSERT INTO daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        day,
                        label(g["user"]),
                        label(app),
                        label(country),
                        label(g["user_id"]),
                        g["succeeded"],
                        g["failed"],
                        g["interrupted"],
                        g["mfa"],
                        g["single"],
                        g["first"],
                        g["last"],
                        json.dumps([ip for ip, _ in g["ips"].most_common(5)]),
                    ),
                )
                written += 1
    return written


# -- Incremental collection -----------------------------------------------------------------------


@dataclass(frozen=True)
class Log:
    source: str
    path: str
    version: str
    time_field: str
    page_size: int
    write: Callable[[Path, int, list], Added]
    daily: bool = False  # keeps daily summaries
    select: str = ""  # the fields asked for; empty asks for all of them
    headers: dict[str, str] | None = None
    fallback: str = ""  # the fields to ask for instead when Microsoft refuses ``select``


# Beta, for authenticationRequirement (whether a sign-in needed MFA or only a password), which v1.0 doesn't
# have. Ask for only what ``_signin_row`` stores: Microsoft sends Deprecation and Sunset headers (sunset 31 August
# 2026, for fields it retired from beta sign-ins) when every field comes back, and none when these are selected.
SIGNIN_FIELDS = ",".join(
    (
        "id",
        "createdDateTime",
        "userPrincipalName",
        "userId",
        "userDisplayName",
        "appDisplayName",
        "appId",
        "clientAppUsed",
        "ipAddress",
        "location",
        "deviceDetail",
        "status",
        "authenticationRequirement",
        "conditionalAccessStatus",
        "appliedConditionalAccessPolicies",
        "riskLevelDuringSignIn",
        "riskState",
        "riskDetail",
        "riskEventTypes_v2",
        "isInteractive",
    )
)
# More about each sign-in (``signin_more``), from 2.15 on: Microsoft drops it after 30 days with the rest. All are only
# in beta, where a field can go without notice, so they're asked for on top of the others and left out when refused.
# None is among the fields Microsoft lists as deprecated. The last but one and two show a sign-in made with a device
# code. The last says whether it crossed into another organisation, where that one's policies count and not these.
SIGNIN_DETAILS = (
    "sessionId",
    "correlationId",
    "uniqueTokenIdentifier",
    "autonomousSystemNumber",
    "userAgent",
    "authenticationProtocol",
    "originalTransferMethod",
    "crossTenantAccessType",
)
# Without this Microsoft answers "unknownFutureValue" for how a report-only policy came out, and for many protocols.
ALL_VALUES = {"Prefer": "include-unknown-enum-members"}
SIGNIN_LOG = Log(
    "signins",
    "/auditLogs/signIns",
    "beta",
    "createdDateTime",
    1000,
    add_signins,
    daily=True,
    select=",".join((SIGNIN_FIELDS, *SIGNIN_DETAILS)),
    headers=ALL_VALUES,
    fallback=SIGNIN_FIELDS,
)
# The policies of sign-ins stored before 2.13, which didn't ask for them (``read_policies``).
POLICY_LOG = Log(
    "signin_policies",
    "/auditLogs/signIns",
    "beta",
    "createdDateTime",
    1000,
    add_policies,
    select="id,createdDateTime,conditionalAccessStatus,appliedConditionalAccessPolicies",
    headers=ALL_VALUES,
)
# The details of sign-ins stored before 2.15, which didn't ask for them (``read_details``).
DETAIL_LOG = Log(
    "signin_details",
    "/auditLogs/signIns",
    "beta",
    "createdDateTime",
    1000,
    add_details,
    select=",".join(("id", "createdDateTime", "deviceDetail", *SIGNIN_DETAILS)),
    headers=ALL_VALUES,
)
AUDIT_LOG = Log("audits", "/auditLogs/directoryAudits", "v1.0", "activityDateTime", 999, add_audits)


class _Budget(Exception):
    """The run has read as many pages as it may."""


@dataclass
class Ingest:
    """What one run read."""

    coverage: Coverage
    pages: int = 0
    read: int = 0  # events returned
    new: int = 0  # events not stored before
    budget_hit: bool = False
    gave_up: bool = False  # the deadline passed before every gap was read
    refused: bool = False  # Microsoft refused some of the fields, so the log was read without them
    failed_windows: int = 0  # one-day windows that still timed out
    failures: list[GraphError] = field(default_factory=list)


class _Reader:
    def __init__(
        self,
        ctx,
        source: Log,
        base: Path,
        key: int,
        cov: Coverage,
        now: int,
        budget: int,
        retries: int | None,
        deadline: Callable[[], Callable[[], bool]],
        only_changed: bool = False,
    ):
        self.ctx, self.src, self.base, self.key, self.cov, self.now = ctx, source, base, key, cov, now
        self.budget, self.retries, self.deadline = budget, retries, deadline
        # By day most of what's read is stored already. A day whose rows went in just before a crash waits for the
        # night, which rebuilds the summary of every day it reads.
        self.only_changed = only_changed
        self.result = Ingest(cov)
        self.select = source.select
        self.expired: Callable[[], bool] | None = None
        self.stopped = False

    def save(self) -> None:
        save_coverage(self.ctx.conn, self.ctx.tenant["id"], self.cov)

    def run(self) -> None:
        i = 0
        while i < len(self.cov.gaps) and not self.stopped:
            i = self.gap(i)

    def gap(self, i: int) -> int:
        lo, hi = self.cov.gaps[i]
        try:
            self.pages(i, lo, hi, open_top=hi == self.now)
        except _Budget:
            self.result.budget_hit = self.stopped = True
            return i
        except GraphError as exc:
            if not is_transient(exc):
                raise
            self.failed(exc)
            self.ctx.log(f"The {self.src.path} query from {_iso(lo)} failed ({exc}); reading it a day at a time")
            return self.by_day(i)
        del self.cov.gaps[i]
        self.save()
        return i

    def failed(self, exc: GraphError) -> None:
        self.result.failures.append(exc)
        if self.expired is None:
            self.expired = self.deadline()

    def pages(self, i: int, lo: int, hi: int, open_top: bool) -> None:
        f = self.src.time_field
        flt = f"{f} ge {_iso(lo)}" + ("" if open_top else f" and {f} le {_iso(hi)}")
        url: str | None = self.src.path
        params: dict | None = {"$filter": flt, "$top": str(self.src.page_size)}
        if self.select:
            params["$select"] = self.select
        while url:
            if self.result.pages >= self.budget:
                raise _Budget
            try:
                data = self.ctx.graph.get(
                    url, params, version=self.src.version, headers=self.src.headers, transient_retries=self.retries
                )
            except GraphError as exc:
                if params is None or not self.fewer_fields(exc):
                    raise
                params["$select"] = self.select
                continue
            params = None
            self.result.pages += 1
            added = self.src.write(self.base, self.key, data.get("value") or [])
            self.result.read += added.rows
            self.result.new += added.new
            days = added.changed if self.only_changed else added.days
            if self.src.daily and days:
                self.cov.pending = sorted(set(self.cov.pending) | days)
            gap = self.cov.gaps[i]
            if added.oldest is not None and added.oldest < gap[1]:
                gap[1] = max(added.oldest, gap[0])  # everything newer than the oldest event read is in
            self.save()
            url = data.get("@odata.nextLink")

    def fewer_fields(self, exc: GraphError) -> bool:
        """After Microsoft refused a request: whether to ask again, without the fields it can do without."""
        if exc.status != 400 or isinstance(exc, LicenseRequired | PermissionMissing):
            return False
        if not self.src.fallback or self.select == self.src.fallback:
            return False
        self.select, self.result.refused = self.src.fallback, True
        self.ctx.log(f"Microsoft refused some fields of {self.src.path} ({exc.message}); reading it without them")
        return True

    def by_day(self, i: int) -> int:
        lo, end = self.cov.gaps[i]
        while end > lo:
            if self.expired is not None and self.expired():
                self.result.gave_up = self.stopped = True
                return i
            start = max(end - SLICE, lo)
            self.cov.gaps[i] = [start, end]
            if start > lo:
                self.cov.gaps.insert(i + 1, [lo, start])
            self.save()
            try:
                self.pages(i, start, end, open_top=False)
            except _Budget:
                self.result.budget_hit = self.stopped = True
                return i
            except GraphError as exc:
                if not is_transient(exc):
                    raise
                self.failed(exc)
                self.result.failed_windows += 1
                self.ctx.log(f"{self.src.path} from {_iso(start)} to {_iso(end)} failed too: {exc}")
                i += 1
            else:
                del self.cov.gaps[i]
            self.save()
            end = start
        return i


def _no_deadline() -> Callable[[], bool]:
    return lambda: False


def ingest(
    ctx,
    source: Log,
    keep_days: int,
    budget: int,
    *,
    retries: int | None = None,
    deadline: Callable[[], Callable[[], bool]] = _no_deadline,
    now: datetime | None = None,
    by_day: bool = False,
    back_to: datetime | None = None,
) -> Ingest:
    """Read the log from where the last run got to, into the event files. See the module docstring.

    ``keep_days`` is how far back Microsoft keeps the log, ``budget`` the most pages this run reads.
    ``deadline`` starts a timer at the first timeout; once it says so, the rest waits for the next run.
    ``now`` is the caller's own clock reading, so the window it then checks with ``coverage.missing`` starts
    exactly where this run's coverage does (reading the clock again can land a second later and leave a
    one-second "unread" gap at the start).
    ``by_day`` reads only what came since the last read, and leaves the night's cursor where it is. It looks back to
    ``back_to``, when given, for what was listed late.
    Raises the first failure when every request failed, and anything that isn't a timeout or server
    error (no licence or permission); the cursor is saved first, so the next run carries on.
    """
    conn, tenant_id = ctx.conn, ctx.tenant["id"]
    base = root(conn)
    if base is None:
        raise RuntimeError("Activity history needs the database in a file")
    key = tenant_key(conn, tenant_id, create=True)
    now = int((now or clock()).timestamp())
    if by_day:
        cov = _day_coverage(conn, tenant_id, source.source, now, int(back_to.timestamp()) if back_to else None)
        if cov is None:
            raise RuntimeError("Nothing has been read by night yet")
    else:
        cov = coverage(conn, tenant_id, source.source)
        extend(cov, now, now - keep_days * DAY)
    reader = _Reader(ctx, source, base, key, cov, now, budget, retries, deadline, only_changed=by_day)
    reader.save()
    try:
        reader.run()
    finally:
        if cov.pending:
            rebuild_daily(base, key, cov.pending)
            cov.pending = []
        reader.save()
    result = reader.result
    if result.failures and not result.pages:
        raise result.failures[0]
    return result


def _read_again(
    ctx,
    source: Log,
    told_by: Callable,
    keep_days: int,
    budget: int,
    retries: int | None = None,
    deadline: Callable[[], Callable[[], bool]] = _no_deadline,
    now: datetime | None = None,
) -> Ingest | None:
    """Ask once more for the sign-ins stored before ``source``'s fields were asked for. Newest first, at most ``budget``
    pages a run, and each run carries on from the last until Microsoft no longer keeps the rest. None when there's
    nothing to read. A client added since has them from its first read."""
    conn, tenant_id = ctx.conn, ctx.tenant["id"]
    where = _where(conn, tenant_id)
    if where is None:
        return None
    base, key = where
    now = int((now or clock()).timestamp())
    floor = now - keep_days * DAY
    cov = coverage(conn, tenant_id, source.source)
    if cov.read_to is None:
        newest = _newest_untold(base, key, floor, now, told_by)
        if newest is None:
            return None
        cov.since, cov.read_to = floor, newest or now
        cov.gaps = [[floor, newest]] if newest else []
        save_coverage(conn, tenant_id, cov)
    cov.gaps = [[max(lo, floor), hi] for lo, hi in cov.gaps if hi > floor]
    if not cov.gaps:
        return None
    reader = _Reader(ctx, source, base, key, cov, now, budget, retries, deadline)
    try:
        reader.run()
    finally:
        reader.save()
    return reader.result


def read_policies(ctx, keep_days: int, budget: int, **how) -> Ingest | None:
    """Which policies applied to each sign-in stored before 2.13 (``_read_again``)."""
    return _read_again(ctx, POLICY_LOG, _policies_told, keep_days, budget, **how)


def read_details(ctx, keep_days: int, budget: int, **how) -> Ingest | None:
    """``SIGNIN_DETAILS`` and the device of each sign-in stored before 2.15 (``_read_again``)."""
    return _read_again(ctx, DETAIL_LOG, _details_told, keep_days, budget, **how)


# -- Housekeeping: retention, deleting a tenant, counts -------------------------------------------


def _older(
    db: sqlite3.Connection, store: str, cutoff: int, count_only: bool, batch: int = 5000, only: Only = None
) -> int:
    """Rows older than ``cutoff`` in one file: counted, or deleted in batches. ``only`` limits it to some
    tenants' rows."""
    table = TABLE[store]
    whose, keys = _whose(only)
    if store == "daily":
        where, args = f"day < ?{whose}", (_day(cutoff), *keys)
    else:
        where, args = f"ts < ?{whose}", (cutoff, *keys)
    if count_only:
        return db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]
    if store in COUNTS:
        with transaction(db, immediate=True):
            db.execute(f"DELETE FROM {COUNTS[store]} WHERE day < ?{whose}", (_day(cutoff), *keys))
    cols, done = ", ".join(_key(store)), 0
    for name in (*_beside(db, store), table):  # the store's own last, so what's counted and deleted is its rows
        done = 0
        while True:
            with transaction(db, immediate=True):
                n = db.execute(
                    f"DELETE FROM {name} WHERE ({cols}) IN (SELECT {cols} FROM {name} WHERE {where} LIMIT ?)",
                    (*args, batch),
                ).rowcount
            done += n
            if n < batch:
                break
    return done


# Whose rows a delete is about, by tenant key: ("IN", keys), ("NOT IN", keys), or None for everyone's.
Only = tuple[str, tuple[int, ...]] | None


def _whose(only: Only) -> tuple[str, tuple[int, ...]]:
    if only is None:
        return "", ()
    how, keys = only
    return f" AND tenant {how} ({','.join('?' * len(keys))})", keys


def _key(store: str) -> tuple[str, ...]:
    return ("tenant", "day", "user", "app", "country") if store == "daily" else ("tenant", "ts", "id")


def _rows(db: sqlite3.Connection, store: str) -> int:
    return db.execute(f"SELECT COUNT(*) FROM {TABLE[store]}").fetchone()[0]


def prune(
    conn,
    store: str,
    cutoff: datetime | None,
    dry_run: bool = False,
    own: dict[int, datetime | None] | None = None,
    keep: Iterable[int] = (),
) -> int:
    """Delete (or count) a store's rows older than ``cutoff`` (None: keep them). ``own`` gives the tenants (by
    tenant ID) that have a cutoff of their own, None again meaning theirs are kept. So are those of the tenant keys
    in ``keep``, as in ``sweep``: nothing here says how long a client that a restore left out had its history kept.

    A month every tenant is done with goes as a whole file. Until then only the rows of the tenants done with it
    are deleted, with the names and addresses kept for them in the file's label table."""
    base = root(conn)
    scopes: list[tuple[int | None, Only]] = []
    by_edge: dict[int | None, list[int]] = {}
    for tenant_id, when in (own or {}).items():
        if (key := tenant_key(conn, tenant_id)) is not None:
            by_edge.setdefault(None if when is None else int(when.timestamp()), []).append(key)
    if keep:
        by_edge.setdefault(None, []).extend(keep)
    theirs = tuple(sorted(k for keys in by_edge.values() for k in keys))
    scopes.append((None if cutoff is None else int(cutoff.timestamp()), ("NOT IN", theirs) if theirs else None))
    scopes += [(edge, ("IN", tuple(keys))) for edge, keys in by_edge.items()]
    pruned = [(edge, only) for edge, only in scopes if edge is not None]
    if not pruned:
        return 0
    newest = max(edge for edge, _ in pruned)
    whole = min(edge for edge, _ in pruned) if len(pruned) == len(scopes) else None
    total = 0
    for month in months(base, store):
        first, after = _month_bounds(month)
        if first >= newest:
            break
        path = _path(base, store, month)
        if whole is not None and after <= whole:
            with _open(path, store) as db:
                total += _rows(db, store) if db else 0
            if not dry_run:
                _remove(path)
            continue
        empty = False
        with _open(path, store) as db:
            if db is None:
                continue
            for edge, only in pruned:
                if first >= edge:
                    continue
                if after > edge or dry_run or only is None:
                    total += _older(db, store, edge, dry_run, only=only)
                else:
                    total += _clear(db, store, only)
                    empty = empty or _holds_nothing(db, store)
        if empty:
            _remove(path)
    return total


def _clear(db: sqlite3.Connection, store: str, only: Only) -> int:
    """Delete everything one file holds for some tenants: rows, counts and labels. Returns the rows deleted."""
    whose, keys = _whose(only)
    db.execute("PRAGMA secure_delete = ON")
    with transaction(db, immediate=True):
        for name in _beside(db, store):
            db.execute(f"DELETE FROM {name} WHERE 1 = 1{whose}", keys)
        deleted = db.execute(f"DELETE FROM {TABLE[store]} WHERE 1 = 1{whose}", keys).rowcount
        if store in COUNTS:
            db.execute(f"DELETE FROM {COUNTS[store]} WHERE 1 = 1{whose}", keys)
        db.execute(f"DELETE FROM label WHERE 1 = 1{whose}", keys)
    # The deleted rows' old pages are in the file until the WAL is written back, even while the worker holds
    # the file open.
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return deleted


def _holds_nothing(db: sqlite3.Connection, store: str) -> bool:
    tables = (TABLE[store], *((COUNTS[store],) if store in COUNTS else ()), *_beside(db, store))
    return not any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in tables)


def _delete_store(base: Path | None, store: str, key: int) -> int:
    """Delete one tenant key's rows from every file of one store. Returns the rows deleted."""
    deleted = 0
    for month in months(base, store):
        path = _path(base, store, month)
        with _open(path, store) as db:
            if db is None:
                continue
            deleted += _clear(db, store, ("IN", (key,)))
            empty = _holds_nothing(db, store)
        if empty:
            _remove(path)
    return deleted


def trim_coverage(conn, source: str, before: datetime | None, own: dict[int, datetime | None] | None = None) -> int:
    """After retention removed ``source``'s history from before ``before`` (None: it's all kept): every tenant's
    history now starts there, or at its date in ``own``, so pages stop saying it's "detailed from" a date it no
    longer holds, and gaps or lost stretches older than that are forgotten. Returns how many tenants moved."""
    own = own or {}
    moved = 0
    for (tenant_id,) in conn.execute("SELECT tenant_id FROM event_cursors WHERE source = ?", (source,)).fetchall():
        start = own.get(tenant_id, before)
        if start is None:
            continue
        edge = int(start.timestamp())
        cov = coverage(conn, tenant_id, source)
        if cov.since is None or cov.since >= edge:
            continue
        cov.since = edge
        cov.gaps = [[max(lo, edge), hi] for lo, hi in cov.gaps if hi > edge]
        cov.lost = [[max(lo, edge), hi] for lo, hi in cov.lost if hi > edge]
        save_coverage(conn, tenant_id, cov)
        moved += 1
    return moved


def delete_tenant(base: Path | None, key: int) -> int:
    """Delete every event of one tenant key from every file. Returns the rows deleted."""
    return sum(_delete_store(base, store, key) for store in STORES)


def delete_activity(conn, tenant_id: int) -> int:
    """Delete what the audit log collected for a tenant (its records and counts, and the admin changes kept
    besides) and forget how far its feed was read. Returns the records deleted."""
    with transaction(conn, immediate=True):
        conn.execute("DELETE FROM event_cursors WHERE tenant_id = ? AND source LIKE 'activity:%'", (tenant_id,))
    where = _where(conn, tenant_id)
    if where is None:
        return 0
    base, key = where
    return _delete_store(base, "activity", key) + _delete_store(base, "adminrecords", key)


def delete_log(conn, tenant_id: int, store: str) -> int:
    """Delete a tenant's rows of one store and forget how far the log of that name was read. Returns the rows
    deleted."""
    with transaction(conn, immediate=True):
        conn.execute("DELETE FROM event_cursors WHERE tenant_id = ? AND source = ?", (tenant_id, store))
    where = _where(conn, tenant_id)
    return _delete_store(where[0], store, where[1]) if where else 0


def sweep(conn, keep=()) -> int:
    """Delete rows whose tenant key is no longer in ``event_tenants`` (a delete that stopped part-way), but not those
    of the keys in ``keep``: a restore left their clients out, and undoing it needs them
    (``backup_copies.kept_history``)."""
    base = root(conn)
    found = keys_on_disk(base)
    # Read last: a tenant whose first events were stored meanwhile is one of these.
    known = {r[0] for r in conn.execute("SELECT id FROM event_tenants")}
    return sum(delete_tenant(base, key) for key in sorted(found - known - set(keep)))


def keys_on_disk(base: Path | None) -> set[int]:
    """Every tenant key that any file has rows of."""
    found: set[int] = set()
    for store in STORES:
        for month in months(base, store):
            with _open(_path(base, store, month), store) as db:
                if db is not None:
                    # An older version, put back for a while, deletes a tenant's labels but not what's beside.
                    for table in ("label", *_beside(db, store)):
                        found |= {r[0] for r in db.execute(f"SELECT DISTINCT tenant FROM {table}")}
    return found


def counts(conn, tenant_id: int, stores: Iterable[str] = STORES) -> dict[str, int]:
    """How many rows each store (or each of ``stores``) holds for a tenant."""
    where = _where(conn, tenant_id)
    out = dict.fromkeys(stores, 0)
    if where is None:
        return out
    base, key = where
    for store in out:
        for month in months(base, store):
            with _open(_path(base, store, month), store) as db:
                if db is not None:
                    out[store] += db.execute(
                        f"SELECT COUNT(*) FROM {TABLE[store]} WHERE tenant = ?", (key,)
                    ).fetchone()[0]
    return out


def first_day(conn, tenant_id: int) -> date | None:
    """The first day the tenant has any stored event."""
    where = _where(conn, tenant_id)
    if where is None:
        return None
    base, key = where
    days = []
    for store in ("signins", "audits"):
        for month in months(base, store):
            with _open(_path(base, store, month), store) as db:
                row = (
                    db.execute(f"SELECT MIN(ts) FROM {TABLE[store]} WHERE tenant = ?", (key,)).fetchone()
                    if db
                    else None
                )
            if row and row[0] is not None:
                days.append(datetime.fromtimestamp(row[0], UTC).date())
                break
    return min(days) if days else None
