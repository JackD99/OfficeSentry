"""How a finding closed: the problem was put right, the thing it was about was removed, or the check no longer looks at
that thing.

Worked out when it closes, from what was just read, since the snapshots it can be told from are thinned out later. It
says what the data shows, not who did it. Where the data can't tell, the answer is None and never a guess: a file
that's no longer among the shared ones may have been unshared or deleted.

The checks don't know any of this. Each one that names accounts, devices or other things has an entry in ``WAYS``,
which says where such a thing is listed and whether the check still looks at it. The rest are about the whole client
(``WHOLE_CLIENT``) or can't be told (``CANT_TELL``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from . import access_reviews, azure_view, cloud_pcs, devices, intune, laptops, phishing, store
from . import data_protection as dp
from . import defender as d
from . import identity_protection as ip
from . import mailprotection as mp
from .authmethods import mfa_set_up, strength
from .checks import antivirus, auth_methods, identity
from .checks.base import RuleResult
from .collectors.base import UNANSWERED
from .coverage import device_requirements, needs_device
from .licences import shared_needing_licence
from .snapshot import TenantSnapshot

log = logging.getLogger(__name__)

PUT_RIGHT = "put_right"
REMOVED = "removed"
NOT_APPLICABLE = "not_applicable"

LOOK_BACK = 10  # earlier runs to look for a thing in; the last one read held it, unless that was read in part


@dataclass
class Closed:
    """A finding that has just closed, and what it can be told from."""

    snap: TenantSnapshot
    result: RuleResult
    object_id: str
    now: datetime

    def rows(self, collector: str, kind: str) -> list[dict]:
        return [r for r in self.snap.objects(collector, kind) or [] if isinstance(r, dict)]

    def row(self, collector: str, kind: str, object_id: str | None = None) -> dict | None:
        wanted = self.object_id if object_id is None else object_id
        return next((r for r in self.rows(collector, kind) if r.get("_id") == wanted), None)

    def read_at(self, collector: str) -> datetime:
        return self.snap.read_at(collector, self.now)


Judge = Callable[[Closed, dict], str | None]


@dataclass(frozen=True)
class Way:
    """Where a check's things are listed, and how one that's still there closed."""

    lists: tuple[tuple[str, str], ...]  # (data source, kind) of the lists it's in
    judge: Judge
    thing: Callable[[str], str] = lambda object_id: object_id  # the thing's ID, from the finding's
    # For one that has gone from its list, whether the same thing is still there under another ID (its last copy).
    moved: Callable[[Closed, dict], bool] = lambda closed, last: False


def _put_right(closed: Closed, row: dict) -> str:
    return PUT_RIGHT


def _while(applies: Callable[[Closed, dict], bool]) -> Judge:
    """Put right if the check still looks at the thing, since it no longer finds anything wrong with it."""
    return lambda closed, row: PUT_RIGHT if applies(closed, row) else NOT_APPLICABLE


# -- People ---------------------------------------------------------------------------------------------


def _enabled(closed: Closed, user: dict) -> bool:
    return user.get("accountEnabled") is True


def _mfa(closed: Closed, user: dict) -> str | None:
    if not _enabled(closed, user) or str(user.get("userType") or "Member").lower() != "member":
        return NOT_APPLICABLE
    registered = closed.row("mfa_registration", "mfa_registration")
    return PUT_RIGHT if registered and mfa_set_up(registered) else None


def _phone(closed: Closed, user: dict) -> bool:
    if not _enabled(closed, user) or (user.get("userType") or "Member") != "Member":
        return False
    has = strength(closed.row("mfa_registration", "mfa_registration"))
    return has is not None and bool(has.methods)


def _still_admin(closed: Closed, user: dict) -> bool:
    return closed.object_id in (auth_methods._privileged_people(closed.snap) or {})


def _active_admin(closed: Closed, user: dict) -> bool:
    held = identity._privileged_users(closed.snap) or []
    return _enabled(closed, user) and any(a["principalId"] == closed.object_id for a in held)


def _needs_device(closed: Closed, user: dict) -> bool:
    accounts, _, _ = device_requirements(closed.snap)
    return any(c.id == closed.object_id for c in needs_device(closed.snap, accounts))


def _licensed(closed: Closed, user: dict) -> bool:
    return not _enabled(closed, user) and closed.object_id not in shared_needing_licence(closed.snap)


def _fell(closed: Closed, user: dict) -> bool:
    mine = next((p for p in phishing.people(closed.snap) if p.id == closed.object_id), None)
    return mine is not None and bool(mine.fell) and not mine.left


def _risky_user(closed: Closed, user: dict) -> str | None:
    mine = [r for r in ip.rows(closed.snap) if r.get("userId") == closed.object_id]
    if any(r.get("deleted") is True for r in mine):
        return REMOVED
    return PUT_RIGHT if mine and not any(map(ip.open_risk, mine)) else None


def _risky_sign_in(closed: Closed, user: dict) -> str:
    """The check looks at the last few days, so a sign-in it no longer lists has only grown old."""
    listed = any(r.get("userId") == closed.object_id for r in closed.rows("sign_ins", "risky_sign_in"))
    return PUT_RIGHT if listed else NOT_APPLICABLE


# -- Devices --------------------------------------------------------------------------------------------


def _compliant(closed: Closed, device: dict) -> str | None:
    from .checks.devices import _no_policy

    if _no_policy(closed.snap, device):
        return NOT_APPLICABLE
    return PUT_RIGHT if device.get("complianceState") == "compliant" else None


def _encrypted(closed: Closed, device: dict) -> str | None:
    if devices.is_personal(device) or not devices.is_computer(device):
        return NOT_APPLICABLE
    return PUT_RIGHT if device.get("isEncrypted") is True else None


def _windows(closed: Closed, device: dict) -> str | None:
    if not any(x["_id"] == closed.object_id for x in devices.in_use(closed.snap, closed.now) or []):
        return NOT_APPLICABLE
    known = devices.windows_support(devices.version(device), closed.now.date()).status != "unknown"
    return PUT_RIGHT if known else None


def _in_entra(closed: Closed, last: dict) -> bool:
    """A computer that left Intune but is still joined: found by its Entra ID record from now on."""
    mine = (last.get("azureADDeviceId") or "").lower()
    entra = closed.rows("devices", "entra_device")
    return bool(mine) and any((e.get("deviceId") or "").lower() == mine for e in entra)


def _has_key(closed: Closed, device: dict) -> bool:
    return devices.has_recovery_key((device.get("deviceId") or "").lower(), devices.recovery_keys(closed.snap))


def _has_laps(closed: Closed, device: dict) -> bool:
    return bool(devices.laps_backup(device, devices.laps_backups(closed.snap)))


def _protected(closed: Closed, device: dict) -> str | None:
    state = next((s for x, s, _ in antivirus.computers(closed.snap, closed.now) if x["_id"] == closed.object_id), None)
    return NOT_APPLICABLE if state is None else PUT_RIGHT if state == laptops.PROTECTED else None


# -- Everything else ------------------------------------------------------------------------------------


def _policy(closed: Closed, policy: dict) -> bool:
    return mp.in_effect(policy)


def _examined(closed: Closed, group: dict) -> str | None:
    return None if not group.get("examined") else PUT_RIGHT if group.get("kind") == "microsoft365" else NOT_APPLICABLE


def _cloud_pc(closed: Closed, row: dict) -> str | None:
    """On its way out, its licence has been taken back. Otherwise somebody uses it again."""
    pc = next((p for p in cloud_pcs.cloud_pcs(closed.snap) if p.id == closed.object_id), None)
    if pc is None:
        return None
    going = pc.leaving or pc.state in (cloud_pcs.GRACE, cloud_pcs.STATUS["deprovisioning"])
    return PUT_RIGHT if going else NOT_APPLICABLE


def _dlp(closed: Closed, policy: dict) -> str | None:
    return {dp.ON: PUT_RIGHT, dp.TESTING: None}.get(policy.get("state"), NOT_APPLICABLE)


def _alert(closed: Closed, alert: dict) -> str:
    return NOT_APPLICABLE if d.alert_open(alert) else PUT_RIGHT


def _server(closed: Closed, server: dict) -> str:
    return NOT_APPLICABLE if server.get("scaleSet") else PUT_RIGHT


def _after(mark: str) -> Callable[[str], str]:
    """The part of a finding's ID after ``mark``."""
    return lambda object_id: object_id.partition(mark)[2]


def _before(mark: str) -> Callable[[str], str]:
    return lambda object_id: object_id.rpartition(mark)[0]


USERS = (("users", "user"),)
MANAGED = (("devices", "managed_device"),)
ENTRA = (("devices", "entra_device"),)
GROUPS = (("groups", "group"),)
DOMAINS = (("domain_health", "domain"),)
POLICIES = ((mp.COLLECTOR, "protection_policy"),)
RULES = ((mp.COLLECTOR, "transport_rule"),)

WAYS: dict[str, Way] = {
    # An admin role taken away is what these ask for, as much as setting up MFA is.
    "admin_mfa": Way(USERS, _while(_enabled)),
    "guest_admins": Way(USERS, _put_right),
    "cloud_only_admins": Way(USERS, _put_right),
    "global_admin_count": Way(USERS, _put_right),
    "service_principal_admins": Way((("app_consents", "service_principal"),), _put_right),
    "admins_ca_mfa": Way(USERS, _while(_active_admin)),
    "admin_phishing_resistant": Way(USERS, _while(_still_admin)),
    "users_mfa_registered": Way(USERS, _mfa),
    "phone_only_mfa": Way(USERS, _while(_phone)),
    "ca_device_required": Way(USERS, _while(_needs_device)),
    "stale_users": Way(USERS, lambda c, u: NOT_APPLICABLE if _enabled(c, u) else PUT_RIGHT),  # else it's used again
    "licensed_disabled": Way(USERS, _while(_licensed)),
    "licence_assignment_errors": Way(USERS, _put_right),
    "blocked_manager": Way(USERS, _while(_enabled)),
    "pending_guests": Way(
        USERS, lambda c, u: PUT_RIGHT if u.get("externalUserState") == "Accepted" else NOT_APPLICABLE
    ),
    "phishing_training": Way(USERS, _while(_fell)),
    "risky_users": Way(USERS, _risky_user),
    "risky_sign_ins": Way(USERS, _risky_sign_in),
    "device_compliance": Way(MANAGED, _compliant),
    "device_encryption": Way(MANAGED, _encrypted),
    "supported_windows": Way((*MANAGED, *ENTRA), _windows, moved=_in_entra),
    "intune_enrolled": Way(ENTRA, _while(lambda c, x: bool(x.get("isManaged")))),
    "device_checkin": Way(MANAGED, _put_right),
    "stale_devices": Way(ENTRA, lambda c, x: NOT_APPLICABLE if x.get("accountEnabled") else PUT_RIGHT),
    "bitlocker_keys": Way(ENTRA, _while(_has_key)),
    "laps_backups": Way(ENTRA, _while(_has_laps)),
    "antivirus_on": Way(MANAGED, _protected),
    "risky_app_permissions": Way((("app_consents", "service_principal"),), _put_right),
    "app_credentials": Way((("app_consents", "application"),), _put_right),
    "ownerless_groups": Way(GROUPS, _examined),
    "guest_owners": Way(GROUPS, _examined),
    "external_forwarding": Way((("mailboxes", "mailbox"), ("inbox_rules", "inbox_rule")), _put_right, _after(":")),
    "suspicious_inbox_rules": Way((("inbox_rules", "inbox_rule"),), _put_right, _after(":")),
    "auto_forward_policy": Way((("mailboxes", "outbound_spam_policy"),), _put_right),
    "shared_mailbox_signin": Way(
        (("mailboxes", "mailbox"),), _while(lambda c, m: m.get("RecipientTypeDetails") == "SharedMailbox")
    ),
    "mail_rule_spam_bypass": Way(RULES, _put_right),
    "mail_rule_external_copy": Way(RULES, _put_right),
    "spam_allowed_domains": Way(POLICIES, _while(_policy)),
    "spoof_protection": Way(POLICIES, _while(_policy)),
    "malware_file_filter": Way(POLICIES, _while(_policy)),
    "mta_sts": Way(DOMAINS, _put_right, _before(":")),
    "tls_rpt": Way(DOMAINS, _put_right, _before(":")),
    "spf_record": Way(DOMAINS, _put_right, _before(":")),
    "dmarc_policy": Way(DOMAINS, _put_right, _before(":")),
    "dkim_enabled": Way(DOMAINS, _put_right, _before(":")),
    "site_owners": Way((("site_access", "site"),), _put_right),
    "site_guest_full_control": Way((("site_permissions", "site"),), _put_right, lambda i: i.partition("|")[0]),
    "unassigned_licences": Way((("tenant_profile", "subscribed_sku"),), _put_right),
    "subscriptions_lapsing": Way(
        (("tenant_profile", "company_subscription"),),
        lambda c, s: PUT_RIGHT if s.get("status") == "Enabled" else None,
    ),
    "cloud_pcs_unused": Way(((cloud_pcs.COLLECTOR, "cloud_pc"),), _cloud_pc),
    "mailbox_quota": Way((("mailbox_usage", "mailbox_size"),), _put_right),
    "onedrive_quota": Way((("sharepoint_usage", "onedrive"),), lambda c, o: REMOVED if o.get("deleted") else PUT_RIGHT),
    "dlp_test_mode": Way(((dp.COLLECTOR, "dlp_policy"),), _dlp),
    "azure_server_backup": Way(((azure_view.ESTATE, "azure_server"),), _server, _after("|")),
    "azure_open_to_internet": Way(((azure_view.SECURITY, "azure_address"),), _put_right, _after("|")),
}


def _alerts(closed: Closed) -> str | None:
    """Microsoft lists alerts for a while only, so one that isn't there may be resolved or just old."""
    alert = closed.row("security_alerts", "security_alert")
    return _alert(closed, alert) if alert else None


def _shared_file(closed: Closed) -> str | None:
    """Still shared, though not like that. One that isn't shared at all any more may have been deleted instead. A link
    or access that reached its end date was put right by nobody."""
    if closed.object_id in closed.result.ended:
        return NOT_APPLICABLE
    return PUT_RIGHT if closed.row("shared_files", "shared_item") else None


def _exclusion(closed: Closed) -> str | None:
    """No longer left out of the MFA policy, unless there's no such policy any more to be left out of."""
    if any(not f.object_id for f in closed.result.findings):
        return NOT_APPLICABLE
    if closed.object_id == "guests" or closed.object_id.startswith("roles:"):
        return PUT_RIGHT
    return _listed(closed, Way((*USERS, *GROUPS, ("conditional_access", "ca_group")), _put_right))


def _platform(closed: Closed) -> str:
    platform = closed.object_id.partition(":")[2]
    in_use = {intune.device_platform(x) for x in closed.rows("devices", "managed_device")}
    return PUT_RIGHT if platform in in_use else NOT_APPLICABLE


def _attack(closed: Closed) -> str | None:
    """Software that's still listed without an attack. One that isn't may have been updated or removed, or the
    device it was on has gone."""
    software = closed.row("software_weaknesses", "weak_software", closed.object_id.partition("|")[2])
    return None if software is None else NOT_APPLICABLE if software.get("excepted") is True else PUT_RIGHT


def _guest_reviews(closed: Closed) -> str | None:
    if closed.snap.objects("users", "user") is not None and access_reviews.no_guests(closed.snap):
        return NOT_APPLICABLE
    return _whole_client(closed)


def _whole_client(closed: Closed) -> str | None:
    """A problem with a setting of the client, which passing puts right. While the check still finds something, it may
    be the same problem said another way."""
    return PUT_RIGHT if closed.result.status == "pass" else None


# Checks whose things need no list, or aren't in one for long.
OTHERS: dict[str, Callable[[Closed], str | None]] = {
    "mfa_enforced": _exclusion,
    "defender_alerts": _alerts,
    "anyone_links": _shared_file,
    "outside_edit_access": _shared_file,
    "intune_compliance_coverage": _platform,
    "software_attacks": _attack,
    "guest_access_reviews": _guest_reviews,
    "domain_federation_changed": lambda closed: NOT_APPLICABLE,  # it's no longer among the last 30 days' changes
}
WHOLE_CLIENT = {
    "device_code_blocked",
    "legacy_auth_blocked",
    "audit_log",
    "mailbox_auditing",
    "smtp_auth",
    "user_consent",
    "tenant_creation",
    "app_registration",
    "guest_access_level",
    "email_verified_join",
    "admin_consent_workflow",
    "sharepoint_sharing",
    "guest_invites",
    "group_creation",
    "group_expiration",
    "personal_enrolment",
    "directory_sync_running",
    "password_hash_sync",
    "sharepoint_storage_space",
    "admin_access_reviews",
}
# A route's ID is a code, and it's in no list. Software that isn't listed any more was updated or removed.
CANT_TELL = {"admin_routes", "software_supported"}

# The finding about the whole client of a check that otherwise names things, and whether the check still failing means
# it was put right all the same: with MFA required, what's left to find is who is excluded from it.
TENANT = {
    ("mfa_enforced", "Tenant"): True,
    ("global_admin_count", "Tenant"): True,
    ("ca_device_required", "Tenant"): False,
    ("antivirus_on", antivirus.OFF_ON_MOST): False,
}


def how(snap: TenantSnapshot, result: RuleResult, object_id: str, now: datetime) -> str | None:
    """How a finding of this check closed, from the ``result`` that no longer has it. None when it can't be told.
    ``snap`` has the last data read in full in place of what was only read in part (``TenantSnapshot.read_in_full``)."""
    closed = Closed(snap, result, object_id, now)
    try:
        return None if any(_lacks_something(snap, source) for source in result.read) else _how(closed)
    except Exception:  # damaged data mustn't stop findings being stored
        log.exception("How a finding of check %s closed isn't known", result.key)
        return None


def _lacks_something(snap: TenantSnapshot, source: str) -> bool:
    """Whether a source was read in part for so long that nothing read in full is recent enough to go by. Its findings
    close then (``findings._keep_unread``), and that says nothing about the client. One that has only ever been read in
    part lacks the same every night, for want of a licence, say. Unless Microsoft didn't answer for some of it."""
    run = snap.runs.get(source)
    if run is None or run["status"] != "partial":
        return False
    earlier = snap.conn.execute(
        "SELECT status FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial')"
        " AND id < ? ORDER BY id DESC LIMIT ?",
        (snap.tenant["id"], source, run["id"], LOOK_BACK),
    ).fetchall()
    return any(r["status"] == "succeeded" for r in earlier) or store.says(snap.conn, run["id"], UNANSWERED)


def _how(closed: Closed) -> str | None:
    key, way = closed.result.key, WAYS.get(closed.result.key)
    whole = TENANT.get((key, closed.object_id))
    if whole is not None:
        return PUT_RIGHT if whole and closed.result.status == "fail" else _judged(closed, _whole_client)
    if way is not None:
        return _listed(closed, way)
    if key in WHOLE_CLIENT:
        return _judged(closed, _whole_client)
    return _judged(closed, OTHERS[key]) if key in OTHERS else None


def _judged(closed: Closed, judge: Callable[[Closed], str | None]) -> str | None:
    """``judge``'s answer, unless the check has nothing left to look at."""
    return NOT_APPLICABLE if closed.result.absent == "none" else judge(closed)


def _listed(closed: Closed, way: Way) -> str | None:
    thing = way.thing(closed.object_id) or closed.object_id
    for collector, kind in way.lists:
        if (row := closed.row(collector, kind, thing)) is not None:
            return _judged(closed, lambda c: way.judge(c, row))
    if closed.result.absent == "none":
        return REMOVED if _went(closed, way, thing) else NOT_APPLICABLE
    last = _went(closed, way, thing)
    if last is None:
        return None
    return None if way.moved(closed, last) else REMOVED


def _went(closed: Closed, way: Way, thing: str) -> dict | None:
    """The last copy of a thing that was in one of its lists before, and is in none now. None when no earlier run is
    known to have held it, or a list wasn't read to its end."""
    if any(c in closed.snap.runs and closed.snap.runs[c]["truncated"] for c, _ in way.lists):
        return None
    for collector, kind in way.lists:
        run = closed.snap.runs.get(collector)
        if run is None:
            continue
        for r in closed.snap.conn.execute(
            "SELECT id FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial')"
            " AND id < ? ORDER BY id DESC LIMIT ?",
            (closed.snap.tenant["id"], collector, run["id"], LOOK_BACK),
        ).fetchall():
            data = store.find_object(closed.snap.conn, r["id"], kind, thing)
            if isinstance(data, dict):
                return data
    return None
