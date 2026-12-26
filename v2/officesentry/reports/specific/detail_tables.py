"""Rows for the licence and usage entries read since 2.28: who supplied each subscription, services switched off
inside a licence, and what people do in Teams, OneDrive, SharePoint and Viva Engage. ``licences_read.py`` has the
entries.

Nothing here puts people in order of how much they do. Meetings and time in calls are for a department, office,
company or country, never for one person, and a group too small to hide one is counted with the others like it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import datetime

from ... import service_plans, usage
from ...devices import parse_day
from ...licences import sku_name
from ...snapshot import TenantSnapshot
from ..data_reports import DataReport, Section
from ..monthly_review import setting
from ..registry import source
from ..subscriptions import _status
from .licences_tables import (
    IDENTITY,
    NO_LICENCES,
    TENANT,
    Tenant,
    account,
    by_name,
    day,
    grouped,
    needs_details,
    signs_in,
    tenant_of,
)
from .usage_tables import NOT_KNOWN, PLACES, _of, _read

FILES = "reports.files"
# Until staff can sign in with Microsoft, Office Sentry doesn't know which tenant is its owner's.
SOMEBODY = "A partner, maybe you"
US, PARTNER, NOT_NAMED, OWN = "Us", "Another partner", "No partner named", "This client"
FEWEST = 5  # people in a department before its meetings and time in calls are shown on their own
PRIME = 2**61 - 1  # sums are solved in whole numbers, below this
SMALL = "The rest"  # the departments with fewer, together


# -- Subscriptions --------------------------------------------------------------------------------


@source(
    "subscription-sellers",
    "Who sold each subscription",
    "Which partner created each subscription: you, another one such as a distributor, or none.",
    ("tenant_profile",),
    needs=(TENANT,),
)
def subscription_sellers(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    subs = snap.objects("tenant_profile", "company_subscription")
    if subs is None:
        report.unavailable = NO_LICENCES
        return
    if subs and not any("ownerTenantId" in s for s in subs):
        report.unavailable = "Who sold each one hasn't been read yet. Refresh Tenant profile and licences."
        return
    ours = str(setting(snap.conn, "sso_tenant", "") or "").lower()
    theirs = {str(o.get("id") or "").lower() for o in snap.objects("tenant_profile", "organization") or []}
    section = Section(
        "Who sold each subscription",
        ["Subscription", "Licences", "Status", "Sold by", "Partner's tenant ID", "Started", "Next date"],
        intro="Microsoft gives the tenant ID of the partner that created a subscription, not its name. If you buy "
        "through a distributor, that's often the distributor. No partner named usually means bought from Microsoft.",
        empty="This client has no subscriptions.",
        compare=False,
    )
    for s in sorted(subs, key=lambda s: (sku_name(s.get("skuPartNumber")).lower(), s.get("createdDateTime") or "")):
        partner = str(s.get("ownerTenantId") or "").lower()
        sold = (
            NOT_NAMED
            if not partner
            else US
            if partner == ours
            else OWN
            if partner in theirs
            else PARTNER
            if ours
            else SOMEBODY
        )
        section.add(
            [
                sku_name(s.get("skuPartNumber")),
                s.get("totalLicenses"),
                _status(s.get("status"), bool(s.get("isTrial"))),
                sold,
                partner,
                day(s.get("createdDateTime")),
                day(s.get("nextLifecycleDateTime")),
            ]
        )
    report.sections = [section]


# -- Services switched off ------------------------------------------------------------------------


def _off(t: Tenant, off: dict, sid: str) -> list[str]:
    """What's switched off in one licence, by name. Two parts of one service are one."""
    inside = service_plans.in_licence(t.skus.get(sid, {}))
    return sorted({inside.get(p, "Unknown service") for p in off.get(sid) or []}, key=str.lower)


def _services_read(users: list[dict], report: DataReport) -> bool:
    """Whether accounts were read since Office Sentry began keeping this, saying so when they weren't."""
    if users and not any("servicesOff" in u for u in users):
        report.unavailable = "Services switched off haven't been read yet. Refresh Users on the client page."
        return False
    return True


@source(
    "services-off",
    "Services switched off for people",
    "Everyone who has part of a licence switched off, and which services.",
    ("users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def services_off(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None or not _services_read(t.users, report):
        return
    section = Section(
        "Services switched off for people",
        ["Account", "Department", "Licence", "Switched off", "How many", "Sign-in"],
        intro="A licence can be given with some of its services off, so somebody can have a licence for Teams and no "
        "Teams. One row for each licence.",
        empty="Everyone has every service in their licences.",
        about=("Account", "Licence"),
        unread=() if t.details else ("Department",),
    )
    for u in by_name(t.users):
        for sid in t.held(u):
            if off := _off(t, u.get("servicesOff") or {}, sid):
                where = t.detail(u, "department")
                section.add([account(u), where, t.name(sid), off, len(off), signs_in(u)], person=u["_id"])
    report.sections = [section]


@source(
    "licence-setups",
    "The same licence set up in different ways",
    "Licences that some people have with services switched off and others don't.",
    ("users", "tenant_profile"),
    needs=(IDENTITY, TENANT),
)
def licence_setups(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None or not _services_read(t.users, report):
        return
    section = Section(
        "The same licence set up in different ways",
        ["Licence", "Switched off", "People", "Out of", "Which"],
        intro="Each way a licence is set up here, the most common first. "
        "Licences everybody has the same way aren't here.",
        empty="Everyone with the same licence has the same services.",
        about=("Licence", "Switched off"),
    )
    found: dict[str, Counter] = {}
    for u in t.users:
        for sid in t.held(u):
            found.setdefault(sid, Counter())[tuple(_off(t, u.get("servicesOff") or {}, sid))] += 1
    for sid in sorted(found, key=lambda s: t.name(s).lower()):
        ways = found[sid]
        if len(ways) < 2:
            continue
        for n, (off, people) in enumerate(sorted(ways.items(), key=lambda w: (-w[1], w[0]))):
            said = list(off) or "Nothing"
            section.add([t.name(sid), said, people, ways.total(), "Less common" if n else "Most common"])
    report.sections = [section]


@source(
    "groups-services-off",
    "Groups that switch services off",
    "Groups that give out a licence with some of its services switched off.",
    ("groups", "tenant_profile"),
    needs=(FILES, TENANT),
)
def groups_services_off(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    groups, skus = snap.objects("groups", "group"), snap.objects("tenant_profile", "subscribed_sku")
    if groups is None or skus is None:
        report.unavailable = (
            NO_LICENCES if skus is None else "Groups haven't been collected yet. Refresh Groups and Teams."
        )
        return
    if groups and not any("servicesOff" in g for g in groups):
        report.unavailable = "Services switched off by groups haven't been read yet. Refresh Groups and Teams."
        return
    t = Tenant([], {s["skuId"]: s for s in skus if isinstance(s.get("skuId"), str)}, None)
    section = Section(
        "Groups that switch services off",
        ["Group", "Licence", "Switched off", "How many"],
        intro="Everybody in the group gets the licence without these services, unless they have it another way too.",
        empty="No group gives out a licence with a service switched off.",
        about=("Group", "Licence"),
    )
    for g in sorted(groups, key=lambda g: (g.get("displayName") or "").lower()):
        for sid in g.get("licenceSkuIds") or []:
            if off := _off(t, g.get("servicesOff") or {}, sid):
                section.add([g.get("displayName") or g["_id"], t.name(sid), off, len(off)])
    report.sections = [section]


# -- What people do -------------------------------------------------------------------------------

REPORTS = {
    "teams": "Teams activity",
    "devices": "Teams devices",
    "onedrive": "OneDrive activity",
    "sharepoint": "SharePoint activity",
    "engage": "Viva Engage",
}
READ_AS = {"onedrive": "onedrive_use", "sharepoint": "sharepoint_use"}


def _people(snap: TenantSnapshot, report: DataReport, *parts: str) -> tuple[Tenant, dict[str, dict]] | None:
    """The accounts, and what Microsoft's reports on ``parts`` say about each by sign-in name. None, with why, when
    names are hidden or none of those reports was read."""
    loaded = _read(snap, report)
    t = tenant_of(snap, report) if loaded else None
    if t is None:
        return None
    details = snap.objects("m365_usage", usage.DETAIL)
    if details is None:
        report.unavailable = "This hasn't been read yet. Refresh Microsoft 365 usage on the client page."
        return None
    read = loaded[0].get("read") or {}
    rows = {(d.get("upn") or "").lower(): d for d in details}
    missed = [p for p in parts if read.get(READ_AS.get(p, p)) is False or (p == "engage" and not _any(rows, p))]
    said = " and ".join(REPORTS[p] for p in missed)
    if len(missed) == len(parts):
        report.unavailable = f"Microsoft's {said} report couldn't be read, so this isn't known."
        return None
    if missed:
        report.notes.append(f"Microsoft's {said} report couldn't be read, so it isn't here.")
    return t, rows


def _any(rows: dict[str, dict], part: str) -> bool:
    return not rows or any(r.get(part) for r in rows.values())


def _listed(t: Tenant, rows: dict[str, dict], part: str) -> Iterator[tuple[dict, dict]]:
    """Each account Microsoft's report on ``part`` has, with what it says."""
    for u in by_name(t.users):
        if said := (_of(u, rows) or {}).get(part):
            yield u, said


def _count(value: int | None) -> int | str:
    return NOT_KNOWN if value is None else value


@source(
    "teams-devices",
    "What people use Teams on",
    "Which kinds of device each person used Teams on in the last 30 days.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def teams_devices(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if (loaded := _people(snap, report, "devices")) is None:
        return
    t, rows = loaded
    section = Section(
        "What people use Teams on",
        ["Account", "Department", "Used on", "Kind", "Last used Teams", "Sign-in"],
        intro=f"Over the {usage.ACTIVE_DAYS} days Microsoft's figures cover, for people who used Teams in them.",
        empty="Nobody used Teams.",
        unread=() if t.details else ("Department",),
        compare=False,
    )
    for u, said in _listed(t, rows, "devices"):
        used = set(said.get("used") or [])
        if not used and said.get("known"):
            continue
        phone = used & usage.TEAMS_PHONES
        if used - phone:
            kind = "Phone and computer" if phone else "Computer only"
        else:
            kind = "Phone only" if said.get("known") else NOT_KNOWN
        names = [name for key, name in usage.TEAMS_DEVICES if key in used]
        section.add(
            [account(u), t.detail(u, "department"), names, kind, said.get("last") or "", signs_in(u)], person=u["_id"]
        )
    report.sections = [section]


def _pooled(groups: list[tuple[str, list[dict]]]) -> list[tuple[str, list[dict]]]:
    """The groups, with those of under ``FEWEST`` people put together. Where that's still too few, the smallest of the
    others joins them. Leaving them out would show their use anyway: each split adds up to the same people."""
    small = [them for _, them in groups if len(them) < FEWEST]
    shown = [g for g in groups if len(g[1]) >= FEWEST]
    if small and sum(map(len, small)) < FEWEST:
        joins = min(shown, key=lambda g: len(g[1]))
        shown.remove(joins)
        small.append(joins[1])
    return [*shown, (SMALL, [u for them in small for u in them])] if small else shown


def _gives_away(splits: list[list[tuple[str, list[dict]]]]) -> bool:
    """Whether taking some groups from others leaves under ``FEWEST`` people: an office of six holding a department of
    five says what the sixth did. People in the same group every way are one unknown and each group is a sum of them,
    so what can be worked out is what solving the sums leaves on its own."""
    at: dict[str, tuple[int, ...]] = {}
    for groups in splits:
        for n, (_, them) in enumerate(groups):
            for u in them:
                at[u["_id"]] = (*at.get(u["_id"], ()), n)
    sizes = Counter(at.values())
    solved: dict[tuple[int, ...], dict[tuple[int, ...], int]] = {}
    for groups in splits:
        for _, them in groups:
            row = {at[u["_id"]]: 1 for u in them}
            for first in [c for c in row if c in solved]:
                _take(row, solved[first], row[first])
            if not row:
                continue
            first = next(iter(row))
            over = pow(row[first], -1, PRIME)
            row = {c: v * over % PRIME for c, v in row.items()}
            for other in solved.values():
                if first in other:
                    _take(other, row, other[first])
            solved[first] = row
    return any(len(row) == 1 and sizes[first] < FEWEST for first, row in solved.items())


def _take(row: dict, other: dict, times: int) -> None:
    for c, v in other.items():
        if left := (row.get(c, 0) - v * times) % PRIME:
            row[c] = left
        else:
            row.pop(c, None)


TIMES = (("audio", "Audio hours"), ("video", "Video hours"), ("screen", "Screen sharing hours"))


@source(
    "meetings-by-department",
    "Meetings by department",
    "Teams meetings, and hours in them with audio, video and screen sharing, for each part of the business.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def meetings_by_department(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _people(snap, report, "teams")
    if loaded is None or needs_details(snap, report):
        return
    t, rows = loaded
    keys = ("organised", "attended", *(key for key, _ in TIMES))
    # Somebody with any of it left blank isn't counted: the totals would say too little.
    said = {u["_id"]: d for u, d in _listed(t, rows, "teams") if all(isinstance(d.get(k), int) for k in keys)}
    section = Section(
        "Meetings by department",
        ["Name", "Group by", "People", "Meetings organised", "Meetings joined", "Joined each", *(n for _, n in TIMES)],
        intro=f"Over the {usage.ACTIVE_DAYS} days Microsoft's figures cover. Hours are people's time in meetings with "
        f"audio, video or sharing on, added up. Groups of under {FEWEST} people are put together, so nobody's own "
        "use shows.",
        empty="Nobody is in Microsoft's Teams figures.",
        about=("Name", "Group by"),
        group="Group by",
        ask="Group by",
        compare=False,
    )
    people = [t.by_id[i] for i in said]
    if 0 < len(people) < FEWEST:
        report.unavailable = f"Microsoft's Teams figures cover under {FEWEST} people here, too few to add up."
        return
    split: dict[str, list[tuple[str, list[dict]]]] = {}
    for label, name, them in grouped(t, people, PLACES):
        split.setdefault(label, []).append((name, them))
    shown: dict[str, list[tuple[str, list[dict]]]] = {}
    for label, groups in split.items():
        pooled = _pooled(groups)
        if _gives_away([*shown.values(), pooled]):
            report.notes.append(f"{label} can't be shown: beside the others, it would give away what a few people did.")
        else:
            shown[label] = pooled
    for label, groups in shown.items():
        for name, them in groups:
            total = {k: sum(said[u["_id"]][k] for u in them) for k in keys}
            each = round(total["attended"] / len(them), 1)
            hours = [round(total[k] / 3600, 1) for k, _ in TIMES]
            section.add([name, label, len(them), total["organised"], total["attended"], each, *hours])
    report.sections = [section]


@source(
    "teams-shared-with",
    "Organisations people share Teams channels with",
    "The other organisations whose shared channels people here work in, and who does.",
    ("m365_usage", "users", "tenant_profile"),
    needs=(FILES, IDENTITY, TENANT),
)
def teams_shared_with(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if (loaded := _people(snap, report, "teams")) is None:
        return
    t, rows = loaded
    ours = {(o.get("displayName") or "").casefold() for o in snap.objects("tenant_profile", "organization") or []}
    found: dict[str, list[str]] = {}
    for u, said in _listed(t, rows, "teams"):
        for name in said.get("sharedWith") or []:
            if name.casefold() not in ours:
                found.setdefault(name, []).append(account(u))
    section = Section(
        "Organisations people share Teams channels with",
        ["Organisation", "People", "Who"],
        intro=f"Shared channels only, not guests, over the {usage.ACTIVE_DAYS} days Microsoft's figures cover.",
        empty="Nobody worked in a channel shared with another organisation.",
        about=("Organisation",),
        compare=False,
    )
    for name in sorted(found, key=str.lower):
        section.add([name, len(found[name]), found[name]])
    report.sections = [section]


@source(
    "file-use",
    "What people do with files",
    "Files each person opened, synced and shared in OneDrive and on SharePoint sites in the last 30 days.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(FILES, IDENTITY, TENANT),
)
def file_use(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if (loaded := _people(snap, report, "onedrive", "sharepoint")) is None:
        return
    t, rows = loaded
    section = Section(
        "What people do with files",
        [
            "Account",
            "Department",
            "Where",
            "Last used",
            "Opened or edited",
            "Synced",
            "Shared inside",
            "Shared outside",
            "Pages visited",
        ],
        intro=f"How many files, over the {usage.ACTIVE_DAYS} days Microsoft's figures cover. Shared counts what was "
        "shared in those days, so it won't match what's shared now.",
        empty="Nobody is in Microsoft's figures.",
        about=("Account", "Where"),
        optional=("Pages visited",),
        unread=() if t.details else ("Department",),
        compare=False,
    )
    keys = ("files", "synced", "sharedInside", "sharedOutside")
    for part, where in (("onedrive", "OneDrive"), ("sharepoint", "SharePoint")):
        for u, said in _listed(t, rows, part):
            pages = _count(said.get("pages")) if part == "sharepoint" else ""
            counts = [_count(said.get(k)) for k in keys]
            who = [account(u), t.detail(u, "department"), where, said.get("last") or "Never"]
            section.add([*who, *counts, pages], person=u["_id"])
    report.sections = [section]


@source(
    "engage-use",
    "Who uses Viva Engage",
    "Who has Viva Engage and when they last used it.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def engage_use(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if (loaded := _people(snap, report, "engage")) is None:
        return
    t, rows = loaded
    section = Section(
        "Who uses Viva Engage",
        ["Account", "Department", "Has it", "Last used", "Sign-in"],
        intro="Viva Engage used to be called Yammer.",
        empty="Nobody has Viva Engage or has used it.",
        unread=() if t.details else ("Department",),
        compare=False,
    )
    for u, said in _listed(t, rows, "engage"):
        if said.get("licensed") or said.get("last"):
            has = "Yes" if said.get("licensed") else "No"
            section.add(
                [account(u), t.detail(u, "department"), has, said.get("last") or "Never", signs_in(u)], person=u["_id"]
            )
    report.sections = [section]


BY_DAY = (("any", "Any service"), *usage.SERVICES[:4], ("engage", "Viva Engage"))


@source(
    "people-by-day",
    "People using Microsoft 365 each day",
    "How many people used each service on each of the last 30 days.",
    ("m365_usage",),
    needs=(TENANT,),
)
def people_by_day(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = usage.status(snap)
    if status is None or "by_day" not in (status.get("read") or {}):
        report.unavailable = "This hasn't been read yet. Refresh Microsoft 365 usage on the client page."
        return
    if not status["read"]["by_day"]:
        report.unavailable = "Microsoft's report of active people by day couldn't be read, so this isn't known."
        return
    section = Section(
        "People using Microsoft 365 each day",
        ["Date", "Day", "Service", "People"],
        intro="Microsoft's own counts, which run a couple of days behind. They include accounts that are blocked now.",
        empty="Microsoft gave no days.",
        about=("Date", "Service"),
        compare=False,
    )
    days = sorted(snap.objects("m365_usage", "service_day") or [], key=lambda d: d.get("date") or "", reverse=True)
    for d in days:
        when = parse_day(d.get("date") or "")
        for key, name in BY_DAY:
            if when and (key != "engage" or d.get(key) is not None):
                section.add([when.isoformat(), f"{when:%A}", name, _count(d.get(key))])
    report.sections = [section]
