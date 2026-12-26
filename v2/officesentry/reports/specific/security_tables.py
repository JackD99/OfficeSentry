"""Rows for the security and tenant entries that no detail report has as a table: alerts by person, device and kind,
Secure Score by area and day, domains by company, and what several reports know about the same thing."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime

from ... import clouds, domain_lookups, domain_names
from ... import data_protection as dp
from ... import deadlines as dl
from ... import defender as d
from ... import devices as dv
from ...snapshot import TenantSnapshot
from ...times import to_the_minute
from ..data_protection import TOLD, looks_for
from ..data_reports import COMPLIANCE, NOT_CHECKED, DataReport, Section
from ..identity_reports import _level, _num, _roles
from ..monthly_review import _secure_score_points
from ..registry import source
from ..security_alerts import NO_DEFENDER, _outcome
from ..service_health import CATEGORIES, _day, _words

TENANT, IDENTITY, DEVICES = "reports.tenant", "reports.identity", "reports.devices"

# -- Alerts --------------------------------------------------------------------------------------

ABOUT_STAFF = (d.DATA_LOSS, d.INSIDER_RISK)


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
        if _source(a) in ABOUT_STAFF:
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
        ["Incident", "Severity", "Status", "Alerts", "Accounts", "Devices", "Assigned to", "Outcome", "Created (UTC)"],
        intro="Incidents still open, and those closed in the last 30 days. Data loss and insider risk alerts are about "
        "the client's own people, so agree with the client who looks at those.",
        empty="No incidents.",
        filter_columns=("Status", "Severity"),
    )
    for i in d.ordered(d.incidents(snap), d.incident_open):
        mine = inside.get(str(i.get("_id")), [])

        def every(field, mine=mine):
            return sorted({n for a in mine for n in a.get(field) or [] if isinstance(n, str)}, key=str.lower)

        table.add(
            [
                i.get("name"),
                d.SEVERITIES.get(i.get("severity") or "", d.words(i.get("severity"))),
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


# -- Secure Score --------------------------------------------------------------------------------


@source(
    "score-detail",
    "Secure Score in detail",
    "Every control, and the points by area and by day.",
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
    every = Section(
        "Every control",
        ["Control", "Area", "In place", "Points now", "Most possible", "User impact", "Effort"],
        intro="Everything Microsoft scores for this client.",
        empty="Microsoft gave no controls.",
        unread=() if profiles else ("In place", "Most possible", "User impact", "Effort"),
    )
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
        rows.append(
            [
                profile.get("title") or c["controlName"],
                area,
                state,
                _num(score),
                "Not known" if most is None else _num(most),
                _level(profile.get("userImpact")),
                _level(profile.get("implementationCost")),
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
    out.sections = [every, by_area, days]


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
