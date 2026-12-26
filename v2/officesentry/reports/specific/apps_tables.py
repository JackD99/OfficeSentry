"""Rows for the report library's reports on connected apps: every app, every permission one holds, every secret and
certificate, every app registered here and everything a person agreed to.

Apps and consents and Unused apps answer a question each, with a row for an app. These have a row for each thing an app
holds, beside what's known about the app. They read what those two reports read, through the same functions, so an app
has the same risk, maker and last use wherever it's shown. Nothing here calls Microsoft.

A secret's name isn't shown, only whether it has one: people paste the secret itself there.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ... import ai_tools
from ...app_access import BROAD, SENSITIVE_DELEGATED, TAKEOVER, _one_each
from ...checks.apps import app_risks
from ...devices import parse_ts
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section
from ..registry import source
from ..unused_apps import USES, _activity, _last, _made_by

ACCESS, IDENTITY = "reports.devices", "reports.identity"
APPS, HELD = "Connected apps", "What each app may do"
CREDENTIALS, REGISTERED = "Secrets and certificates", "Apps registered here"
CONSENTS, PEOPLE = "What people agreed to", "People who connected apps"
NOT_COLLECTED = "Apps haven't been collected yet. Refresh Apps and consents on the client page."

NOT_KNOWN, NOT_READ = "Not known", "Not read"
SUPPLIER, OURS, MICROSOFT, IDENTITY_KIND = "From a supplier", "Made here", "Microsoft's", "Managed identity"
VERIFIED, UNVERIFIED, NAMELESS = "Yes", "No", "It doesn't say who made it"
DATA, SIGNS_IN, NOTHING = "Reaches data", "Only signs people in", "None"
ITSELF, EVERYONE, SOME = "By itself", "For everyone", "For some people"
WORKING, EXPIRED = "Working", "Expired"
SECRET, CERTIFICATE, SIGNING = "Secret", "Certificate", "Sign-in certificate"
ENABLED, BLOCKED, GONE = "Can sign in", "Blocked", "No longer here"

# What a permission reaches, past what ``ai_tools.reach`` knows, by its first word.
DEVICES, SIGN_IN_RULES, ADMIN = "Devices", "Sign-in and security settings", "Admin rights and apps"
USAGE, SIGNING_IN, OTHER = "Usage and service health", "Signing in", "Something else"
_AREAS = {
    DEVICES: ("Device", "DeviceCommand", "DeviceLocalCredential", "BitlockerKey", "CloudPC"),
    SIGN_IN_RULES: ("Policy", "SecurityEvents", "SecurityAlert", "SecurityIncident", "SecurityActions")
    + ("ThreatHunting", "ThreatIndicators", "ThreatSubmission", "IdentityProvider", "IdentityRiskEvent")
    + ("IdentityRiskyUser", "IdentityRiskyServicePrincipal", "AuditLog", "AuditLogsQuery", "Domain")
    + ("UserAuthenticationMethod", "InformationProtectionPolicy", "RecordsManagement", "eDiscovery"),
    ADMIN: ("RoleManagement", "RoleAssignmentSchedule", "RoleEligibilitySchedule", "PrivilegedAccess")
    + ("PrivilegedAssignmentSchedule", "PrivilegedEligibilitySchedule", "Application", "AppRoleAssignment")
    + ("DelegatedPermissionGrant", "AppCatalog", "Exchange", "EntitlementManagement", "AccessReview"),
    USAGE: ("Reports", "ServiceHealth", "ServiceMessage"),
}
_BY_WORD = {word.lower(): area for area, words in _AREAS.items() for word in words}
_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_WRITES = re.compile(r"write|manage|fullcontrol|full_access|send|create|delete|accessasuser|privileged", re.IGNORECASE)
SENDS = frozenset(
    {"mail.send", "mail.send.shared", "smtp.send", "smtp.sendasapp", "full_access_as_app", "full_access_as_user"}
    | {"ews.accessasuser.all"}
)
AUDIENCES = {
    "AzureADMyOrg": "This organisation",
    "AzureADMultipleOrgs": "Any organisation",
    "AzureADandPersonalMicrosoftAccount": "Any organisation, and personal accounts",
    "PersonalMicrosoftAccount": "Personal accounts only",
}


def area(permission: str) -> str:
    """What a permission reaches, in one of a few words. One Microsoft gave only an ID for isn't known."""
    if _ID.fullmatch(permission):
        return NOT_KNOWN
    reach = ai_tools.reach(permission)
    if not reach:
        return SIGNING_IN
    word = permission.split(".")[0].lower()
    if word.startswith("devicemanagement"):
        return DEVICES
    return _BY_WORD.get(word) or (reach if reach != permission else OTHER)


def writes(permission: str) -> str:
    """Whether a permission lets an app change or send something, or only read: Yes, No or "Not known"."""
    if _WRITES.search(permission):
        return "Yes"
    return "No" if "read" in permission.lower() or area(permission) == SIGNING_IN else NOT_KNOWN


@dataclass
class App:
    """An app in the client's directory with what every table says about it."""

    id: str
    name: str
    app_id: str
    kind: str
    maker: str
    checked: str
    on: bool
    credentials: list[dict] | None
    alone: list[dict]  # permissions it holds itself
    grants: list[dict]  # what people, or an admin for everyone, agreed to
    unread: bool  # whether what it holds itself couldn't be read
    risk: str
    last: str
    activity: str
    used: list[str]

    @property
    def scopes(self) -> set[str]:
        return {s for g in self.grants for s in g.get("scopes") or [] if isinstance(s, str)}

    @property
    def people(self) -> set[str]:
        return {g["principalId"] for g in self.grants if g.get("principalId")}

    @property
    def everyone(self) -> bool:
        return any(g.get("consentType") == "AllPrincipals" for g in self.grants)

    @property
    def access(self) -> str:
        held = self.scopes | {p["permission"] for p in self.alone}
        if any(area(p) != SIGNING_IN for p in held):
            return DATA
        return NOT_READ if self.unread else SIGNS_IN if held else NOTHING


def _date(value) -> str:
    found = parse_ts(value)
    return found.date().isoformat() if found else ""


def _by_client(rows: Iterable[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row.get("clientId"), []).append(row)
    return out


class Reading:
    """The client's apps, with when each was last used if Microsoft keeps that for this client."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        # Collections before the status had its own kind stored it as "sign_in_status".
        status = snap.objects("app_sign_ins", "app_sign_in_status") or snap.objects("app_sign_ins", "sign_in_status")
        self.dated = bool(status and status[0].get("available"))
        self.read = snap.read_at("app_sign_ins" if self.dated else "app_consents", now)
        self.registrations = {
            a["appId"].lower(): a
            for a in snap.objects("app_consents", "application") or []
            if isinstance(a.get("appId"), str) and a["appId"] and a["appId"].lower() not in snap.own_app_ids
        }
        self.seen = {
            a["_id"].lower(): a
            for a in (snap.objects("app_sign_ins", "app_activity") or [] if self.dated else [])
            if isinstance(a.get("_id"), str)
        }
        self.apps = self._apps(snap)

    def use(self, app_id: str) -> tuple[str, str]:
        """When an app last signed in, and how long ago in the words Unused apps has: "Last 30 days", "30 to 90 days
        ago", "Over 90 days ago", "No sign-in on record" or "New, no sign-in yet"."""
        if not self.dated:
            return NOT_KNOWN, NOT_KNOWN
        last = _last(self.seen.get(app_id) or {})
        made = parse_ts((self.registrations.get(app_id) or {}).get("createdDateTime"))
        return last.date().isoformat() if last else "", _activity(last, made, self.read)

    @property
    def undated(self) -> tuple[str, ...]:
        return () if self.dated else ("Last used", "Activity")

    def _apps(self, snap: TenantSnapshot) -> list[App]:
        alone = _by_client(
            p for p in snap.objects("app_consents", "app_permission") or [] if isinstance(p.get("permission"), str)
        )
        grants = _by_client(snap.objects("app_consents", "delegated_grant") or [])
        risks = {a["id"]: (a["severity"] or "low").title() for a in app_risks(snap) or []}
        out = []
        for sp in snap.objects("app_consents", "service_principal") or []:
            app_id = sp["appId"].lower() if isinstance(sp.get("appId"), str) else ""
            if app_id in snap.own_app_ids:
                continue
            microsoft, held = sp.get("microsoft") is True, grants.get(sp["_id"], [])
            if sp.get("type") == "ManagedIdentity":
                kind, maker = IDENTITY_KIND, "This organisation"
            elif sp.get("type") not in ("Application", None):
                continue  # what signs in with an old kind of app, or an agent, which has its own report
            elif microsoft:
                if not held and not sp.get("credentials"):
                    continue  # every client has hundreds of these
                kind, maker = MICROSOFT, "Microsoft"
            else:
                kind, maker = (OURS if sp.get("ownTenant") is True else SUPPLIER), _made_by(sp)
            verified = sp.get("verifiedPublisher")
            checked = VERIFIED if verified or kind != SUPPLIER else UNVERIFIED if sp.get("publisherName") else NAMELESS
            unread = kind in (MICROSOFT, IDENTITY_KIND) or bool(sp.get("permissionsUnread"))
            last, activity = self.use(app_id)
            seen = self.seen.get(app_id) or {}
            out.append(
                App(
                    sp["_id"],
                    sp.get("displayName") or app_id or sp["_id"],
                    app_id,
                    kind,
                    maker,
                    checked,
                    sp.get("accountEnabled") is not False,
                    sp.get("credentials"),
                    alone.get(sp["_id"], []),
                    held,
                    unread,
                    risks.get(sp["_id"]) or (NOT_READ if unread else NOTHING),
                    last,
                    activity,
                    list(dict.fromkeys(label for key, label in USES if parse_ts(seen.get(key)))),
                )
            )
        return sorted(out, key=lambda a: a.name.lower())


def _flag(risk: str) -> str | None:
    return risk.lower() if risk in ("High", "Medium") else None


def _areas(permissions: Iterable[str]) -> list[str]:
    return sorted({a for p in permissions if (a := area(p)) != SIGNING_IN})


# -- Every app -------------------------------------------------------------------------------------


def _every_app(reading: Reading) -> Section:
    table = Section(
        APPS,
        ["App", "Made by", "Kind", "Access", "Reaches", "Risk", "Last used", "Switched on"]
        + ["Works by itself", "Agreed for", "People", "Activity", "Used", "Maker checked by Microsoft"]
        + ["Another has its name", "Working secrets", "App ID"],
        intro="Every app from outside Microsoft, every managed identity, and Microsoft's own apps that somebody here "
        "gave more access or a secret. Risk goes by the permissions an app holds and whether Microsoft has checked "
        "its maker.",
        empty="No connected apps.",
        optional=("Works by itself", "Agreed for", "People", "Activity", "Used", "Maker checked by Microsoft")
        + ("Another has its name", "Working secrets", "App ID"),
        unread=reading.undated,
    )
    names = Counter(a.name.lower() for a in reading.apps)
    for a in reading.apps:
        working = (
            NOT_KNOWN
            if a.credentials is None
            else sum(c.get("type") == "secret" and _state(c, reading.read) == WORKING for c in _one_each(a.credentials))
        )
        table.add(
            [
                a.name,
                a.maker,
                a.kind,
                a.access,
                _areas(a.scopes | {p["permission"] for p in a.alone}),
                a.risk,
                a.last,
                a.on,
                NOT_READ if a.unread and not a.alone else bool(a.alone),
                EVERYONE if a.everyone else plural(len(a.people), "person", "people") if a.people else "",
                len(a.people),
                a.activity,
                a.used,
                a.checked,
                names[a.name.lower()] > 1,
                working,
                a.app_id,
            ],
            _flag(a.risk),
            key=a.id,
        )
    table.worst_first()
    return table


# -- Every permission ------------------------------------------------------------------------------


def _permissions(reading: Reading) -> Section:
    table = Section(
        HELD,
        ["App", "Made by", "Permission", "Reaches", "Can change things", "How", "Given", "Last used"]
        + ["People", "Service", "Powerful", "Could take over", "Can send email", "Switched on", "Activity"],
        intro="One row for each permission. By itself means with nobody signed in, over everybody's data. For everyone "
        "and for some people mean only what the person using the app can already open.",
        empty="No app holds a permission.",
        optional=("People", "Service", "Powerful", "Could take over", "Can send email", "Switched on", "Activity"),
        unread=reading.undated,
        about=("App", "Permission", "How"),
    )
    for a in reading.apps:
        held: dict[tuple[str, str, str], dict] = {}
        for p in a.alone:
            held[(p["permission"], p.get("resource") or "", ITSELF)] = {"given": _date(p.get("createdDateTime"))}
        for g in a.grants:
            everyone = g.get("consentType") == "AllPrincipals"
            for s in g.get("scopes") or []:
                if isinstance(s, str):
                    key = (s, g.get("resource") or "", EVERYONE if everyone else SOME)
                    found = held.setdefault(key, {"people": set()})
                    if not everyone and g.get("principalId"):
                        found["people"].add(g["principalId"])
        for (permission, service, how), more in sorted(held.items()):
            powerful = permission in (BROAD if how == ITSELF else SENSITIVE_DELEGATED | TAKEOVER)
            table.add(
                [
                    a.name,
                    a.maker,
                    permission,
                    area(permission),
                    writes(permission),
                    how,
                    more.get("given", "") if how == ITSELF else "Not recorded",
                    a.last,
                    len(more.get("people", ())) if how == SOME else "",
                    service,
                    powerful,
                    permission in TAKEOVER,
                    permission.lower() in SENDS,
                    a.on,
                    a.activity,
                ],
                ("high" if how == ITSELF else "medium") if powerful and a.on else None,
                key=f"{a.id}:{service}:{permission}:{how}",
            )
    table.worst_first()
    return table


# -- Every secret and certificate ------------------------------------------------------------------


def _state(credential: dict, now: datetime) -> str:
    ends = parse_ts(credential.get("endDateTime"))
    return NOT_KNOWN if ends is None else WORKING if ends > now else EXPIRED


def _credentials(reading: Reading, now: datetime) -> Section:
    table = Section(
        CREDENTIALS,
        ["App", "Added to", "Kind", "Starts", "Ends", "Days left", "State", "Another works until", "Last used"]
        + ["Runs for (days)", "Has a name", "Risk of the app", "Activity", "Made by"],
        intro="What each app signs in with. The dates only: Microsoft never gives the secret itself. An app stops "
        "working on the day its last one ends.",
        empty="No app has a secret or a certificate.",
        optional=("Runs for (days)", "Has a name", "Risk of the app", "Activity", "Made by"),
        unread=reading.undated,
        about=("App", "Kind", "Starts", "Ends"),
    )
    by_id = {a.app_id: a for a in reading.apps if a.app_id}
    rows = []
    for app_id, r in reading.registrations.items():
        name = r.get("displayName") or app_id
        rows.append((name, "This organisation's app", app_id, "This organisation", r.get("credentials") or []))
    for a in reading.apps:
        where = {MICROSOFT: "Microsoft's app", SUPPLIER: "A supplier's app"}.get(a.kind, "This organisation's app")
        rows.append((a.name, where, a.app_id, a.maker, _one_each(a.credentials or [])))
    for name, where, app_id, maker, held in rows:
        app = by_id.get(app_id)
        last, activity = reading.use(app_id)
        for i, c in enumerate(held):
            starts, ends = parse_ts(c.get("startDateTime")), parse_ts(c.get("endDateTime"))
            state = _state(c, now)
            others = [e for j, o in enumerate(held) if j != i and (e := parse_ts(o.get("endDateTime"))) and e > now]
            later = [e for e in others if ends and e > ends]
            kind = SIGNING if c.get("usage") == "Sign" else SECRET if c.get("type") == "secret" else CERTIFICATE
            left = (ends - now).days if ends and state == WORKING else EXPIRED if state == EXPIRED else NOT_KNOWN
            table.add(
                [
                    name,
                    where,
                    kind,
                    _date(c.get("startDateTime")) or NOT_KNOWN,
                    _date(c.get("endDateTime")) or NOT_KNOWN,
                    left,
                    state,
                    max(later).date().isoformat() if later else "",
                    last,
                    (ends - starts).days if starts and ends else NOT_KNOWN,
                    bool(c.get("displayName")) if "displayName" in c else NOT_KNOWN,
                    app.risk if app else NOTHING,
                    activity,
                    maker,
                ],
                "medium" if state == WORKING and left <= 30 and not later else None,
                key=f"{app_id}:{where}:{i}:{c.get('keyId') or ''}",
            )
    return table


# -- Every app registered here ---------------------------------------------------------------------


def _registered(reading: Reading, now: datetime) -> Section:
    table = Section(
        REGISTERED,
        ["App", "Created", "Who may sign in", "Working secrets", "Working certificates", "Last used", "Reaches"]
        + ["Risk", "Activity", "Set up here", "App ID"],
        intro="Apps somebody registered in this organisation, usually for an integration or a script.",
        empty="No apps are registered here.",
        optional=("Risk", "Activity", "Set up here", "App ID"),
        unread=reading.undated,
    )
    by_id = {a.app_id: a for a in reading.apps if a.app_id}
    for app_id, r in sorted(reading.registrations.items(), key=lambda i: str(i[1].get("displayName") or "").lower()):
        app, held = by_id.get(app_id), r.get("credentials") or []
        working = Counter(c.get("type") for c in held if _state(c, now) == WORKING)
        last, activity = reading.use(app_id)
        table.add(
            [
                r.get("displayName") or app_id,
                _date(r.get("createdDateTime")),
                AUDIENCES.get(r.get("audience"), NOT_KNOWN),
                working["secret"],
                working["certificate"],
                last,
                _areas(app.scopes | {p["permission"] for p in app.alone}) if app else "",
                app.risk if app else NOTHING,
                activity,
                app is not None,
                app_id,
            ],
            _flag(app.risk) if app else None,
            key=app_id,
        )
    return table


@source(
    "app-details",
    "Connected apps in detail",
    "Every connected app, permission, secret and registration, a row for each.",
    ("app_consents", "app_sign_ins"),
    needs=(ACCESS,),
)
def app_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if snap.objects("app_consents", "service_principal") is None:
        out.unavailable = NOT_COLLECTED
        return
    reading = Reading(snap, now)
    out.sections = [_every_app(reading), _permissions(reading), _credentials(reading, now), _registered(reading, now)]
    _say_what_is_missing(out, reading)


def _say_what_is_missing(out: DataReport, reading: Reading) -> None:
    unread = sum(a.unread and a.kind in (SUPPLIER, OURS) for a in reading.apps)
    if unread:
        out.notes.append(f"What {plural(unread, 'app')} may do by itself couldn't be read, so this may be short.")


# -- What people agreed to -------------------------------------------------------------------------


@source(
    "app-agreements",
    "What people let apps do",
    "Every app a person connected to their own account, and what it can reach there.",
    ("app_consents", "app_sign_ins", "users", "admin_roles"),
    needs=(ACCESS, IDENTITY),
)
def app_agreements(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if snap.objects("app_consents", "service_principal") is None:
        out.unavailable = NOT_COLLECTED
        return
    reading = Reading(snap, now)
    known = snap.objects("users", "user")
    users = {u["_id"]: u for u in known or []}
    roles = snap.objects("admin_roles", "role_assignment")
    admins = {r.get("principalId") for r in roles or []}
    lost = () if known is not None else ("Account", "Type")
    table = Section(
        CONSENTS,
        ["Person", "App", "Made by", "Reaches", "Powerful", "Account", "Last used"]
        + ["Type", "Admin", "Permissions", "Switched on"],
        intro="Apps people connected to their own account. Each reaches what that person can open. Last used is when "
        "anybody here last used the app.",
        empty="Nobody has connected an app to their account.",
        optional=("Type", "Admin", "Permissions", "Switched on"),
        unread=(*reading.undated[:1], *lost, *(() if roles is not None else ("Admin",))),
        about=("Person", "App"),
    )
    people: dict[str, list[tuple[App, set[str]]]] = {}
    for a in reading.apps:
        for person in a.people:
            scopes = {s for g in a.grants if g.get("principalId") == person for s in g.get("scopes") or []}
            people.setdefault(person, []).append((a, {s for s in scopes if isinstance(s, str)}))

    def about(person: str) -> tuple[str, str, str, str]:
        user = users.get(person)
        if user is None:
            state = GONE if known is not None else NOT_KNOWN
            return f"Account {person}", state, NOT_KNOWN, NOT_KNOWN if roles is None else _yes(person in admins)
        state = BLOCKED if user.get("accountEnabled") is False else ENABLED
        kind = "Guest" if user.get("userType") == "Guest" else "Member"
        admin = NOT_KNOWN if roles is None else _yes(person in admins)
        return user.get("userPrincipalName") or user.get("displayName") or person, state, kind, admin

    totals = Section(
        PEOPLE,
        ["Person", "Apps", "Powerful apps", "Account", "Type", "Admin"],
        intro="How many apps each person connected to their own account.",
        empty="Nobody has connected an app to their account.",
        unread=(*lost, *(() if roles is not None else ("Admin",))),
    )
    for person, held in sorted(people.items(), key=lambda i: about(i[0])[0].lower()):
        name, state, kind, admin = about(person)
        powerful = 0
        for a, scopes in held:
            strong = bool(scopes & (SENSITIVE_DELEGATED | TAKEOVER))
            powerful += strong
            table.add(
                [name, a.name, a.maker, _areas(scopes), strong, state, a.last, kind, admin, sorted(scopes), a.on],
                "medium" if strong and a.on and a.checked != VERIFIED else None,
                key=f"{person}:{a.id}",
                person=person,
            )
        totals.add([name, len(held), powerful, state, kind, admin], key=person, person=person)
    table.worst_first()
    out.sections = [table, totals]


def _yes(value: bool) -> str:
    return "Yes" if value else "No"
