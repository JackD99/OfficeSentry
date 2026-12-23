"""Quarantine fixtures: Get-QuarantineMessage's answers through the Exchange admin API, one row per message and
recipient, including the subject and the reader's own permissions that Office Sentry must not keep.

``quarantine()`` answers as Microsoft does: the rows received between StartReceivedDate and EndReceivedDate,
newest first, a Page of PageSize at a time (100 unless asked for more).
"""

from datetime import UTC, datetime, timedelta


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")


def message(
    n: int,
    recipient,
    kind: str,
    days: float,
    state: str = "NOTRELEASED",
    sender: str = "bank@phish.example",
    by_microsoft: bool = False,
    kept: int = 30,
) -> dict:
    return {
        "Identity": f"c14401cf-aa9a-465b-cfd5-{n:012d}\\4c2ca98e-94ea-db3a-7eb8-{n:012d}",
        "ReceivedTime": ago(days),
        "Expires": ago(days - kept),
        "Organization": "x.onmicrosoft.com",
        "MessageId": f"<held{n}@mail.example>",
        "SenderAddress": sender,
        "RecipientAddress": recipient if isinstance(recipient, list) else [recipient],
        "Subject": f"Private subject {n}",
        "Size": 20480 + n,
        "Type": kind,
        "PolicyType": "HostedContentFilterPolicy",
        "PolicyName": "Default",
        "Direction": "Inbound",
        "ReleaseStatus": state,
        "SystemReleased": by_microsoft,
        "PermissionToRelease": False,
        "EntityType": "Email",
    }


MESSAGES = [
    message(1, "ann@x.com", "High Confidence Phish", 1),
    message(2, "ann@x.com", "HighConfPhish", 2),  # the name the filter uses
    message(3, ["ann@x.com", "bob@x.com"], "Phish", 3),
    message(4, "bob@x.com", "Spam", 3, sender="offers@spam.example"),
    message(5, "bob@x.com", "Bulk", 4, "REQUESTED", sender="news@supplier.example"),
    message(6, "ann@x.com", "Phish", 5, "REQUESTED", sender="invoices@supplier.example"),
    message(7, "bob@x.com", "Malware", 6, "RELEASED", sender="scan@copier.example"),
    message(8, "ann@x.com", "Phish", 7, "RELEASED", sender="hr@partner.example", by_microsoft=True),
    message(9, "ann@x.com", "Spam", 8, "RELEASED", sender="offers@spam.example"),
    message(10, "ann@x.com", "Something New", 9, "DENIED"),
    message(11, "bob@x.com", "Spam", 45),  # further back than Microsoft goes
]


def quarantine(rows: list[dict]):
    def answer(params: dict) -> list[dict]:
        start, end = params["StartReceivedDate"], params["EndReceivedDate"]
        held = [r for r in rows if start <= r["ReceivedTime"][:19] + "Z" <= end]
        held.sort(key=lambda r: r["ReceivedTime"], reverse=True)
        size, page = params.get("PageSize", 100), params.get("Page", 1)
        return held[(page - 1) * size : page * size]

    return answer
