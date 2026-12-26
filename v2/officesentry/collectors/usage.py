"""Microsoft 365 usage: who actually uses email, Teams, OneDrive, SharePoint and the Office apps.

Reads Microsoft's per-person usage reports (Reports.Read.All, GET only) and
merges them into one row per person. The licence right-sizing and usage
reports, and any page about one account, read that row through ``usage.py``.

A number Microsoft leaves blank is stored as None: not known, which isn't 0 and doesn't make anyone's licence unused.

Microsoft's usage reports run a couple of days behind. When the tenant's
"Display concealed user, group, and site names" setting is on, names come back
as 32-character codes; the codes match across reports, so the merge still works.
"""

from __future__ import annotations

import re
from datetime import timedelta

from .. import clouds
from ..devices import parse_day
from ..graph import GraphError, PermissionMissing
from ..snapshot import TenantSnapshot
from ..usage import (
    ACTIVE_DAYS,
    APPS,
    COLLECTOR,
    COPILOT,
    COPILOT_APPS,
    COPILOT_WEEK,
    DETAIL,
    PLATFORMS,
    SERVICES,
    blocked,
    concealed,
    desktop_use,
    part_for_product,
)
from ..usage import licensed as is_licensed
from ..values import int_or_none, sum_or_none, to_int
from .base import Collector, RunContext, register
from .connection import awaiting

PERIOD = f"D{ACTIVE_DAYS}"
JSON = {"$format": "application/json"}  # v1.0 only returns CSV; beta returns JSON
ACTIVE_USERS = f"/reports/getOffice365ActiveUserDetail(period='{PERIOD}')"
APP_USERS = f"/reports/getM365AppUserDetail(period='{PERIOD}')"
ACTIVATIONS = "/reports/getOffice365ActivationsUserDetail"
EMAIL = f"/reports/getEmailActivityUserDetail(period='{PERIOD}')"
TEAMS = f"/reports/getTeamsUserActivityUserDetail(period='{PERIOD}')"
# What each person does in a service, for the report library. Kept apart from the rows above (``DETAIL``).
DEVICES = f"/reports/getTeamsDeviceUsageUserDetail(period='{PERIOD}')"
ONEDRIVE = f"/reports/getOneDriveActivityUserDetail(period='{PERIOD}')"
SHAREPOINT = f"/reports/getSharePointActivityUserDetail(period='{PERIOD}')"
# How many people used each service on each day of the period.
BY_DAY = f"/reports/getOffice365ActiveUserCounts(period='{PERIOD}')"
# Which mail apps each person connected with, and the Outlook versions.
MAIL_APPS = f"/reports/getEmailAppUsageUserDetail(period='{PERIOD}')"
# When each mailbox was last used, for the shared ones: nobody signs in to those, so they're in no other report.
MAILBOXES = f"/reports/getMailboxUsageDetail(period='{PERIOD}')"
# Copilot's report doesn't accept D30; D90 still gives each person's last activity date.
COPILOT_USAGE = "/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period='D90')"
# How many people with Copilot used it each day, per app, for Microsoft's last 90 days.
COPILOT_TREND = "/copilot/reports/getMicrosoft365CopilotUserCountTrend(period='D90')"
# Each person's Copilot actions on one day, for one of the eight days up to the report's refresh date. Read for
# the ``COPILOT_WEEK`` days to the refresh date. It takes no OData parameters, so not even $format.
COPILOT_BY_DATE = "/copilot/reports/getMicrosoft365CopilotUsageUserDetailByDate(date={date})"

REPORT_SETTINGS = "ReportSettings.Read.All"  # added in 2.2: says outright whether names are concealed

# Office365ActiveUserDetail field prefix per service key.
FIELDS = {"exchange": "exchange", "teams": "teams", "onedrive": "oneDrive", "sharepoint": "sharePoint"}
# EmailAppUsageUserDetail field per mail app key (``usage.MAIL_APPS``).
MAIL_FIELDS = {
    "windows": "outlookForWindows",
    "mac": "outlookForMac",
    "mobile": "outlookForMobile",
    "web": "outlookForWeb",
    "macMail": "mailForMac",
    "otherMobile": "otherForMobile",
    "pop": "pop3App",
    "imap": "imap4App",
    "smtp": "smtpApp",
}


OLD_PHONES = "windows10Mobile"
DAY = "service_day"  # moves every night, as usage.DETAIL does: in snapshots, never in the daily history
# TeamsDeviceUsageUserDetail field per device (``usage.TEAMS_DEVICES``).
DEVICE_FIELDS = {
    "windows": "usedWindows",
    "mac": "usedMac",
    "linux": "usedLinux",
    "chromeos": "usedChromeOS",
    "web": "usedWeb",
    "iphone": "usediOS",
    "android": "usedAndroidPhone",
}
MEETING_FIELDS = {"organised": "meetingsOrganizedCount", "attended": "meetingsAttendedCount"}
TIME_FIELDS = {"audio": "audioDuration", "video": "videoDuration", "screen": "screenShareDuration"}
FILE_FIELDS = {
    "files": "viewedOrEditedFileCount",
    "synced": "syncedFileCount",
    "sharedInside": "sharedInternallyFileCount",
    "sharedOutside": "sharedExternallyFileCount",
}
DAY_FIELDS = {
    "any": "office365",
    "exchange": "exchange",
    "teams": "teams",
    "onedrive": "oneDrive",
    "sharepoint": "sharePoint",
    "engage": "yammer",
}
_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.\d+)?S)?)?")


def _day(value) -> str | None:
    day = parse_day(value) if value else None
    return day.isoformat() if day else None


def _recent(last: str | None, report_date: str | None) -> bool:
    """Active within the period, counted back from the date Microsoft last refreshed the report."""
    last_day, ref = parse_day(last) if last else None, parse_day(report_date) if report_date else None
    if last_day is None:
        return False
    return ref is None or last_day > ref - timedelta(days=ACTIVE_DAYS)


def _new_row(upn: str, report_date: str | None) -> dict:
    return {
        "upn": upn,
        "name": None,
        "concealed": concealed(upn),
        "reportDate": report_date,
        "products": [],
        "licensed": {k: False for k in FIELDS},
        "lastActive": {k: None for k, _ in SERVICES},
        "active": {k: False for k, _ in SERVICES},
        "platforms": None,
        "apps": {},
        "activations": [],
        "email": None,
        "teamsCounts": None,
        "mailApps": None,
        "copilotLastActive": None,
        "copilotActive": None,
        # Only people with a Copilot licence are in Copilot's report; for them, the last day they used it in
        # each app (``usage.COPILOT_APPS`` keys).
        "copilotLicensed": False,
        "copilotApps": None,
        # Copilot actions and days used over the days ``usage_status.copilotWeek`` names (None: not read).
        "copilotWeek": None,
    }


def merge_active_users(items: list[dict]) -> dict[str, dict]:
    """One row per person from Office365ActiveUserDetail: licences and last activity per service."""
    rows: dict[str, dict] = {}
    for r in items:
        upn = r.get("userPrincipalName")
        if not upn or r.get("isDeleted"):
            continue
        row = _new_row(upn, r.get("reportRefreshDate"))
        row["name"] = None if row["concealed"] else r.get("displayName")
        row["products"] = [p for p in r.get("assignedProducts") or [] if p]
        for key, prefix in FIELDS.items():
            row["licensed"][key] = bool(r.get(f"has{prefix[0].upper()}{prefix[1:]}License"))
            last = _day(r.get(f"{prefix}LastActivityDate"))
            row["lastActive"][key] = last
            row["active"][key] = _recent(last, row["reportDate"])
        rows[upn.lower()] = row
    return rows


def _row(rows: dict[str, dict], r: dict) -> dict | None:
    """The person's row from the active users report; other reports only add detail to it."""
    upn = r.get("userPrincipalName")
    if not upn or r.get("isDeleted"):
        return None
    return rows.get(upn.lower())


def merge_apps(rows: dict[str, dict], items: list[dict]) -> None:
    """Office apps by platform from M365AppUserDetail: which apps each person used, and where."""
    for r in items:
        row = _row(rows, r)
        if row is None:
            continue
        details = next(
            (d for d in r.get("details") or [] if to_int(d.get("reportPeriod")) == ACTIVE_DAYS),
            (r.get("details") or [{}])[0],
        )
        # True, False, or None where Microsoft doesn't say.
        row["platforms"] = {k: None if details.get(k) in (None, "") else bool(details[k]) for k, _ in PLATFORMS}
        row["apps"] = {app: [p for p, _ in PLATFORMS if details.get(f"{app}{p[0].upper()}{p[1:]}")] for app, _ in APPS}
        row["apps"] = {app: where for app, where in row["apps"].items() if where or details.get(app)}
        last = _day(r.get("lastActivityDate"))
        row["lastActive"]["office"] = last
        row["active"]["office"] = any(row["platforms"].values()) or _recent(last, r.get("reportRefreshDate"))


def merge_activations(rows: dict[str, dict], items: list[dict]) -> None:
    """Office installs per person: which product, on how many PCs, Macs and phones."""
    for r in items:
        row = _row(rows, r)
        if row is None:
            continue
        row["activations"] = [
            {
                "product": a.get("productType"),
                "windows": int_or_none(a.get("windows")),
                "mac": int_or_none(a.get("mac")),
                # Windows phones ended in 2019, so one left blank doesn't hide the others.
                "mobile": sum_or_none(
                    [*(int_or_none(a.get(k)) for k in ("ios", "android")), to_int(a.get(OLD_PHONES))]
                ),
                "shared": None if a.get("activatedOnSharedComputer") is None else bool(a["activatedOnSharedComputer"]),
                "lastActivated": _day(a.get("lastActivatedDate")),
            }
            for a in r.get("userActivationCounts") or []
        ]


def merge_email(rows: dict[str, dict], items: list[dict]) -> None:
    for r in items:
        row = _row(rows, r)
        if row is not None:
            row["email"] = {
                "sent": int_or_none(r.get("sendCount")),
                "received": int_or_none(r.get("receiveCount")),
                "read": int_or_none(r.get("readCount")),
            }
            if not row["name"] and not row["concealed"]:
                row["name"] = r.get("displayName")


def _versions(value) -> list[str]:
    """An email apps report cell: the versions seen ("Outlook 2016", or "Undetermined"), or none when unused."""
    if isinstance(value, str):
        value = value.split(";")
    if not isinstance(value, list):
        return []
    return sorted({v.strip() for v in value if isinstance(v, str) and v.strip()})


def merge_mail_apps(rows: dict[str, dict], items: list[dict]) -> None:
    """Which mail apps each person connected with, from EmailAppUsageUserDetail."""
    for r in items:
        row = _row(rows, r)
        if row is not None:
            row["mailApps"] = {key: _versions(r.get(field)) for key, field in MAIL_FIELDS.items()}


def merge_teams(rows: dict[str, dict], items: list[dict]) -> None:
    for r in items:
        if r.get("isExternal"):
            continue
        row = _row(rows, r)
        if row is not None:
            row["teamsCounts"] = {
                "messages": sum_or_none(
                    int_or_none(r.get(k)) for k in ("teamChatMessageCount", "privateChatMessageCount")
                ),
                "calls": int_or_none(r.get("callCount")),
                "meetings": int_or_none(r.get("meetingCount")),
            }


def merge_copilot(rows: dict[str, dict], items: list[dict]) -> str | None:
    """Each Copilot holder's last use, overall and per app. Returns the date Microsoft last refreshed the report."""
    refreshed = None
    for r in items:
        refreshed = max(refreshed or "", _day(r.get("reportRefreshDate")) or "") or None
        row = _row(rows, r)
        if row is not None:
            row["copilotLastActive"] = _day(r.get("lastActivityDate"))
            row["copilotActive"] = _recent(row["copilotLastActive"], r.get("reportRefreshDate"))
            row["copilotLicensed"] = True
            row["copilotApps"] = {key: _day(r.get(f"{prefix}LastActivityDate")) for key, _, prefix, _ in COPILOT_APPS}
    return refreshed


def seconds(value) -> int | None:
    """A length of time as Microsoft writes it, "PT1H2M3S" or "01:02:03", in seconds. None for a blank and anything
    else: not known, which isn't none."""
    text = value.strip() if isinstance(value, str) else ""
    if (found := _DURATION.fullmatch(text)) and any(found.groups()):
        return sum(int(n or 0) * size for n, size in zip(found.groups(), (86400, 3600, 60, 1), strict=True))
    if found := re.fullmatch(r"(\d+):(\d\d):(\d\d)(?:\.\d+)?", text):
        return sum(int(n) * size for n, size in zip(found.groups(), (3600, 60, 1), strict=True))
    return None


def _detail(rows: dict[str, dict], details: dict[str, dict], r: dict) -> dict | None:
    """Somebody's detail row, made the first time. As for the rest, only for people the active users report has."""
    if _row(rows, r) is None:
        return None
    upn = r["userPrincipalName"]
    empty = {"upn": upn, "engage": None, "teams": None, "devices": None, "onedrive": None, "sharepoint": None}
    return details.setdefault(upn.lower(), empty)


def detail_engage(rows: dict[str, dict], details: dict[str, dict], items: list[dict]) -> None:
    """Viva Engage, which Microsoft's reports still call Yammer, from the active users report."""
    for r in items:
        row = _detail(rows, details, r)
        if row is not None and "hasYammerLicense" in r:
            row["engage"] = {"licensed": bool(r["hasYammerLicense"]), "last": _day(r.get("yammerLastActivityDate"))}


def detail_teams(rows: dict[str, dict], details: dict[str, dict], items: list[dict]) -> None:
    """Meetings and time in calls from the Teams report, and who their shared channels are shared with."""
    for r in items:
        row = None if r.get("isExternal") else _detail(rows, details, r)
        if row is not None:
            names = r.get("sharedChannelTenantDisplayNames")
            names = names if isinstance(names, list) else re.split(r"[;,]", names) if isinstance(names, str) else []
            row["teams"] = {
                **{key: int_or_none(r.get(field)) for key, field in MEETING_FIELDS.items()},
                **{key: seconds(r.get(field)) for key, field in TIME_FIELDS.items()},
                "sharedWith": sorted({n.strip() for n in names if isinstance(n, str) and n.strip()}),
            }


def detail_devices(rows: dict[str, dict], details: dict[str, dict], items: list[dict]) -> None:
    for r in items:
        row = _detail(rows, details, r)
        if row is not None:
            said = {key: r.get(field) for key, field in DEVICE_FIELDS.items()}
            row["devices"] = {
                "last": _day(r.get("lastActivityDate")),
                "used": [key for key, used in said.items() if used is True],
                "known": all(isinstance(used, bool) for used in said.values()),
            }


def _detail_files(service: str):
    def merge(rows: dict[str, dict], details: dict[str, dict], items: list[dict]) -> None:
        for r in items:
            row = _detail(rows, details, r)
            if row is not None:
                row[service] = {
                    "last": _day(r.get("lastActivityDate")),
                    **{key: int_or_none(r.get(field)) for key, field in FILE_FIELDS.items()},
                    **({"pages": int_or_none(r.get("visitedPageCount"))} if service == "sharepoint" else {}),
                }

    return merge


detail_onedrive, detail_sharepoint = _detail_files("onedrive"), _detail_files("sharepoint")


def service_days(items: list[dict]) -> list[tuple[str, dict]]:
    """One object a day: how many people used each service. Not known for one this cloud doesn't have."""
    days = {}
    for r in items:
        if day := _day(r.get("reportDate")):
            days[day] = {"date": day, **{key: int_or_none(r.get(field)) for key, field in DAY_FIELDS.items()}}
    return sorted(days.items())


def copilot_days(items: list[dict]) -> list[tuple[str, dict]]:
    """One object per day from Copilot's daily counts: people with Copilot, how many used it, and in each app."""
    days: dict[str, dict] = {}
    for item in items:
        for d in (item.get("adoptionByDate") if isinstance(item, dict) else None) or []:
            day = _day(d.get("reportDate")) if isinstance(d, dict) else None
            if day:
                days[day] = {
                    "date": day,
                    "enabled": int_or_none(d.get("anyAppEnabledUsers")),
                    "active": int_or_none(d.get("anyAppActiveUsers")),
                    "apps": {key: int_or_none(d.get(f"{prefix}ActiveUsers")) for key, _, _, prefix in COPILOT_APPS},
                }
    return sorted(days.items())


def merge_copilot_day(rows: dict[str, dict], items: list[dict]) -> None:
    """Add one day of each Copilot holder's actions, and whether they used Copilot that day."""
    for r in items:
        row = _row(rows, r) if isinstance(r, dict) else None
        if row is None or not row["copilotLicensed"]:
            continue
        week = row["copilotWeek"] or {"actions": 0, "days": 0}
        used = r.get("isActive")
        row["copilotWeek"] = {
            "actions": sum_or_none((week["actions"], int_or_none(r.get("allAppsCopilotActionCount")))),
            "days": sum_or_none((week["days"], int(used) if isinstance(used, bool) else None)),
        }


def _has_copilot(rows: dict[str, dict]) -> bool:
    return any(part_for_product(p) == COPILOT for row in rows.values() for p in row["products"])


@register
class Usage(Collector):
    key = COLLECTOR
    title = "Microsoft 365 usage"
    description = (
        f"Who used email, Teams, OneDrive, SharePoint and the Office apps in the last {ACTIVE_DAYS} "
        "days, from Microsoft's usage reports."
    )
    permissions = ("Reports.Read.All", REPORT_SETTINGS)

    def collect(self, ctx: RunContext) -> None:
        details: dict[str, dict] = {}
        try:
            people = ctx.paged(ctx.graph.get_all(ACTIVE_USERS, JSON, version="beta"))
            rows = merge_active_users(people)
        except PermissionMissing as exc:
            ctx.warn(f"Microsoft 365 usage reports aren't available: {exc.message}")
            ctx.objects("usage_status", [("status", {"available": False, "reason": "permission"})])
            return
        read = {}
        cloud = clouds.of(ctx.tenant)
        if not clouds.missing(cloud, "usage.engage"):
            detail_engage(rows, details, people)

        def teams(rows: dict[str, dict], items: list[dict]) -> None:
            merge_teams(rows, items)
            detail_teams(rows, details, items)

        def detail(merge):
            return lambda rows, items: merge(rows, details, items)

        for name, path, merge in (
            ("apps", APP_USERS, merge_apps),
            ("activations", ACTIVATIONS, merge_activations),
            ("email", EMAIL, merge_email),
            ("teams", TEAMS, teams),
            ("mail_apps", MAIL_APPS, merge_mail_apps),
            ("devices", DEVICES, detail(detail_devices)),
            ("onedrive_use", ONEDRIVE, detail(detail_onedrive)),
            ("sharepoint_use", SHAREPOINT, detail(detail_sharepoint)),
            ("by_day", BY_DAY, lambda _, items: ctx.objects(DAY, service_days(items))),
        ):
            if why := clouds.missing(cloud, f"usage.{name}"):
                read[name] = False
                ctx.warn(why)
                continue
            try:
                merge(rows, ctx.paged(ctx.graph.get_all(path, JSON, version="beta")))
                read[name] = True
            except GraphError as exc:
                read[name] = False
                ctx.warn(f"Usage report unavailable ({name}): {exc.message}")
        read["mailboxes"] = self._shared_mailboxes(ctx, cloud)
        copilot_date = week = None
        if why := clouds.missing(cloud, "usage.copilot"):
            read["copilot"] = False
            ctx.log(why)  # nobody there can hold Copilot, so it isn't worth a warning
        else:
            try:
                copilot_date = merge_copilot(rows, ctx.paged(ctx.graph.get_all(COPILOT_USAGE, JSON, version="beta")))
                read["copilot"] = True
                if any(r["copilotLicensed"] for r in rows.values()):
                    read["copilot_trend"] = self._copilot_trend(ctx)
                    week = self._copilot_week(ctx, rows, copilot_date)
                    read["copilot_week"] = week is not None
            except GraphError as exc:
                read["copilot"] = False
                if _has_copilot(rows):  # only matters when someone holds Copilot
                    ctx.warn(f"Copilot usage report unavailable: {exc.message}")
                else:
                    ctx.log(f"Copilot usage report unavailable: {exc.message}")

        setting = self._conceal_setting(ctx)
        hidden = setting is True or any(r["concealed"] for r in rows.values())
        report_date = max((r["reportDate"] for r in rows.values() if r["reportDate"]), default=None)
        ctx.objects(
            "usage_status",
            [
                (
                    "status",
                    {
                        "available": True,
                        "concealed": hidden,
                        # The tenant's "Display concealed user, group, and site names" setting (None: not read).
                        "concealSetting": setting,
                        "reportDate": report_date,
                        "copilotReportDate": copilot_date,
                        # The days Copilot actions were read for (``copilotWeek`` on each row), or None.
                        "copilotWeek": week,
                        "days": ACTIVE_DAYS,
                        "read": read,
                    },
                )
            ],
        )
        if hidden:
            ctx.log("Microsoft is concealing names in usage reports; people show as codes", "warning")
        ctx.objects("user_usage", list(rows.items()))
        ctx.objects(DETAIL, sorted(details.items()))

        # As the usage report counts them: accounts blocked from sign-in can't use anything, so they're left out.
        disabled = blocked(TenantSnapshot(ctx.conn, ctx.tenant))
        licensed = [r for upn, r in rows.items() if is_licensed(r) and upn not in disabled]
        ctx.metric("usage.people", len(licensed))
        ctx.metric("usage.active", sum(any(r["active"].values()) for r in licensed))
        for key, _ in SERVICES:
            ctx.metric(f"usage.active.{key}", sum(r["active"][key] for r in rows.values()))
        if read["copilot"]:
            holders = [r for upn, r in rows.items() if r["copilotLicensed"] and upn not in disabled]
            ctx.metric("copilot.licensed", len(holders))
            ctx.metric("copilot.active", sum(bool(r["copilotActive"]) for r in holders))
            # A day's total with part of it missing is left out: a gap in the history, not a drop.
            actions = sum_or_none((r["copilotWeek"] or {"actions": None})["actions"] for r in holders)
            if week and actions is not None:
                ctx.metric("copilot.actions_7d", actions)
        if read["apps"]:
            desktop = [desktop_use(r) for r in rows.values() if r["platforms"] is not None]
            if None not in desktop:
                ctx.metric("usage.desktop_apps", sum(desktop))

    @staticmethod
    def _shared_mailboxes(ctx: RunContext, cloud) -> bool:
        """When each shared, room and equipment mailbox was last used, by its address in the mailbox snapshot."""
        if clouds.missing(cloud, "usage.email"):  # said once already, with the email report
            return False
        boxes = {}
        for m in TenantSnapshot(ctx.conn, ctx.tenant).objects("mailboxes", "mailbox") or []:
            if m.get("RecipientTypeDetails") != "UserMailbox":
                for name in (m.get("UserPrincipalName"), m.get("PrimarySmtpAddress")):
                    if isinstance(name, str) and name:
                        boxes[name.lower()] = m["_id"]
        try:
            items = ctx.paged(ctx.graph.get_all(MAILBOXES, JSON, version="beta"))
        except GraphError as exc:
            ctx.warn(f"Usage report unavailable (mailboxes): {exc.message}")
            return False
        found = {}
        for r in items:
            box = boxes.get(str(r.get("userPrincipalName") or "").lower())
            if box and not r.get("isDeleted"):
                found[box] = {
                    "mailboxId": box,
                    "lastActivity": _day(r.get("lastActivityDate")),
                    "reportDate": _day(r.get("reportRefreshDate")),
                }
        ctx.objects("shared_mailbox_usage", list(found.items()))
        return True

    @staticmethod
    def _copilot_trend(ctx: RunContext) -> bool:
        """Copilot's daily counts, for the Copilot report's chart. Only asked for when someone holds Copilot."""
        try:
            days = copilot_days(ctx.paged(ctx.graph.get_all(COPILOT_TREND, JSON, version="beta")))
        except GraphError as exc:
            ctx.log(f"Copilot's daily counts weren't readable: {exc.message}", "warning")
            return False
        ctx.objects("copilot_day", days)
        return True

    @staticmethod
    def _copilot_week(ctx: RunContext, rows: dict[str, dict], refreshed: str | None) -> dict | None:
        """Each Copilot holder's actions and days used over the ``COPILOT_WEEK`` days to the report's refresh
        date, one call a day (Microsoft's preview report): the days read, or None when none could be. A day
        Microsoft won't give is left out; any other error leaves the whole week out, so no total is short."""
        end = parse_day(refreshed)
        if end is None:
            return None
        read = []
        for back in range(COPILOT_WEEK):
            day = (end - timedelta(days=back)).isoformat()
            try:
                items = ctx.paged(ctx.graph.get_all(COPILOT_BY_DATE.format(date=day), version="beta"))
            except GraphError as exc:
                if exc.status in (400, 404):
                    ctx.log(f"Copilot actions for {day} aren't offered: {exc.message}")
                    continue
                ctx.log(f"Copilot actions weren't readable: {exc.message}", "warning")
                read = []
                break
            merge_copilot_day(rows, items)
            read.append(day)
        for r in rows.values():
            if not read:
                r["copilotWeek"] = None
            elif r["copilotLicensed"] and r["copilotWeek"] is None:
                # Microsoft doesn't say the daily report leaves out people who did nothing. Its main one has every
                # holder and when they last used Copilot: before these days, or never, is none.
                none = 0 if (r["copilotLastActive"] or "") < min(read) else None
                r["copilotWeek"] = {"actions": none, "days": none}
        return {"from": min(read), "to": max(read), "days": len(read)} if read else None

    @staticmethod
    def _conceal_setting(ctx: RunContext) -> bool | None:
        """Whether the tenant conceals names in usage reports, from its report settings. None while the client
        hasn't approved the permission or the settings can't be read: the codes in the reports still tell."""
        if awaiting(ctx, REPORT_SETTINGS):
            return None
        try:
            return bool(ctx.graph.get("/admin/reportSettings").get("displayConcealedNames"))
        except GraphError as exc:
            ctx.log(f"The usage report settings weren't readable: {exc.message}")
            return None
