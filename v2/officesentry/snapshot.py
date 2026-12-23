"""Read access to a tenant's latest collected data, for rules and reports."""

from __future__ import annotations

from datetime import datetime
from functools import cached_property

from . import store


class TenantSnapshot:
    """The latest successful run of each collector for one tenant, or the last one by ``as_of``.

    The latest data is read from the snapshots. An earlier date reads each run's snapshot while retention
    keeps it, and the daily history (``state_history``) once it doesn't, so any recorded day can be shown.

    ``objects(collector, kind)`` returns ``None`` when the collector has never
    run successfully, so callers can tell "no data" from "nothing found".
    """

    def __init__(self, conn, tenant, as_of: datetime | None = None):
        self.conn = conn
        self.tenant = tenant
        # When set, the snapshot is the data as it stood then: runs finished and metrics captured by that time.
        self.as_of = as_of.strftime("%Y-%m-%dT%H:%M:%SZ") if as_of else None
        self._objects: dict[tuple[str, str], list[dict]] = {}

    @cached_property
    def runs(self) -> dict:
        # An older snapshot skips runs that can't be read: retention removed their objects, and they aren't
        # in the daily history (state_history.py).
        from . import state_history  # here: it imports the worker's schedule, which imports this

        cutoff = f" AND finished_at <= ? AND {state_history.READABLE}" if self.as_of else ""
        rows = self.conn.execute(
            f"""
            SELECT r.* FROM runs r JOIN (
                SELECT collector, MAX(id) AS id FROM runs
                WHERE tenant_id = ? AND status IN ('succeeded', 'partial'){cutoff} GROUP BY collector
            ) latest ON latest.id = r.id
            """,
            (self.tenant["id"], *((self.as_of,) if self.as_of else ())),
        ).fetchall()
        return {r["collector"]: r for r in rows}

    @cached_property
    def capabilities(self) -> dict:
        """What the client's licences cover. For a past day, from the licences it held then, when they're still
        kept, so a check that a licence bought since lets run isn't judged as if it could have run."""
        from . import capabilities  # it reads licences, which read snapshots

        skus = self.objects("tenant_profile", "subscribed_sku") if self.as_of else None
        return capabilities.from_skus(skus) if skus else store.tenant_capabilities(self.tenant)

    @cached_property
    def own_app_ids(self) -> set[str]:
        """Client IDs of Office Sentry's own apps, so checks don't flag them.

        Every configured app connection counts (a tenant may not be linked to
        one yet), plus the app ``live-test`` signed in with.
        """
        rows = self.conn.execute("SELECT client_id FROM app_connections WHERE client_id IS NOT NULL").fetchall()
        ids = {r["client_id"].lower() for r in rows}
        live = self.conn.execute("SELECT value FROM settings WHERE key = 'live_test_client_id'").fetchone()
        if live:
            ids.add(live["value"].lower())
        return ids

    def has(self, collector: str) -> bool:
        return collector in self.runs

    def objects(self, collector: str, kind: str) -> list[dict] | None:
        run = self.runs.get(collector)
        if run is None:
            return None
        key = (collector, kind)
        if key not in self._objects:
            from . import state_history

            read = state_history.objects_of if self.as_of else store.run_objects
            self._objects[key] = read(self.conn, run["id"], kind)
        return self._objects[key]

    def metric(self, key: str) -> float | None:
        """The value written by the same collector run the objects come from. Missing is not zero, and a
        later failed or in-progress run does not replace it."""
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
