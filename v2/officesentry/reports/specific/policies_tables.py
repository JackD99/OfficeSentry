"""Rows for the report library's reports on Intune policies: every policy of every kind in one list, each group it's
given to, what compliance policies ask for on each platform, settings more than one profile sets, the kinds of
protection nobody set up, and what app protection policies let through.

Intune policies has a table for each kind of policy. These read the same policies through the same functions, so a
policy has the same kind, platform and people wherever it's shown. Nothing here calls Microsoft.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from ... import devices, intune
from ...snapshot import TenantSnapshot
from ...text import plural
from ...values import as_text
from ..data_reports import DataReport, Section
from ..intune_policies import (
    NO_INTUNE,
    NOT_COLLECTED,
    TEMPLATE_FAMILIES,
    _firewall,
    _number,
    assigned_to,
    type_label,
)
from ..registry import source

ACCESS = "reports.devices"
EVERY, GIVEN, GROUPS = "Every policy", "Who each policy goes to", "Groups policies go to"
ASKED, TWICE = "What compliance asks for", "Settings set more than once"
KINDS, GAPS, CUSTOM = "Kinds of protection", "Gaps in app protection", "Settings written by hand"
NOT_KNOWN, NOT_READ = "Not known", "Not read"

COMPLIANCE, RING, PROFILE = "Compliance policy", "Update ring", "Configuration profile"
APP_PROTECTION = "App protection"
PART_NAMES = {
    "compliance": "Compliance policies",
    "configuration": "Configuration profiles and update rings",
    "settings": "Endpoint security and settings catalog policies",
    "app_protection": "App protection policies",
}
FILLED, EMPTY, DELETED = "Has members", "Empty", "Deleted"
GIVEN_TO, LEFT_OUT = "Gets it", "Left out"


class Reading:
    """The client's policies, of every kind, and the groups they go to."""

    def __init__(self, snap: TenantSnapshot):
        self.snap, self.parts = snap, intune.parts(snap)
        self.names: dict[str, str] | None = None
        self.members: dict[str, int] = {}
        for collector in ("group_nesting", "groups"):
            for g in (found := snap.objects(collector, "group")) or []:
                if g.get("displayName"):
                    self.names = self.names or {}
                    self.names[g["_id"]] = g["displayName"]
                if isinstance(g.get("memberCount"), int):
                    self.members[g["_id"]] = g["memberCount"]
            if found is not None:
                self.names = self.names or {}
        self.policies = [
            *(self._one(p, COMPLIANCE, [intune.type_platform(p.get("type"))]) for p in self._of("compliance_policy")),
            *(
                self._one(p, RING if intune.is_update_ring(p) else PROFILE, [intune.type_platform(p.get("type"))])
                for p in self._of("configuration_profile")
            ),
            *(
                self._one(p, catalog_kind(p), intune.catalog_platforms(p.get("platforms")))
                for p in self._of("settings_policy")
            ),
            *(
                self._one(p, APP_PROTECTION, [intune.IOS if p.get("platform") == "iOS" else intune.ANDROID])
                for p in self._of("app_protection")
            ),
        ]
        self.policies.sort(key=lambda p: (as_text(p["name"]).lower(), p["sort"]))

    def _of(self, kind: str) -> list[dict]:
        return intune.policies(self.snap, kind)

    @staticmethod
    def _one(policy: dict, sort: str, platforms: list[str]) -> dict:
        return {**policy, "name": as_text(policy.get("name")) or "Unnamed policy", "sort": sort, "on": platforms}

    def group(self, id_: str | None) -> tuple[str, str]:
        """A group's name, and whether anybody is in it."""
        if self.names is None:
            return "A group", NOT_KNOWN
        if id_ not in self.names:
            return "A deleted group", DELETED
        count = self.members.get(id_)
        return self.names[id_], NOT_KNOWN if count is None else FILLED if count else EMPTY

    def goes_to(self, policy: dict) -> list[str] | str:
        if self.names is None and any(a.get("groupId") for a in targets(policy) or []):
            return NOT_READ
        return assigned_to(policy, self.names or {})


def catalog_kind(policy: dict) -> str:
    family = as_text(policy.get("templateFamily"))
    return TEMPLATE_FAMILIES.get(family) or as_text(policy.get("templateName")) or "Settings catalog"


def targets(policy: dict) -> list[dict] | None:
    """Who a policy is given to and who is left out. None when Microsoft's list of policies doesn't say."""
    found = policy.get("assignments")
    return [a for a in found if isinstance(a, dict)] if isinstance(found, list) else None


def _every(r: Reading) -> Section:
    table = Section(
        EVERY,
        ["Policy", "Kind", "Platform", "Goes to", "In use", "Reaches somebody", "Last changed", "Created"]
        + ["Leaves out a group", "Uses a filter", "Others with its name", "Type"],
        intro="Compliance, configuration, update, endpoint security and app protection policies in one list. Microsoft "
        "doesn't say here who gets an endpoint security or settings catalog policy, only whether anybody does.",
        empty="No Intune policies.",
        optional=("Created", "Leaves out a group", "Uses a filter", "Others with its name", "Type"),
        about=("Policy", "Kind", "Platform"),
    )
    names = Counter(p["name"].strip().lower() for p in r.policies)
    for p in r.policies:
        given, on = targets(p), intune.assigned(p)
        to = [a for a in given or [] if a.get("kind") != "exclude"]
        states = [r.group(a.get("groupId"))[1] if a.get("kind") == "group" else FILLED for a in to]
        reaches = (
            "No" if not on or (states and set(states) <= {EMPTY, DELETED}) else "Yes" if FILLED in states else NOT_KNOWN
        )
        table.add(
            [
                p["name"],
                p["sort"],
                p["on"],
                r.goes_to(p),
                on,
                reaches,
                as_text(p.get("lastModifiedDateTime"))[:10],
                as_text(p.get("createdDateTime"))[:10],
                NOT_READ if given is None else any(a.get("kind") == "exclude" for a in given),
                NOT_READ if given is None else any(a.get("filter") for a in given),
                names[p["name"].strip().lower()] - 1,
                type_label(p.get("type")) if p["sort"] == PROFILE else p["sort"],
            ],
            "medium" if on and reaches == "No" else "low" if not on else None,
            key=p["_id"],
        )
    return table


def _given(r: Reading) -> tuple[Section, Section]:
    table = Section(
        GIVEN,
        ["Policy", "Group", "Gets it or left out", "Kind", "Platform", "Members", "Group state", "Filter"],
        intro="A row for each group, or for everybody. Endpoint security and settings catalog policies aren't here, "
        "because Microsoft's list of them doesn't say who gets them.",
        empty="No policy is given to anybody.",
        optional=("Filter",),
        about=("Policy", "Group", "Kind", "Platform"),
    )
    groups = Section(
        GROUPS,
        ["Group", "Policies it gets", "Policies it's left out of", "Members", "Group state", "Policies"],
        intro="Look here before you delete a group or change who's in it.",
        empty="No policy is given to a group.",
        optional=("Policies",),
        about=("Group",),
    )
    held: dict[str, list[tuple[dict, bool]]] = defaultdict(list)
    for p in r.policies:
        for n, a in enumerate(targets(p) or []):
            out, id_ = a.get("kind") == "exclude", a.get("groupId")
            whole = {"all_devices": "All devices", "all_users": "All users"}.get(a.get("kind"))
            name, state = (whole, "Everybody") if whole else r.group(id_)
            if not whole and id_:
                held[id_].append((p, out))
            table.add(
                [
                    p["name"],
                    name,
                    LEFT_OUT if out else GIVEN_TO,
                    p["sort"],
                    p["on"],
                    "" if whole else r.members.get(id_, NOT_KNOWN if state != DELETED else ""),
                    state,
                    {"include": "Only those that match", "exclude": "All but those that match"}.get(
                        a.get("filter"), ""
                    ),
                ],
                "medium" if state == DELETED else "low" if state == EMPTY else None,
                key=f"{p['_id']}:{n}",
            )
    for id_, of in sorted(held.items(), key=lambda i: (-len(i[1]), r.group(i[0])[0].lower())):
        name, state = r.group(id_)
        groups.add(
            [
                name,
                sum(not out for _, out in of),
                sum(out for _, out in of),
                r.members.get(id_, NOT_KNOWN if state != DELETED else ""),
                state,
                sorted({p["name"] for p, _ in of}),
            ],
            "medium" if state == DELETED else "low" if state == EMPTY else None,
            key=id_,
        )
    return table, groups


# -- What compliance policies ask for --------------------------------------------------------------

_W, _M, _I, _A = intune.WINDOWS, intune.MACOS, intune.IOS, intune.ANDROID
# What a policy can ask for, the platforms Intune offers it on, and the settings that ask for it.
REQUIREMENTS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("Password", (_W, _M, _I, _A), ("passwordRequired", "passcodeRequired")),
    ("Encryption", (_W, _M, _A), ("bitLockerEnabled", "storageRequireEncryption")),
    ("Oldest version allowed", (_W, _M, _I, _A), ("osMinimumVersion",)),
    ("Firewall", (_W, _M), ("activeFirewallRequired", "firewallEnabled")),
    ("Antivirus", (_W,), ("antivirusRequired", "defenderEnabled")),
    ("Real-time protection", (_W,), ("rtpEnabled",)),
    ("Secure Boot", (_W,), ("secureBootEnabled",)),
    ("TPM chip", (_W,), ("tpmRequired",)),
    ("Not jailbroken or rooted", (_I, _A), ("securityBlockJailbrokenDevices",)),
    ("Threat level from Defender", (_W, _M, _I, _A), ("deviceThreatProtectionEnabled",)),
    ("System Integrity Protection", (_M,), ("systemIntegrityProtectionEnabled",)),
    ("Oldest security patch allowed", (_A,), ("minAndroidSecurityPatchLevel",)),
)


def _asked(r: Reading) -> Section | None:
    if r.parts.get("compliance") != "read":
        return None
    table = Section(
        ASKED,
        ["Requirement", "Platform", "Asked for", "Policies that ask", "Policies that don't", "Devices", "Value"],
        intro="Each thing a compliance policy can ask for, by platform. Only policies given to somebody count.",
        empty="No devices are enrolled and no compliance policy is in use.",
        optional=("Value",),
        drifts=("Devices",),
    )
    managed = devices.objects(r.snap, "managed_device")
    enrolled = Counter(intune.device_platform(d) for d in managed or [])
    used = [p for p in r.policies if p["sort"] == COMPLIANCE and intune.assigned(p)]
    for what, platforms, keys in REQUIREMENTS:
        for platform in platforms:
            here = [p for p in used if platform in p["on"]]
            if not here and not enrolled[platform]:
                continue
            asks = [p for p in here if any(intune.settings(p).get(k) for k in keys)]
            values = {v for p in asks for k in keys if isinstance(v := intune.settings(p).get(k), str)}
            if what == "Password":
                lengths = (
                    _number(intune.settings(p).get("passwordMinimumLength"))
                    or _number(intune.settings(p).get("passcodeMinimumLength"))
                    for p in asks
                )
                values = {f"{n}+ characters" for n in lengths if n}
            table.add(
                [
                    what,
                    platform,
                    "Yes" if asks and len(asks) == len(here) else "By some policies" if asks else "No",
                    len(asks),
                    len(here) - len(asks),
                    NOT_KNOWN if managed is None else enrolled[platform],
                    sorted(values),
                ],
                "low" if not asks and enrolled[platform] else None,
            )
    return table


# -- Settings two profiles both set ----------------------------------------------------------------

SETTINGS = {
    "bitLockerEncryptDevice": "BitLocker",
    "fileVaultEnabled": "FileVault",
    "firewallEnabled": "Firewall",
    "firewallProfileDomain": "Firewall on work networks",
    "firewallProfilePrivate": "Firewall on private networks",
    "firewallProfilePublic": "Firewall on public networks",
    "gatekeeperAllowedAppSource": "Where apps may come from",
    "smartScreenEnableInShell": "SmartScreen",
    "deviceGuardEnableVirtualizationBasedSecurity": "Virtualization-based security",
    "defenderRequireRealTimeMonitoring": "Defender real-time protection",
    "storageBlockRemovableStorage": "Block USB storage",
    "passwordRequired": "Password",
    "passwordMinimumLength": "Password length",
    "passwordMinutesOfInactivityBeforeScreenTimeout": "Minutes until the screen locks",
    "passcodeRequired": "Passcode",
    "passcodeMinimumLength": "Passcode length",
    "passcodeMinutesOfInactivityBeforeScreenTimeout": "Minutes until the screen locks",
    "desiredOsVersion": "Version to install",
    "enforcedSoftwareUpdateDelayInDays": "Days updates are held back",
}
_WORDS = {
    "allowed": "On",
    "blocked": "Off",
    "macAppStore": "App Store only",
    "macAppStoreAndIdentifiedDevelopers": "App Store and known developers",
    "anywhere": "Anywhere",
}


def _value(value) -> str:
    if isinstance(value, bool):
        return "On" if value else "Off"
    return _WORDS.get(value, as_text(value))


def _twice(r: Reading) -> Section | None:
    if r.parts.get("configuration") != "read":
        return None
    table = Section(
        TWICE,
        ["Setting", "Platform", "They disagree", "Same people", "Profiles", "What each says"],
        intro="Settings more than one profile in use sets. When they disagree and a device gets both, Intune reports a "
        "conflict and the device may get neither. Endpoint security and settings catalog policies aren't compared, "
        "because their settings aren't read.",
        empty="No setting is set by more than one profile.",
    )
    held: dict[tuple[str, str], list[tuple[dict, object]]] = defaultdict(list)
    for p in r.policies:
        if p["sort"] != PROFILE or not intune.assigned(p):
            continue
        for key, value in intune.settings(p).items():
            if key in SETTINGS and value not in ("notConfigured", "", None):
                held[SETTINGS[key], p["on"][0]].append((p, value))
    for (setting, platform), of in sorted(held.items()):
        if len(of) < 2:
            continue
        differ = len({_value(v) for _, v in of}) > 1
        table.add(
            [
                setting,
                platform,
                differ,
                _meet([p for p, _ in of]),
                len(of),
                [f"{p['name']}: {_value(v)}" for p, v in of],
            ],
            "medium" if differ else None,
        )
    table.worst_first()
    return table


def _meet(policies: list[dict]) -> str:
    """Whether two of these can be told to reach one device: a group in common, or one that goes to everybody."""
    groups: Counter[str] = Counter()
    for p in policies:
        to = [a for a in targets(p) or [] if a.get("kind") != "exclude"]
        if any(a.get("kind") in ("all_devices", "all_users") for a in to):
            return "Yes"
        groups.update({a.get("groupId") for a in to})
    return "Yes" if any(n > 1 for n in groups.values()) else "Maybe"


# -- Kinds of protection ---------------------------------------------------------------------------

PROTECTIONS = {
    "Antivirus": "Sets how Microsoft Defender Antivirus scans, and stops people turning it off",
    "Disk encryption": "Turns on BitLocker or FileVault, so a stolen computer gives nothing up",
    "Firewall": "Keeps the firewall on and decides what gets through",
    "Attack surface reduction": "Stops Office files, scripts and USB sticks doing what malware does",
    "Endpoint detection and response": "Connects computers to Defender for Endpoint",
    "Account protection": "Sets Windows Hello, Credential Guard and who is a local admin",
    "App control": "Lets only approved apps run",
    "Privilege management": "Lets people do one admin task without being a local admin",
    "Security baseline": "Microsoft's recommended settings, in one policy",
}


def _kinds(r: Reading) -> Section | None:
    if r.parts.get("settings") != "read" or r.parts.get("configuration") != "read":
        return None
    table = Section(
        KINDS,
        ["Protection", "Set up", "Policies", "In use", "Older profiles that do it", "What it does"],
        intro="The kinds of endpoint security policy Intune has. Older profiles are configuration profiles in use that "
        "turn on the same thing. Something else, such as Group Policy or another product, may be doing the job.",
    )
    for kind, does in PROTECTIONS.items():
        own = [p for p in r.policies if p["sort"] == kind]
        used = sum(intune.assigned(p) for p in own)
        older = sum(p["sort"] == PROFILE and intune.assigned(p) and kind in _older(p) for p in r.policies)
        table.add([kind, bool(used or older), len(own), used, older, does], None if used or older else "low")
    return table


def _older(profile: dict) -> set[str]:
    s, found = intune.settings(profile), set()
    if s.get("bitLockerEncryptDevice") or s.get("fileVaultEnabled"):
        found.add("Disk encryption")
    if s.get("firewallEnabled") is True or (_firewall(s) or "").startswith("Firewall on"):
        found.add("Firewall")
    if s.get("defenderRequireRealTimeMonitoring"):
        found.add("Antivirus")
    if profile.get("type") == "windowsDefenderAdvancedThreatProtectionConfiguration":
        found.add("Endpoint detection and response")
    if profile.get("type") == "windowsIdentityProtectionConfiguration":
        found.add("Account protection")
    return found


# -- App protection --------------------------------------------------------------------------------


def _lets(policy: dict) -> list[tuple[str, str, str]]:
    """What an app protection policy leaves open: its name, what that allows, and how much it matters. Only what
    Microsoft said, so a setting it left out isn't a gap."""
    s, found = intune.settings(policy), []
    if s.get("pinRequired") is False:
        found.append(("No PIN", "Anybody holding an unlocked phone can open work apps", "medium"))
    if s.get("allowedOutboundDataTransferDestinations") == "allApps":
        found.append(("Sharing with any app", "Work files can be sent to personal apps", "medium"))
    if s.get("allowedOutboundClipboardSharingLevel") == "allApps":
        found.append(("Copying to any app", "Work text can be pasted into personal apps", "low"))
    if s.get("dataBackupBlocked") is False:
        found.append(("Backups", "Work data can go to a personal iCloud or Google backup", "low"))
    if s.get("saveAsBlocked") is False:
        found.append(("Saving copies", "Work files can be saved outside work storage", "low"))
    if s.get("encryptAppData") is False:
        found.append(("No encryption", "Work data in the app isn't encrypted", "medium"))
    if s.get("printBlocked") is False:
        found.append(("Printing", "Work files can be printed from the phone", None))
    if s.get("screenCaptureBlocked") is False:
        found.append(("Screenshots", "People can take pictures of work data", None))
    return found


def _gaps(r: Reading) -> Section | None:
    if r.parts.get("app_protection") != "read":
        return None
    table = Section(
        GAPS,
        ["Policy", "Leaves open", "What that allows", "Platform", "In use", "Goes to"],
        intro="A row for each thing an app protection policy could stop and doesn't.",
        empty="The app protection policies here leave nothing on our list open."
        if any(p["sort"] == APP_PROTECTION for p in r.policies)
        else "There are no app protection policies, so work data in apps on phones isn't protected at all.",
    )
    for p in r.policies:
        if p["sort"] == APP_PROTECTION:
            for gap, allows, flag in _lets(p):
                table.add(
                    [p["name"], gap, allows, p["on"], intune.assigned(p), r.goes_to(p)], flag, key=f"{p['_id']}:{gap}"
                )
    return table


def _custom(r: Reading) -> Section | None:
    if r.parts.get("configuration") != "read":
        return None
    table = Section(
        CUSTOM,
        ["Policy", "Setting", "Path", "Platform", "Goes to", "In use", "Last changed"],
        intro="What each setting is called and where Windows or Android keeps it, never its value, which can be a "
        "password.",
        empty="No settings are written by hand.",
        about=("Policy", "Setting", "Path"),
    )
    for p in r.policies:
        if p["sort"] != PROFILE or type_label(p.get("type")).partition(" ")[0] != "Custom":
            continue
        kept = p.get("custom")
        apple = {intune.IOS, intune.MACOS} & set(p["on"])
        # Apple's come as one file, which isn't read. One stored before 2.29 has none kept.
        rows = kept or [{"name": "One file, not read" if apple else NOT_READ if kept is None else "Nothing set"}]
        for n, one in enumerate(rows):
            table.add(
                [
                    p["name"],
                    as_text(one.get("name")) or "Unnamed setting",
                    as_text(one.get("path")),
                    p["on"],
                    r.goes_to(p),
                    intune.assigned(p),
                    as_text(p.get("lastModifiedDateTime"))[:10],
                ],
                key=f"{p['_id']}:{n}",
            )
    return table


@source(
    "policy-details",
    "Intune policies in detail",
    "Every policy with who gets it, what's asked for on each platform, and what nobody has set up.",
    ("intune_policies", "devices", "groups", "group_nesting"),
    needs=(ACCESS,),
)
def policy_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = intune.status(snap)
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    if status.get("available") is False:
        out.unavailable = NO_INTUNE
        return
    r = Reading(snap)
    lost = [PART_NAMES[part].lower() for part, state in r.parts.items() if state not in ("read", "unlicensed")]
    if lost:
        out.notes.append(
            f"{plural(len(lost), 'kind')} of policy couldn't be read, so they aren't here: {', '.join(lost)}."
        )
    given, groups = _given(r)
    tables = (_every(r), given, groups, _asked(r), _twice(r), _kinds(r), _gaps(r), _custom(r))
    out.sections = [t for t in tables if t is not None]
