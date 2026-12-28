"""Rows for the security and tenant entries that no detail report has as a table: alerts by person, device and kind,
Secure Score by area and day, domains by company, and what several reports know about the same thing."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime

from ... import alert_items, clouds, domain_lookups, domain_names, extra_data
from ... import data_protection as dp
from ... import deadlines as dl
from ... import defender as d
from ... import devices as dv
from ...snapshot import TenantSnapshot
from ...text import plural
from ...times import to_the_minute
from ..data_protection import TOLD, looks_for
from ..data_reports import COMPLIANCE, NOT_CHECKED, DataReport, Link, Section
from ..identity_reports import _level, _num, _roles
from ..monthly_review import _secure_score_points
from ..registry import source
from ..security_alerts import NO_DEFENDER, _link, _outcome
from ..service_health import CATEGORIES, _day, _words

TENANT, IDENTITY, DEVICES = "reports.tenant", "reports.identity", "reports.devices"

# -- Alerts --------------------------------------------------------------------------------------


def _source(alert: dict) -> str:
    return d.SOURCES.get(alert.get("source") or "", d.words(alert.get("source")))


def _severity(rows: Iterable[dict]) -> str:
    worst = min((str(r.get("severity")) for r in rows), key=lambda s: d.SEVERITY_ORDER.get(s, 4))
    return d.SEVERITIES.get(worst, d.words(worst))


def _latest(rows: Iterable[dict], field: str = "created") -> str:
    return max((r[field] for r in rows if isinstance(r.get(field), str)), default="")


def _read(snap: TenantSnapshot, out: DataReport, *parts: str) -> bool:
    """Whether Defender's alerts, or incidents, were read. If not, the report says why and has no tables."""
    if why := clouds.missing(clouds.of(snap.tenant), "security_alerts"):
        out.unavailable = why
        return False
    status = d.status(snap)
    if status is None:
        out.unavailable = "Security alerts haven't been collected yet."
        return False
    states = status.get("parts") if isinstance(status.get("parts"), dict) else {}
    for part in parts:
        if states.get(part) == "waiting":
            out.unavailable = f"Office Sentry can't read {part} until the client approves the new permission."
        elif states.get(part) == "unavailable":
            out.unavailable = NO_DEFENDER
        elif states.get(part) != "read":
            out.unavailable = f"Defender's {part} couldn't be read last time."
        elif status.get(f"{part}_truncated"):
            out.notes.append(f"Only the newest {part} were read, so some are missing here.")
    return not out.unavailable


def _by_name(alerts: list[dict], field: str) -> dict[str, tuple[str, list[dict]]]:
    """The alerts that name each account or device, by its name in lower case, leaving out those about staff's own
    conduct: nobody should be counted for one of those beside people who were attacked."""
    out: dict[str, tuple[str, list[dict]]] = {}
    for a in alerts:
        if d.about_staff(a):
            continue
        for name in dict.fromkeys(n for n in a.get(field) or [] if isinstance(n, str) and n):
            out.setdefault(name.lower(), (name, []))[1].append(a)
    return out


def _worst_first(found: dict[str, tuple[str, list[dict]]]) -> list[tuple[str, str, list[dict], int]]:
    rows = [(key, name, mine, sum(d.alert_open(a) for a in mine)) for key, (name, mine) in found.items()]
    return sorted(rows, key=lambda r: (-r[3], -len(r[2]), r[0]))


NAMED = (
    "From alerts still open and those resolved in the last 30 days. Microsoft's data loss and insider risk alerts are "
    "left out: they're about how staff behave, not who was attacked. At most 10 names are kept for each alert."
)


@source(
    "alert-people",
    "People in security alerts",
    "Everybody Defender's alerts name, with their account and admin roles.",
    ("security_alerts", "users", "admin_roles"),
    needs=(TENANT, IDENTITY),
    staff_only=True,
    dated=False,
)
def alert_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts"):
        return
    users = {str(u.get("userPrincipalName") or "").lower(): u for u in snap.objects("users", "user") or []}
    roles = _roles(snap)
    table = Section(
        "People in alerts",
        ["Account", "Open alerts", "Alerts", "Highest severity", "Latest (UTC)", "Account now", "Admin roles"],
        intro=NAMED,
        empty="No alert names a person.",
        needs=("security_alerts", "users", "admin_roles"),
        unread=(() if snap.has("users") else ("Account now",)) + (() if roles is not None else ("Admin roles",)),
        filter_columns=("Highest severity", "Account now"),
    )
    for key, name, mine, still in _worst_first(_by_name(d.alerts(snap), "users")):
        user = users.get(key)
        held = (roles or {}).get(user["_id"]) if user else None
        if not snap.has("users"):
            now_is = "Not known"
        elif user is None:
            now_is = "Not an account here"  # a computer's own account, or one that's been deleted
        else:
            now_is = "Blocked" if user.get("accountEnabled") is False else "Can sign in"
        table.add(
            [
                name,
                still,
                len(mine),
                _severity(mine),
                to_the_minute(_latest(mine)),
                now_is,
                [*held["active"], *held["eligible"]] if held else ([] if roles is not None else "Not known"),
            ],
            "medium" if still and held else None,
        )
    out.sections = [table]


@source(
    "alert-devices",
    "Devices in security alerts",
    "Every device Defender's alerts name, with what Intune knows about it.",
    ("security_alerts", "devices"),
    needs=(TENANT, DEVICES),
    staff_only=True,
    dated=False,
)
def alert_devices(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts"):
        return
    status = dv.objects(snap, "intune_status") or []
    known = bool(status and status[0].get("available"))
    managed: dict[str, list[dict]] = defaultdict(list)
    for m in (dv.objects(snap, "managed_device") or []) if known else []:
        managed[str(m.get("deviceName") or "").lower()].append(m)
    table = Section(
        "Devices in alerts",
        ["Device", "Open alerts", "Alerts", "Highest severity", "Latest (UTC)", "In Intune", "Compliant", "Used by"],
        intro=NAMED,
        empty="No alert names a device.",
        needs=("security_alerts", "devices"),
        unread=() if known else ("In Intune", "Compliant", "Used by"),
        filter_columns=("Highest severity", "In Intune", "Compliant"),
    )
    for key, name, mine, still in _worst_first(_by_name(d.alerts(snap), "devices")):
        # Defender may give the full name, "laptop.x.local", where Intune has the short one.
        found = managed.get(key) or managed.get(key.partition(".")[0]) or []
        one = found[0] if len(found) == 1 else None
        table.add(
            [
                name,
                still,
                len(mine),
                _severity(mine),
                to_the_minute(_latest(mine)),
                ("Yes" if one else "More than one by this name" if found else "No") if known else "Not known",
                COMPLIANCE.get(one.get("complianceState") or "", _words(one.get("complianceState"))) if one else "",
                (one.get("userPrincipalName") or "") if one else "",
            ]
        )
    out.sections = [table]


@source(
    "alert-patterns",
    "Security alerts, put together",
    "Which alerts keep coming, from where, and how long each took to close.",
    ("security_alerts",),
    needs=(TENANT,),
    dated=False,
)
def alert_patterns(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts"):
        return
    alerts = d.alerts(snap)
    span = "Counts alerts still open and those resolved in the last 30 days."
    titles: dict[tuple[str, str], list[dict]] = defaultdict(list)
    sources: dict[str, list[dict]] = defaultdict(list)
    kinds: dict[str, list[dict]] = defaultdict(list)
    for a in alerts:
        titles[str(a.get("title") or "No title"), _source(a)].append(a)
        sources[_source(a) or "Not given"].append(a)
        kinds[d.words(a.get("category")) or "Not given"].append(a)

    again = Section(
        "Alerts raised again",
        ["Alert", "Source", "Times", "Still open", "False alarms", "Highest severity", "First (UTC)", "Latest (UTC)"],
        intro=span,
        empty="No alert was raised more than once.",
    )
    for (title, where), mine in sorted(titles.items(), key=lambda t: (-len(t[1]), t[0])):
        if len(mine) > 1:
            first = min((a["created"] for a in mine if isinstance(a.get("created"), str)), default="")
            again.add(
                [
                    title,
                    where,
                    len(mine),
                    sum(d.alert_open(a) for a in mine),
                    sum(a.get("classification") == "falsePositive" for a in mine),
                    _severity(mine),
                    to_the_minute(first),
                    to_the_minute(_latest(mine)),
                ]
            )

    def counts(title: str, column: str, groups: dict[str, list[dict]]) -> Section:
        table = Section(title, [column, "Open", "Open and high", "Resolved", "Latest (UTC)"], intro=span)
        table.empty = "No alerts."
        for name, mine in sorted(groups.items(), key=lambda g: (-sum(map(d.alert_open, g[1])), g[0])):
            still = [a for a in mine if d.alert_open(a)]
            high = sum(a.get("severity") == "high" for a in still)
            table.add([name, len(still), high, len(mine) - len(still), to_the_minute(_latest(mine))])
        return table

    took = Section(
        "How long alerts took",
        ["Alert", "Severity", "Source", "Outcome", "Raised (UTC)", "Resolved (UTC)", "Days"],
        intro="Alerts resolved in the last 30 days, the slowest first.",
        empty="No alerts were resolved in the last 30 days.",
        compare=False,
    )
    done = []
    for a in alerts:
        began, ended = dv.parse_ts(a.get("created")), dv.parse_ts(a.get("resolved") or a.get("updated"))
        if not d.alert_open(a) and began and ended:
            done.append((round(max((ended - began).total_seconds(), 0) / 86400, 1), a))
    for days, a in sorted(done, key=lambda r: -r[0]):
        took.add(
            [
                a.get("title"),
                d.SEVERITIES.get(a.get("severity") or "", d.words(a.get("severity"))),
                _source(a),
                _outcome(a),
                to_the_minute(a.get("created")),
                to_the_minute(a.get("resolved") or a.get("updated")),
                days,
            ]
        )
    out.sections = [
        again,
        counts("Alerts by source", "Source", sources),
        counts("Alerts by kind", "Kind", kinds),
        took,
    ]


@source(
    "incident-contents",
    "What's in each incident",
    "The alerts, accounts and devices behind each incident, and how it ended.",
    ("security_alerts",),
    needs=(TENANT,),
    staff_only=True,
    dated=False,
)
def incident_contents(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts", "incidents"):
        return
    inside: dict[str, list[dict]] = defaultdict(list)
    for a in d.alerts(snap):
        if a.get("incident"):
            inside[str(a["incident"])].append(a)
    table = Section(
        "Every incident",
        [
            "Incident",
            "Severity",
            "Priority",
            "Status",
            "Alerts",
            "Accounts",
            "Devices",
            "Assigned to",
            "Outcome",
            "Created (UTC)",
        ],
        intro="Incidents still open, and those closed in the last 30 days. Priority is Microsoft's own order, from 0 "
        "to 100: over 85 is top, under 15 is low. It doesn't give one to every client. Data loss and insider "
        "risk alerts are about the client's own people, so agree with the client who looks at those.",
        empty="No incidents.",
        optional=("Outcome",),
        filter_columns=("Status", "Severity"),
    )
    for i in d.ordered(d.incidents(snap), d.incident_open):
        mine = inside.get(str(i.get("_id")), [])

        def every(field, mine=mine):
            return sorted({n for a in mine for n in a.get(field) or [] if isinstance(n, str)}, key=str.lower)

        priority = i.get("priority", "Not read yet")
        table.add(
            [
                i.get("name"),
                d.SEVERITIES.get(i.get("severity") or "", d.words(i.get("severity"))),
                "Not given" if priority is None else priority,
                d.INCIDENT_STATES.get(i.get("status") or "", d.words(i.get("status"))),
                sorted({str(a.get("title")) for a in mine}),
                every("users"),
                every("devices"),
                i.get("assignedTo") or "",
                "" if d.incident_open(i) else _outcome(i),
                to_the_minute(i.get("created")),
            ],
            d.FLAGS.get(i.get("severity") or "") if d.incident_open(i) else None,
        )
    out.sections = [table]


# What came of Defender looking into an alert by itself, from Microsoft's ``investigationState``.
WAITING, FAILED, STOPPED, PARTLY = "Waiting for approval", "Failed", "Stopped", "Partly done"
FIXED, NOTHING, GOING, NOT_DONE = "Fixed", "Nothing to fix", "Still going", "Not investigated"
INVESTIGATIONS = {
    "pendingApproval": WAITING,
    "failed": FAILED,
    "innerFailure": FAILED,
    "terminated": STOPPED,
    "terminatedByUser": STOPPED,
    "terminatedBySystem": STOPPED,
    "partiallyRemediated": PARTLY,
    "partiallyInvestigated": PARTLY,
    "pendingResource": GOING,
    "running": GOING,
    "queued": GOING,
    "unsupportedOs": NOT_DONE,
    "unsupportedAlertType": NOT_DONE,
    "preexistingAlert": NOT_DONE,
    "suppressedAlert": NOT_DONE,
    "successfullyRemediated": FIXED,
    "benign": NOTHING,
}
# Attack methods by their number in MITRE ATT&CK, in our own words. One that isn't here shows its number.
METHODS = {
    "T1003": "Stealing saved passwords from a computer",
    "T1021": "Moving to other computers with remote access",
    "T1027": "Hiding what a file does",
    "T1036": "Making a bad file look like a good one",
    "T1047": "Running commands with Windows' own management tools",
    "T1053": "Setting up a scheduled task",
    "T1055": "Hiding inside another program",
    "T1059": "Running commands or scripts",
    "T1070": "Covering tracks",
    "T1071": "Taking orders from outside",
    "T1078": "Using somebody's real account",
    "T1087": "Finding out which accounts there are",
    "T1090": "Hiding behind another connection",
    "T1098": "Changing an account to keep access",
    "T1105": "Bringing in more tools",
    "T1110": "Guessing passwords",
    "T1114": "Reading somebody's mailbox",
    "T1133": "Getting in through remote access",
    "T1136": "Making a new account",
    "T1189": "Infected website",
    "T1190": "Breaking in through a website or server",
    "T1195": "Getting in through a supplier",
    "T1204": "Getting somebody to open something",
    "T1486": "Encrypting files for ransom",
    "T1490": "Stopping files from being recovered",
    "T1528": "Stealing an app's access",
    "T1530": "Taking files from the cloud",
    "T1534": "Phishing from inside",
    "T1539": "Stealing a signed-in session",
    "T1547": "Starting with the computer",
    "T1548": "Getting admin rights on a computer",
    "T1550": "Signing in with something stolen",
    "T1556": "Changing how people sign in",
    "T1557": "Sitting between somebody and the real page",
    "T1562": "Turning protection off",
    "T1564": "Hiding what was done",
    "T1566": "Phishing",
    "T1567": "Sending data to a website",
    "T1606": "Forging a sign-in",
    "T1621": "Sending MFA prompts until somebody accepts",
}


@source(
    "alert-causes",
    "What was behind each alert",
    "What Defender did about each alert by itself, how long it took to notice, and the attack methods it saw.",
    ("security_alerts",),
    needs=(TENANT,),
    staff_only=True,
    dated=False,
)
def alert_causes(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts"):
        return
    attacks = [a for a in d.alerts(snap) if not d.about_staff(a)]
    # Alerts read before 2.29 don't say, until a night has read them all again.
    alerts = [a for a in attacks if "investigation" in a]
    older = len(attacks) - len(alerts)
    unread = ""
    if older:
        what = (
            f"{plural(older, 'alert')} {'was' if older == 1 else 'were'} read before Office Sentry kept these details"
        )
        out.notes.append(f"{what}, so some may be missing until tonight's collection.")
        unread = f"{NOT_CHECKED}: these details come with tonight's collection." if not alerts else ""
    span = (
        "Alerts still open and those resolved in the last 30 days. Microsoft's data loss and insider risk alerts are "
        "left out: they're about how staff behave."
    )

    looked = Section(
        "Automatic investigations",
        ["Alert", "Severity", "Result", "Microsoft says", "Status", "Accounts", "Devices", "Raised (UTC)", "Link"],
        intro=f"Defender looks into some alerts by itself, and these are the ones it did. {span}",
        empty=unread or "Defender hasn't looked into any alert by itself.",
        filter_columns=("Result", "Status"),
    )
    order = [WAITING, FAILED, STOPPED, PARTLY, GOING, NOT_DONE]
    found = [(INVESTIGATIONS.get(a["investigation"] or "", ""), a) for a in d.ordered(alerts, d.alert_open)]
    for result, a in sorted(found, key=lambda r: order.index(r[0]) if r[0] in order else len(order)):
        said = d.words(a["investigation"])
        if not said:
            continue
        looked.add(
            [
                a.get("title"),
                d.SEVERITIES.get(a.get("severity") or "", d.words(a.get("severity"))),
                result or said,  # a state Microsoft has added since
                said,
                d.ALERT_STATES.get(a.get("status") or "", d.words(a.get("status"))),
                a.get("users") or [],
                a.get("devices") or [],
                to_the_minute(a.get("created")),
                _link(a.get("url")),
            ],
            "medium" if d.alert_open(a) and result in (WAITING, FAILED) else None,
            key=a["_id"],
        )

    noticed = Section(
        "From first sign to alert",
        ["Alert", "Severity", "Found by", "First sign (UTC)", "Raised (UTC)", "Hours before"],
        intro=f"How long it had been going on when Defender raised the alert, the longest first. {span}",
        empty=unread or "No alerts.",
        compare=False,
    )
    waits = []
    for a in alerts:
        began, raised = dv.parse_ts(a["firstActivity"]), dv.parse_ts(a.get("created"))
        waits.append((round(max((raised - began).total_seconds(), 0) / 3600, 1) if began and raised else None, a))
    for hours, a in sorted(waits, key=lambda w: -1 if w[0] is None else w[0], reverse=True):
        noticed.add(
            [
                a.get("title"),
                d.SEVERITIES.get(a.get("severity") or "", d.words(a.get("severity"))),
                d.SOURCES.get(a["detector"] or "", d.words(a["detector"])),
                to_the_minute(a["firstActivity"]),
                to_the_minute(a.get("created")),
                "Not given" if hours is None else hours,
            ],
            key=a["_id"],
        )

    methods: dict[str, list[dict]] = defaultdict(list)
    names: dict[tuple[str, str], tuple[str, list[dict]]] = {}
    for a in alerts:
        for code in dict.fromkeys(t.partition(".")[0].strip().upper() for t in a["techniques"]):
            methods[code].append(a)
        for kind, field in (("Attacker", "actor"), ("Malware or threat", "threat"), ("Malware family", "family")):
            if a[field] and not (field == "family" and a[field] == a["threat"]):
                names.setdefault((kind, a[field].lower()), (a[field], []))[1].append(a)

    def tally(mine: list[dict]) -> list:
        people, devices = (
            len({n.lower() for a in mine for n in a.get(f) or [] if isinstance(n, str)}) for f in ("users", "devices")
        )
        return [len(mine), sum(map(d.alert_open, mine)), people, devices, to_the_minute(_latest(mine))]

    counted = ["Alerts", "Open", "People", "Devices", "Latest (UTC)"]
    ways = Section(
        "Attack methods",
        ["Method", "MITRE number", *counted],
        intro=f"What the attacker did, in MITRE ATT&CK's list of methods. One alert can show several. {span}",
        empty=unread or "No alert names an attack method.",
    )
    for code, mine in sorted(methods.items(), key=lambda m: (-len(m[1]), m[0])):
        ways.add([METHODS.get(code, "Another method"), code, *tally(mine)])
    known = Section(
        "Named malware and attackers",
        ["Name", "What it is", *counted],
        intro=f"Names Microsoft gave. Look one up before you decide what to do. {span}",
        empty=unread or "No alert names any malware or attacker.",
        filter_columns=("What it is",),
    )
    for (kind, _), (name, mine) in sorted(names.items(), key=lambda n: (-len(n[1][1]), n[0])):
        known.add([name, kind, *tally(mine)])
    out.sections = [looked, noticed, ways, known]


# -- Secure Score --------------------------------------------------------------------------------

# What Microsoft says a control guards against.
THREATS = {
    "Account breach": "Stolen accounts",
    "Data deletion": "Deleted data",
    "Data exfiltration": "Stolen data",
    "Data spillage": "Data shared by mistake",
    "Elevation of privilege": "Gaining admin rights",
    "Malicious insider": "Somebody inside",
    "Password cracking": "Guessed passwords",
    "Phishing or whaling": "Phishing",
    "Spoofing": "Faked senders",
}
TIERS = {"Core": "Core", "Defense in depth": "Extra", "Advanced": "Advanced"}
MARKS = {"ignored": "Ignored", "thirdparty": "Covered by another product", "reviewed": "Reviewed"}


def _threats(profile: dict) -> list[str]:
    """In our words, once each: Microsoft writes "Account breach" and "Account Breach"."""
    return list(dict.fromkeys(THREATS.get(w := d.words(t), w) for t in profile.get("threats") or []))


def _compared(averages: list[dict], areas: dict[str, list[float]], detailed: bool) -> Section:
    by = {a.get("basis"): a for a in averages}
    size, trade = by.get("TotalSeats") or {}, by.get("IndustryTypes")
    seats = f" This size means {size['from']} up to {size['to']} seats." if size.get("from") and size.get("to") else ""
    table = Section(
        "Compared with other organisations",
        ["Area", "This client", "This size", "Everyone", *(["This industry"] if trade else []), "Compared", "Gap"],
        intro=f"Points won out of those possible, and Microsoft's averages.{seats} The last two are against this size.",
        empty="Microsoft sent no averages to compare with."
        if detailed
        else f"{NOT_CHECKED}: the averages come with tonight's collection.",
    )

    def share(row: dict | None, area: str) -> int | None:
        got, most = (row or {}).get(area), (row or {}).get(f"{area}Max")
        return round(100 * got / most) if got is not None and most else None

    rows = []
    for area in ("Identity", "Device", "Apps", "Data", "Infrastructure"):
        have, most, _ = areas.get(area) or (0, 0, 0)
        ours = round(100 * have / most) if most else None
        theirs = [share(b, area.lower()) for b in (size, by.get("AllTenants"), *([trade] if trade else []))]
        if not any(t is not None for t in theirs):
            continue
        gap = None if ours is None or theirs[0] is None else ours - theirs[0]
        how = "Not given" if gap is None else "Behind" if gap < 0 else "Ahead" if gap else "The same"
        rows.append((gap, [area, ours, *theirs], how))
    for gap, (area, *shares), how in sorted(rows, key=lambda r: 999 if r[0] is None else r[0]):
        table.add([area, *("Not given" if s is None else f"{s}%" for s in shares), how, "" if gap is None else gap])
    return table


@source(
    "score-marks",
    "Controls the client has marked",
    "Secure Score controls somebody marked as ignored or covered elsewhere, who did, and when.",
    ("secure_score", "users"),
    needs=(TENANT, IDENTITY),
)
def score_marks(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), "secure_score"):
        out.unavailable = why
        return
    profiles = snap.objects("secure_score", "secure_score_control_profile")
    if profiles is None:
        out.unavailable = "Secure Score hasn't been collected yet."
        return
    read = any("marked" in p for p in profiles)
    people = {}
    for u in snap.objects("users", "user") or []:
        people[str(u["_id"]).lower()] = people[str(u.get("userPrincipalName")).lower()] = u
    table = Section(
        "Marked controls",
        ["Control", "Area", "Marked", "Most possible", "By", "When (UTC)"],
        intro="Somebody said these don't need doing, or are done another way. Check that's still true.",
        empty="Nobody has marked a control." if read else f"{NOT_CHECKED}: Microsoft's list of controls wasn't read.",
        needs=("secure_score",),
        unread=() if snap.has("users") else ("By",),
        filter_columns=("Marked",),
    )
    rows = [(p["marked"], p) for p in profiles if isinstance(p.get("marked"), dict) and not p.get("deprecated")]
    for mark, p in sorted(rows, key=lambda r: r[0].get("when") or "", reverse=True):
        by = mark.get("by") or ""
        table.add(
            [
                p.get("title") or p["_id"],
                p.get("controlCategory") or "Not given",
                MARKS.get(str(mark.get("state")).lower(), d.words(mark.get("state"))),
                "Not known" if p.get("maxScore") is None else _num(p["maxScore"]),
                (people.get(by.lower()) or {}).get("userPrincipalName") or by or "Not given",
                to_the_minute(mark.get("when")) or "Not given",
            ],
            key=p["_id"],
        )
    out.sections = [table]


@source(
    "score-detail",
    "Secure Score in detail",
    "Every control, the points by area, threat and day, and how other organisations do.",
    ("secure_score",),
    needs=(TENANT,),
)
def score_detail(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), "secure_score"):
        out.unavailable = why
        return
    controls = snap.objects("secure_score", "secure_score_control")
    if controls is None:
        out.unavailable = "Secure Score hasn't been collected yet."
        return
    if not (points := _secure_score_points(snap)):
        out.unavailable = "Microsoft hasn't produced a Secure Score for this tenant yet. It appears within a day."
        return
    profiles = {p["_id"]: p for p in snap.objects("secure_score", "secure_score_control_profile") or []}
    detailed = any("threats" in p for p in profiles.values())  # read since 2.29
    lost = () if profiles else ("In place", "Most possible", "Points left", "User impact", "Effort")
    every = Section(
        "Every control",
        [
            "Control",
            "Area",
            "In place",
            "Points now",
            "Most possible",
            "Points left",
            "User impact",
            "Effort",
            "Guards against",
            "Level",
            "Link",
        ],
        intro="Everything Microsoft scores for this client.",
        empty="Microsoft gave no controls.",
        optional=("Points left", "Guards against", "Level"),
        unread=lost if detailed else (*lost, "Guards against", "Level", "Link"),
    )
    against: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0])
    areas: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0])
    order = {"No": 0, "Partly": 1, "Yes": 2, "Not known": 3}
    rows = []
    for c in controls:
        profile = profiles.get(str(c.get("controlName"))) or {}
        if not c.get("controlName") or profile.get("deprecated"):
            continue
        score, most = c.get("score") or 0, profile.get("maxScore")
        area = c.get("controlCategory") or profile.get("controlCategory") or "Not given"
        if most is None:
            state = "Not known"
        else:
            state = "Yes" if score >= most else "Partly" if score > 0 else "No"
            have = areas[area]
            have[0] += score
            have[1] += most
            have[2] += state != "Yes"
            for threat in _threats(profile) or ["Not given"]:
                against[threat][0] += state != "Yes"
                against[threat][1] += 1
                against[threat][2] += max(most - score, 0)
        rows.append(
            [
                profile.get("title") or c["controlName"],
                area,
                state,
                _num(score),
                "Not known" if most is None else _num(most),
                "Not known" if most is None else _num(max(most - score, 0)),
                _level(profile.get("userImpact")),
                _level(profile.get("implementationCost")),
                _threats(profile),
                TIERS.get(tier := d.words(profile.get("tier")), tier),
                Link("Open", profile["actionUrl"]) if profile.get("actionUrl") else "",
            ]
        )
    for row in sorted(rows, key=lambda r: (order[r[2]], str(r[0]).lower())):
        every.add(row)
    by_area = Section(
        "Points by area",
        ["Area", "Points now", "Most possible", "Points left", "Score", "Controls to finish"],
        intro="The most points left first.",
        empty=f"{NOT_CHECKED}: Microsoft didn't say how many points each control is worth." if rows else "No controls.",
    )
    for area, (have, most, left) in sorted(areas.items(), key=lambda a: a[1][0] - a[1][1]):
        share = f"{round(100 * have / most)}%" if most else ""
        by_area.add([area, _num(have), _num(most), _num(max(most - have, 0)), share, int(left)])
    days = Section(
        "Day by day",
        ["Day", "Secure Score", "Change"],
        intro="The change is since the day before it in this list.",
        compare=False,
    )
    before = {day: points[i - 1][1] for i, (day, _) in enumerate(points) if i}
    for day, score in reversed(points):
        change = round(score - before[day], 1) if day in before else None
        days.add([day.isoformat(), f"{score:g}%", "" if change is None else _num(change)])
    by_threat = Section(
        "Points by threat",
        ["Threat", "Points left", "Controls to finish", "Controls"],
        intro="The most points left first. A control that guards against two things is in both, so don't add these up.",
        empty="Microsoft gave no controls."
        if detailed or not rows
        else f"{NOT_CHECKED}: this comes with tonight's collection.",
    )
    for threat, (left, total, points_left) in (
        sorted(against.items(), key=lambda t: (t[0] == "Not given", -t[1][2])) if detailed else ()
    ):
        by_threat.add([threat, _num(points_left), int(left), int(total)])
    averages = snap.objects("secure_score", "secure_score_average") or []
    out.sections = [every, by_area, days, by_threat, _compared(averages, areas, detailed)]


# -- Data protection -----------------------------------------------------------------------------


def _purview(snap: TenantSnapshot, out: DataReport) -> dict | None:
    found = dp.status(snap)
    if found is None:
        out.unavailable = "Data protection hasn't been collected yet."
    return found


def _unread(found: dict, *parts: str) -> str:
    return "" if dp.was_read(found, *parts) else f"{NOT_CHECKED}: Microsoft didn't let Office Sentry read these."


@source(
    "protection-detail",
    "Data protection in detail",
    "What data loss rules look for, and which retention labels anybody can use.",
    ("data_protection",),
    needs=(TENANT,),
)
def protection_detail(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (found := _purview(snap, out)) is None:
        return
    rules, policies = dp.rows(snap, "dlp_rule"), dp.rows(snap, "dlp_policy")
    kinds: dict[str, list[tuple[dict, dict | None]]] = defaultdict(list)
    names = dp.label_names(snap)
    for rule in rules:
        policy = next((p for p in policies if dp.rules_of(p, [rule])), None)
        for kind in looks_for(rule, names):
            kinds[kind].append((rule, policy))
    looked = Section(
        "What rules look for",
        ["What", "Working rules", "Rules", "Policies"],
        intro="A rule works when it and its policy are both on.",
        empty=_unread(found, "dlp_rules", "dlp_policies") or "No data loss rule looks for anything.",
    )
    for kind, pairs in sorted(kinds.items(), key=lambda k: k[0].lower()):
        working = sum(r.get("on") is True and p is not None and p.get("state") == dp.ON for r, p in pairs)
        looked.add(
            [
                kind,
                working,
                [r["name"] for r, _ in pairs],
                list(dict.fromkeys(p["name"] for _, p in pairs if p)),
            ],
            None if working else "low",
        )
    placed = Section(
        "Where retention labels are used",
        ["Label", "What happens", "Offered or put on by"],
        intro="A label is no use until a policy offers it to people or puts it on for them.",
        empty=_unread(found, "retention_labels") or "This client has no retention labels.",
    )
    keeping = [p for p in dp.rows(snap, "retention_policy") if p.get("state") == dp.ON]
    known = dp.was_read(found, "retention_policies", "retention_rules")
    by: dict[str, dict[str, None]] = defaultdict(dict)
    for policy in keeping:
        for rule in dp.rules_of(policy, dp.rows(snap, "retention_rule")):
            for label in (rule.get("publishes"), rule.get("applies")):
                if rule.get("on") is True and isinstance(label, str) and label:
                    by[label.lower()][policy["name"]] = None
    for label in sorted(dp.rows(snap, "retention_label"), key=lambda r: r["name"].lower()):
        does = dp.outcome(label) if label.get("action") else "Only marks it"
        policies_for = list(by.get(label["name"].lower(), {}))
        placed.add([label["name"], does, policies_for or ("Nobody" if known else dp.NOT_KNOWN)])
    out.sections = [looked, placed]


@source(
    "alert-recipients",
    "Who Microsoft's alerts go to",
    "Every address Microsoft 365's alert rules email, and whether it still belongs to somebody.",
    ("data_protection", "users"),
    needs=(TENANT, IDENTITY),
)
def alert_recipients(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (found := _purview(snap, out)) is None:
        return
    accounts: dict[str, dict] = {}
    for u in snap.objects("users", "user") or []:
        for address in (u.get("userPrincipalName"), u.get("mail")):
            if address:
                accounts.setdefault(str(address).lower(), u)
    table = Section(
        "Who gets the emails",
        ["Address", "Rules", "Account", "Which"],
        intro="Only rules that are switched on. A shared mailbox shows as blocked, which is right for one.",
        empty=_unread(found, "alert_rules") or "No alert rule that's on emails anybody.",
        needs=("data_protection", "users"),
        unread=() if snap.has("users") else ("Account",),
        filter_columns=("Account",),
    )
    sent: dict[str, tuple[str, list[str]]] = {}
    for rule in dp.rows(snap, "alert_rule"):
        for to in dp.strings(rule.get("tells")) if rule.get("on") is True else ():
            sent.setdefault(to.lower(), (to, []))[1].append(rule["name"])
    for key, (to, rules) in sorted(sent.items(), key=lambda s: (-len(s[1][1]), s[0])):
        user = accounts.get(key)
        if key in TOLD:
            state = "A group of admins"
        elif not snap.has("users"):
            state = "Not known"
        elif user is None:
            state = "Not a person here"
        else:
            state = "Blocked" if user.get("accountEnabled") is False else "Can sign in"
        table.add([TOLD.get(key, to), len(rules), state, sorted(rules, key=str.lower)])
    out.sections = [table]


# -- What was behind the alerts --------------------------------------------------------------------


@source(
    "alert-items",
    "Files, links, addresses and apps in alerts",
    "Everything Microsoft calls malicious or suspicious in this client's alerts, and which alerts it was behind.",
    ("security_alerts",),
    needs=(TENANT,),
    staff_only=True,
    dated=False,
)
def alerts_items(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not _read(snap, out, "alerts"):
        return
    why = extra_data.why_not(snap, alert_items.TOLD, "security_alerts")
    if why is None and not snap.objects("security_alerts", alert_items.READ_TOO):  # taken away, or read by day since
        told = extra_data.keeps(snap.conn, snap.tenant["id"], alert_items.TOLD)
        why = extra_data.NEXT if told else extra_data.OFF
    if why:
        out.unavailable = why
        return
    alerts = {a["_id"]: a for a in d.alerts(snap)}
    found: dict[tuple[str, str], list[tuple[dict, dict]]] = defaultdict(list)
    for item in snap.objects("security_alerts", alert_items.KIND) or []:
        if item["alert"] in alerts:
            found[item["what"], item["value"]].append((item, alerts[item["alert"]]))
    table = Section(
        "Behind the alerts",
        [
            "Item",
            "What it is",
            "App ID",
            "Alerts",
            "Open alerts",
            "Highest severity",
            "Microsoft says",
            "What was done",
            "Accounts",
            "Devices",
            "Latest (UTC)",
            "Which alerts",
        ],
        intro=(
            "From alerts still open and those resolved in the last 30 days. At most 10 of each are kept for an alert. "
            "A file is shown by its fingerprint (hash), and a link by its domain."
        ),
        empty="No alert blames a file, link, address or app.",
        filter_columns=("What it is", "Highest severity", "Microsoft says", "What was done"),
        optional=("App ID", "Devices"),
        meanings={
            "What was done": {
                alert_items.LEFT: "Defender couldn't remove it, or somebody told it not to.",
                alert_items.ASKS: "Defender wants somebody to approve what it would do.",
                alert_items.NOTHING: "Defender did nothing about it by itself.",
                alert_items.NOT_GIVEN: "Microsoft didn't say.",
            }
        },
    )
    rows = []
    for (what, value), seen in found.items():
        about = [a for _, a in seen]
        still = sum(d.alert_open(a) for a in about)
        worst = min(seen, key=lambda s: alert_items.order(s[0]["done"]))[0]
        name = next((i["name"] for i, _ in seen if i.get("name")), None)
        rows.append(
            (
                (-still, -len(seen), what, value),
                [
                    name or value,
                    alert_items.WHAT[what],
                    value if what == alert_items.APP else "",
                    len(seen),
                    still,
                    _severity(about),
                    alert_items.verdict(i["verdict"] for i, _ in seen),
                    alert_items.done(worst["done"]),
                    len({u for a in about for u in a.get("users") or []}),
                    len({x.lower() for a in about for x in a.get("devices") or []}),
                    to_the_minute(_latest(about)),
                    sorted({str(a.get("title") or "") for a in about} - {""}),
                ],
                "medium" if still and alert_items.done(worst["done"]) in alert_items.TO_DO else None,
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag)
    out.sections = [table]


# -- Who Microsoft writes to -----------------------------------------------------------------------

TECHNICAL, SECURITY, PRIVACY = "Technical contact", "Security contact", "Privacy contact"
PERSON, BLOCKED, DELETED = "Somebody here", "Blocked account", "Deleted account"
NOBODY, ELSEWHERE = "Nobody found", "Another company"
CHECK = (BLOCKED, DELETED, NOBODY)  # who may never read what Microsoft sends


def _contacts(org: dict) -> dict[str, list[str] | None]:
    """The addresses set for each kind of notice, or None for one Microsoft didn't send."""
    privacy = org.get("privacyProfile")
    contact = privacy.get("contactEmail") if isinstance(privacy, dict) else None
    kept = {
        TECHNICAL: org.get("technicalNotificationMails"),
        SECURITY: org.get("securityComplianceNotificationMails"),
        PRIVACY: [contact] if contact else [],
    }
    sent = {
        TECHNICAL: isinstance(kept[TECHNICAL], list),
        SECURITY: isinstance(kept[SECURITY], list),
        PRIVACY: "privacyProfile" in org,
    }
    return {
        what: [a.strip() for a in dict.fromkeys(kept[what]) if isinstance(a, str) and a.strip()] if sent[what] else None
        for what in kept
    }


def _whose(snap: TenantSnapshot) -> dict[str, str]:
    """What each address in the client is, in lower case. A shared mailbox's account is blocked by design, so what the
    mailbox is counts first, and a deleted account last."""
    whose: dict[str, str] = {}
    for m in snap.objects("mailboxes", "mailbox") or []:
        if m.get("RecipientTypeDetails") == "SharedMailbox":
            whose[str(m.get("PrimarySmtpAddress") or "").lower()] = "Shared mailbox"
    for g in snap.objects("groups", "group") or []:
        whose.setdefault(str(g.get("mail") or "").lower(), "Group")
    for u in snap.objects("users", "user") or []:
        for address in (u.get("mail"), u.get("userPrincipalName")):
            whose.setdefault(str(address or "").lower(), BLOCKED if u.get("accountEnabled") is False else PERSON)
    for m in snap.objects("mailboxes", "mailbox") or []:
        whose.setdefault(str(m.get("PrimarySmtpAddress") or "").lower(), "Mailbox")
    for u in snap.objects("deleted_items", "deleted_user") or []:
        # Microsoft puts the account's ID, 32 letters and digits, in front of the name of one that's been deleted.
        for address in (u.get("mail"), re.sub(r"^[0-9a-fA-F]{32}(?=.)", "", str(u.get("userPrincipalName") or ""))):
            whose.setdefault(str(address or "").lower(), DELETED)
    return whose


@source(
    "microsoft-contacts",
    "Who Microsoft writes to",
    "The addresses Microsoft has for technical, security and privacy matters, and whether each is still somebody's.",
    ("tenant_profile", "users", "mailboxes", "groups", "deleted_items"),
    needs=(TENANT, IDENTITY, "reports.email", "reports.files"),
)
def microsoft_contacts(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    org = next(iter(snap.objects("tenant_profile", "organization") or []), None)
    if org is None:
        out.unavailable = "The organisation's details haven't been collected yet."
        return
    contacts = _contacts(org)
    if all(found is None for found in contacts.values()):
        out.unavailable = "Who Microsoft writes to hasn't been collected yet. It comes with the next collection."
        return
    whose, ours = _whose(snap), {str(d.get("name")).lower() for d in org.get("verifiedDomains") or []}
    places = ("users", "mailboxes", "groups", "deleted_items")
    everywhere = all(snap.has(c) for c in places)
    unread = [what.lower() for what, found in contacts.items() if found is None]
    table = Section(
        "Addresses",
        ["Address", "Whose it is", "Used for"],
        intro="Whether an address is still somebody's is worked out from accounts, mailboxes and groups.",
        empty=f"Some of it couldn't be read: {', '.join(unread)}." if unread else "No address is set.",
        needs=("tenant_profile", *places),
        unread=() if everywhere else ("Whose it is",),
        filter_columns=("Whose it is", "Used for"),
        meanings={
            "Whose it is": {
                BLOCKED: "Nobody can sign in to it. Its mail may still arrive, or be forwarded.",
                DELETED: "In the recycle bin. Mail sent to it usually bounces.",
                NOBODY: "On one of the client's domains, but no account, mailbox or group has it as its address.",
                ELSEWHERE: "On a domain that isn't the client's. It may be you.",
            }
        },
    )
    used: dict[str, tuple[str, list[str]]] = {}
    for what, addresses in contacts.items():
        for address in addresses or []:
            used.setdefault(address.lower(), (address, []))[1].append(what)
    rows = []
    for key, (address, uses) in used.items():
        state = whose.get(key)
        if state is None:
            state = ELSEWHERE if key.rpartition("@")[2] not in ours else NOBODY if everywhere else "Not known"
        rows.append((state not in CHECK, key, [address, state, uses]))
    for fine, _, row in sorted(rows, key=lambda r: r[:2]):
        table.add(row, "" if fine else "medium")
    out.sections = [table, _filled_in(org, contacts)]
    if any(row[1] == NOBODY for *_, row in rows):
        out.notes.append(
            f'"{NOBODY}" may still work: extra addresses (aliases), mail contacts and public folders aren\'t '
            "looked at. Send it a test before you change it."
        )
    if unread and table.rows:
        out.notes.append(f"Microsoft didn't send everything: {', '.join(unread)} may be missing.")


def _filled_in(org: dict, contacts: dict[str, list[str] | None]) -> Section:
    """Each contact detail Microsoft asks a client for, and whether it's there."""
    table = Section(
        "What's filled in",
        ["Detail", "Filled in", "Set to", "What it's for"],
        intro="Most are set in the Microsoft Entra admin center, under Overview, Properties.",
        empty="Nothing has been read.",
        filter_columns=("Filled in",),
        about=("Detail", "What it's for"),
    )
    privacy = org.get("privacyProfile")
    page = privacy.get("statementUrl") if isinstance(privacy, dict) else None
    details: list[tuple[str, object, object, str]] = [
        (
            TECHNICAL,
            None if contacts[TECHNICAL] is None else bool(contacts[TECHNICAL]),
            contacts[TECHNICAL] or [],
            "Microsoft emails it, and the global admins, about security problems with the tenant.",
        ),
        (
            SECURITY,
            None if contacts[SECURITY] is None else bool(contacts[SECURITY]),
            contacts[SECURITY] or [],
            "Who to email about security and compliance.",
        ),
        (
            "Security phone number",
            org.get("securityPhoneSet"),
            "",
            "Who to ring about security. The number isn't kept.",
        ),
        (
            PRIVACY,
            None if contacts[PRIVACY] is None else bool(contacts[PRIVACY]),
            contacts[PRIVACY] or [],
            "Who Microsoft tells about a leak of personal data. If it's empty, it tells the global admins.",
        ),
        (
            "Privacy statement",
            bool(page) if "privacyProfile" in org else None,
            page if isinstance(page, str) else "",
            "Guests are asked to read it when they accept an invitation.",
        ),
    ]
    for name, there, value, why in details:
        table.add([name, "Not known" if there is None else "Yes" if there else "No", value, why])
    return table


# -- Domains -------------------------------------------------------------------------------------


def _who_runs(server: str) -> str:
    """The name a name server goes by: "cloudflare" for ada.ns.cloudflare.com, and "awsdns" for every one of the
    numbered names Amazon spreads over four endings."""
    found = domain_names.lookup(server)
    labels = found.name.split(".")
    own = labels[-2] if found.outcome == domain_names.UNLISTED and len(labels) > 1 else labels[0]
    return re.sub(r"-\d+$", "", own)


@source(
    "domain-companies",
    "Who looks after the domain names",
    "The company each name is registered with, and whose name servers it uses.",
    (domain_names.COLLECTOR,),
    needs=(TENANT,),
    shown=domain_lookups.shown,
    comes_from="domain lookups",
)
def domain_companies(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    rows = snap.objects(domain_names.COLLECTOR, domain_names.KIND)
    if rows is None:
        out.unavailable = "The registries haven't been asked yet. They're asked every night with everything else."
        return
    today = now.date()
    registrars: dict[str, list[dict]] = defaultdict(list)
    servers: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        registrars[r["registrar"] or "Not given"].append(r)
        for host in {_who_runs(n) for n in r["nameServers"]} or {"Not given"}:
            servers[host].append(r)

    def companies(title: str, column: str, groups: dict[str, list[dict]]) -> Section:
        table = Section(
            title, [column, "Domains", "Next to run out", "Which"], empty="This client has no domain names of its own."
        )
        for name, mine in sorted(groups.items(), key=lambda g: (g[0] == "Not given", -len(g[1]), g[0].lower())):
            due = [r.due for r in (domain_names.renewal(m, today) for m in mine) if r.due]
            table.add([name, len(mine), min(due).isoformat() if due else "", sorted(m["_id"] for m in mine)])
        return table

    out.sections = [
        companies("By company", "Registered with", registrars),
        companies("By name servers", "Name servers at", servers),
    ]


@source(
    "domain-people",
    "Who uses each domain",
    "How many people sign in with each domain or have their email on it, and when its passwords run out.",
    ("directory_sync", "users"),
    needs=(IDENTITY,),
)
def domain_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    domains = snap.objects("directory_sync", "domain")
    if domains is None:
        out.unavailable = "Domains haven't been collected yet."
        return
    names: Counter[str] = Counter()
    mail: Counter[str] = Counter()
    for u in snap.objects("users", "user") or []:
        if str(u.get("userType") or "").lower() != "guest":
            names[str(u.get("userPrincipalName") or "").rpartition("@")[2].lower()] += 1
            mail[str(u.get("mail") or "").rpartition("@")[2].lower()] += 1
    known = snap.has("users")
    table = Section(
        "People on each domain",
        ["Domain", "Sign in with it", "Main address on it", "Passwords run out after", "Default"],
        intro="Accounts here, without guests. A second address on a domain isn't counted, so check first.",
        empty="Microsoft gave no domains.",
        needs=("directory_sync", "users"),
        unread=() if known else ("Sign in with it", "Main address on it"),
    )
    for row in sorted(domains, key=lambda r: (-names[str(r["_id"]).lower()], str(r["_id"]))):
        name, days = str(row["_id"]).lower(), row.get("passwordValidityPeriodInDays")
        if row.get("authenticationType") == "Federated":
            runs_out = "Set elsewhere"
        elif not isinstance(days, int):
            runs_out = "Not known"
        else:
            runs_out = "Never" if days >= 2147483647 else f"{days:,} days"
        table.add(
            [
                row["_id"],
                names[name] if known else "Not known",
                mail[name] if known else "Not known",
                runs_out,
                row.get("isDefault") is True,
            ]
        )
    out.sections = [table]


# -- Microsoft's posts and deadlines -------------------------------------------------------------


@source(
    "message-posts",
    "Every Microsoft post",
    "The message centre's posts with their tags and dates.",
    ("service_health",),
    needs=(TENANT,),
)
def message_posts(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = snap.objects("service_health", "service_health_status")
    if status is None:
        out.unavailable = "Service health hasn't been collected yet."
        return
    parts = (status[0].get("parts") if status else None) or {}
    if parts.get("messages") != "read":
        out.unavailable = (
            "Office Sentry can't read Microsoft's posts until the client approves the new permission."
            if parts.get("messages") == "waiting"
            else "Microsoft's posts couldn't be read last time."
        )
        return
    today = now.date().isoformat()
    table = Section(
        "Every post",
        ["ID", "Title", "Services", "Category", "Act by", "Date passed", "Tags", "Major change", "Published"],
        intro="Everything the message centre lists for this client. Microsoft takes a post down when it ends.",
        empty="Microsoft lists no posts.",
        filter_columns=("Services", "Category", "Tags"),
        about=("ID", "Title"),
        meanings={
            "Tags": {
                "Retirement": "Something is being taken away.",
                "User impact": "People will see something change.",
                "Admin impact": "An admin has something to check or set.",
            }
        },
    )
    posts = snap.objects("service_health", "service_message") or []
    for m in sorted(posts, key=lambda m: m.get("start") or "", reverse=True):
        act_by = _day(m.get("actBy"))
        table.add(
            [
                m["_id"],
                m.get("title"),
                m.get("services") or [],
                CATEGORIES.get(m.get("category") or "", _words(m.get("category"))),
                act_by,
                ("Yes" if act_by < today else "No") if act_by else "",
                m.get("tags") or [],
                m.get("major") is True,
                _day(m.get("start")),
            ]
        )
    out.sections = [table]


@source(
    "deadline-people",
    "People and Microsoft's deadlines",
    "Each person once, with every deadline that affects them.",
    (
        "users",
        "mfa_registration",
        "admin_roles",
        "conditional_access",
        "group_nesting",
        "admin_units",
        "mailboxes",
        "legacy_signins",
        "app_consents",
        "directory_sync",
        "devices",
        "tenant_profile",
    ),
    needs=(TENANT, IDENTITY),
)
def deadline_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not snap.has("users"):
        out.unavailable = "Accounts haven't been collected yet."
        return
    people: dict[str, tuple[str, list[dl.Result]]] = {}
    unknown = 0
    for r in dl.check(snap, now, without=(dl.ONEDRIVE_LIMITS,)):  # who has too much in OneDrive has a report of its own
        unknown += r.state == dl.UNKNOWN
        for row in r.match.rows if r.state in (dl.AFFECTED, dl.CHECK) else ():
            if row.kind in ("Person", "Account"):
                mine = people.setdefault(row.name.lower(), (row.name, []))[1]
                if r not in mine:
                    mine.append(r)
    table = Section(
        "People affected",
        ["Person", "Changes", "Next date", "What's ending"],
        intro="OneDrives that are too full are left out.",
        empty="No deadline that could be checked affects anybody by name.",
    )
    for _, (name, mine) in sorted(people.items(), key=lambda p: (-len(p[1][1]), p[0])):
        first = min(r.deadline.when for r in mine)
        table.add([name, len(mine), first.isoformat(), [r.deadline.title for r in mine]])
    if unknown:
        out.notes.append(f"{unknown} of Microsoft's changes couldn't be checked, so somebody may be missing.")
    out.sections = [table]
