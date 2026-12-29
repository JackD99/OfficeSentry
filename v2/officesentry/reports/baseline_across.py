"""Every client compared with Microsoft's security baseline: how many of its settings each meets, and which clients
meet each setting.

The results are the ones on a client's own page (``schemes.settings``), kept per client in ``summary_cache`` like the
other pages over every client (``precomputed``). A setting that couldn't be read is counted as that, never as met, and
what Office Sentry can't read for anybody is listed beside the figures.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..snapshot import TenantSnapshot
from ..text import plural
from . import precomputed, schemes, schemes_microsoft_baseline
from .precomputed import PENDING
from .schemes import FAIL, NOTHING_HERE, PARTLY, PASS, UNKNOWN
from .tables import Table

log = logging.getLogger(__name__)

SCHEME = schemes_microsoft_baseline.BASELINE
KIND = "baseline"
WORDS = {PASS: "Met", PARTLY: "Partly met", FAIL: "Not met", UNKNOWN: "Couldn't be read", NOTHING_HERE: "Doesn't apply"}
SHOW = {"met": PASS, "partly": PARTLY, "not-met": FAIL, "unread": UNKNOWN, "none": NOTHING_HERE}
NOT_COLLECTED = "Not collected yet"


@dataclass(frozen=True)
class Found:
    """One setting at one client: its state, and what was found or why it couldn't be read."""

    state: str
    said: str

    @property
    def label(self) -> str:
        return WORDS[self.state]


@dataclass
class ClientRow:
    tenant: dict
    settings: dict[str, Found] = field(default_factory=dict)  # by setting; empty with a ``note``
    note: str = ""
    waiting: bool = False  # the worker is still working it out

    def count(self, state: str) -> int:
        return sum(1 for f in self.settings.values() if f.state == state)

    @property
    def total(self) -> int:
        """The settings that are about something this client has."""
        return len(self.settings) - self.count(NOTHING_HERE)


@dataclass
class Compared:
    rows: list[ClientRow]

    @property
    def read(self) -> list[ClientRow]:
        return [r for r in self.rows if r.settings]

    def having(self, key: str, state: str) -> list[ClientRow]:
        return [r for r in self.read if r.settings[key].state == state]

    @property
    def sentence(self) -> str:
        """The setting most clients don't meet, and what none of this says."""
        if not self.read:
            return "Nothing has been read yet."
        most = max(SCHEME.controls, key=lambda c: len(self.having(c.key, FAIL)))
        n = len(self.having(most.key, FAIL))
        unread = f"{len(SCHEME.unread)} more settings on Microsoft's list can't be read, so they aren't compared here."
        if not n:
            return f"No setting that could be read is known to be missing. {unread}"
        title = most.title[0].lower() + most.title[1:]
        return f"Most often not met: {title}, at {n} of {plural(len(self.read), 'client')}. {unread}"

    def to_tables(self) -> list[Table]:
        """Each client's counts, each setting at each client, and what isn't read for anybody."""
        clients, settings = [], []
        for r in self.rows:
            name = r.tenant["name"]
            counts = [r.count(s) for s in WORDS] if r.settings else [""] * len(WORDS)
            clients.append([name, r.tenant["tenant_ref"], *counts, r.note])
            for t in SCHEME.themes:
                for c in t.controls:
                    if c.key in r.settings:
                        f = r.settings[c.key]
                        settings.append([name, t.title, c.title, f.label, f.said])
        return [
            Table("Clients", ["Client", "Tenant ID", *WORDS.values(), "Note"], clients),
            Table("Settings", ["Client", "Area", "Setting", "Result", "What we found"], settings),
            Table(
                "Not read",
                ["Area", "Setting", "Why it isn't read", "Where to check"],
                [[s.area, s.title, s.why, s.where] for s in SCHEME.unread],
            ),
        ]


def _said(c: schemes.ControlResult) -> str:
    return " ".join([*c.evidence, *(g.strip() for g in c.gaps)]) or c.reason


def _facts(conn, tenant, now: datetime) -> dict:
    snap = TenantSnapshot(conn, tenant)
    if not snap.runs:
        return {"note": NOT_COLLECTED, "settings": {}}
    found = schemes.settings(snap, now, SCHEME)
    return {"note": "", "settings": {key: [c.verdict, _said(c)] for key, c in found.items()}}


def build(conn, tenants, now: datetime | None = None, rebuild: bool = False, wait: float | None = None) -> Compared:
    """Every client of ``tenants``, the fewest met first. With ``wait``, clients whose rows aren't built within that
    many seconds are left for the worker and say so."""
    live, now = precomputed.stored_rows(conn, KIND, tenants, now, rebuild), now or datetime.now(UTC)
    allowance = precomputed.Allowance(wait, conn) if wait is not None else None
    rows = []
    for tenant in tenants:
        fingerprint = live.fingerprint(tenant) if live else ""
        facts = live.get(tenant, fingerprint) if live else None
        if facts is None:
            try:
                if allowance is None:
                    facts = _facts(conn, tenant, now)
                else:
                    facts = allowance.build(tenant, lambda t=tenant: _facts(conn, t, now))
            except Exception:  # one client's damaged data doesn't take the page away from the others
                log.exception("Comparing tenant %s with the baseline failed", tenant["id"])
                rows.append(ClientRow(dict(tenant), note="What was collected couldn't be understood"))
                continue
            if facts is None:
                rows.append(ClientRow(dict(tenant), note=PENDING, waiting=True))
                continue
            if live:
                live.save(tenant, fingerprint, facts)
        found = {key: Found(*value) for key, value in facts["settings"].items()}
        rows.append(ClientRow(dict(tenant), found, facts["note"]))
    if allowance and allowance.late:
        precomputed.queue_missing(conn, allowance.late)
    rows.sort(key=lambda r: (not r.settings, r.count(PASS), -r.count(FAIL), r.tenant["name"].lower()))
    return Compared(rows)
