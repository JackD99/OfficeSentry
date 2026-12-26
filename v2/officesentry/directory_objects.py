"""What the directory audit log says was changed besides people's accounts: groups, apps, guests' invitations,
policies, settings and devices. ``directory_changes.py`` does accounts, and says how the two put things.

A change's subject is what it was done to. Values are only shown where they're known to be harmless
(``shown``): an event can hold anything somebody typed into a setting.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from . import adminactivity
from .adminactivity import _norm as norm
from .devices import parse_ts
from .directory_changes import GUEST, Change, _change, _name, _targets, newest, words
from .values import as_text

# -- Any setting ---------------------------------------------------------------------------------

_NOT_A_SETTING = re.compile(r"^(included updated properties|action client name|spn|targetid\..*|actorid\..*)$", re.I)
_SECRET = re.compile(r"secret|key|token|credential|cert|pass|pin\b|code", re.I)
# In a name like one of those, what says a number is a length or a limit and not the secret itself.
_MEASURE = re.compile(
    r"days|hours|minutes|seconds|period|length|lifetime|validity|threshold|history|attempts|count", re.I
)
LONGEST = 60  # letters of a value: more isn't one


def _said(name: str) -> str:
    """ "PasswordValidityPeriodDays" as "Password validity period days"."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[._]+", " ", name).strip()
    return text[:1].upper() + text[1:].lower()


def shown(name: str, value) -> str:
    """A setting's value, when it's a number, on or off, or a few plain words that can't be a secret. "" otherwise."""
    text = words(value)
    if all(isinstance(v, bool) for v in (value if isinstance(value, list) else [value])):
        return text
    if _SECRET.search(name) and not (_MEASURE.search(name) and re.fullmatch(r"[\d, ]{1,30}", text)):
        return ""
    return "" if len(text) > LONGEST or text[:1] in "{[<" else text


def _settings(event: dict) -> tuple[list[str], list[str], list[str]]:
    """Which settings an event changed, and what each was and is, where that can be shown."""
    names, before, after = [], [], []
    for name, (old, new) in adminactivity._props(event).items():
        if _NOT_A_SETTING.match(name) or old == new:
            continue
        said = _said(name)
        names.append(said)
        was, now = shown(name, old), shown(name, new)
        if was:
            before.append(f"{said}: {was}")
        if now:
            after.append(f"{said}: {now}")
    return names, before, after


def _first(event: dict, *types: str) -> dict:
    found = _targets(event, *types) or ([] if types else _targets(event))
    return found[0] if found else {}


def _prop(event: dict, name: str, new: bool = True):
    old_value, new_value = adminactivity._props(event).get(name) or (None, None)
    return new_value if new else old_value


# -- Settings ------------------------------------------------------------------------------------

METHODS_POLICY, STRENGTHS, CERTIFICATES = "Sign-in methods allowed", "MFA strengths", "Certificate sign-in"
SETTINGS = {
    METHODS_POLICY: (
        "authentication methods policy update",
        "authentication methods policy reset",
        "update authentication methods policy",
        "mfa service policy update",
    ),
    STRENGTHS: tuple(
        f"authentication strength {what} {done}"
        for what in ("policy", "combination configuration")
        for done in ("create", "update", "delete")
    ),
    CERTIFICATES: (
        *(f"{done} certificatebasedauthconfiguration" for done in ("add", "update", "delete")),
        *(
            f"{done} {what}"
            for what in ("certificateauthorityentity", "publickeyinfrastructure")
            for done in ("create", "update", "delete", "hard delete", "restore")
        ),
    ),
    "Risk policies": (
        "update sign-in risk policy",
        "update user risk and mfa registration policy",
        "update identityprotectionpolicy",
    ),
    "Terms of use": tuple(f"{done} terms of use" for done in ("create", "edit", "publish", "delete")),
    "Terms accepted": ("accept terms of use",),
    "Terms declined": ("decline terms of use",),
    "How fast access is cut off": (
        "update continuous access evaluation",
        *(f"{done} authenticationcontextclassreference" for done in ("add", "update", "delete")),
    ),
    "Web and private access": tuple(
        f"{done} {what}"
        for what in (
            "filtering policy",
            "filtering policy profile",
            "forwarding policy",
            "forwarding profile",
            "forwarding options policy",
            "remote network",
            "private access policy",
            "security provider policy",
        )
        for done in ("create", "update", "delete")
    ),
    "Password rules": (
        "set password policy",
        "enable password writeback for directory",
        "disable password writeback for directory",
    ),
    "Security defaults": ("update security defaults",),
    "What people may do": ("update authorization policy",),
    "Sign-in page": tuple(
        f"{done} branding theme{what}"
        for what in ("", " localization")
        for done in ("create", "update", "delete", "hard delete")
    ),
    "Group rules": tuple(
        f"{done} {what}"
        for what in ("group settings", "lifecycle management policy")
        for done in ("create", "update", "delete")
    ),
    "App approval rules": tuple(f"{done} permission grant policy" for done in ("add", "update", "delete")),
    "Company details": ("set company information", "update company", "set company allowed data location"),
    "Directory settings": (
        "create company settings",
        "update company settings",
        "delete company settings",
        "set directory feature on tenant",
    ),
    "Trust with other organisations": (
        "add a partner to cross-tenant access setting",
        "add a domain-based partner to cross-tenant access setting",
        "update a partner cross-tenant access setting",
        "update a domain-based partner to cross-tenant access setting",
        "delete partner specific cross-tenant access setting",
        "delete a domain-based partner to cross-tenant access setting",
        "update the company default cross-tenant access setting",
        "reset the cross-tenant access default setting",
    ),
    "Accounts shared with other organisations": (
        *(f"{done} a partner cross-tenant identity sync setting" for done in ("create", "update", "delete")),
        *(f"{done} multitenantorg tenant" for done in ("add", "update", "delete")),
        "create a multitenantorg",
        "update a multitenantorg",
        "tenant joining multitenantorg tenant",
    ),
    "Directory sync": ("set dirsyncenabled flag", "set dirsync feature", "set accidental deletion threshold"),
    "Sign-in through the local server": (
        "enable desktop sso",
        "disable desktop sso",
        "enable desktop sso for a specific domain",
        "disable desktop sso for a specific domain",
        "enable passthrough authentication",
        "disable passthrough authentication",
        *(
            f"{done} rollout policy {of} feature"
            for done, of in (("create", "for"), ("update", "of"), ("delete", "of"))
        ),
        "add a group to feature rollout",
        "remove a group from feature rollout",
        "add user to feature rollout",
        "remove user from feature rollout",
    ),
    "Device joining rules": ("set device registration policies",),
    "Microsoft's advice dismissed": (
        "dismiss recommendation",
        "postpone recommendation",
        "mark recommendation as complete",
    ),
    "Domain added": ("add unverified domain", "add verified domain", "verify domain", "verify email verified domain"),
    "Domain removed": (
        "remove unverified domain",
        "remove verified domain",
        "hard delete domain",
        "soft delete domain",
    ),
    "How a domain signs in": ("set domain authentication", "set federation settings on domain"),
    "Partners": ("add partner to company", "remove partner from company", "set partnership"),
    "PIM settings": ("update role setting in pim", "pim policy removed", "update pim alert setting"),
    "Custom roles": ("add role definition", "update role definition", "delete role definition"),
    "PIM warnings": tuple(f"{done} pim alert" for done in ("triggered", "resolve", "disable", "enable", "deactivate")),
    "Admin of all Azure": ("user has elevated their access to user access administrator for their azure resources",),
    "Administrative units": (
        *(f"{done} administrative unit" for done in ("add", "update", "delete", "hard delete", "restore")),
        *(
            f"{done} {what}administrative unit"
            for what in ("", "restricted management ")
            for done in ("add member to", "remove member from")
        ),
    ),
}
_SETTING = {name: change for change, names in SETTINGS.items() for name in names}


def settings(events: Iterable[dict]) -> list[Change]:
    """Settings changed for everybody. An update that says nothing changed is left out: Microsoft writes many."""
    out = []
    for event in events:
        change = _SETTING.get(norm(event.get("activityDisplayName")))
        if change is None or (c := _change(event, _first(event), change, {})) is None:
            continue
        names, before, after = _settings(event)
        if change == "Company details" and not names and not c.failed:
            continue
        c.what, c.before, c.after = _done(event), "\n".join(before), "\n".join(after)
        c.notes = names
        if c.subject == "Not named":
            c.subject = ""
        out.append(c)
    return newest(out)


def _done(event: dict) -> str:
    """Microsoft's name for what was done, with a capital only where it starts."""
    said = re.sub(r"\s+", " ", as_text(event.get("activityDisplayName"))).strip()
    return said[:1].upper() + said[1:]


# -- Conditional Access --------------------------------------------------------------------------

ON, OFF, REPORT_ONLY, LEFT_OUT = "Switched on", "Switched off", "Set to report-only", "More left out"
STILL_OFF = "Still off"
_STATES = {"enabled": ON, "disabled": OFF, "enabledForReportingButNotEnforced": REPORT_ONLY}
_CA = {
    "add conditional access policy": "Policy added",
    "update conditional access policy": "Policy edited",
    "delete conditional access policy": "Policy deleted",
    "add named location": "Place added",
    "update named location": "Place changed",
    "delete named location": "Place deleted",
}
CONDITIONAL_ACCESS = tuple(_CA)


def conditional_access(events: Iterable[dict]) -> list[tuple[Change, list[str], dict, dict]]:
    """Each change to a policy or a named location: it, everything it was in a few words, and the policy before and
    after."""
    out = []
    for event in events:
        done = _CA.get(norm(event.get("activityDisplayName")))
        c = _change(event, _first(event), done, {}) if done else None
        if c is None:
            continue
        old, new = (
            v if isinstance(v, dict) else {}
            for v in adminactivity._props(event).get("ConditionalAccessPolicy") or ({}, {})
        )
        if c.subject == "Not named":
            c.subject = as_text(new.get("displayName")) or as_text(old.get("displayName")) or c.subject
        kinds = [done]
        if done == "Policy edited" and old and new:
            if new.get("state") != old.get("state") and new.get("state") in _STATES:
                kinds.append(_STATES[new["state"]])
            if _exceptions(new) - _exceptions(old):
                kinds.append(LEFT_OUT)
        out.append((c, kinds, old, new))
    return sorted(out, key=lambda r: r[0].at, reverse=True)


def _exceptions(policy: dict) -> set[tuple[str, str]]:
    """Everybody and everything a policy leaves out."""
    found = set()
    conditions = policy.get("conditions")
    for part in ("users", "applications", "locations", "platforms"):
        said = conditions.get(part) if isinstance(conditions, dict) else None
        for name, value in said.items() if isinstance(said, dict) else ():
            if name.startswith("exclude") and value:
                found |= {(name, str(v)) for v in (value if isinstance(value, list) else [value])}
    return found


# -- Apps ----------------------------------------------------------------------------------------

FOR_ALL, FOR_ONE, ITS_OWN = "Approved for everyone", "Approved for one person", "Given access of its own"
POWERFUL = "Powerful permission"
SECRET_ADDED, SECRET_REMOVED = "Secret or certificate added", "Secret or certificate removed"  # noqa: S105 (words)
APPS = {
    "remove delegated permission grant": "Permission removed",
    "remove app role assignment from service principal": "Permission removed",
    "add owner to application": "Owner added",
    "add owner to service principal": "Owner added",
    "remove owner from application": "Owner removed",
    "remove owner from service principal": "Owner removed",
    "add application": "Registered here",
    "delete application": "Registration deleted",
    "hard delete application": "Registration deleted for good",
    "restore application": "Registration restored",
    "add service principal": "First used here",
    "remove service principal": "Removed from here",
    "hard delete service principal": "Removed from here for good",
    "restore service principal": "Put back here",
    "update application": "",
    "update service principal": "",
}
APP_PEOPLE = {
    "add app role assignment grant to user": "Given",
    "add app role assignment to group": "Given",
    "remove app role assignment from user": "Taken away",
    "remove app role assignment from group": "Taken away",
}
APPROVALS = ("consent", "app_role", "app_credential")  # the kinds ``adminactivity`` reads, an action at a time


def approvals(actions: Iterable[adminactivity.Action]) -> list[tuple[Change, list[str], list[str]]]:
    """Apps approved, given access and given secrets, as Admin activity has them: each with what happened, and the
    permissions or what was added and removed."""
    out = []
    for a in actions:
        e = a.lead
        kind, at = e.get("kind"), parse_ts(a.time)
        if at is None or kind not in APPROVALS:
            continue
        said = a.parts or [a.detail]
        if kind == "app_role":
            kinds = [ITS_OWN]
        elif kind == "consent":
            kinds = [FOR_ONE if e.get("for_one") else FOR_ALL]
        else:
            text = " ".join(x.get("detail") or "" for x in a.events)
            kinds = [k for k, word in ((SECRET_ADDED, "dded"), (SECRET_REMOVED, "emoved")) if word in text]
        failed = "" if e.get("result") == "success" else e.get("reason") or "Microsoft doesn't say why"
        by_type = {"user": "Person", "app": "App"}.get(e.get("actor_type"), "Not known")
        ids = e.get("target_ids") or [""]
        c = Change(
            at, "", a.targets, ids[0] or "", "App", a.actor, e.get("actor_id") or "", by_type, a.ip,
            norm(a.activity), failed=failed,
        )  # fmt: skip
        if any(x.get("broad") or x.get("personal") for x in a.events):
            c.notes.append(POWERFUL)
        kinds = kinds or [SECRET_ADDED]
        c.change = kinds[0]
        out.append((c, kinds, said))
    return out


def _as(c: Change, change: str, **more) -> Change:
    fields = {k: v for k, v in vars(c).items() if k != "notes"} | {"change": change, "notes": list(c.notes)}
    return Change(**(fields | more))


def _addresses(value) -> set[str]:
    return {as_text(a.get("Address")) for a in (value if isinstance(value, list) else []) if isinstance(a, dict)} - {""}


def apps(events: Iterable[dict]) -> list[Change]:
    """Apps registered, added, removed, switched off, opened to outsiders, and their owners and addresses."""
    out = []
    for event in events:
        name = norm(event.get("activityDisplayName"))
        if name not in APPS:
            continue
        change, app = APPS[name], _first(event, "application", "serviceprincipal")
        what = ""
        if change.startswith("Owner"):
            # The owner is named first, and the app in the details.
            owner = _first(event, "user") or app
            holder = next((t for t in _targets(event, "application", "serviceprincipal") if t is not owner), {})
            said = as_text(
                words(_prop(event, f"{'Application' if 'application' in name else 'ServicePrincipal'}.DisplayName"))
            )
            app, what = holder or {"type": "Application", "displayName": said}, _name(owner)
        elif change == "Permission removed":
            app = {"type": "ServicePrincipal"} | {
                "id": as_text(
                    words(_prop(event, "ServicePrincipal.ObjectID", False) or _prop(event, "ServicePrincipal.ObjectID"))
                ),
                "displayName": as_text(
                    words(
                        _prop(event, "ServicePrincipal.DisplayName", False)
                        or _prop(event, "ServicePrincipal.DisplayName")
                    )
                ),
            }
            if "delegated" in name:
                was = words(_prop(event, "DelegatedPermissionGrant.Scope", False)).split()
                now = words(_prop(event, "DelegatedPermissionGrant.Scope")).split()
                what = " ".join(sorted(set(was) - set(now)) or was)
            else:
                what = words(_prop(event, "AppRole.Value", False))
        c = _change(event, app, change, {}, what=what[:300])
        if c is None:
            continue
        if change:
            out.append(c)
            continue
        if c.failed:
            out.append(_as(c, "Changed"))
            continue
        props = adminactivity._props(event)
        old, new = props.get("AppAddress") or (None, None)
        if _addresses(old) != _addresses(new):
            before, after = _addresses(old), _addresses(new)
            out.append(
                _as(
                    c,
                    "Reply address changed",
                    before="\n".join(sorted(before - after)),
                    after="\n".join(sorted(after - before)),
                )
            )
        old, new = (words(v) for v in props.get("SignInAudience") or ("", ""))
        if old == "AzureADMyOrg" and new and new != old:
            out.append(_as(c, "Opened to other organisations"))
        old, new = (adminactivity._flag(v) for v in props.get("AccountEnabled") or (None, None))
        if old is not None and new is not None and old != new:
            out.append(_as(c, "App switched on" if new else "App switched off"))
    return newest(out)


def app_people(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """Who was given an app, or had it taken away. ``what`` is the app."""
    out = []
    for event in events:
        change = APP_PEOPLE.get(norm(event.get("activityDisplayName")))
        if change is None:
            continue
        app = _first(event, "serviceprincipal", "application")
        if c := _change(event, _first(event, "user", "group"), change, types, what=_name(app)):
            out.append(c)
    return newest(out)


# -- Groups --------------------------------------------------------------------------------------

GROUPS = {
    "add group": "Created",
    "delete group": "Deleted",
    "hard delete group": "Deleted for good",
    "restore group": "Restored",
    "renew group": "Renewed",
    "add owner to group": "Owner added",
    "remove owner from group": "Owner removed",
    "set group license": "Licences changed",
    "assign label to group": "Label changed",
    "remove label from group": "Label changed",
    "update group": "",
}
GROUP_DETAILS = {
    "DisplayName": "Renamed",
    "Description": "Description changed",
    "Mail": "Address changed",
    "MailNickname": "Address changed",
    "MembershipRule": "Membership rule changed",
}
PUBLIC, PRIVATE = "Made public", "Made private"
# What a group can give besides itself.
ADMIN_ROLE, NO_POLICY, LICENCES = "An admin role", "A way round a policy", "Licences"
MEMBERS = {"add member to group": "Added", "remove member from group": "Removed"}


def _group(event: dict) -> dict:
    """The group an event was about. One that puts somebody in a group names the person first, and the group's name in
    the details."""
    target = _first(event, "group")
    name = _name(target) or words(_prop(event, "Group.DisplayName")) or words(_prop(event, "Group.DisplayName", False))
    found = (
        as_text(target.get("id"))
        or words(_prop(event, "Group.ObjectID"))
        or words(_prop(event, "Group.ObjectID", False))
    )
    return {"type": "Group", "displayName": name, "id": found}


def groups(events: Iterable[dict]) -> list[Change]:
    """Groups made, removed and changed, and their owners. Who is in them is ``members``."""
    out = []
    for event in events:
        name = norm(event.get("activityDisplayName"))
        if name not in GROUPS or (c := _change(event, _group(event), GROUPS[name], {})) is None:
            continue
        if c.change.startswith("Owner"):
            c.what = _name(_first(event, "user", "serviceprincipal"))
        if c.change:
            out.append(c)
            continue
        if c.failed:
            out.append(_as(c, "Changed"))
            continue
        for prop, (old, new) in adminactivity._props(event).items():
            before, after = words(old), words(new)
            if before == after:
                continue
            if prop in GROUP_DETAILS:
                out.append(_as(c, GROUP_DETAILS[prop], before=before[:300], after=after[:300]))
            elif prop in ("Visibility", "IsPublic"):
                public = {"public": True, "yes": True, "private": False, "no": False}.get(after.lower())
                if public is not None:
                    out.append(_as(c, PUBLIC if public else PRIVATE))
    return newest(out)


def members(events: Iterable[dict], types: dict[str, str]) -> list[tuple[Change, str]]:
    """Who was put in a group and taken out: each change to an account, with ``what`` the group, and the group's ID."""
    out = []
    for event in events:
        change = MEMBERS.get(norm(event.get("activityDisplayName")))
        if change is None:
            continue
        group = _group(event)
        who = next((t for t in _targets(event) if as_text(t.get("type")).lower() != "group"), None)
        if who is None:  # a group put in a group: the one that isn't named in the details
            who = next((t for t in _targets(event, "group") if t.get("id") != group["id"]), {})
        if c := _change(event, who, change, types, what=group["displayName"] or "Not named"):
            out.append((c, group["id"]))
    return sorted(out, key=lambda r: r[0].at, reverse=True)


# -- Guests --------------------------------------------------------------------------------------

GUESTS = {
    "invite external user": "Invited",
    "invite external user with reset invitation status": "Invited again",
    "redeem external user invite": "Accepted",
    "redeem extern user invite": "Accepted",
    "add user sponsor": "Sponsor added",
    "remove user sponsor": "Sponsor removed",
}
BY_GUEST, FIRST_ONE = "Invited by a guest", "First from this organisation"
_HOME = re.compile(r"_([^_@#]+\.[^_@#]+)#ext#", re.IGNORECASE)


def organisation(name: str) -> str:
    """The domain a guest comes from: of their own address, or of the sign-in name made from it."""
    if found := _HOME.search(name):
        return found[1].lower()
    return name.rpartition("@")[2].lower() if "@" in name else ""


def guests(events: Iterable[dict], types: dict[str, str], since: dict[str, datetime]) -> list[tuple[Change, str]]:
    """Invitations sent and accepted, and guests' sponsors: each with the organisation they're from. ``since`` is when
    the first guest there is now came from each."""
    out = []
    first: dict[str, datetime] = {}
    for event in sorted(events, key=lambda e: as_text(e.get("activityDateTime"))):
        change = GUESTS.get(norm(event.get("activityDisplayName")))
        c = _change(event, _first(event, "user"), change, types) if change else None
        if c is None:
            continue
        c.kind = GUEST
        address = next(
            (
                as_text(d.get("value"))
                for d in event.get("additionalDetails") or []
                if isinstance(d, dict) and as_text(d.get("key")).lower() == "inviteduseremailaddress"
            ),
            "",
        )
        if c.subject == "Not named":
            c.subject = address or c.subject
        home = organisation(address) or organisation(c.subject)
        if change == "Invited" and not c.failed:
            if "#ext#" in c.by.lower() or types.get(c.by_id) == GUEST:
                c.notes.append(BY_GUEST)
            if home and home not in first and not (home in since and (c.at - since[home]).total_seconds() > 60):
                c.notes.append(FIRST_ONE)
            first.setdefault(home, c.at)
        out.append((c, home))
    return out[::-1]


# -- Devices -------------------------------------------------------------------------------------

DEVICES = {
    "add device": "Added",
    "register device": "Registered",
    "delete device": "Deleted",
    "hard delete device": "Deleted for good",
    "restore device": "Restored",
    "unregister device": "Unregistered",
    "add registered owner to device": "Owner added",
    "remove registered owner from device": "Owner removed",
    "add registered users to device": "User added",
    "remove registered users from device": "User removed",
    "device no longer compliant": "No longer compliant",
    "device no longer managed": "No longer managed",
    "read bitlocker key": "BitLocker key read",
    "add bitlocker key": "BitLocker key saved",
    "delete bitlocker key": "BitLocker key deleted",
    "recover device local administrator password": "Local admin password read",
    "update device local administrator password": "Local admin password changed",
}


def devices(events: Iterable[dict]) -> list[Change]:
    """Devices joined, removed and handed on, and recovery keys and local passwords read. ``what`` is the person."""
    out = []
    for event in events:
        change = DEVICES.get(norm(event.get("activityDisplayName")))
        if change is None:
            continue
        found = _targets(event)
        device = next((t for t in found if as_text(t.get("type")).lower() == "device"), None)
        person = next((t for t in found if as_text(t.get("type")).lower() == "user"), {})
        if device is None:
            device = next((t for t in found if t is not person), {})
        if not _name(device) and (said := words(_prop(event, "Device.DisplayName"))):
            device = device | {"displayName": said}
        if c := _change(event, device, change, {}, what=_name(person)):
            out.append(c)
    return newest(out)
