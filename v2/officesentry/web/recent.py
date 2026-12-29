"""Recently viewed: the reports a member of staff opened last, however they got there. The jump box shows them while
it's empty (``jump.recently``), the Reports page above everything else, and the report menus and a client's Reports
tab in a line beside the favourites (``_macros.report_picker``, ``_report_list.report_directory``).

A page that is a report (``PAGES``) notes itself once it has answered, as a report key and a client
(``recent_reports``, migration 0067): never when, nor what was filtered or read. The list is worked out again on
every view from what the person may open now, with today's names: a report is left out as soon as its client is
archived, deleted or no longer theirs, their role loses its area, or it's switched off (``_opens``). Kept for staff
only: not for client accounts, nor while staff look at a client's portal, nor on the public demo, where every
visitor is the same account.

The people and devices whose pages they opened are kept the same way and by the same rules, for the Helpdesk page
(``lookups``): in the same table, as ``person:<id>`` and ``device:<id>``, with today's name read from the client's
latest data each time. One that has gone from it, or is no longer theirs to open, is left out.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from flask import Flask, current_app, g, request, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.routing import RequestRedirect

from .. import devices, store
from ..db import try_write
from ..reports import designs, library, registry
from ..reports import specific as detailed
from ..snapshot import TenantSnapshot
from ..values import as_text
from .access import can, can_open, is_staff, visible_tenants
from .report_menu import entry_capability
from .reports import _library_href, custom_reports, hidden_reports

SPECIFIC = "library:"  # and the key of a report in the report library (reports/specific)
KEPT = 30  # per person, of reports and of lookups: more than any list shows, since some may no longer open
SHOWN = 5  # in each place: a line of them on a laptop
LOOKUPS = 8  # people and devices on Helpdesk

# The pages that are reports, each with the report's key in the library from the URL's values. Every row across
# clients is the same report as its comparison, and a scheme's page is part of the evidence.
PAGES: dict[str, Callable[[dict], str]] = {
    "reports.data_report": lambda v: v["key"],
    "reports.tenant_report": lambda v: "review",
    "reports.evidence_pack": lambda v: "evidence",
    "evidence.scheme_page": lambda v: "evidence",
    "reports.tenant_findings": lambda v: "findings",
    "across.tenant_changes": lambda v: "changes",
    "designs.tenant_design": lambda v: designs.key_of(v["design_id"]),
    "across.rollup": lambda v: v["key"],
    "across.rows": lambda v: v["key"],
    "across.changes": lambda v: "changes",
    "across.checks": lambda v: "findings",
    "specific.report": lambda v: SPECIFIC + v["key"],
    "specific.everywhere": lambda v: SPECIFIC + v["key"],
}

# What else is kept: the kind of thing -> what its page needs, and where the latest data has it as (collector, kind).
LOOKED_UP = {
    "person": ("reports.people", (("users", "user"),)),
    "device": ("reports.devices", (("devices", "managed_device"), ("devices", "entra_device"))),
}
_IS_LOOKUP = "(" + " OR ".join(f"report_key LIKE '{kind}:%'" for kind in LOOKED_UP) + ")"


@dataclass(frozen=True)
class Recent:
    """A report opened lately, where it opens."""

    key: str
    kind: str  # library.Entry's, or "design" for one of the MSP's custom reports
    title: str
    description: str
    area: str
    client: str  # empty across every client
    href: str
    search: str  # library.search_text

    @property
    def where(self) -> str:
        return self.client or "All clients"


@dataclass(frozen=True)
class Lookup:
    """A person or a device looked up lately."""

    kind: str
    name: str
    detail: str
    client: str
    href: str


def keeps() -> bool:
    """Whether what the signed-in person opens is kept."""
    return g.get("user") is not None and not g.get("public_demo") and not g.get("preview_tenant") and is_staff()


def install(app: Flask) -> None:
    app.after_request(_note)


def _note(resp):
    """``after_request``: remember the report, person or device this page showed."""
    key_of = PAGES.get(request.endpoint or "") or ((lambda _: g.looked_up) if "looked_up" in g else None)
    if key_of is None or request.method != "GET" or resp.status_code != 200 or resp.mimetype != "text/html":
        return resp
    if g.get("db") is not None and keeps():
        values = request.view_args or {}
        with contextlib.suppress(sqlite3.IntegrityError):  # the client was deleted meanwhile
            remember(g.db, g.user["id"], registry.main_of(key_of(values)), values.get("tenant_id"))
    return resp


def looked_up(kind: str, object_id: str) -> None:
    """For a person's or a device's page: note it once the page has answered, by the ID its links use."""
    g.looked_up = f"{kind}:{object_id}"


def _lookup(key: str) -> tuple[str, str] | None:
    """(kind, id) for the key of a person or a device, None for a report's."""
    kind, _, object_id = key.partition(":")
    return (kind, object_id) if kind in LOOKED_UP else None


def remember(conn, user_id: int, key: str, tenant_id: int | None) -> None:
    """Put a report, or a person or device looked up, first in the person's list. Neither pushes the other out.
    Skipped while something else holds the database."""
    newest = conn.execute(
        "SELECT tenant_id, report_key FROM recent_reports WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)
    ).fetchone()
    if newest and (newest["tenant_id"], newest["report_key"]) == (tenant_id, key):
        return  # the same report again: sorted, filtered or refreshed
    # Replacing gives it a new id, the highest, which is the order.
    if try_write(
        conn,
        "INSERT OR REPLACE INTO recent_reports (user_id, tenant_id, report_key) VALUES (?, ?, ?)",
        (user_id, tenant_id, key),
    ):
        try_write(
            conn,
            f"DELETE FROM recent_reports WHERE user_id = ? AND {_IS_LOOKUP} = ? AND id NOT IN (SELECT id FROM"
            f" recent_reports WHERE user_id = ? AND {_IS_LOOKUP} = ? ORDER BY id DESC LIMIT ?)",
            (user_id, looked := _lookup(key) is not None, user_id, looked, KEPT),
        )


def clear(conn, user_id: int) -> None:
    """Forget what the person opened."""
    conn.execute("DELETE FROM recent_reports WHERE user_id = ?", (user_id,))


def _rows() -> list[tuple[int | None, str]]:
    """(client or None, key of a report, person or device), newest first (read once per request)."""
    if g.get("db") is None or not keeps():
        return []
    if "recent_rows" not in g:
        rows = g.db.execute(
            "SELECT tenant_id, report_key FROM recent_reports WHERE user_id = ? ORDER BY id DESC", (g.user["id"],)
        )
        # A report shown on another one's page counts as that one, and is listed once.
        g.recent_rows = list(dict.fromkeys((r["tenant_id"], registry.main_of(r["report_key"])) for r in rows))
    return g.recent_rows


class _Opens:
    """What of the list opens for this person now, looking each client's reports up once."""

    def __init__(self) -> None:
        self.entries = {e.key: e for area in library.catalogue() for e in area.entries}
        self.hidden: dict[int | None, frozenset[str]] = {}
        self.designs: dict[int, dict[str, dict]] = {}

    def at(self, tenant_id: int | None, client: str, key: str) -> Recent | None:
        """The report on a client the person sees (None: across them all), or None when it doesn't open there."""
        if designs.id_of(key) is not None:
            return self._design(tenant_id, client, key)
        if key.startswith(SPECIFIC):
            return self._specific(tenant_id, client, key)
        e = self.entries.get(key)
        if e is None:
            return None
        if tenant_id not in self.hidden:
            self.hidden[tenant_id] = hidden_reports(tenant_id)
        if key in self.hidden[tenant_id] or not can(entry_capability(e), tenant_id):
            return None
        href = _library_href(e, tenant_id)
        if not can_open(href):
            return None
        return Recent(key, e.kind, e.title, e.description, e.area, client, href, e.search)

    def _specific(self, tenant_id: int | None, client: str, key: str) -> Recent | None:
        old = detailed.RETIRED.get(key.removeprefix(SPECIFIC))
        e = detailed.ENTRIES.get(detailed.current(key.removeprefix(SPECIFIC)))
        if e is None:
            return None
        if tenant_id not in self.hidden:
            self.hidden[tenant_id] = hidden_reports(tenant_id)
        if e.report in self.hidden[tenant_id]:  # what it needs is the page's own to say, below
            return None
        page = "specific.everywhere" if tenant_id is None else "specific.report"
        href = url_for(page, key=e.key, **({} if tenant_id is None else {"tenant_id": tenant_id}))
        if not can_open(href):
            return None
        search = library.search_text(e.title, e.words, e.about)
        if old:  # folded into another since: that one, with the filter that shows the same rows
            return Recent(key, "specific", old.title, e.about, e.category.title, client, f"{href}?{old.query}", search)
        return Recent(key, "specific", e.title, e.about, e.category.title, client, href, search)

    def _design(self, tenant_id: int | None, client: str, key: str) -> Recent | None:
        if tenant_id is None:  # a custom report is always for one client
            return None
        if tenant_id not in self.designs:
            self.designs[tenant_id] = {c["key"]: c for c in custom_reports(tenant_id)}
        c = self.designs[tenant_id].get(key)
        if c is None or not can_open(c["href"]):
            return None
        return Recent(key, "design", c["name"], c["description"], "Custom report", client, c["href"], c["search"])


def page_of(path: str) -> tuple[int | None, str] | None:
    """The report a path in the portal is the page of, as (client or None, key)."""
    try:
        endpoint, values = current_app.url_map.bind("").match(unquote(urlsplit(path).path), method="GET")
    except (HTTPException, RequestRedirect):
        return None
    return (values.get("tenant_id"), registry.main_of(PAGES[endpoint](values))) if endpoint in PAGES else None


def everywhere(limit: int = SHOWN, current: tuple[int | None, str] | None = None) -> list[Recent]:
    """The reports opened last, each on the client it was opened for or across them all, less the one being
    looked at (``current``)."""
    rows = [r for r in _rows() if not _lookup(r[1])]
    if not rows:
        return []
    clients = {t["id"]: t["name"] for t in visible_tenants(g.db, g.user)}
    opens, out = _Opens(), []
    for tenant_id, key in rows:
        if (tenant_id, key) == current or (tenant_id is not None and tenant_id not in clients):
            continue
        found = opens.at(tenant_id, clients.get(tenant_id, ""), key)
        if found is not None:
            out.append(found)
            if len(out) == limit:
                break
    return out


def on_client(tenant_id: int, client: str, current: str = "", limit: int = SHOWN) -> list[Recent]:
    """The reports opened last on any client, as they open on this one: someone going round the clients with the same
    few reports finds them first. Those a client's Reports menu lists, less the one being looked at."""
    opens, out, seen = _Opens(), [], {current}
    for _, key in _rows():
        if key in seen or key in ("changes", "findings") or _lookup(key):  # the first two are tabs of their own
            continue
        seen.add(key)
        found = opens.at(tenant_id, client, key)
        if found is not None:
            out.append(found)
            if len(out) == limit:
                break
    return out


def lookups(tenants, limit: int = LOOKUPS) -> list[Lookup]:
    """The people and devices looked up last, at the clients the person sees (``tenants``)."""
    seen = {t["id"]: t for t in tenants}
    snaps: dict[int, TenantSnapshot] = {}
    out = []
    for tenant_id, key in _rows():
        what = _lookup(key)
        if what is None or tenant_id not in seen or not can(LOOKED_UP[what[0]][0], tenant_id):
            continue
        if tenant_id not in snaps:
            snaps[tenant_id] = TenantSnapshot(g.db, seen[tenant_id])
        found = _looked_up(snaps[tenant_id], *what)
        if found is not None:
            out.append(found)
            if len(out) == limit:
                break
    return out


def _looked_up(snap: TenantSnapshot, kind: str, object_id: str) -> Lookup | None:
    """A person or a device as the client's latest data has it, or None when it has gone."""
    obj = next((o for where in LOOKED_UP[kind][1] if (o := _object(snap, *where, object_id)) is not None), None)
    if obj is None:
        return None
    upn, client = as_text(obj.get("userPrincipalName")), snap.tenant["name"]
    if kind == "person":
        words = [upn, "sign-in blocked" if obj.get("accountEnabled") is False else ""]
        name = as_text(obj.get("displayName")) or upn
        href = url_for("people.person", tenant_id=snap.tenant["id"], user_id=object_id)
    else:
        words = [as_text(obj.get("operatingSystem")), upn]
        name = as_text(obj.get("deviceName")) or as_text(obj.get("displayName"))
        href = devices.page_path(snap.tenant["id"], object_id)
    return Lookup(kind, name or object_id, ", ".join(w for w in words if w), client, href)


def _object(snap: TenantSnapshot, collector: str, kind: str, object_id: str) -> dict | None:
    """One object of the latest data, without reading everybody at a large client to find it."""
    if collector in snap.pictures:
        return next((o for o in snap.objects(collector, kind) or [] if o.get("_id") == object_id), None)
    run = snap.runs.get(collector)
    return store.find_object(snap.conn, run["id"], kind, object_id) if run is not None else None
