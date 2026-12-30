"""Checks on devices: Intune compliance and its policies, encryption and BitLocker recovery keys, Windows support
and stale records."""

from __future__ import annotations

from datetime import datetime

from .. import compliance, coverage, devices, enrolment, happened, intune, past_policy
from ..snapshot import TenantSnapshot
from ..text import day, every, listed, plural, verb
from .base import Finding, _all_are, _nothing, _unavailable, rule
from .identity import SEEN_ADVICE, SEEN_CLOSES

# Intune compliance states that aren't a verdict either way: Intune couldn't evaluate the device.
UNCONFIRMED_STATES = ("error", "conflict", "unknown")


def _managed_devices(snap: TenantSnapshot):
    """Intune devices, or the reason they can't be checked."""
    status = devices.objects(snap, "intune_status")
    if status is None:
        return None, "Device data hasn't been collected yet"
    if not status or not status[0].get("available"):
        return None, "The tenant has no Intune licence, or Intune isn't readable"
    managed = devices.objects(snap, "managed_device") or []
    if not managed:
        return None, "No devices are enrolled in Intune"
    return managed, ""


def _device_label(d: dict) -> str:
    name = d.get("deviceName") or d.get("displayName") or d.get("_id", "?")
    user = d.get("userPrincipalName")
    return f"{name} ({user})" if user else name


@rule(
    "ca_device_required",
    "Conditional Access requires a compliant or hybrid-joined device",
    "People can sign in from devices the organisation doesn't manage",
    "Devices",
    "Review exclusions and test a Conditional Access policy for all apps in report-only mode. "
    "Require a compliant or hybrid-joined device, protect emergency access and check the results before enforcing it.",
    needs=("entra_p1", "intune"),
    revised="2.22",
    settled=happened.compared,
)
def ca_device_required(snap: TenantSnapshot, now: datetime):
    accounts, required, reason = coverage.device_requirements(snap)
    if reason:
        return _unavailable(reason)
    staff = coverage.needs_device(snap, accounts)
    if not staff:
        return _unavailable("No enabled accounts to assess, leaving out guests and break-glass accounts")
    detail = "No enforced policy requires a compliant or hybrid-joined device for all apps"
    if some := coverage.device_on_some_platforms(snap.objects("conditional_access", "ca_policy") or []):
        detail += f" on every platform: {some}"
    missing = [c for c in staff if not required[c.id]]
    if len(missing) == len(staff):  # one policy to roll out, not a problem with each account
        return "fail", detail, [Finding("medium", "Tenant", detail)]
    if missing:
        return (
            "fail",
            f"No device requirement across all apps for {len(missing)} of {plural(len(staff), 'account')}",
            [Finding("medium", c.label, detail, c.id) for c in missing],
        )
    summary = "Every account that should sign in from a compliant or hybrid-joined device has to"
    found = happened.past_policies(snap, past_policy.DEVICE, {c.id: (c.label, c.user_type) for c in staff})
    did = "signed in from another device"
    if not found.past:
        return "pass", summary + found.backed(f"nobody {did}", did), []
    findings = [
        Finding(
            "medium",
            p.label,
            f"Signed in from a device that isn't managed or compliant {p.often}, though a policy asks for one"
            + (f" (to {listed(p.how)})" if p.how else ""),
            p.uid,
            seen=True,
        )
        for p in found.past
    ]
    return "fail", summary + found.but(did), findings, SEEN_ADVICE + SEEN_CLOSES.strip()


def _no_policy(snap: TenantSnapshot, device: dict) -> bool:
    """Whether Intune calls the device compliant although no assigned compliance policy covers its platform. False
    when the policies couldn't be read, since that isn't known."""
    if device.get("complianceState") != "compliant" or intune.parts(snap).get("compliance") != "read":
        return False
    platform = intune.device_platform(device)
    return bool(platform) and not intune.compliance_platforms(snap).get(platform)


def _why_not(snap: TenantSnapshot, device: dict) -> str:
    """ ": BitLocker isn't on, Firewall is off", or "" where Microsoft gave no reason."""
    found = compliance.why(snap, device)
    return f": {compliance.in_a_sentence(found)}" if found else ""


@rule(
    "device_compliance",
    "Managed devices meet compliance policies",
    "Managed devices don't meet compliance policies",
    "Devices",
    "Fix the settings each device fails, or retire the device. The Devices report says what puts each one right. "
    "Where Microsoft gave no reason, open the device in Intune (Devices > Monitor > Noncompliant devices). Then "
    "block non-compliant devices with a Conditional Access policy that requires a compliant device.",
    needs=("intune",),
    revised="2.10",
)
def device_compliance(snap: TenantSnapshot, now: datetime):
    managed, reason = _managed_devices(snap)
    if managed is None:
        return _unavailable(reason)
    findings = []
    for d in managed:
        if str(d.get("jailBroken")).lower() == "true":
            findings.append(Finding("high", _device_label(d), "Jailbroken or rooted", d["_id"]))
        elif d.get("complianceState") == "noncompliant":
            findings.append(Finding("medium", _device_label(d), f"Not compliant{_why_not(snap, d)}", d["_id"]))
        elif d.get("complianceState") == "inGracePeriod":
            ends = compliance.grace_ends(d)
            detail = "Not compliant, in grace period" + (f" until {day(ends.isoformat())}" if ends else "")
            findings.append(Finding("low", _device_label(d), detail + _why_not(snap, d), d["_id"]))
        elif d.get("complianceState") in UNCONFIRMED_STATES:
            # Conditional Access only accepts "compliant", so these devices are blocked like non-compliant ones.
            findings.append(Finding("low", _device_label(d), f"Compliance state: {d['complianceState']}", d["_id"]))
    if findings:
        return ("fail", f"{len(findings)} of {plural(len(managed), 'managed device')} not compliant", findings)
    # Intune calls a device compliant when no policy asks anything of it, which proves nothing.
    unasked = sum(_no_policy(snap, d) for d in managed)
    compliant = sum(d.get("complianceState") == "compliant" for d in managed) - unasked
    if unasked and not compliant:
        return _nothing("Intune calls the devices compliant because no compliance policy asks anything of them")
    if unasked:
        return (
            "pass",
            f"{compliant} of {plural(len(managed), 'managed device')} compliant; {unasked} "
            f"{verb(unasked, 'has', 'have')} no compliance policy, so nothing was checked on "
            + verb(unasked, "it", "them"),
            [],
        )
    if compliant == len(managed):
        return ("pass", _all_are(len(managed), "managed device") + " compliant", [])
    return (
        "pass",
        f"{compliant} of {plural(len(managed), 'managed device')} compliant; none reported as not compliant",
        [],
    )


@rule(
    "device_encryption",
    "Company computers are encrypted",
    "Company computers aren't encrypted",
    "Devices",
    "Turn on BitLocker (Windows) and FileVault (macOS) with an Intune disk encryption policy, with recovery "
    "keys escrowed to Entra ID, so a lost or stolen laptop doesn't expose the organisation's data.",
    needs=("intune",),
    revised="2.10",
)
def device_encryption(snap: TenantSnapshot, now: datetime):
    managed, reason = _managed_devices(snap)
    if managed is None:
        return _unavailable(reason)
    enrolled = [d for d in managed if devices.is_computer(d)]
    if not enrolled:
        return _unavailable("No Windows or Mac computers are enrolled in Intune")
    computers = [d for d in enrolled if not devices.is_personal(d)]
    personal = len(enrolled) - len(computers)
    left_out = f"{plural(personal, 'computer')} in Intune marked as personal {verb(personal, 'is', 'are')}n't counted"
    if not computers:
        return _nothing(f"No company computers are enrolled in Intune ({left_out})")
    left_out = f"; {left_out}" if personal else ""
    findings = [
        Finding("high", _device_label(d), f"{d.get('operatingSystem')} disk isn't encrypted", d["_id"])
        for d in computers
        if d.get("isEncrypted") is False
    ]
    unsaid = [d["_id"] for d in computers if d.get("isEncrypted") is None]
    whole = plural(len(computers), "computer")
    if len(unsaid) == len(computers):
        return _unavailable("Microsoft didn't say whether the computers are encrypted")
    if unsaid:
        left_out = f"; Microsoft didn't say about {len(unsaid)}{left_out}"
    if findings:
        return ("fail", f"{len(findings)} of {whole} not encrypted{left_out}", findings, None, unsaid)
    if unsaid:
        return ("pass", f"{len(computers) - len(unsaid)} of {whole} encrypted{left_out}", [], None, unsaid)
    return ("pass", _all_are(len(computers), "managed computer") + f" encrypted{left_out}", [])


@rule(
    "supported_windows",
    "Windows computers still get security updates",
    "Windows computers have lost security updates, or soon will",
    "Devices",
    "Upgrade computers on Windows 10 or an old Windows 11 release to the current Windows 11 release "
    "(Intune: Windows feature updates policy). Replace hardware that can't run Windows 11, or buy "
    "Extended Security Updates as a stopgap.",
    needs=("intune",),
    revised="2.10",
)
def supported_windows(snap: TenantSnapshot, now: datetime):
    # Intune's computers and those only Entra ID knows: one enrolling doesn't make the rest go away.
    found = devices.in_use(snap, now)
    if found is None:
        return _unavailable("Device data hasn't been collected yet")
    windows = [d for d in found if devices.is_windows(d)]
    if not windows:
        return _unavailable("No active Windows computers found")
    records = {(e.get("deviceId") or "").lower(): e["_id"] for e in devices.objects(snap, "entra_device") or []}
    severity = {"ended": "high", "pro_ended": "medium", "ending": "low"}
    findings, unknown = [], 0
    for d in windows:
        support = devices.windows_support(devices.version(d), now.date())
        unknown += support.status == "unknown"
        if support.status in severity:
            before = records.get((d.get("azureADDeviceId") or "").lower(), "")  # found by its Entra ID record
            findings.append(
                Finding(severity[support.status], _device_label(d), support.detail, d["_id"], former=before)
            )
    unsupported = sum(f.severity != "low" for f in findings)
    soon = len(findings) - unsupported
    if not findings and unknown == len(windows):
        return _unavailable("No Windows computer reports a release Office Sentry knows the support dates of")
    if not findings and unknown:
        return (
            "pass",
            f"{len(windows) - unknown} of {plural(len(windows), 'Windows computer')} on a supported release; "
            f"{unknown} on a version whose support dates Office Sentry doesn't know",
            [],
        )
    if not findings:
        return ("pass", _all_are(len(windows), "Windows computer") + " on a supported release", [])
    if not unsupported:
        summary = (
            f"{plural(soon, 'Windows computer')} {verb(soon, 'reaches', 'reach')} end of "
            f"support within {devices.SOON_DAYS} days"
        )
        return ("fail", summary, findings)
    # Computers reaching it soon are findings too: name them, so the summary agrees with the count shown beside it.
    summary = f"{unsupported} of {plural(len(windows), 'Windows computer')} past end of support"
    if soon:
        summary += f", {soon} more reaching it within {devices.SOON_DAYS} days"
    return ("fail", summary, findings)


@rule(
    "intune_enrolled",
    "Joined computers are managed by Intune",
    "Joined computers aren't managed by Intune",
    "Devices",
    "Enrol Entra-joined and hybrid-joined computers in Intune (automatic enrolment under Devices > "
    "Enrollment > Windows) so compliance, encryption and updates can be enforced on them.",
    needs=("intune",),
)
def intune_enrolled(snap: TenantSnapshot, now: datetime):
    status = devices.objects(snap, "intune_status")
    entra = devices.objects(snap, "entra_device")
    if status is None or entra is None:
        return _unavailable("Device data hasn't been collected yet")
    if not status or not status[0].get("available"):
        return _unavailable("The tenant has no Intune licence, or Intune isn't readable")
    read = snap.read_at("devices", now)
    joined = [
        d
        for d in entra
        if d.get("trustType") in ("AzureAd", "ServerAd")
        and devices.is_computer(d)
        and d.get("accountEnabled")
        and (devices.days_since(d.get("approximateLastSignInDateTime"), read) or 0) <= devices.STALE_DAYS
    ]
    if not joined:
        return _unavailable("No active Entra-joined or hybrid-joined computers")
    findings = [
        Finding(
            "low",
            d.get("displayName") or d["_id"],
            ("Hybrid joined" if d.get("trustType") == "ServerAd" else "Entra joined") + ", not managed by Intune",
            d["_id"],
        )
        for d in joined
        if not d.get("isManaged")
    ]
    return (
        ("fail", f"{len(findings)} of {plural(len(joined), 'joined computer')} not in Intune", findings)
        if findings
        else ("pass", _all_are(len(joined), "joined computer") + " managed", [])
    )


@rule(
    "device_checkin",
    "Managed devices check in with Intune",
    "Managed devices have stopped checking in with Intune",
    "Devices",
    "Find out whether each device is lost, replaced or broken. Retire devices that are gone; for "
    "devices still in use, restart the Intune Management Extension or re-enrol. One whose management certificate "
    "has run out has to be enrolled again.",
    needs=("intune",),
)
def device_checkin(snap: TenantSnapshot, now: datetime):
    managed, reason = _managed_devices(snap)
    if managed is None:
        return _unavailable(reason)
    findings, read = [], snap.read_at("devices", now)
    for d in managed:
        days = devices.days_since(d.get("lastSyncDateTime"), read)
        if days is not None and days > devices.NO_SYNC_DAYS:
            detail = f"Last check-in {days} days ago"
            if out := compliance.certificate_out(d, read):
                detail += (
                    f". Its management certificate ran out on {day(out.isoformat())}, so it can't check in until "
                    "it's enrolled again"
                )
            findings.append(Finding("low", _device_label(d), detail, d["_id"]))
    return (
        (
            "fail",
            f"{plural(len(findings), 'device')} " + verb(len(findings), "hasn't", "haven't") + " checked in "
            f"for {devices.NO_SYNC_DAYS}+ days",
            findings,
        )
        if findings
        else ("pass", f"{every(len(managed), 'managed device', start=True)} checked in recently", [])
    )


@rule(
    "stale_devices",
    "No old devices left in Entra ID",
    "Old devices are still listed in Entra ID",
    "Devices",
    "Disable, then after 30 days delete, device records that haven't signed in for 90 days (Entra admin "
    "center > Devices > All devices, filter by activity). Old records can still hold BitLocker keys and "
    "count toward device limits.",
    needs=("intune",),
)
def stale_devices(snap: TenantSnapshot, now: datetime):
    entra = devices.objects(snap, "entra_device")
    if entra is None:
        return _unavailable("Device data hasn't been collected yet")
    findings, read = [], snap.read_at("devices", now)
    for d in entra:
        days = devices.days_since(d.get("approximateLastSignInDateTime"), read)
        if d.get("accountEnabled") and days is not None and days > devices.STALE_DAYS:
            findings.append(
                Finding(
                    "low",
                    d.get("displayName") or d["_id"],
                    f"{d.get('operatingSystem') or 'Device'}, last seen {days} days ago",
                    d["_id"],
                )
            )
    return (
        (
            "fail",
            f"{len(findings)} of {plural(len(entra), 'device record')} unused for {devices.STALE_DAYS}+ days",
            findings,
        )
        if findings
        else ("pass", f"No stale devices among {plural(len(entra), 'record')}", [])
    )


HYBRID_NO_KEY = "Encrypted, no recovery key in Entra ID: check it's saved in on-premises Active Directory"


@rule(
    "bitlocker_keys",
    "Windows computers have their BitLocker recovery key saved",
    "Windows computers have no saved BitLocker recovery key",
    "Devices",
    "Require the recovery key to be saved in Entra ID before BitLocker turns on, in Intune's disk encryption policy "
    "(Endpoint security > Disk encryption), and on computers already encrypted run "
    "BackupToAAD-BitLockerKeyProtector (or re-run the policy). Without the key, a computer that asks for it after a "
    "firmware or hardware change can't be unlocked, and its data is lost.",
    needs=("intune",),
)
def bitlocker_keys(snap: TenantSnapshot, now: datetime):
    entra = devices.objects(snap, "entra_device")
    if entra is None:
        return _unavailable("Device data hasn't been collected yet")
    state = devices.bitlocker_state(snap)
    if state == "waiting":
        return _unavailable(f"Waiting for {devices.BITLOCKER} to be approved")
    if state != "read":
        return _unavailable(
            "BitLocker recovery keys couldn't be read" if state else "BitLocker recovery keys haven't been read yet"
        )
    computers = [d for d in entra if devices.escrows_keys(d, snap.read_at("devices", now))]
    if not computers:
        return _unavailable("No Windows computers are joined to Entra ID")
    keys = devices.recovery_keys(snap)
    status = devices.objects(snap, "intune_status") or []
    managed = (devices.objects(snap, "managed_device") or []) if status and status[0].get("available") else []
    encrypted = {(d.get("azureADDeviceId") or "").lower(): d.get("isEncrypted") for d in managed}
    findings, unencrypted, hybrid = [], 0, 0
    for d in computers:
        device_id = (d.get("deviceId") or "").lower()
        if devices.has_recovery_key(device_id, keys):
            continue
        is_encrypted = encrypted.get(device_id)
        if is_encrypted is False:
            unencrypted += 1  # not encrypted at all: device_encryption says so
            continue
        name = d.get("displayName") or d["_id"]
        if d.get("trustType") == devices.HYBRID:
            # Usually saved in on-premises Active Directory, which Office Sentry can't see: worth a look only
            # when Intune says the disk is encrypted.
            if is_encrypted:
                findings.append(Finding("low", name, HYBRID_NO_KEY, d["_id"]))
            else:
                hybrid += 1
        elif is_encrypted:
            findings.append(Finding("medium", name, "Encrypted, but no recovery key saved in Entra ID", d["_id"]))
        else:
            findings.append(Finding("low", name, "No recovery key saved in Entra ID (encryption not known)", d["_id"]))
    if findings:
        return (
            "fail",
            f"{len(findings)} of {plural(len(computers), 'joined Windows computer')} without a saved recovery key",
            findings,
        )
    if not unencrypted and not hybrid:
        return ("pass", _all_are(len(computers), "joined Windows computer") + " covered by a saved recovery key", [])
    saved = len(computers) - unencrypted - hybrid
    others = [f"{unencrypted} not encrypted"] if unencrypted else []
    if hybrid:
        others.append(f"{hybrid} hybrid joined, whose {verb(hybrid, 'key', 'keys')} may be in on-premises AD")
    return (
        "pass",
        f"{saved} of {plural(len(computers), 'joined Windows computer')} {verb(saved, 'has', 'have')} a saved "
        f"recovery key ({', '.join(others)})",
        [],
    )


@rule(
    "laps_backups",
    "Windows computers back up their local admin password with LAPS",
    "Windows computers don't back up their local admin password with LAPS",
    "Devices",
    "Turn on Local Administrator Password Solution (LAPS) in Entra ID (Devices > Device settings), "
    "then in Intune (Endpoint security > Account protection) create a Local admin password solution policy that "
    "backs the password up to Entra ID and assign it to every Windows computer. Each computer then gets its own "
    "local admin password, changed regularly, so one leaked password doesn't open every computer.",
    needs=("intune",),
)
def laps_backups(snap: TenantSnapshot, now: datetime):
    entra = devices.objects(snap, "entra_device")
    if entra is None:
        return _unavailable("Device data hasn't been collected yet")
    state = devices.laps_state(snap)
    if state == "waiting":
        return _unavailable(f"Waiting for the client to approve {devices.LAPS}")
    if state != "read":
        return _unavailable(
            "Windows LAPS backups couldn't be read" if state else "Windows LAPS backups haven't been read yet"
        )
    # Hybrid joined computers may back theirs up to on-premises Active Directory, which Office Sentry can't see.
    computers = [
        d for d in entra if devices.escrows_keys(d, snap.read_at("devices", now)) and d.get("trustType") == "AzureAd"
    ]
    if not computers:
        return _unavailable("No Windows computers are joined to Entra ID")
    backups = devices.laps_backups(snap)
    findings = [
        Finding("low", d.get("displayName") or d["_id"], "No local admin password backed up in Entra ID", d["_id"])
        for d in computers
        if not devices.laps_backup(d, backups)
    ]
    if findings:
        return (
            "fail",
            f"{len(findings)} of {plural(len(computers), 'Entra joined Windows computer')} without a LAPS backup",
            findings,
        )
    return ("pass", _all_are(len(computers), "Entra joined Windows computer") + " backed up by LAPS", [])


@rule(
    "intune_compliance_coverage",
    "Every platform in use has a compliance policy",
    "Platforms in use have no compliance policy",
    "Devices",
    "Create and assign a compliance policy for each platform with enrolled devices, in Intune (Devices > "
    "Compliance), requiring at least encryption, a screen lock and a minimum OS version, and set devices with no "
    "policy to show as not compliant (Compliance settings). Until then those devices count as compliant, so "
    "Conditional Access that requires a compliant device lets them through.",
    needs=("intune",),
)
def intune_compliance_coverage(snap: TenantSnapshot, now: datetime):
    status = intune.status(snap)
    if status is None:
        return _unavailable("Intune policies haven't been collected yet")
    if status.get("available") is False:
        return _unavailable("The tenant has no Intune licence")
    part = intune.parts(snap).get("compliance")
    if part == "waiting":
        return _unavailable("Waiting for DeviceManagementConfiguration.Read.All to be approved")
    if part != "read":
        return _unavailable("Intune compliance policies couldn't be read")
    managed, reason = _managed_devices(snap)
    if managed is None:
        return _unavailable(reason)
    enrolled: dict[str, int] = {}
    for d in managed:
        platform = intune.device_platform(d)
        if platform:
            enrolled[platform] = enrolled.get(platform, 0) + 1
    if not enrolled:
        return _unavailable("No enrolled devices run Windows, macOS, iOS, Android or Linux")
    covered = intune.compliance_platforms(snap)
    findings = [
        Finding(
            "medium",
            platform,
            f"{plural(n, 'enrolled device')}, no compliance policy assigned",
            f"platform:{platform}",
        )
        for platform, n in sorted(enrolled.items())
        if not covered.get(platform)
    ]
    if findings:
        names = ", ".join(f.subject for f in findings)
        return ("fail", f"No compliance policy for {names}", findings)
    return (
        "pass",
        f"{every(len(enrolled), 'platform', start=True)} in use {verb(len(enrolled), 'has', 'have')} a "
        "compliance policy",
        [],
    )


# How Intune names what a personal device runs, and the platform of the policy that would have stopped it. Not Android:
# a phone with a work profile is personal whatever the policy says, once it's set up through Android's own management.
PERSONAL = {"windows": "windows", "macos": "mac", "ios": "ios", "ipados": "ios"}


def _personal_since(snap: TenantSnapshot, now: datetime):
    """The answer once the default policy blocks personal devices: whether one was enrolled since."""
    summary = "The default policy blocks personal devices"
    managed, _ = _managed_devices(snap)
    if managed is None:
        return ("pass", summary + happened.alone("no enrolled devices to compare it with"), [])
    other = [p for p in enrolment.policies(snap) if not p.get("default")]
    may = {label for p in other for label in enrolment.personal_allowed(p["platforms"])}
    found, findings = happened.Compared(noun="device"), []
    for d in managed:
        platform = PERSONAL.get(str(d.get("operatingSystem") or "").lower())
        enrolled = devices.parse_ts(d.get("enrolledDateTime"))
        recent = enrolled is not None and (now - enrolled).days < happened.DAYS
        if not platform or not recent or not devices.is_personal(d) or enrolment.PLATFORMS[platform] in may:
            continue  # or somebody's own group may enrol one

        def blocks(then: TenantSnapshot, platform: str = platform) -> bool:
            default = enrolment.default_policy(then)
            return bool(default) and enrolment.PLATFORMS[platform] not in enrolment.personal_allowed(
                default["platforms"]
            )

        device = happened.Person(_device_label(d), d["_id"], 1, d["enrolledDateTime"])
        found.add(device, happened.Then.of(snap, enrolment.COLLECTOR).was(enrolled, blocks))
        if device in found.past:
            detail = f"Enrolled on {day(device.last)} and shown as personal, though the default policy blocks them"
            findings.append(Finding("low", device.label, detail, device.uid, seen=True))
    if findings:
        n = len(findings)
        return (
            "fail",
            f"{summary}, but {plural(n, 'device')} enrolled since and {verb(n, 'is', 'are')} shown as personal",
            findings,
            "Open each device in Intune (Devices > All devices > Properties). If it belongs to the organisation, "
            "change its ownership to Corporate. If it's somebody's own, find out how it was enrolled, then retire it."
            + SEEN_CLOSES,
        )
    return ("pass", summary + found.backed("no computer or iPhone has been enrolled as personal", "enrolled"), [])


@rule(
    "personal_enrolment",
    "Personal devices can't enrol by default",
    "Anyone can enrol a personal device",
    "Devices",
    "Block personally owned devices for every platform in Intune's default policy (Devices > Enrollment > Device "
    "platform restriction). If some people should enrol their own phone, give their group a policy that "
    "allows it, or protect company data on personal phones with app protection policies instead, which need no "
    "enrolment.",
    needs=("intune",),
    revised="2.22",
)
def personal_enrolment(snap: TenantSnapshot, now: datetime):
    status = enrolment.status(snap)
    if status is None:
        return _unavailable("Enrolment restrictions haven't been collected yet")
    part = status.get(enrolment.RESTRICTIONS)
    if part == "waiting":
        return _unavailable(f"Waiting for {enrolment.PERMISSION} to be approved")
    if part == "unavailable":
        return _unavailable("The tenant has no Intune licence, or Intune isn't readable")
    if part != "read":
        return _unavailable("Enrolment restrictions couldn't be read")
    default = enrolment.default_policy(snap)
    if default is None:
        return _unavailable("Microsoft didn't give the default enrolment restriction")
    allowed = enrolment.personal_allowed(default["platforms"])
    if not allowed:
        return _personal_since(snap, now)
    return (
        "fail",
        f"Anyone can enrol a personal device on {plural(len(allowed), 'platform')}",
        [Finding("low", "Tenant", f"The default policy allows personal devices on {', '.join(allowed)}")],
    )
