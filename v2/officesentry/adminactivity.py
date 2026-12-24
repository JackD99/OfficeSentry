"""Admin activity: which Entra ID directory audit events matter, and what they mean.

Shared by the admin activity collector, its report and the federation check.
The directory audit log records thousands of routine events (service
principals updated by Microsoft, licence changes...). Only the activities in
``ACTIVITIES`` are kept: the ones an MSP would want to know someone did.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from functools import lru_cache

from .app_access import BROAD, TAKEOVER, scopes_in
from .devices import parse_ts
from .entra import PERMISSIONS

WINDOW_DAYS = 30  # how far back we ask for
FREE_RETENTION_DAYS = 7  # what Entra ID keeps without P1
MAX_TARGETS = 5

# Kinds of change, and the area each belongs to in the report.
AREAS = {
    "role_grant": "Admin roles",
    "role_removal": "Admin roles",
    "role_activation": "Admin roles",
    "ca": "Conditional Access",
    "auth_policy": "Tenant policies",
    "consent": "Apps",
    "app_role": "Apps",
    "app_credential": "Apps",
    "app_owner": "Apps",
    "federation": "Domains",
    "domain": "Domains",
    "password_reset": "Accounts",
    "user_delete": "Accounts",
    "user_restore": "Accounts",
    "security_info": "Accounts",
    "partner": "Partners",
}

# (category, activityDisplayName) -> kind. Names are compared after normalising (see _norm),
# because Microsoft writes some with an en dash and a trailing space.
_ACTIVITIES = {
    "RoleManagement": {
        "role_grant": (
            "Add member to role",
            "Add eligible member to role",
            "Add scoped member to role",
            "Add member to role in PIM completed (permanent)",
            "Add member to role in PIM completed (timebound)",
            "Add eligible member to role in PIM completed (permanent)",
            "Add eligible member to role in PIM completed (timebound)",
            "Add member to role outside of PIM (permanent)",
        ),
        "role_removal": (
            "Remove member from role",
            "Remove eligible member from role",
            "Remove scoped member from role",
            "Remove member from role in PIM completed (permanent)",
            "Remove member from role in PIM completed (timebound)",
            "Remove eligible member from role in PIM completed (permanent)",
            "Remove eligible member from role in PIM completed (timebound)",
            "Remove permanent direct role assignment",
            "Remove permanent eligible role assignment",
        ),
        "role_activation": ("Add member to role completed (PIM activation)",),
    },
    "Policy": {
        "ca": (
            "Add conditional access policy",
            "Update conditional access policy",
            "Delete conditional access policy",
            "Add named location",
            "Update named location",
            "Delete named location",
        ),
        "auth_policy": (
            "Update authorization policy",
            "Authentication Methods Policy Update",
            "Update authentication methods policy",
            "Update security defaults",
        ),
    },
    "ApplicationManagement": {
        "consent": ("Consent to application", "Add delegated permission grant"),
        "app_role": ("Add app role assignment to service principal",),
        "app_credential": (
            "Add service principal credentials",
            "Remove service principal credentials",
            "Update application - Certificates and secrets management",
            "Create application - Certificates and secrets management",
        ),
        "app_owner": ("Add owner to application", "Add owner to service principal"),
    },
    "DirectoryManagement": {
        "federation": ("Set domain authentication", "Set federation settings on domain"),
        "domain": (
            "Add unverified domain",
            "Add verified domain",
            "Verify domain",
            "Verify email verified domain",
            "Remove unverified domain",
            "Remove verified domain",
            "Delete domain",
        ),
        "partner": ("Add partner to company", "Remove partner from company"),
    },
    "UserManagement": {
        "password_reset": ("Reset user password", "Reset password (by admin)"),
        "user_delete": ("Delete user", "Hard delete user"),
        "user_restore": ("Restore user",),
        "security_info": (
            "Admin registered security info",
            "Admin updated security info",
            "Admin deleted security info",
            "Admin registered temporary access pass method for user",
            "User deleted security info",
        ),
    },
}


@lru_cache(maxsize=4096)  # a few hundred names, on millions of events
def _norm(name: str | None) -> str:
    return re.sub(r"\s+", " ", (name or "").replace("–", "-").replace("—", "-")).strip().lower()


ACTIVITIES: dict[tuple[str, str], str] = {
    (category.lower(), _norm(name)): kind
    for category, kinds in _ACTIVITIES.items()
    for kind, names in kinds.items()
    for name in names
}

CA_STATES = {"enabled": "On", "disabled": "Off", "enabledForReportingButNotEnforced": "Report-only"}
SECURITY_DEFAULTS = "update security defaults"  # the activity, as _norm writes it
KEY_TYPES = {"Password": "secret", "AsymmetricX509Cert": "certificate", "Symmetric": "symmetric key"}


def kind_of(event: dict) -> str | None:
    """The kind of security-relevant change, or None for an event we don't keep."""
    return ACTIVITIES.get(((event.get("category") or "").lower(), _norm(event.get("activityDisplayName"))))


def _value(raw):
    """Modified property values are JSON-encoded strings; decode them when possible."""
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _props(event: dict) -> dict[str, tuple]:
    props = {}
    for target in event.get("targetResources") or []:
        for p in (target or {}).get("modifiedProperties") or []:
            if p.get("displayName") and p["displayName"] not in props:
                props[p["displayName"]] = (_value(p.get("oldValue")), _value(p.get("newValue")))
    return props


def _actor(event: dict) -> tuple[str, str, str]:
    """(who, 'user' or 'app', IP address)."""
    by = event.get("initiatedBy") or {}
    user, app = by.get("user") or {}, by.get("app") or {}
    if user.get("userPrincipalName") or user.get("displayName"):
        return user.get("userPrincipalName") or user["displayName"], "user", user.get("ipAddress") or ""
    if app.get("displayName") or app.get("servicePrincipalName") or app.get("appId"):
        return app.get("displayName") or app.get("servicePrincipalName") or app["appId"], "app", ""
    return "Unknown", "", user.get("ipAddress") or ""


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _actor_id(event: dict, actor_type: str) -> str | None:
    """Microsoft's id for whoever ``_actor`` names: a name can change or be given to somebody else, an id can't."""
    by = event.get("initiatedBy") or {}
    user, app = by.get("user") or {}, by.get("app") or {}
    return (
        _text(app.get("servicePrincipalId")) or _text(app.get("appId"))
        if actor_type == "app"
        else _text(user.get("id"))
    )


def _keys(value) -> dict[str, str]:
    """KeyIdentifier -> KeyType from an app's KeyDescription property."""
    text = json.dumps(value) if not isinstance(value, str) else value
    return dict(re.findall(r"KeyIdentifier=([^,\]\"]+),KeyType=([^,\]\"]+)", text or ""))


def normalise(event: dict) -> dict:
    """A compact, stored form of one directory audit event."""
    kind = kind_of(event) or ""
    props = _props(event)
    actor, actor_type, ip = _actor(event)
    targets = [t for t in event.get("targetResources") or [] if t]
    old_role, new_role = props.get("Role.DisplayName") or (None, None)
    role = (
        new_role
        or old_role
        or next((t.get("displayName") for t in targets if t.get("type") == "Role" and t.get("displayName")), None)
    )
    changed = [t for t in targets if t.get("type") != "Role"]
    labels = [t.get("userPrincipalName") or t.get("displayName") for t in changed]
    ids = [_text(t.get("id")) for t in changed]  # for each of the labels
    detail, credential_added, ca_disabled, defaults_off = "", False, False, None
    broad, app_ids = [], []  # powerful permissions given for the whole tenant, and to which app
    keys_added: dict[str, str] = {}  # the secrets and certificates added to an app: ID -> "secret" or "certificate"

    if kind.startswith("role_"):
        detail = role or ""
    elif kind == "app_role":
        grantee = (props.get("ServicePrincipal.DisplayName") or (None, None))[1]
        permission = (props.get("AppRole.Value") or (None, None))[1]
        resource = targets[0].get("displayName") if targets else None
        given = _new(props, "ServicePrincipal.ObjectID")
        # Never the first target's ID: that's what the permission opens (Microsoft Graph), not the app.
        labels, ids = [grantee] if grantee else [UNNAMED_APP] if given else labels[:1], [given]
        ids = ids[: len(labels)]
        detail = " on ".join(p for p in (permission, resource) if p)
        broad = [permission] if isinstance(permission, str) and permission in BROAD else []
        app_ids = _guids(props.get("ServicePrincipal.AppId"))
    elif kind == "consent" and _norm(event.get("activityDisplayName")) == GRANT:
        # Its first target is what the permissions open (Microsoft Graph), not the app that was given them.
        name, given = (_new(props, f"ServicePrincipal.{part}") for part in ("DisplayName", "ObjectID"))
        app = next((t for t in targets[1:] if given and t.get("id") == given), {})
        labels, ids = [name or _text(app.get("displayName")) or UNNAMED_APP], [given]
        everyone = _new(props, "DelegatedPermissionGrant.ConsentType") == "AllPrincipals"
        scopes = _powerful_first(scopes_in(_new(props, "DelegatedPermissionGrant.Scope")))
        detail, broad = _approved("Admin consent for everyone" if everyone else "For one person", scopes, everyone)
        app_ids = _guids(props.get("ServicePrincipal.AppId"))
    elif kind == "consent":
        detail, broad = _approved(*_consent(props))
        app_ids = _consented_app(event, props)
    elif kind == "app_credential":
        detail, credential_added = _credential_detail(event, props)
        keys_added = _keys_added(props)
        app_ids = _consented_app(event, props)
    elif kind == "ca" and "ConditionalAccessPolicy" in props:
        old, new = (v if isinstance(v, dict) else {} for v in props["ConditionalAccessPolicy"])
        before, after = old.get("state"), new.get("state")
        if before and after and before != after:
            detail = f"{CA_STATES.get(before, before)} → {CA_STATES.get(after, after)}"
            ca_disabled = before == "enabled"
        elif after or before:
            detail = CA_STATES.get(after or before, after or before)
        if not any(labels):
            labels, ids = [new.get("displayName") or old.get("displayName")], ids[:1] or [None]
    elif kind == "auth_policy" and _norm(event.get("activityDisplayName")) == SECURITY_DEFAULTS:
        detail, defaults_off = _defaults_detail(props)

    ids = [i for t, i in zip(labels, ids, strict=True) if t]
    labels = [str(t) for t in labels if t]
    return {
        "time": event.get("activityDateTime"),
        "activity": re.sub(r"\s+", " ", event.get("activityDisplayName") or "").strip(),
        "category": event.get("category"),
        "kind": kind,
        "area": AREAS.get(kind, ""),
        "result": event.get("result") or "",
        "reason": (event.get("resultReason") or "")[:200],
        "actor": actor,
        "actor_type": actor_type,
        "actor_id": _actor_id(event, actor_type),
        "ip": ip,
        "targets": labels[:MAX_TARGETS],
        "target_ids": ids[:MAX_TARGETS],  # Microsoft's id for each of ``targets``, None where it gave none
        "more_targets": max(len(labels) - MAX_TARGETS, 0),
        "detail": str(detail)[:300],
        "credential_added": credential_added,
        "ca_disabled": ca_disabled,
        "defaults_off": defaults_off,
        "broad": broad,
        "app_ids": app_ids,
        "keys_added": keys_added,
        "to_app": kind == "role_grant" and any(t.get("type") == "ServicePrincipal" for t in changed),
    }


def switched(event: dict) -> tuple[str | None, str, str | None, bool, bool] | None:
    """For an audit event that turned a Conditional Access policy or security defaults on or off: (the policy's ID, or
    None for security defaults; its name; its new state, None when it was deleted; whether it's on now; whether the
    event says it was the other way before, which a deleted policy's may not). None for any other event, and for a
    change that left it as it was."""
    props, name = _props(event), _norm(event.get("activityDisplayName"))
    if name == SECURITY_DEFAULTS:
        before, after = next(
            ((_flag(o), _flag(n)) for p, (o, n) in props.items() if "enabled" in p.lower()), (None, None)
        )
        if after is None or before == after:
            return None
        return None, "", "enabled" if after else "disabled", after, before is not None
    if not name.endswith("conditional access policy"):
        return None
    target = next((t for t in event.get("targetResources") or [] if isinstance(t, dict)), {})
    old, new = (v if isinstance(v, dict) else {} for v in props.get("ConditionalAccessPolicy") or (None, None))
    label = target.get("displayName") or new.get("displayName") or old.get("displayName") or ""
    was, now = old.get("state"), new.get("state")
    if name.startswith("delete"):
        return (target.get("id") or label, label, None, False, was == "enabled") if was in ("enabled", None) else None
    if not was or not now or (was == "enabled") == (now == "enabled"):
        return None
    return target.get("id") or label, label, now, now == "enabled", True


def _guids(prop: tuple | str | None) -> list[str]:
    """The app ids in a changed property's new value."""
    return sorted({g.lower() for g in re.findall(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", str(prop))})


def mark_own(events: list[dict], own_app_ids: set[str]) -> None:
    """Mark the approvals of Office Sentry's own apps, which are no cause for a second look as long as they're for
    what Office Sentry asks for. Some name an app only by its ID in the client's directory, which the others give."""
    ours = set()
    for e in events:
        if e.get("kind") != "app_credential" and own_app_ids.intersection(e.get("app_ids") or ()):
            ours.update(i for i in e.get("target_ids") or () if i)
    for e in events:
        app_ids = e.get("app_ids")
        own = own_app_ids.intersection(app_ids) if app_ids else ours.intersection(e.get("target_ids") or ())
        e["own_app"] = bool(own) and ASKED.issuperset(e.get("broad") or ())


def _flag(value) -> bool | None:
    """An on/off value as Microsoft writes it in an audit event (true, "True", [false], {"isEnabled": true})."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return {"true": True, "false": False}.get(value.strip().strip('"').lower())
    if isinstance(value, list) and len(value) == 1:
        return _flag(value[0])
    if isinstance(value, dict):
        return next((_flag(v) for k, v in value.items() if str(k).lower() == "isenabled"), None)
    return None


def _defaults_detail(props: dict) -> tuple[str, bool | None]:
    """(what changed, whether security defaults were turned off) for an "Update security defaults" event:
    True when they went off, False when they went or stayed on, None when the event doesn't say."""
    before, after = next(
        ((_flag(old), _flag(new)) for name, (old, new) in props.items() if "enabled" in name.lower()), (None, None)
    )
    words = {True: "On", False: "Off"}
    if before is not None and after is not None and before != after:
        detail = f"{words[before]} → {words[after]}"
    else:
        detail = words.get(after, "")
    return detail, (None if after is None else (after is False and before is not False))


SCOPES_SHOWN = 6  # as many as fit in the detail kept, so a name is never cut short


GRANT = "add delegated permission grant"  # the activity, as _norm writes it
UNNAMED_APP = "Unnamed app"  # the log gives only its ID
ASKED = frozenset(name for _, name, _ in PERMISSIONS.values())  # what Office Sentry's own app asks for


def _new(props: dict, name: str) -> str | None:
    return _text((props.get(name) or (None, None))[1])


def _powerful_first(scopes: Iterable[str]) -> list[str]:
    return sorted(set(scopes), key=lambda s: (s not in BROAD, s))


def _consent(props: dict) -> tuple[str, list[str], bool]:
    """(whose approval it was, what was approved, whether that's for everyone)."""
    perms = str((props.get("ConsentAction.Permissions") or (None, ""))[1] or "")
    # "[before] => [after]". An app can have "=>" in the name of a permission of its own, so only the first one counts.
    after = perms.partition("=>")[2] or perms
    scopes = scopes_in(" ".join(re.findall(r"Scope: ([^,\]]+)", after)))
    everyone = str((props.get("ConsentContext.OnBehalfOfAll") or (None, ""))[1]).lower() == "true"
    admin = str((props.get("ConsentContext.IsAdminConsent") or (None, ""))[1]).lower() == "true"
    who = "Admin consent for everyone" if admin and everyone else ("Admin consent" if admin else "User consent")
    return who, _powerful_first(scopes), everyone


def _approved(who: str, scopes: list[str], everyone: bool) -> tuple[str, list[str]]:
    """(what was approved, the powerful permissions approved for everyone)."""
    more = len(scopes) - SCOPES_SHOWN
    listed = " ".join(scopes[:SCOPES_SHOWN]) + (f" and {more} more" if more > 0 else "")
    return f"{who}: {listed}" if scopes else who, [s for s in scopes if s in BROAD] if everyone else []


def _consented_app(event: dict, props: dict) -> list[str]:
    """The app ID of the app that was approved: the one Microsoft states, else the app's only name that is one."""
    more = event.get("additionalDetails")
    said = (
        [d.get("value") for d in more if isinstance(d, dict) and d.get("key") == "AppId"]
        if isinstance(more, list)
        else []
    )
    for names in (said, (_new(props, "TargetId.ServicePrincipalNames") or "").split(";")):
        if found := {n.lower() for n in names if isinstance(n, str) and _guids(n) == [n.lower()]}:
            return sorted(found) if len(found) == 1 else []  # two different ones don't say which app it is
    return []


def _keys_added(props: dict) -> dict[str, str]:
    """The ID and type of each credential an event says was added; none when it doesn't say."""
    if "KeyDescription" not in props:
        return {}
    old, new = (_keys(v) for v in props["KeyDescription"])
    return {k: KEY_TYPES.get(t, t) for k, t in new.items() if k not in old}


def _credential_detail(event: dict, props: dict) -> tuple[str, bool]:
    """(what changed, whether a credential was added)."""
    if "KeyDescription" in props:
        old, new = (_keys(v) for v in props["KeyDescription"])
        added = list(_keys_added(props).values())
        removed = [KEY_TYPES.get(t, t) for k, t in old.items() if k not in new]
        if added or removed:
            parts = ([f"Added {', '.join(added)}"] if added else []) + (
                [f"Removed {', '.join(removed)}"] if removed else []
            )
            return "; ".join(parts), bool(added)
    name = _norm(event.get("activityDisplayName"))
    if name.startswith("remove "):
        return "Credential removed", False
    # Can't tell what changed: treat it as an addition, so it is reviewed rather than missed.
    return ("Credential added" if name.startswith("add ") else "Credentials changed"), True


# The kinds ``review`` looks at.
REVIEWED = frozenset(("federation", "app_credential", "role_grant", "ca", "consent", "app_role", "auth_policy"))


def review(event: dict) -> tuple[str, str] | None:
    """(severity, why) for a successful change worth a second look, else None."""
    if event.get("result") != "success":
        return None
    kind = event.get("kind")
    if kind == "federation":
        return "high", "Changes how users of a domain sign in; a rogue federation lets someone sign in as anyone"
    if kind == "app_credential" and event.get("credential_added"):
        return "medium", "New secret or certificate: whoever holds it can sign in as the app"
    if kind == "role_grant":
        return "medium", "Admin role granted"
    if kind == "ca" and _norm(event.get("activity")).startswith("delete conditional access"):
        return "medium", "Conditional Access policy deleted"
    if kind == "ca" and event.get("ca_disabled"):
        return "medium", "Conditional Access policy no longer enforced"
    if kind in ("consent", "app_role") and event.get("broad") and not event.get("own_app"):
        if TAKEOVER.intersection(event["broad"]):
            return "high", "The app was given permission to change accounts, roles or other apps"
        return "medium", "The app was given access to mail, files or other data across the organisation"
    if kind == "auth_policy" and event.get("defaults_off"):
        return "medium", "Security defaults turned off"
    return None


def covered_days(window: dict | None) -> int:
    """Days of audit log the tenant keeps, as far as we know (7 without Entra ID P1, else 30)."""
    window = window or {}
    if window.get("retention_days") == FREE_RETENTION_DAYS:
        return FREE_RETENTION_DAYS
    return window.get("requested_days") or WINDOW_DAYS


def window_text(window: dict | None) -> str:
    """How far back the stored events go, in words ("the last 30 days")."""
    window = window or {}
    retention, oldest = window.get("retention_days"), parse_ts(window.get("oldest"))
    if retention == FREE_RETENTION_DAYS:
        text = (
            f"the last {FREE_RETENTION_DAYS} days (the tenant's audit log keeps only "
            f"{FREE_RETENTION_DAYS} days without Entra ID P1)"
        )
    elif retention or not oldest:
        text = f"the last {window.get('requested_days') or WINDOW_DAYS} days"
    else:
        text = f"the period since {oldest:%d %b %Y}"
    if window.get("capped"):
        text += (
            ". Part of the audit log hasn't been read yet (the next collection carries on from there), "
            "so some changes may be missing"
        )
    return text


HISTORY_DAYS = 365  # how far back the Admin activity report and account pages read the activity history


def from_history(conn, tenant_id: int, start, end, kinds=None, people=None) -> tuple[list[dict], object] | None:
    """The changes worth knowing about between ``start`` and ``end`` from the activity history, newest first,
    and the history's coverage; None when the tenant's audit log has never been read into it. With ``kinds``, only
    those: a large client has tens of thousands of changes a year, and only the ones asked for are unpacked. With
    ``people`` (sign-in names or addresses), only changes that name one of them (``events.audits_between``)."""
    from . import events
    from .snapshot import own_app_ids

    cov = events.so_far(conn, tenant_id, "audits")
    if cov.detailed_from is None:
        return None

    def keep(category, activity) -> bool:
        kind = kind_of({"category": category, "activityDisplayName": activity})
        return kind is not None and (kinds is None or kind in kinds)

    found = [normalise(e) for e in events.audits_between(conn, tenant_id, start, end, keep=keep, people=people)]
    _name_apps(conn, tenant_id, found)
    mark_own(found, own_app_ids(conn))
    return found, cov


def _name_apps(conn, tenant_id: int, found: list[dict]) -> None:
    """Name the apps the log gives only an ID for, from the other changes to them and the client's apps as last
    read."""
    from . import store

    unnamed = [e for e in found if e["targets"] == [UNNAMED_APP] and e["target_ids"][0]]
    if not unnamed:
        return
    names = {
        i: n
        for e in found
        if e["kind"] in ("consent", "app_role")
        for i, n in zip(e["target_ids"], e["targets"], strict=True)
        if n != UNNAMED_APP
    }
    if run := store.latest_run(conn, tenant_id, "app_consents"):
        apps = store.run_objects(conn, run["id"], "service_principal")
        names |= {a["_id"]: a["displayName"] for a in apps if _text(a.get("displayName"))}
    for e in unnamed:
        e["targets"] = [names.get(e["target_ids"][0], UNNAMED_APP)]


def count_history(conn, tenant_id: int, start, end) -> tuple[int, set[str]]:
    """How many changes ``from_history`` would give, and who made them, without unpacking any."""
    from . import events

    made, people = 0, set()
    for category, activity, by, n in events.audits_counted(conn, tenant_id, start, end):
        if kind_of({"category": category, "activityDisplayName": activity}):
            made += n
            people.add(by or "Unknown")
    return made, people


def with_snapshot(history: tuple[list[dict], object], snapshot: list[dict] | None) -> list[dict]:
    """``from_history``'s changes, then the snapshot's from before the history starts (newest first): a past
    day from before Office Sentry kept the tenant's audit log has them only in that day's snapshot."""
    found, cov = history
    older = [e for e in snapshot or [] if (at := parse_ts(e.get("time"))) and at.timestamp() < cov.detailed_from]
    return found + sorted(older, key=lambda e: e["time"], reverse=True)
