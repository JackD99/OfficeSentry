"""Quarantine: how much mail Microsoft held back and why, who it was aimed at, and what people asked to have released.

Read with Get-QuarantineMessage, which lists every quarantined message of the last 30 days (the furthest back
Microsoft goes), one row per message and recipient. Global Reader can list the quarantine but not release or
delete anything in it.

What's kept is counts per recipient, day and kind (``quarantine_person``), and a row for each message that needs
a look (``quarantine_message``): one somebody asked to have released (still waiting, or refused), or phishing or
malware that was released.
Those rows carry the sender, so a technician can recognise the message; no subject is ever kept. Mail leaves the
quarantine when its policy's retention is up (15 days for some), so each run's counts are laid over the last
run's and the larger one stays: a day doesn't shrink as its messages expire.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .. import events, store
from ..db import iso
from ..devices import parse_ts
from ..exchange import ExchangeError
from .base import Collector, RunContext, register

KEEP_DAYS = 30  # as far back as Microsoft lists the quarantine
PAGE = 1000  # Microsoft's largest PageSize
MAX_PAGES = 20  # pages a run reads; past that the oldest days are counted short, and the run says so
MAX_MESSAGES = 500  # of each sort of message that needs a look, newest first

# Microsoft names a kind one way as a filter ("HighConfPhish") and another in its answers ("High Confidence
# Phish"), so both are matched on their letters alone.
KINDS = {
    "highconfphish": "high_phish",
    "highconfidencephish": "high_phish",
    "highconfidencephishing": "high_phish",
    "phish": "phish",
    "phishing": "phish",
    "malware": "malware",
    "filetypeblock": "file_type",
    "adminactionfiletypeblock": "file_type",
    "spam": "spam",
    "bulk": "bulk",
    "transportrule": "rule",
    "datalossprevention": "dlp",
}
OTHER = "other"
THREATS = ("high_phish", "phish", "malware")
# Worst first, as reports and people's timelines name them.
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
REQUESTED, RELEASED, DENIED = "requested", "released", "denied"
STATES = {"requested": REQUESTED, "released": RELEASED, "approved": RELEASED, "denied": DENIED}


def _letters(value) -> str:
    return re.sub(r"[^a-z]", "", value.lower()) if isinstance(value, str) else ""


def _list(value) -> list:
    return value if isinstance(value, list) else [value]


def kind_of(row: dict) -> str:
    """Why the message was quarantined: a value of ``KINDS``, or ``OTHER``."""
    names = [_letters(v) for key in ("Type", "QuarantineTypes") for v in _list(row.get(key))]
    return next((KINDS[n] for n in names if n in KINDS), OTHER)


def recipients_of(row: dict) -> list[str]:
    found = [a.strip().lower() for a in _list(row.get("RecipientAddress")) if isinstance(a, str) and "@" in a]
    return list(dict.fromkeys(found)) or [""]


def merge_days(old: dict, new: dict) -> dict:
    """Two {day: {kind: count}} for one person, keeping the larger count of each."""
    out = {day: dict(kinds) for day, kinds in old.items()}
    for day, kinds in new.items():
        into = out.setdefault(day, {})
        for kind, n in kinds.items():
            into[kind] = max(into.get(kind, 0), n)
    return out


@register
class Quarantine(Collector):
    key = "quarantine"
    title = "Quarantine"
    description = (
        "How much mail was quarantined and why, who it was aimed at, and what people asked to have released "
        "(needs Global Reader)."
    )
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects("quarantine_person", [])
            ctx.objects("quarantine_status", [("status", {"available": False, "reason": "no_exchange"})])
            return
        now = events.clock().replace(microsecond=0)
        start = now - timedelta(days=KEEP_DAYS)
        previous = store.latest_run(ctx.conn, ctx.tenant["id"], self.key)
        before = store.run_objects(ctx.conn, previous["id"], "quarantine_person") if previous else []
        people = {r["_id"]: {"days": r.get("days") or {}} for r in before}
        status = {"available": True, "checkedAt": iso(now), "from": iso(start), "cut": False}
        try:
            rows, status["cut"] = self._read(ctx, start, now)
        except ExchangeError as exc:
            ctx.warn(f"The quarantine wasn't readable: {exc.message}")
            status |= {"available": False, "reason": exc.message[:300]}
            rows = []
        if status["cut"]:
            ctx.warn(f"Read the newest {len(rows):,} quarantined messages; older ones weren't counted")

        found: dict[str, dict] = {}
        messages: dict[str, dict] = {}
        states = dict.fromkeys((REQUESTED, RELEASED, DENIED), 0)
        for row in rows:
            received = parse_ts(row.get("ReceivedTime"))
            if received is None:
                continue
            kind, day = kind_of(row), received.date().isoformat()
            who = recipients_of(row)
            for address in who:
                kinds = found.setdefault(address, {}).setdefault(day, {})
                kinds[kind] = kinds.get(kind, 0) + 1
            state = STATES.get(_letters(row.get("ReleaseStatus")))
            if state:
                states[state] += 1
            if state in (REQUESTED, DENIED) or (state == RELEASED and kind in THREATS):
                expires = parse_ts(row.get("Expires"))
                sender = row.get("SenderAddress")
                message = messages.setdefault(  # one row, even when Microsoft lists each recipient separately
                    str(row.get("Identity") or f"{day}:{len(messages)}"),
                    {
                        "state": state,
                        "kind": kind,
                        "sender": sender if isinstance(sender, str) else "",
                        "recipients": [],
                        "received": iso(received),
                        "expires": iso(expires) if expires else None,
                        "policy": row.get("PolicyName") if isinstance(row.get("PolicyName"), str) else None,
                        # Microsoft released it itself after a wrong verdict, rather than an admin or the recipient.
                        "byMicrosoft": row.get("SystemReleased") is True,
                    },
                )
                message["recipients"] += [a for a in who if a and a not in message["recipients"]]
                if state == REQUESTED:  # someone is still waiting, whoever else it was released to
                    message["state"] = state

        cutoff = start.date().isoformat()
        kept = {}
        for address in people.keys() | found.keys():
            days = merge_days((people.get(address) or {}).get("days", {}), found.get(address, {}))
            days = {d: k for d, k in sorted(days.items()) if d >= cutoff}
            if days:
                kept[address or "unknown"] = {"address": address, "days": days}
        ctx.objects("quarantine_person", sorted(kept.items()))
        newest = sorted(messages.items(), key=lambda m: m[1]["received"], reverse=True)
        stored = []
        for state in (REQUESTED, RELEASED, DENIED):
            stored += [m for m in newest if m[1]["state"] == state][:MAX_MESSAGES]
        ctx.objects("quarantine_message", stored)
        ctx.objects("quarantine_status", [("status", status | {"states": states})])
        if status["available"]:
            counts = [(k, n) for p in kept.values() for kinds in p["days"].values() for k, n in kinds.items()]
            ctx.metric("quarantine.messages", sum(n for _, n in counts))
            ctx.metric("quarantine.threats", sum(n for k, n in counts if k in THREATS))
            ctx.metric("quarantine.requests", states[REQUESTED])

    @staticmethod
    def _read(ctx: RunContext, start: datetime, end: datetime) -> tuple[list[dict], bool]:
        """Every quarantined message received from ``start`` to ``end``, and whether the list was cut short."""
        rows: dict[tuple, dict] = {}
        for page in range(1, MAX_PAGES + 1):
            found = ctx.exchange.invoke(
                "Get-QuarantineMessage",
                {
                    "StartReceivedDate": iso(start),
                    "EndReceivedDate": iso(end),
                    "PageSize": PAGE,
                    "Page": page,
                },
            )
            before = len(rows)
            for n, row in enumerate(found):
                rows.setdefault((row.get("Identity") or f"{page}:{n}", *recipients_of(row)), row)
            if len(found) < PAGE or len(rows) == before:  # the last page, or the same one again
                return list(rows.values()), False
        return list(rows.values()), True
