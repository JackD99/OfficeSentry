"""Microsoft Secure Score for the demo clients: every day's points add up from its controls, as Microsoft's do, so
the report can say why a score moved.

A control scored by computer gives part of its points for part of the computers, and says how many are left in the
words Microsoft uses ("3/41 exposed devices"). A computer that has just joined isn't set up for a fortnight, so each
of those controls gives a little less until it is. Now and then Microsoft starts counting more controls.
"""

from __future__ import annotations

import zlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

CONTROLS = [  # name, title, points, category, the level it's done at
    (
        "AdminMFAV2",
        "Ensure multifactor authentication is enabled for all users in administrative roles",
        10,
        "Identity",
        24,
    ),
    ("MFARegistrationV2", "Ensure all users can complete multifactor authentication", 9, "Identity", 68),
    (
        "BlockLegacyAuthentication",
        "Enable Conditional Access policies to block legacy authentication",
        8,
        "Identity",
        38,
    ),
    ("OneAdmin", "Designate more than one global admin", 1, "Identity", 10),
    (
        "IntegratedApps",
        "Ensure user consent to apps accessing company data on their behalf is not allowed",
        4,
        "Identity",
        62,
    ),
    ("mdo_safeattachments", "Ensure Safe Attachments policy is enabled", 8, "Apps", 55),
    ("mdo_safelinksforemail", "Create Safe Links policies for email messages", 9, "Apps", 58),
    ("mdo_blockmailforward", "Ensure all forms of mail forwarding are blocked and/or disabled", 1, "Apps", 50),
    ("exo_mailboxaudit", "Ensure mailbox auditing is enabled for all users", 5, "Apps", 30),
    ("spo_external_sharing", "Ensure external content sharing is restricted", 5, "Data", 72),
]
# The rest are put in place one after another, in an order of each client's own, until the day's score is reached.
APPS = [
    ("mdo_antiphishingpolicies", "Create an anti-phishing policy", 6, "Apps"),
    ("mdo_spam_notifications_only_for_admins", "Turn on Zero-hour auto purge for spam messages", 5, "Apps"),
    ("mdo_quarantineretentionperiod", "Keep spam in quarantine for 30 days", 5, "Apps"),
    ("meeting_externalcontrol", "Only organisers and co-organisers can present in Teams meetings", 5, "Apps"),
    ("aad_password_protection", "Block weak passwords of your own", 5, "Identity"),
    ("PWAgePolicyNew", "Don't make passwords expire", 8, "Identity"),
    ("dlp_datalossprevention", "Turn on data loss prevention policies", 5, "Data"),
    ("mip_sensitivitylabelspolicies", "Publish sensitivity labels", 5, "Data"),
]
COMPUTERS = [
    ("scid_2090", "Encrypt all BitLocker-supported drives", 9, "Device"),
    ("scid_2003", "Turn on Tamper Protection", 9, "Device"),
    ("scid_2010", "Turn on Microsoft Defender Antivirus", 9, "Device"),
    ("scid_2012", "Turn on real-time protection", 9, "Device"),
    ("scid_2013", "Turn on potentially unwanted app protection in block mode", 9, "Device"),
    ("scid_2030", "Update Microsoft Defender Antivirus definitions", 9, "Device"),
    ("scid_2070", "Turn on Microsoft Defender Firewall", 9, "Device"),
    ("scid_2500", "Block executable content from email", 9, "Device"),
    ("scid_2503", "Block Office apps from making child processes", 9, "Device"),
    ("scid_96", "Set the lock screen to come on after 15 minutes", 9, "Device"),
]
ADDED = [  # what Microsoft starts counting part-way through (``added``), and nobody has done yet
    ("scid_2513", "Block rebooting computers in Safe Mode", 9, "Device"),
    ("aad_phishing_MFA_strength", "Ask admins for MFA that can't be phished", 8, "Identity"),
    ("spo_idle_session_timeout", "Sign people out of the web apps when they're idle", 3, "Data"),
]
SET_UP_AFTER = 14  # days until a new computer has every setting

TIERS = {"meeting_externalcontrol": "Advanced", "spo_idle_session_timeout": "Defense In Depth"}
THREATS = {
    "Identity": ["Account breach", "Password Cracking"],
    "Apps": ["Account breach", "Data Exfiltration"],
    "Data": ["Data Exfiltration", "Data Spillage"],
}
MARKED = {  # what the client told Microsoft it doesn't need
    "mdo_spam_notifications_only_for_admins": ("ignored", "2026-02-03T10:12:00Z"),
    "dlp_datalossprevention": ("thirdParty", "2025-06-17T14:40:00Z"),
}
AVERAGES = [  # as Microsoft sends them: everyone, and clients with as many seats
    {
        "basis": basis,
        **size,
        **{f"{area}Score": score for area, (score, _) in areas.items()},
        **{f"{area}ScoreMax": most for area, (_, most) in areas.items()},
    }
    for basis, size, areas in (
        (
            "AllTenants",
            {},
            {"identity": (24.1, 45.0), "data": (4.9, 18.0), "device": (41.3, 90.0), "apps": (17.6, 39.0)},
        ),
        (
            "TotalSeats",
            {"SeatSizeRangeLowerValue": "1", "SeatSizeRangeUpperValue": "100"},
            {"identity": (29.7, 45.0), "data": (3.2, 18.0), "device": (52.2, 90.0), "apps": (22.6, 39.0)},
        ),
    )
]

PROFILES = [
    {
        "id": name,
        "title": title,
        "maxScore": most,
        "controlCategory": category,
        "userImpact": "Low" if most < 9 else "Moderate",
        "implementationCost": "Low" if most < 9 else "Moderate",
        "tier": TIERS.get(name, "Core"),
        "threats": THREATS.get(category, []),
        "actionUrl": "https://security.microsoft.com/securescore",
        "controlStateUpdates": [
            {"state": MARKED[name][0], "updatedBy": None, "updatedDateTime": MARKED[name][1]}
            if name in MARKED
            else {"state": "Default", "updatedBy": None, "updatedDateTime": None}
        ],
    }
    for name, title, most, category, *_ in (*CONTROLS, *APPS, *COMPUTERS, *ADDED)
]


def daily(
    client: str,
    now: datetime,
    days: int,
    level: Callable[[int], float],
    enrolled: list[datetime],
    *,
    added: int = 0,
    legacy: tuple[int, int] = (0, 0),
) -> list[dict]:
    """Every day's score, newest first. ``level`` gives how well set up the client was so many days ago, from 0 to 100,
    and ``enrolled`` when each of its computers joined. ``added`` is how many days ago Microsoft started counting
    ``ADDED``, and ``legacy`` when old sign-ins were let back in: from and to, in days ago."""
    rest = [*APPS, *(COMPUTERS if enrolled else [])]
    rest.sort(key=lambda c: zlib.crc32(f"{client}|{c[0]}".encode()))
    out = []
    for back in range(days):
        day = now - timedelta(days=back)
        computers = sum(e <= day for e in enrolled)
        ready = sum(e <= day - timedelta(days=SET_UP_AFTER) for e in enrolled)
        at = level(back)
        scores, most_of_all = [], 0

        def count(control, share: float, scores=scores, computers=computers, ready=ready) -> float:
            name, _title, most, category, *_ = control
            score, status = round(most * share, 2), None
            if category == "Device" and computers:
                right = round(ready * share)
                score = round(most * right / computers, 2)
                status = f"{computers - right}/{computers} exposed devices"
            row = {"controlName": name, "controlCategory": category, "score": score}
            scores.append(row | ({"implementationStatus": status} if status else {}))
            return score

        for control in CONTROLS:
            open_again = control[0] == "BlockLegacyAuthentication" and legacy[1] <= back < legacy[0]
            share = 0 if open_again else 1 if at >= control[4] else round(max(0, at - control[4] + 40) / 40, 1)
            count(control, share)
            most_of_all += control[2]
        # The rest are done one by one as the client gets better set up, so none of them is undone.
        in_rest = sum(c[2] for c in rest)
        whole, left = most_of_all + in_rest, (12 + at * 0.72) / 100 * in_rest
        for control in rest:
            share = min(max(left / control[2], 0), 1)
            left -= control[2] * share
            count(control, share)
        if back < added:
            for control in ADDED if enrolled else ADDED[1:]:
                count(control, 0)
                whole += control[2]
        out.append(
            {
                "createdDateTime": f"{day:%Y-%m-%d}T00:00:00Z",
                "currentScore": round(sum(s["score"] for s in scores), 2),
                "maxScore": float(whole),
                "controlScores": scores,
                "averageComparativeScores": AVERAGES,
            }
        )
    return out


def same_as_the_days(db, tenant_id: int) -> None:
    """The score each earlier collection kept is that day's, so a trend of one and a trend of the other agree."""
    db.execute(
        "UPDATE metrics SET value = (SELECT ROUND(100.0 * d.current_score / d.max_score, 1) FROM secure_score_days d"
        " WHERE d.tenant_id = metrics.tenant_id AND d.day = substr(metrics.captured_at, 1, 10))"
        " WHERE tenant_id = ? AND key = 'secure_score.pct' AND EXISTS (SELECT 1 FROM secure_score_days d"
        " WHERE d.tenant_id = metrics.tenant_id AND d.day = substr(metrics.captured_at, 1, 10))",
        (tenant_id,),
    )


def a_month_ago(db, tenant_id: int) -> None:
    """The last score kept before 30 days ago is the score of 30 days ago. A client that's really read every night has
    that one; the demo's was read a few days earlier, and the pages that compare with what was kept then would say
    another change than the report, which has every day."""
    db.execute(
        "UPDATE metrics SET value = (SELECT ROUND(100.0 * d.current_score / d.max_score, 1) FROM secure_score_days d"
        " WHERE d.tenant_id = metrics.tenant_id AND d.day = :day) WHERE rowid = (SELECT rowid FROM metrics"
        " WHERE tenant_id = :tenant AND key = 'secure_score.pct' AND captured_at <= :before"
        " ORDER BY captured_at DESC LIMIT 1) AND EXISTS (SELECT 1 FROM secure_score_days d"
        " WHERE d.tenant_id = metrics.tenant_id AND d.day = :day)",
        {
            "tenant": tenant_id,
            "before": f"{datetime.now(UTC) - timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}",
            "day": db.execute(
                "SELECT date(MAX(day), '-30 days') FROM secure_score_days WHERE tenant_id = ?", (tenant_id,)
            ).fetchone()[0],
        },
    )
