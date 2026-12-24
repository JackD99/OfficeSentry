"""What email protection stopped: the phishing, malware and spam Microsoft caught and how, the dangerous links
people clicked, the settings weaker than Microsoft recommends, and what has been let past the filter.

Reads ``collectors/email_threats.py``, and ``mail_protection`` for whether a preset covers everyone and whether
Safe Links records clicks. Each figure says what it covers: Microsoft may have figures for fewer than 90 days,
clicks are only known for the days Office Sentry has read, and a part that couldn't be read, or that the client's
licence leaves out, is said to be so and never shown as nought. Nothing here calls Microsoft.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from .. import mailprotection as mp
from ..collectors.email_threats import (
    BLOCKED,
    DKIM,
    DURING_SCAN,
    FAILED,
    KEEP_DAYS,
    MALWARE,
    OTHER,
    PASSED,
    PHISH,
    READ,
    SPAM,
    UNLICENSED,
    WENT_PAST,
    signed_by_microsoft,
)
from ..devices import iso_day, parse_ts
from ..mailflow import tenant_domains
from ..snapshot import TenantSnapshot
from ..text import counted, verb
from ..values import as_text, positive
from . import charts
from .data_reports import DataReport, Rows, Section, Tile, metric_trend
from .mail_reports import _no_exchange
from .registry import report

COLLECTOR = "email_threats"
NOT_COLLECTED = (
    "What email protection stopped hasn't been collected yet. Refresh Threats caught in email on the client page."
)
DEFENDER = "Defender for Office 365"

HOW = "How it was caught"
CLICKED = "Dangerous links clicked"
SETTINGS = "Weaker than Microsoft recommends"
ALLOWED = "Allowed past the filter"
DIRECTION = "Where it was going"
LINKS = "All link clicks"

THREATS = (PHISH, MALWARE)
CAUGHT = (PHISH, MALWARE, SPAM, OTHER)
VERDICTS = ("Phishing", "Malware", "Spam", "Other")

# Microsoft's name for a kind of detection, lower-cased: what it means, and whether it comes with Defender for
# Office 365 rather than the protection every mailbox has.
DETECTIONS: dict[str, tuple[str, bool]] = {
    "advanced filter": ("Microsoft's machine learning judged the message", False),
    "anti-malware engine": ("The virus scanner recognised an attachment", False),
    "bulk": ("Marketing mail over the limit set for it", False),
    "campaign": ("Part of an attack sent to many organisations", True),
    "domain reputation": ("The sender's domain is known for spam", False),
    "file detonation": ("Safe Attachments opened a file in a sandbox and saw it misbehave", True),
    "file detonation reputation": ("Safe Attachments had seen the same file misbehave elsewhere", True),
    "file reputation": ("The attachment is known to be malicious", False),
    "fingerprint matching": ("Nearly the same as a message caught before", False),
    "general filter": ("Matched rules written by Microsoft's analysts", False),
    "impersonation brand": ("Pretended to be a well-known brand", False),
    "impersonation domain": ("Used a domain made to look like one you protect", True),
    "impersonation user": ("Pretended to be somebody you protect", True),
    "ip reputation": ("The sending server is known for spam", False),
    "llm content analysis": ("Microsoft's language model read the message as harmful", False),
    "mail bombing": ("Part of a flood of mail sent to bury something", False),
    "mailbox intelligence impersonation": ("Pretended to be somebody the person writes to", True),
    "mixed analysis detection": ("Several filters agreed", False),
    "spoof dmarc": ("The sender's address was faked, and failed that domain's DMARC check", False),
    "spoof external domain": ("Faked an address at another organisation", False),
    "spoof intra-org": ("Faked an address at this organisation", False),
    "url detonation": ("Safe Links opened a link in a sandbox and saw it misbehave", True),
    "url detonation reputation": ("Safe Links had seen the same link misbehave elsewhere", True),
    "url malicious reputation": ("A link in it is known to be malicious", False),
}
DIRECTIONS = {
    "in": "Coming in",
    "within": "Between people here",
    "out": "Going out",
    "unknown": "Not given",
}
OUTCOMES = {
    WENT_PAST: "Blocked, but may have gone on",
    DURING_SCAN: "Went on before the check finished",
    BLOCKED: "Blocked",
}
CLICK_MEANS = {  # said in a click's details (rows.py)
    OUTCOMES[WENT_PAST]: "Safe Links showed its warning page, and the person may have chosen to go on to the site. Ask "
    "them whether they did and what they typed. If they gave a password, reset it, sign them out everywhere and check "
    "their sign-ins since the click.",
    OUTCOMES[DURING_SCAN]: "The person went to the site while Safe Links was still checking it, and it was judged "
    "dangerous afterwards. Ask what they saw and typed, and check their sign-ins since the click.",
    OUTCOMES[BLOCKED]: "Safe Links stopped them before the site opened, so there's nothing to put right. Someone who "
    "clicks several of these may be glad of a reminder of what to look for.",
}
CLICK_FLAGS = {WENT_PAST: "high", DURING_SCAN: "low"}
APPS = {"email client": "Email", "officedocs": "Office document", "teams": "Teams"}
LINK_ACTIONS = {
    "Allowed": "Opened, judged safe",
    "TenantAllowed": "Opened, because an admin allowed the link",
    "Blocked": "Blocked",
    "TenantBlocked": "Blocked, because an admin blocked the link",
    "ClickedEvenBlocked": "Blocked, but may have gone on",
    "TenantBlockedAndClickedThrough": "Blocked by an admin, but went on",
    "Scanning": "Still being checked",
    "ClickedDuringScan": "Went on before the check finished",
}
OUTLOOK = "Outlook"  # with DKIM, what the analyzer compares that no preset sets
GROUPS = {"ATP Safe Links": "Safe Links", "ATP Safe Attachments": "Safe Attachments", DKIM: "DKIM"}
APPLIES_TO = {"user": "Everyone", "domain": "This domain"}  # for those two; a policy's is a count
LIST_KINDS = {"sender": "Sender", "url": "Link", "file": "File", "ip": "Server address"}
NO_FIGURES = "No figures"
NOT_READ = "Not read"


def _items(value) -> list:
    return value if isinstance(value, list) else []


def _name(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _objects(snap: TenantSnapshot, kind: str) -> list[dict]:
    return [o for o in snap.objects(COLLECTOR, kind) or [] if isinstance(o, dict)]


def _threat_days(snap: TenantSnapshot, since: str) -> dict[str, Counter]:
    """{day: messages by (direction, verdict, detection)} for each day Microsoft gave figures for."""
    out: dict[str, Counter] = {}
    for row in _objects(snap, "threat_day"):
        day = as_text(row.get("_id"))
        if day <= since:
            continue
        counts = out.setdefault(day, Counter())
        for entry in _items(row.get("counts")):
            if isinstance(entry, list) and len(entry) == 4 and all(isinstance(v, str) for v in entry[:3]):
                counts[tuple(entry[:3])] += positive(entry[3])
    return out


def _chart(days: dict[str, Counter], now: datetime) -> tuple[str, str]:
    bars = []
    for back in range(KEEP_DAYS - 1, -1, -1):
        d = (now - timedelta(days=back)).date()
        counts = days.get(d.isoformat())
        if counts is None:
            bars.append((d, None, None, f"{_name(d)}: no figures from Microsoft"))
            continue
        by = Counter()
        for (_, verdict, _), n in counts.items():
            by[verdict] += n
        threats, rest = sum(by[v] for v in THREATS), by[SPAM] + by[OTHER]
        bars.append((d, rest, threats, f"{_name(d)}: {threats:,} phishing or malware, {rest:,} spam or other"))
    title = "Caught per day, phishing and malware in red"
    return charts.daily_bars(bars, label=title), title


def _value(value) -> str:
    """A setting's value as people read it: on and off, and where mail goes in words."""
    text = as_text(value)
    return {"true": "On", "false": "Off"}.get(text.lower()) or mp.ACTIONS.get(text, text)


def _applies_to(value: str) -> str:
    if not value:
        return "Nobody"
    if value.isdigit():
        return counted(int(value), "person or domain", "people or domains")
    return APPLIES_TO.get(value.lower(), value)


def _setting(gap: dict) -> str:
    """A setting in words: Microsoft's own description, when the name is only its code ("PhishThresholdLevel")."""
    name, about = as_text(gap.get("setting")), as_text(gap.get("about"))
    return about if about and " " not in name else name


@report(
    "email-threats",
    "What email protection stopped",
    "Phishing, malware and spam caught in the last 90 days and how, dangerous links people clicked, settings weaker "
    "than Microsoft recommends, and what has been let past the filter.",
    ("email_threats", "mail_protection", "mailboxes"),
    group="email",
    order=57,
    keywords="threats caught blocked stopped phishing phish malware virus spam detections threat protection status "
    "safe links clicks url safe attachments defender for office 365 value proof configuration analyzer standard "
    "strict preset recommended settings tenant allow block list allowed senders whitelist zap zero-hour auto purge",
    uses=("insurance", "compromise"),
)
def email_threats(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = (snap.objects(COLLECTOR, "email_threats_status") or [None])[0]
    if not isinstance(status, dict):
        out.unavailable = NOT_COLLECTED
        return
    if status.get("available") is False or _no_exchange(snap):
        out.unavailable = "This client has no Exchange Online, so there's no email protection to report."
        return
    parts = {k: v for k, v in (status.get("parts") or {}).items() if isinstance(v, str)}
    if parts and all(v != READ for v in parts.values()) and not _objects(snap, "threat_day"):
        reason = as_text(status.get("reason"))
        out.unavailable = "Microsoft's email protection figures couldn't be read" + (f": {reason}" if reason else ".")
        return
    out.parts = parts
    since = (now - timedelta(days=KEEP_DAYS)).date().isoformat()
    cut = _items(status.get("cut"))

    caught = _caught(snap, now, out, parts, since, "threats" in cut)
    clicks = _clicks(snap, out, parts, status, since, "clicks" in cut)
    settings = _settings(snap, out, parts)
    allowed = _allowed(snap, now, out, parts, status)
    # The figures and the chart have said what was caught: what needs doing comes next, then the detail.
    out.sections = [clicks[0], settings, allowed, caught[0], caught[1], clicks[1]]
    out.footnote = (
        "From Microsoft's threat protection, Safe Links and configuration analyzer reports. A message to five people "
        "counts five times. Caught means Microsoft judged the message harmful or unwanted: most are held or sent to "
        "Junk, but one can still arrive if a rule or an allowed sender lets it in. Quarantine and threats counts what "
        "was held, over 30 days, so its figures differ. Senders allowed to fake an address (spoofed senders) aren't "
        "listed here. Office Sentry never sees a message, and keeps a clicked link's domain, never the link."
    )


def _caught(
    snap: TenantSnapshot, now: datetime, out: DataReport, parts: dict, since: str, cut: bool
) -> tuple[Section, Section]:
    """The tiles, chart and two tables for what Microsoft caught."""
    days = _threat_days(snap, since)
    read = parts.get("threats") == READ
    known = bool(days)
    missing = (
        "Microsoft's threat figures couldn't be read, so what was caught isn't known."
        if not read
        else "Microsoft gave no figures at all, not even for mail that passed, so what was caught isn't known."
    )
    how = Section(
        HOW,
        ["Caught by", *VERDICTS, "All", "Part of", "What it means"],
        intro="Each kind of check and how many messages it caught, the most first.",
        empty=f"Nothing was caught in the {counted(len(days), 'day')} Microsoft has figures for." if known else missing,
        compare=False,
        optional=("Other",),
    )
    where = Section(
        DIRECTION,
        ["Mail", *VERDICTS, "All"],
        intro="Phishing or malware going out, or between people here, can mean an account has been taken over. Check "
        "the senders in the Defender portal (Email & collaboration > Explorer or Real-time detections).",
        empty=how.empty,
        compare=False,
        optional=("Other",),
    )
    by_check: dict[str, Counter] = {}
    by_way: dict[str, Counter] = {}
    totals: Counter = Counter()
    defender = 0
    for counts in days.values():
        for (way, verdict, check), n in counts.items():
            if verdict == PASSED or not n:
                continue
            verdict = verdict if verdict in CAUGHT else OTHER
            by_check.setdefault(check or "Not given", Counter())[verdict] += n
            by_way.setdefault(way if way in DIRECTIONS else "unknown", Counter())[verdict] += n
            totals[verdict] += n
    for check, counts in sorted(by_check.items(), key=lambda c: (-c[1].total(), c[0])):
        meaning, extra = DETECTIONS.get(check.lower(), ("", False))
        defender += counts.total() if extra else 0
        part = (DEFENDER if extra else "Built in") if meaning else ""
        how.add([check, *(counts[v] for v in CAUGHT), counts.total(), part, meaning])
    outward = 0
    for way, name in DIRECTIONS.items():
        if way not in by_way:
            continue
        counts = by_way[way]
        risky = sum(counts[v] for v in THREATS) if way in ("out", "within") else 0
        outward += risky
        where.add([name, *(counts[v] for v in CAUGHT), counts.total()], "medium" if risky else None)

    foot = "Couldn't be read" if not read else "Microsoft gave none"
    if known:
        first = min(date.fromisoformat(d) for d in days)
        foot = (
            f"Last {KEEP_DAYS} days"
            if first <= (now - timedelta(days=KEEP_DAYS - 2)).date()
            else f"Since {_name(first)}"
        )
        out.chart, out.chart_title = _chart(days, now)
        if len(days) < KEEP_DAYS - 2:
            out.notes.append(
                f"Microsoft has figures for {len(days)} of the last {KEEP_DAYS} days. The other days are left out, not "
                "counted as quiet."
            )
        if not read:
            out.notes.append(
                "Threat figures couldn't be read last time, so they stop at "
                f"{_name(max(date.fromisoformat(d) for d in days))}."
            )
        if cut:
            out.notes.append("There were more threat figures than Office Sentry reads at once, so some days are short.")
    else:
        out.notes.append(missing)
    for label, verdict in (("Phishing caught", PHISH), ("Malware caught", MALWARE), ("Spam caught", SPAM)):
        column = label.removesuffix(" caught")
        out.tiles.append(
            Tile(
                label,
                totals[verdict] if known else NO_FIGURES if read else NOT_READ,
                foot,
                None,
                Rows(HOW, some=(column,), by="how it was caught"),
                metric_trend(snap, f"{COLLECTOR}.{verdict}", now) if known else None,
            )
        )
    if defender:
        how.intro += (
            f" {counted(defender, 'message')} {verb(defender, 'was', 'were')} caught by {DEFENDER}, the rest by the "
            "protection every mailbox has."
        )
    if outward:
        out.notice = (
            f"{counted(outward, 'message')} caught as phishing or malware {verb(outward, 'was', 'were')} sent from "
            "this client, not to it. Check for an account that has been taken over."
        )
    return how, where


def _clicks(
    snap: TenantSnapshot, out: DataReport, parts: dict, status: dict, since: str, cut: bool
) -> tuple[Section, Section]:
    """The tile and two tables for links people clicked."""
    state = parts.get("clicks")
    days = [d for d in _items(status.get("clickDays")) if isinstance(d, str) and d > since]
    totals = {as_text(r.get("_id")): r for r in _objects(snap, "link_total")}
    # Microsoft counts safe clicks too, so nought of every kind means clicks aren't being recorded, or nobody
    # clicked anything: neither is a sign that nobody clicked something dangerous.
    any_recorded = any(positive(r.get("messages")) or positive(r.get("people")) for r in totals.values())
    found = [c for c in _objects(snap, "link_click") if as_text(c.get("at"))[:10] > since]
    untracked = [
        p
        for p in mp.policies(snap, "safe_links")
        if p.get("TrackClicks") is False and mp.in_effect(p) and not mp.overridden(snap, "safe_links")
    ]
    silent = parts.get("link_totals") == READ and not any_recorded and not found
    span = (
        f"in the {counted(len(days), 'day')} read so far"
        if len(days) < KEEP_DAYS - 2
        else f"in the last {KEEP_DAYS} days"
    )
    if state == UNLICENSED and not found:
        empty = f"Links are only checked with {DEFENDER}, which this client doesn't have."
    elif not days:
        empty = "Link clicks couldn't be read, so dangerous ones aren't known."
    elif silent:
        empty = "Microsoft recorded no link clicks at all, safe ones included, so dangerous ones aren't known."
    else:
        empty = f"Nobody clicked a dangerous link {span}."
    clicked = Section(
        CLICKED,
        ["Person", "What happened", "Link to", "Clicked in", "When (UTC)", "Blocked by"],
        intro=f"Clicks Safe Links blocked, or that went ahead before it finished checking, {span}. Microsoft describes "
        "a blocked click that may have gone on in two ways, so treat it as opened until the person says otherwise: "
        "ask what they typed, and check their sign-ins.",
        empty=empty,
        compare=False,
        optional=("Blocked by",),
        meanings={"What happened": CLICK_MEANS},
    )
    counts: Counter = Counter()
    rank = list(OUTCOMES)
    found = [c for c in found if c.get("outcome") in OUTCOMES]
    found.sort(key=lambda c: as_text(c.get("at")), reverse=True)
    for c in sorted(found, key=lambda c: rank.index(c["outcome"])):
        counts[c["outcome"]] += 1
        when = parse_ts(c.get("at"))
        app = as_text(c.get("app"))
        by = "" if c["outcome"] == DURING_SCAN else "An admin's block list" if c.get("byAdmin") is True else "Microsoft"
        clicked.add(
            [
                as_text(c.get("person")) or "Not given",
                OUTCOMES[c["outcome"]],
                as_text(c.get("domain")) or "Not given",
                APPS.get(app.lower(), app) or "Not given",
                when.strftime("%Y-%m-%d %H:%M") if when else "",
                by,
            ],
            CLICK_FLAGS.get(c["outcome"]),
        )

    links = Section(
        LINKS,
        ["What happened", "Messages", "People"],
        intro=f"Microsoft's own totals for every link clicked in the last {KEEP_DAYS} days, safe ones included. It "
        "counts the messages and people, not the clicks.",
        empty=f"Links are only checked with {DEFENDER}, which this client doesn't have."
        if parts.get("link_totals") == UNLICENSED
        else "Microsoft recorded no link clicks."
        if parts.get("link_totals") == READ
        else "Microsoft's link totals couldn't be read.",
        compare=False,
    )
    order = list(LINK_ACTIONS)
    for action, r in sorted(totals.items(), key=lambda t: (order.index(t[0]) if t[0] in order else 99, t[0])):
        messages, people = positive(r.get("messages")), positive(r.get("people"))
        if messages or people:
            links.add([LINK_ACTIONS.get(action, action), messages, people])

    if state == UNLICENSED:
        out.notes.append(
            f"This client doesn't have {DEFENDER}, so links aren't checked when people click them and attachments "
            "aren't opened in a sandbox first. The figures cover the protection every mailbox has."
        )
    elif state == FAILED:
        until = f" They stop at {_name(date.fromisoformat(max(days)))}." if days else ""
        out.notes.append(f"Link clicks couldn't be read last time.{until}")
    if state != UNLICENSED and untracked:
        names = ", ".join(as_text(p.get("Name")) for p in untracked)
        out.notes.append(
            f"Safe Links doesn't record clicks for the people covered by {names}, so theirs are missing. Turn on "
            "Track user clicks in the policy to see them."
        )
    elif silent and state == READ:
        out.notes.append(
            "Microsoft recorded no link clicks, safe or not. Check that a Safe Links policy covers everyone and that "
            "Track user clicks is on."
        )
    if cut:
        out.notes.append("There were more dangerous link clicks than Office Sentry keeps, so the count is short.")

    past, blocked = counts[WENT_PAST], counts[BLOCKED]
    if state == UNLICENSED and not found:
        tile = Tile("Blocked links possibly opened", "Not included", f"Needs {DEFENDER}")
    elif not days:
        tile = Tile("Blocked links possibly opened", NOT_READ, "Link clicks couldn't be read")
    elif silent:
        tile = Tile("Blocked links possibly opened", NO_FIGURES, "No clicks recorded at all")
    else:
        tile = Tile(
            "Blocked links possibly opened",
            past,
            f"{blocked:,} more blocked {span}",
            "bad" if past else "ok" if not untracked and not cut and state == READ else None,
            Rows(CLICKED, {"What happened": OUTCOMES[WENT_PAST]}) if past else Rows(CLICKED),
        )
    out.tiles.append(tile)
    return clicked, links


def _settings(snap: TenantSnapshot, out: DataReport, parts: dict) -> Section:
    standard, strict = parts.get("standard") == READ, parts.get("strict") == READ
    everyone = [level for level, whom in mp.presets_on(snap).items() if whom == "everyone"]
    section = Section(
        SETTINGS,
        ["Setting", "Policy", "Kind", "Now", "Standard", "Strict", "Applies to", "Last changed", "Microsoft's name"],
        intro="Settings weaker than Microsoft's Standard preset, which it recommends for most people, come first, then "
        "those only weaker than Strict. Turning on the Standard preset for everyone fixes them in one go, except DKIM "
        "and Outlook's external tag.",
        empty="Every setting is at least as strong as Microsoft's Standard and Strict presets."
        if standard and strict
        else "Every setting is at least as strong as Microsoft's Standard preset. Strict couldn't be compared."
        if standard
        else "The settings couldn't be compared with Microsoft's presets.",
        filter_columns=("Kind",),
        optional=("Last changed", "Microsoft's name"),
        drifts=("Applies to",),  # Microsoft's count moves whenever somebody joins or leaves
        about=("Setting", "Policy"),
    )
    rows, overridden = [], 0
    for gap in _objects(snap, "policy_gap"):
        if signed_by_microsoft(as_text(gap.get("group")), as_text(gap.get("policy"))):
            continue
        applied = as_text(gap.get("appliedTo"))
        below = "standard" in gap
        group = as_text(gap.get("group"))
        row = [
            _setting(gap),
            as_text(gap.get("policy")),
            GROUPS.get(group, group),
            _value(gap.get("now")) or "Not set",
            (_value(gap["standard"]) or "Not given") if below else "Met" if standard else NOT_READ,
            (_value(gap["strict"]) or "Not given") if "strict" in gap else "Met" if strict else NOT_READ,
            _applies_to(applied),
            iso_day(gap.get("changed")),
            as_text(gap.get("setting")),
        ]
        flag = None
        if below and applied:
            by_preset = group not in (DKIM, OUTLOOK)
            overridden += bool(by_preset and everyone)
            flag = "medium" if by_preset and not everyone else "low"
        rows.append((not below, not applied, row[2], row[1], row[0], row, flag))
    for *_, row, flag in sorted(rows, key=lambda r: r[:5]):
        section.add(row, flag)
    weaker = sum(f is not None for f in section.flags)
    # Exactly the settings counted, whether or not a preset for everyone makes them matter less.
    counted_rows = [row for row, flag in zip(section.rows, section.flags, strict=True) if flag]
    where = {c: sorted({row[section.columns.index(c)] for row in counted_rows}) for c in ("Standard", "Applies to")}
    if everyone:
        section.intro = (
            f"The {everyone[0]} preset covers everyone, so a weaker policy here only matters if it's turned off. It "
            "doesn't set DKIM or Outlook's external tag, so turn those on yourself."
        )
    if not standard or not strict:
        level = "either preset" if not standard and not strict else "Standard" if not standard else "Strict"
        out.notes.append(f"Settings couldn't be compared with {level}.")
    out.tiles.append(
        Tile(
            "Settings below Standard",
            weaker if standard else NOT_READ,
            (
                "The preset covers everyone"
                if overridden == weaker > 0
                else "Not part of a preset"
                if everyone and weaker and not overridden
                else "Microsoft's recommended level"
            )
            if standard
            else "Couldn't be compared",
            ("ok" if not weaker else None if overridden == weaker else "warn") if standard else None,
            Rows(SETTINGS, where) if weaker else Rows(SETTINGS),
        )
    )
    return section


def _allowed(snap: TenantSnapshot, now: datetime, out: DataReport, parts: dict, status: dict) -> Section:
    unread = [kind for kind in LIST_KINDS if parts.get(f"list_{kind}") != READ]
    names = {"sender": "senders", "url": "links", "file": "files", "ip": "server addresses"}
    listed = ", ".join(names[k] for k in unread)
    own = tenant_domains(snap)
    section = Section(
        ALLOWED,
        ["Allowed", "Kind", "What to check", "Ends", "Last used", "Added by", "Last changed", "Note"],
        intro="Entries in the Tenant Allow/Block List that let mail, links or files past the filter. Remove those "
        "nobody needs in the Defender portal (Policies & rules > Threat policies > Tenant Allow/Block Lists).",
        empty="Nothing is allowed past the filter in the Tenant Allow/Block List."
        if not unread
        else f"The allowed {listed} couldn't be read, so what gets past the filter isn't fully known.",
        optional=("Added by", "Last changed", "Note"),
        drifts=("Last used",),
    )
    rank = {"high": 0, "medium": 1, "low": 2}
    rows = []
    for e in _objects(snap, "filter_allow"):
        ends = parse_ts(e.get("expires"))
        if ends and ends < now:
            continue  # ended since it was read
        value, kind = as_text(e.get("value")), as_text(e.get("kind"))
        after = positive(e.get("removeAfter"))
        flag, why = "low", "Still needed?"
        if kind == "sender" and "@" not in value:
            domain = value.lower().removeprefix("*.")
            if mp.risky_domains([domain], own):
                flag, why = "high", "Free mail or this organisation's own domain, so anyone can use it to get past"
            else:
                flag, why = "medium", "A whole domain: allow the one address you need instead"
        elif not ends and not after:
            flag, why = "medium", "No end date found: give it one, or remove it"
        until = ends.date().isoformat() if ends else f"{after} days after last use" if after else "No end date found"
        row = [
            value,
            LIST_KINDS.get(kind, kind),
            why,
            until,
            iso_day(e.get("lastUsed")),
            as_text(e.get("by")),
            iso_day(e.get("changed")),
            as_text(e.get("note")),
        ]
        rows.append((rank[flag], value.lower(), row, flag))
    for *_, row, flag in sorted(rows, key=lambda r: r[:2]):
        section.add(row, flag)
    blocked = status.get("blocked") if isinstance(status.get("blocked"), dict) else {}
    blocks = sum(positive(n) for n in blocked.values())
    if unread:
        out.notes.append(f"The allowed and blocked {listed} couldn't be read.")
    all_unread = len(unread) == len(LIST_KINDS)
    bad = sum(f == "high" for f in section.flags)
    out.tiles.append(
        Tile(
            ALLOWED,
            NOT_READ if all_unread else len(section.rows),
            "The allow list couldn't be read"
            if all_unread
            else f"Without the {listed}, which weren't read"
            if unread
            else f"{counted(blocks, 'entry', 'entries')} blocked",
            None if all_unread else "bad" if bad else "warn" if section.flagged else None if unread else "ok",
            Rows(ALLOWED),
        )
    )
    return section
