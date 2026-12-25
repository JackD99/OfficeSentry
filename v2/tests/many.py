"""An MSP with 150 clients, for tests of the pages that list them all.

Every client is a copy of the first, whose data is collected as ``seed.py`` does, with the worker's stored rows copied
too: building 150 clients' rows is what the nightly scale run times (tests/nightly/test_scale.py). Every finding is new,
as on a new install's first morning, which is when Today is longest. Each client has the same accepted risk to look at
again this week, which Today folds into one line.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from officesentry import store
from officesentry.db import transaction
from officesentry.reports import precomputed
from tests.seed import seed_tenant

CLIENTS = 150
DATE = "%Y-%m-%dT%H:%M:%SZ"


def _columns(db, table: str) -> list[str]:
    generated = {"id"} if table in ("runs", "objects", "metrics", "findings") else set()
    return [r["name"] for r in db.execute(f"PRAGMA table_info({table})") if r["name"] not in generated]


def seed(db, connection_id: int, monkeypatch, clients: int = CLIENTS) -> list[int]:
    """The IDs of ``clients`` clients: "Client 001" and so on, each with the same data, and every stored row ready."""
    # A copied row belongs to its new client, so what it was built from isn't compared.
    monkeypatch.setattr(precomputed.Rows, "fingerprint", lambda self, tenant, since=None: "ready")
    ids = [
        store.create_tenant(db, f"Client {n:03}", f"client{n:03}.onmicrosoft.com", connection_id)
        for n in range(1, clients + 1)
    ]
    first = ids[0]
    seed_tenant(db, first)
    now = datetime.now(UTC)
    db.execute(
        "UPDATE findings SET accepted_by = 'sam', accepted_at = ?, accepted_until = ? WHERE rule_key = 'mfa_enforced'",
        (now.strftime(DATE), (now + timedelta(days=3)).strftime(DATE)),
    )
    precomputed.refresh(db, store.get_tenant(db, first))
    row = store.get_tenant(db, first)
    runs = [r["id"] for r in db.execute("SELECT id FROM runs WHERE tenant_id = ?", (first,))]
    with transaction(db):
        db.execute("UPDATE tenants SET consented_at = ?, capabilities = ?", (row["consented_at"], row["capabilities"]))
        for tenant_id in ids[1:]:
            new = {}
            columns = _columns(db, "runs")
            for run in runs:
                values = ", ".join("?" if c == "tenant_id" else c for c in columns)
                new[run] = db.execute(
                    f"INSERT INTO runs ({', '.join(columns)}) SELECT {values} FROM runs WHERE id = ?", (tenant_id, run)
                ).lastrowid
            for table in ("metrics", "objects"):
                columns = _columns(db, table)
                for run, copy in new.items():
                    put = {"run_id": copy, "tenant_id": tenant_id}
                    values = ", ".join(str(put[c]) if c in put else c for c in columns)
                    db.execute(
                        f"INSERT INTO {table} ({', '.join(columns)}) SELECT {values} FROM {table} WHERE run_id = ?",
                        (run,),
                    )
            for table in ("findings", "summary_cache", "kept_reports", "kept_tables"):
                columns = _columns(db, table)
                values = ", ".join(str(tenant_id) if c == "tenant_id" else c for c in columns)
                db.execute(
                    f"INSERT INTO {table} ({', '.join(columns)}) SELECT {values} FROM {table} WHERE tenant_id = ?",
                    (first,),
                )
    return ids
