"""Is it Microsoft, or is it us? When Microsoft changes something, the same data source stops working for most clients
on the same night. Each of them then looks broken, and none is. ``find`` tells that from one client's own problem.

Every run keeps what stopped it, or part of it (``faults.py``): Microsoft's answer and the call it was to, or
where Office Sentry's code gave up on an answer. A fault is **shared** when the last read of a source has the very same
one at ``MIN_CLIENTS`` clients or more, and at more than half of those it's read for. What a client or an MSP has to put
right never counts, however many it happens to:

* signing in (the certificate, the app, consent), a missing licence, too many requests, and this server's own disk,
  database or connection;
* a refusal (403), unless it worked before and the permission and role it needs are still in place there;
* part of a source, unless that part was read before.

Everything's judged over all clients, whoever asks, and then narrowed to the ones they see (``Found.only``).

A shared fault is said once (``web/shared_faults.py``, ``system_health``, ``system_alerts``), and isn't counted against
any client: ``covers`` is what a client's own state asks. ``verdict`` is what the alert about one failed run asks, since
the first client to fail can't know yet whether the rest will.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from . import capabilities, faults, formatting, permission_batch, store
from .collectors import REGISTRY
from .faults import DOWN, OURS, REFUSED, SILENT
from .text import listed, plural, verb
from .times import ISO, parse_iso

MIN_CLIENTS = 3  # fewer failing alike is a coincidence
WINDOW = timedelta(hours=36)  # one night's reads, and the retries after them
WAIT = timedelta(hours=3)  # the longest an alert about one client waits to see how the others get on
WIDE = 3  # more sources than this without any answer is the server's connection, not Microsoft

# -- What's shared -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fault:
    """One source, stopped the same way at most clients."""

    collector: str
    kind: str
    what: str
    where: str
    whole: bool  # the source wasn't read at all, rather than a part of it
    clients: tuple[int, ...]  # where it stopped
    read_for: tuple[int, ...]  # the clients the source is read for
    since: datetime  # when it first failed at most of them
    trying: bool = False  # it's tried again by itself soon
    updated: str = ""  # the version it started with, when that was the first night of a new one
    said: tuple[str, ...] = ()  # Microsoft's words, client by client

    @property
    def key(self) -> str:
        return faults.key({"what": self.what, "where": self.where})

    @property
    def title(self) -> str:
        return REGISTRY[self.collector].title

    @property
    def theirs(self) -> bool:
        """Microsoft isn't answering, rather than answering something else than it did."""
        return self.kind in (DOWN, SILENT)

    @property
    def where_at(self) -> str:
        """ "at 31 of 33 clients", "at your client"."""
        n, of_all = len(self.clients), len(self.read_for)
        if of_all == 1:
            return "at your client"
        return f"at {'all' if n == of_all else f'{n} of'} {plural(of_all, 'client')}"

    @property
    def day(self) -> str:
        return day(self.since)

    def sentence(self) -> str:
        read = "hasn't been read" if self.whole else "has only been read in part"
        return f"{self.title} {read} {self.where_at} since {self.day}"


@dataclass(frozen=True)
class Found:
    faults: tuple[Fault, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.faults)

    def only(self, tenant_ids: Iterable[int]) -> Found:
        """What ``tenant_ids`` (the clients somebody sees) have of it, counted over those alone."""
        ids = set(tenant_ids)
        kept = [
            replace(f, clients=here, read_for=tuple(t for t in f.read_for if t in ids))
            for f in self.faults
            if (here := tuple(t for t in f.clients if t in ids))
        ]
        return Found(tuple(kept))

    def covers(self, tenant_id: int, collector: str) -> bool:
        """Whether this client's failed source is the shared fault, and so not this client's problem."""
        return any(f.whole and f.collector == collector and tenant_id in f.clients for f in self.faults)

    def reading(self, collectors: Iterable[str]) -> Found:
        """What touches a report that reads ``collectors``."""
        keys = set(collectors)
        return Found(tuple(f for f in self.faults if f.collector in keys))

    @property
    def settled(self) -> Found:
        """Without what's still being tried again tonight."""
        return Found(tuple(f for f in self.faults if not f.trying))

    @property
    def titles(self) -> list[str]:
        return list(dict.fromkeys(f.title for f in self.faults))

    @property
    def updated(self) -> str:
        """The version that brought them all, or ""."""
        versions = {f.updated for f in self.faults}
        return versions.pop() if len(versions) == 1 else ""

    @property
    def lead(self) -> str:
        """Whose fault it is."""
        if self.updated:
            return f"This started with the update to {self.updated}, not with your setup"
        if self.faults and all(f.theirs for f in self.faults):
            return "Microsoft isn't answering properly. It isn't your setup"
        return "This is probably Microsoft, not your setup"

    @property
    def advice(self) -> str:
        """What to do about it: nothing."""
        if any(f.trying for f in self.faults):
            again = "Office Sentry is trying again by itself."
        else:
            again = "Office Sentry tries again every night."
        return f"There's nothing to fix here or at your clients. {again}"

    @property
    def works(self) -> str:
        """What it does to the reports, and that the rest aren't touched."""
        hit, total = self.reports, len(_reports())
        if not hit:
            return "No report depends on it."
        rest = total - len(hit)
        return (
            f"{listed(hit)} {verb(len(hit), 'shows', 'show')} what was read before. "
            f"The other {plural(rest, 'report')} {verb(rest, 'works', 'work')} as usual."
        )

    @property
    def reports(self) -> list[str]:
        """The reports that show older data for it, by title."""
        stopped = {f.collector for f in self.faults}
        return sorted(title for title, collectors in _reports().values() if stopped & collectors)


def _reports() -> dict[str, tuple[str, set[str]]]:
    """Each detail report as the Reports page counts them, by key: its title, and what it and the reports shown on its
    page read. One that's only there while something optional is on isn't among them."""
    from .reports import data_reports, library, registry

    out: dict[str, tuple[str, set[str]]] = {}
    for key, (_, _, collectors, _) in data_reports.REPORTS.items():
        main = registry.main_of(key)
        if not library.from_addon(main):
            out.setdefault(main, (data_reports.REPORTS[main][0], set()))[1].update(collectors)
    return out


def day(at: datetime) -> str:
    show = formatting.current()
    local = at.astimezone(show.tz)
    if show.style == "iso":
        return local.date().isoformat()
    return f"{local:%B} {local.day}" if show.style == "us" else f"{local.day} {local:%B}"


@dataclass
class _Read:
    """One client's last finished read of a source, and whether another is on its way."""

    tenant: sqlite3.Row
    run: sqlite3.Row
    pending: bool
    faults: dict[str, dict] = field(default_factory=dict)


SETTLED = "status IN ('succeeded', 'partial', 'failed')"


def find(conn) -> Found:
    """Everything that's stopped the same way at most clients, by how many it stopped at. With nothing failing alike
    (nearly always) it costs one lookup."""
    # The + keeps it to the newest rows: an index on the status would sort years of runs.
    newest = conn.execute(f"SELECT finished_at FROM runs WHERE +{SETTLED} ORDER BY id DESC LIMIT 1").fetchone()
    if newest is None or not newest["finished_at"]:
        return Found()
    since = (parse_iso(newest["finished_at"]) - WINDOW).strftime(ISO)
    suspects = conn.execute(
        "SELECT collector FROM runs INDEXED BY idx_runs_faults WHERE faults IS NOT NULL AND faults <> '[]'"
        " AND finished_at >= ? GROUP BY collector HAVING COUNT(DISTINCT tenant_id) >= ?",
        (since, MIN_CLIENTS),
    ).fetchall()
    found = []
    held: dict[int, dict | None] = {}  # what each client's connection check found, read once
    for row in suspects:
        if row["collector"] in REGISTRY:
            found += _of_source(conn, row["collector"], since, held)
    silent = [f for f in found if f.kind == SILENT]
    if len({f.collector for f in silent}) > WIDE:
        found = [f for f in found if f.kind != SILENT]
    return Found(tuple(sorted(found, key=lambda f: (not f.whole, -len(f.clients), f.title))))


def _reads(conn, collector: str, since: str) -> list[_Read]:
    needs = REGISTRY[collector].needs
    out = []
    for t in conn.execute(
        "SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL AND consented_at IS NOT NULL ORDER BY id"
    ).fetchall():
        if needs and capabilities.missing(store.tenant_capabilities(t), needs):
            continue  # there's nothing of it to read there
        runs = conn.execute(
            "SELECT * FROM runs INDEXED BY idx_runs_number WHERE tenant_id = ? AND collector = ? AND id > 0"
            " ORDER BY id DESC LIMIT 3",
            (t["id"], collector),
        ).fetchall()
        run = next((r for r in runs if r["status"] in ("succeeded", "partial", "failed")), None)
        if run is None or (run["finished_at"] or "") < since:
            continue
        out.append(_Read(t, run, runs[0]["id"] != run["id"], {f["key"]: f for f in faults.kept(run)}))
    return out


def _of_source(conn, collector: str, since: str, held: dict) -> list[Fault]:
    reads = _reads(conn, collector, since)
    alike = Counter(k for r in reads for k in r.faults)
    out = []
    for k, n in alike.items():
        if n < MIN_CLIENTS or n * 2 <= len(reads):
            continue
        hit = [(r, _started(conn, r, k)) for r in reads if k in r.faults]
        hit = [(r, start) for r, start in hit if _counts(conn, r, k, start, held)]
        if len(hit) < MIN_CLIENTS or len(hit) * 2 <= len(reads):
            continue
        fault = hit[0][0].faults[k]
        starts = sorted(start.at for _, start in hit)
        news = Counter(start.updated for _, start in hit)
        version, times = news.most_common(1)[0]
        out.append(
            Fault(
                collector,
                fault["kind"],
                fault["what"],
                fault["where"],
                whole=sum(r.run["status"] == "failed" for r, _ in hit) * 2 > len(hit),
                clients=tuple(r.tenant["id"] for r, _ in hit),
                read_for=tuple(r.tenant["id"] for r in reads),
                since=starts[len(starts) // 2],
                trying=sum(r.pending or bool(r.run["retry_at"]) for r, _ in hit) * 2 > len(hit),
                updated=version if times * 2 > len(hit) and fault["kind"] not in (DOWN, SILENT) else "",
                said=tuple(r.faults[k]["said"] for r, _ in hit),
            )
        )
    return out


@dataclass(frozen=True)
class _Start:
    at: datetime
    worked: bool  # the source was read before without this fault
    updated: str  # the version of the first run with it, when the one before was read by another


def _started(conn, read: _Read, k: str) -> _Start:
    """When a client's fault began: the first run after the last that didn't have it. A run in part whose faults
    weren't kept says nothing either way."""
    args = {"tenant": read.tenant["id"], "source": read.run["collector"], "id": read.run["id"]}
    good = conn.execute(
        "SELECT id, app_version FROM runs INDEXED BY idx_runs_number WHERE tenant_id = :tenant AND collector = :source"
        " AND id > 0 AND id < :id AND (status = 'succeeded'"
        " OR status = 'partial' AND faults IS NOT NULL AND instr(faults, :key) = 0) ORDER BY id DESC LIMIT 1",
        {**args, "key": json.dumps(k)},
    ).fetchone()
    first = conn.execute(
        "SELECT finished_at, app_version FROM runs INDEXED BY idx_runs_number WHERE tenant_id = :tenant"
        f" AND collector = :source AND id > :after AND id > 0 AND {SETTLED} ORDER BY id LIMIT 1",
        {**args, "after": good["id"] if good else 0},
    ).fetchone()
    new = first["app_version"] or ""
    return _Start(
        parse_iso(first["finished_at"]), good is not None, new if good and new != (good["app_version"] or "") else ""
    )


def _counts(conn, read: _Read, k: str, start: _Start, held: dict) -> bool:
    fault = read.faults[k]
    if fault["kind"] != REFUSED:
        return start.worked or read.run["status"] == "failed"
    if not start.worked:
        return False
    tenant_id = read.tenant["id"]
    if tenant_id not in held:
        run = store.latest_run(conn, tenant_id, "connection")
        rows = store.run_objects(conn, run["id"], "connection") if run else []
        held[tenant_id] = rows[0] if rows else None
    result = held[tenant_id]
    if not result or not result.get("permissions_checked"):
        return False
    if not set(REGISTRY[read.run["collector"]].permissions) <= set(
        permission_batch.normalised(result).get("granted") or []
    ):
        return False
    return bool(result.get("global_reader")) or not fault["what"].startswith(("Exchange ", "Purview "))


# -- One client's failure ------------------------------------------------------------------------------------------

THEIR_OWN, SHARED, TOO_SOON = "own", "shared", "too soon"


def verdict(conn, run, found: Found | None = None, now: datetime | None = None) -> str:
    """Whether a failed run is its client's own problem, a shared one, or it's too soon to say: other clients that
    failed the same way tonight are at least half of those read so far, and more are to come. Someone waits ``WAIT`` at
    most to be told."""
    mine = {f["key"] for f in faults.kept(run)}
    collector, now = run["collector"], now or datetime.now(UTC)
    if not mine or collector not in REGISTRY:
        return THEIR_OWN
    if (find(conn) if found is None else found).covers(run["tenant_id"], collector):
        return SHARED
    if run["trigger"] != "schedule" or now - parse_iso(run["finished_at"]) > WAIT:
        return THEIR_OWN
    tonight = (parse_iso(run["finished_at"]) - WINDOW).strftime(ISO)
    reads = _reads(conn, collector, tonight)
    to_come = [r for r in reads if r.pending or r.run["retry_at"]]
    if any(r.run["id"] == run["id"] for r in to_come):
        return TOO_SOON  # it's about to be read again itself
    done = [r for r in reads if r not in to_come and r.run["scheduled_for"] == run["scheduled_for"]]
    alike = sum(bool(mine & r.faults.keys()) for r in done)
    if not to_come or len(reads) < MIN_CLIENTS or (len(done) >= MIN_CLIENTS and alike * 2 <= len(done)):
        return THEIR_OWN
    return TOO_SOON


# -- The report to post --------------------------------------------------------------------------------------------


def written(found: Found, clean, version: str) -> tuple[str, str]:
    """A public report of what's stopped, ready to read and post: its title and its text. It has no client in it, nor
    how many there are: only our names for the sources, and what was the same at every one of them. ``clean``
    (``support.Redactor``) takes out what identifies anyone all the same."""
    title = f"{listed(found.titles)} stopped working at most clients"
    if len(title) > 120:
        title = f"{plural(len(found.titles), 'data source')} stopped working at most clients"
    lines = ["The same thing stopped at most of my clients at once, so it's probably not their setup or mine.", ""]
    for f in found.faults:
        lines += [
            f"**{f.title}** (`{f.collector}`), {'not read at all' if f.whole else 'read in part'}",
            f"- What came back: `{clean(f.what)}`",
        ]
        if f.where:
            lines.append(f"- {'Where it stopped' if f.kind == OURS else 'Asked for'}: `{clean(f.where)}`")
        if said := _alike(f.said, clean):
            lines.append(f"- Microsoft's words, the same at each: {said}")
        lines.append(f"- Since: {f.since:%Y-%m-%d}{f', the first night on {f.updated}' if f.updated else ''}")
        lines.append("")
    lines.append(f"Office Sentry {version}")
    return title, "\n".join(lines)


def _alike(said: tuple[str, ...], clean) -> str:
    """Microsoft's message, only when it's word for word the same at every client once IDs and numbers are out: then
    it can't be about one of them."""
    texts = {re.sub(r"\d{2,}", "[n]", clean(s)) for s in said}
    return texts.pop().replace("`", "'") if len(texts) == 1 else ""
