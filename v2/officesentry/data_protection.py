"""Data loss, labelling and retention rules from Microsoft Purview: what Microsoft's answers look like, the short rows
kept from them, and what those rows mean.

Microsoft documents the commands (Security & Compliance PowerShell, ``Get-DlpCompliancePolicy`` and the rest) but not
what they answer with. A real tenant's alert rules have been read (December 2026), but that tenant had no data loss,
labelling or retention rules, so those are still from the documentation. So everything that knows Microsoft's field
names is in the first half of this module (``dlp_policy`` to ``alert_rule``, one function per command), each
tolerating a value that is missing, a string instead of a list, or a name spelled in another case. When a live answer
differs, that half is the only place to change. The second half reads the stored rows for the two reports that use
them (Data protection, Ready for Copilot); ``collectors/data_protection.py`` does the asking.

Known from Microsoft's documentation, and easy to get wrong:

* a policy's ``Workload`` lists every place it could cover, not the ones it does: only the ``...Location`` fields say;
* a retention policy's locations are only right when asked for with ``DistributionDetail``;
* a policy in test mode stops nothing, and a policy that is on stops nothing unless one of its rules does.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .snapshot import TenantSnapshot

COLLECTOR = "data_protection"
READ, WAITING, UNAVAILABLE, DENIED, FAILED = "read", "waiting", "unavailable", "denied", "failed"
NOT_OFFERED = "not_offered"  # one part refused though the others were read: not a missing approval or role

# Places, in the order the reports list them.
EMAIL, SHAREPOINT, ONEDRIVE, TEAMS, DEVICES, COPILOT = "email", "sharepoint", "onedrive", "teams", "devices", "copilot"
GROUPS, CHANNELS, CHATS, FOLDERS = "groups", "channels", "chats", "folders"
OTHER_PLACES = ("power_bi", "cloud_apps", "file_shares")
PLACES = {
    EMAIL: "Email",
    SHAREPOINT: "SharePoint sites",
    ONEDRIVE: "OneDrive",
    TEAMS: "Teams messages",
    DEVICES: "Computers",
    COPILOT: "Copilot",
    GROUPS: "Microsoft 365 groups",
    CHANNELS: "Teams channel messages",
    CHATS: "Teams chats",
    FOLDERS: "Public folders",
    "power_bi": "Power BI",
    "cloud_apps": "Other cloud apps",
    "file_shares": "File servers",
}
# The copies of a policy's state: on, being tried out, or off.
ON, TESTING, OFF = "on", "testing", "off"
STATES = {ON: "On", TESTING: "Testing only", OFF: "Off"}
NAMES_KEPT = 50  # names stored per list (people, sites, groups); the counts are always complete
COPILOT_APP = "470f2276-e011-4e9d-a6ec-20768be3a4b0"  # the location Microsoft gives Microsoft 365 Copilot


# -- Microsoft's answers ----------------------------------------------------------------------------------------


def _get(row: dict, *names: str):
    """A field by name, whatever case Microsoft wrote it in."""
    for name in names:
        if row.get(name) is not None:
            return row[name]
    low = {k.lower(): v for k, v in row.items() if isinstance(k, str)}
    return next((low[n.lower()] for n in names if low.get(n.lower()) is not None), None)


def _text(value, limit: int = 200) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _yes(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes", "enabled"))


def _no(value) -> bool:
    return value is False or (isinstance(value, str) and value.strip().lower() in ("false", "no", "disabled"))


def _loads(value):
    """A value Microsoft sometimes sends as JSON inside a string."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _list(value) -> list:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _names(value) -> list[str]:
    """The names in a list of people, groups or places, which comes as names or as objects with one."""
    out = []
    for item in _list(value):
        name = _get(item, "DisplayName", "Name", "PrimarySmtpAddress") if isinstance(item, dict) else item
        if _text(name) and _text(name) not in out:
            out.append(_text(name))
    return out


def _all(value) -> bool:
    """Whether a location list is Microsoft's "All"."""
    return any(
        _text(v).lower() == "all"
        for item in _list(value)
        for v in ((_get(item, "Name"), _get(item, "DisplayName")) if isinstance(item, dict) else (item,))
    )


def _guid(row: dict) -> str:
    return _text(_get(row, "Guid", "ImmutableId", "ExchangeObjectId")).lower()


def _name(row: dict) -> str:
    return _text(_get(row, "DisplayName")) or _text(_get(row, "Name")) or "No name"


def place(value, excluded=None, limits=()) -> dict | None:
    """One place a policy covers: ``{"all": True}`` or the names it's limited to. None when it doesn't cover it.
    ``excluded`` are what it leaves out, and ``limits`` other fields that narrow "All" to some people or groups."""
    names = _names(value)
    limited = [n for limit in limits for n in _names(limit)]
    if not names and not limited:
        return None
    everything = _all(value) and not limited
    only = [] if everything else limited or names
    left_out = _names(excluded)
    return {"all": everything, "only": only[:NAMES_KEPT], "count": len(only), "except": left_out[:NAMES_KEPT]}


def _state(row: dict) -> str:
    """Whether a policy is on, being tried out or off, from its mode and its own switch."""
    mode = _text(_get(row, "Mode")).lower()
    if mode in ("disable", "disabled", "pendingdeletion") or _no(_get(row, "Enabled")):
        return OFF
    return TESTING if mode.startswith("test") or mode == "auditandnotify" else ON


def _copilot_place(row: dict) -> dict | None:
    """Whether a data loss policy covers Copilot: its own location in ``Locations``, or its enforcement plane."""
    for item in _list(_loads(_get(row, "Locations"))):
        item = _loads(item)
        if not isinstance(item, dict) or _text(_get(item, "Location")).lower() != COPILOT_APP:
            continue
        who = [i for i in _list(_get(item, "Inclusions")) if isinstance(i, dict)]
        everyone = not who or any(_text(_get(i, "Type")).lower() == "tenant" for i in who)
        some = [] if everyone else [n for i in who if (n := _text(_get(i, "DisplayName", "Name", "Identity")))]
        left_out = [
            n
            for i in _list(_get(item, "Exclusions"))
            if isinstance(i, dict) and (n := _text(_get(i, "DisplayName", "Name", "Identity")))
        ]
        return {"all": everyone, "only": some[:NAMES_KEPT], "count": len(some), "except": left_out[:NAMES_KEPT]}
    if any("copilot" in p.lower() for p in _names(_get(row, "EnforcementPlanes"))):
        return {"all": True, "only": [], "count": 0, "except": []}
    return None


def dlp_policy(row: dict) -> dict:
    """Get-DlpCompliancePolicy. In ``TestWithNotifications`` people see the warning but nothing is stopped."""
    mode = _text(_get(row, "Mode")).lower()
    places = {
        EMAIL: place(
            _get(row, "ExchangeLocation"),
            _get(row, "ExchangeSenderMemberOfException"),
            (_get(row, "ExchangeSenderMemberOf"), _get(row, "ExchangeAdaptiveScopes")),
        ),
        SHAREPOINT: place(
            _get(row, "SharePointLocation"),
            _get(row, "SharePointLocationException"),
            (_get(row, "SharePointAdaptiveScopes"),),
        ),
        ONEDRIVE: place(
            _get(row, "OneDriveLocation"),
            _names(_get(row, "ExceptIfOneDriveSharedBy")) + _names(_get(row, "ExceptIfOneDriveSharedByMemberOf")),
            (
                _get(row, "OneDriveSharedBy"),
                _get(row, "OneDriveSharedByMemberOf"),
                _get(row, "OneDriveAdaptiveScopes"),
            ),
        ),
        TEAMS: place(
            _get(row, "TeamsLocation"), _get(row, "TeamsLocationException"), (_get(row, "TeamsAdaptiveScopes"),)
        ),
        DEVICES: place(
            _get(row, "EndpointDlpLocation"),
            _get(row, "EndpointDlpLocationException"),
            (_get(row, "EndpointDlpAdaptiveScopes"),),
        ),
        COPILOT: _copilot_place(row),
        "power_bi": place(_get(row, "PowerBIDlpLocation"), _get(row, "PowerBIDlpLocationException")),
        "cloud_apps": place(_get(row, "ThirdPartyAppDlpLocation"), _get(row, "ThirdPartyAppDlpLocationException")),
        "file_shares": place(
            _get(row, "OnPremisesScannerDlpLocation"), _get(row, "OnPremisesScannerDlpLocationException")
        ),
    }
    return {
        "name": _name(row),
        "key": _text(_get(row, "Name")),  # what a rule's ParentPolicyName says, even once the policy is renamed
        "guid": _guid(row),
        "state": _state(row),
        "tips": mode == "testwithnotifications",
        "places": {k: v for k, v in places.items() if v},
    }


@dataclass
class _Conditions:
    """What a rule looks for, gathered from either way Microsoft writes conditions."""

    kinds: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    scope: str = ""

    def walk(self, node) -> None:
        node = _loads(node)
        if isinstance(node, list):
            for item in node:
                self.walk(item)
        if not isinstance(node, dict):
            return
        if _text(_get(node, "Operator")).lower() == "not":
            return  # an exception to the rule, not something it looks for
        condition = _text(_get(node, "ConditionName")).lower()
        if condition == "accessscope":
            self.scope = next(iter(_names(_get(node, "Value"))), "")
            return
        nested = False
        for key, value in node.items():
            low = key.lower() if isinstance(key, str) else ""
            if low == "sensitivetypes":
                nested = True
                self._add(self.kinds, value)
            elif low == "labels":
                nested = True
                self._add(self.labels, value)
            elif low in ("condition", "subconditions", "groups") or (low == "value" and condition):
                nested = True
                self.walk(value)
        if not nested and not condition and _get(node, "MinCount", "MinConfidence", "Id", "Name") is not None:
            self._add(self.kinds, [node])  # the short form: a list of the kinds themselves

    @staticmethod
    def _add(into: list[str], value) -> None:
        for name in _names(value):
            if name not in into:
                into.append(name)


def _settings(value) -> dict[str, str]:
    """Pairs Microsoft writes as ``[{"setting": "Print", "value": "Block"}]``, ``[{"Key": ..., "Value": ...}]`` or
    ``["[mandatory, true]"]``, as one dict with lower-case names."""
    out: dict[str, str] = {}
    loaded = _loads(value)
    if isinstance(loaded, dict) and not any(k.lower() in ("setting", "key") for k in loaded if isinstance(k, str)):
        return {str(k).lower(): str(v).strip() for k, v in loaded.items()}
    for item in _list(loaded if loaded is not None else value):
        if isinstance(item, str) and (pair := re.fullmatch(r"\s*\[([^,\]]+),(.*)\]\s*", item, re.DOTALL)):
            out[pair.group(1).strip().lower()] = pair.group(2).strip()
        elif isinstance(item := _loads(item), dict):
            name = _text(_get(item, "Setting", "Key"))
            if name:
                out[name.lower()] = str(_get(item, "Value") or "").strip()
    return out


OUTSIDE, ANYONE_LINKS, EVERYONE = "outside", "anyone", "everyone"
BLOCK_SCOPES = {"peruser": OUTSIDE, "peranonymoususer": ANYONE_LINKS}


def dlp_rule(row: dict) -> dict:
    """Get-DlpComplianceRule: what it looks for and what it does about it."""
    found = _Conditions()
    advanced = _get(row, "AdvancedRule")
    found.walk(advanced if advanced else _get(row, "ContentContainsSensitiveInformation"))
    blocks = None
    if _yes(_get(row, "BlockAccess")):
        blocks = BLOCK_SCOPES.get(_text(_get(row, "BlockAccessScope")).lower(), EVERYONE)
    devices = _settings(_get(row, "EndpointDlpRestrictions"))
    access = _settings(_get(row, "RestrictAccess"))
    scope = _text(_get(row, "AccessScope")) or found.scope
    return {
        "name": _name(row),
        "policy": _text(_get(row, "ParentPolicyName")),
        "policyId": _text(_get(row, "Policy")).lower(),
        "on": not _yes(_get(row, "Disabled")),
        "kinds": found.kinds[:NAMES_KEPT],
        "labels": [v.lower() for v in found.labels[:NAMES_KEPT]],
        "outsideOnly": scope.lower() == "notinorganization",
        "blocks": blocks,
        "encrypts": bool(_text(_get(row, "EncryptRMSTemplate")) or _names(_get(row, "EncryptRMSTemplate"))),
        "quarantines": _yes(_get(row, "Quarantine")),
        "blocksDevices": any(v.lower().startswith("block") for v in devices.values()),
        "blocksCopilot": any(v.lower() == "block" for v in access.values()) or _yes(_get(row, "RestrictWebGrounding")),
        "override": bool(_names(_get(row, "NotifyAllowOverride"))),
        "tells": bool(_names(_get(row, "NotifyUser"))),
        "alerts": bool(_names(_get(row, "GenerateAlert")) or _names(_get(row, "GenerateIncidentReport"))),
        "severity": _text(_get(row, "ReportSeverityLevel")).lower(),
    }


USES = {
    "file": "Files",
    "email": "Emails",
    "teamwork": "Meetings",
    "site": "Sites and groups",
    "unifiedgroup": "Sites and groups",
}


def label(row: dict) -> dict:
    """Get-Label. What a label does is in ``LabelActions``: one piece of JSON for each action."""
    encrypts, marks, extract = False, False, None
    for raw in _list(_get(row, "LabelActions")):
        action = _loads(raw)
        if not isinstance(action, dict):
            continue
        kind, settings = _text(_get(action, "Type")).lower(), _settings(_get(action, "Settings"))
        if settings.get("disabled", "").lower() == "true":
            continue
        if kind == "encrypt" and settings.get("protectiontype", "").lower() != "removeprotection":
            encrypts = True
            rights = _loads(settings.get("rightsdefinitions"))
            given = [_text(_get(r, "Rights"), 1000).upper() for r in _list(rights) if isinstance(r, dict)]
            if any(given):  # Copilot only reads an encrypted file for someone allowed to copy from it
                extract = any({"EXTRACT", "OWNER"} & set(re.split(r"[,\s]+", g)) for g in given)
        elif kind in ("applycontentmarking", "applywatermarking"):
            marks = True
    raw_uses = _get(row, "ContentType")
    uses = re.split(r"[,;]\s*", raw_uses) if isinstance(raw_uses, str) else _names(raw_uses)
    priority = _get(row, "Priority")
    return {
        "name": _name(row),
        "key": _text(_get(row, "Name")),
        "guid": _guid(row),
        "immutableId": _text(_get(row, "ImmutableId")).lower(),
        "parent": _text(_get(row, "ParentId")).lower(),
        "priority": priority if isinstance(priority, int) and not isinstance(priority, bool) else None,
        "on": not _yes(_get(row, "Disabled")),
        "uses": list(dict.fromkeys(USES[u.strip().lower()] for u in uses if u.strip().lower() in USES)),
        "encrypts": encrypts,
        "marks": marks,
        "copilotReads": extract,
    }


def label_policy(row: dict) -> dict:
    """Get-LabelPolicy: which labels people are given, and whether they have to use one."""
    settings = _settings(_get(row, "Settings"))
    return {
        "name": _name(row),
        "state": _state(row),
        "labels": [v.lower() for v in _names(_get(row, "Labels", "ScopedLabels"))],
        "people": place(_get(row, "ExchangeLocation"), _get(row, "ExchangeLocationException")),
        "groups": place(_get(row, "ModernGroupLocation"), _get(row, "ModernGroupLocationException")),
        "mustLabel": settings.get("mandatory", "").lower() == "true",
        "mustJustify": settings.get("requiredowngradejustification", "").lower() == "true",
        "default": settings.get("defaultlabelid", "").lower(),
    }


def auto_label_policy(row: dict) -> dict:
    """Get-AutoSensitivityLabelPolicy: labels put on by Microsoft rather than by people."""
    places = {
        EMAIL: place(
            _get(row, "ExchangeLocation"),
            _names(_get(row, "ExchangeSenderException")) + _names(_get(row, "ExchangeSenderMemberOfException")),
            (_get(row, "ExchangeSender"), _get(row, "ExchangeSenderMemberOf")),
        ),
        SHAREPOINT: place(_get(row, "SharePointLocation"), _get(row, "SharePointLocationException")),
        ONEDRIVE: place(_get(row, "OneDriveLocation"), _get(row, "OneDriveLocationException")),
    }
    return {
        "name": _name(row),
        "state": _state(row),
        "label": _text(_get(row, "ApplySensitivityLabel")).lower(),
        "labelName": _text(_get(row, "LabelDisplayName")),
        "places": {k: v for k, v in places.items() if v},
    }


# A policy that finds its people and sites by rule (an adaptive scope) says where it applies in ``Applications``.
APPLICATIONS = {
    "user:exchange": EMAIL,
    "user:onedriveforbusiness": ONEDRIVE,
    "user:onedrive": ONEDRIVE,
    "user:microsoftteams": CHATS,
    "site:sharepoint": SHAREPOINT,
    "group:exchange": GROUPS,
    "group:sharepoint": GROUPS,
    "group:microsoftteams": CHANNELS,
}


def _applications(value) -> list[str]:
    found = []
    for item in _names(value):
        who, _, apps = item.partition(":")
        for app in apps.split(","):
            where = APPLICATIONS.get(f"{who.strip()}:{app.strip()}".lower())
            if where and where not in found:
                found.append(where)
    return found


def retention_policy(row: dict) -> dict:
    """Get-RetentionCompliancePolicy, asked with ``DistributionDetail``: its locations are wrong without it."""
    places = {
        where: place(_get(row, f"{name}Location"), _get(row, f"{name}LocationException"))
        for where, name in (
            (EMAIL, "Exchange"),
            (SHAREPOINT, "SharePoint"),
            (ONEDRIVE, "OneDrive"),
            (GROUPS, "ModernGroup"),
            (CHANNELS, "TeamsChannel"),
            (CHATS, "TeamsChat"),
            (FOLDERS, "PublicFolder"),
        )
    }
    scopes = _names(_get(row, "AdaptiveScopeLocation")) or _names(_get(row, "DynamicScopeLocation"))
    known = True
    if scopes:
        where = _applications(_get(row, "Applications"))
        known = bool(where)
        for w in where:
            places[w] = places.get(w) or {
                "all": False,
                "only": scopes[:NAMES_KEPT],
                "count": len(scopes),
                "except": [],
            }
    return {
        "name": _name(row),
        "key": _text(_get(row, "Name")),
        "guid": _guid(row),
        "state": _state(row),
        "locked": _yes(_get(row, "RestrictiveRetention")),
        "scopes": scopes[:NAMES_KEPT],
        "placesKnown": known,  # False: it finds its people or sites by rule, and Microsoft didn't say where
        "places": {k: v for k, v in places.items() if v},
    }


KEEP, DELETE, KEEP_DELETE = "keep", "delete", "keep_delete"
ACTIONS = {"keep": KEEP, "delete": DELETE, "keepanddelete": KEEP_DELETE}
FOREVER = -1


def _days(value) -> int | None:
    """A period in days, ``FOREVER`` for Microsoft's "Unlimited", or None when it isn't given."""
    if isinstance(value, dict):
        value = FOREVER if _yes(_get(value, "IsUnlimited")) else _get(value, "Value")
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip().lower()
    if text in ("unlimited", "-1"):
        return FOREVER
    return int(text) if text.isdigit() else None


def _since(value) -> str:
    text = _text(value).lower()
    return "changed" if text.startswith("modif") else "created" if text.startswith("creat") else ""


def _tag(value) -> str:
    """A retention label's name where a rule names one, which can come as "<id>,<name>"."""
    text = _text(value)
    first, comma, rest = text.partition(",")
    return rest.strip() if comma and re.fullmatch(r"[0-9a-fA-F-]{36}", first.strip()) else text


def retention_rule(row: dict) -> dict:
    """Get-RetentionComplianceRule: how long a policy keeps things, or which label it hands out or puts on."""
    return {
        "name": _name(row),
        "policy": _text(_get(row, "ParentPolicyName")),
        "policyId": _text(_get(row, "Policy")).lower(),
        "on": not _yes(_get(row, "Disabled")),
        "action": ACTIONS.get(_text(_get(row, "RetentionComplianceAction")).lower(), ""),
        "days": _days(_get(row, "RetentionDuration")),
        "from": _since(_get(row, "ExpirationDateOption")),
        "some": bool(_text(_get(row, "ContentMatchQuery"))),  # only what matches a search, which isn't kept
        "publishes": _tag(_get(row, "PublishComplianceTag")),
        "applies": _tag(_get(row, "ApplyComplianceTag")),
    }


def retention_label(row: dict) -> dict:
    """Get-ComplianceTag."""
    kind = _text(_get(row, "RetentionType")).lower()
    return {
        "name": _name(row),
        "action": ACTIONS.get(_text(_get(row, "RetentionAction")).lower(), ""),
        "days": _days(_get(row, "RetentionDuration")),
        "from": "labelled" if kind.startswith("tagg") else "event" if kind.startswith("event") else _since(kind),
        "record": _yes(_get(row, "IsRecordLabel")),
        "regulatory": _yes(_get(row, "Regulatory")),
    }


def alert_rule(row: dict) -> dict:
    """Get-ProtectionAlert."""
    return {
        "name": _name(row),
        "category": _text(_get(row, "Category")),
        "severity": _text(_get(row, "Severity")).lower(),
        "on": not _yes(_get(row, "Disabled")),
        "tells": _names(_get(row, "NotifyUser"))[:NAMES_KEPT] if not _no(_get(row, "NotificationEnabled")) else [],
        "builtIn": _yes(_get(row, "IsSystemRule")),
    }


# -- What was stored ----------------------------------------------------------------------------------------------


def status(snap: TenantSnapshot) -> dict | None:
    """What the last collection could read: None when it has never run."""
    rows = snap.objects(COLLECTOR, "data_protection_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def was_read(found: dict | None, *parts: str) -> bool:
    """Whether every one of ``parts`` (``collectors/data_protection.PARTS``) was read, so an empty list means none."""
    got = (found or {}).get("parts")
    return isinstance(got, dict) and all(got.get(p) == READ for p in parts)


def rows(snap: TenantSnapshot, kind: str) -> list[dict]:
    """One kind of stored row, worked on as if every field were there and of its own type."""
    out = []
    for r in snap.objects(COLLECTOR, kind) or []:
        if isinstance(r, dict):
            out.append(r | {"name": r["name"] if isinstance(r.get("name"), str) and r["name"] else "No name"})
    return out


def strings(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def places_of(policy: dict) -> dict[str, dict]:
    """The places a stored policy covers, by key of ``PLACES``."""
    found = policy.get("places")
    return {k: v for k, v in found.items() if k in PLACES and isinstance(v, dict)} if isinstance(found, dict) else {}


def rules_of(policy: dict, rules: list[dict]) -> list[dict]:
    """The rules in a policy. A rule names its policy by the name it was made with, or by its ID."""
    guid, key = policy.get("guid"), policy.get("key")
    return [
        r
        for r in rules
        if (guid and guid in (r.get("policyId"), str(r.get("policy") or "").lower()))
        or (key and str(key).lower() in (str(r.get("policy") or "").lower(), r.get("policyId")))
    ]


def stops(rule: dict, where: str) -> bool:
    """Whether a rule that is on stops something in this place, rather than only warning or reporting."""
    if rule.get("on") is not True:
        return False
    if where == DEVICES:
        return rule.get("blocksDevices") is True
    if where == COPILOT:
        return rule.get("blocksCopilot") is True
    mail = where == EMAIL and (rule.get("encrypts") is True or rule.get("quarantines") is True)
    return isinstance(rule.get("blocks"), str) or mail


# What data loss rules amount to in one place, strongest first.
STOPS, STOPS_SOME, REPORTS, TRYING, NONE, NOT_KNOWN = (
    "Stops it",
    "Stops it for some",
    "Warns or reports only",
    "Testing only",
    "Nothing",
    "Not known",
)


def covered(snap: TenantSnapshot, where: str) -> tuple[str, list[str]]:
    """What data loss rules do in a place (one of the words above) and the policies behind it. A policy that is off
    counts for nothing, and so does one that is on with no rule switched on."""
    found = status(snap)
    if not was_read(found, "dlp_policies"):
        return NOT_KNOWN, []
    rules_read = was_read(found, "dlp_rules")
    rules = rows(snap, "dlp_rule")
    by_level: dict[str, list[str]] = {}
    for policy in rows(snap, "dlp_policy"):
        here = places_of(policy).get(where)
        if here is None or policy.get("state") == OFF:
            continue
        mine = rules_of(policy, rules)
        if policy.get("state") == TESTING:
            level = TRYING
        elif not rules_read:
            level = NOT_KNOWN
        elif any(stops(r, where) for r in mine):
            level = STOPS if here.get("all") is True and not here.get("except") else STOPS_SOME
        elif any(r.get("on") is True for r in mine):
            level = REPORTS
        else:
            continue
        by_level.setdefault(level, []).append(policy["name"])
    for level in (STOPS, NOT_KNOWN, STOPS_SOME, REPORTS, TRYING):
        if level in by_level:
            return level, by_level[level]
    return NONE, []


def label_names(snap: TenantSnapshot) -> dict[str, str]:
    """Label names by everything a policy or rule may call them, with a label inside another named after both."""
    labels = rows(snap, "sensitivity_label")
    by_id = {v: r for r in labels for v in (r.get("guid"), r.get("immutableId")) if isinstance(v, str) and v}
    out = {}
    for r in labels:
        parent = by_id.get(r.get("parent")) if isinstance(r.get("parent"), str) else None
        name = f"{parent['name']} / {r['name']}" if parent and parent is not r else r["name"]
        for key in (r.get("guid"), r.get("immutableId"), r.get("key"), r["name"]):
            if isinstance(key, str) and key:
                out.setdefault(key.lower(), name)
    return out


def published(snap: TenantSnapshot) -> dict[str, list[dict]]:
    """The label policies that are on, by the name of each label they give people."""
    names = label_names(snap)
    out: dict[str, list[dict]] = {}
    for policy in rows(snap, "label_policy"):
        if policy.get("state") == OFF:
            continue
        for key in strings(policy.get("labels")):
            if key.lower() in names:
                out.setdefault(names[key.lower()], []).append(policy)
    return out


def period(days) -> str:
    """A retention period as people say it: "7 years", "18 months", "90 days"."""
    if days == FOREVER:
        return "forever"
    if not isinstance(days, int) or isinstance(days, bool) or days <= 0:
        return ""
    for size, one in ((365, "year"), (30, "month")):
        if days % size == 0:
            n = days // size
            return f"{n:,} {one}{'' if n == 1 else 's'}"
    if days > 365 and abs(days / 365.25 - round(days / 365.25)) < 0.01:  # years counted with their leap days
        return f"{round(days / 365.25)} years"
    return f"{days:,} day{'' if days == 1 else 's'}"


def outcome(rule: dict) -> str:
    """What a retention rule or label does, in words: "Kept for 7 years, then deleted"."""
    how_long, action = period(rule.get("days")), rule.get("action")
    if action == DELETE:
        return f"Deleted after {how_long}" if how_long and how_long != "forever" else "Deleted, no period given"
    if action == KEEP_DELETE:
        return f"Kept for {how_long}, then deleted" if how_long else "Kept, then deleted, no period given"
    if action == KEEP:
        return (
            f"Kept {how_long if how_long == 'forever' else f'for {how_long}'}" if how_long else "Kept, no period given"
        )
    return "Not known"


def keeps(rule: dict) -> bool:
    """Whether a retention rule keeps things for a time, rather than only deleting them."""
    return rule.get("on") is True and rule.get("action") in (KEEP, KEEP_DELETE)


@dataclass
class Kept:
    """What retention does in one place."""

    known: bool = True
    everything: list[str] = field(default_factory=list)  # what happens to all of it
    some: list[str] = field(default_factory=list)  # and to part of it (some people or sites, or by label)
    keeps: bool = False  # something here is kept, not only deleted
    policies: list[str] = field(default_factory=list)

    @property
    def words(self) -> list[str]:
        if not self.everything and not self.some:
            return [NONE if self.known else NOT_KNOWN]
        out = list(dict.fromkeys(self.everything)) + [f"{w} (some)" for w in dict.fromkeys(self.some)]
        return out if self.known else [*out, NOT_KNOWN]


def kept(snap: TenantSnapshot, where: str) -> Kept:
    """How long things in a place are kept. A policy that hands people labels keeps nothing by itself: only what
    somebody labels is kept."""
    found = status(snap)
    out = Kept(known=was_read(found, "retention_policies", "retention_rules"))
    rules = rows(snap, "retention_rule")
    for policy in rows(snap, "retention_policy"):
        if policy.get("state") != ON:
            continue
        mine = [r for r in rules_of(policy, rules) if r.get("on") is True and not r.get("publishes")]
        here = places_of(policy).get(where)
        if here is None:
            if policy.get("placesKnown") is False and mine:
                out.known = False
            continue
        for rule in mine:
            part = here.get("all") is not True or here.get("except") or rule.get("some") or rule.get("applies")
            text = f"Labelled {rule['applies']}" if rule.get("applies") else outcome(rule)
            (out.some if part else out.everything).append(text)
            out.keeps = out.keeps or keeps(rule)
            if policy["name"] not in out.policies:
                out.policies.append(policy["name"])
    return out
