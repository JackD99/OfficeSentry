"""Unused apps: every enterprise app from outside Microsoft and every app registered in the tenant, when each last
signed in, and what it can still reach.

For a technician tidying up a tenant or reviewing app access: apps nobody has used in 90 days that still hold
application permissions or consent are the ones to remove first, and registrations nobody uses whose secrets or
certificates still work are a way in nobody would miss. Built from what Apps and consents stores (service
principals, application permissions, delegated consent, registrations and their credentials) and the last
sign-ins App sign-ins reads from Entra ID's service principal sign-in activity report. Nothing here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Rows, Section, Tile
from .registry import report

UNUSED_DAYS = 90
APPS = "Enterprise apps"
REGISTRATIONS = "App registrations"
RECENT = "Last 30 days"
QUIET = "30 to 90 days ago"
OVER = f"Over {UNUSED_DAYS} days ago"
NONE = "No sign-in on record"
NEW = "New, no sign-in yet"  # registered here too recently to call unused
UNUSED = (OVER, NONE)
SIGN_IN_SCOPES = {"openid", "profile", "email", "offline_access"}  # signing in, not reaching anything
USES = (
    ("delegatedClient", "To sign people in"),
    ("appClient", "On its own"),
    ("delegatedResource", "As an API"),
    ("appResource", "As an API"),
)

NOT_COLLECTED = "App sign-ins haven't been collected yet. Refresh App sign-ins on the client page."
NO_APPS = "Apps haven't been collected yet. Refresh Apps and consents on the client page."
NO_LICENCE = (
    "Microsoft only keeps app sign-in activity for tenants with Entra ID P1 (included in Microsoft 365 "
    "Business Premium, E3 and E5). This tenant doesn't have it, so when each app last signed in isn't "
    "known. The Apps and consents report still lists every app and what it can reach."
)
NO_PERMISSION = (
    "Office Sentry can't read this tenant's app sign-in activity. It needs the AuditLog.Read.All "
    "permission: open the client page, send the consent link to the client's Global Admin again and "
    "ask them to accept."
)


def _activity(last: datetime | None, created: datetime | None, read: datetime) -> str:
    """How long an app had gone unused when its sign-ins were read."""
    if last is None:
        return NEW if created and created >= read - timedelta(days=UNUSED_DAYS) else NONE
    if last >= read - timedelta(days=30):
        return RECENT
    return QUIET if last >= read - timedelta(days=UNUSED_DAYS) else OVER


def _made_by(sp: dict) -> str:
    if sp.get("ownTenant") is True:
        return "This organisation"
    verified = sp.get("verifiedPublisher")
    if isinstance(verified, str) and verified:
        return f"{verified} (verified)"
    publisher = sp.get("publisherName")
    return f"{publisher} (unverified)" if isinstance(publisher, str) and publisher else "Unknown publisher"


def _consent(grants: list[dict]) -> str:
    if any(g.get("consentType") == "AllPrincipals" for g in grants):
        return "Everyone"
    people = {g.get("principalId") for g in grants if g.get("principalId")}
    return plural(len(people), "person", "people") if people else ""


def _scopes(grants: list[dict]) -> list[str]:
    """What people, or an admin for everyone, let the app do as them, less the scopes that only sign them in."""
    held = {s for g in grants for s in g.get("scopes") or [] if isinstance(s, str)}
    return sorted(held - SIGN_IN_SCOPES, key=str.lower)


def _last(seen: dict) -> datetime | None:
    return max((t for t in (parse_ts(seen.get(k)) for k in ("last", *(k for k, _ in USES))) if t), default=None)


def _working(app: dict, now: datetime) -> tuple[str, datetime | None]:
    """The registration's secrets and certificates that still work ("2 secrets, 1 certificate"), and when the
    last of them stops."""
    live = []
    for c in app.get("credentials") or []:
        ends = parse_ts(c.get("endDateTime")) if isinstance(c, dict) else None
        if ends and ends > now:
            live.append((c.get("type"), ends))
    counts = [plural(n, k) for k in ("secret", "certificate") if (n := sum(kind == k for kind, _ in live))]
    return ", ".join(counts), max((e for _, e in live), default=None)


@report(
    "unused-apps",
    "Unused apps",
    f"Every app from outside Microsoft and every app registered in the tenant, with when it last signed in and what "
    f"it can reach. Those unused for {UNUSED_DAYS} days that could still get in come first.",
    ("app_sign_ins", "app_consents"),
    group="devices",
    order=30,
    keywords="enterprise applications service principals app registrations app sign-in activity last used stale "
    "inactive apps oauth secrets certificates clean up cleanup",
)
def build(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = snap.read_at("app_sign_ins", now)
    # Collections before the status had its own kind stored it as "sign_in_status".
    status = (
        snap.objects("app_sign_ins", "app_sign_in_status") or snap.objects("app_sign_ins", "sign_in_status") or [None]
    )[0]
    principals = snap.objects("app_consents", "service_principal")
    if status is None:
        report.unavailable = NOT_COLLECTED
        return
    if not status.get("available"):
        report.unavailable = NO_PERMISSION if status.get("reason") == "permission" else NO_LICENCE
        return
    if principals is None:
        report.unavailable = NO_APPS
        return

    activity = {
        a["_id"].lower(): a for a in snap.objects("app_sign_ins", "app_activity") or [] if isinstance(a.get("_id"), str)
    }
    permissions: dict[str, list[str]] = {}
    for p in snap.objects("app_consents", "app_permission") or []:
        if isinstance(p.get("permission"), str):
            permissions.setdefault(p.get("clientId"), []).append(p["permission"])
    grants: dict[str, list[dict]] = {}
    for g in snap.objects("app_consents", "delegated_grant") or []:
        grants.setdefault(g.get("clientId"), []).append(g)
    registrations = {
        a["appId"].lower(): a
        for a in snap.objects("app_consents", "application") or []
        if isinstance(a.get("appId"), str) and a["appId"]
    }

    section = Section(
        APPS,
        [
            "App",
            "Made by",
            "Last sign-in",
            "Activity",
            "Used",
            "Application permissions",
            "Delegated permissions",
            "Consented for",
            "Enabled",
        ],
        intro=f"Apps from outside Microsoft in this tenant and when each last signed in. Apps unused "
        f"for {UNUSED_DAYS} days that still hold permissions are flagged: remove them, or ask "
        "whoever added them whether they're still needed. Application permissions work with nobody signed in; "
        "delegated ones reach what the person using the app can.",
        empty="No apps from outside Microsoft.",
        optional=("Used",),
    )
    rows = []
    by_app: dict[str, tuple[list[str], list[str], bool]] = {}  # what each app reaches here, for its registration
    for sp in principals:
        app_id = sp.get("appId") if isinstance(sp.get("appId"), str) else ""
        if (
            sp.get("microsoft") is True
            or sp.get("type") not in ("Application", None)
            or app_id.lower() in snap.own_app_ids
        ):
            continue
        seen = activity.get(app_id.lower()) or {}
        last = _last(seen)
        made = registrations.get(app_id.lower()) or {}
        state = _activity(last, parse_ts(made.get("createdDateTime")), read)
        uses = list(dict.fromkeys(label for key, label in USES if parse_ts(seen.get(key))))
        held = sorted(set(permissions.get(sp.get("_id"), [])))
        granted = grants.get(sp.get("_id"), [])
        consent, scopes = _consent(granted), _scopes(granted)
        enabled = sp.get("accountEnabled") is not False
        by_app[app_id.lower()] = (held, scopes, enabled)
        flag = None
        if enabled and state in UNUSED:
            flag = "medium" if held or consent else "low"
        name = sp.get("displayName") or app_id or sp.get("_id")
        rows.append(
            (
                (not flag, flag != "medium", UNUSED.index(state) if state in UNUSED else 2, str(name).lower()),
                [
                    name,
                    _made_by(sp),
                    last.date().isoformat() if last else "",
                    state,
                    uses,
                    held,
                    scopes,
                    consent,
                    enabled,
                ],
                flag,
                sp["_id"],
            )
        )
    for _, row, flag, key in sorted(rows, key=lambda r: r[0]):
        section.add(row, flag, key=key)
    registered = _registrations(registrations, activity, by_app, snap.own_app_ids, read, now)
    report.sections = [section, registered]

    live = [r for _, r, *_ in rows if r[-1] is True]
    unused = sum(r[3] in UNUSED for r in live)
    holding = sum(f == "medium" for _, _, f, _ in rows)
    forgotten = sum(f is not None for f in registered.flags)
    never = sum(r[3] == NONE for r in live)
    report.tiles = [
        Tile(
            f"Unused for {UNUSED_DAYS}+ days",
            unused,
            f"Of {plural(len(live), 'enabled app')}",
            "warn" if unused else "ok",
            Rows(APPS, {"Activity": list(UNUSED), "Enabled": "Yes"}),
        ),
        Tile(
            "Unused but still has access",
            holding,
            "Holds permissions or consent nobody is using",
            "bad" if holding else "ok",
            Rows(APPS, flagged=True),
        ),
        Tile(
            "No sign-in on record",
            never,
            "Enabled, never seen signing in",
            rows=Rows(APPS, {"Activity": NONE, "Enabled": "Yes"}),
        ),
        Tile(
            "Unused with working credentials",
            forgotten,
            f"Of {plural(len(registered.rows), 'app registration')}",
            "warn" if forgotten else "ok",
            Rows(REGISTRATIONS, {"Flag": ["medium", "low"]} if forgotten else {}),
        ),
        Tile(
            "Used in the last 30 days",
            sum(r[3] == RECENT for r in live),
            "Enabled apps",
            rows=Rows(APPS, {"Activity": RECENT, "Enabled": "Yes"}),
        ),
    ]
    report.footnote = (
        "From Entra ID's app sign-in activity, which keeps the latest time each app signed people in, signed in on "
        'its own or was called as an API. "No sign-in on record" means Microsoft has none: the app may never '
        "have been used, or not for a long time. An app registered here in the last "
        f"{UNUSED_DAYS} days that hasn't signed in counts as new, not unused. Microsoft's own apps and Office "
        "Sentry's are left out. Remove an app in the Microsoft Entra admin center (Enterprise applications, or App "
        "registrations for one made here); Office Sentry only reads them."
    )


def _registrations(
    registrations: dict, activity: dict, by_app: dict, ours: set[str], read: datetime, now: datetime
) -> Section:
    """The apps registered in this tenant. One nobody has used whose secret or certificate still works is flagged:
    whoever has the secret can still sign in as it."""
    section = Section(
        REGISTRATIONS,
        ["App", "Created", "Last sign-in", "Activity", "Working credentials", "Work until", "Can reach"],
        intro=f"Apps registered in this tenant, usually for an integration or a script. One unused for {UNUSED_DAYS} "
        "days whose secret or certificate still works is flagged: anyone who has kept it can sign in as the app. "
        "Delete the secret, or the registration if nobody needs it.",
        empty="No apps are registered in this tenant.",
    )
    rows = []
    for app_id, app in registrations.items():
        if app_id in ours:
            continue
        created, last = parse_ts(app.get("createdDateTime")), _last(activity.get(app_id) or {})
        state = _activity(last, created, read)
        working, until = _working(app, now)
        held, scopes, enabled = by_app.get(app_id, ([], [], True))
        flag = ("medium" if held or scopes else "low") if working and enabled and state in UNUSED else None
        name = app.get("displayName") or app_id
        rows.append(
            (
                (not flag, flag != "medium", UNUSED.index(state) if state in UNUSED else 2, str(name).lower()),
                [
                    name,
                    created.date().isoformat() if created else "",
                    last.date().isoformat() if last else "",
                    state,
                    working or "None",
                    until.date().isoformat() if until else "",
                    [*held, *(s for s in scopes if s not in held)],
                ],
                flag,
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        section.add(row, flag)
    return section
