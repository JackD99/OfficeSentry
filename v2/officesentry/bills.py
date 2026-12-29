"""Distributors' bills saved before 2.32, when the pages that read and compared them were taken out.

Nothing adds a bill any more. What an install had stays until its months are up (``retention.bill_months``) or its
client is deleted, and an Administrator can download it all from *Data retention* (``web/data_retention.py``). What a
distributor charges is the MSP's own business, and one bill names many clients, so nobody else can.
"""

from __future__ import annotations

import unicodedata
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from . import seats, sso, store

SCALE = 10_000  # amounts are whole numbers of ten-thousandths
DRAFT_DAYS = 1  # a file nobody finished adding, before the update


def any_saved(conn) -> bool:
    return conn.execute("SELECT 1 FROM bills WHERE state = 'kept' LIMIT 1").fetchone() is not None


def saved_lines(conn) -> list:
    """Every line of the saved bills, the newest month first."""
    return conn.execute(
        "SELECT l.*, b.distributor, b.month FROM bill_lines l JOIN bills b ON b.id = l.bill_id"
        " WHERE b.state = 'kept' ORDER BY b.month DESC, b.distributor, b.id, l.row"
    ).fetchall()


def clear_drafts(conn, now: datetime | None = None) -> int:
    before = (now or datetime.now(UTC)) - timedelta(days=DRAFT_DAYS)
    return conn.execute(
        "DELETE FROM bills WHERE state = 'draft' AND uploaded_at < ?", (before.strftime("%Y-%m-%dT%H:%M:%SZ"),)
    ).rowcount


def first_month_kept(months: int, now: datetime | None = None) -> str:
    return seats.shift(seats.month_of(now or datetime.now(UTC)), 1 - months)


def prune(conn, months: int | None, now: datetime | None = None, dry_run: bool = False) -> int:
    """Delete bills for months further back than are kept, counting this one. Returns how many."""
    if months is None:
        return 0
    first = first_month_kept(months, now)
    if dry_run:
        return conn.execute("SELECT COUNT(*) FROM bills WHERE state = 'kept' AND month < ?", (first,)).fetchone()[0]
    return conn.execute("DELETE FROM bills WHERE state = 'kept' AND month < ?", (first,)).rowcount


def forget_client(conn, tenant_id: int) -> None:
    """Before a client is deleted: take its lines out of every bill, and let go of any file being checked, which may
    name it. What was matched to it goes with its row."""
    conn.execute("DELETE FROM bills WHERE state = 'draft'")
    lines = saved_lines(conn)
    who = Clients(conn, lines)
    gone = defaultdict(list)
    for x in lines:
        if who.of(x) == tenant_id:
            gone[x["bill_id"]].append((x["id"],))
    for bill_id, ids in gone.items():
        conn.executemany("DELETE FROM bill_lines WHERE id = ?", ids)
        conn.execute("UPDATE bills SET removed = removed + ? WHERE id = ?", (len(ids), bill_id))


# -- Whose a line is ------------------------------------------------------------------------------------


def name_key(name: str) -> str:
    """A client's name for telling whether two are the same: no case, accents kept, punctuation as spaces."""
    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


class Clients:
    """Which client each line is about."""

    def __init__(self, conn, lines):
        self.tenants = {t["id"]: t for t in conn.execute("SELECT * FROM tenants").fetchall()}
        self.said = {
            (r["distributor"].casefold(), r["key"]): r
            for r in conn.execute("SELECT * FROM bill_names WHERE kind = 'client'").fetchall()
        }
        self.by_name = defaultdict(list)
        for t in self.tenants.values():
            self.by_name[name_key(t["name"])].append(t["id"])
        lines = list(lines)
        ids = any(x["directory_id"] for x in lines)
        self.directory = {t: sso.directory_id(conn, row) or "" for t, row in self.tenants.items()} if ids else {}
        self.by_directory = _only(self.directory.items())
        self.by_domain = _only(_domains(conn, self.tenants)) if any(x["domain"] for x in lines) else {}
        # Two customers of one distributor with one name between them are told apart by a person.
        keys = defaultdict(set)
        for x in lines:
            keys[(x["distributor"].casefold(), name_key(x["customer"]))].add(x["customer_key"])
        self.shared = {name for name, found in keys.items() if len(found) > 1}

    def of(self, x) -> int | None:
        """The client's id. None: somebody left it out, or nobody could tell."""
        if x["directory_id"] and (found := self.by_directory.get(x["directory_id"])):
            return found
        if x["domain"] and (found := self.by_domain.get(x["domain"])):
            return found
        said = self.said.get((x["distributor"].casefold(), x["customer_key"]))
        if said is not None:
            return said["tenant_id"]
        if not x["customer"]:
            return None
        name = name_key(x["customer"])
        same = self.by_name.get(name, [])
        if name and len(same) == 1 and (x["distributor"].casefold(), name) not in self.shared:
            theirs = self.directory.get(same[0], "")
            if not (x["directory_id"] and theirs and theirs != x["directory_id"]):  # another firm of the same name
                return same[0]
        return None


def _only(pairs) -> dict[str, int]:
    """Value -> the one client that has it. One that two clients have names neither."""
    found = defaultdict(set)
    for tenant_id, value in pairs:
        if value:
            found[value.lower()].add(tenant_id)
    return {value: next(iter(ids)) for value, ids in found.items() if len(ids) == 1}


def _domains(conn, tenants):
    for tenant_id, t in tenants.items():
        yield tenant_id, t["tenant_ref"] if "." in t["tenant_ref"] else ""
        run = store.latest_run(conn, tenant_id, "tenant_profile")
        names = {
            d["name"].lower()
            for org in (store.run_objects(conn, run["id"], "organization") if run else [])
            for d in org.get("verifiedDomains") or []
            if d.get("name")
        }
        for name in names:
            yield tenant_id, name
