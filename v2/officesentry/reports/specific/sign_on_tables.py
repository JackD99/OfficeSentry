"""Rows for the report library's reports on how people sign in to connected apps, and what the apps registered here ask
for and where they send people.

A field Microsoft wouldn't answer for is missing from what's stored, not empty, so it reads "Not read" here. Nothing
here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlsplit

from ...app_access import _one_each
from ...devices import parse_ts
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section
from ..registry import source
from .apps_tables import (
    ACCESS,
    EVERYONE,
    IDENTITY,
    ITSELF,
    NOT_COLLECTED,
    NOT_KNOWN,
    NOT_READ,
    OURS,
    SOME,
    SUPPLIER,
    WORKING,
    App,
    Reading,
    _state,
    area,
    writes,
)

HOW, ASKS, ADDRESSES, WAYS = "How people sign in", "Asked for and agreed", "Sign-in addresses", "Older ways in"
TOLD = "Who hears about each certificate"
SAML, OPENID, PASSWORD = "SAML", "Microsoft sign-in (OpenID)", "A password Microsoft keeps"
_MODES = {"saml": SAML, "oidc": OPENID, "password": PASSWORD, "notsupported": "Not offered", "linked": "Only a link"}
NOT_SET = "Not set"
SIGNED_IN, NOBODY = "With somebody signed in", "Nobody"

PLAIN, WILDCARD, OWN_COMPUTER = "Not encrypted (http)", "Any address that fits (*)", "Somebody's own computer"
AZURE = "An Azure name, check it's still yours"
_LOCAL = ("localhost", "127.0.0.1", "[::1]", "::1")
# Azure gives these names out again once the site that had one is deleted.
_AZURE = (
    ".azurewebsites.net",
    ".cloudapp.net",
    ".cloudapp.azure.com",
    ".trafficmanager.net",
    ".azureedge.net",
    ".azurefd.net",
    ".blob.core.windows.net",
    ".web.core.windows.net",
)
_KINDS = {"web": "Website", "spa": "Page in a browser", "publicClient": "Phone or desktop app"}


def _said(value) -> str:
    return NOT_KNOWN if value is None else "Yes" if value else "No"


def _how(reading: Reading, stored: dict[str, dict]) -> Section:
    table = Section(
        HOW,
        ["App", "Made by", "How people sign in", "Signs in at", "Blocked by Microsoft", "Hidden from people"]
        + ["Switched on", "Last used", "Activity"],
        intro="Not set means nobody has chosen a way here. Most of those use Microsoft sign-in without being told to.",
        empty="No apps from outside Microsoft.",
        optional=("Activity",),
    )
    seen = 0
    for app in reading.apps:
        sp = stored.get(app.id, {})
        if app.kind not in (SUPPLIER, OURS):
            continue
        asked = "signOn" in sp
        seen += asked
        mode, status = sp.get("signOn"), sp.get("microsoftStatus")
        blocked = bool(status) and status != "NotDisabled"
        table.add(
            [
                app.name,
                app.maker,
                NOT_READ if not asked else _MODES.get(str(mode).lower(), str(mode)) if mode else NOT_SET,
                NOT_READ if not asked else sp.get("signInHost") or "",
                NOT_READ if not asked else blocked,
                NOT_READ if not asked else _said(sp.get("hidden")),
                app.on,
                app.last,
                app.activity,
            ],
            "high" if blocked else "low" if mode == "password" else None,
            key=app.id,
        )
    lost = () if seen or not table.rows else ("How people sign in", "Blocked by Microsoft", "Hidden from people")
    table.unread = (*reading.undated, *lost)
    table.worst_first()
    return table


# -- What the apps registered here ask for ---------------------------------------------------------


def _asks(reading: Reading, by_id: dict[str, App]) -> Section:
    table = Section(
        ASKS,
        ["App", "Permission", "Service", "How", "Asked for", "Agreed for", "Reaches", "Can change things"],
        intro="What each app registered here asks for in its settings, beside what somebody agreed to.",
        empty="No app registered here asks for anything.",
        about=("App", "Permission", "How"),
    )
    for app_id, r in reading.registrations.items():
        if "asks" not in r:
            continue
        app, name = by_id.get(app_id), r.get("displayName") or app_id
        held: dict[tuple[str, bool], tuple[str, str]] = {}
        if app:
            for g in app.grants:
                for s in (s for s in g.get("scopes") or [] if isinstance(s, str)):
                    if g.get("consentType") == "AllPrincipals" or (s, False) not in held:
                        for_ = EVERYONE if g.get("consentType") == "AllPrincipals" else SOME
                        held[s, False] = (for_, g.get("resource") or "")
            for p in app.alone:
                held[p["permission"], True] = (EVERYONE, p.get("resource") or "")
        rows = []
        for a in r["asks"]:
            permission, alone = a.get("permission"), a.get("alone") is True
            if not isinstance(permission, str):
                continue
            found = held.pop((permission, alone), None)
            unread = a.get("named") is not True or (alone and app is not None and app.unread)
            agreed = found[0] if found else NOT_KNOWN if unread else NOBODY
            rows.append((permission, a.get("resource") or "", alone, "Yes", agreed))
        unnamed = any(a.get("named") is not True for a in r["asks"])
        rows += [
            (p, service, alone, NOT_KNOWN if unnamed else "No", for_) for (p, alone), (for_, service) in held.items()
        ]
        for permission, service, alone, asked, agreed in sorted(rows):
            table.add(
                [
                    name,
                    permission,
                    service,
                    ITSELF if alone else SIGNED_IN,
                    asked,
                    agreed,
                    area(permission),
                    writes(permission),
                ],
                "low" if asked == "No" or (alone and agreed == NOBODY) else None,
                key=f"{app_id}:{service}:{permission}:{alone}",
            )
    return table


def doubt(kind: str, address: str) -> str:
    """What's wrong with sending somebody who has just signed in to an address, or "" when nothing is."""
    try:
        parts = urlsplit(address)
        host = (parts.hostname or "").lower()
    except ValueError:
        return WILDCARD if "*" in address else ""
    if "*" in address:
        return WILDCARD
    if host in _LOCAL:  # how an app on somebody's computer or phone is meant to work
        return "" if kind == "publicClient" else OWN_COMPUTER
    if parts.scheme.lower() == "http":
        return PLAIN
    return AZURE if host.endswith(_AZURE) else ""


def _addresses(reading: Reading) -> tuple[Section, int]:
    table = Section(
        ADDRESSES,
        ["App", "Address", "For a", "Check", "Last used", "Activity"],
        intro="Where Microsoft sends somebody once they've signed in, with proof of who they are. Whoever holds the "
        "address gets that proof.",
        empty="No app registered here has a sign-in address.",
        optional=("Activity",),
        unread=reading.undated,
        about=("App", "Address"),
    )
    cut = 0
    for app_id, r in reading.registrations.items():
        found = r.get("addresses") or []
        cut += (r.get("addressCount") or 0) > len(found)
        last, activity = reading.use(app_id)
        for a in found:
            kind, address = a.get("kind"), a.get("address") or ""
            wrong = doubt(kind, address)
            table.add(
                [r.get("displayName") or app_id, address, _KINDS.get(kind, NOT_KNOWN), wrong, last, activity],
                "medium" if wrong in (PLAIN, WILDCARD) else "low" if wrong else None,
                key=f"{app_id}:{kind}:{address}",
            )
    table.worst_first()
    return table, cut


def _ways(reading: Reading) -> Section:
    table = Section(
        WAYS,
        ["App", "Sends access in the address", "Sends who somebody is in the address", "Lets a device sign in alone"]
        + ["Sign-in addresses", "Last used", "Activity"],
        intro="The first is an old way for pages in a browser, and what's in an address can be read on the way. The "
        "last is for apps on a phone or a desktop, and lets somebody be talked into signing in a stranger's device.",
        empty="No apps are registered here.",
        optional=("Activity",),
        unread=reading.undated,
    )
    for app_id, r in reading.registrations.items():
        if "asks" not in r:
            continue
        last, activity = reading.use(app_id)
        access, ident, public = (r.get(f) is True for f in ("implicitAccess", "implicitId", "publicClient"))
        table.add(
            [r.get("displayName") or app_id, access, ident, public, r.get("addressCount") or 0, last, activity],
            "medium" if access else "low" if public else None,
            key=app_id,
        )
    table.worst_first()
    return table


@source(
    "app-sign-on",
    "How people sign in to apps",
    "How people sign in to each app, whether Microsoft has blocked it, and whether people see it.",
    ("app_consents", "app_sign_ins"),
    needs=(ACCESS,),
)
def app_sign_on(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    stored = snap.objects("app_consents", "service_principal")
    if stored is None:
        out.unavailable = NOT_COLLECTED
        return
    out.sections = [_how(Reading(snap, now), {sp["_id"]: sp for sp in stored})]


@source(
    "app-registration-details",
    "App registrations in detail",
    "What each app registered here asks for beside what was agreed, where it sends people, and its older settings.",
    ("app_consents", "app_sign_ins"),
    needs=(ACCESS,),
)
def app_registration_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if snap.objects("app_consents", "service_principal") is None:
        out.unavailable = NOT_COLLECTED
        return
    reading = Reading(snap, now)
    registered = reading.registrations.values()
    if registered and not any("asks" in r for r in registered):
        out.unavailable = "What these apps ask for hasn't been read yet. Refresh Apps and consents on the client page."
        return
    addresses, cut = _addresses(reading)
    if cut:
        out.notes.append(f"{plural(cut, 'app')} had more addresses than are kept, so some may be missing.")
    out.sections = [_asks(reading, {a.app_id: a for a in reading.apps if a.app_id}), addresses, _ways(reading)]


# -- Who is told when a certificate ends -----------------------------------------------------------


@source(
    "app-certificates",
    "Sign-in certificates and who hears about them",
    "Each certificate an app signs people in with, whether it's the one in use, and who is emailed before it ends.",
    ("app_consents", "app_sign_ins", "users", "mailboxes"),
    needs=(ACCESS, IDENTITY),
)
def app_certificates(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    stored = snap.objects("app_consents", "service_principal")
    if stored is None:
        out.unavailable = NOT_COLLECTED
        return
    reading, users = Reading(snap, now), snap.objects("users", "user")
    # A shared mailbox's own account is blocked, and that's how it should be.
    shared = {
        m.get("ExternalDirectoryObjectId")
        for m in snap.objects("mailboxes", "mailbox") or []
        if m.get("RecipientTypeDetails") == "SharedMailbox"
    }
    blocked = {
        str(u.get(field)).lower()
        for u in users or []
        if u.get("accountEnabled") is False and u["_id"] not in shared
        for field in ("userPrincipalName", "mail")
        if u.get(field)
    }
    table = Section(
        TOLD,
        ["App", "Ends", "Days left", "State", "In use", "Emailed before it ends", "Somebody hears", "Last used"],
        intro="Microsoft emails these addresses 60, 30 and 7 days before a certificate ends. On the day it does, "
        "nobody gets in to that app.",
        empty="No app signs people in with a certificate.",
        about=("App", "Ends"),
    )
    by_id, asked = {sp["_id"]: sp for sp in stored}, 0
    for app in reading.apps:
        sp = by_id[app.id]
        held = [c for c in _one_each(app.credentials or []) if c.get("usage") == "Sign"]
        told = sp.get("told")
        asked += bool(held) and "told" in sp
        for n, c in enumerate(held):
            ends, state = parse_ts(c.get("endDateTime")), _state(c, now)
            used = _said(c["inUse"]) if "inUse" in c else "Yes" if len(held) == 1 else NOT_KNOWN
            left = [t for t in told or [] if t.lower() in blocked]
            if told is None:
                hears = NOT_READ if "told" not in sp else "Nobody"
            elif not told:
                hears = "Nobody"
            else:
                hears = NOT_KNOWN if users is None else "Only a blocked account" if len(left) == len(told) else "Yes"
            table.add(
                [
                    app.name,
                    ends.date().isoformat() if ends else NOT_KNOWN,
                    (ends - now).days if ends and state == WORKING else state,
                    state,
                    used,
                    told or (NOT_READ if hears == NOT_READ else []),
                    hears,
                    app.last,
                ],
                "medium" if used == "Yes" and app.on and (hears in ("Nobody", "Only a blocked account")) else None,
                key=f"{app.id}:{c.get('keyId') or n}",
            )
    table.unread = (*reading.undated[:1], *(() if asked or not table.rows else ("Somebody hears",)))
    out.sections = [table]
