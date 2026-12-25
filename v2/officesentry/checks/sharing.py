"""Checks on external sharing and guest invitations."""

from __future__ import annotations

from datetime import datetime

from .. import adminactivity, devices, happened
from ..outsiders import from_outside
from ..snapshot import TenantSnapshot
from ..text import day, plural, verb
from .apps import _authorization_policy
from .base import Finding, _label, _unavailable, rule
from .tenant_settings import did_anyway

SHARING_LEVELS = {
    "disabled": "Only people in the organisation",
    "existingExternalUserSharingOnly": "Existing guests only",
    "externalUserSharingOnly": "New and existing guests",
    "externalUserAndGuestSharing": "Anyone, including anonymous links",
}
# authorizationPolicy.allowInvitesFrom values that pass, in words ("everyone" fails).
INVITE_LEVELS = {
    "none": "Nobody can invite guests",
    "adminsAndGuestInviters": "Only admins can invite guests",
    "adminsGuestInvitersAndAllMembers": "Members and admins can invite guests",
}


@rule(
    "sharepoint_sharing",
    "Files can't be shared with anonymous links",
    "Sharing files with anonymous links is allowed",
    "Sharing",
    'Change SharePoint external sharing to "New and existing guests" so every external person signs in. '
    "Where Anyone links are needed, set them to expire and to view-only.",
    needs=("sharepoint",),
)
def sharepoint_sharing(snap: TenantSnapshot, now: datetime):
    rows = snap.objects("tenant_policies", "sharepoint_settings")
    if snap.objects("tenant_policies", "authorization_policy") is None:
        return _unavailable("Sharing settings haven't been collected yet")
    if not rows:
        return _unavailable("SharePoint sharing settings weren't available")
    level = rows[0].get("sharingCapability")
    label = SHARING_LEVELS.get(level, level or "unknown")
    if level == "externalUserAndGuestSharing":
        return (
            "fail",
            "Files can be shared with anyone, by anonymous link",
            [Finding("medium", "SharePoint and OneDrive", "Anyone links are allowed")],
        )
    return ("pass", label + _anyone_links_left(snap), [])


def _anyone_links_left(snap: TenantSnapshot) -> str:
    """What the last scan of shared files says of a setting that turns Anyone links off. Microsoft stops the ones
    people already have, so a link that's still listed isn't one that opens."""
    status = (snap.objects("shared_files", "scan_status") or [{}])[0]
    if status.get("available") is not True or status.get("outdated"):
        return happened.alone("shared files haven't been read")
    n = sum(i.get("exposure") == "anyone" for i in snap.objects("shared_files", "shared_item") or [])
    if not n:
        return ", and no file was found with an anonymous link"
    return (
        f". {plural(n, 'file')} still {verb(n, 'has', 'have')} an anonymous link, which this setting stops from opening"
    )


@rule(
    "guest_invites",
    "Only admins and members can invite guests",
    "Guests can invite other guests",
    "Guests",
    "Restrict guest invitations to admins and the Guest Inviter role, or at least to members, under "
    "External collaboration settings.",
    revised="2.22",
    settled=happened.audited,
)
def guest_invites(snap: TenantSnapshot, now: datetime):
    policy = _authorization_policy(snap)
    if policy is None:
        return _unavailable("Guest settings haven't been collected yet")
    setting = policy.get("allowInvitesFrom")
    if setting == "everyone":
        return (
            "fail",
            "Anyone, including guests, can invite guests",
            [Finding("low", "Tenant", "Guests can invite other guests")],
        )
    if not isinstance(setting, str) or setting not in INVITE_LEVELS:
        if setting is None:
            return _unavailable("Microsoft didn't return who can invite guests")
        return _unavailable(f"Unrecognised guest invitation setting {setting}")
    record, unread = happened.did_themselves(snap, adminactivity.INVITED_GUEST)
    if setting == "adminsGuestInvitersAndAllMembers":  # then only a guest inviting another got past it
        guests = {uid for uid, u in happened.people(snap).items() if (u.get("userType") or "").lower() == "guest"}
        record = [p for p in record if p.uid in guests]

    def limited(then: TenantSnapshot) -> bool:
        return (_authorization_policy(then) or {}).get("allowInvitesFrom") == setting

    return did_anyway(
        happened.compare(snap, (record, unread), "tenant_policies", limited),
        INVITE_LEVELS[setting],
        "nobody else has invited one",
        "invited one",
        "Invited",
        "Ask the person about each guest and delete the ones nobody needs. Then check whether they invited them with "
        "an admin role they've since given up.",
    )


@rule(
    "pending_guests",
    "No old, unaccepted guest invitations",
    "Old guest invitations were never accepted",
    "Guests",
    "Delete guest accounts whose invitation has gone unaccepted for 30 days; re-invite if still needed.",
    revised="2.13",
)
def pending_guests(snap: TenantSnapshot, now: datetime):
    users = snap.objects("users", "user")
    if users is None:
        return _unavailable("User data hasn't been collected yet")
    cutoff = snap.read_at("users", now).timestamp() - 30 * 86400
    findings = []
    for u in users:
        created = u.get("createdDateTime")
        if not from_outside(u) or u.get("externalUserState") != "PendingAcceptance" or not devices.parse_ts(created):
            continue
        if devices.parse_ts(created).timestamp() < cutoff:
            findings.append(Finding("low", _label(u), f"Invited {day(created)}, never accepted", u["_id"]))
    return (
        ("fail", f"{plural(len(findings), 'guest invitation')} unaccepted for 30+ days", findings)
        if findings
        else ("pass", "No stale guest invitations", [])
    )
