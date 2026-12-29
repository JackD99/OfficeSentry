"""Read access to a tenant's latest collected data, for rules and reports."""

from __future__ import annotations

from datetime import datetime
from functools import cached_property

from . import day_pictures, outsiders, store
from .devices import parse_ts
from .ordering import rows_in_order_of

# A user's newest success in the sign-in log, when there's one this week. Read it through ``licences.last_sign_in``.
LOGGED = "lastLoggedSignInDateTime"


def own_app_ids(conn) -> set[str]:
    """Client IDs of Office Sentry's own apps.

    Every configured app connection counts (a tenant may not be linked to
    one yet), plus the app ``live-test`` signed in with and the one staff sign
    in to the portal with, which is in the MSP's own tenant.
    """
    rows = conn.execute("SELECT client_id FROM app_connections WHERE client_id IS NOT NULL").fetchall()
    ids = {r["client_id"].lower() for r in rows}
    others = conn.execute("SELECT value FROM settings WHERE key IN ('live_test_client_id', 'sso_client_id')")
    return ids | {r["value"].lower() for r in others if r["value"]}


class TenantSnapshot:
    """The latest successful run of each collector for one tenant, or the last one by ``as_of``.

    The latest data is read from the snapshots. An earlier date reads each run's snapshot while retention
    keeps it, and the daily history (``state_history``) once it doesn't, so any recorded day can be shown.

    Where a read by day found a data source changed since the night (``day_pictures``), the latest data is what that
    read found: ``runs`` still names the run it came after, and ``objects`` and ``metric`` give what it holds now.

    ``objects(collector, kind)`` returns ``None`` when the collector has never
    run successfully, so callers can tell "no data" from "nothing found". It does too for an earlier day whose
    rows of that kind aren't kept (``state_history.gone``).
    """

    def __init__(self, conn, tenant, as_of: datetime | None = None, whole: bool = False):
        """``whole`` is for comparing two days: a run that was only read in part gives way to the last one read in full
        in the few days before it (``state_history.whole``), unless a read by day has read all of it since."""
        self.conn = conn
        self.whole = whole
        self.tenant = tenant
        # When set, the snapshot is the data as it stood then: runs finished and metrics captured by that time.
        self.as_of = as_of.strftime("%Y-%m-%dT%H:%M:%SZ") if as_of else None
        self._objects: dict[tuple[str, str], list[dict]] = {}
        # What a report worked out from the tenant's earlier runs, by its own keys. What changed shares one
        # between the snapshots it compares, so they don't each read the same history.
        self.memo: dict = {}
        # The snapshot this one is compared with: a list that holds the same things in both is given in its order.
        self.beside: TenantSnapshot | None = None
        self._groups_read = None  # what ``_first_counted`` has unpacked, for the next group
        self.asked: set[str] = set()  # the collectors something asked about, read or not (``new_rows``)

    @cached_property
    def runs(self) -> dict:
        found = self._latest_runs()
        if self.whole:
            from . import state_history  # here: it imports the worker's schedule, which imports this

            since = set() if self.as_of else day_pictures.over(self.conn, self.tenant["id"], found)
            found = {c: run if c in since else state_history.whole(self.conn, run) for c, run in found.items()}
        return found

    def read_in_full(self) -> TenantSnapshot | None:
        """The same with the last data read in full in place of what was only read in part (``whole``), or None when
        that changes nothing."""
        if self.whole or all(run["status"] != "partial" for run in self.runs.values()):
            return None
        other = TenantSnapshot(self.conn, self.tenant, whole=True)
        other.as_of = self.as_of
        held = {collector: run["id"] for collector, run in self.runs.items()}
        # A data source this one doesn't have finished since, so it's no older copy of what's here.
        same = all(run["id"] == held.get(collector, run["id"]) for collector, run in other.runs.items())
        return None if same else other

    def _latest_runs(self) -> dict:
        if not self.as_of:
            latest = store.latest_runs_sql("status IN ('succeeded', 'partial')")
            rows = self.conn.execute(latest, {"tenant": self.tenant["id"]}).fetchall()
            return {r["collector"]: r for r in rows}
        # An older snapshot skips runs that can't be read: retention removed their objects, and they aren't
        # in the daily history (state_history.py). Nearly every latest run can be, so only a collector whose
        # latest can't looks through its earlier ones: asking it of each run of a year took most of the time
        # What changed did.
        from . import state_history  # here: it imports the worker's schedule, which imports this

        latest = """
            SELECT runs.*{readable} FROM runs JOIN (
                SELECT collector, MAX(id) AS id FROM runs
                WHERE tenant_id = ? AND status IN ('succeeded', 'partial'){where} GROUP BY collector
            ) latest ON latest.id = runs.id
            """
        cutoff = " AND finished_at <= ?"
        args = (self.tenant["id"], self.as_of)
        rows = self.conn.execute(
            latest.format(readable=f", {state_history.READABLE} AS readable", where=cutoff), args
        ).fetchall()
        out = {r["collector"]: r for r in rows if r["readable"]}
        earlier = latest.format(readable="", where=f"{cutoff} AND collector = ? AND {state_history.READABLE}")
        for collector in [r["collector"] for r in rows if not r["readable"]]:
            if row := self.conn.execute(earlier, (*args, collector)).fetchone():
                out[collector] = row
        return out

    @cached_property
    def pictures(self) -> dict[str, day_pictures.Picture]:
        """What reads by day found changed, by data source; none for a past date."""
        return {} if self.as_of else day_pictures.of(self.conn, self.tenant["id"], self.runs)

    @cached_property
    def day_reads(self) -> dict[str, str]:
        """When each data source read by day was last read, changed or not; none for a past date."""
        return {} if self.as_of else day_pictures.reads(self.conn, self.tenant["id"], self.runs)

    def last_read(self, collector: str) -> str | None:
        """When what's held for a data source was last read, by night or by day."""
        run = self.runs.get(collector)
        return (self.day_reads.get(collector) or run["finished_at"]) if run is not None else None

    def last_reads(self) -> list[str]:
        """``last_read`` of every data source that's held."""
        return [at for c in self.runs if (at := self.last_read(c))]

    @cached_property
    def capabilities(self) -> dict:
        """What the client's licences cover. For a past day, from the licences it held then, when they're still
        kept, so a check that a licence bought since lets run isn't judged as if it could have run."""
        from . import capabilities  # it reads licences, which read snapshots

        skus = self.objects("tenant_profile", "subscribed_sku") if self.as_of else None
        return capabilities.from_skus(skus) if skus else store.tenant_capabilities(self.tenant)

    @cached_property
    def own_app_ids(self) -> set[str]:
        """Client IDs of Office Sentry's own apps, so checks don't flag them."""
        return own_app_ids(self.conn)

    def has(self, collector: str) -> bool:
        self.asked.add(collector)
        return collector in self.runs

    def read_at(self, collector: str, now: datetime) -> datetime:
        """When what ``objects`` gives for a collector was read, or ``now`` when it hasn't been.

        Use it, not the time now, to judge how long ago something last happened: a last sign-in, sync or
        check-in may well have happened again since. Dates ahead, such as an expiry, are judged by now."""
        self.asked.add(collector)
        finished = parse_ts(self.last_read(collector))
        return min(finished, now) if finished else now

    def objects(self, collector: str, kind: str) -> list[dict] | None:
        self.asked.add(collector)
        run = self.runs.get(collector)
        if run is None:
            return None
        key = (collector, kind)
        if key not in self._objects and collector in self.pictures:
            self._objects[key] = self.pictures[collector].objects.get(kind, [])
        if key not in self._objects:
            from . import state_history

            if (self.as_of or self.whole) and state_history.gone(self.conn, run, kind):
                return None
            read = state_history.objects_of if self.as_of or self.whole else store.run_objects
            rows = read(self.conn, run["id"], kind)
            if key == ("groups", "group"):
                rows = self._with_outsiders(rows)
            elif key == ("users", "user"):
                rows = self._with_logged_sign_ins(rows)
            elif key == ("site_access", "site"):
                rows = outsiders.counted_in_sites(rows, self.objects("groups", "group") or [])
            if self.beside is not None:
                rows = rows_in_order_of(rows, self.beside.objects(collector, kind) or [])
            self._objects[key] = rows
        return self._objects[key]

    def _with_logged_sign_ins(self, users: list[dict]) -> list[dict]:
        """Users with their newest success in the sign-in log (``LOGGED``). The log is read every hour, and the
        directory's own dates once a night, when Microsoft can be a day behind with them. It isn't noted as asked for:
        most of who reads the users doesn't look at when they signed in."""
        asked = set(self.asked)
        rows = self.objects("sign_ins", "sign_in_account") or []
        self.asked.clear()
        self.asked.update(asked)
        logged: dict[str, str] = {}
        for r in (r for r in rows if isinstance(r, dict)):
            # Never a failed try, or one stopped at a prompt. By ID, since an address can be given to somebody else.
            at, who = r.get("lastSuccess"), r.get("userId")
            if isinstance(at, str) and isinstance(who, str):
                logged[who] = max(at, logged.get(who, ""))
        return [{**u, LOGGED: logged[u["_id"]]} if u.get("_id") in logged else u for u in users]

    def _with_outsiders(self, groups: list[dict]) -> list[dict]:
        """Groups read before 2.13 with their members from outside counted, so they compare with newer ones."""
        if all("outsideMemberCount" in g for g in groups if g.get("examined")):
            return groups
        return outsiders.counted_in_groups(groups, self.objects("users", "user") or [], self._first_counted)

    def _first_counted(self, group_id: str) -> dict | None:
        """A group as it was first read since 2.13, for a day before that. Only asked for one with more members than are
        kept: who was among them then isn't known."""
        if not self.as_of:
            return None
        from . import state_history

        if self._groups_read is None:
            self._groups_read = state_history._Reader(self.conn)
        counted = lambda g: bool(g.get("examined")) and "outsideMemberCount" in g  # noqa: E731
        return state_history.first_like(
            self.conn, self.tenant["id"], "groups", "group", group_id, counted, self._groups_read
        )

    def metric(self, key: str) -> float | None:
        """The value written by the same collector run the objects come from. Missing is not zero, and a
        later failed or in-progress run does not replace it."""
        for picture in self.pictures.values():
            if key in picture.metrics:
                return picture.metrics[key]
        run_ids = [r["id"] for r in self.runs.values()]
        cutoff = " AND captured_at <= ?" if self.as_of else ""
        if not run_ids:
            # No collector run yet (or none by ``as_of``): fixtures and metrics kept after a run was removed.
            row = self.conn.execute(
                f"SELECT value FROM metrics WHERE tenant_id = ? AND key = ? AND run_id IS NULL{cutoff}"
                " ORDER BY captured_at DESC, rowid DESC LIMIT 1",
                (self.tenant["id"], key, *((self.as_of,) if self.as_of else ())),
            ).fetchone()
            return row["value"] if row else None
        marks = ",".join("?" * len(run_ids))
        row = self.conn.execute(
            f"SELECT value FROM metrics WHERE tenant_id = ? AND key = ? AND run_id IN ({marks}){cutoff}"
            " ORDER BY captured_at DESC, rowid DESC LIMIT 1",
            (self.tenant["id"], key, *run_ids, *((self.as_of,) if self.as_of else ())),
        ).fetchone()
        if row:
            return row["value"]
        wrote = self.conn.execute(
            f"SELECT 1 FROM metrics WHERE tenant_id = ? AND run_id IN ({marks}){cutoff} LIMIT 1",
            (self.tenant["id"], *run_ids, *((self.as_of,) if self.as_of else ())),
        ).fetchone()
        if wrote:
            return None  # the selected runs published metrics; this key was omitted, so it is missing
        # Fixtures and metrics kept after a run was removed have no run_id.
        row = self.conn.execute(
            f"SELECT value FROM metrics WHERE tenant_id = ? AND key = ? AND run_id IS NULL{cutoff}"
            " ORDER BY captured_at DESC, rowid DESC LIMIT 1",
            (self.tenant["id"], key, *((self.as_of,) if self.as_of else ())),
        ).fetchone()
        return row["value"] if row else None

    def history(self, key: str, since: str | None = None) -> list[tuple[str, float]]:
        rows = store.published_metric_history(self.conn, self.tenant["id"], key, since)
        return [(r["captured_at"], r["value"]) for r in rows if not self.as_of or r["captured_at"] <= self.as_of]


class Watching:
    """A snapshot that notes which data sources a check reads, so a page can say where its evidence came
    from and how old it is. Everything else is the snapshot's own."""

    def __init__(self, snap: TenantSnapshot):
        self._snap = snap
        self.read: list[str] = []

    def objects(self, collector: str, kind: str):
        if collector not in self.read:
            self.read.append(collector)
        return self._snap.objects(collector, kind)

    def has(self, collector: str) -> bool:
        if collector not in self.read:
            self.read.append(collector)
        return self._snap.has(collector)

    def __getattr__(self, name):
        return getattr(self._snap, name)
