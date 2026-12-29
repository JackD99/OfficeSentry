"""Home pages by role (pages in ``web/home.py``): each opens with one sentence, then the detail.

- **Today**, for technicians: a ledger of what happened across their clients, one line per thing, worst
  first, with what's new above a line and what they'd seen before (and is still open) below it: critical
  and high findings first seen or back, collections that failed or are out of date, access not granted
  yet, anything due within a week (from ``upcoming``) and the critical and high findings a collection no
  longer saw. Every line has the time it happened: the collection that found it, the run that failed, the
  day the client was added. New means since the person last looked (the last day on their first visit).
  Any line can be handed to a colleague who sees that client, or snoozed out of the list for a while: a
  finding line through its findings' own columns (``findings.hand``, ``findings.snooze``), any other line
  through ``item_state`` (migration 0049). The lines handed to the person looking are kept together at the
  top (``Today.handed_to``).
- **Clients**, for account managers: licence waste, renewals in the next 30 days, this month's reports
  waiting for approval and projects to propose, per client.
- **Helpdesk**, for a role that Today has no lines for, such as First line: a search box for whoever is calling,
  Microsoft's outages open now, and the people and devices looked up lately (``web/home.helpdesk``). Nobody chooses
  it: it's where they start instead of an empty Today.

The first two read stored state only (findings, runs, cached rollup rows, snapshots), never Microsoft, and only for the
tenants they're given, which the page narrows to the person's visible tenants and chosen group. A person picks
which one opens as their home page in Account settings (``users.home``); permissions don't change.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta

from . import (
    change_plan,
    client_portal,
    findings,
    first_read,
    item_states,
    leaving,
    own_checks,
    shared_faults,
    store,
    tenant_health,
    today_seen,
    upcoming,
)
from .checks import PROBLEM_NAMES
from .collectors import REGISTRY
from .formatting import parse
from .reports import precomputed
from .reports.monthly_review import STALE_AFTER
from .text import day, listed, plural, subject_label, verb

TODAY, CLIENTS = "today", "clients"
HELPDESK = "helpdesk"  # never a choice (``users.home``): the start page of whoever has neither of the two
HOMES = {
    TODAY: (
        "Today",
        "What happened across your clients since you last looked: new critical and high findings, collections "
        "that failed, anything due this week and what was fixed.",
    ),
    CLIENTS: (
        "To propose",
        "What to raise with each client: unused licences, renewals, projects and the year plan, and the "
        "reviews waiting for approval.",
    ),
}
DEFAULT = TODAY
NEW_SINCE = timedelta(days=1)  # what's new on Today the first time someone opens it
REVISIT = timedelta(hours=2)  # opening Today again within this keeps the line where it was
LOOKBACK = timedelta(days=7)  # critical and high findings this recent stay on Today once seen
UNSEEN_FOR = timedelta(days=30)  # and until they're seen they stay this long
RENEWAL_WITHIN = 30  # days: renewals on Clients
RENEWAL_TYPES = (upcoming.SUBSCRIPTION, upcoming.TRIAL)
NAMED = 3  # accounts or items named on a line before "and N more"
_ISO = "%Y-%m-%dT%H:%M:%SZ"
# A line's level, worst first: a collection that failed sits between critical and high; something coming up that's to
# act on now (a mailbox that's full, a renewal due tomorrow) comes after high.
LEVELS = ("critical", "bad", "high", "now", "warn", "ok")
_LEVEL_RANK = {level: i for i, level in enumerate(LEVELS)}
_TONE = {"critical": "bad", "high": "bad", "bad": "bad", "now": "bad", "warn": "warn", "ok": "ok"}
_NOUNS = {
    upcoming.SUBSCRIPTION: "subscription",
    upcoming.TRIAL: "trial",
    upcoming.APP_KEY_TYPE: "app secret",
    upcoming.APP_CERTIFICATE: "app certificate",
    upcoming.SIGN_ON: "sign-on certificate",
    upcoming.MICROSOFT: "change",
    upcoming.QUOTA: "mailbox",
    upcoming.DMARC: "domain",
    upcoming.RISK: "accepted risk",
    upcoming.LEAVER: "leaver",
}
LEAVER = "leaver"  # what it takes to see a due line about people leaving, which is less widely shown than the rest


def need_of(key: str) -> str:
    """Which of the lines a reader may see a key belongs to: its kind, but for people leaving."""
    return LEAVER if leaving.is_key(key) else key.partition(":")[0]


KINDS = ("finding", "own", "first", "collection", "access", "due", "fixed", "reply")  # what a line can be about
# The page's parts, in order. A client that couldn't be read is a gap in what's known, not a new risk, so it has
# a part of its own; what was fixed comes last.
PARTS = {
    "review": ("finding", "own", "first", "reply"),
    "due": ("due",),
    "waiting": ("collection", "access"),
    "fixed": ("fixed",),
}


def home_of(user) -> str:
    """The home page key a staff member chose, or the default."""
    try:
        chosen = user["home"]
    except (KeyError, IndexError):
        chosen = None
    return chosen if chosen in HOMES else DEFAULT


def join(parts: list[str]) -> str:
    """'a', 'a and b', 'a, b and c'."""
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


# -- Today ----------------------------------------------------------------------------------------


@dataclass
class Entry:
    """One line of Today's ledger."""

    # finding | own (a check of our own) | first (a new client's first read) | fixed | collection | access | due | reply
    kind: str
    level: str  # critical | high | bad | now | warn | ok: the colour of the line's key, and its place
    word: str  # the key's word: Critical, High, Failed, Due today, Fixed, ...
    when: datetime  # when it happened (UTC): the collection that found it, the run that failed
    tenant: dict
    text: str  # what happened, in words
    detail: str = ""  # one more line: which accounts or items, which collectors, what happens next
    target: str = ""  # what href points at: findings | fixed | collection | tenant | upcoming | a path from Coming up
    anchor: str = ""  # a fragment on that page (a check's group on Findings)
    count: int = 1  # findings or items behind the line
    key: str = (
        ""  # the item, for handing it to a colleague or snoozing it: finding:<check> | collection | access | due:...
    )
    new: bool = True  # happened since the line (or not seen yet by the person looking), or seen and still open
    marked: bool = False  # the person opened it or marked it as seen (today_seen.py)
    about: tuple[str, ...] = ()  # the collectors a collection line is about
    woke: str = ""  # when its last snooze ended (ISO, UTC)
    href: str = ""  # where to look or fix it (a portal path, set by the page)
    stamp: str = ""  # the time as the page shows it, in the MSP's timezone (set by the page)
    stamp_full: str = ""
    ids: list[int] = field(default_factory=list)  # the findings behind a finding line
    handed_to: int | None = None  # the colleague holding it (a user id)
    holder: str = ""  # their name
    handed_by: str = ""  # who handed it to them (a username)
    snoozed_until: str = ""  # out of the list until then (ISO, UTC)
    snooze_stamp: str = ""  # that time as the page shows it (set by the page)
    in_hand: bool = False  # somebody said it's being dealt with
    do_by: str = ""  # the day the team set for it (ISO), the soonest when the line is about several
    # The page can lead with the evidence and show each deadline without parsing the email's compact text.
    evidence: list[tuple[str, str]] = field(default_factory=list)  # (subject, detail) for the named findings
    deadlines: list[upcoming.Item] = field(default_factory=list)

    @property
    def need(self) -> str:
        """What ``shows`` and the hand-off list ask for this line."""
        return need_of(self.key) if self.kind == "due" else self.kind

    @property
    def due_now(self) -> int:
        """How many of a due line's items are for now rather than this week (``upcoming.Item.window``)."""
        if self.kind != "due":
            return 0
        if self.deadlines:
            return sum(i.window == upcoming.NOW for i in self.deadlines)
        return self.count if self.level == "now" else 0

    @property
    def seen_key(self) -> str:
        """The line in ``today_seen``: a check's critical findings are a line apart from its high ones."""
        return f"{self.key}:{self.level}" if self.kind == "finding" else self.key or self.kind

    @property
    def parts(self) -> frozenset[str]:
        """What the line is about, for a line whose time is only the last collection's: each deadline, and whether
        it needs attention now; each data source that failed, and whether it's being tried again by itself. A line
        someone has seen is new again when one is added, not when one goes."""
        if self.kind == "due":
            return today_seen.marks(f"{i.window == upcoming.NOW}|{i.title}" for i in self.deadlines)
        if self.kind == "collection":
            return today_seen.marks([*self.about, *([] if self.word == "Retrying" else [self.word])])
        return frozenset()

    @property
    def acts(self) -> bool:
        """Whether the line can be handed on or snoozed. A fixed finding can't, nor what a check of our own found."""
        return bool(self.key) and self.kind not in ("fixed", "own")

    @property
    def tone(self) -> str:
        return _TONE.get(self.level, "warn")

    @property
    def order(self) -> tuple:
        """New before seen, worst first, then latest first."""
        return (0 if self.new else 1, _LEVEL_RANK.get(self.level, len(LEVELS)), -self.when.timestamp())


@dataclass
class Today:
    entries: list[Entry]  # new lines first (worst first), then what was seen before and is still open
    tenants: int  # active clients looked at
    since: datetime  # the line: what happened after this is new
    new_severe: int = 0  # new critical and high findings
    new_critical: int = 0
    failing: int = 0  # clients whose collection failed or can't sign in
    stale: int = 0  # clients whose data is out of date
    waiting: int = 0  # clients that haven't granted access yet
    due: int = 0  # things coming up to act on now or this week
    fixed: int = 0  # critical and high findings no longer seen since the line
    clients: int = 0  # clients with a line
    since_label: str = "yesterday"  # how the sentence names the line; empty when each line keeps its own
    without: list[tuple[dict, str]] = field(default_factory=list)  # Coming up parts that couldn't be read
    snoozed: list[Entry] = field(default_factory=list)  # lines out of the list for now, not counted
    cleared: list[tuple[int, str]] = field(default_factory=list)  # (tenant, key) of item_state rows whose line went
    past: list[tuple[int, str]] = field(default_factory=list)  # (tenant, key) of the person's marks no longer needed
    sees: frozenset[str] = frozenset(KINDS)  # the kinds of line the person sees on at least one of the clients
    current: int = 0  # clients whose latest collection worked and is recent, of those whose collection they see
    unread: list[tuple[dict, str]] = field(default_factory=list)  # the others, each with why, snoozed or not
    # What stopped the same way at most clients: said once, and no line of any client's (``shared_faults.py``).
    shared: shared_faults.Found = field(default_factory=shared_faults.Found)
    one_company: bool = False  # it's their own company, not a client (``setup_guide.py``)

    @property
    def new(self) -> list[Entry]:
        return [e for e in self.entries if e.new]

    def handed_to(self, user_id: int | None) -> list[Entry]:
        """The lines handed to this person, new first and worst first: the page keeps them together above the
        ledger, so a hand-off lands with the person rather than among everything else."""
        return [e for e in self.entries if user_id is not None and e.handed_to == user_id]

    @property
    def seen(self) -> list[Entry]:
        return [e for e in self.entries if not e.new]

    def part(self, name: str, but: int | None = None) -> list[Entry]:
        """The lines of one part of the page (``PARTS``), without those handed to the person ``but``."""
        return [e for e in self.entries if e.kind in PARTS[name] and (but is None or e.handed_to != but)]

    @property
    def coverage(self) -> str:
        """How much of the estate the page knows about, so an empty list isn't read as all clear when some
        clients couldn't be read. Empty for someone who doesn't see collections."""
        known = self.current + len(self.unread)
        if not known:
            return ""
        apart = self.apart
        if not self.unread:
            return f"Up-to-date data from {self._only if known == 1 else f'all {known} clients'}{apart}."
        named = [f"{t['name']} {why}" for t, why in self.unread[:NAMED]]
        if (more := len(self.unread) - NAMED) > 0:
            named.append(f"{more} more {verb(more, 'needs', 'need')} a look")
        if not self.current:
            return f"No up-to-date data yet: {join(named)}."
        return f"Up-to-date data from {self.current} of {plural(known, 'client')}{apart}. {join(named)}."

    @property
    def _only(self) -> str:
        return "your company" if self.one_company else "your client"

    @property
    def apart(self) -> str:
        """ ", apart from Mailboxes": the sources a shared fault stopped."""
        titles = list(dict.fromkeys(f.title for f in self.shared.faults if f.whole))
        return f", apart from {listed(titles)}" if titles else ""

    @property
    def fine(self) -> int:
        return self.tenants - self.clients

    @property
    def needing(self) -> list[Entry]:
        """The new lines someone has to act on now, worst first. A collection the worker is trying again by itself
        and what only falls due later this week are said apart from these."""
        return [e for e in self.new if e.kind != "fixed" and e.word != "Retrying" and (e.kind != "due" or e.due_now)]

    @property
    def overdue(self) -> int:
        """Of ``due``, how many are to act on now, new or seen before."""
        return sum(e.due_now for e in self.entries)

    @property
    def due_title(self) -> str:
        """What the lines about Coming up items are called together."""
        return due_title(self.entries)

    @property
    def due_later(self) -> int:
        """New things due this week that aren't needed yet."""
        return sum(e.count - e.due_now for e in self.new if e.kind == "due")

    def sentence(self) -> str:
        """The page's opening line: what needs someone, counted, then what's due this week, what's being tried
        again and what was fixed."""
        if not self.tenants:
            return "No active clients to look after yet."
        new = self.new
        after = []
        if self.due_later:
            after.append(f"{plural(self.due_later, 'thing')} {'is' if self.due_later == 1 else 'are'} due this week.")
        retrying = sum(e.kind == "collection" and e.word == "Retrying" for e in new)
        if retrying:
            after.append(f"{plural(retrying, 'collection')} {'is' if retrying == 1 else 'are'} being tried again.")
        if self.fixed:
            after.append(f"{plural(self.fixed, 'finding')} {'was' if self.fixed == 1 else 'were'} fixed.")
        parts = self._needs()
        if parts:
            n = sum(p[0] for p in parts)
            verb = "needs" if n == 1 else "need"
            counted = [plural(*p) for p in parts]
            lead = (
                f"{counted[0]} {verb} attention."
                if len(parts) == 1
                else f"{plural(n, 'thing')} {verb} attention: {join(counted)}."
            )
        elif self.due_later or retrying:
            lead = "Nothing needs attention now."
        elif self.seen:
            n = sum(e.count for e in self.seen)
            seen = "you'd seen" if self.since_label else "you've seen"
            still = f"{plural(n, 'thing')} {seen} {'is' if n == 1 else 'are'} still open."
            lead = f"Nothing new{f' since {self.since_label}' if self.since_label else ''}. {still}"
        else:
            lead = self.quiet()
        return " ".join([lead, *after])

    def _needs(self) -> list[tuple]:
        """What needs someone, by kind: (count, one of them[, several of them])."""
        needing = self.needing
        parts = []
        if self.new_severe:
            word = (
                "critical"
                if self.new_critical == self.new_severe
                else ("critical or high" if self.new_critical else "high")
            )
            parts.append((self.new_severe, f"new {word} finding"))
        first = sum(e.kind == "first" for e in needing)
        if first:
            one = "first read" if self.one_company else "new client"
            parts.append((first, f"{one} to look through", f"{one}s to look through"))
        collections = [e for e in needing if e.kind == "collection"]
        failed = sum(e.level == "bad" for e in collections)
        if failed:
            parts.append((failed, "failed collection"))
        stale = sum(e.word == "Out of date" for e in collections)
        if stale:
            parts.append(
                (stale, "reading out of date", "readings out of date")
                if self.one_company
                else (stale, "client out of date", "clients out of date")
            )
        waiting = sum(e.kind == "access" for e in needing)
        if waiting:
            parts.append((waiting, "client waiting for access", "clients waiting for access"))
        due = sum(e.due_now for e in needing)
        if due:
            parts.append((due, "urgent item"))
        own = sum(e.count for e in needing if e.kind == "own")
        if own:
            parts.append((own, "finding of your own checks", "findings of your own checks"))
        replies = sum(e.kind == "reply" for e in needing)
        if replies:
            parts.append((replies, "client reply", "client replies"))
        return parts

    def quiet(self) -> str:
        """The opening line when nothing is new or open, claiming only what the person sees: a role that
        doesn't open a client's findings isn't told there are none."""
        nothing = []
        if "finding" in self.sees:
            nothing.append("no new critical or high findings")
        if "due" in self.sees:
            nothing.append("nothing due this week")
        if "collection" in self.sees:
            who = f"{self._only.capitalize()} is" if self.tenants == 1 else f"All {self.tenants} clients are"
            return (
                f"Nothing needs you today. {who} collecting{self.apart}{', with ' + join(nothing) if nothing else ''}."
            )
        if nothing:
            return f"Nothing needs you today: {join(nothing)}."
        return "Today lists findings, collections and what's due, and your access doesn't include any of them."

    @property
    def all_clear(self) -> str:
        """The empty list's line, for what the person sees."""
        clear = []
        if "finding" in self.sees:
            clear.append("no new critical or high findings")
        if "collection" in self.sees:
            clear.append(f"every collection is working{self.apart}")
        if "due" in self.sees:
            clear.append("nothing is due this week")
        return (join(clear).capitalize() + ".") if clear else ""

    @property
    def what_is_new(self) -> str:
        """What "new since you last looked" covers, for what the person sees."""
        new = []
        if "finding" in self.sees:
            new.append("what the night's collection found")
        if "collection" in self.sees:
            new.append("collections that failed")
        if "due" in self.sees:
            new.append("what's due this week")
        return join(new)


def _active(tenants) -> list[dict]:
    return [dict(t) for t in tenants if t["enabled"] and not t["archived_at"]]


def _at(value, fallback: datetime) -> datetime:
    return parse(value) or fallback


def named(subjects: list[str]) -> str:
    """'a · b · c and 2 more'."""
    text = " · ".join(subjects[:NAMED])
    return text + (f" and {len(subjects) - NAMED} more" if len(subjects) > NAMED else "")


def _finding_entries(
    conn,
    tenants: dict[int, dict],
    since: datetime,
    now: datetime,
    seen: today_seen.Seen | None = None,
    reader: int | None = None,
    listed: frozenset[tuple[int, str]] = frozenset(),
) -> list[Entry]:
    """Critical and high findings first seen (or back) in the last LOOKBACK, open and not accepted: one line
    per client, check, severity and whoever holds it, split at the line so what's new since it isn't mixed with what
    was seen.
    With ``seen`` each line has its own (what this person opened or marked), and one they haven't seen stays for
    UNSEEN_FOR, so a week away hides nothing. What's handed to the ``reader`` (a user id) stays until it's fixed,
    accepted or handed on, however old it is.

    What a client's first read found isn't new, so it's one line for the client (``_first_read``), less what somebody
    was handed or snoozed: that keeps its own line, among what was seen before.

    ``listed`` has the findings Today already lists as something coming up (client, ``findings.name_of``): one job is
    one line, counted once."""
    if not tenants:
        return []
    reach = (now - (UNSEEN_FOR if seen else LOOKBACK)).strftime(_ISO)
    recent = (now - LOOKBACK).strftime(_ISO)
    marks = ",".join("?" * len(tenants))
    rows = conn.execute(
        f"SELECT id, tenant_id, rule_key, object_id, severity, subject, detail, first_seen, reopened_at, handed_to,"
        f" handed_by, do_by, in_hand_at, snoozed_until, check_update FROM findings"
        f" WHERE tenant_id IN ({marks}) AND severity IN ('critical', 'high')"
        f" AND ({findings.IS_OPEN} AND (first_seen >= ? OR IFNULL(reopened_at, '') >= ?) AND {findings.IS_NEWS}"
        f"      OR {findings.IS_HANDED} AND handed_to = ?)"
        " ORDER BY rule_key, subject COLLATE NOCASE",
        (*tenants, now.strftime(_ISO), reach, reach, now.strftime(_ISO), reader),
    ).fetchall()
    line = since.strftime(_ISO)
    groups: dict[tuple, list] = {}
    ended = first_read.ends(conn, {r["tenant_id"] for r in rows})
    first_found: dict[int, list] = {}
    for r in rows:
        first = first_read.found_then(r, ended.get(r["tenant_id"]), reach)
        if first and not r["handed_to"] and not r["snoozed_until"]:
            first_found.setdefault(r["tenant_id"], []).append(r)
            continue
        if (r["tenant_id"], findings.name_of(r["rule_key"], r["object_id"])) in listed:
            continue
        at = max(r["first_seen"], r["reopened_at"] or "")
        snoozed, fresh, holder = findings.is_snoozed(r, now), at >= line, r["handed_to"]
        mine = reader is not None and holder == reader
        if seen:
            woke = "" if snoozed else r["snoozed_until"] or ""
            fresh = seen.fresh(r["tenant_id"], f"finding:{r['rule_key']}:{r['severity']}", at, woke)
            if not fresh and at < recent and not mine:
                continue
        fresh = fresh and not (first and not r["snoozed_until"])
        # Only here because it's the reader's: not news, unless its snooze has just ended.
        if (at < reach or r["check_update"] == findings.OPENED) and not r["snoozed_until"]:
            fresh = False
        groups.setdefault((r["tenant_id"], r["rule_key"], r["severity"], fresh, snoozed, holder), []).append((at, r))
    out = [_first_read(tenants[tenant_id], found, now) for tenant_id, found in first_found.items()]
    for (tenant_id, rule_key, severity, fresh, snoozed, holder), found in groups.items():
        found.sort(key=lambda f: f[0], reverse=True)
        first = found[0][1]
        subjects = [subject_label(f[1]["subject"]) for f in found]
        if len(found) == 1:
            detail = f"{subjects[0]}: {first['detail']}" if first["detail"] else subjects[0]
        else:
            detail = f"{plural(len(found), 'finding')}: {named(subjects)}"
        out.append(
            Entry(
                "finding",
                severity,
                severity.capitalize(),
                _at(found[0][0], now),
                tenants[tenant_id],
                PROBLEM_NAMES.get(rule_key, rule_key),
                detail,
                target="findings",
                anchor=f"#check-{rule_key}",
                count=len(found),
                key=f"finding:{rule_key}",
                ids=[f[1]["id"] for f in found],
                evidence=[(r["subject"], r["detail"]) for _, r in found[:NAMED]],
                handed_to=holder,
                handed_by=first["handed_by"] or "",
                snoozed_until=max(f[1]["snoozed_until"] for f in found) if snoozed else "",
                in_hand=all(f[1]["in_hand_at"] for f in found),
                do_by=min((f[1]["do_by"] for f in found if f[1]["do_by"]), default=""),
                new=fresh,
            )
        )
    return out


def lead_with_what_was_found(entry: Entry) -> None:
    """Swap a finding line's check for what was found, for the page and the email: it names nobody."""
    if entry.kind != "finding":
        return
    rule_key = entry.key.partition(":")[2]
    observations = [findings.said(rule_key, subject, detail) for subject, detail in entry.evidence]
    more = entry.count - len(observations)
    count = f"{plural(entry.count, 'finding')} · " if entry.count > 1 else ""
    found = " · ".join(observations) + (f" and {more} more" if more else "")
    entry.text, entry.detail = found, f"{count}Check: {entry.text}"


def _first_read(tenant: dict, found: list, now: datetime) -> Entry:
    """The one line for what a new client's first read found."""
    began = min(r["first_seen"] for r in found)
    return Entry(
        "first",
        "warn",
        "New client",
        _at(max(r["first_seen"] for r in found), now),
        tenant,
        f"First read on {day(began)}, {first_read.counted(found)}",
        "They were there before you added the client, so they aren't counted as new.",
        target="findings",
        count=len(found),
    )


def _fixed_entries(
    conn, tenants: dict[int, dict], since: datetime, now: datetime, seen: today_seen.Seen | None = None
) -> list[Entry]:
    """Critical and high findings a collection no longer saw since the line, or that this person hasn't seen
    fixed yet: one line per client."""
    if not tenants:
        return []
    marks = ",".join("?" * len(tenants))
    rows = conn.execute(
        f"SELECT tenant_id, rule_key, subject, detail, resolved_at FROM findings WHERE tenant_id IN ({marks})"
        f" AND resolved_at >= ? AND severity IN ('critical', 'high') AND {findings.IS_FIXED}"
        " ORDER BY resolved_at DESC, rule_key",
        (*tenants, since.strftime(_ISO)),
    ).fetchall()
    by_tenant: dict[int, list] = {}
    for r in rows:
        if seen is None or seen.fresh(r["tenant_id"], "fixed", r["resolved_at"]):
            by_tenant.setdefault(r["tenant_id"], []).append(r)
    out = []
    for tenant_id, fixed in by_tenant.items():
        names = [findings.said_fixed(r["rule_key"], r["subject"], r["detail"]) for r in fixed]
        out.append(
            Entry(
                "fixed",
                "ok",
                "Fixed",
                _at(fixed[0]["resolved_at"], now),
                tenants[tenant_id],
                f"{plural(len(fixed), 'finding')} no longer seen",
                named(names),
                target="fixed",
                count=len(fixed),
            )
        )
    return out


def _collected_at(latest: dict, now: datetime) -> datetime:
    """When the client's latest collection finished: the time of what it found."""
    finished = [
        r["finished_at"] for r in latest.values() if r["status"] in ("succeeded", "partial") and r["finished_at"]
    ]
    return _at(max(finished), now) if finished else now


def _collection(tenant: dict, latest: dict, now: datetime, shared: shared_faults.Found) -> Entry | None:
    """Why this client's data can't be trusted today, or None. The same reading as the tenants list. What's stopped at
    most clients (``shared``) isn't this one's problem."""
    if not tenant["consented_at"]:
        return Entry(
            "access",
            "warn",
            "Waiting",
            _at(tenant["created_at"], now),
            tenant,
            "Waiting for a tenant admin to grant access",
            "Nothing can be collected until they do.",
            target="tenant",
            key="access",
        )
    if not latest:
        return None  # added and consented, first collection still to come
    failed = [r for r in latest.values() if r["status"] == "failed" and not shared.covers(tenant["id"], r["collector"])]
    if failed:
        about = tuple(sorted(r["collector"] for r in failed))
        when = _at(max(r["finished_at"] or "" for r in failed), now)
        sign_in = [r["error"] for r in failed if (r["error"] or "").startswith("Sign-in failed: ")]
        if sign_in and len(sign_in) == len(failed):
            return Entry(
                "collection",
                "bad",
                "Failed",
                when,
                tenant,
                "Office Sentry can't sign in to this tenant",
                sign_in[0].removeprefix("Sign-in failed: "),
                target="collection",
                key="collection",
                about=about,
            )
        names = ", ".join(REGISTRY[r["collector"]].title for r in failed if r["collector"] in REGISTRY)
        if all(store.retry_pending(r, now) for r in failed):  # Microsoft was busy: tried again by itself
            return Entry(
                "collection",
                "warn",
                "Retrying",
                when,
                tenant,
                f"{plural(len(failed), 'collection')} failed and will be tried again",
                names,
                target="collection",
                key="collection",
                about=about,
            )
        return Entry(
            "collection",
            "bad",
            "Failed",
            when,
            tenant,
            f"{plural(len(failed), 'collection')} failed",
            names,
            target="collection",
            key="collection",
            about=about,
        )
    if any(r["status"] in ("queued", "running") for r in latest.values()):
        return None
    finished = [r["finished_at"] for r in latest.values() if r["finished_at"]]
    cutoff = (now - STALE_AFTER).strftime(_ISO)
    if finished and min(finished) < cutoff:
        return Entry(
            "collection",
            "warn",
            "Out of date",
            _at(min(finished), now) + STALE_AFTER,  # when the oldest data passed the limit
            tenant,
            "Some data is more than 36 hours old",
            "Reports and checks may be out of date.",
            target="collection",
            key="collection",
        )
    return None


def _unread(state: Entry | None, latest: dict) -> str:
    """Why a client's data isn't up to date, after its name ("hasn't approved access yet"), or ""."""
    if state is not None:
        if state.kind == "access":
            return "hasn't approved access yet"
        return {"Retrying": "is being tried again", "Out of date": "is out of date"}.get(state.word, "couldn't be read")
    if not any(r["status"] in ("succeeded", "partial") for r in latest.values()):
        return "is waiting for its first collection"
    return ""


MAILBOXES = "mailboxes"  # what folds them together, whoever's they are


def is_mailboxes(entry: Entry) -> bool:
    """Whether a line is only about mailboxes nearly full, which are one job wherever they are."""
    return bool(entry.deadlines) and all(i.type == upcoming.QUOTA for i in entry.deadlines)


def fold_title(group: list[Entry]) -> str:
    """What one line for several clients says."""
    if is_mailboxes(group[0]):
        return upcoming.mailboxes_full(sum(e.count for e in group), group[0].word)
    return group[0].text + (" per client" if group[0].count > 1 else "")


def folded(entries: list[Entry]) -> list[Entry]:
    """``entries`` for the emailed ledger, with several clients' nearly full mailboxes as one line in the first's place.
    The page folds more, and opens each fold (``web/home._ledger_groups``)."""
    groups: dict[tuple, list[Entry]] = {}
    for e in entries:
        groups.setdefault((e.word, e.holder) if is_mailboxes(e) else (id(e),), []).append(e)
    out = []
    for group in groups.values():
        if len(group) > 1:
            names = [f"{e.tenant['name']} ({e.count})" for e in group]
            clients = {"id": 0, "name": plural(len(group), "client")}
            text, count = fold_title(group), sum(e.count for e in group)
            group = [replace(group[0], tenant=clients, text=text, detail=named(names), count=count, target="upcoming")]
        out += group
    return out


def due_title(entries: list[Entry]) -> str:
    """What to call these lines' Coming up items together, in Coming up's own words."""
    due = [e for e in entries if e.kind == "due"]
    urgent = sum(e.due_now for e in due)
    if not urgent:
        return upcoming.DAYS_7
    return upcoming.NOW if urgent == sum(e.count for e in due) else f"{upcoming.NOW} or this week"


def due_lines(
    tenant: dict, items: list, when: datetime, states: item_states.States | None = None, now: datetime | None = None
) -> list[Entry]:
    """Coming up items for one client: one line each, or one line per type when there are several, apart by how soon
    they need someone, who holds them and whether they're snoozed (``states``). They carry the time of the collection
    that found them."""
    lines: dict[tuple, list] = {}
    stamp = (now or datetime.now(UTC)).strftime(_ISO)
    for item in items:
        row = item_states.of(states or {}, item) or {}
        snoozed = (row.get("snoozed_until") or "") > stamp
        lines.setdefault((item.type, item.window, row.get("handed_to"), snoozed), []).append((item, row))
    shared = Counter((kind, window) for kind, window, _, _ in lines)
    out = []
    for (kind, window, holder, snoozed), found in lines.items():
        group, rows = [item for item, _ in found], [row for _, row in found]
        level = "now" if window == upcoming.NOW else "warn"
        if len(group) == 1:
            item = group[0]
            dated = f", {item.when}" if item.when else ""
            out.append(
                Entry(
                    "due",
                    level,
                    window,
                    when,
                    tenant,
                    f"{kind}: {item.title}{dated}",
                    item.detail,
                    target=item.href or "upcoming",
                    key=f"due:{kind}:{item.title}",
                    deadlines=group,
                )
            )
        else:
            # Each part's items share a link (the report that lists them), so one line links to all of them.
            href = group[0].href if len({i.href for i in group}) == 1 else ""
            out.append(
                Entry(
                    "due",
                    level,
                    window,
                    when,
                    tenant,
                    f"{kind}: {plural(len(group), _NOUNS.get(kind, 'item'))}",
                    named([i.title for i in group]),
                    target=href or "upcoming",
                    count=len(group),
                    # Named apart from the kind's other lines, so that seeing one doesn't mark another.
                    key=f"due:{kind}{':now' if level == 'now' else ''}"
                    + (f":@{holder or ''}{'z' if snoozed else ''}" if shared[(kind, window)] > 1 else ""),
                    deadlines=group,
                )
            )
        line, until = out[-1], max((r.get("snoozed_until") or "" for r in rows), default="")
        line.handed_to = holder
        line.handed_by = next((r["handed_by"] for r in rows if r.get("handed_by")), "")
        line.in_hand = all(r.get("in_hand_at") for r in rows)
        line.do_by = min((r["do_by"] for r in rows if r.get("do_by")), default="")
        line.snoozed_until, line.woke = (until, "") if snoozed else ("", until)
    return out


def _own_entries(
    by_id: dict, own: dict[int, list[own_checks.Result]], since: datetime, now: datetime, seen: today_seen.Seen | None
) -> list[Entry]:
    """What our own critical and high checks found, a line for each client and check: while it's new or not seen yet,
    then for LOOKBACK, as for a finding. What was there at a check's first look isn't news."""
    reach = (now - (UNSEEN_FOR if seen else LOOKBACK)).strftime(_ISO)
    recent, line = (now - LOOKBACK).strftime(_ISO), since.strftime(_ISO)
    out = []
    for tenant_id, results in own.items():
        for r in results:
            found = [f for f in r.open if (f["opened_at"] or "") >= reach]
            if not found or r.check.severity not in ("critical", "high") or tenant_id not in by_id:
                continue
            at = max(f["opened_at"] for f in found)
            fresh = seen.fresh(tenant_id, r.check.key, at) if seen else at >= line
            if not fresh and at < recent:
                continue
            subjects = [subject_label(f["subject"]) for f in found]
            out.append(
                Entry(
                    "own",
                    r.check.severity,
                    r.check.severity.capitalize(),
                    _at(at, now),
                    by_id[tenant_id],
                    f"{r.check.problem} (our own check)",
                    subjects[0] if len(found) == 1 else f"{plural(len(found), 'finding')}: {named(subjects)}",
                    target="own",
                    anchor=f"#check-{r.check.id}",
                    count=len(found),
                    key=r.check.key,
                    new=fresh,
                )
            )
    return out


def _reply_entries(conn, by_id: dict) -> list[Entry]:
    """What clients' people said about a recommendation in their portal and nobody has answered yet: a question,
    a yes or a no, or that they've done it on their side. Each is a line until the team answers it on the client's
    Client portal page."""
    out = []
    for r in client_portal.waiting(conn, list(by_id)):
        label, text = {
            client_portal.QUESTION: ("Question", "{} asked about “{}”"),
            client_portal.YES: ("Yes", "{} said yes to “{}”"),
            client_portal.NO: ("No", "{} said no to “{}”"),
        }.get(r["kind"], ("Done", "{} marked “{}” done on their side"))
        out.append(
            Entry(
                "reply",
                "warn",
                label,
                parse(r["created_at"]) or datetime.now(UTC),
                by_id[r["tenant_id"]],
                text.format(r["username"], r["title"]),
                r["message"] or "",
                target="client_portal",
                key=f"reply:{r['id']}",
            )
        )
    return out


def other_lines(conn, tenants, now: datetime) -> list[Entry]:
    """The lines of Today that aren't findings or deadlines, on these active clients, for My work: a collection that
    needs someone, access not granted yet and clients' replies."""
    shared = shared_faults.find(conn)
    states = (_collection(t, tenant_health.latest_runs(conn, t["id"]), now, shared) for t in tenants)
    return [e for e in states if e] + _reply_entries(conn, {t["id"]: t for t in tenants})


def since_for(user, now: datetime) -> tuple[datetime, str, tuple[str, str]]:
    """Where Today's line falls for this person, how the page names it, and what to store for next time
    (``users.today_opened_at`` and ``today_since``). The first visit shows the last day; opening Today again
    within REVISIT keeps the line where it was; coming back later moves it to the last visit. It never
    reaches further back than LOOKBACK."""
    opened, kept = parse(_get(user, "today_opened_at")), parse(_get(user, "today_since"))
    if opened is None:
        since, label = now - NEW_SINCE, "yesterday"
    elif now - opened < REVISIT and kept is not None:
        since, label = kept, "you last looked"
    else:
        since, label = opened, "you last looked"
    since = max(since, now - LOOKBACK)
    return since, label, (now.strftime(_ISO), since.strftime(_ISO))


def base_for(user, now: datetime) -> datetime:
    """Where this person's Today starts (``users.today_from``): the day before their first visit."""
    return parse(_get(user, "today_from")) or now - NEW_SINCE


def _get(row, key: str):
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def today(
    conn,
    tenants,
    now: datetime | None = None,
    shows: Callable[[str, int], bool] | None = None,
    since: datetime | None = None,
    since_label: str = "yesterday",
    *,
    include_replies: bool = False,
    own: dict[int, list[own_checks.Result]] | None = None,
    seen: today_seen.Seen | None = None,
    reader: int | None = None,
) -> Today:
    """Today's ledger across ``tenants`` (paused and archived ones are left out): what happened since
    ``since`` (the last day without it) above the line, what was seen before and is still open below it.
    ``shows(kind, tenant id)`` says which kinds of line the person may see on each client; the rest aren't
    counted. Without it every kind is, but for people leaving (``LEAVER``). Snoozed lines are kept apart and not
    counted either. ``seen`` is one person's own marks: a line is
    then new until they've seen it, whenever it came, and ``since`` isn't used. ``reader`` is whose page
    it is: what they've been handed stays on it, however old. ``own`` has the results of our own checks the reader may
    open, by client: with none, as in an email or on a wallboard, nothing says there are any."""
    moment, now = now, now or datetime.now(UTC)
    shows = shows or (lambda kind, tenant_id: kind != LEAVER)
    since = max(seen.base, now - UNSEEN_FOR) if seen else since or now - NEW_SINCE
    active = _active(tenants)
    by_id = {t["id"]: t for t in active}
    up = upcoming.collect(conn, active, moment, leavers=lambda tenant_id: shows(LEAVER, tenant_id))
    due = [
        i
        for i in up.items
        if i.tenant
        and i.window in item_states.WEEK
        and (i.type == upcoming.LEAVER or shows("due", i.tenant["id"]))  # ``leavers`` said who sees those
    ]
    listed = frozenset((i.tenant["id"], i.finding) for i in due if i.finding)
    found = _finding_entries(conn, by_id, since, now, seen, reader, listed)
    entries = [e for e in found if shows("finding", e.tenant["id"])]
    entries += [e for e in _fixed_entries(conn, by_id, since, now, seen) if shows("fixed", e.tenant["id"])]
    states = item_states.load(conn, by_id)
    shared = shared_faults.find(conn)
    soon: dict[int, list] = {}
    current, unread_clients = 0, []
    reading: set[int] = set()
    for item in due:
        soon.setdefault(item.tenant["id"], []).append(item)
    for t in active:
        latest = tenant_health.latest_runs(conn, t["id"])
        state = _collection(t, latest, now, shared)
        if any(r["status"] in ("queued", "running") for r in latest.values()):
            reading.add(t["id"])
        if state is not None and shows(state.kind, t["id"]):
            entries.append(state)
        if shows("access" if state is not None and state.kind == "access" else "collection", t["id"]):
            if why := _unread(state, latest):
                unread_clients.append((t, why))
            else:
                current += 1
        if soon.get(t["id"]):
            entries += due_lines(t, soon[t["id"]], _collected_at(latest, now), states, now)
    # Questions are for the signed-in team. Do not copy them to a wallboard or scheduled ledger email.
    if include_replies:
        entries += [e for e in _reply_entries(conn, by_id) if shows("reply", e.tenant["id"])]
    entries += _own_entries(by_id, own or {}, since, now, seen)
    for e in entries:
        state = states.get((e.tenant["id"], e.key)) if e.kind not in ("finding", "due", "own") else None
        if state:
            e.handed_to = state["handed_to"]
            e.handed_by = state["handed_by"] or ""
            if (state["snoozed_until"] or "") > now.strftime(_ISO):
                e.snoozed_until = state["snoozed_until"]
            else:
                e.woke = state["snoozed_until"] or ""
        if seen is None:
            if e.kind not in ("finding", "own"):  # each finding was weighed on its own, above
                e.new = e.when >= since
        else:
            e.marked = (e.tenant["id"], e.seen_key) in seen.rows
            if e.kind not in ("finding", "own"):
                e.new = _is_new(conn, e, seen)
    names = usernames(conn, {e.handed_to for e in entries if e.handed_to})
    for e in entries:
        e.holder = names.get(e.handed_to, "")
    # Hand-offs and snoozes whose line has gone (the collection works again, access was granted, the item is
    # no longer on Coming up at all), on clients and kinds of line this person sees whole: the page forgets them.
    present = {(e.tenant["id"], e.key) for e in entries if e.kind != "due"}
    coming = up.items
    if planned := change_plan.held(states):  # one of Microsoft's changes can be handed on before it's coming up
        coming = coming + change_plan.items(conn, [by_id[i] for i in sorted(planned)], coming)
    present |= {(row["tenant_id"], row["item_key"]) for item in coming if (row := item_states.of(states, item))}
    present |= leaving.keys(conn, by_id)  # a date past Coming up's 90 days keeps who looks after it
    # A collection being read again hasn't worked yet, so whoever holds it keeps it until it has.
    present |= {(t["id"], "collection") for t in active if t["id"] in reading}
    unread = {t["id"] for t, _ in up.without}
    cleared = [
        (tenant_id, key)
        for tenant_id, key in states
        if (tenant_id, key) not in present
        and shows(need_of(key), tenant_id)
        and not (key.startswith("due") and tenant_id in unread)
    ]
    past = []
    if seen:
        lines, old = {(e.tenant["id"], e.seen_key) for e in entries}, (now - UNSEEN_FOR).strftime(_ISO)
        for (tenant_id, key), row in seen.rows.items():
            kind = key.partition(":")[0]
            if kind in ("finding", "first", "fixed"):  # kept while what was seen could still be listed
                gone = row.at < old and (tenant_id, key) not in lines
            else:
                gone = tenant_id in by_id and (tenant_id, key) not in lines and shows(need_of(key), tenant_id)
                gone = gone and not (kind == "due" and tenant_id in unread)
            if gone:
                past.append((tenant_id, key))
    snoozed = sorted((e for e in entries if e.snoozed_until), key=lambda e: e.order)
    entries = [e for e in entries if not e.snoozed_until]
    entries.sort(key=lambda e: e.order)
    new = [e for e in entries if e.new]
    collections = [e for e in entries if e.kind == "collection"]
    return Today(
        entries,
        len(active),
        since,
        new_severe=sum(e.count for e in new if e.kind == "finding"),
        new_critical=sum(e.count for e in new if e.kind == "finding" and e.level == "critical"),
        failing=sum(1 for e in collections if e.level == "bad"),
        stale=sum(1 for e in collections if e.word == "Out of date"),
        waiting=sum(1 for e in entries if e.kind == "access"),
        due=sum(e.count for e in entries if e.kind == "due"),
        fixed=sum(e.count for e in new if e.kind == "fixed"),
        clients=len({e.tenant["id"] for e in entries if e.kind != "fixed"}),
        since_label=since_label,
        without=up.without,
        snoozed=snoozed,
        cleared=cleared,
        past=past,
        sees=frozenset(k for k in KINDS if any(shows(k, t["id"]) for t in active)),
        current=current,
        unread=unread_clients,
        shared=shared.only(by_id),
    )


def _is_new(conn, e: Entry, seen: today_seen.Seen) -> bool:
    """Whether a line that isn't about findings is new to this person. A deadline and a failed collection carry
    the time of every night's collection, so once seen they're new again only with something added, or when the
    collection worked in between."""
    tenant_id, at = e.tenant["id"], e.when.strftime(_ISO)
    row = seen.rows.get((tenant_id, e.seen_key))
    if row is None or e.kind not in ("due", "collection"):
        return seen.fresh(tenant_id, e.seen_key, at, e.woke)
    if e.woke > row.at or e.parts - row.parts:
        return True
    if e.kind == "due" or not e.about:
        return False
    marks = ",".join("?" * len(e.about))
    worked = conn.execute(
        f"SELECT 1 FROM runs WHERE tenant_id = ? AND collector IN ({marks}) AND status IN ('succeeded', 'partial')"
        " AND finished_at > ? LIMIT 1",
        (tenant_id, *e.about, row.at),
    ).fetchone()
    return worked is not None


def usernames(conn, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    marks = ",".join("?" * len(user_ids))
    rows = conn.execute(f"SELECT id, username FROM users WHERE id IN ({marks})", tuple(user_ids)).fetchall()
    return {r["id"]: r["username"] for r in rows}


# -- Clients --------------------------------------------------------------------------------------


@dataclass
class ClientRow:
    tenant: dict
    waste: float | None  # licence waste a month, None without prices or licence data
    renewal: upcoming.Item | None  # the next renewal or trial end within RENEWAL_WITHIN days
    renewals: int  # how many fall due by then, never a lapsing one
    report_state: str | None  # this month's report: draft, in_review, approved or sent; None off a plan
    report_ready: bool
    projects: int  # recommended projects not declined
    proposed: int  # of which marked Proposed or Agreed
    score: float | None  # Secure Score, %
    note: str = ""
    lapsing: upcoming.Item | None = None  # a subscription in its grace period, suspended or locked out
    lapsings: int = 0  # each needs a decision, whatever date Microsoft gives it
    # Who the team handed the renewal to and where they are with it (``item_states.how_far``), then the lapsing one.
    renewal_holder: tuple[str, str] = ("", "")
    lapsing_holder: tuple[str, str] = ("", "")

    @property
    def to_propose(self) -> int:
        return self.projects - self.proposed

    @property
    def anything(self) -> bool:
        """Whether there's something to raise with the client now."""
        return bool(self.lapsings or self.renewals or self.projects or self.waste)


@dataclass
class Clients:
    rows: list[ClientRow]
    currency: str
    period: str  # the month-end period being reported
    period_label: str
    on_plan: int  # clients on a month-end report plan
    pending: list[dict] = field(default_factory=list)  # clients the worker is still working out, in no figure here
    due: list[upcoming.Item] = field(default_factory=list)  # what ``renewals`` and ``lapsing`` count

    @property
    def waste(self) -> float | None:
        known = [r.waste for r in self.rows if r.waste is not None]
        return sum(known) if known else None

    @property
    def wasting(self) -> int:
        return sum(1 for r in self.rows if r.waste)

    @property
    def renewals(self) -> int:
        return sum(r.renewals for r in self.rows)

    @property
    def lapsing(self) -> int:
        return sum(r.lapsings for r in self.rows)

    @property
    def lapsing_rows(self) -> list[ClientRow]:
        """The clients with a lapsing subscription, the soonest to lose its data first."""
        rows = [r for r in self.rows if r.lapsing]
        return sorted(rows, key=lambda r: (r.lapsing.due or date.max, r.tenant["name"].lower()))

    @property
    def to_propose(self) -> int:
        return sum(r.to_propose for r in self.rows)

    def sentence(self, money) -> str:
        """The page's opening line. ``money(value)`` formats an amount in the installation's currency."""
        if not self.rows:
            return "No active clients yet."
        parts = []
        # What someone is about to lose comes first, then the work, then what has a date, then money.
        if self.lapsing:
            parts.append(
                f"{plural(self.lapsing, 'subscription')} {verb(self.lapsing, 'has', 'have')} lapsed and"
                f" {verb(self.lapsing, 'needs', 'need')} a decision"
            )
        if self.to_propose:
            parts.append(f"{plural(self.to_propose, 'project')} to propose")
        parts.append(
            f"{plural(self.renewals, 'renewal')} in the next {RENEWAL_WITHIN} days"
            if self.renewals
            else f"no renewals in the next {RENEWAL_WITHIN} days"
        )
        if self.waste is None:
            parts.append("licence waste isn't counted until licence prices are set")
        elif self.waste:
            parts.append(f"{money(self.waste)} a month of licence waste at {plural(self.wasting, 'client')}")
        else:
            parts.append("no licence waste")
        text = "; ".join(parts) + "."
        return text[0].upper() + text[1:]


def clients(
    conn,
    tenants,
    period: str,
    period_label: str,
    currency: str,
    now: datetime | None = None,
    *,
    rollup=None,
    queue=None,
    pipeline=None,
    wait: float | None = None,
) -> Clients:
    """Per client: waste, renewals, this month's report and projects.

    ``rollup(tenant)`` gives the cached rollup row (``monthly_review.rollup_row``), ``queue(tenants)`` this
    month's month-end rows and ``pipeline(tenants)`` the recommended projects; the page passes them so this
    reads the same cached data the other pages do. ``wait`` is how many seconds it may spend building that data
    (``precomputed.ready``).
    """
    from . import month_end, projects
    from .reports.monthly_review import rollup_row

    moment, now = now, now or datetime.now(UTC)
    active, late = _active(tenants), []
    if wait is not None:
        active, late = precomputed.ready(conn, active, ("review", "projects", "upcoming"), wait)
    rollup = rollup or (lambda t: rollup_row(conn, t, cached=True))
    queued = {
        r.tenant["id"]: r for r in (queue or (lambda ts: month_end.queue(conn, ts, period, now, cached=True)))(active)
    }
    piped = {
        r.tenant["id"]: r for r in (pipeline or (lambda ts: projects.pipeline(conn, ts, now, cached=True)))(active).rows
    }
    up = upcoming.collect(conn, active, moment)
    # Two different things: a lapsing subscription needs a decision, and its date, when the data is deleted, may be
    # months off; a renewal is a date in the calendar.
    renewals: dict[int, list] = {}
    lapsing: dict[int, list] = {}
    for item in up.items:
        if item.tenant and item.type in RENEWAL_TYPES:
            if item.lapsing:
                lapsing.setdefault(item.tenant["id"], []).append(item)
            elif item.days is not None and item.days <= RENEWAL_WITHIN:
                renewals.setdefault(item.tenant["id"], []).append(item)
    states = item_states.load(conn, [t["id"] for t in active])
    held = [(item_states.of(states, i[0]) or {}).get("handed_to") for i in (*renewals.values(), *lapsing.values())]
    names = usernames(conn, {who for who in held if who})

    def holder(items: list) -> tuple[str, str]:
        row = item_states.of(states, items[0]) if items else None
        return (names[row["handed_to"]], item_states.how_far(row)) if row and row["handed_to"] in names else ("", "")

    rows = []
    for t in active:
        roll = rollup(t)
        waste = roll["kpis"]["waste"].value if "waste" in roll["kpis"] else None
        score = roll["kpis"]["secure_score.pct"].value if "secure_score.pct" in roll["kpis"] else None
        q = queued.get(t["id"])
        p = piped.get(t["id"])
        recs = [r for r in (p.recommendations if p else []) if r.status != "declined"]
        mine, lapsed = renewals.get(t["id"], []), lapsing.get(t["id"], [])
        rows.append(
            ClientRow(
                t,
                waste,
                mine[0] if mine else None,
                len(mine),
                q.state if q else None,
                bool(q and q.ready),
                len(recs),
                sum(r.status in ("proposed", "agreed") for r in recs),
                score,
                p.note if p else "",
                lapsed[0] if lapsed else None,
                len(lapsed),
                holder(mine),
                holder(lapsed),
            )
        )
    # A client with something lapsing first, then the most licence waste, and those with nothing to raise last.
    rows.sort(key=lambda r: (not r.lapsings, not r.anything, -(r.waste or 0), -r.renewals, r.tenant["name"].lower()))
    late.sort(key=lambda t: t["name"].lower())
    due = [i for items in (*renewals.values(), *lapsing.values()) for i in items]
    return Clients(rows, currency, period, period_label, len(queued), late, due)
