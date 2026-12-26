"""Rows for the entries about how much Microsoft 365 is used that no detail report has: use put together with
departments, licences and accounts. ``licences_joined.py`` has the entries.

Nothing here puts people in order of how much they do. Where Microsoft hides the names in a client's usage reports,
nobody can be matched to a department or a licence, so every one of these says that instead of showing nobody.
"""

from __future__ import annotations

from datetime import date, datetime

from ... import usage
from ...devices import parse_day, parse_ts
from ...licences import base_plan, sku_name
from ...snapshot import TenantSnapshot
from ...usage import ACTIVE_DAYS, APPS, PLATFORMS, SERVICES
from ..copilot import NOT_READ, _apps_used, _holders
from ..data_reports import DataReport, Section
from ..identity_reports import Money
from ..registry import source
from ..usage_reports import _load
from .licences_tables import (
    IDENTITY,
    TENANT,
    Tenant,
    account,
    bill_of,
    by_name,
    day,
    grouped,
    needs_details,
    share,
    signed_in,
    signs_in,
    tenant_of,
)

HIDDEN = "Microsoft hides people's names in this client's usage reports, so use can't be matched to anybody. "
PLACES = ("Department", "Office", "Company", "Country")
NEVER = "Never used"


def _read(snap: TenantSnapshot, report: DataReport) -> tuple[dict, dict[str, dict]] | None:
    """Usage status and everyone's use by sign-in name, or None with ``report.unavailable`` set."""
    loaded = _load(snap, report)
    if loaded is None:
        return None
    if loaded[0].get("concealed"):
        report.notice, report.unavailable = "", HIDDEN + usage.CONCEALED_NOTICE.partition("by name. ")[2]
        return None
    return loaded


def _of(u: dict, rows: dict[str, dict]) -> dict | None:
    return rows.get((u.get("userPrincipalName") or "").lower())


def _report_day(status: dict, now: datetime) -> date:
    return parse_day(status.get("reportDate") or "") or now.date()


@source(
    "use-by-department",
    "Use by department",
    "How many people in each department, office, company and country use each service, each Office app and Copilot.",
    ("m365_usage", "users", "user_details", "tenant_profile"),
    needs=(IDENTITY, TENANT),
)
def use_by_department(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _read(snap, report)
    t = tenant_of(snap, report) if loaded else None
    if t is None or needs_details(snap, report):
        return
    status, rows = loaded
    read = status.get("read") or {}
    section = Section(
        "Use by department",
        ["Name", "Group by", "Kind", "What", "Licensed", "Used it", "Not used", "Share"],
        intro=f"People who can sign in and are licensed for it, over the {ACTIVE_DAYS} days Microsoft's figures cover. "
        "Anybody those figures leave out isn't counted.",
        empty="Nobody who can sign in is licensed for any of these.",
        compare=False,
        group="Group by",
        ask="Group by",
    )
    people = [u for u in t.users if u.get("accountEnabled") is True and _of(u, rows)]
    for label, name, them in grouped(t, people, PLACES):
        use = [r for u in them if (r := _of(u, rows))]
        found = [
            (
                "Service",
                said,
                [
                    r
                    for r in use
                    if (usage.office_licensed(r) if key == "office" else (r["licensed"] or {}).get(key))
                    and usage.used(r, key) is not None
                ],
                lambda r, key=key: usage.used(r, key),
            )
            for key, said in SERVICES
        ]
        if read.get("copilot"):
            with_it = [r for r in use if r.get("copilotLicensed") is True]
            found.append(("Service", "Copilot", with_it, lambda r: r.get("copilotActive")))
        if read.get("apps"):
            # Microsoft doesn't say its apps report leaves out only people who used none, so they aren't counted.
            office = [r for r in use if usage.office_licensed(r) and r.get("platforms") is not None]
            found += [("App", said, office, lambda r, k=key: (r.get("apps") or {}).get(k)) for key, said in APPS]
            found += [
                (
                    "Where",
                    said,
                    [r for r in office if r["platforms"].get(key) is not None],
                    lambda r, k=key: r["platforms"][k],
                )
                for key, said in PLATFORMS
            ]
        for kind, what, licensed, used in found:
            if licensed:
                n = sum(bool(used(r)) for r in licensed)
                section.add([name, label, kind, what, len(licensed), n, len(licensed) - n, share(n, len(licensed))])
    report.sections = [section]


BANDS = ((30, "Under 30 days"), (90, "30 to 90 days"), (180, "90 to 180 days"))
LONGER = "Over 180 days"
NO_ROW = "Not in Microsoft's report"  # and not "yet": some are never in it
NOT_KNOWN = "Not known"


def _too_new(u: dict, sids: list[str], read: datetime) -> bool:
    """Whether every one of these licences was given too lately for Microsoft's reports to say if it's used."""
    ago = [usage.given(u, sid, read) for sid in sids]
    return bool(ago) and all(n is not None and n < usage.NEW_LICENCE_DAYS for n in ago)


def _band(last: str | None, ref: date) -> str:
    when = parse_day(last) if last else None
    if when is None:
        return NEVER
    ago = (ref - when).days
    return next((name for days, name in BANDS if ago < days), LONGER)


@source(
    "people-use",
    "When people last used Microsoft 365",
    "When each account last used anything, whether it can sign in, and what it's licensed for.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def people_use(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _read(snap, report)
    t = tenant_of(snap, report) if loaded else None
    if t is None:
        return
    status, rows = loaded
    ref, read = _report_day(status, now), snap.read_at("users", now)
    section = Section(
        "When people last used Microsoft 365",
        [
            "Account",
            "Department",
            "Sign-in",
            "Paid licences",
            "Last used",
            "Quiet for",
            "Not used yet",
            "Created",
            "Last sign-in",
        ],
        intro="The latest day each account used email, Teams, OneDrive, SharePoint or the Office apps. Some of it can "
        "happen without the person: a phone that still collects email, or a shared mailbox other people open. Not "
        "known is somebody Microsoft doesn't say has used the Office apps or not, or whose licences are all under "
        f"{usage.NEW_LICENCE_DAYS} days old.",
        empty="No account has a licence or has used Microsoft 365.",
        optional=("Not used yet", "Created"),
        unread=() if t.details else ("Department",),
        compare=False,
    )
    for u in by_name(t.users):
        row, paid = _of(u, rows), t.names(t.paid(u))
        if row is None:
            if paid:
                section.add(_use_row(t, u, paid, "", NO_ROW, []), key=u["_id"], person=u["_id"])
            continue
        last = {k: v for k, v in (row.get("lastActive") or {}).items() if v}
        if not paid and not last:
            continue
        has = {k for k, on in (row.get("licensed") or {}).items() if on}
        has |= {"office"} if usage.office_licensed(row) else set()
        unsaid = usage.used(row, "office") is None
        unused = [said for key, said in SERVICES if key in has - last.keys() and not (unsaid and key == "office")]
        latest = max(last.values(), default="")
        quiet = _band(latest, ref)
        if (unsaid and quiet != BANDS[0][1]) or (not latest and _too_new(u, t.paid(u), read)):
            quiet = NOT_KNOWN
        shown = latest or (NOT_KNOWN if quiet == NOT_KNOWN else NEVER)
        section.add(_use_row(t, u, paid, shown, quiet, unused), key=u["_id"], person=u["_id"])
    report.sections = [section]


def _use_row(t: Tenant, u: dict, paid: list[str], last: str, quiet: str, unused: list[str]) -> list:
    made = day(u.get("createdDateTime"))
    return [account(u), t.detail(u, "department"), signs_in(u), paid, last, quiet, unused, made, signed_in(u)]


# Plans whose apps are only on the web, so there's nothing to install.
WEB_ONLY = {"VISIOONLINE_PLAN1", "VISIO_PLAN1_DEPT", "PROJECT_P1", "PROJECTESSENTIALS", "PROJECT_PLAN1_DEPT"}


def _installs(t: Tenant, sid: str) -> str:
    """Which desktop app a licence lets somebody install, if any."""
    part = t.part(sid)
    if usage.WITHOUT_DESKTOP.keys() & {base_plan(part)}:
        return "Office"
    kind = t.kind(sid)
    return kind if kind in ("Visio", "Project") and part not in WEB_ONLY else ""


def _installed(row: dict | None, made: list[dict], new: bool) -> str:
    """Whether they've installed an app. A number Microsoft leaves blank isn't none. Its report on installs is of
    people who activated Office, so somebody with use but nothing there has none, unless their licence is ``new``."""
    counts = [a.get(k) for a in made for k in ("windows", "mac", "mobile")]
    if any(counts) or any(a.get("lastActivated") or a.get("shared") for a in made):
        return "Yes"
    return NOT_KNOWN if row is None or None in counts or new else "No"


def _computers(made: list[dict]) -> int | str:
    counts = [a.get(k) for a in made for k in ("windows", "mac")]
    return NOT_KNOWN if None in counts else sum(counts)


@source(
    "desktop-installs",
    "Desktop apps bought and installed",
    "Who has installed desktop Office, Visio or Project, with a licence for it or without one.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def desktop_installs(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _read(snap, report)
    t = tenant_of(snap, report) if loaded else None
    if t is None:
        return
    status, rows = loaded
    if not (status.get("read") or {}).get("activations"):
        report.unavailable = (
            "Microsoft's report of Office installs couldn't be read, so who installed what isn't known."
        )
        return
    section = Section(
        "Desktop apps bought and installed",
        ["Account", "App", "Licence", "Installed", "Last installed", "Computers", "Department", "Sign-in"],
        intro="Installed means signed in to on a computer, phone or tablet of their own or a shared one. Not known is "
        "somebody Microsoft's report leaves out or gives no numbers for, or given the licence in the last "
        f"{usage.NEW_LICENCE_DAYS} days with nothing installed yet.",
        empty="Nobody has a licence for a desktop app, or has installed one.",
        about=("Account", "App"),
        unread=() if t.details else ("Department",),
    )
    read = snap.read_at("users", now)
    for u in by_name(t.users):
        row = _of(u, rows)
        may: dict[str, list[str]] = {}
        for sid in t.held(u):
            if app := _installs(t, sid):
                may.setdefault(app, []).append(sid)
        done: dict[str, list[dict]] = {}
        for a in (row or {}).get("activations") or []:
            product = str(a.get("product") or "").upper()
            app = "Visio" if "VISIO" in product else "Project" if "PROJECT" in product else "Office"
            done.setdefault(app, []).append(a)
        for app in ("Office", "Visio", "Project"):
            if app not in may and app not in done:
                continue
            made = done.get(app, [])
            section.add(
                [
                    account(u),
                    app,
                    t.names(may.get(app, [])),
                    _installed(row, made, _too_new(u, may.get(app, []), read)),
                    max((a.get("lastActivated") or "" for a in made), default=""),
                    _computers(made),
                    t.detail(u, "department"),
                    signs_in(u),
                ],
                person=u["_id"],
            )
    report.sections = [section]


@source(
    "copilot-holders",
    "People with Copilot and what's around it",
    "Everyone with a Copilot licence: how much of it they use, the plan under it, their Outlook and when they got it.",
    ("m365_usage", "users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def copilot_holders(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _read(snap, report)
    t = tenant_of(snap, report) if loaded else None
    if t is None:
        return
    status, rows = loaded
    if not (status.get("read") or {}).get("copilot"):
        report.unavailable = NOT_READ.partition(" The licences below")[0]
        return
    ref = parse_day(status.get("copilotReportDate") or "") or _report_day(status, now)
    section = Section(
        "People with Copilot and what's around it",
        [
            "Person",
            "Department",
            "Copilot",
            "Last used",
            "Apps used",
            "How many apps",
            "Main plan",
            "Outlook out of support",
            "Given",
            "Sign-in",
        ],
        intro="Copilot needs a main plan under it, and isn't in an Outlook that's out of support. Given is when the "
        "licence last changed for them.",
        empty="Nobody here has a Copilot licence.",
        optional=("Outlook out of support", "Given"),
        unread=() if t.details else ("Department",),
        compare=False,
    )
    if not status["read"].get("mail_apps"):
        section.unread += ("Outlook out of support",)
    copilot = usage.copilot_skus(list(t.skus.values()))
    for h in _holders(snap, rows, copilot, False):
        if h.user is None:
            continue
        listed = bool((h.row or {}).get("copilotLicensed"))
        state = "Used lately" if h.active else "Not used lately" if h.last_used else NEVER if listed else NOT_KNOWN
        apps = _apps_used(h, ref) if h.row else []
        given = [
            s.get("updated")
            for s in h.user.get("licenceStates") or []
            if isinstance(s, dict) and s.get("skuId") == (h.sku or {}).get("skuId")
        ]
        section.add(
            [
                h.label,
                t.detail(h.user, "department"),
                state,
                day(h.last_used) if h.last_used else "",
                apps,
                len(apps),
                t.names(s for s in t.held(h.user) if t.is_main(s)),
                usage.old_outlook(h.row or {}, now.date()),
                day(max((g for g in given if parse_ts(g)), default=None)),
                signs_in(h.user),
            ],
            key=h.user["_id"],
            person=h.user["_id"],
        )
    report.sections = [section]


@source(
    "licence-cost-of-use",
    "What each licence costs for the people who use it",
    "Each paid licence's monthly cost, shared between the people with it who used Microsoft 365 lately.",
    ("m365_usage", "users", "tenant_profile"),
    needs=(IDENTITY, TENANT),
    staff_only=True,
)
def cost_of_use(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    loaded = _read(snap, report)
    bill = bill_of(snap, report) if loaded else None
    if bill is None:
        return
    t, (_, rows) = bill.t, loaded
    section = Section(
        "What each licence costs for the people who use it",
        [
            "Main plan",
            "People with it",
            "Used Microsoft 365",
            "Not used",
            NOT_KNOWN,
            "Price / month",
            "For each who did / month",
        ],
        intro=f"Main plans only: Microsoft doesn't say who uses the rest. Used is over the {ACTIVE_DAYS} days its "
        "figures cover, and not known is anybody they leave something out about, so the last figure could be lower.",
        empty="Nobody has a paid main plan.",
        compare=False,
    )
    for sid in sorted(t.skus, key=lambda s: t.name(s).lower()):
        people = [u for u in t.users if sid in t.paid(u)] if t.is_main(sid) else []
        if not people:
            continue
        use = [_of(u, rows) for u in people]
        idle = [None if r is None else usage.used_nothing(r) for r in use]
        n = idle.count(False)
        each = bill.each(sid)
        if each is None:
            costs: list = ["Not priced", "Not priced"]
        else:
            costs = [
                bill.money(each),
                Money(each * len(people) / n, bill.currency) if n else NOT_KNOWN if None in idle else "Nobody used it",
            ]
        section.add([sku_name(t.part(sid)), len(people), n, idle.count(True), idle.count(None), *costs])
    report.sections = [section]
