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
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property, lru_cache

from .admin_routes import GLOBAL_ADMIN, PRIVILEGED, matters
from .app_access import BROAD, TAKEOVER, scopes_in
from .devices import parse_ts
from .entra import PERMISSIONS
from .severity import SEVERITY_RANK
from .text import plural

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


# What people do for themselves that a setting can keep to admins: not a change worth a line of its own in the report,
# so only who did it, how often and when is kept, for the checks on those settings (``happened.py``).
REGISTERED_APP, MADE_GROUP, INVITED_GUEST = "app", "group", "guest"
SELF_SERVICE = {
    ("applicationmanagement", "add application"): REGISTERED_APP,
    ("groupmanagement", "add group"): MADE_GROUP,
    ("usermanagement", "invite external user"): INVITED_GUEST,
}
SELF_SERVICE_KEPT = 2000


def self_service(events: Iterable[dict]) -> list[tuple[str, dict]]:
    """Who registered apps, made teams or Microsoft 365 groups and invited guests: a row for each person and thing."""
    rows: dict[str, dict] = {}
    for e in events:
        what = SELF_SERVICE.get(((e.get("category") or "").lower(), _norm(e.get("activityDisplayName"))))
        when = e.get("activityDateTime")
        if what is None or e.get("result") != "success" or not isinstance(when, str):
            continue
        actor, actor_type, _ = _actor(e)
        actor_id = _actor_id(e, actor_type)
        if actor_type != "user" or not actor_id or (what == MADE_GROUP and not _is_unified(e)):
            continue
        row = rows.setdefault(
            f"{what}|{actor_id}", {"what": what, "user": actor, "userId": actor_id, "times": 0, "last": "", "made": []}
        )
        row["times"] += 1
        row["last"] = max(row["last"], when)
        target = next((t for t in e.get("targetResources") or [] if isinstance(t, dict)), {})
        name = _text(target.get("displayName")) or _text(target.get("userPrincipalName"))
        if name and name not in row["made"] and len(row["made"]) < MAX_TARGETS:
            row["made"].append(name)
    latest = sorted(rows.items(), key=lambda kv: kv[1]["last"], reverse=True)
    return latest[:SELF_SERVICE_KEPT]


def _is_unified(event: dict) -> bool:
    """Whether a group that was made is a team or Microsoft 365 group: those are what the setting is about."""
    targets = [t for t in event.get("targetResources") or [] if isinstance(t, dict)]
    return any(str(t.get("groupType") or "").lower() == "unifiedgroups" for t in targets) or any(
        name.lower().startswith("grouptype") and "unified" in str(new).lower()
        for name, (_, new) in _props(event).items()
    )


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
    permissions, consent = [], ""  # every permission approved, and whose approval it was
    personal, person = [], None  # powerful permissions given for one person, and who: (their id, their name)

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
        permissions = [detail] if permission else []
        broad = [permission] if isinstance(permission, str) and permission in BROAD else []
        app_ids = _guids(props.get("ServicePrincipal.AppId"))
    elif kind == "consent" and _norm(event.get("activityDisplayName")) == GRANT:
        # Its first target is what the permissions open (Microsoft Graph), not the app that was given them.
        name, given = (_new(props, f"ServicePrincipal.{part}") for part in ("DisplayName", "ObjectID"))
        app = next((t for t in targets[1:] if given and t.get("id") == given), {})
        labels, ids = [name or _text(app.get("displayName")) or UNNAMED_APP], [given]
        everyone = _new(props, "DelegatedPermissionGrant.ConsentType") == "AllPrincipals"
        permissions = _powerful_first(scopes_in(_new(props, "DelegatedPermissionGrant.Scope")))
        consent = "Admin consent for everyone"
        if not everyone:
            person = _named_person(event, props)
            consent = f"For {person[1] or ONE_PERSON}"
        detail, broad, personal = _approved(consent, permissions, everyone)
        app_ids = _guids(props.get("ServicePrincipal.AppId"))
    elif kind == "consent":
        consent, permissions, everyone = _consent(props)
        if not everyone:
            person = _consenting_person(event, props)
            consent = f"{consent} for {person[1] or ONE_PERSON}"
        detail, broad, personal = _approved(consent, permissions, everyone)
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
        "personal": personal,
        "for_one": person is not None,
        "for_id": person[0] if person else "",
        "app_ids": app_ids,
        "keys_added": keys_added,
        "to_app": kind == "role_grant" and any(t.get("type") == "ServicePrincipal" for t in changed),
        "permissions": permissions[:MAX_PERMISSIONS],
        "consent": consent,
        "changed_app": next(iter(_consented_app(event, {})), "") if kind == "app_credential" else "",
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
        e["own_app"] = bool(own) and ASKED.issuperset([*(e.get("broad") or ()), *(e.get("personal") or ())])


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


MAX_PERMISSIONS = 100  # kept of one approval, the powerful ones first
GRANT = "add delegated permission grant"  # the activity, as _norm writes it
ONE_PERSON = "one person"  # when the log doesn't say who
# Signing in and reading your own profile: what nearly every app asks for.
SIGNING_IN = frozenset(("openid", "profile", "email", "offline_access", "user.read"))
UNNAMED_APP = "Unnamed app"  # the log gives only its ID
ASKED = frozenset(name for _, name, _ in PERMISSIONS.values())  # what Office Sentry's own app asks for


def _new(props: dict, name: str) -> str | None:
    return _text((props.get(name) or (None, None))[1])


def _powerful_first(scopes: Iterable[str]) -> list[str]:
    def key(scope: str) -> tuple[bool, bool, str]:
        name = scope.partition(" on ")[0]
        return name not in TAKEOVER, name not in BROAD, scope

    return sorted(set(scopes), key=key)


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


def _consenting_person(event: dict, props: dict) -> tuple[str, str]:
    """(id, name) of the one person an approval on the consent page covers, "" for what the log doesn't say: the one
    its permissions name, else whoever gave it."""
    perms = str((props.get("ConsentAction.Permissions") or (None, ""))[1] or "")
    named = set(_guids(" ".join(re.findall(r"PrincipalId: ([^,\]]+)", perms.partition("=>")[2] or perms))))
    by = (event.get("initiatedBy") or {}).get("user") or {}
    giver = (_text(by.get("id")) or "").lower()
    if len(named) > 1:
        return "", ""
    if named and named != {giver}:
        return named.pop(), ""
    return giver, _text(by.get("userPrincipalName")) or _text(by.get("displayName")) or ""


def _named_person(event: dict, props: dict) -> tuple[str, str]:
    """The same for a permission given without the consent page, which only what the event says can tell: whoever gave
    it may have given it for somebody else."""
    target = next((t for t in event.get("targetResources") or [] if t and t.get("type") == "User"), {})
    given = _new(props, "User.ObjectID")
    if given and target.get("id") not in (None, given):
        target = {}
    name = _new(props, "User.UPN") or _text(target.get("userPrincipalName")) or _text(target.get("displayName"))
    return (given or _text(target.get("id")) or "").lower(), name or ""


def _approved(who: str, scopes: list[str], everyone: bool) -> tuple[str, list[str], list[str]]:
    """(what was approved, the powerful permissions approved for everyone, those approved for one person)."""
    more = len(scopes) - SCOPES_SHOWN
    listed = " ".join(scopes[:SCOPES_SHOWN]) + (f" and {more} more" if more > 0 else "")
    powerful = [s for s in scopes if s in BROAD]
    return f"{who}: {listed}" if scopes else who, powerful if everyone else [], [] if everyone else powerful


def _consented_app(event: dict, props: dict) -> list[str]:
    """The app ID of the app that was approved: the one Microsoft states, else the app's only name that is one."""
    for names in (_stated(event), (_new(props, "TargetId.ServicePrincipalNames") or "").split(";")):
        if found := {n.lower() for n in names if isinstance(n, str) and _guids(n) == [n.lower()]}:
            return sorted(found) if len(found) == 1 else []  # two different ones don't say which app it is
    return []


def _stated(event: dict) -> list:
    """The app ID Microsoft gives for the app an event is about. Its target may be the app's registration, whose own
    ID isn't the one an app signs in by."""
    more = event.get("additionalDetails")
    return (
        [d.get("value") for d in more if isinstance(d, dict) and d.get("key") == "AppId"]
        if isinstance(more, list)
        else []
    )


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
    if kind == "consent" and event.get("for_one") and not event.get("own_app"):
        return _review_one_person(event)
    if kind == "auth_policy" and event.get("defaults_off"):
        return "medium", "Security defaults turned off"
    return None


def _review_one_person(event: dict) -> tuple[str, str] | None:
    """``review`` of an approval that covers one person. The app can do what they can and no more, which is most for an
    administrator (``_know_people``)."""
    personal = event.get("personal") or []
    if event.get("for_admin"):
        if TAKEOVER.intersection(personal):
            return "high", "The app can change accounts, roles or other apps as an administrator"
        permissions = event.get("permissions") or []
        if not permissions or any(p.lower() not in SIGNING_IN for p in permissions):
            return "medium", "The app was given access as an administrator"
    if personal:
        return "medium", "The app was given access to mail, files or other data as one person"
    return None


# -- One row for each action -------------------------------------------------------------------------------------------

TOGETHER = timedelta(minutes=1)
# What Microsoft writes several events for when somebody does one thing: approving an app writes one for each
# permission. Only kinds in ``REVIEWED``, so whoever counts the rest needn't read them (``count_history``).
_ONE_ACTION = {
    "consent": "approval",
    "app_role": "approval",
    "app_credential": "credential",
    "role_grant": "role",
    "federation": "federation",
}
# Which of its events an action is called after, first one first.
_LEAD = {"consent to application": 0, "add app role assignment to service principal": 1, GRANT: 2}


@dataclass
class Action:
    """What one person or app did to one thing within a minute, and the events the log has for it, oldest first."""

    events: list[dict] = field(default_factory=list)

    @cached_property
    def lead(self) -> dict:
        """The event it's called after: the approval itself, or the one most worth a look."""
        flagged = {id(e): SEVERITY_RANK[f[0]] for e in self.events if (f := review(e))}
        return min(
            self.events, key=lambda e: (_LEAD.get(_norm(e.get("activity")), 0), flagged.get(id(e), len(SEVERITY_RANK)))
        )

    @property
    def time(self) -> str | None:
        return self.events[0].get("time")

    @property
    def latest(self) -> str:
        return max(e.get("time") or "" for e in self.events)

    @property
    def activity(self) -> str:
        return self.lead.get("activity") or ""

    @property
    def actor(self) -> str:
        return self.lead.get("actor") or ""

    @property
    def targets(self) -> str:
        return named_targets(self.lead)

    @property
    def ip(self) -> str:
        return next((e["ip"] for e in self.events if e.get("ip")), "")

    @cached_property
    def flagged(self) -> list[dict]:
        """Its events worth a second look."""
        return [e for e in self.events if review(e)]

    @cached_property
    def review(self) -> tuple[str, str] | None:
        """``review`` of the whole: the worst of its events."""
        return min((review(e) for e in self.flagged), key=lambda f: SEVERITY_RANK[f[0]], default=None)

    @cached_property
    def renewal(self) -> str:
        """An app replacing its own certificate and doing nothing else, in words."""
        if all(e.get("own_credential") for e in self.events):
            done = sorted(d for e in self.events for d in (e.get("detail") or "").split("; "))
            if done == ["Added certificate"]:
                return "Renewed its own certificate"
            if done == ["Added certificate", "Removed certificate"]:
                return "Renewed its own certificate, and removed the old one"
        return ""

    @cached_property
    def parts(self) -> list[str]:
        """What it did, a line each, the ones that matter most first: the permissions approved or the roles given."""
        if len(self.events) == 1 or self.renewal:
            return []
        kind = self.lead.get("kind")
        if kind in ("consent", "app_role"):
            said = (p for e in self.events for p in e.get("permissions") or [e.get("detail")] if p)
            return _powerful_first(said)
        found = [e["detail"] for e in self.events if e.get("detail")]
        if kind != "role_grant":
            return found  # two secrets added are two
        return sorted(dict.fromkeys(found), key=lambda r: (r != GLOBAL_ADMIN, r not in PRIVILEGED))

    @cached_property
    def detail(self) -> str:
        """What it did in a few words."""
        parts, kind = self.parts, self.lead.get("kind")
        if self.renewal:
            return self.renewal
        if len(parts) < 2:
            return parts[0] if parts else self.lead.get("detail") or ""
        if kind in ("consent", "app_role"):
            who = next((e["consent"] for e in self.events if e.get("consent")), "")
            strong = [p for p in parts if p.split(" on ")[0] in BROAD]
            text = plural(len(parts), "permission") + (f", including {strong[0].split(' on ')[0]}" if strong else "")
            return f"{who}: {text}" if who else text
        if kind == "role_grant":
            return f"{plural(len(parts), 'role')}, including {parts[0]}"
        return "; ".join(parts)


def named_targets(event: dict) -> str:
    """What an event was done to, in words."""
    names = ", ".join(event.get("targets") or [])
    return names + (f" and {event['more_targets']} more" if event.get("more_targets") else "")


def _same_thing(event: dict) -> tuple | None:
    """What the events of one action share, or None for one that's an action of its own. One whose doer or target the
    log doesn't name could be anybody's or anything's."""
    family = _ONE_ACTION.get(event.get("kind") or "")
    who = event.get("actor_id") or (event.get("actor") if event.get("actor_type") else None)
    ids, names = event.get("target_ids") or [], event.get("targets") or []
    what = tuple(i or n for i, n in zip(ids, names, strict=True)) if len(ids) == len(names) else tuple(names)
    if family is None or not who or not what or event.get("more_targets"):
        return None
    if family == "approval" and not all(ids):  # the name there is may be what the permission opens
        return None
    if event.get("for_one") and not event.get("for_id"):  # two people's could look like one's
        return None
    covers = event.get("for_id") or ""
    return family, who, what, tuple(names) if family != "approval" else (), covers, event.get("result")


def actions(events: Iterable[dict]) -> list[Action]:
    """``normalise``'s events as what was done, newest first: those by the same person or app, to the same thing, with
    the same result, within a minute of the first are one. A success is never put with a failure, nor what came from
    one address with what came from another."""
    out: list[Action] = []
    open_: dict[tuple, tuple[datetime, Action]] = {}
    for e in sorted(events, key=lambda e: e.get("time") or ""):
        key, at = _same_thing(e), parse_ts(e.get("time"))
        began, action = open_.get(key, (None, None)) if key and at else (None, None)
        if action and at - began <= TOGETHER and (not e.get("ip") or action.ip in ("", e["ip"])):
            action.events.append(e)
            continue
        out.append(action := Action([e]))
        if key and at:
            open_[key] = (at, action)
    return sorted(out, key=lambda a: a.time or "", reverse=True)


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

    read = events.audits_between(conn, tenant_id, start, end, keep=keep, people=people)
    found = [normalise(e) | {"_id": e.get("id")} for e in read]
    _know_apps(conn, tenant_id, found)
    _know_people(conn, tenant_id, found)
    mark_own(found, own_app_ids(conn))
    return found, cov


def _know_apps(conn, tenant_id: int, found: list[dict]) -> None:
    """Name the apps the log gives only an ID for, and mark the changes an app made to its own secrets and
    certificates (``own_credential``), from the client's apps as last read. Both go by ID: anyone can give an app the
    name another has."""
    from . import store

    unnamed = [e for e in found if e["targets"] == [UNNAMED_APP] and e["target_ids"][0]]
    by_apps = [e for e in found if e["kind"] == "app_credential" and e["actor_type"] == "app" and e["actor_id"]]
    if not unnamed and not by_apps:
        return
    run = store.latest_run(conn, tenant_id, "app_consents")
    apps = {a["_id"]: a for a in store.run_objects(conn, run["id"], "service_principal")} if run else {}
    names = {
        i: n
        for e in found
        if e["kind"] in ("consent", "app_role")
        for i, n in zip(e["target_ids"], e["targets"], strict=True)
        if n != UNNAMED_APP
    }
    names |= {i: a["displayName"] for i, a in apps.items() if _text(a.get("displayName"))}
    for e in unnamed:
        e["targets"] = [names.get(e["target_ids"][0], UNNAMED_APP)]
    for e in by_apps:
        app_id = _text((apps.get(e["actor_id"]) or {}).get("appId"))
        e["own_credential"] = e["target_ids"] == [e["actor_id"]] or bool(
            app_id and app_id.lower() == e.get("changed_app")
        )


def _know_people(conn, tenant_id: int, found: list[dict]) -> None:
    """For approvals that cover one person, mark the administrators' (``for_admin``) and name whoever the log gives
    only an ID for, from the client's admin roles and accounts as last read. An administrator is anyone who holds a
    role that matters or can activate one, themselves or through a group."""
    from . import store

    ones = [e for e in found if e["for_id"]]
    if not ones:
        return
    run = store.latest_run(conn, tenant_id, "admin_roles")
    roles = store.run_objects(conn, run["id"], "role_assignment") if run else []
    admins = {str(r.get("principalId")).lower() for r in roles if matters(r)}
    names = {str(r.get("principalId")).lower(): r.get("userPrincipalName") or r.get("displayName") for r in roles}
    users = store.latest_run(conn, tenant_id, "users")
    for e in ones:
        e["for_admin"] = e["for_id"] in admins
        if not e["consent"].endswith(f"or {ONE_PERSON}"):
            continue
        if e["for_id"] not in names:
            user = store.find_object(conn, users["id"], "user", e["for_id"]) if users else None
            names[e["for_id"]] = (user or {}).get("userPrincipalName") or (user or {}).get("displayName")
        if name := _text(names[e["for_id"]]):
            named = e["consent"].removesuffix(ONE_PERSON) + name
            e["detail"] = (named + e["detail"].removeprefix(e["consent"]))[:300]
            e["consent"] = named


def count_history(conn, tenant_id: int, start, end) -> tuple[int, set[str]]:
    """How many changes ``from_history`` would give besides those in ``REVIEWED``, and who made them all, without
    unpacking any. Each is an action of its own (``actions``)."""
    from . import events

    made, people = 0, set()
    for category, activity, by, n in events.audits_counted(conn, tenant_id, start, end):
        if kind := kind_of({"category": category, "activityDisplayName": activity}):
            made += n if kind not in REVIEWED else 0
            people.add(by or "Unknown")
    return made, people


def with_snapshot(history: tuple[list[dict], object], snapshot: list[dict] | None) -> list[dict]:
    """``from_history``'s changes, then the snapshot's from before the history starts (newest first): a past
    day from before Office Sentry kept the tenant's audit log has them only in that day's snapshot."""
    found, cov = history
    older = [e for e in snapshot or [] if (at := parse_ts(e.get("time"))) and at.timestamp() < cov.detailed_from]
    return found + sorted(older, key=lambda e: e["time"], reverse=True)
