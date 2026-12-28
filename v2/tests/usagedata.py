"""Microsoft 365 usage report payloads, in the shape the beta JSON reports return (recorded from a real tenant)."""

import json
import re
from datetime import UTC, datetime, timedelta

import responses

from officesentry.graph import GRAPH_ROOT

BETA = f"{GRAPH_ROOT}/beta"
PLATFORMS = ("Windows", "Mac", "Mobile", "Web")
APPS = ("outlook", "word", "excel", "powerPoint", "oneNote", "teams")


def days_ago(n: int | None) -> str | None:
    return None if n is None else (datetime.now(UTC) - timedelta(days=n)).date().isoformat()


REFRESHED = days_ago(2)


def active_user(
    upn, products, *, name=None, exchange=None, teams=None, onedrive=None, sharepoint=None, deleted=False, licensed=True
):
    row = {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "displayName": name or upn.split("@")[0].title(),
        "isDeleted": deleted,
        "deletedDate": None,
        "assignedProducts": products,
        "hasSkypeForBusinessLicense": False,
        "hasYammerLicense": False,
        "skypeForBusinessLastActivityDate": None,
        "yammerLastActivityDate": None,
    }
    for prefix, last in (("exchange", exchange), ("teams", teams), ("oneDrive", onedrive), ("sharePoint", sharepoint)):
        row[f"has{prefix[0].upper()}{prefix[1:]}License"] = licensed
        row[f"{prefix}LastActivityDate"] = days_ago(last)
        row[f"{prefix}LicenseAssignDate"] = days_ago(400) if licensed else None
    return row


def app_user(upn, last=None, **used):
    """``used``: app name -> platforms, e.g. word=("Windows", "Web")."""
    details = {"reportPeriod": 30, **{p.lower(): False for p in PLATFORMS}, **{a: False for a in APPS}}
    for app in APPS:
        for p in PLATFORMS:
            details[f"{app}{p}"] = p in used.get(app, ())
        details[app] = bool(used.get(app))
    for p in PLATFORMS:
        details[p.lower()] = any(p in v for v in used.values())
    return {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "lastActivationDate": "",
        "lastActivityDate": days_ago(last) or "",
        "details": [details],
    }


ACTIVE_USERS = [
    # Email only on Business Premium: could move to Exchange Online.
    active_user("ann@x.com", ["MICROSOFT 365 BUSINESS PREMIUM", "MICROSOFT POWER AUTOMATE FREE"], exchange=1),
    # Disabled account: Licence waste covers it.
    active_user("bob@x.com", ["MICROSOFT 365 BUSINESS PREMIUM"]),
    # Business Standard, web apps only: could move to Business Basic.
    active_user("carol@x.com", ["MICROSOFT 365 BUSINESS STANDARD"], exchange=2, teams=3, onedrive=10),
    # Nothing used at all.
    active_user("dan@x.com", ["MICROSOFT 365 BUSINESS STANDARD"], exchange=120),
    # Uses everything but SharePoint.
    active_user("erin@x.com", ["OFFICE 365 E3"], exchange=1, teams=1, onedrive=4),
    active_user("left@x.com", ["OFFICE 365 E3"], deleted=True),
    active_user("free@x.com", ["MICROSOFT POWER AUTOMATE FREE"], licensed=False),
]
APP_USERS = [
    app_user("ann@x.com", 1, outlook=("Web",)),
    app_user("carol@x.com", 3, outlook=("Web",), word=("Web",), teams=("Web", "Mobile")),
    app_user("bob@x.com"),
    app_user("dan@x.com"),
    app_user("erin@x.com", 1, outlook=("Windows",), word=("Windows",), excel=("Windows", "Mac")),
]
ACTIVATIONS = [
    {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": "erin@x.com",
        "displayName": "Erin",
        "userActivationCounts": [
            {
                "productType": "MICROSOFT 365 APPS FOR ENTERPRISE",
                "lastActivatedDate": days_ago(200),
                "windows": 1,
                "mac": 1,
                "windows10Mobile": 0,
                "ios": 1,
                "android": 0,
                "activatedOnSharedComputer": False,
            }
        ],
    },
]


def email_user(upn, sent=0, received=0, read=None):
    """Microsoft lists everyone with a mailbox and a licence, so some have 0 of each."""
    return {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "displayName": upn.split("@")[0].title(),
        "isDeleted": False,
        "lastActivityDate": days_ago(1) if sent else None,
        "sendCount": sent,
        "receiveCount": received,
        "readCount": received if read is None else read,
        "meetingCreatedCount": 0,
        "meetingInteractedCount": 0,
        "assignedProducts": [],
        "reportPeriod": "30",
    }


def teams_user(upn, chats=0, private=0, calls=0, meetings=0, *, organised=0, minutes=(0, 0, 0), shared_with=""):
    """``chats`` are messages in channels, ``private`` the ones in chats. ``minutes`` are of audio, video and screen
    sharing in meetings."""
    return {
        "reportRefreshDate": REFRESHED,
        "userId": "00000000-0000-0000-0000-000000000000",
        "userPrincipalName": upn,
        "lastActivityDate": days_ago(1) if chats or private or calls or meetings else None,
        "isDeleted": False,
        "isExternal": False,
        "assignedProducts": [],
        "teamChatMessageCount": chats,
        "privateChatMessageCount": private,
        "callCount": calls,
        "meetingCount": meetings,
        "meetingsAttendedCount": meetings,
        "meetingsOrganizedCount": organised,
        **{
            f"{what}Duration": f"PT{n // 60}H{n % 60}M0S" if n else "PT0S"
            for what, n in zip(("audio", "video", "screenShare"), minutes, strict=True)
        },
        "sharedChannelTenantDisplayNames": shared_with,
        "isLicensed": True,
        "reportPeriod": "30",
    }


EMAIL = [
    email_user("ann@x.com", 40, 300),
    email_user("bob@x.com"),
    email_user("carol@x.com", 12, 80),
    email_user("dan@x.com"),
    email_user("erin@x.com", 70, 500),
]
TEAMS = [
    teams_user("ann@x.com"),
    teams_user("bob@x.com"),
    teams_user("carol@x.com", 5, 10, 1, 2),
    teams_user("dan@x.com"),
    teams_user("erin@x.com", 20, 40, 1, 9),
]


def teams_device_user(upn, last=None, *used):
    """``used``: Microsoft's names for what they used Teams on, e.g. "Windows", "iOS", "AndroidPhone"."""
    on = ("Web", "WindowsPhone", "iOS", "Mac", "AndroidPhone", "Windows", "ChromeOS", "Linux")
    return {
        "reportRefreshDate": REFRESHED,
        "userId": "00000000-0000-0000-0000-000000000000",
        "userPrincipalName": upn,
        "isLicensed": True,
        "lastActivityDate": days_ago(last),
        "isDeleted": False,
        "deletedDate": None,
        **{f"used{name}": name in used for name in on},
        "reportPeriod": "30",
    }


def files_user(upn, last=None, files=0, synced=0, inside=0, outside=0, pages=None):
    """A row of the OneDrive report, or with ``pages`` of the SharePoint one."""
    row = {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "isDeleted": False,
        "deletedDate": None,
        "lastActivityDate": days_ago(last),
        "viewedOrEditedFileCount": files,
        "syncedFileCount": synced,
        "sharedInternallyFileCount": inside,
        "sharedExternallyFileCount": outside,
        "assignedProducts": [],
        "reportPeriod": "30",
    }
    return row if pages is None else {**row, "visitedPageCount": pages}


def day_counts(back, everyone, *, engage=0):
    """How many people used each service on the day ``back`` days before the report was refreshed."""
    return {
        "reportRefreshDate": REFRESHED,
        **dict.fromkeys(("office365", "exchange", "teams"), everyone),
        "oneDrive": everyone // 2,
        "sharePoint": everyone // 3,
        "skypeForBusiness": 0,
        "yammer": engage,
        "reportDate": days_ago(2 + back),
        "reportPeriod": "30",
    }


def did(i, n, teams=True, onedrive=True, sharepoint=True):
    """What the demos' person ``i`` does, from a number under 100 of their own: what ``teams_user``,
    ``teams_device_user`` and ``files_user`` (OneDrive, then SharePoint) take. The three say what they use at all."""
    on = ("AndroidPhone",) if i % 9 == 4 else ("Mac", "iOS") if i % 7 == 2 else ("Windows", "iOS", "Web")[: 1 + n % 3]
    return (
        {"organised": n // 20, "minutes": (n * 9, n * 5, n * 2), "shared_with": "Fabrikam" if i % 13 == 1 else ""}
        if teams
        else {},
        (1 + n % 5, *on) if teams else (),
        (1 + n % 9, n, n * 4, n // 9, n // 15) if onedrive else (),
        (1 + n % 7, n // 2, n, n // 8, n // 30) if sharepoint else (),
    )


def by_day(people):
    """Thirty days of how many used each service, fewer at weekends."""
    days = [datetime.now(UTC) - timedelta(days=2 + back) for back in range(30)]
    return [day_counts(back, people // 6 if d.weekday() > 4 else people - back % 4) for back, d in enumerate(days)]


TEAMS_ON = [
    teams_device_user("ann@x.com"),
    teams_device_user("carol@x.com", 3, "Web", "iOS"),
    teams_device_user("erin@x.com", 1, "Windows", "AndroidPhone"),
]
ONEDRIVE = [files_user("ann@x.com"), files_user("carol@x.com", 10, 4), files_user("erin@x.com", 4, 60, 200, 3, 1)]
SHAREPOINT = [files_user("ann@x.com", pages=0), files_user("erin@x.com", 5, 8, 0, 2, 0, pages=12)]
DAY_COUNTS = [day_counts(back, 3) for back in range(3)]


# Copilot's per-person report names each app's last activity date "<prefix>LastActivityDate".
COPILOT_PREFIXES = {
    "chat": "copilotChat",
    "teams": "microsoftTeamsCopilot",
    "word": "wordCopilot",
    "excel": "excelCopilot",
    "powerPoint": "powerPointCopilot",
    "outlook": "outlookCopilot",
    "oneNote": "oneNoteCopilot",
    "loop": "loopCopilot",
}


def copilot_user(upn, last=None, **apps):
    """A row of Copilot's per-person report (Microsoft's sample): ``last`` days since any use, and days since
    each app's (``word=3``, ``chat=1``)."""
    row = {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "displayName": upn.split("@")[0].title(),
        "lastActivityDate": days_ago(last) or "",
        "copilotActivityUserDetailsByPeriod": [{"reportPeriod": 90}],
    }
    for app, prefix in COPILOT_PREFIXES.items():
        row[f"{prefix}LastActivityDate"] = days_ago(apps.get(app)) or ""
    return row


def copilot_trend(active_by_day, enabled=3):
    """Copilot's daily counts, as Microsoft returns them: ``active_by_day`` people per day, oldest first, ending on
    the report's refresh date."""
    days = len(active_by_day)
    return [
        {
            "reportRefreshDate": REFRESHED,
            "reportPeriod": 90,
            "adoptionByDate": [
                {
                    "reportDate": days_ago(2 + days - 1 - i),
                    "anyAppEnabledUsers": enabled,
                    "anyAppActiveUsers": active,
                    "microsoftTeamsEnabledUsers": enabled,
                    "microsoftTeamsActiveUsers": min(active, 1),
                    "wordEnabledUsers": enabled,
                    "wordActiveUsers": active,
                    "copilotChatEnabledUsers": enabled,
                    "copilotChatActiveUsers": active,
                }
                for i, active in enumerate(active_by_day)
            ],
        }
    ]


def mail_app_user(upn, **used):
    """``used``: email apps report field -> the versions seen, e.g. outlookForWindows=["Outlook 2016"]."""
    fields = ("mailForMac", "outlookForMac", "outlookForWindows", "outlookForMobile", "otherForMobile")
    return {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "displayName": upn.split("@")[0].title(),
        "isDeleted": False,
        "deletedDate": None,
        "lastActivityDate": days_ago(1),
        **{f: [] for f in (*fields, "outlookForWeb", "pop3App", "imap4App", "smtpApp")},
        **used,
        "reportPeriod": "30",
    }


MAIL_APPS = [
    # A phone's own mail app over IMAP, and Outlook on the web.
    mail_app_user(
        "ann@x.com", outlookForWeb=["Undetermined"], otherForMobile=["Undetermined"], imap4App=["Undetermined"]
    ),
    # Microsoft lists everyone with a mailbox, so some used nothing.
    mail_app_user("dan@x.com", lastActivityDate=None),
    # Outlook 2016, out of support since October 2025.
    mail_app_user("carol@x.com", outlookForWindows=["Outlook 2016"], outlookForWeb=["Undetermined"]),
    # Microsoft 365's Outlook on Windows, a Mac Outlook Microsoft couldn't tell, and a scanner sending over SMTP.
    mail_app_user(
        "erin@x.com",
        outlookForWindows=["Outlook M365"],
        outlookForMac=["Undetermined"],
        outlookForMobile=["Undetermined"],
        smtpApp=["Undetermined"],
    ),
]


MAILBOXES = [  # when each mailbox was last used: one of a person's, one shared
    {"userPrincipalName": upn, "isDeleted": False, "lastActivityDate": last, "reportRefreshDate": REFRESHED}
    for upn, last in (("ann@x.com", REFRESHED), ("info@x.com", None))
]


def copilot_by_date(upn, actions, active=True):
    """A row of Copilot's per-person report for one day (Microsoft's preview): ``actions`` that day."""
    return {
        "reportRefreshDate": REFRESHED,
        "userPrincipalName": upn,
        "displayName": upn.split("@")[0].title(),
        "allAppsCopilotActionCount": actions,
        "m365ChatQueriesSubmitted": 0,
        "businessChatWebPromptsCount": 0,
        "isActive": active,
        "isActiveInWord": active,
    }


def mock_usage(
    rsps,
    *,
    active=None,
    apps=None,
    status=200,
    copilot_status=200,
    concealed=False,
    copilot=None,
    trend=None,
    trend_status=200,
    mail_apps=None,
    mail_status=200,
    mailboxes=None,
    mailboxes_status=200,
    by_date=None,
    by_date_status=None,
    detail_status=200,
):
    def get(path, value, code=200):
        body = {"value": value} if code == 200 else {"error": {"code": "Forbidden", "message": "Denied"}}
        rsps.get(f"{BETA}/reports/{path}", json=body, status=code)

    get("getOffice365ActiveUserDetail(period='D30')", ACTIVE_USERS if active is None else active, status)
    get("getM365AppUserDetail(period='D30')", APP_USERS if apps is None else apps)
    get("getOffice365ActivationsUserDetail", ACTIVATIONS)
    get("getEmailActivityUserDetail(period='D30')", EMAIL)
    get("getTeamsUserActivityUserDetail(period='D30')", TEAMS)
    get("getTeamsDeviceUsageUserDetail(period='D30')", TEAMS_ON, detail_status)
    get("getOneDriveActivityUserDetail(period='D30')", ONEDRIVE, detail_status)
    get("getSharePointActivityUserDetail(period='D30')", SHAREPOINT, detail_status)
    get("getOffice365ActiveUserCounts(period='D30')", DAY_COUNTS, detail_status)
    get("getMailboxUsageDetail(period='D30')", MAILBOXES if mailboxes is None else mailboxes, mailboxes_status)
    get("getEmailAppUsageUserDetail(period='D30')", MAIL_APPS if mail_apps is None else mail_apps, mail_status)
    rsps.get(
        f"{GRAPH_ROOT}/v1.0/admin/reportSettings",
        json={"id": "reportSettings", "displayConcealedNames": concealed},
    )
    error = {"error": {"code": "BadRequest", "message": "Bad period"}}
    body = {"value": copilot or []} if copilot_status == 200 else error
    rsps.get(
        f"{BETA}/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period='D90')", json=body, status=copilot_status
    )
    rsps.get(
        f"{BETA}/copilot/reports/getMicrosoft365CopilotUserCountTrend(period='D90')",
        json={"value": trend or []} if trend_status == 200 else error,
        status=trend_status,
    )
    # One day of Copilot actions: ``by_date`` maps days before the refresh date (0 is the refresh date) to rows,
    # ``by_date_status`` maps them to an HTTP status instead.
    days = {days_ago(2 + back): rows for back, rows in (by_date or {}).items()}
    codes = {days_ago(2 + back): code for back, code in (by_date_status or {}).items()}

    def one_day(request):
        day = re.search(r"date=(\d{4}-\d{2}-\d{2})", request.url).group(1)
        if day in codes:
            return codes[day], {}, json.dumps({"error": {"code": "BadRequest", "message": f"No data for {day}"}})
        return 200, {}, json.dumps({"value": days.get(day, [])})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(f"{BETA}/copilot/reports/getMicrosoft365CopilotUsageUserDetailByDate(") + r".*"),
        callback=one_day,
        content_type="application/json",
    )


LIVE_STAND_INS = {
    # Read since 2.29, so the recording doesn't have them. Its people are the codes Microsoft hides names with.
    "/beta/reports/getTeamsDeviceUsageUserDetail(period='D30')": {"value": [teams_device_user("A" * 32, 1, "Windows")]},
    "/beta/reports/getOneDriveActivityUserDetail(period='D30')": {"value": [files_user("A" * 32, 1, 5)]},
    "/beta/reports/getSharePointActivityUserDetail(period='D30')": {"value": [files_user("A" * 32, 1, 5, pages=1)]},
    "/beta/reports/getOffice365ActiveUserCounts(period='D30')": {"value": DAY_COUNTS},
}
