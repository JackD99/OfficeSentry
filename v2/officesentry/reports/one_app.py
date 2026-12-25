"""One app, every client: which of the clients a person sees have an app, and what it can do at each.

For the day a supplier says its app was broken into, or for finding out who still uses one. ``find`` looks apps up by
name and ``build`` puts one app's clients on one page, by the ID Microsoft gives it, which is the same everywhere.
Built from what Apps and consents and App sign-ins stored: nothing here calls Microsoft, so it is as fresh as each
client's last collection.

Only the tenants given are read or counted, so neither page says anything about a client the person can't see. A
client whose apps weren't read, or not lately, is never counted as not having the app: it's in a list of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlencode

from .. import search_index, state_history, store, typed
from ..app_access import NOT_READ_YET, keys_text
from ..devices import parse_ts
from ..snapshot import TenantSnapshot, own_app_ids
from ..text import day, plural, verb
from .data_reports import APP_ID, OTHER_APPS, REGISTERED, THIRD_PARTY, DataReport, Rows, Section, Tile, UserLink
from .monthly_review import STALE_AFTER
from .unused_apps import _consent, _last, _made_by, _scopes
from .views import anchor, slug

KEY = "one-app"
TITLE = "One app, every client"
DESCRIPTION = "Which clients have an app, what it can reach at each and when it last signed in."
HAVE = "Clients with this app"
UNCHECKED = "Clients we couldn't check"
WITHOUT = "Clients without it"
KEYS = "Secrets and certificates added there"
SOURCE = "app_consents"
MIN_LENGTH = 2
MAX_LENGTH = 200
SHOWN = 50  # apps listed for a name; more means the name is too short to be useful
NOT_READ = "Not read"
ONLY_REGISTERED = "Registered, not set up"

GUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
APP_REF = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,99}")


def app_ref(text: str) -> str:
    """The app ID in ``text`` in lower case, or "": pasted with a label or a link around it, Microsoft's form of ID is
    still found."""
    found = {m.lower() for m in GUID.findall(text or "")}
    return found.pop() if len(found) == 1 else ""


@dataclass
class Unchecked:
    tenant: dict
    reason: str
    read: str | None  # when its apps were last read, if ever


def _unchecked(conn, tenant, run, now: datetime) -> Unchecked | None:
    """Why a client without the app in its data can't be said not to have it, or None when it can."""
    if run is None:
        last = conn.execute(
            "SELECT status FROM runs WHERE tenant_id = ? AND collector = ? ORDER BY id DESC LIMIT 1",
            (tenant["id"], SOURCE),
        ).fetchone()
        failed = last is not None and last["status"] == "failed"
        return Unchecked(tenant, "Its apps couldn't be read" if failed else "Its apps haven't been read yet", None)
    read = run["finished_at"]
    if not tenant["enabled"]:
        return Unchecked(tenant, "Paused, so its apps aren't being read", read)
    finished = parse_ts(read)
    if finished is None or finished < now - STALE_AFTER:
        return Unchecked(tenant, "Its apps haven't been read lately", read)
    if run["truncated"]:
        return Unchecked(tenant, "It has more apps than could be read", read)
    return None


# -- Finding an app by name ------------------------------------------------------------


@dataclass
class Match:
    app_id: str  # lower case
    only: str = ""  # the client that has it, when only one does
    name: str = ""
    made_by: str = ""
    clients: set[int] = field(default_factory=set)
    source: tuple | None = None  # where to load it from: (run id, object kind, object id)


@dataclass
class Found:
    matches: list[Match]
    more: int  # matches past those listed
    unchecked: list[Unchecked]
    clients: int


def _describe(match: Match, obj: dict, kind: str) -> None:
    match.name = str(obj.get("displayName") or obj.get("appId") or match.app_id)
    if kind == "application":
        match.made_by = "The client's own"
    else:
        match.made_by = "Microsoft" if obj.get("microsoft") else _maker(obj)


def _maker(sp: dict) -> str:
    return "The client's own" if sp.get("ownTenant") is True else _made_by(sp)


def find(conn, tenants, q: str, now: datetime) -> Found:
    """The apps whose name or ID holds ``q``, with how many of ``tenants`` have each."""
    q = typed.fold(q).strip()
    current = search_index.current(conn, tenants)
    found: dict[str, Match] = {}
    for tenant_id, key, run_id, object_id, app_id in search_index.apps_named(conn, sorted(current), q):
        match = found.setdefault(app_id, Match(app_id))
        match.clients.add(tenant_id)
        if match.source is None or key == "app" and match.source[1] == "application":
            match.source = (run_id, search_index.BY_KEY[key].kind, object_id)
    unchecked = []
    for t in tenants:
        snap = TenantSnapshot(conn, t)
        run = snap.runs.get(SOURCE)
        if t["id"] not in current and run is not None:
            for kind in ("service_principal", "application"):
                for obj in snap.objects(SOURCE, kind) or []:
                    app_id = obj.get("appId")
                    if not isinstance(app_id, str) or not app_id:
                        continue
                    if q in app_id.lower() or q in typed.fold(str(obj.get("displayName") or "")):
                        match = found.setdefault(app_id.lower(), Match(app_id.lower()))
                        match.clients.add(t["id"])
                        if not match.name:
                            _describe(match, obj, kind)
        why = _unchecked(conn, t, run, now)
        if why is not None:  # even where one was found: it may have others since
            unchecked.append(why)
    # An app whose name is what was typed comes first, then the ones most clients have. Names are only read for the
    # apps that may be listed, since a word like "microsoft" finds hundreds.
    listed = sorted(found.values(), key=lambda m: (-len(m.clients), m.app_id))[:SHOWN]
    names = {t["id"]: t["name"] for t in tenants}
    for match in listed:
        if len(match.clients) == 1:
            match.only = names[next(iter(match.clients))]
        if not match.name:
            run_id, kind, object_id = match.source
            _describe(match, store.find_object(conn, run_id, kind, object_id) or {}, kind)
    listed.sort(key=lambda m: (typed.fold(m.name) != q, -len(m.clients), m.name.lower()))
    return Found(listed, len(found) - len(listed), unchecked, len(tenants))


# -- One app ---------------------------------------------------------------------------


@dataclass
class OneApp:
    app_id: str
    report: DataReport
    name: str = ""
    names: list[str] = field(default_factory=list)  # what else it's called at some clients
    made_by: str = ""
    have: int = 0
    unchecked: int = 0
    clients: int = 0
    ours: bool = False  # Office Sentry's own

    @property
    def answer(self) -> str:
        """The page's first line: what was found, never how it stands anywhere the person can't see."""
        if not self.clients:
            return "There are no clients to look at."
        checked = self.clients - self.unchecked
        if self.have:
            return f"At {self.have} of {plural(self.clients, 'client')}."
        if not checked:
            return "None of these clients could be checked."
        return f"Not at {'the one client' if checked == 1 else f'any of the {checked} clients'} we checked."


def _is(obj: dict, app_id: str) -> bool:
    return isinstance(obj.get("appId"), str) and obj["appId"].lower() == app_id


def _row_link(tenant_id: int, sp: dict | None, app: dict | None, listed: str | None) -> str:
    """The app's own row in the client's Apps and consents report. Microsoft's own apps have none, so that opens the
    report."""
    path = f"/tenants/{tenant_id}/data/apps"
    table = listed or (REGISTERED if app else None)
    if table is None:
        return path
    raw = (sp or app)["appId"]
    return f"{path}?{urlencode({'f': f'{slug(table)}/{slug(APP_ID)}:{raw}'})}#{anchor(slug(table))}"


def _signed_in(snap: TenantSnapshot, app_id: str) -> str:
    status = (
        snap.objects("app_sign_ins", "app_sign_in_status") or snap.objects("app_sign_ins", "sign_in_status") or []
    )[:1]
    if not status:
        return NOT_READ_YET
    if not status[0].get("available"):
        return "Needs a permission" if status[0].get("reason") == "permission" else "Needs Entra ID P1"
    for a in snap.objects("app_sign_ins", "app_activity") or []:
        if isinstance(a.get("_id"), str) and a["_id"].lower() == app_id:
            last = _last(a)
            if last:
                return last.date().isoformat()
    return "No sign-in on record"


def _first_seen(conn, tenant_id: int, objects: list[dict]) -> str:
    """The day it was first in what was read there. One that was there the first time anyone looked may be older."""
    seen = [
        s
        for o in objects
        if (s := state_history.first_held(conn, tenant_id, SOURCE, o["_kind"], o["_id"])) is not None and s[0]
    ]
    if not seen:
        return ""
    at, first_run = min(seen)
    return f"{day(at)} or earlier" if first_run else at[:10]


def _permissions(snap: TenantSnapshot, sp: dict) -> list[str] | str:
    if sp.get("microsoft") or sp.get("type") not in ("Application", None) or sp.get("permissionsUnread"):
        return NOT_READ  # Apps and consents only reads them for apps from outside Microsoft
    held = snap.objects(SOURCE, "app_permission") or []
    return sorted({p["permission"] for p in held if p.get("clientId") == sp["_id"] and p.get("permission")}) or "None"


def _keys(sp: dict | None, app: dict | None, read: datetime) -> list[str] | str:
    """What was added inside the client: to its copy of the app, and to the app itself when it's registered there."""
    parts = [keys_text(o.get("credentials") if o is sp else o.get("credentials") or [], read) for o in (sp, app) if o]
    words = [w for part in parts for w in (part if isinstance(part, list) else [part] if part == NOT_READ_YET else [])]
    return words[0] if words == [NOT_READ_YET] else words or "None"


def build(conn, tenants, app_id: str, now: datetime, label: str = "All clients") -> OneApp:
    """The app with this ID at each of ``tenants``. ``label`` names them on downloads (a client group's name)."""
    app_id = app_id.lower()
    report = DataReport(
        KEY,
        TITLE,
        DESCRIPTION,
        {"id": 0, "name": label, "tenant_ref": plural(len(tenants), "client"), "clients": len(tenants)},
        now,
    )
    one = OneApp(app_id, report, clients=len(tenants), ours=app_id in own_app_ids(conn))
    have = Section(
        HAVE,
        [
            "Client",
            "Called",
            "Switched on",
            "Application permissions",
            "Delegated permissions",
            "Approved for",
            KEYS,
            "Last sign-in",
            "First seen",
            "Data from",
        ],
        intro="Application permissions work with nobody signed in; delegated ones reach what the person using the app "
        "can. A client's name opens the app there.",
        empty="No client we checked has this app.",
        compare=False,
        filter_columns=("Switched on",),
        optional=("Called", "Data from"),
    )
    unchecked = Section(
        UNCHECKED,
        ["Client", "Why", "Last read"],
        intro="These may or may not have the app. Refresh Apps and consents on the client's page to find out.",
        empty="Every client was checked.",
        compare=False,
    )
    without = Section(WITHOUT, ["Client", "Data from"], compare=False, folded=True, empty="None.")
    current = search_index.current(conn, tenants)
    held = search_index.apps_with_id(conn, sorted(current), app_id)
    names: dict[str, int] = {}
    makers: dict[str, int] = {}
    on = keyed = old = 0
    for t in tenants:
        snap = TenantSnapshot(conn, t)
        run = snap.runs.get(SOURCE)
        sp = app = None
        if run is not None and (t["id"] not in current or t["id"] in held):
            sp = next((o for o in snap.objects(SOURCE, "service_principal") or [] if _is(o, app_id)), None)
            app = next((o for o in snap.objects(SOURCE, "application") or [] if _is(o, app_id)), None)
        why = _unchecked(conn, t, run, now)
        page = f"/tenants/{t['id']}"
        if sp is None and app is None:
            if why is not None:
                last = why.read[:10] if why.read else "Never"
                unchecked.add([UserLink(t["name"], page), why.reason, last])
            else:
                without.add([UserLink(t["name"], page), run["finished_at"][:10]])
            continue
        old += why is not None
        read = snap.read_at(SOURCE, now)
        grants = (
            [g for g in snap.objects(SOURCE, "delegated_grant") or [] if g.get("clientId") == sp["_id"]] if sp else []
        )
        permissions = _permissions(snap, sp) if sp else "None"
        name = str((sp or app).get("displayName") or app_id)
        names[name] = names.get(name, 0) + 1
        maker = ("Microsoft" if sp.get("microsoft") else _maker(sp)) if sp else "The client's own"
        makers[maker] = makers.get(maker, 0) + 1
        enabled = "Yes" if sp and sp.get("accountEnabled") is not False else "No" if sp else ONLY_REGISTERED
        keys = _keys(sp, app, read)
        on += enabled == "Yes"
        keyed += isinstance(keys, list)
        have.add(
            [
                UserLink(t["name"], _row_link(t["id"], sp, app, _table(sp, permissions, grants, one.ours))),
                name,
                enabled,
                permissions,
                _scopes(grants) or "None",
                _consent(grants) or "Nobody",
                keys,
                _signed_in(snap, app_id),
                _first_seen(conn, t["id"], [o for o in (sp, app) if o]),
                run["finished_at"][:10],
            ]
        )
    ranked = sorted(names, key=lambda n: (-names[n], n.lower()))
    one.name, one.names = (ranked or [""])[0], ranked[1:]
    one.made_by = max(makers, key=makers.get) if makers else ""
    one.have, one.unchecked = len(have.rows), len(unchecked.rows)
    if one.names or old:  # what a laptop has no room for is shown where it says something
        have.optional = tuple(c for c, needed in (("Called", one.names), ("Data from", old)) if not needed)
    report.sections = [have, unchecked, without]
    if one.name:
        report.title = f"{one.name}: every client"
        report.description = f"{one.answer} App ID {app_id}. Made by {_lower(one.made_by)}."
    else:
        report.description = f"{one.answer} App ID {app_id}."
    report.tiles = [
        Tile("Clients with it", one.have, f"Of {plural(one.clients, 'client')}", rows=Rows(HAVE)),
        Tile("Switched on", on, "People or the app itself can sign in", rows=Rows(HAVE, {"Switched on": "Yes"})),
        Tile("With a secret or certificate added", keyed, "Clients"),
        Tile(
            "Couldn't be checked",
            one.unchecked,
            "Listed separately below",
            "warn" if one.unchecked else None,
            Rows(UNCHECKED),
        ),
    ]
    if old:
        report.notes.append(
            f"{plural(old, 'client')} with the app {verb(old, 'has', 'have')} older data: see Data from."
        )
    report.footnote = (
        "From each client's latest collection, so a change made since then doesn't show yet. "
        "First seen is when Office Sentry first read the app there; “or earlier” means it was there the first time. "
        "Office Sentry keeps the dates and IDs of secrets and certificates, never the secrets themselves. "
        "Application permissions aren't read for Microsoft's own apps or managed identities."
    )
    return one


def _lower(maker: str) -> str:
    return "the client itself" if maker == "The client's own" else maker


def _table(sp: dict | None, permissions, grants: list[dict], ours: bool) -> str | None:
    """Which table of Apps and consents the app's row is in there, as ``data_reports.apps`` sorts them."""
    if sp is None or ours:
        return None
    if sp.get("microsoft"):
        return OTHER_APPS if sp.get("credentials") else None
    if sp.get("type") != "Application":
        return OTHER_APPS
    scopes = any(g.get("scopes") for g in grants)
    return THIRD_PARTY if isinstance(permissions, list) or scopes else OTHER_APPS
