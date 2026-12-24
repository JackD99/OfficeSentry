"""Compare adjacent policy collections without collapsing reversals."""

import json
import re
from datetime import datetime, timedelta

from .. import coverage
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report

SOURCE = "conditional_access"
# A policy's settings in the words the Entra admin center uses. One that isn't here shows Microsoft's own name for it.
FIELDS = {
    "displayName": "Name",
    "state": "State",
    "conditions.users.includeUsers": "Users included",
    "conditions.users.excludeUsers": "Users excluded",
    "conditions.users.includeGroups": "Groups included",
    "conditions.users.excludeGroups": "Groups excluded",
    "conditions.users.includeRoles": "Roles included",
    "conditions.users.excludeRoles": "Roles excluded",
    "conditions.users.includeGuestsOrExternalUsers": "Guests and external users included",
    "conditions.users.excludeGuestsOrExternalUsers": "Guests and external users excluded",
    "conditions.applications.includeApplications": "Apps included",
    "conditions.applications.excludeApplications": "Apps excluded",
    "conditions.applications.includeUserActions": "User actions",
    "conditions.applications.includeAuthenticationContextClassReferences": "Authentication contexts",
    "conditions.applications.applicationFilter": "App filter",
    "conditions.clientAppTypes": "Client apps",
    "conditions.platforms": "Device platforms",
    "conditions.platforms.includePlatforms": "Device platforms included",
    "conditions.platforms.excludePlatforms": "Device platforms excluded",
    "conditions.locations": "Locations",
    "conditions.locations.includeLocations": "Locations included",
    "conditions.locations.excludeLocations": "Locations excluded",
    "conditions.devices": "Device filter",
    "conditions.devices.deviceFilter": "Device filter",
    "conditions.devices.deviceFilter.mode": "Device filter mode",
    "conditions.devices.deviceFilter.rule": "Device filter rule",
    "conditions.signInRiskLevels": "Sign-in risk",
    "conditions.userRiskLevels": "User risk",
    "conditions.servicePrincipalRiskLevels": "Service principal risk",
    "conditions.insiderRiskLevels": "Insider risk",
    "conditions.authenticationFlows": "Authentication flows",
    "conditions.clientApplications": "Workload identities",
    "grantControls": "Grant controls",
    "grantControls.builtInControls": "Grant controls",
    "grantControls.operator": "Grant controls needed (AND is all, OR is any one)",
    "grantControls.authenticationStrength": "Authentication strength",
    "grantControls.termsOfUse": "Terms of use",
    "grantControls.customAuthenticationFactors": "Custom controls",
    "sessionControls": "Session controls",
    "sessionControls.signInFrequency": "Sign-in frequency",
    "sessionControls.persistentBrowser": "Persistent browser session",
    "sessionControls.applicationEnforcedRestrictions": "App enforced restrictions",
    "sessionControls.cloudAppSecurity": "Conditional Access App Control",
    "sessionControls.continuousAccessEvaluation": "Continuous access evaluation",
    "sessionControls.disableResilienceDefaults": "Resilience defaults off",
}
STATES = {"enabled": "On", "disabled": "Off", "enabledForReportingButNotEnforced": "Report-only"}

IGNORE = {"_id", "id", "createdDateTime", "modifiedDateTime", "@odata.context", "@odata.etag"}


def _normal(value):
    # Graph can return membership lists and grant controls in different orders.
    if isinstance(value, list):
        return sorted((_normal(item) for item in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items() if v is not None}
    return value


def _fields(before, after, prefix=""):
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        path = prefix + name
        if isinstance(old, dict) and isinstance(new, dict):
            yield from _fields(old, new, path + ".")
        else:
            yield path, old, new


def _label(path: str) -> str:
    """A setting in words. One this list doesn't have goes by the nearest it's part of: "Sign-in frequency: value"."""
    known, rest = path, []
    while known not in FIELDS and "." in known:
        known, _, last = known.rpartition(".")
        rest.insert(0, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", last).lower())
    return f"{FIELDS[known]} ({' '.join(rest)})" if known in FIELDS and rest else FIELDS.get(known, path)


def _show(value, field="", names=None):
    if value is None:
        return "Not set"
    if field == "state":
        return STATES.get(value, value)
    if isinstance(value, str):
        return (names or {}).get(value, value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return ", ".join((names or {}).get(v, v) for v in value) or "None"
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _names(snap: TenantSnapshot) -> dict[str, str]:
    """What the IDs in a policy stand for, as far as the latest collections know: people, groups and roles."""
    found = coverage.directory(snap)
    names = {**found.names, **found.role_names} if found else {}
    for collector, kind in (("groups", "group"), (SOURCE, "ca_group"), (SOURCE, "named_location")):
        names |= {o["_id"]: o.get("displayName") for o in snap.objects(collector, kind) or []}
    return {k: v for k, v in names.items() if isinstance(v, str) and v}


def _runs(snap, now):
    # Keep failed and pruned runs in sequence. Filtering them out would bridge a gap.
    from .. import state_history

    # A live snapshot can include a run completed after the report clock was
    # captured. Keep that baseline, but never cross a historical cutoff.
    latest = snap.runs.get(SOURCE)
    finished = parse_ts(latest["finished_at"]) if latest else None
    end = parse_ts(snap.as_of) or max(now, finished or now)
    return snap.conn.execute(
        f"SELECT id, finished_at, status, truncated, {state_history.READABLE} AS readable "
        "FROM runs WHERE tenant_id = ? AND collector = ? AND finished_at BETWEEN ? AND ? "
        "ORDER BY finished_at, id",
        (
            snap.tenant["id"],
            SOURCE,
            (end - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )


def _policies(snap, run):
    from .. import state_history

    if run["status"] not in ("succeeded", "partial") or run["truncated"] or not run["readable"]:
        return None
    total = snap.conn.execute(
        "SELECT value FROM metrics WHERE tenant_id=? AND run_id=? AND key='ca.policies_total'",
        (snap.tenant["id"], run["id"]),
    ).fetchone()
    policies = state_history.objects_of(snap.conn, run["id"], "ca_policy")
    # A licence skip writes empty objects too. Only a confirmed total of zero proves an empty inventory.
    if (not total and (not policies or run["status"] == "partial")) or (total and total["value"] != len(policies)):
        return None
    return {p["_id"]: _normal({k: v for k, v in p.items() if k not in IGNORE}) for p in policies}


@report(
    "ca-history",
    "Conditional Access change history",
    "Policy additions, edits and removals between consecutive collections over the last 90 days.",
    (SOURCE,),
    group="identity",
    order=42,
    keywords="ca changes ca history reversal policy changes before after",
    compared=False,
    part_of="conditional-access",
    heading="Change history",
    tables=("Policy changes", "Not compared"),
)
def history(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    changes = Section(
        "Policy changes",
        ["Seen (UTC)", "Policy", "Change", "Field", "Before", "After", "Policy ID"],
        intro="Each row is one policy change. Times are when Office Sentry observed the change.",
        empty="No changes found between comparable collections.",
        compare=False,
        optional=("Policy ID",),
    )
    gaps = Section(
        "Not compared",
        ["Seen (UTC)", "Reason"],
        intro="A complete collection after a gap sets a new baseline.",
        compare=False,
        folded=True,
    )
    names = _names(snap)
    previous = last = None
    seen = False
    for run in _runs(snap, now):
        at = run["finished_at"]
        day = parse_ts(at).date()
        current = _policies(snap, run)
        if current is None:
            gaps.add([at, "Failed, incomplete or unavailable collection"])
        elif last and (day - last).days > 1:
            gaps.add([at, "Missing daily collection"])
        elif previous is not None:
            for key in sorted(current.keys() | previous.keys()):
                old, new = previous.get(key), current.get(key)
                if old == new:
                    continue
                name = (new or old or {}).get("displayName") or key
                if old is None or new is None:
                    changes.add(
                        [
                            at,
                            name,
                            "Added" if old is None else "Removed",
                            FIELDS["state"],
                            _show((old or {}).get("state"), "state"),
                            _show((new or {}).get("state"), "state"),
                            key,
                        ]
                    )
                else:
                    fields = list(_fields(old, new))
                    changes.add(
                        [
                            at,
                            name,
                            "Edited",
                            [_label(f) for f, _, _ in fields],
                            [f"{_label(f)}: {_show(v, f, names)}" for f, v, _ in fields],
                            [f"{_label(f)}: {_show(v, f, names)}" for f, _, v in fields],
                            key,
                        ]
                    )
        seen = True
        previous, last = current, day
    if not seen:
        report.unavailable = "No Conditional Access collections in the last 90 days."
        return
    if gaps.rows:
        n = len(gaps.rows)
        changes.intro += (
            f" {plural(n, 'collection')} in this period couldn't be compared, so a change made around then isn't "
            f"here, and nothing is called removed because of it. See Not compared."
        )
    for table in (changes, gaps):
        table.rows.reverse()
        table.flags.reverse()
        report.sections.append(table)
        foot = "Seen in the last 90 days" if table is changes else "Days without a complete collection to compare"
        report.highlights.append(Highlight(table.title, len(table.rows), foot, rows=Rows(table.title)))
