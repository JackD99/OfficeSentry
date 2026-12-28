"""Reading Intune's, Windows 365's and the provisioning log into their stores.

``event_cursors`` says how far each is read, as for the other logs (``events.ingest``). Microsoft doesn't say what order
these come in, so nothing is taken from it: a stretch of time counts as read once its last page is in. Stretches start
long, and are cut down where there's more than ``MOST`` pages. Each record is cleaned (``Log.clean``) before anything is
written, and what couldn't be cleaned is only counted.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from .. import events, extra_data
from ..graph import GraphError, is_transient
from . import devices, entries, provisioning
from .entries import Entry

log = logging.getLogger(__name__)

HOUR = 3600
DAY = events.DAY
OVERLAP = DAY  # read once more each night: some are listed hours late, and one read twice is stored once
MOST = 10  # pages of one stretch, before it's cut down
SHORTER = 8  # to this part of it, so a week is down to an hour in three goes
BUDGET = 100  # pages in one run, and the most of one hour, which is never left half read
FAILURES = 3  # stretches in a row Microsoft didn't answer for, before the rest waits for the next night


@dataclass(frozen=True)
class Log:
    item: str  # its key in ``extra_data.ITEMS``
    store: str
    title: str
    path: str
    permission: str
    back: int  # days the first reading goes back
    stretch: int  # days asked for at once
    clean: Callable[[dict], Entry | None]
    same: Callable[[Entry], tuple | None] = lambda e: None  # what's kept once a month


INTUNE = Log(
    "intune_log",
    "intune",
    "Intune's log of changes",
    "/deviceManagement/auditEvents",
    "DeviceManagementApps.Read.All",
    365,
    7,
    devices.entry,
)
PROVISIONING = Log(
    "provisioning_log",
    "provisioning",
    "Entra's log of accounts in other systems",
    "/auditLogs/provisioning",
    "AuditLog.Read.All",
    30,  # all Microsoft keeps
    1,
    provisioning.entry,
    provisioning.same,
)
CLOUD_PCS = Log(
    "cloud_pc_log",
    "cloudpcs",
    "Windows 365's log of changes",
    "/deviceManagement/virtualEndpoint/auditEvents",
    "CloudPC.Read.All",
    365,
    7,
    devices.entry,
)
LOGS = (INTUNE, PROVISIONING, CLOUD_PCS)


@dataclass
class Read:
    pages: int = 0
    new: int = 0
    unclear: int = 0  # records that couldn't be cleaned, so nothing of them is kept
    cut: int = 0  # hours with more than a run reads
    failed: GraphError | None = None  # the last time Microsoft didn't answer
    stopped: bool = False  # the client was switched off on the way


class _Full(Exception):
    """The run has read as many pages as it may."""


class _Off(Exception):
    """It isn't kept for the client any more."""


class _Many(Exception):
    """There's more in this stretch than is read at once."""


class Reader:
    def __init__(self, ctx, source: Log, now: datetime | None = None, budget: int = BUDGET):
        self.ctx, self.src, self.budget = ctx, source, budget
        self.conn, self.tenant_id = ctx.conn, ctx.tenant["id"]
        self.now = int((now or events.clock()).timestamp())
        self.out = Read()
        self.known: dict[str, set[tuple]] = {}

    def run(self) -> Read:
        base = events.root(self.conn)
        if base is None:
            raise RuntimeError("Activity history needs the database in a file")
        self.base, self.key = base, events.tenant_key(self.conn, self.tenant_id, create=True)
        self.cov = events.coverage(self.conn, self.tenant_id, self.src.store)
        before = self.cov.read_to
        events.extend(self.cov, self.now, self.now - self.src.back * DAY, overlap=0)
        try:
            self._gaps()  # which saves what it's read: until then this run hasn't been
            if before is not None and self.out.failed is None:
                try:
                    self._again(before - OVERLAP, before)
                except GraphError as exc:  # what's new is in by now
                    self.out.failed = exc
        except _Full:
            self.ctx.log(f"{self.src.title}: {self.out.pages} pages read, the rest is read next time")
        except _Off:
            self.out.stopped = True
            self._forget()
        return self.out

    # -- Time ------------------------------------------------------------------------------------------------

    def _gaps(self) -> None:
        """Newest first, so a run that stops early has read what's most likely to be asked about."""
        i = failures = 0
        span = self.src.stretch * DAY
        while i < len(self.cov.gaps):
            lo, hi = self.cov.gaps[i]
            start = max(lo, hi - span)
            try:
                pages = self._stretch(start, hi, whole=hi - start <= HOUR)
            except _Many:
                span = max((hi - start) // SHORTER, HOUR)
                continue
            except GraphError as exc:
                if not is_transient(exc):
                    raise
                self.out.failed = exc
                if hi - start > DAY:
                    span = DAY  # a shorter stretch may do
                    continue
                failures += 1
                if failures == FAILURES:
                    return
                if start > lo:  # it stays a gap, for the next run
                    self.cov.gaps[i : i + 1] = [[start, hi], [lo, start]]
                i += 1
                continue
            failures = 0
            if start > lo:
                self.cov.gaps[i][1] = start
            else:
                del self.cov.gaps[i]
            self._save()
            if pages <= MOST // 4:
                span = min(span * 2, self.src.stretch * DAY)

    def _again(self, lo: int, hi: int) -> None:
        """Read what's been read already once more, for what was listed late. It comes last, or a client with a lot to
        read would never get any further back."""
        while hi > lo:
            start = max(lo, hi - DAY)
            try:
                self._stretch(start, hi, whole=hi - start <= HOUR)
            except _Many:
                for end in range(hi, start, -HOUR):
                    self._stretch(max(start, end - HOUR), end, whole=True)
            hi = start

    def _stretch(self, lo: int, hi: int, whole: bool) -> int:
        """Read everything from ``lo`` to ``hi``. How many pages that was."""
        f = "activityDateTime"
        # A second wider each way: the provisioning log is only documented to answer to gt and lt.
        params: dict | None = {"$filter": f"{f} gt {events._iso(lo - 1)} and {f} lt {events._iso(hi + 1)}"}
        url: str | None = self.src.path
        pages = 0
        while url:
            if pages == MOST and not whole:
                raise _Many
            if whole and pages == self.budget:  # an hour with more than a whole run reads would never be done
                self.out.cut += 1
                return pages
            if self.out.pages >= self.budget and not (whole and pages):
                raise _Full
            data = self.ctx.graph.get(url, params, transient_retries=2)
            params = None
            pages += 1
            self.out.pages += 1
            self._store(data.get("value"))
            url = data.get("@odata.nextLink")
        return pages

    # -- Keeping ---------------------------------------------------------------------------------------------

    def _still(self) -> None:
        if not extra_data.keeps(self.conn, self.tenant_id, self.src.item):
            raise _Off

    def _save(self) -> None:
        self._still()
        events.save_coverage(self.conn, self.tenant_id, self.cov)
        self._still()  # or a client switched off just now would keep a cursor, and skip what was deleted

    def _forget(self) -> None:
        """What was written while the client was being switched off goes, if the rest was to."""
        row = extra_data.last_for(self.conn, self.tenant_id)
        if row is None or row["forget_at"] is not None:
            events.delete_log(self.conn, self.tenant_id, self.src.store)

    def _store(self, records) -> None:
        found = []
        for record in records if isinstance(records, list) else ():
            try:
                e = self.src.clean(record)
            except Exception as exc:  # its text could hold what was in the record, so only its type is noted
                log.warning("A record of %s couldn't be read: %s", self.src.path, type(exc).__name__)
                self.out.unclear += 1
                continue
            if e is not None:
                found.append(e)
        self._still()
        self.out.new += entries.add(self.base, self.src.store, self.key, self._once(found)).new
        self._still()

    def _once(self, found: Iterable[Entry]) -> list[Entry]:
        out = []
        for e in found:
            same = self.src.same(e)
            if same is None:
                out.append(e)
                continue
            month = same[0]
            if month not in self.known:
                self.known[month] = self._stored(month)
            if same not in self.known[month]:
                self.known[month].add(same)
                out.append(e)
        return out

    def _stored(self, month: str) -> set[tuple]:
        start, end = events._month_bounds(month)
        held = entries.between(
            self.conn,
            self.tenant_id,
            self.src.store,
            datetime.fromtimestamp(start, UTC),
            datetime.fromtimestamp(end - 1, UTC),
        )
        return {s for e in held if (s := self.src.same(e))}
