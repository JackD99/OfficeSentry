"""Backup products, every client: which one each has connected to Microsoft 365, and the clients with none.

For the day an insurer asks, or for finding the client whose backup stopped signing in a month ago. One row a client,
judged by ``client_backups`` from what Apps and consents and App sign-ins stored: nothing here calls Microsoft.

Only the tenants given are read or counted. A client whose apps weren't read, or not lately, is never counted as having
no backup product, or as having one: it says it couldn't be checked.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlencode

from .. import client_backups
from ..client_backups import APPS, CONNECTED, NEVER, NONE, OFF, QUIET, QUIET_DAYS, REPLACED, UNSURE, WORKING
from ..devices import parse_ts
from ..snapshot import TenantSnapshot, own_app_ids
from ..text import listed, plural, verb
from .data_reports import DataReport, Many, Rows, Section, Tile, UserLink
from .monthly_review import STALE_AFTER
from .one_app import _unchecked
from .unused_apps import _made_by

KEY = "client-backups"
TITLE = "Backup products"
DESCRIPTION = "Which backup product each client has connected to Microsoft 365, and when it last signed in."
CLIENTS = "Clients"
UNCHECKED = "Couldn't check"
CAVEAT = (
    "This shows a product is connected, not that a backup worked or can be restored. Check that in the backup product."
)
UNSEEN = (
    "Microsoft's own Microsoft 365 Backup and products that sign in with a user account don't show here, so a client "
    "without a product may still have one."
)
UNKNOWN = {
    "licence": "Needs Entra ID P1",
    "permission": "Needs a permission",
    "unread": "Not read lately",
}
FLAGS = dict.fromkeys((QUIET, OFF, REPLACED, NEVER, NONE), "medium")
ORDER = (REPLACED, OFF, QUIET, NEVER, NONE, UNCHECKED, UNSURE, CONNECTED)  # what needs someone first


@dataclass
class Possible:
    """Apps of one name that might be a backup product, for someone to say so."""

    name: str
    made_by: str
    ids: list[str] = field(default_factory=list)
    clients: list[str] = field(default_factory=list)


@dataclass
class Found:
    report: DataReport
    counts: Counter
    clients: int
    possible: list[Possible]
    replaced: list[tuple[str, list[str]]]  # what a maker says about an app it stopped using, and who still has it on

    @property
    def working(self) -> int:
        return sum(self.counts[s] for s in WORKING)

    @property
    def checked(self) -> int:
        return self.clients - self.counts[UNCHECKED]

    @property
    def answer(self) -> str:
        if not self.clients:
            return "There are no clients to look at."
        if not self.checked:
            return "None of these clients could be checked."
        n = self.working
        return f"{n} of {plural(self.clients, 'client')} {verb(n, 'has', 'have')} a backup product connected."

    @property
    def rest(self) -> str:
        """What the others are, in the order somebody would look at them."""
        words = {
            NONE: ("has none we recognise", "have none we recognise"),
            QUIET: ("has one that's gone quiet", "have one that's gone quiet"),
            NEVER: ("has one that never signed in", "have one that never signed in"),
            OFF: ("has one that's switched off", "have one that's switched off"),
            REPLACED: ("only has an old app its maker replaced", "only have an old app its maker replaced"),
            UNCHECKED: ("couldn't be checked", "couldn't be checked"),
        }
        parts = [f"{n} {verb(n, *said)}" for state, said in words.items() if (n := self.counts[state])]
        return f"{listed(parts, len(parts))}." if parts else ""


def build(conn, tenants, now: datetime, label: str = "All clients") -> Found:
    """Every one of ``tenants`` and its backup product. ``label`` names them on downloads (a client group's name)."""
    report = DataReport(
        KEY,
        TITLE,
        DESCRIPTION,
        {"id": 0, "name": label, "tenant_ref": plural(len(tenants), "client"), "clients": len(tenants)},
        now,
    )
    section = Section(
        CLIENTS,
        ["Client", "Status", "Backup product", "App switched on", "Last sign-in", "Might be one", "Data from"],
        intro="Clients that need a look come first.",
        empty="There are no clients to look at.",
        compare=False,
        filter_columns=("Status", "Backup product"),
        optional=("Data from",),
    )
    own, ours = client_backups.added(conn), own_app_ids(conn)
    counts: Counter = Counter()
    possible: dict[tuple[str, str], Possible] = {}
    replaced: dict[str, list[str]] = {}
    rows = []
    old = 0
    for t in tenants:
        snap = TenantSnapshot(conn, t)
        run = snap.runs.get(APPS)
        found = client_backups.look(snap, own, now, ours) if run is not None else None
        why = _unchecked(conn, t, run, now)
        read = parse_ts(run["finished_at"]) if run is not None else None
        late = not t["enabled"] or read is None or read < now - STALE_AFTER
        products = found.products if found else []
        # What isn't up to date says nothing about today. More apps than could be read only casts doubt on finding none.
        state = UNCHECKED if late or found is None or (why is not None and not products) else found.state
        counts[state] += 1
        old += late and read is not None
        for p in products:
            if p.retired and p.enabled:
                replaced.setdefault(p.retired, []).append(t["name"])
        might = found.possible if found and not (found.main and found.main.state in WORKING) else []
        for sp in might:
            name = str(sp.get("displayName") or sp["appId"])
            made_by = _made_by(sp)
            entry = possible.setdefault((name.lower(), made_by), Possible(name, made_by))
            if sp["appId"].lower() not in entry.ids:
                entry.ids.append(sp["appId"].lower())
            if t["name"] not in entry.clients:
                entry.clients.append(t["name"])
        best = found.main if found else None
        rows.append(
            (
                state,
                [
                    UserLink(t["name"], f"/tenants/{t['id']}/data/apps"),
                    state,
                    _names(products) if products else "None" if state == NONE else _reason(why),
                    ("Yes" if best.enabled else "No") if best else "",
                    _signed_in(best, found.signs) if best else "",
                    Many(dict.fromkeys(str(sp.get("displayName") or sp["appId"]) for sp in might)) if might else "",
                    run["finished_at"][:10] if run is not None else "Never",
                ],
            )
        )
    for state, row in sorted(rows, key=lambda r: (ORDER.index(r[0]), r[1][0].lower())):
        section.add(row, FLAGS.get(state))
    if not possible:
        i = section.columns.index("Might be one")
        section.columns.pop(i)
        for row in section.rows:
            row.pop(i)
    if old:  # what a laptop has no room for is shown where it says something
        section.optional = ()
    report.sections = [section]
    one = Found(
        report,
        counts,
        len(tenants),
        sorted(possible.values(), key=lambda p: (-len(p.clients), p.name.lower())),
        list(replaced.items()),
    )
    report.description = " ".join(w for w in (one.answer, one.rest, CAVEAT) if w)
    report.tiles = [
        Tile(state, counts[state], tone=_tone(state), rows=Rows(CLIENTS, {"Status": state}))
        for state in (CONNECTED, UNSURE, NONE, QUIET, NEVER, OFF, REPLACED, UNCHECKED)
        if counts[state] or state in (CONNECTED, NONE)
    ]
    report.footnote = (
        f"From each client's latest collection. Gone quiet means the product hasn't signed in for over {QUIET_DAYS} "
        f"days. {UNSEEN}"
    )
    return one


def _reason(why) -> str:
    return why.reason if why else "Its apps couldn't be read"


def _tone(state: str) -> str | None:
    return "ok" if state == CONNECTED else "warn" if state in FLAGS or state == UNCHECKED else None


def _names(products: list[client_backups.Product]) -> Many:
    """Each product by name, saying how one stands when it's not as well as the first."""
    best = products[0].state
    names = {p.name if p.state == best else f"{p.name} ({p.state.lower()})": p for p in products}
    cell = Many(names)
    cell.hrefs = {name: f"/across/one-app?{urlencode({'app': p.app_id})}" for name, p in names.items()}
    return cell


def _signed_in(p: client_backups.Product, unknown: str) -> str:
    if unknown:
        return UNKNOWN[unknown]
    return p.last.date().isoformat() if p.last else "No sign-in on record"
