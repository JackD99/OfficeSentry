"""Which backup product is connected to a client's Microsoft 365, from the apps already collected.

Most backup products sign in through an app the client approved, so Apps and consents shows it and App sign-ins says
when it last did. That's all this knows: a product is connected and signing in. Whether a backup worked, what it covers
and whether it can be restored are only in the backup product, and every place that shows this says so.

An app is matched on its ID alone: the ones in ``known_apps``, and those somebody added here (``backup_products``). A
name only ever makes an app a suggestion (``possible``), never a product a client has. Nothing here calls Microsoft.

Not to be confused with ``backups``, Office Sentry's copies of its own data.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import known_apps
from .app_access import HIGH_RISK_PERMISSIONS
from .db import audit, transaction, utcnow
from .devices import parse_ts
from .snapshot import TenantSnapshot, own_app_ids
from .text import plural

APPS, SIGN_INS = "app_consents", "app_sign_ins"  # the collectors this reads
QUIET_DAYS = 7  # backups run every day, and Microsoft can be a day or two late to say so
TOGETHER = timedelta(hours=36)  # sign-ins read longer than this before the apps say nothing about them now

CONNECTED = "Connected"
UNSURE = "Connected, sign-ins not known"
QUIET = "Gone quiet"
NEVER = "Never signed in"
OFF = "Switched off"
REPLACED = "Old app, replaced"
NONE = "None recognised"
STATES = (CONNECTED, UNSURE, QUIET, NEVER, OFF, REPLACED, NONE)  # best first
WORKING = (CONNECTED, UNSURE)

# Apps their maker has stopped using, so one that's still there backs nothing up. What to do about it.
RETIRED = {
    "506e08f9-6e9a-4da4-942b-a099a03644ae": "ConnectWise stopped using this app in October 2026, after its key was "
    "misused. Keep it switched off. Backups only run again once the client approves the new app, ConnectWise Cloud "
    "Backup for M365.",
}

NAME = re.compile(
    r"back-?\s?up|saas protection|veeam|datto|spanning|keepit|acronis|\bcove\b|dropsuite|druva|\bafi\b|commvault|"
    r"metallic|rubrik|cohesity|redstor|cloudally|axcient",
    re.IGNORECASE,
)
STORAGE = "BackupRestore-"  # Microsoft's permissions for products built on Microsoft 365 Backup Storage

GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_NAME = 80
MAX_AT_ONCE = 1000
MAX_ADDED = 5000


# -- Products somebody added -----------------------------------------------------------------


class NotAdded(ValueError):
    """Why nothing was added, in words for whoever asked."""


def added(conn) -> dict[str, str]:
    """{app ID: product name} of those added here."""
    return {r["app_id"]: r["name"] for r in conn.execute("SELECT app_id, name FROM backup_products")}


def added_products(conn) -> list[dict]:
    """Those added here, one entry a product with its app IDs."""
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM backup_products ORDER BY name COLLATE NOCASE, added_at, app_id"):
        product = out.setdefault(r["name"], {"name": r["name"], "ids": [], "by": r["added_by"], "at": r["added_at"]})
        product["ids"].append(r["app_id"])
    return list(out.values())


def add(conn, name: str, ids_text: str, username: str) -> int:
    """Count the apps whose IDs are in ``ids_text`` as a backup product called ``name``. Returns how many are new."""
    name = " ".join(name.split())[:MAX_NAME]
    ids = list(dict.fromkeys(GUID.findall(ids_text.lower())))
    if not name:
        raise NotAdded("Give the backup product a name.")
    if not ids:
        raise NotAdded("Paste the product's app ID. It looks like 1a2b3c4d-1111-2222-3333-444455556666.")
    if len(ids) > MAX_AT_ONCE:
        raise NotAdded(f"Add up to {MAX_AT_ONCE} app IDs at a time.")
    if set(ids) & own_app_ids(conn):
        raise NotAdded("That's Office Sentry's own app, which doesn't back anything up.")
    if known := next((k for i in ids if (k := known_apps.by_id(i, known_apps.BACKUP))), None):
        raise NotAdded(f"Office Sentry already recognises that app, as {known.name}.")
    with transaction(conn):
        have = added(conn)
        if len(have.keys() | set(ids)) > MAX_ADDED:
            raise NotAdded(f"Office Sentry keeps up to {MAX_ADDED:,} app IDs. Remove some you no longer need.")
        # The same product typed in other capitals is the same product.
        name = next((n for n in have.values() if n.casefold() == name.casefold()), name)
        new = [i for i in ids if have.get(i) != name]
        now = utcnow()
        conn.executemany(
            "INSERT INTO backup_products (app_id, name, added_by, added_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (app_id) DO UPDATE SET name = excluded.name, added_by = excluded.added_by,"
            " added_at = excluded.added_at",
            [(i, name, username, now) for i in new],
        )
        if new:
            audit(conn, username, "backup_product_added", None, f"{name}: {_ids(new)}")
    return len(new)


def remove(conn, name: str, username: str) -> bool:
    """Stop counting a product somebody added."""
    with transaction(conn):
        ids = [r[0] for r in conn.execute("SELECT app_id FROM backup_products WHERE name = ? ORDER BY app_id", (name,))]
        if ids:
            conn.execute("DELETE FROM backup_products WHERE name = ?", (name,))
            audit(conn, username, "backup_product_removed", None, f"{name}: {_ids(ids)}")
    return bool(ids)


def _ids(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else plural(len(ids), "app ID")


# -- What one client has -----------------------------------------------------------------------


@dataclass
class Product:
    """A backup product at one client. One can sign in through several apps: the best of them speaks for it."""

    name: str
    state: str
    last: datetime | None  # when it last signed in, as far as Microsoft says
    app_id: str
    enabled: bool
    retired: str = ""  # what its maker says about an app it no longer uses


@dataclass
class Look:
    products: list[Product] = field(default_factory=list)  # best first
    possible: list[dict] = field(default_factory=list)  # service principals that might be one
    signs: str = ""  # why sign-ins aren't known: "licence", "permission" or "unread"

    @property
    def state(self) -> str:
        return self.products[0].state if self.products else NONE

    @property
    def main(self) -> Product | None:
        return self.products[0] if self.products else None


def _principals(snap: TenantSnapshot) -> list[dict]:
    """The client's apps from outside Microsoft."""
    return [
        sp
        for sp in snap.objects(APPS, "service_principal") or []
        if isinstance(sp.get("appId"), str)
        and sp.get("microsoft") is not True
        and sp.get("type") in ("Application", None)
    ]


def _sign_ins(snap: TenantSnapshot) -> tuple[dict[str, dict], str]:
    """{app ID: when it last signed in} and "", or why that isn't known."""
    status = (snap.objects(SIGN_INS, "app_sign_in_status") or snap.objects(SIGN_INS, "sign_in_status") or [None])[0]
    if status is None:
        return {}, "unread"
    if not status.get("available"):
        return {}, "permission" if status.get("reason") == "permission" else "licence"
    apps, signs = parse_ts(snap.last_read(APPS)), parse_ts(snap.last_read(SIGN_INS))
    if apps and signs and signs < apps - TOGETHER:
        return {}, "unread"
    found = snap.objects(SIGN_INS, "app_activity") or []
    return {a["_id"].lower(): a for a in found if isinstance(a.get("_id"), str)}, ""


def _last(seen: dict) -> datetime | None:
    """When the product itself last signed in. Somebody opening its website signs in to the same app, which says
    nothing about backups, so that only counts for a product that never signs in on its own."""
    return parse_ts(seen.get("appClient")) or parse_ts(seen.get("delegatedClient"))


def look(
    snap: TenantSnapshot, own: Mapping[str, str], now: datetime, ours: Collection[str] | None = None
) -> Look | None:
    """What a client has, or None when its apps haven't been read. ``own`` is ``added``. With ``ours`` (Office Sentry's
    own app IDs), the apps that might be a backup product nobody has added are looked for too."""
    if snap.objects(APPS, "service_principal") is None:
        return None
    activity, unknown = _sign_ins(snap)
    read = snap.read_at(SIGN_INS, now)
    found: dict[str, Product] = {}
    others = []
    for sp in _principals(snap):
        app_id = sp["appId"].lower()
        known = known_apps.by_id(app_id, known_apps.BACKUP)
        name = known.name if known else own.get(app_id)
        if name is None:
            others.append(sp)
            continue
        last = _last(activity.get(app_id, {}))
        enabled = sp.get("accountEnabled") is not False
        if app_id in RETIRED:
            state = REPLACED
        elif not enabled:
            state = OFF
        elif unknown:
            state = UNSURE
        elif last is None:
            state = NEVER
        else:
            state = CONNECTED if last >= read - timedelta(days=QUIET_DAYS) else QUIET
        product = Product(name, state, last, app_id, enabled, RETIRED.get(app_id, ""))
        if name not in found or _rank(product) < _rank(found[name]):
            found[name] = product
    out = Look(sorted(found.values(), key=lambda p: (_rank(p), p.name.lower())), signs=unknown)
    if ours is not None:
        out.possible = _possible(snap, others, ours)
    return out


def _rank(p: Product) -> tuple:
    return STATES.index(p.state), -(p.last.timestamp() if p.last else 0)


def _possible(snap: TenantSnapshot, principals: list[dict], ours: Collection[str]) -> list[dict]:
    """Apps that may be a backup product: switched on, able to read a client's mail or files on their own, and named
    like one. Or allowed to use Microsoft's backup storage, whatever they're called."""
    held: dict[str, set[str]] = {}
    for p in snap.objects(APPS, "app_permission") or []:
        if isinstance(p.get("permission"), str):
            held.setdefault(p.get("clientId"), set()).add(p["permission"])
    out = []
    for sp in principals:
        if sp.get("accountEnabled") is False or sp["appId"].lower() in ours or not GUID.fullmatch(sp["appId"].lower()):
            continue
        permissions = held.get(sp["_id"], set())
        reaches = permissions & HIGH_RISK_PERMISSIONS or sp.get("permissionsUnread")
        named = NAME.search(str(sp.get("displayName") or ""))
        if (named and reaches) or any(p.startswith(STORAGE) for p in permissions):
            out.append(sp)
    return out
