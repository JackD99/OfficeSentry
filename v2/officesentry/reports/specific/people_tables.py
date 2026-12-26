"""The rows behind the reports on who makes the changes in a client's directory (``directory_people.py``)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from ... import directory_people as people
from ... import emergency, events, formatting, signins
from ...devices import parse_ts
from ...directory_people import Known, Made
from ...snapshot import TenantSnapshot
from ...text import plural
from ...values import as_count
from ..data_reports import DataReport, Section, _when
from ..registry import source
from .activity_tables import BUSY, YEAR, _by, _logged, _start, _table

READS = ("admin_activity", "users", "admin_roles", "app_consents", "sign_ins", "tenant_profile")
LONG_ENOUGH = timedelta(days=30)  # of history before these changes, to call one somebody's first or an address new


def _known(snap: TenantSnapshot) -> Known:
    users, roles = snap.objects("users", "user"), snap.objects("admin_roles", "role_assignment")
    unread = any(r.get("principalType") == "group" and r.get("membersRead") is not True for r in roles or [])
    apps = [a for a in snap.objects("app_consents", "service_principal") or [] if isinstance(a.get("_id"), str)]

    def ids(some: list[dict]) -> set[str]:
        return {i for a in some for i in (a["_id"], a.get("appId")) if isinstance(i, str) and i}

    return Known(
        users=None if users is None else {u["_id"]: u for u in users if isinstance(u.get("_id"), str)},
        admins={r["principalId"] for r in roles or [] if isinstance(r.get("principalId"), str)},
        all_admins=roles is not None and not unread,
        emergency=set(emergency.confirmed(snap.conn, snap.tenant["id"])),
        microsoft=ids([a for a in apps if a.get("microsoft") is True]),
        apps=ids(apps),
    )


def _changes(snap: TenantSnapshot, now: datetime, report: DataReport) -> tuple[list[Made], str]:
    logged, span = _logged(snap, now, report, BUSY, people.counts)
    return list(people.made(logged, _known(snap))), span


def _signed_in(snap: TenantSnapshot, found: list[Made], start: datetime, end: datetime) -> tuple[dict, dict]:
    """When each of these people first signed in from each network, and the country of each address."""
    seen: dict[str, dict[str, datetime]] = defaultdict(dict)
    countries: dict[str, str] = {}
    who = {m.change.by_id for m in found if m.change.by_type == people.PERSON and m.change.by_id}
    for s in events.signins_between(snap.conn, snap.tenant["id"], start, end, people=who) if who else ():
        at, ip = parse_ts(s.get("createdDateTime")), s.get("ipAddress")
        if at is None or not isinstance(ip, str) or (s.get("status") or {}).get("errorCode") != 0:
            continue
        if net := people.network(ip):
            mine = seen[s.get("userId")]
            mine[net] = min(at, mine.get(net, at))
        if country := (s.get("location") or {}).get("countryOrRegion"):
            countries[ip] = country
    return seen, countries


def _usual(snap: TenantSnapshot) -> set[str]:
    """The countries this client usually signs in from, as Sign-in activity has them. Empty where nobody knows."""
    rows = snap.objects("sign_ins", "sign_in_country") or []
    here = {r["country"] for r in rows if isinstance(r.get("country"), str) and as_count(r.get("succeeded"))}
    if not here:
        return set()
    home = {o.get("countryLetterCode") for o in snap.objects("tenant_profile", "organization") or []}
    return here - signins.unusual_countries(snap) | {c for c in home if isinstance(c, str)}


def _before(snap: TenantSnapshot, end: datetime) -> set[str] | None:
    """Everybody who changed something in the year before these changes, or None when that wasn't read."""
    cov, start = events.so_far(snap.conn, snap.tenant["id"], "audits"), end - timedelta(days=BUSY)
    if cov.detailed_from is None or datetime.fromtimestamp(cov.detailed_from, UTC) > start - LONG_ENOUGH:
        return None
    counted = events.audits_counted(snap.conn, snap.tenant["id"], end - timedelta(days=YEAR), start)
    return {who.lower() for category, activity, who, _ in counted if people.counts(category, activity)}


@source(
    "log-who",
    "Who makes the changes",
    "Everybody and everything that changed the directory, and the changes that stand out.",
    READS,
    needs=("reports.tenant", "reports.identity"),
    dated=False,
)
def who(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found, span = _changes(snap, now, report)
    if report.unavailable:
        return
    end = parse_ts(snap.as_of) or now
    zone = formatting.current().tz
    seen, countries = _signed_in(snap, found, end - timedelta(days=BUSY) - LONG_ENOUGH, end)
    people.mark(found, zone, _before(snap, end), seen, countries, _usual(snap))
    everybody = Section(
        "Who makes changes",
        ["Who", "Who they are", "Changes", "Failed", "In", "First (UTC)", "Last (UTC)", "Days", "Out of hours"],
        intro=f"{span}. Everybody and everything that changed the directory, the busiest first. Changes people make to "
        "their own sign-in methods and devices aren't counted.",
        empty="None in this time.",
        compare=False,
        ask="Who they are",
        needs=("admin_activity",),
    )
    by: dict[str, list[Made]] = defaultdict(list)
    for m in found:
        by[m.who_id].append(m)
    for some in sorted(by.values(), key=lambda some: (-len(some), some[0].who.lower())):
        days = {m.change.at.astimezone(zone).date() for m in some}
        person = some[0].change.by_type == people.PERSON
        everybody.add(
            [
                some[0].who,
                some[0].kinds,
                sum(not m.change.failed for m in some),
                sum(bool(m.change.failed) for m in some),
                [a for a, _ in Counter(m.area for m in some).most_common()],
                _time(min(m.change.at for m in some)),
                _time(max(m.change.at for m in some)),
                len(days),
                sum(m.time == people.LATE for m in some) if person else "",
            ]
        )
    # Directory sync and Microsoft's own services are in the table above, and would bury the rest here.
    ours = [m for m in found if not {people.SYNC, people.MICROSOFT}.intersection(m.kinds)]
    clock = f"{people.DAY_STARTS}:00 to {people.DAY_ENDS}:00, Monday to Friday ({zone.key})"
    many = Section(
        "Many at once",
        ["Started (UTC)", "What", "How many", "Took", "Mostly", "By", "Who they are"],
        intro=f"{span}. {people.MANY_IS} or more changes within {plural(_minutes(people.MANY_WITHIN), 'minute')}, or "
        f"{people.DELETED_IS} or more accounts, groups, devices or apps deleted within an hour. Directory sync and "
        "Microsoft aren't counted.",
        empty="None in this time.",
        compare=False,
        needs=("admin_activity",),
    )
    for what, run in people.bursts(ours):
        mostly = Counter(m.change.change for m in run).most_common(1)[0][0]
        took = _minutes(run[-1].change.at - run[0].change.at)
        many.add(
            [
                _time(run[0].change.at),
                what,
                len(run),
                plural(took, "minute") if took else "Under a minute",
                mostly,
                run[0].who,
                run[0].kinds,
            ]
        )
    columns = ["On", "Area", "Who they are", "Time", "Address", "Place", "First change"]
    report.sections = [
        everybody,
        _table(
            "Changes by people and apps",
            columns,
            span,
            f"Working hours are {clock}. An address is new when neither a change nor a sign-in of theirs came from "
            "near it before. A place is known where somebody signed in from the same address.",
            (
                [
                    *_start(m.change),
                    m.area,
                    m.kinds,
                    m.time,
                    m.address,
                    m.place,
                    m.first,
                    m.who,
                    *_by(m.change)[1:],
                ]
                for m in ours
                if not m.change.failed
            ),
        ),
        many,
        _table(
            "Changes that failed",
            ["On", "Area", "Who they are", "Why it didn't work"],
            span,
            "What somebody tried and Microsoft refused, whatever it was.",
            (
                [*_start(m.change), m.area, m.kinds, m.change.failed, m.who, *_by(m.change)[1:]]
                for m in ours
                if m.change.failed
            ),
        ),
    ]


def _time(at: datetime) -> object:
    return _when(at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M"))


def _minutes(took: timedelta) -> int:
    return round(took.total_seconds() / 60)


@source(
    "log-history",
    "How much changes, and what the history covers",
    "Changes by month and area, and the times nobody read the log.",
    ("admin_activity",),
    needs=("reports.tenant", "reports.identity"),
    dated=False,
)
def history(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    _, span = _logged(snap, now, report, YEAR, lambda category, activity: False)
    if report.unavailable:
        return
    end = parse_ts(snap.as_of) or now
    start = end - timedelta(days=YEAR)
    months = Section(
        "Changes by month",
        ["Month", "Area", "Changes", "People and apps", "Most often"],
        intro=f"{span}. Everything the directory audit log has, directory sync and Microsoft included. Changes people "
        "make to their own sign-in methods and devices aren't counted, and one that failed is.",
        empty="None in this time.",
        compare=False,
        ask="Area",
        needs=("admin_activity",),
    )
    since = end
    while since > start:
        until, since = (
            since,
            max(start, since.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)),
        )
        counted: dict[str, Counter] = defaultdict(Counter)
        by: dict[str, set[str]] = defaultdict(set)
        for category, activity, who_did, n in events.audits_counted(snap.conn, snap.tenant["id"], since, until):
            if people.counts(category, activity):
                counted[people.area(category)][activity] += n
                by[people.area(category)].add(who_did.lower())
        for area, some in sorted(counted.items(), key=lambda a: -a[1].total()):
            months.add([f"{since:%Y-%m}", area, some.total(), len(by[area]), some.most_common(1)[0][0]])
        since -= timedelta(seconds=1)
    cov = events.so_far(snap.conn, snap.tenant["id"], "audits")
    gaps = Section(
        "Times nobody read",
        ["From (UTC)", "To (UTC)", "Hours", "Why"],
        intro="The last year. No report about the directory's changes can speak for these times.",
        empty="Nothing is missing from the last year.",
        compare=False,
        needs=("admin_activity",),
    )
    first, last = cov.detailed_from or 0, cov.read_to or 0
    for lo, hi in sorted(cov.missing(int(start.timestamp()), min(last, int(end.timestamp()))), reverse=True):
        why = (
            "Before this client's history starts"
            if hi <= first
            else "Microsoft no longer had it"
            if any(a < hi and b > lo for a, b in cov.lost)
            else "Still to be read"
        )
        gaps.add([_time(_at(lo)), _time(_at(hi)), max(round((hi - lo) / 3600), 1), why])
    report.sections = [months, gaps]


def _at(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC)
