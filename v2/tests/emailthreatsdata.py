"""Email threat fixtures: Microsoft's threat, link click and settings reports and the allow and block list through
the Exchange admin API, including the links, senders and message ids that Office Sentry must not keep.

``threats()`` and ``clicks()`` answer as Microsoft does: only the days asked for and within what it keeps, a Page of
PageSize at a time (1,000 unless asked for more), clicks only for the actions named (case matters), and an error
without dates or for a day out of range.
"""

from datetime import UTC, datetime, timedelta

BAD_DATES = (400, {"error": {"code": "BadRequest", "message": "The date range isn't valid."}})


def day(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")


def threat(days: int, check: str, verdict: str, n: int, direction: str = "Inbound") -> dict:
    return {
        "Organization": "x.onmicrosoft.com",
        "Date": day(days),
        "EventType": check,
        "Direction": direction,
        "VerdictSource": verdict,
        "MessageCount": n,
        "Domain": "",
        "Action": "",
    }


def passed(days: range | list[int], n: int = 40) -> list[dict]:
    """Ordinary mail, which Microsoft counts too: a day with any is a day it has figures for."""
    return [threat(d, "Message passed", "NotSpam", n) for d in days]


def click(
    days: float, person: str, action: str, domain: str = "login.phish.example", app: str = "Email Client"
) -> dict:
    return {
        "ClickTime": ago(days),
        "InternalMessageId": "dc6ebe31-e968-4cf8-a4b4-08da73a65b1c",
        "ClientMessageId": "<secret-message@mail.example>",
        "SenderAddress": "bank@phish.example",
        "RecipientAddress": person,
        "Url": f"https://{domain}/reset?token=private-token",
        "UrlDomain": domain,
        "Action": action,
        "AppName": app,
        "SourceId": "",
        "Organization": "x.onmicrosoft.com",
        "DetectedBy": "ATP safe links",
        "UrlType": "",
        "Flags": 1,
    }


def total(action: str, messages: int, people: int) -> dict:
    """One row of the totals, whose dates Microsoft leaves unset."""
    return {
        "Action": action,
        "App": "",
        "MessageCount": messages,
        "RecipientCount": people,
        "StartDate": "0001-01-01T00:00:00",
        "EndDate": "0001-01-01T00:00:00",
    }


def gap(group: str, policy: str, setting: str, now, wanted, applied="12", about: str = "") -> dict:
    return {
        "PolicyGroup": group,
        "SettingName": setting,
        "SettingNameDescription": about or f"{setting} in plain words",
        "Policy": policy,
        "AppliedTo": applied,
        "CurrentConfiguration": now,
        "LastModified": ago(200),
        "Recommendation": wanted,
        "SettingType": "String",
    }


def entry(value: str, action: str = "Allow", expires: float | None = None, **more) -> dict:
    return {
        "Identity": f"id-{value}",
        "Value": value,
        "Action": action,
        "Notes": "",
        "ModifiedBy": "admin@x.com",
        "LastModifiedDateTime": ago(20) + "Z",
        "ExpirationDate": ago(-expires) + "Z" if expires is not None else None,
        "ListSubType": "Tenant",
        "SubmissionID": "",
        **more,
    }


def _page(rows: list[dict], params: dict) -> list[dict]:
    size, page = params.get("PageSize", 1000), params.get("Page", 1)
    return rows[(page - 1) * size : page * size]


def _in_range(params: dict, oldest: int, newest: int) -> bool:
    start, end = (str(params.get(k) or "")[:10] for k in ("StartDate", "EndDate"))
    return bool(start and end) and day(oldest)[:10] <= start <= end <= day(newest)[:10]


def threats(rows: list[dict]):
    def answer(params: dict):
        if not _in_range(params, 90, 0):
            return BAD_DATES
        start, end = params["StartDate"][:10], params["EndDate"][:10]
        return _page([r for r in rows if start <= r["Date"][:10] <= end], params)

    return answer


def clicks(rows: list[dict]):
    def answer(params: dict):
        if not _in_range(params, 7, 1):
            return BAD_DATES
        start, end = params["StartDate"][:10], params["EndDate"][:10]
        wanted = params.get("Action") or [r["Action"] for r in rows]
        return _page([r for r in rows if r["Action"] in wanted and start <= r["ClickTime"][:10] <= end], params)

    return answer


def totals(rows: list[dict]):
    return lambda params: rows if _in_range(params, 90, 1) else BAD_DATES


def settings(standard: list[dict], strict: list[dict]):
    return lambda params: {"Standard": standard, "Strict": strict}[params["RecommendedPolicyType"]]


def lists(**kinds: list[dict]):
    """The allow and block list, by list type: ``lists(Sender=[...], Url=[...])``."""
    return lambda params: kinds.get(params["ListType"], [])


THREATS = passed(range(90)) + [
    threat(1, "Spoof external domain", "Phish", 3),
    threat(1, "Advanced filter", "Spam", 5),
    threat(2, "File detonation", "Malware", 2),
    threat(2, "URL detonation", "Phish", 4),
    threat(3, "Something New", "Phish", 1),  # a check Microsoft adds later still counts
    threat(3, "General filter", "Allow", 6),  # delivered because somebody allowed it: not caught
    threat(40, "Bulk", "Bulk", 7),
    threat(89, "Advanced filter", "Phish", 2),
]
CLICKS = [
    click(1.2, "ann@x.com", "Blocked"),
    click(2.2, "bob@x.com", "ClickedEvenBlocked"),
    click(3.2, "ann@x.com", "ClickedDuringScan", "slow.example", "Teams"),
    click(3.4, "ann@x.com", "Allowed", "holiday-plans.example"),  # an ordinary click is never asked for
]
TOTALS = [
    total("Allowed", 210, 9),
    total("Blocked", 4, 3),
    total("ClickedEvenBlocked", 1, 1),
    total("TenantBlocked", 0, 0),
]
WEAK = gap("Anti-Spam", "Default", "High confidence spam detection action", "MoveToJmf", "Quarantine")
UNUSED = gap("ATP Safe Links", "Old links policy", "Track user clicks", "False", "True", applied=None)
STRICTER = gap("Anti-Phishing", "Office365 AntiPhish Default", "Phishing email threshold", "1", "4")
STANDARD = [WEAK, UNUSED]
STRICT = [WEAK, UNUSED, STRICTER]
LISTS = {
    "Sender": [
        entry("partner.example"),
        entry("invoices@supplier.example", expires=12, Notes="Kept landing in Junk", LastUsedDate=ago(3) + "Z"),
        entry("gone@supplier.example", expires=-2),
        entry("attacker@phish.example", "Block"),
    ],
    "Url": [entry("newsletter.example/offers", RemoveAfter=45), entry("bad.example", "Block")],
}

# For the recorded test tenant (tests/test_live_fixture.py), whose clock stands at 12 October 2026: the documented
# shapes, for a quiet tenant with every setting at Strict and nothing on its lists.
LIVE_STAND_INS = {
    "Get-MailTrafficATPReport": {
        "value": [
            {**threat(0, check, verdict, n), "Date": "2026-10-11T00:00:00"}
            for check, verdict, n in (("Message passed", "NotSpam", 21), ("Spoof external domain", "Phish", 1))
        ]
    },
    "Get-SafeLinksDetailReport": {"value": []},
    "Get-SafeLinksAggregateReport": {"value": [total("Allowed", 3, 1), total("Blocked", 0, 0)]},
    "Get-ConfigAnalyzerPolicyRecommendation": {"value": []},
    "Get-TenantAllowBlockListItems": {"value": []},
}

EXCHANGE = {
    "Get-MailTrafficATPReport": threats(THREATS),
    "Get-SafeLinksDetailReport": clicks(CLICKS),
    "Get-SafeLinksAggregateReport": totals(TOTALS),
    "Get-ConfigAnalyzerPolicyRecommendation": settings(STANDARD, STRICT),
    "Get-TenantAllowBlockListItems": lists(**LISTS),
}
