"""Quarantine and threats: mail Microsoft held back by kind, the people it was aimed at, what's waiting for someone
to release it, and phishing or malware that was released.

Reads ``collectors/quarantine.py``: counts per person, day and kind for the last ``KEEP_DAYS`` days, and a row for
each message that needs a look. Nothing here calls Microsoft.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from ..collectors.quarantine import KEEP_DAYS, OTHER, RELEASED, REQUESTED, THREATS
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import counted
from . import charts
from .data_reports import DataReport, Rows, Section, Tile, metric_trend
from .mail_reports import _no_exchange
from .registry import report

NOT_COLLECTED = "The quarantine hasn't been collected yet. Refresh Quarantine on the client page."
# Worst first, as the tables list them.
KIND_NAMES = {
    "high_phish": "High confidence phishing",
    "phish": "Phishing",
    "malware": "Malware",
    "file_type": "Blocked attachment type",
    "spam": "Spam",
    "bulk": "Bulk mail",
    "rule": "Mail flow rule",
    "dlp": "Data loss prevention",
    OTHER: "Other",
}
JUNK = ("spam", "bulk")
UNKNOWN = "Not given"

WAITING = "Waiting for release"
LET_THROUGH = "Phishing and malware released"
BY_KIND = "Quarantined by kind"
PEOPLE = "Most targeted people"


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _people(snap: TenantSnapshot, since: str) -> dict[str, dict[str, Counter]]:
    """{address: {day: counts by kind}} for the days the report covers."""
    out: dict[str, dict[str, Counter]] = {}
    for row in snap.objects("quarantine", "quarantine_person") or []:
        days = row.get("days")
        if not isinstance(days, dict):
            continue
        address = row.get("address") if isinstance(row.get("address"), str) else ""
        for day, kinds in days.items():
            if not isinstance(day, str) or day < since or not isinstance(kinds, dict):
                continue
            counts = Counter({k if k in KIND_NAMES else OTHER: _count(n) for k, n in kinds.items()})
            if counts.total():
                out.setdefault(address, {}).setdefault(day, Counter()).update(counts)
    return out


def _stamp(value) -> str:
    when = parse_ts(value)
    return when.strftime("%Y-%m-%d %H:%M") if when else ""


def _chart(by_day: dict[str, Counter], now: datetime) -> tuple[str, str]:
    days = []
    for back in range(KEEP_DAYS - 1, -1, -1):
        d = (now - timedelta(days=back)).date()
        counts = by_day.get(d.isoformat(), Counter())
        threats = sum(counts[k] for k in THREATS)
        rest = counts.total() - threats
        days.append((d, rest, threats, f"{d.day} {d:%b %Y}: {threats:,} phishing or malware, {rest:,} other"))
    title = "Quarantined per day, phishing and malware in red"
    return charts.daily_bars(days, label=title), title


@report(
    "quarantine",
    "Quarantine and threats",
    "Mail Microsoft quarantined by kind, the people most targeted with phishing and malware, messages waiting for "
    "someone to release them, and threats that were released.",
    ("quarantine",),
    group="email",
    order=59,
    keywords="quarantined messages release requests requested held phishing phish malware spam bulk threats targeted "
    "users attacked false positives",
    uses=("compromise",),
)
def quarantine(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = (snap.objects("quarantine", "quarantine_status") or [None])[0]
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    if _no_exchange(snap) or status.get("reason") == "no_exchange":
        out.unavailable = "This tenant has no Exchange Online licence."
        return
    read = status.get("available") is not False
    people = _people(snap, (now - timedelta(days=KEEP_DAYS)).date().isoformat())
    if not read and not people:
        reason = status.get("reason")
        out.unavailable = "The quarantine couldn't be read" + (f": {reason}" if reason else ".")
        return
    span = f"in the last {KEEP_DAYS} days"

    waiting = Section(
        WAITING,
        ["Requested for", "From", "Why it was held", "Received (UTC)", "Deleted on (UTC)", "Policy"],
        intro="People asked for these to be released and nobody has answered yet. Approve or deny each in the "
        "Defender portal (Email & collaboration > Review > Quarantine, Release status: Release requested) before "
        "it's deleted. Check the sender first when it was held as phishing or malware.",
        empty="Nobody is waiting for a message to be released."
        if read
        else "The quarantine wasn't readable, so requests aren't known.",
        compare=False,
        optional=("Policy",),
    )
    released = Section(
        LET_THROUGH,
        ["Released to", "From", "Why it was held", "Received (UTC)", "Released by", "Policy"],
        intro="Messages held as phishing or malware that were released all the same. Make sure each was a wrong "
        "verdict: if not, check the person's sign-ins and mail rules, and ask whether they opened it.",
        empty=f"No phishing or malware was released {span}."
        if read
        else "The quarantine wasn't readable, so releases aren't known.",
        compare=False,
        optional=("Policy",),
    )
    messages = [m for m in snap.objects("quarantine", "quarantine_message") or [] if isinstance(m, dict)]
    for m in sorted(messages, key=lambda m: _stamp(m.get("received")), reverse=True):
        kind = m.get("kind") if m.get("kind") in KIND_NAMES else OTHER
        to = [a for a in m.get("recipients") or [] if isinstance(a, str)] or [UNKNOWN]
        row = [to if len(to) > 1 else to[0], m.get("sender") or UNKNOWN, KIND_NAMES[kind], _stamp(m.get("received"))]
        if m.get("state") == REQUESTED:
            expires = parse_ts(m.get("expires"))
            if expires and expires < now:
                continue  # deleted since it was read, so there's nothing left to release
            waiting.add([*row, _stamp(m.get("expires")), m.get("policy") or ""], "high" if kind in THREATS else "low")
        elif m.get("state") == RELEASED:
            ours = m.get("byMicrosoft") is True
            who = "Microsoft (wrong verdict)" if ours else "An admin or the recipient"
            released.add([*row, who, m.get("policy") or ""], None if ours else "medium")

    by_day: dict[str, Counter] = {}
    totals: Counter = Counter()
    hit: Counter = Counter()  # people per kind
    targeted = Section(
        PEOPLE,
        ["Person", "Threats", "High confidence phishing", "Phishing", "Malware", "Spam and bulk", "Other", "All"],
        intro=f"Who quarantined mail was addressed to {span}, those sent the most phishing and malware first. The "
        "people near the top are the ones attackers are trying: make sure they have phishing-resistant MFA and know "
        "how to report a message.",
        empty=f"Nothing was quarantined for anyone {span}.",
        compare=False,
        optional=("Other",),
    )
    rows = []
    for address, days in people.items():
        counts: Counter = Counter()
        for day, kinds in days.items():
            by_day.setdefault(day, Counter()).update(kinds)
            counts.update(kinds)
        totals.update(counts)
        hit.update(k for k, n in counts.items() if n)
        threats, junk = sum(counts[k] for k in THREATS), sum(counts[k] for k in JUNK)
        rows.append(
            [
                address or UNKNOWN,
                threats,
                *(counts[k] for k in THREATS),
                junk,
                counts.total() - threats - junk,
                counts.total(),
            ]
        )
    for row in sorted(rows, key=lambda r: (-r[1], -r[-1], r[0])):
        targeted.add(row)

    everything, threats = totals.total(), sum(totals[k] for k in THREATS)
    kinds = Section(
        BY_KIND,
        ["Kind", "Messages", "Share", "People"],
        intro=f"Why mail was held {span}, one count per message and person it was sent to.",
        empty=f"Nothing was quarantined {span}.",
        drifts=("Messages", "Share", "People"),
    )
    for key, name in KIND_NAMES.items():
        if totals[key]:
            kinds.add([name, totals[key], f"{totals[key] / everything:.0%}", hit[key]])

    if not read:
        out.notice = (
            "The quarantine wasn't readable last time"
            + (f": {status['reason']}" if status.get("reason") else ".")
            + " The counts below are from earlier collections."
        )
    elif status.get("cut") is True:
        out.notice = (
            "This client has more quarantined mail than Office Sentry reads at once, so the newest messages are "
            "counted and the oldest days may be short."
        )
    if everything:
        out.chart, out.chart_title = _chart(by_day, now)
    risky = sum(f == "high" for f in waiting.flags)
    chosen = released.flagged
    targets = Rows(PEOPLE, some=("Threats",))
    out.tiles = [
        Tile(
            WAITING,
            len(waiting.rows) if read else "Not read",
            (f"{risky:,} held as phishing or malware" if risky else "Release requests to answer") if read else "",
            ("bad" if risky else "warn" if waiting.rows else "ok") if read else None,
            Rows(WAITING),
        ),
        Tile(
            "Phishing and malware",
            threats,
            f"Quarantined {span}",
            None,
            Rows(BY_KIND, {"Kind": [KIND_NAMES[k] for k in THREATS]}, by="kind of message"),
            metric_trend(snap, "quarantine.threats", now),
        ),
        Tile("People targeted", sum(r[1] > 0 for r in rows), "Sent phishing or malware", None, targets),
        Tile(
            "Threats released",
            chosen if read else "Not read",
            "By an admin or the recipient" if read else "",
            ("warn" if chosen else "ok") if read else None,
            Rows(LET_THROUGH, flagged=True) if chosen else Rows(LET_THROUGH),
        ),
        Tile(
            "All quarantined",
            everything,
            f"To {counted(len(rows), 'person', 'people')} {span}",
            None,
            Rows(BY_KIND, by="kind of message"),
            metric_trend(snap, "quarantine.messages", now),
        ),
    ]
    out.sections = [waiting, targeted, released, kinds]
    out.footnote = (
        f"From Exchange Online's quarantine, which lists the last {KEEP_DAYS} days. A message to several people counts "
        "once for each. Messages are deleted when their policy's time is up, but stay in these counts. Files held by "
        "Safe Attachments and Teams messages aren't included. Office Sentry reads the quarantine and never releases "
        "or deletes anything in it."
    )
