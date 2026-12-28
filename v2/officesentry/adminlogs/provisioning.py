"""Entra's provisioning log: the accounts it creates, updates and removes in a client's other systems by itself.

https://learn.microsoft.com/graph/api/resources/provisioningobjectsummary

Kept: every account or group created, switched off or removed, every one that failed, and each person left out. An
update that worked, and a skip because nothing had changed, are most of the log and answer nothing, so they aren't.

A record holds the whole account it wrote (names, phone numbers, home addresses). So nothing is kept of it but who it
was for, which app, and the names of the attributes. Why it failed is kept as Microsoft's code only: the sentences
beside a code repeat the account's values.
"""

from __future__ import annotations

from ..devices import parse_ts
from .entries import APP, FAILED, MICROSOFT, NOT_KNOWN, PERSON, SKIPPED, WORKED, Entry, changed, code, name

ID_MOST = 128
KEPT = frozenset({"create", "delete", "stageddelete", "disable"})  # by ``provisioningAction``
NOTHING_NEW = frozenset({"redundantexport"})  # a skip because the other system has it all already
_RESULTS = {"success": WORKED, "warning": WORKED, "failure": FAILED, "skipped": SKIPPED}
_KINDS = {"user": PERSON, "application": APP, "system": MICROSOFT}


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _skipped_for(record: dict) -> str:
    """Why somebody was left out, which Microsoft only says among a step's details."""
    for step in _list(record.get("provisioningSteps")):
        for key, value in _dict(step.get("details")).items():
            if str(key).lower() == "skipreason" and (said := code(value)):
                return said
    return ""


def _person(identity: dict) -> str:
    details = {str(k).lower(): v for k, v in _dict(identity.get("details")).items()}
    return name(details.get("userprincipalname")) or name(identity.get("displayName"))


def entry(record: dict) -> Entry | None:
    """What's kept of one record, or None for one that isn't."""
    at, rid = parse_ts(record.get("activityDateTime")), record.get("id")
    if at is None or not isinstance(rid, str) or not rid:
        return None
    action = code(record.get("provisioningAction"))
    status = _dict(record.get("provisioningStatusInfo"))
    result = _RESULTS.get(str(status.get("status") or "").strip().lower(), "")
    source, target = _dict(record.get("sourceIdentity")), _dict(record.get("targetIdentity"))
    kind = name(source.get("identityType")) or name(target.get("identityType"))
    why = ""
    if result == FAILED:
        why = code(_dict(status.get("errorInformation")).get("errorCode"))
    elif result == SKIPPED:
        why = _skipped_for(record) or code(_dict(status.get("errorInformation")).get("errorCode"))
        if why.lower() in NOTHING_NEW or kind.lower() != "user":
            return None
    elif result != WORKED or action.lower() not in KEPT:
        return None
    by = _dict(record.get("initiatedBy"))
    names = (p.get("displayName") for p in _list(record.get("modifiedProperties")))
    return Entry(
        rid[:ID_MOST],
        int(at.timestamp()),
        kind,
        action,
        result,
        name(by.get("displayName")),
        _person(source) or _person(target),
        _KINDS.get(str(by.get("initiatorType") or "").strip().lower(), NOT_KNOWN),
        app=name(_dict(record.get("servicePrincipal")).get("displayName"))
        or name(_dict(record.get("targetSystem")).get("displayName")),
        why=why,
        # An attribute can be written as ``emails[type eq "work"].value``.
        changes=changed((n.replace('"', "") for n in names if isinstance(n, str)), lambda said: None),
    )


def same(e: Entry) -> tuple | None:
    """What makes a failure or a skip the same one as before. Entra tries again every 40 minutes, and once a month says
    as much. None for what worked, which only happens once."""
    if e.result == WORKED:
        return None
    return (f"{e.at:%Y-%m}", e.target.lower(), e.app.lower(), e.action.lower(), e.result, e.why)
