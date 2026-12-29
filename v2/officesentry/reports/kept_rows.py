"""Every row of each client's reports, kept ready for the pages that list them for every client.

"Every row" builds a report for each client on it, and at 150 clients that took the page 2 to 10 seconds each time
somebody opened it. So the worker keeps each report as it builds it (``precomputed.refresh``): what it holds besides
rows in ``kept_reports``, and the rows of each table in ``kept_tables``. The page stacks those
(``rollups.all_rows``), and reads the rows of the one table it shows.

**Who sees them.** What's kept is one client's own report, never several clients' rows together. A page asks for it
only for the clients its reader opens (``scoped_tenants``), after its own check that they open the report. A report
that draws on others says less to somebody who can't open those, so they never get a kept one: it's built for them
(``data_reports.fullest``).

**When they're used.** ``fingerprint`` is what the report's rollup is checked against (``precomputed.Rows``): the
last collection, the day and so on. ``fixed`` is everything else a report reads that isn't collected: the settings,
prices and choices in ``SETTINGS`` and ``choices``. ``tests/test_kept_rows.py`` reads what each report asks the
database for, and fails on something that's in neither.

* Both the same: the rows are what the page would build now.
* Only ``fixed`` the same: the client has been collected since, say. The page builds the report when it has the time,
  and otherwise shows the older rows and says when they're from, for at most ``OLD``.
* ``fixed`` different: never shown. Phone numbers may be hidden since, or Azure or extra data switched off.

**What isn't kept**: file and mailbox activity (``NOT_KEPT``), which somebody opted in to keep in one place for a time
they chose, and a report over ``MOST`` bytes, so that one large client can't fill a small server's disk. Those are built
when they're asked for, as before. A backup leaves the rows out (``backups.py``): the worker makes them again.
They go with the client, when it's archived, and once they're too old to show (``forget_old``).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import zlib
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta

from .. import client_settings, extra_data
from ..db import is_locked, transaction, utcnow
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from . import data_reports
from .data_reports import Chart, DataReport, Lapsed, Link, Many, PageLink, RowsLink, Section, Seen, UserLink
from .identity_reports import Money
from .precomputed import Allowance, Rows, queue_missing

log = logging.getLogger(__name__)

NOT_KEPT = frozenset({"files-and-mailboxes"})
MOST = 4_000_000  # bytes, compressed: about 200,000 rows
OLD = timedelta(days=2)  # rows from before that are never shown, whatever they'd say about themselves
WAIT = 1.0  # the seconds a page may spend building what the worker hasn't yet, before it shows older rows

# What reports read from the settings, besides those named "retention." and "prices.".
SETTINGS = (
    "audit_addon",
    "brand_name",  # who confirmed a change (our_name.py)
    "currency",
    "domain_lookups",
    "laptops.price",
    "laptops.replace_years",
    "live_test_client_id",
    "phone_numbers.full",
    "sso_client_id",
)


def keeps(key: str) -> bool:
    """Whether a report's rows, and how many it has, may be stored ready-made."""
    made = data_reports.source_of(key)
    return key not in NOT_KEPT and (made is None or made.kept)


# -- One cell, as JSON ----------------------------------------------------------------------------

# Text, a number or nothing is kept as it is, and what's more than that as [what it is, its text or number, the rest].
_PLAIN = frozenset({str, int, float, bool, type(None)})
_CELLS: dict[type, tuple[str, Callable, Callable]] = {
    UserLink: ("user", lambda v: [str(v), v.page_href], UserLink),
    PageLink: ("page", lambda v: [str(v), v.page_href], PageLink),
    RowsLink: ("rows", lambda v: [str(v), v.page_href], RowsLink),
    Seen: ("seen", lambda v: [str(v), v.days], Seen),
    Lapsed: ("lapsed", lambda v: [str(v), v.was], Lapsed),
    Money: ("money", lambda v: [float(v), v.currency], Money),
    Link: ("link", lambda v: [v.text, v.href, v.page_href], Link),
    Many: ("many", lambda v: [v.parts, v.summary, v.hrefs], lambda *kept: _many(*kept)),
}
_BY_NAME = {name: make for name, _, make in _CELLS.values()}


class CannotKeep(TypeError):
    """A cell of a kind this doesn't know. Its report is built when it's asked for, not kept as something less."""


def _many(parts: list[str], summary: str, hrefs: dict[str, str]) -> Many:
    out = Many(parts, summary)
    out.hrefs = hrefs
    return out


def _pack(value):
    if type(value) in _PLAIN:
        return value
    if (kind := _CELLS.get(type(value))) is None:
        raise CannotKeep(type(value).__name__)
    return [kind[0], *kind[1](value)]


def _unpack(kept):
    return _BY_NAME[kept[0]](*kept[1:]) if type(kept) is list else kept


# -- What a report was built from -----------------------------------------------------------------


def shared(conn) -> list:
    """What every client's reports read that isn't collected."""
    marks = ",".join("?" * len(SETTINGS))
    rows = conn.execute(
        "SELECT key, value FROM settings WHERE key LIKE 'retention.%' OR key LIKE 'prices.%'"
        f" OR key IN ({marks}) ORDER BY key",
        SETTINGS,
    )
    return [list(r) for r in rows]


def choices(conn, tenant) -> list:
    """What somebody chose for one client that its reports read."""
    azure = conn.execute("SELECT on_at, confirmed_at, off_at FROM azure_access WHERE tenant_id = ?", (tenant["id"],))
    keys = (*client_settings.RETENTION_KEYS, *client_settings.REPORT_KEYS, client_settings.MARGIN_KEY)
    own = client_settings.given(conn, tenant["id"], keys)
    tools = conn.execute(
        "SELECT tool, allowed_at FROM allowed_ai_tools WHERE tenant_id = ? ORDER BY tool", (tenant["id"],)
    )
    told = extra_data.stamp(conn, tenant["id"])
    return [[list(r) for r in azure], sorted(own.items()), [list(r) for r in tools], told]


class Kept:
    """One report's kept rows for a list of clients: ``report`` gives one client's, as ``data_reports.build`` would.

    ``wait`` is how long a page may spend on those the worker hasn't got to; None is as long as it takes, for a
    download, which is never older than its page would be. Afterwards ``older`` has the clients whose rows are from
    before, with when they were built, and ``late`` those there's nothing for yet. The worker has been asked for both.
    """

    def __init__(self, conn, key: str, tenants, now: datetime | None = None, wait: float | None = None):
        self.conn, self.key, self.now = conn, key, now or datetime.now(UTC)
        self.allowance = None if wait is None else Allowance(wait)
        self.older: list[tuple[dict, str]] = []
        self.late: list[dict] = []
        self._rows = Rows(conn, f"rollup:{key}", tenants, self.now)
        self._settings = shared(conn)
        ids = [t["id"] for t in tenants]
        marks = ",".join("?" * len(ids))
        found = conn.execute(
            f"SELECT * FROM kept_reports WHERE report = ? AND tenant_id IN ({marks})", (key, *ids)
        ).fetchall()
        self._stored = {r["tenant_id"]: r for r in found}

    def stamps(self, tenant) -> tuple[str, str]:
        """(``fixed``, ``fingerprint``) of what the client's report would be built from now."""
        code, _day, *others = self._rows.shared
        fixed = [code, others, self._settings, tenant["capabilities"], tenant["cloud"], choices(self.conn, tenant)]
        return json.dumps(fixed), self._rows.fingerprint(tenant)

    def current(self, tenant) -> bool:
        hit = self._stored.get(tenant["id"])
        return hit is not None and (hit["fixed"], hit["fingerprint"]) == self.stamps(tenant)

    def report(self, tenant, opens: data_reports.Opens | None, build: Callable[[], DataReport]) -> DataReport | None:
        """This client's report: as it's kept while that's what ``build`` would give, and otherwise from ``build``, or
        from before when there's no time for that. None when there's nothing to show yet."""
        if not keeps(self.key) or not data_reports.fullest(self.key, opens):
            return build()
        hit = self._stored.get(tenant["id"])
        fixed, latest = self.stamps(tenant)
        usable = hit is not None and hit["fixed"] == fixed
        if usable and hit["fingerprint"] == latest:
            return self._read(tenant, hit)
        if self.allowance is None:
            return build()
        if (made := self.allowance.build(tenant, build)) is not None:
            return made
        if usable and self.now - parse_ts(hit["built_at"]) <= OLD:
            self.older.append((dict(tenant), hit["built_at"]))
            return self._read(tenant, hit)
        self.late.append(dict(tenant))
        return None

    def ask_for_missing(self) -> None:
        """Ask the worker for what the page had no time to build."""
        if self.allowance is not None:
            queue_missing(self.conn, self.allowance.late)

    def _read(self, tenant, hit) -> DataReport:
        head = json.loads(zlib.decompress(hit["head"]))
        made = data_reports.source_of(self.key)
        title, description = (made.title, made.description) if made else data_reports.REPORTS[self.key][:2]
        report = DataReport(self.key, title, description, dict(tenant), parse_ts(hit["built_at"]))
        report.unavailable = head["unavailable"]
        report.sources = [tuple(s) for s in head["sources"]]
        for place, kept in enumerate(head["sections"]):
            chart = kept.pop("chart")
            section = Section(**{k: tuple(v) if type(v) is list and k != "columns" else v for k, v in kept.items()})
            section.chart = (
                Chart(**{k: tuple(v) if type(v) is list else v for k, v in chart.items()}) if chart else None
            )
            section.kept = (tenant["id"], place)
            report.sections.append(section)
        return report

    def fill(self, section: Section) -> bool:
        """Read the rows of a table ``report`` gave. Until then it only says how many there are (``unmade``). False when
        they've been made again or deleted since: the rows there now may have other columns, so it has to be built."""
        if section.kept is None or not section.unmade:
            return True
        tenant_id, place = section.kept
        hit = self._stored[tenant_id]
        row = self.conn.execute(
            "SELECT t.data FROM kept_tables t JOIN kept_reports r ON r.tenant_id = t.tenant_id AND r.report = t.report"
            " WHERE t.tenant_id = ? AND t.report = ? AND t.place = ? AND r.head = ? AND r.fixed = ?"
            " AND r.fingerprint = ? AND r.built_at = ?",
            (tenant_id, self.key, place, hit["head"], hit["fixed"], hit["fingerprint"], hit["built_at"]),
        ).fetchone()
        if row is None:
            return False
        section.flags, rows = json.loads(zlib.decompress(row["data"]))
        section.rows = [[_unpack(v) for v in cells] for cells in rows]
        section.unmade = 0
        return True


# -- Worker ---------------------------------------------------------------------------------------

_SAID = ("title", "columns", "intro", "empty", "compare", "optional", "optional_across", "private", "about")


def refresh(
    conn, tenant, key: str, snap: TenantSnapshot, report: Callable[[], DataReport], rebuild: bool = False
) -> None:
    """Keep a client's report, if what's kept is out of date. ``report`` gives it, built without links for somebody who
    opens everything."""
    if not keeps(key):
        return
    kept = Kept(conn, key, [tenant])
    if not rebuild and kept.current(tenant):
        return
    fixed, latest = kept.stamps(tenant)  # before it's built: a collection that ends meanwhile makes it out of date
    built = report()
    if built.failed:
        _forget(conn, tenant["id"], key)  # the page tries again, and says what's wrong
        return
    try:
        head, tables = _packed(snap, built)
    except CannotKeep as exc:
        log.warning("The %s report can't be kept: it has a cell of kind %s", key, exc)
        head, tables = None, []
    if head is None or sum(map(len, tables)) > MOST:
        _forget(conn, tenant["id"], key)
        return
    try:
        with transaction(conn):
            _forget(conn, tenant["id"], key)
            conn.execute(
                "INSERT INTO kept_reports (tenant_id, report, fixed, fingerprint, head, built_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (tenant["id"], key, fixed, latest, head, utcnow()),
            )
            conn.executemany(
                "INSERT INTO kept_tables (tenant_id, report, place, data) VALUES (?, ?, ?, ?)",
                [(tenant["id"], key, place, data) for place, data in enumerate(tables) if data],
            )
    except sqlite3.OperationalError as exc:
        if not is_locked(exc):
            raise
        log.warning("Couldn't keep the %s rows of tenant %s", key, tenant["id"], exc_info=True)


def _squeezed(value) -> bytes:
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return zlib.compress(text.encode("utf-8", "surrogatepass"))


def _packed(snap: TenantSnapshot, report: DataReport) -> tuple[bytes, list[bytes]]:
    sections, tables = [], []
    for s in report.sections:
        # Linked in a copy: What changed compares the report's own cells with a month ago's.
        rows = [[_apart(v) for v in row] for row in s.rows]
        data_reports.link(snap, [replace(s, rows=rows)])
        said = {name: getattr(s, name) for name in _SAID}
        sections.append(said | {"chart": asdict(s.chart) if s.chart else None, "unmade": len(rows) + s.unmade})
        flags = s.flags or [None] * len(rows)
        tables.append(_squeezed([flags, [[_pack(v) for v in row] for row in rows]]) if rows else b"")
    head = {"unavailable": report.unavailable, "sources": report.sources, "sections": sections}
    return _squeezed(head), tables


def _apart(value):
    """A cell that linking can change without changing the report's own."""
    return _many(value.parts, value.summary, dict(value.hrefs)) if type(value) is Many else value


def _forget(conn, tenant_id: int, key: str) -> None:
    conn.execute("DELETE FROM kept_reports WHERE tenant_id = ? AND report = ?", (tenant_id, key))


def forget(conn, tenant_id: int | None = None) -> None:
    """Drop every kept row of a client, or of all of them: what they were built from has been deleted."""
    where, args = ("", ()) if tenant_id is None else (" WHERE tenant_id = ?", (tenant_id,))
    conn.execute(f"DELETE FROM kept_reports{where}", args)


def forget_old(conn) -> None:
    """Drop rows from before ``OLD``, which are never shown: of an archived client, say, which the worker leaves alone.
    Kept any longer, they'd outlive what they were made from."""
    edge = (datetime.now(UTC) - OLD).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM kept_reports WHERE built_at < ?", (edge,))
