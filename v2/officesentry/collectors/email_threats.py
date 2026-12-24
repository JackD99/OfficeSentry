"""Threats caught in email: what Microsoft's filters caught and how, the dangerous links people clicked, the
settings weaker than Microsoft's presets, and what somebody has let past the filter.

Read with Exchange ``Get-`` cmdlets Global Reader can run, each part on its own: one that fails is stored as
"failed" with a warning and the others still show, so a figure Microsoft didn't give is never stored as nought.

Get-MailTrafficATPReport counts messages per day, detection and direction, 90 days back. It also counts the mail
that passed, which is how a quiet day is told from a day Microsoft has no figures for: a day is only stored
(``threat_day``) when Microsoft returned something for it. Get-SafeLinksDetailReport lists clicks for the last 7
days up to yesterday, so each run's clicks (``link_click``) are added to the last run's to build up 90. Only
clicks that were blocked, or went ahead despite or before a warning, are asked for: ordinary clicks never are.
What's kept of one is who, when, in which app, what happened and the link's domain, never the link itself, the
message or its sender.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime, time, timedelta

from .. import events, store
from ..db import iso
from ..devices import parse_ts
from ..exchange import ExchangeError
from ..values import positive
from .base import Collector, RunContext, register

KEEP_DAYS = 90  # as far back as Microsoft counts threats, and as long as clicks are kept
CLICK_DAYS = 7  # as far back as Microsoft lists clicks
PAGE = 5000  # Microsoft's largest PageSize for both reports
MAX_PAGES = 20
MAX_CLICKS = 5000  # kept, those that went past a warning first
NOTE_LIMIT = 200  # characters kept of an allow entry's note

PHISH, MALWARE, SPAM, OTHER, PASSED = "phish", "malware", "spam", "other", "passed"
VERDICTS = {
    "phish": PHISH,
    "phishing": PHISH,
    "highconfphish": PHISH,
    "highconfidencephish": PHISH,
    "malware": MALWARE,
    "spam": SPAM,
    "highconfidencespam": SPAM,
    "bulk": SPAM,
    "notspam": PASSED,
    "allow": PASSED,  # delivered because somebody allowed it
}
DIRECTIONS = {"inbound": "in", "outbound": "out", "intraorg": "within"}
UNKNOWN_DIRECTION = "unknown"

# What happened when somebody clicked, by Microsoft's name for it. These names are case-sensitive as a filter.
BLOCKED, WENT_PAST, DURING_SCAN = "blocked", "went_past", "during_scan"
CLICKS = {
    "Blocked": BLOCKED,
    "TenantBlocked": BLOCKED,
    "ClickedEvenBlocked": WENT_PAST,
    "TenantBlockedAndClickedThrough": WENT_PAST,
    "ClickedDuringScan": DURING_SCAN,
}
# How the report and people's timelines say it.
OUTCOMES = {
    WENT_PAST: "Blocked, but may have gone on",
    DURING_SCAN: "Went on before the check finished",
    BLOCKED: "Blocked",
}
CLICK_FLAGS = {WENT_PAST: "high", DURING_SCAN: "low"}
APPS = {"email client": "Email", "officedocs": "Office document", "teams": "Teams"}
CLICK_RANK = {WENT_PAST: 0, DURING_SCAN: 1, BLOCKED: 2}

LEVELS = ("Standard", "Strict")
LISTS = {"Sender": "sender", "Url": "url", "FileHash": "file", "IP": "ip"}
READ, FAILED, UNLICENSED = "read", "failed", "unlicensed"
DKIM = "Dkim Signing Config"  # the configuration analyzer's name for it


def signed_by_microsoft(group: str, policy: str) -> bool:
    """Whether a setting is DKIM for an onmicrosoft.com address, which Microsoft signs without anyone turning it on."""
    return group == DKIM and policy.lower().endswith(".onmicrosoft.com")


def _letters(value) -> str:
    return re.sub(r"[^a-z]", "", value.lower()) if isinstance(value, str) else ""


def _text(value, limit: int = 300) -> str:
    """A setting or name as text: Microsoft gives some as numbers or true and false."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value).strip()[:limit]


def _span(first: date, last: date) -> dict:
    """``first`` to the end of ``last``, as the reports take dates."""
    return {
        "StartDate": iso(datetime.combine(first, time.min, UTC)),
        "EndDate": iso(datetime.combine(last, time(23, 59, 59), UTC)),
    }


def verdict_of(row: dict) -> str:
    if _letters(row.get("EventType")) == "messagepassed":
        return PASSED
    return VERDICTS.get(_letters(row.get("VerdictSource")), OTHER)


def days_of(rows: list[dict]) -> dict[str, list[list]]:
    """{day: [[direction, verdict, detection, messages]]} for every day Microsoft returned anything for."""
    out: dict[str, dict[tuple, int]] = {}
    for row in rows:
        when = parse_ts(row.get("Date"))
        if when is None:
            continue
        verdict = verdict_of(row)
        direction = DIRECTIONS.get(_letters(row.get("Direction")), UNKNOWN_DIRECTION)
        key = (direction, verdict, "" if verdict == PASSED else _text(row.get("EventType"), 80))
        day = out.setdefault(when.date().isoformat(), {})
        day[key] = day.get(key, 0) + positive(row.get("MessageCount"))
    return {day: [[*key, n] for key, n in sorted(counts.items())] for day, counts in out.items()}


def merge_days(old: dict[str, list], new: dict[str, list], cut: bool) -> dict[str, list]:
    """The last run's days with this one's laid over them, since Microsoft may change its mind about a message.
    When the answer was cut short a day may be half read, so then the fuller of the two stays."""

    def total(counts: list) -> int:
        return sum(positive(c[-1]) for c in counts if isinstance(c, list) and c)

    out = dict(old)
    for day, counts in new.items():
        if not cut or total(counts) >= total(out.get(day, [])):
            out[day] = counts
    return out


def click_of(row: dict) -> tuple[str, dict] | None:
    """What's kept of a click: never the link itself, the message it was in or who sent it."""
    when = parse_ts(row.get("ClickTime"))
    outcome = CLICKS.get(row.get("Action")) if isinstance(row.get("Action"), str) else None
    if when is None or outcome is None:
        return None
    click = {
        "person": _text(row.get("RecipientAddress")).lower(),
        "at": iso(when),
        "outcome": outcome,
        "byAdmin": row["Action"].startswith("Tenant"),
        "app": _text(row.get("AppName"), 80),
        "domain": domain_of(row.get("UrlDomain")),
    }
    # Named by what's kept, so a click listed on several nights is stored once.
    return hashlib.sha256("|".join(map(str, click.values())).encode()).hexdigest()[:24], click


def domain_of(value) -> str:
    """The domain alone, whatever Microsoft put around it, so no part of a link's path is ever kept."""
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", _text(value, 2000).lower())
    return re.split(r"[/?#\\]", text)[0].rpartition("@")[2][:253]


@register
class EmailThreats(Collector):
    key = "email_threats"
    title = "Threats caught in email"
    description = (
        "Phishing, malware and spam caught each day, dangerous links people clicked, settings weaker than "
        "Microsoft's presets, and the allow and block list (needs Global Reader; link clicks also need Defender "
        "for Office 365)."
    )
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)
    more_with = ("defender_o365_p1",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects("email_threats_status", [("status", {"available": False, "parts": {}})])
            return
        now = events.clock().replace(microsecond=0)
        previous = store.latest_run(ctx.conn, ctx.tenant["id"], self.key)
        before = previous["id"] if previous else None
        status = {"available": True, "checkedAt": iso(now), "parts": {}, "cut": []}
        self._threats(ctx, now, before, status)
        self._clicks(ctx, now, before, status)
        self._settings(ctx, status)
        self._lists(ctx, status)
        ctx.objects("email_threats_status", [("status", status)])

    def _threats(self, ctx: RunContext, now: datetime, before: int | None, status: dict) -> None:
        cutoff = (now - timedelta(days=KEEP_DAYS)).date()
        kept = {r["_id"]: r.get("counts") or [] for r in self._stored(ctx, before, "threat_day")}
        rows = self._pages(
            ctx,
            status,
            "threats",
            "Get-MailTrafficATPReport",
            {**_span(cutoff + timedelta(days=1), now.date()), "AggregateBy": "Day"},
        )
        found = days_of(rows or [])
        status["parts"]["threats"] = FAILED if rows is None else READ
        status["threatsGiven"] = bool(found)
        days = merge_days(kept, found, "threats" in status["cut"])
        days = {d: c for d, c in sorted(days.items()) if d > cutoff.isoformat()}
        ctx.objects("threat_day", [(d, {"counts": c}) for d, c in days.items()])
        if found:
            totals = dict.fromkeys((PHISH, MALWARE, SPAM), 0)
            for counts in days.values():
                for _, verdict, _, n in counts:
                    if verdict in totals:
                        totals[verdict] += n
            for verdict, n in totals.items():
                ctx.metric(f"email_threats.{verdict}", n)

    def _clicks(self, ctx: RunContext, now: datetime, before: int | None, status: dict) -> None:
        cutoff = (now - timedelta(days=KEEP_DAYS)).date().isoformat()
        kept = {r["_id"]: r for r in self._stored(ctx, before, "link_click")}
        old = next(iter(self._stored(ctx, before, "email_threats_status")), {})
        covered = {d for d in old.get("clickDays") or [] if isinstance(d, str)}
        if ctx.capabilities.get("defender_o365_p1") is False:
            status["parts"] |= {"clicks": UNLICENSED, "link_totals": UNLICENSED}
        else:
            yesterday = now.date() - timedelta(days=1)
            first = now.date() - timedelta(days=CLICK_DAYS)
            rows = self._pages(
                ctx,
                status,
                "clicks",
                "Get-SafeLinksDetailReport",
                {**_span(first, yesterday), "Action": list(CLICKS)},
            )
            status["parts"]["clicks"] = FAILED if rows is None else READ
            if rows is not None:
                kept |= dict(c for c in map(click_of, rows) if c)
                covered |= {(first + timedelta(days=n)).isoformat() for n in range(CLICK_DAYS)}
            totals = self._read(
                ctx,
                status,
                "Get-SafeLinksAggregateReport",
                {**_span(yesterday - timedelta(days=KEEP_DAYS - 2), yesterday), "SummarizeBy": "Action"},
            )
            status["parts"]["link_totals"] = FAILED if totals is None else READ
            if totals is not None:
                links: dict[str, dict] = {}
                for row in totals:
                    into = links.setdefault(_text(row.get("Action"), 80) or "Unknown", {"messages": 0, "people": 0})
                    into["messages"] += positive(row.get("MessageCount"))
                    into["people"] += positive(row.get("RecipientCount"))
                ctx.objects("link_total", sorted(links.items()))
        # An older click is dropped with the day it was on, so the days counted and the clicks always match.
        status["clickDays"] = sorted(d for d in covered if d > cutoff)
        recent = [(k, c) for k, c in kept.items() if str(c.get("at"))[:10] > cutoff]
        recent.sort(key=lambda c: str(c[1].get("at")), reverse=True)
        recent.sort(key=lambda c: CLICK_RANK.get(c[1].get("outcome"), 9))
        if len(recent) > MAX_CLICKS:
            status["cut"].append("clicks")
        clicks = [(k, {f: v for f, v in c.items() if not f.startswith("_")}) for k, c in recent[:MAX_CLICKS]]
        ctx.objects("link_click", clicks)
        if status["parts"]["clicks"] == READ:
            ctx.metric("email_threats.clicks_past_warning", sum(c["outcome"] == WENT_PAST for _, c in clicks))

    def _settings(self, ctx: RunContext, status: dict) -> None:
        gaps: dict[str, dict] = {}
        for level in LEVELS:
            rows = self._read(ctx, status, "Get-ConfigAnalyzerPolicyRecommendation", {"RecommendedPolicyType": level})
            status["parts"][level.lower()] = FAILED if rows is None else READ
            for row in rows or []:
                setting, policy = _text(row.get("SettingName")), _text(row.get("Policy"))
                if not setting:
                    continue
                group = _text(row.get("PolicyGroup"), 80)
                gap = gaps.setdefault(
                    f"{group}:{policy}:{setting}",
                    {
                        "group": group,
                        "policy": policy,
                        "setting": setting,
                        "about": _text(row.get("SettingNameDescription")),
                        "appliedTo": _text(row.get("AppliedTo")),
                        "now": _text(row.get("CurrentConfiguration")),
                        "changed": _text(row.get("LastModified"), 40),
                    },
                )
                gap[level.lower()] = _text(row.get("Recommendation"))
        ctx.objects("policy_gap", sorted(gaps.items()))
        if status["parts"]["standard"] == READ:
            ctx.metric(
                "email_threats.below_standard",
                sum(
                    "standard" in g and bool(g["appliedTo"]) and not signed_by_microsoft(g["group"], g["policy"])
                    for g in gaps.values()
                ),
            )

    def _lists(self, ctx: RunContext, status: dict) -> None:
        allowed, blocked = [], {}
        for name, kind in LISTS.items():
            rows = self._read(ctx, status, "Get-TenantAllowBlockListItems", {"ListType": name})
            status["parts"][f"list_{kind}"] = FAILED if rows is None else READ
            if rows is None:
                continue
            blocked[kind] = sum(_letters(r.get("Action")) == "block" for r in rows)
            for n, row in enumerate(rows):
                if _letters(row.get("Action")) != "allow" or not _text(row.get("Value")):
                    continue
                entry = {
                    "kind": kind,
                    "value": _text(row.get("Value"), 500),
                    "note": _text(row.get("Notes"), NOTE_LIMIT),
                    "by": _text(row.get("ModifiedBy")),
                    "changed": _text(row.get("LastModifiedDateTime"), 40),
                    "expires": _text(row.get("ExpirationDate"), 40),
                    "lastUsed": _text(row.get("LastUsedDate"), 40),
                    "removeAfter": positive(row.get("RemoveAfter")),
                }
                allowed.append((f"{kind}:{_text(row.get('Identity'), 200) or n}", entry))
        ctx.objects("filter_allow", allowed)
        status["blocked"] = blocked

    @staticmethod
    def _stored(ctx: RunContext, run_id: int | None, kind: str) -> list[dict]:
        return store.run_objects(ctx.conn, run_id, kind) if run_id else []

    @staticmethod
    def _read(ctx: RunContext, status: dict, cmdlet: str, params: dict) -> list[dict] | None:
        try:
            return [r for r in ctx.exchange.invoke(cmdlet, params) if isinstance(r, dict)]
        except ExchangeError as exc:
            ctx.warn(f"{cmdlet} wasn't readable: {exc.message}")
            status.setdefault("reason", exc.message[:300])
            return None

    def _pages(self, ctx: RunContext, status: dict, part: str, cmdlet: str, params: dict) -> list[dict] | None:
        """Every row of a report read a page at a time, or None when it couldn't be read. A page after the first
        that fails leaves the part unread too, rather than passing off some of the rows as all of them."""
        rows: list[dict] = []
        last: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            found = self._read(ctx, status, cmdlet, {**params, "PageSize": PAGE, "Page": page})
            if found is None:
                return None
            if found == last:  # the same page again
                return rows
            rows += found
            if len(found) < PAGE:
                return rows
            last = found
        status["cut"].append(part)
        ctx.warn(f"{cmdlet} had more than {len(rows):,} rows; the rest weren't counted")
        return rows
