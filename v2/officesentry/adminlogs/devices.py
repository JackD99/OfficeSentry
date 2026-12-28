"""Intune's audit log and Windows 365's, whose records are the same shape.

https://learn.microsoft.com/graph/api/resources/intune-auditing-auditevent
https://learn.microsoft.com/graph/api/resources/cloudpcauditevent

Microsoft lists every property a change touched, with what it was and what it became, and doesn't say which of them it
blanks. A profile holds Wi-Fi and VPN keys, an app its install command, a script its text. So a value is kept only for
the compliance rules in ``RULES``, and only when it's yes, no, a number or a version: nothing else has room for one.
"""

from __future__ import annotations

import re

from ..devices import parse_ts
from .entries import APP, FAILED, MICROSOFT, NOT_KNOWN, PERSON, TARGETS_MOST, WORKED, Entry, changed, name

# What a computer or phone must have to be compliant, by the names the compliance policies' own properties have.
# https://learn.microsoft.com/graph/api/resources/intune-deviceconfig-windows10compliancepolicy and the other systems'
RULES = {
    "passwordrequired": "Password required",
    "passwordblocksimple": "Simple passwords blocked",
    "passwordrequiredtounlockfromidle": "Password needed after idling",
    "passwordminutesofinactivitybeforelock": "Minutes before it locks",
    "passwordexpirationdays": "Days until a password expires",
    "passwordminimumlength": "Shortest password",
    "passwordpreviouspasswordblockcount": "Earlier passwords blocked",
    "passcoderequired": "Passcode required",
    "passcodeblocksimple": "Simple passcodes blocked",
    "passcodeminimumlength": "Shortest passcode",
    "passcodeexpirationdays": "Days until a passcode expires",
    "passcodeminutesofinactivitybeforelock": "Minutes before it locks",
    "bitlockerenabled": "BitLocker required",
    "securebootenabled": "Secure Boot required",
    "codeintegrityenabled": "Code integrity required",
    "storagerequireencryption": "Encryption required",
    "activefirewallrequired": "Firewall required",
    "firewallenabled": "Firewall required",
    "defenderenabled": "Defender required",
    "antivirusrequired": "Antivirus required",
    "antispywarerequired": "Antispyware required",
    "rtpenabled": "Real-time protection required",
    "signatureoutofdate": "Up-to-date signatures required",
    "tpmrequired": "TPM required",
    "systemintegrityprotectionenabled": "System integrity protection required",
    "devicethreatprotectionenabled": "Threat protection required",
    "securityblockjailbrokendevices": "Jailbroken or rooted devices blocked",
    "securitypreventinstallappsfromunknownsources": "Apps from unknown sources blocked",
    "securitydisableusbdebugging": "USB debugging blocked",
    "managedemailprofilerequired": "Managed email required",
    "osminimumversion": "Oldest system version",
    "osmaximumversion": "Newest system version",
    "mobileosminimumversion": "Oldest phone version",
    "mobileosmaximumversion": "Newest phone version",
    "graceperiodhours": "Hours before it counts as not compliant",
}
ID_MOST = 128
_SAFE = re.compile(r"(?i:true|false)|\d{1,6}(?:\.\d{1,6}){0,3}")
_LAST = re.compile(r"[^.\[\]]+(?=[^A-Za-z]*$)")
# Who Microsoft says did it, by the kinds in its own list.
# https://learn.microsoft.com/intune/governance/integrate-azure-monitor#audit-log-properties
_KINDS = {
    "itpro": PERSON,
    "iw": PERSON,
    "partner": PERSON,
    "guestuser": PERSON,
    "application": APP,
    "system": MICROSOFT,
}


def rule(setting: str) -> str:
    """The compliance rule a property is, in words, or ""."""
    last = _LAST.search(setting)
    return RULES.get(last.group().strip().lower(), "") if last else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _by(actor: dict) -> tuple[str, str]:
    kind = _KINDS.get(str(actor.get("auditActorType") or actor.get("type") or "").strip().lower())
    person = name(actor.get("userPrincipalName"))
    app = name(actor.get("applicationDisplayName")) or name(actor.get("servicePrincipalName"))
    if person:
        return person, kind if kind in (PERSON, MICROSOFT) else PERSON
    if app:
        return app, kind if kind in (APP, MICROSOFT) else APP
    return "", kind or NOT_KNOWN


def entry(record: dict) -> Entry | None:
    """What's kept of one record, or None for one without a time and an ID."""
    at, rid = parse_ts(record.get("activityDateTime")), record.get("id")
    if at is None or not isinstance(rid, str) or not rid:
        return None
    things = record.get("resources")
    things = [r for r in things if isinstance(r, dict)] if isinstance(things, list) else []
    values: dict[str, tuple[str, str]] = {}
    named: list[str] = []
    for thing in things:
        listed = thing.get("modifiedProperties")
        for p in listed if isinstance(listed, list) else []:
            p = _dict(p)
            said = name(p.get("displayName"))
            old, new = (v.strip() if isinstance(v, str) else "" for v in (p.get("oldValue"), p.get("newValue")))
            if old == new and old:  # sent beside what changed
                continue
            named.append(said)
            if rule(said) and all(not v or _SAFE.fullmatch(v) for v in (old, new)):
                values.setdefault(said.lower(), (old, new))
    who, by = _by(_dict(record.get("actor")))
    kinds = [name(r.get("auditResourceType")) or name(r.get("type")) for r in things]
    targets = list(dict.fromkeys(t for r in things if (t := name(r.get("displayName")))))[:TARGETS_MOST]
    area = [name(record.get("category")), name(record.get("componentName")), next(filter(None, kinds), "")]
    did = name(record.get("activityType")) or name(record.get("activity")) or name(record.get("displayName"))
    ended = str(record.get("activityResult") or "").strip().lower()
    return Entry(
        rid[:ID_MOST],
        int(at.timestamp()),
        "\n".join(area),
        "\n".join((name(record.get("activityOperationType")), did)),
        WORKED if ended in ("", "success") else FAILED,
        who,
        targets[0] if targets else "",
        by,
        others=tuple(targets[1:]),
        changes=changed(named, lambda said: values.get(said.lower())),
    )
