"""What happened: one list of dated events, read from everything that's stored.

A ``Happening`` is one event: when it was and how exactly that's known, who it's about, what was done, and the key of
the report it comes from. Nothing here is stored twice or read from Microsoft. A person's timeline, the client's
Timeline, activity alerts and the histories on account, mailbox, group and site pages all say what happened with it.

``person``, ``around`` and ``day`` read every source in ``SOURCES``. Whoever is reading gets what's in the reports they
can open and nothing else: ``opens`` is asked before a source is read, so what's left out is never counted, cut to
length or hinted at either. ``None`` means nobody is reading, as for a check.

Each event is its own statement. Nothing here says that one thing led to another, and a list with nothing in it says
what was looked at (``Found.read``), never that nothing else happened.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import unquote, urlsplit

from . import adminactivity, clouds, defender, events, identity_protection, networks, signins, store
from . import formatting as fmt
from .app_access import SENSITIVE_DELEGATED
from .auditlog import addon, operations
from .authmethods import short_names
from .collectors import email_threats, quarantine
from .devices import parse_ts
from .mailflow import inbox_rule_risk, is_external, mailbox_forwarding, tenant_domains
from .snapshot import TenantSnapshot
from .state_history import READABLE, objects_of
from .text import plural
from .times import ISO
from .values import as_count, as_text, positive

log = logging.getLogger(__name__)

# How exactly it's known when something happened.
TIME = "time"  # to the second, from a log that wrote it down
DAY = "day"  # on this day
BETWEEN = "between"  # after ``since`` and by ``at``: a nightly read noticed it, and the one before hadn't
BY = "by"  # by ``at``: it was there the first time Office Sentry looked

AROUND_DAYS = 3  # each side of a moment
FAILED_IN_A_DAY = signins.REPEATED_FAILURES  # failed sign-ins in a day that make a line of their own
EARLIER_RUNS = 3  # runs before a day that are looked in for something seen before, when it's about everyone
ONE_DAY = timedelta(days=1)
CHANGES_BACK = timedelta(days=365)  # how long before a period to look for a policy that was already off in it
TONES = {"critical": "bad", "high": "bad", "medium": "warn", "low": None}

# What each kind of line on a client's Timeline is called, before its title.
KIND_LABELS = {
    "first": "Findings",
    "finding": "Finding",
    "fixed": "Finding",
    "ended": "Finding",
    "reopened": "Came back",
    "accepted": "Accepted risk",
    "admin": "Admin change",
    "report": "Report",
    "approved": "Report",
    "note": "Note",
    "action": "Next step",
    "collection": "Collection",
    "client": "Client",
}


@dataclass
class Happening:
    """One event. ``report`` is the key of the report it's from, which whoever sees the event has to be able to open."""

    at: datetime
    report: str
    title: str
    detail: str = ""
    area: str = ""  # "Sign-in", "Mailbox": the column a person's timeline shows
    level: str = ""  # a severity (critical, high, medium, low) or a tone (ok, warn, bad); "" for none
    exact: str = TIME
    since: datetime | None = None  # with BETWEEN, the last time it was known not to have happened yet
    until: datetime | None = None  # the last day of a run of days (collection failed three nights running)
    who: str = ""  # the account it's about
    ip: str = ""
    country: str = ""
    app: str = ""
    # For a client's Timeline: the group its filter puts it in, a ``KIND_LABELS`` key, the word beside the level's
    # square, where the title opens and how many things the line stands for.
    group: str = ""
    kind: str = ""
    word: str = ""
    target: str = ""
    href: str = ""
    count: int = 1
    record: dict | None = None  # what it was read from, for an alert that sends the detail on

    @property
    def text(self) -> str:
        return f"{self.title} · {self.detail}" if self.detail else self.title

    @property
    def tone(self) -> str | None:
        """bad, warn, ok or None."""
        return TONES.get(self.level, self.level or None)

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind.capitalize())

    @property
    def day(self) -> date:
        return self.at.date()

    @property
    def earliest(self) -> datetime:
        """The first moment it can have happened."""
        return self.since or self.at

    @property
    def latest(self) -> datetime:
        """The last moment it can have happened, or the end of a run of days."""
        end = self.until or self.at
        return end + timedelta(days=1, seconds=-1) if self.exact == DAY else end

    @property
    def when(self) -> str:
        """When it was, as exactly as that's known: "23 Dec 2026, 11:20 GMT", "Between 22 and 23 Dec 2026"."""
        if self.exact == BY:
            return f"On or before {fmt.day(self.at)}"
        if self.exact == BETWEEN and self.since is not None:
            first, last = fmt.local(self.since), fmt.local(self.at)
            if first.date() == last.date():
                return f"{fmt.date_text(last.date())}, between {fmt.clock(first)} and {fmt.clock(last)}"
            return f"Between {_days(first.date(), last.date(), 'and')}"
        if self.until is not None and self.until.date() != self.day:
            return _days(self.day, self.until.date(), "to")
        return fmt.date_text(self.day) if self.exact == DAY else fmt.when(self.at)

    @property
    def in_month(self) -> str:
        """The day as a client's Timeline shows it, under its month: "3 Oct", or "3 to 5 Oct" for a run."""
        if self.until is None or self.until.date() == self.day:
            return f"{self.at.day} {self.at:%b}"
        if self.until.month == self.at.month:
            return f"{self.at.day} to {self.until.day} {self.at:%b}"
        return f"{self.at.day} {self.at:%b} to {self.until.day} {self.until:%b}"

    @property
    def dates(self) -> str:
        """The day in full for downloads: "2026-10-03", or "2026-10-03 to 2026-10-05"."""
        if self.until is None or self.until.date() == self.day:
            return self.day.isoformat()
        return f"{self.day.isoformat()} to {self.until.date().isoformat()}"


def _days(first: date, last: date, word: str) -> str:
    """Two days as one phrase: "22 and 23 Dec 2026", "30 Nov and 1 Dec 2026"; both in full in other date styles."""
    if fmt.current().style == "uk" and first.year == last.year:
        start = f"{first.day}" if first.month == last.month else f"{first.day} {first:%b}"
        return f"{start} {word} {fmt.date_text(last)}"
    return f"{fmt.date_text(first)} {word} {fmt.date_text(last)}"


def days(first: datetime, last: datetime, word: str = "to") -> str:
    """The days of two moments as one phrase, in the install's time zone: "3 to 10 Dec 2026"; one day on its own."""
    a, b = fmt.local(first).date(), fmt.local(last).date()
    return fmt.date_text(a) if a == b else _days(a, b, word)


def noticed(report: str, on: str, area: str, text: str, tone: str | None = None) -> Happening:
    """A change between two nightly reads, by the day of the later one: what the histories on account, mailbox, group
    and site pages list."""
    return Happening(
        datetime.combine(date.fromisoformat(on[:10]), time(), UTC), report, text, "", area, tone or "", DAY
    )


def admin_change(e: dict, by: str | None = None) -> Happening | None:
    """An admin change (``adminactivity.normalise``) in the words every page uses, or None for one with no time.
    ``by`` is who made it, when it isn't the name the log has."""
    at = parse_ts(e.get("time"))
    if at is None:
        return None
    targets = ", ".join(str(t) for t in e.get("targets") or [] if t)
    if e.get("more_targets"):
        targets += f" and {e['more_targets']} more"
    actor = e.get("actor") if by is None else by
    look = adminactivity.review(e)
    parts = [
        e.get("detail") or "",
        f"by {actor}" if actor else "",
        "failed" if e.get("result") not in ("success", "", None) else "",
        look[1] if look else "",
    ]
    return Happening(
        at,
        "admin-activity",
        as_text(e.get("activity")) + (f": {targets}" if targets else ""),
        " · ".join(p for p in parts if p),
        "Admin change",
        look[0] if look else "",
        who=targets,
        ip=as_text(e.get("ip")),
        record=e,
    )


# -- Asking ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Who:
    """One account: its object ID, and its sign-in name and address in lower case."""

    id: str
    names: frozenset[str]

    def named(self, value) -> bool:
        return isinstance(value, str) and value.lower() in self.names

    def of(self, row: dict, user_id: str = "userId", user: str = "user") -> bool:
        return row.get(user_id) == self.id or self.named(row.get(user))


@dataclass
class Ask:
    """What a source is asked for: a client, from when to when, and one account or (None) everyone."""

    snap: TenantSnapshot
    start: datetime
    end: datetime
    who: Who | None = None
    counted: Counter = field(default_factory=Counter)  # ordinary events by what they are: "sign-ins" -> 214

    @property
    def conn(self):
        return self.snap.conn

    @property
    def tenant_id(self) -> int:
        return self.snap.tenant["id"]

    @property
    def people(self) -> set[str] | None:
        return None if self.who is None else {self.who.id, *self.who.names}

    def about(self, row: dict, user_id: str = "userId", user: str = "user") -> bool:
        return self.who is None or self.who.of(row, user_id, user)

    def rows(self, collector: str, kind: str) -> list[dict]:
        return [r for r in self.snap.objects(collector, kind) or [] if isinstance(r, dict)]

    def covers(self, h: Happening) -> bool:
        return h.latest >= self.start and h.earliest <= self.end


# -- The sources -----------------------------------------------------------------------------------------------------


def _admin_changes(ask: Ask) -> Iterator[Happening]:
    """Changes made in the directory: by or to the account, or everyone's."""
    names = None if ask.who is None else ask.who.names
    found = adminactivity.from_history(ask.conn, ask.tenant_id, ask.start, ask.end, people=names)
    held = ask.snap.objects("admin_activity", "admin_event")
    for e in adminactivity.with_snapshot(found, held) if found else held or []:
        own = ask.who is not None and ask.who.named(e.get("actor"))
        if ask.who is not None and not own and not any(ask.who.named(t) for t in e.get("targets") or []):
            continue
        h = admin_change(e, "" if own else None)
        if h is not None:
            h.area = "Done by this account" if own else h.area
            yield h


def _sign_ins(ask: Ask) -> Iterator[Happening]:
    """Risky sign-ins, days with many failures, unusual countries and the first sign-in from each country. The rest are
    counted, not listed."""

    def one(at, title, level="", row=None, **more) -> Happening | None:
        when, row = parse_ts(at), row or {}
        who = as_text(row.get("user"))
        return when and Happening(when, "sign-ins", title, "", "Sign-in", level, who=who, **more)

    def risky(r: dict) -> Happening | None:
        return one(
            r.get("time"),
            f"{as_text(r.get('level')).capitalize() or 'Risky'} risk sign-in from "
            f"{signins.country(r.get('country'))} ({as_text(r.get('ip')) or 'unknown address'})"
            + ("" if r.get("succeeded") else ", blocked"),
            "high" if r.get("succeeded") else "medium",
            r,
            ip=as_text(r.get("ip")),
            country=as_text(r.get("country")),
            app=as_text(r.get("app")),
        )

    seen = set()
    for r in ask.rows("sign_ins", "risky_sign_in"):
        if ask.about(r) and (h := risky(r)):
            seen.add((h.at, h.ip))
            yield h

    failed: dict[tuple[str, date], list[dict]] = {}
    countries: set[str] = set()
    for s in events.signins_between(ask.conn, ask.tenant_id, ask.start, ask.end, oldest_first=True, people=ask.people):
        ask.counted["sign-ins"] += 1
        code = signins.code(s["status"]["errorCode"])
        place = s["location"]["countryOrRegion"]
        row = {
            "user": s["userPrincipalName"] or s["userId"],
            "time": s["createdDateTime"],
            "country": place,
            "ip": s["ipAddress"],
            "app": s["appDisplayName"],
            "level": s["riskLevelDuringSignIn"],
            "succeeded": code == 0,
            "code": code,
            "reason": s["status"]["failureReason"],
        }
        if code == 0 and place:
            countries.add(place)
        if signins.outcome(code) == "failure":
            failed.setdefault((as_text(row["user"]).lower(), parse_ts(row["time"]).date()), []).append(row)
        if row["level"] in signins.RISK_LEVELS and s["riskState"] in signins.OPEN_RISK:
            h = risky(row)
            if h and (h.at, h.ip) not in seen:
                yield h
    for (_, on), rows in failed.items():
        if len(rows) < FAILED_IN_A_DAY:
            continue
        last = rows[-1]
        places = sorted({r["country"] for r in rows if r["country"]})
        yield Happening(
            datetime.combine(on, time(), UTC),
            "sign-ins",
            f"{len(rows)} failed sign-ins" + (f" from {', '.join(places)}" if places else ""),
            f"the last: {signins.meaning(last['code'], last['reason'])}",
            "Sign-in",
            "medium",
            DAY,
            who=as_text(last["user"]),
            count=len(rows),
        )

    if not ask.counted["sign-ins"]:  # no history of its own: what the week's summary says
        for r in ask.rows("sign_ins", "sign_in_account"):
            if not ask.about(r) or not r.get("lastFailure"):
                continue
            n = as_count(r.get("failed"))
            many = n >= signins.REPEATED_FAILURES
            if ask.who is None and not many:
                continue
            why = signins.meaning(r.get("lastFailureCode"), r.get("lastFailureReason"))
            title = f"Last of {plural(n, 'failed sign-in')}: {why}"
            if h := one(r["lastFailure"], title, "medium" if many else "", r):
                yield h

    unusual = signins.unusual_countries(ask.snap)
    for r in ask.rows("sign_ins", "sign_in_location"):
        if ask.about(r) and r.get("country") in unusual and r.get("lastSuccess"):
            ips = ", ".join(as_text(i) for i in r.get("ips") or [])
            title = f"Signed in from {r['country']}, unusual for this tenant" + (f" ({ips})" if ips else "")
            if h := one(r["lastSuccess"], title, "medium", r, country=r["country"]):
                yield h
    yield from _first_countries(ask, countries)


def _first_countries(ask: Ask, countries: set[str]) -> Iterator[Happening]:
    """The first sign-in from each country, from the daily summaries; without them, from the nightly reads."""
    kept = events.coverage(ask.conn, ask.tenant_id, "signins").detailed_from
    if kept is None:
        for s in _first_seen(ask, "sign_ins", "sign_in_location", lambda r: [r.get("country")], "userId"):
            if s.since is not None:  # a country the account hadn't signed in from before
                yield s.happening(
                    "sign-ins", "Sign-in", f"First sign-in from {signins.country(s.value)} seen", "medium"
                )
        return
    # In its first day, a country may only be where the history starts.
    start = datetime.fromtimestamp(kept, UTC) + ONE_DAY
    firsts: list[tuple[str, str, datetime | None]] = []
    if ask.who is None:
        for v in events.visits(ask.conn, ask.tenant_id, countries, ask.start, ask.end):
            if v.before is None and v.first is not None:
                firsts.append((v.user, v.country, datetime.fromtimestamp(v.first, UTC)))
    else:
        first: dict[str, tuple[str, str]] = {}
        days = (f"{start - ONE_DAY:%Y-%m-%d}", f"{ask.end:%Y-%m-%d}")
        for r in events.daily_for(ask.conn, ask.tenant_id, ask.people, *days):
            if r.country and r.succeeded:
                first.setdefault(r.country, (r.user, r.first))
        firsts = [(user, country, parse_ts(at)) for country, (user, at) in first.items()]
    home = {o.get("countryLetterCode") for o in ask.rows("tenant_profile", "organization")}
    # The country most sign-ins come from is home too: a client doesn't always give Microsoft its own.
    by_sign_ins = sorted(ask.rows("sign_ins", "sign_in_country"), key=lambda r: as_count(r.get("succeeded")))
    home |= {r.get("country") for r in by_sign_ins[-1:]}
    for user, country, at in firsts:
        if at is not None and at.date() > start.date():
            title = f"First sign-in from {signins.country(country)} on record"
            level = "" if country in home else "medium"
            yield Happening(at, "sign-ins", title, "", "Sign-in", level, who=user, country=country)


def _legacy(ask: Ask) -> Iterator[Happening]:
    """The last try with each old protocol."""
    for r in ask.rows("legacy_signins", "legacy_signin"):
        if ask.about(r) and (at := parse_ts(r.get("lastAttempt"))):
            yield Happening(
                at,
                "legacy-auth",
                f"Legacy sign-in with {r.get('client') or 'an old protocol'}: "
                f"{as_count(r.get('succeeded'))} succeeded, {as_count(r.get('failed'))} failed",
                "",
                "Sign-in",
                "medium" if r.get("succeeded") else "",
                who=as_text(r.get("user")),
            )


def _risk_detections(ask: Ask) -> Iterator[Happening]:
    """What Entra ID Protection saw, at the time of the sign-in it saw it in."""
    for r in ask.rows("risk_detections", "risk_detection"):
        at = parse_ts(r.get("happened")) or parse_ts(r.get("detected"))
        if at is None or not ask.about(r):
            continue
        is_open = r.get("state") in signins.OPEN_RISK
        place = ", ".join(as_text(r.get(k)) for k in ("city", "country", "ip") if r.get(k))
        state = signins.RISK_STATES.get(as_text(r.get("state")), "")
        yield Happening(
            at,
            "risk-detections",
            f"Risk detected: {identity_protection.kind(r)[0]}",
            " · ".join(p for p in (place, "" if state == "None" else state.lower()) if p),
            "Sign-in",
            identity_protection.severity(r) if is_open else "",
            who=as_text(r.get("user")),
            ip=as_text(r.get("ip")),
            country=as_text(r.get("country")),
        )


def link_clicks(snap: TenantSnapshot) -> list[dict]:
    """Every stored click on a dangerous link whose outcome is known (``collectors/email_threats.py``)."""
    found = snap.objects("email_threats", "link_click") or []
    return [c for c in found if isinstance(c, dict) and c.get("outcome") in email_threats.OUTCOMES]


def _clicks(ask: Ask) -> Iterator[Happening]:
    """Clicks on dangerous links in email, Teams and documents."""
    for c in link_clicks(ask.snap):
        if not ask.about(c, "", "person") or (at := parse_ts(c.get("at"))) is None:
            continue
        app = as_text(c.get("app"))
        app = email_threats.APPS.get(app.lower(), app)
        yield Happening(
            at,
            "email-threats",
            f"Clicked a dangerous link to {as_text(c.get('domain')) or 'an unknown address'}"
            + (f" ({app})" if app else ""),
            email_threats.OUTCOMES[c["outcome"]].lower(),
            "Email",
            email_threats.CLICK_FLAGS.get(c["outcome"], ""),
            who=as_text(c.get("person")),
            app=app,
        )


def _quarantined(ask: Ask) -> Iterator[Happening]:
    """Days phishing or malware for the account was held back, and quarantined mail released or asked for. Spam and
    bulk mail are counted."""
    for p in ask.rows("quarantine", "quarantine_person"):
        address, days = as_text(p.get("address")), p.get("days")
        if not isinstance(days, dict) or not ask.about(p, "", "address"):
            continue
        for on, kinds in days.items():
            midnight = parse_ts(on)
            if midnight is None or not isinstance(kinds, dict):
                continue
            if not ask.start.date() <= midnight.date() <= ask.end.date():
                continue
            ask.counted["messages quarantined"] += sum(positive(n) for n in kinds.values())
            threats = {k: n for k in quarantine.THREATS if (n := positive(kinds.get(k)))}
            if threats:
                n = sum(threats.values())
                said = {quarantine.KIND_NAMES[k].lower(): count for k, count in threats.items()}
                yield Happening(
                    midnight,
                    "quarantine",
                    f"{plural(n, 'message')} quarantined as "
                    + (next(iter(said)) if len(said) == 1 else "phishing or malware"),
                    ", ".join(f"{count} {name}" for name, count in said.items()) if len(said) > 1 else "",
                    "Email",
                    exact=DAY,
                    who=address,
                    count=n,
                )
    for m in ask.rows("quarantine", "quarantine_message"):
        to = [as_text(a) for a in m.get("recipients") or []]
        if ask.who is not None and not any(ask.who.named(a) for a in to):
            continue
        at, state = parse_ts(m.get("received")), m.get("state")
        if at is None or state not in (quarantine.REQUESTED, quarantine.RELEASED):
            continue
        kind = m.get("kind") if m.get("kind") in quarantine.KIND_NAMES else quarantine.OTHER
        by = "by Microsoft" if m.get("byMicrosoft") is True else ""
        yield Happening(
            at,
            "quarantine",
            f"Message from {as_text(m.get('sender')) or 'an unknown sender'} quarantined",
            f"{quarantine.KIND_NAMES[kind].lower()} · "
            + ("release asked for" if state == quarantine.REQUESTED else f"since released {by}".strip()),
            "Email",
            "medium" if kind in quarantine.THREATS else "",
            who=", ".join(to),
        )


def _alerts(ask: Ask) -> Iterator[Happening]:
    """Microsoft Defender's alerts that name the account, by when Defender raised them."""
    for a in defender.alerts(ask.snap):
        users = [u for u in a.get("users") or [] if isinstance(u, str)]
        at = parse_ts(a.get("created"))
        if at is None or (ask.who is not None and not any(ask.who.named(u) for u in users)):
            continue
        severity = as_text(a.get("severity"))
        said = [
            f"{defender.SEVERITIES[severity].lower()} severity" if severity in defender.SEVERITIES else "",
            defender.ALERT_STATES.get(as_text(a.get("status")), "").lower(),
            defender.CLASSIFICATIONS.get(as_text(a.get("classification")), "").lower(),
        ]
        yield Happening(
            at,
            "security-alerts",
            f"Alert: {as_text(a.get('title')) or 'no title given'}",
            " · ".join(s for s in said if s),
            "Security alert",
            defender.FLAGS.get(severity, "") if defender.alert_open(a) else "",
            who=", ".join(users),
        )


def _phishing_tests(ask: Ask) -> Iterator[Happening]:
    """What the account did in each phishing test it was sent. Microsoft gives a time only to a password typed in; a
    click or a report was some time while the test ran."""
    tests = {s["_id"]: s for s in ask.rows("phishing_training", "phishing_simulation")}
    read = ask.snap.read_at("phishing_training", ask.end)
    for r in ask.rows("phishing_training", "phishing_result"):
        test = tests.get(r.get("simulation"))
        if test is None or not (ask.about(r) or ask.about(r, "", "email")):
            continue
        name = f"phishing test {test['name']}" if test.get("name") else "phishing test"
        began, ended = parse_ts(test.get("launched")), parse_ts(test.get("completed")) or read
        who = as_text(r.get("email")) or as_text(r.get("name"))

        def said(title, level, at=None, who=who, began=began, ended=ended) -> Happening | None:
            if at is not None:
                return Happening(at, "phishing-training", title, "", "Phishing test", level, who=who)
            if began is None:
                return None
            exact = {"exact": BETWEEN, "since": began} if ended > began else {}
            return Happening(
                max(began, ended), "phishing-training", title, "", "Phishing test", level, who=who, **exact
            )

        found = []
        if r.get("compromised") is True:
            found.append(said(f"Typed their password into the {name}", "medium", parse_ts(r.get("compromisedAt"))))
        elif r.get("clicked") is True:
            found.append(said(f"Clicked the link in the {name}", "low"))
        if r.get("reported") is True:
            found.append(said(f"Reported the {name}", "ok"))
        yield from (h for h in found if h)


# -- What a nightly read noticed -------------------------------------------------------------------------------------


@dataclass
class Sighting:
    """Something that was there on a night's read: from which read on, and whether it still is."""

    value: str
    data: dict  # as last seen
    at: datetime
    since: datetime | None  # the read before, which didn't have it; None when it was there from the first
    gone: bool

    def happening(self, report: str, area: str, text: str, level: str = "", who: str = "") -> Happening:
        exact = BY if self.since is None else BETWEEN
        return Happening(self.at, report, text, "", area, level, exact, self.since, who=who)


def _runs(ask: Ask, collector: str) -> list[tuple[int, datetime]]:
    """The collector's reads that still have their objects, oldest first, up to the moment asked about."""
    rows = ask.conn.execute(
        "SELECT id, finished_at FROM runs r WHERE tenant_id = ? AND collector = ?"
        " AND status IN ('succeeded', 'partial') AND (object_count = 0"
        " OR EXISTS (SELECT 1 FROM objects o WHERE o.run_id = r.id)) ORDER BY finished_at, id",
        (ask.tenant_id, collector),
    ).fetchall()
    last = ask.snap.as_of
    found = [
        (r["id"], at) for r in rows if (at := parse_ts(r["finished_at"])) and (not last or r["finished_at"] <= last)
    ]
    if ask.who is not None:
        return found
    inside = [n for n, (_, at) in enumerate(found) if ask.start <= at <= ask.end + ONE_DAY]
    return found[max(inside[0] - EARLIER_RUNS, 0) : inside[-1] + 1] if inside else []


def _copies(
    ask: Ask, collector: str, kind: str, field_: str, runs: list[tuple[int, datetime]]
) -> dict[int, list[dict]]:
    """The objects of a kind in each of those reads: everyone's, or those whose ``field_`` is the account's ID."""
    if ask.who is None:
        return {run_id: store.run_objects(ask.conn, run_id, kind) for run_id, _ in runs}
    if field_ == "_id":
        one = {run_id: store.find_object(ask.conn, run_id, kind, ask.who.id) for run_id, _ in runs}
        return {run_id: [data] for run_id, data in one.items() if isinstance(data, dict)}
    out: dict[int, list[dict]] = {}
    for object_id, _, run_id, data in store.matching_objects(
        ask.conn, ask.tenant_id, collector, kind, field_, ask.who.id
    ):
        out.setdefault(run_id, []).append(data | {"_id": object_id})
    return out


def _first_seen(
    ask: Ask, collector: str, kind: str, values: Callable[[dict], Iterable], field_: str = "_id"
) -> Iterator[Sighting]:
    """When each of the ``values`` read from the objects of a kind was first there. ``field_`` is where an object has
    the ID of the account it belongs to."""
    runs = _runs(ask, collector)
    copies = _copies(ask, collector, kind, field_, runs)
    first: dict[tuple, int] = {}
    last: dict[tuple, tuple[int, dict]] = {}
    for n, (run_id, _) in enumerate(runs):
        for data in copies.get(run_id, ()):
            for value in values(data):
                if value:
                    first.setdefault((data.get(field_) or (ask.who and ask.who.id), value), n)
                    last[data.get(field_) or (ask.who and ask.who.id), value] = (n, data)
    for key, n in first.items():
        since = runs[n - 1][1] if n else None
        if since is None and ask.who is None and _runs_before(ask, collector, runs[0][0]):
            continue  # there from the first of the reads looked at, which isn't the first there was
        yield Sighting(key[1], last[key][1], runs[n][1], since, last[key][0] < len(runs) - 1)


def _runs_before(ask: Ask, collector: str, run_id: int) -> bool:
    sql = (
        "SELECT 1 FROM runs WHERE tenant_id = ? AND collector = ? AND id < ? AND status IN ('succeeded', 'partial')"
        " LIMIT 1"
    )
    return ask.conn.execute(sql, (ask.tenant_id, collector, run_id)).fetchone() is not None


def _names(ask: Ask) -> dict[str, str]:
    """Sign-in names by object ID, when it's about everyone."""
    if ask.who is not None:
        return {}
    return {u["_id"]: as_text(u.get("userPrincipalName")) for u in ask.rows("users", "user")}


def _rules(ask: Ask) -> Iterator[Happening]:
    """When each inbox rule was first there."""
    domains = tenant_domains(ask.snap) or set()
    for s in _first_seen(ask, "inbox_rules", "inbox_rule", lambda r: [r.get("_id")], "mailboxId"):
        risk = inbox_rule_risk(s.data, domains)
        yield s.happening(
            "inbox-rules",
            "Mailbox",
            f'Inbox rule "{s.data.get("displayName")}" first seen'
            + (" (since removed)" if s.gone else "")
            + (f": {'; '.join(risk.reasons)}" if risk.reasons else ""),
            risk.severity if risk.severity in ("high", "medium") else "",
            as_text(s.data.get("mailbox")),
        )


def _forwarding(ask: Ask) -> Iterator[Happening]:
    """When each address a mailbox forwards to was first there."""
    domains = tenant_domains(ask.snap) or set()
    for s in _first_seen(ask, "mailboxes", "mailbox", lambda m: [mailbox_forwarding(m)]):
        outside = is_external(s.value, domains)
        yield s.happening(
            "mailboxes",
            "Mailbox",
            f"Forwarding to {s.value} first seen" + (" (outside the organisation)" if outside else ""),
            "high" if outside else "medium",
            as_text(s.data.get("PrimarySmtpAddress")),
        )


def _consents(ask: Ask) -> Iterator[Happening]:
    """When each app an account allowed for itself was first there."""
    apps, names = {a["_id"]: a for a in ask.rows("app_consents", "service_principal")}, _names(ask)

    def own(grant: dict) -> list:
        return [grant.get("_id")] if grant.get("consentType") == "Principal" else []

    for s in _first_seen(ask, "app_consents", "delegated_grant", own, "principalId"):
        app = (apps.get(s.data.get("clientId")) or {}).get("displayName") or "An app"
        scopes = sorted(p for p in s.data.get("scopes") or [] if p)
        yield s.happening(
            "apps",
            "Apps",
            f"Allowed {app}" + (f" ({', '.join(scopes)})" if scopes else "") + (" (since removed)" if s.gone else ""),
            "medium" if set(scopes) & SENSITIVE_DELEGATED else "",
            names.get(s.data.get("principalId"), ""),
        )


def _methods(ask: Ask) -> Iterator[Happening]:
    """When each MFA method was first there."""
    names = _names(ask)
    for s in _first_seen(ask, "mfa_registration", "mfa_registration", short_names):
        text = f"{s.value} first seen as an MFA method"
        yield s.happening("mfa", "MFA", text, who=names.get(s.data.get("_id"), ""))


def held_role(assignment: dict) -> str:
    """An admin role as the pages name it: "Global Administrator", "User Administrator (eligible)"."""
    return (assignment.get("roleName") or "a role") + (
        "" if assignment.get("assignment") == "active" else " (eligible)"
    )


def _roles(ask: Ask) -> Iterator[Happening]:
    """When each admin role was first there."""
    for s in _first_seen(ask, "admin_roles", "role_assignment", lambda r: [held_role(r)], "principalId"):
        who = as_text(s.data.get("userPrincipalName"))
        yield s.happening("admins", "Admin roles", f"{s.value} role first seen", "medium", who)


# -- The audit log add-on --------------------------------------------------------------------------------------------

GROUP_AREAS = {"files": "Files", "sharing": "Sharing", "audit": "Audit log"}  # the rest are Mailbox


def _item(value: str, cloud: clouds.Cloud) -> str:
    """A file in the client's SharePoint by its path; anything else whole, so a name written like an address
    never hides its host."""
    parts = urlsplit(value)
    if cloud.is_sharepoint(f"{parts.scheme}://{parts.netloc}".lower()):
        return unquote(parts.path) or value
    return value


def _audit_log(ask: Ask) -> Iterator[Happening]:
    """The add-on's records: what someone did to files, sharing and mailboxes, and what someone else did to theirs.
    Someone's own file deletes and downloads are counted per day and kind, so a busy day is one line."""
    if not addon.shown(ask.conn, ask.tenant_id):
        return
    cloud = clouds.of(ask.snap.tenant)
    files: Counter = Counter()
    last: dict[tuple[str, date, str], str] = {}
    names = None if ask.who is None else set(ask.who.names)
    for a in events.activity_between(ask.conn, ask.tenant_id, ask.start, ask.end, people=names):
        ask.counted["audit log records"] += 1
        at = datetime.fromtimestamp(a.ts, UTC)
        group, what = operations.group(a.operation), operations.label(a.operation)
        own = ask.who is None or ask.who.named(a.actor)
        if group == "files" and own and not a.attention:
            files[a.actor, at.date(), what] += 1
            last.setdefault((a.actor, at.date(), what), _item(a.object, cloud))
            continue
        if own:
            about = a.owner if a.owner and a.owner.lower() != a.actor.lower() else _item(a.object, cloud)
            text = f"{what}: {about}" if about else what
        else:  # done to the account's mailbox (or shared with it) by someone else
            who = a.actor or "someone"
            text = what.replace("by someone else", f"by {who}").replace("someone else", "this account")
            text = (text if who in text else f"{text} by {who}") + (f": {_item(a.object, cloud)}" if a.object else "")
        text += f" ({a.summary})" if a.summary else ""
        area, level = GROUP_AREAS.get(group, "Mailbox"), "medium" if a.attention else ""
        yield Happening(at, AUDIT_LOG, text, "", area, level, who=a.actor if own else a.owner, ip=a.ip)
    for (actor, on, what), n in files.items():
        text = f"{what}: {last[actor, on, what]}" if n == 1 else f"{what} {n} times"
        midnight = datetime.combine(on, time(), UTC)
        yield Happening(midnight, AUDIT_LOG, text, "", "Files", exact=DAY, who=actor, count=n)


# -- The register ----------------------------------------------------------------------------------------------------


def _collected(collector: str, kind: str) -> Callable[[Ask], bool]:
    return lambda ask: ask.snap.objects(collector, kind) is not None


def _status(collector: str, kind: str, ok: Callable[[dict], bool]) -> Callable[[Ask], bool]:
    """Whether the collector's own status says that what the source reads was read."""

    def was_read(ask: Ask) -> bool:
        found = ask.rows(collector, kind)
        return bool(found) and ok(found[0])

    return was_read


def _part(name: str) -> Callable[[dict], bool]:
    return lambda s: isinstance(s.get("parts"), dict) and s["parts"].get(name) == "read"


@dataclass(frozen=True)
class Source:
    words: str  # "link clicks", as a page says what it looked at
    read: Callable[[Ask], Iterable[Happening]]
    was_read: Callable[[Ask], bool]
    there: Callable[[Ask], bool] = lambda ask: True  # whether the client has it at all


AUDIT_LOG = "files-and-mailboxes"  # there only for a client the add-on is shown for
# Each source by the key of the report it comes from. A reader who can't open that report doesn't get its events.
SOURCES: dict[str, Source] = {
    "admin-activity": Source("admin changes", _admin_changes, _collected("admin_activity", "admin_event")),
    "sign-ins": Source(
        "sign-ins", _sign_ins, _status("sign_ins", "sign_in_status", lambda s: bool(s.get("available")))
    ),
    "legacy-auth": Source("legacy sign-ins", _legacy, _collected("legacy_signins", "legacy_signin")),
    "risk-detections": Source(
        "risk detections",
        _risk_detections,
        _status("risk_detections", "risk_detection_status", lambda s: s.get("state") == "read"),
    ),
    "email-threats": Source("link clicks", _clicks, _status("email_threats", "email_threats_status", _part("clicks"))),
    "quarantine": Source(
        "quarantined mail",
        _quarantined,
        _status("quarantine", "quarantine_status", lambda s: bool(s.get("available"))),
    ),
    "security-alerts": Source(
        "security alerts", _alerts, _status("security_alerts", "security_alert_status", _part("alerts"))
    ),
    "phishing-training": Source(
        "phishing tests",
        _phishing_tests,
        _status("phishing_training", "phishing_status", lambda s: s.get("state") == "read"),
    ),
    "inbox-rules": Source("inbox rules", _rules, _collected("inbox_rules", "inbox_rule")),
    "mailboxes": Source("forwarding", _forwarding, _collected("mailboxes", "mailbox")),
    "apps": Source("app consents", _consents, _collected("app_consents", "delegated_grant")),
    "mfa": Source("MFA methods", _methods, _collected("mfa_registration", "mfa_registration")),
    "admins": Source("admin roles", _roles, _collected("admin_roles", "role_assignment")),
    AUDIT_LOG: Source(
        "audit log records", _audit_log, lambda ask: True, lambda ask: addon.shown(ask.conn, ask.tenant_id)
    ),
}


@dataclass
class Found:
    """What happened, oldest first, and what was looked at to say so."""

    events: list[Happening] = field(default_factory=list)
    counted: Counter = field(default_factory=Counter)  # events too ordinary to list, by what they are
    read: list[str] = field(default_factory=list)  # what was looked at, in words
    unread: list[str] = field(default_factory=list)  # what the reader may see but hasn't been read for this client
    left_out: bool = False  # something wasn't looked at because of who is reading


def find(ask: Ask, opens: Callable[[str], bool] | None) -> Found:
    """Everything the reader can open that matches. ``opens`` says which reports that is; None: nobody is reading."""
    found = Found(counted=ask.counted)
    for report, source in SOURCES.items():
        if not source.there(ask):
            continue
        if opens is not None and not opens(report):
            found.left_out = True
            continue
        before = ask.counted.copy()
        try:
            got = [h for h in source.read(ask) if ask.covers(h)]
            was_read = source.was_read(ask)
        except Exception:  # one source's odd data doesn't empty the list, which says that it couldn't be read
            log.exception("Reading %s for tenant %s failed", source.words, ask.tenant_id)
            ask.counted.clear()
            ask.counted.update(before)
            got, was_read = [], False
        found.events += got
        (found.read if was_read or got else found.unread).append(source.words)
    found.events.sort(key=lambda h: h.at)
    return found


def person(
    snap: TenantSnapshot, opens: Callable[[str], bool] | None, who: Who, start: datetime, end: datetime
) -> Found:
    """What happened to one account from ``start`` to ``end``."""
    return find(Ask(snap, start, end, who), opens)


def around(
    snap: TenantSnapshot, opens: Callable[[str], bool] | None, who: Who, at: datetime, days: int = AROUND_DAYS
) -> Found:
    """What happened to one account in the days either side of a moment."""
    return person(snap, opens, who, at - timedelta(days=days), at + timedelta(days=days))


def day(snap: TenantSnapshot, opens: Callable[[str], bool] | None, on: date) -> Found:
    """What happened to everyone on one day (UTC)."""
    start = datetime.combine(on, time(), UTC)
    return find(Ask(snap, start, start + timedelta(days=1, seconds=-1)), opens)


def name_networks(conn, tenant_id: int, found: Iterable[Happening]) -> None:
    """Say whose network the address of each of these was on, where a sign-in here shows it. For a reader who can open
    Sign-in analysis."""
    found = [h for h in found if h.ip and h.exact == TIME]
    numbers = events.networks_at(conn, tenant_id, [(h.at, h.ip) for h in found])
    for h in found:
        if network := networks.owner(numbers.get(h.ip)):
            h.detail = " · ".join(filter(None, (h.detail, f"network: {network.words}")))


# -- When a policy or setting was off --------------------------------------------------------------------------------

DEFAULTS = "Security defaults"


@dataclass
class Gap:
    """A stretch when a Conditional Access policy or security defaults were off."""

    name: str
    off: Happening  # turned off, set to report-only or deleted
    on: Happening | None = None  # turned back on; None when it hasn't been, as far as was read


@dataclass
class _Switch:
    key: str  # the policy's ID, or DEFAULTS
    name: str
    on: bool
    event: Happening
    sure: bool = True  # False for one that was deleted when the log doesn't say whether it was on
    state: str | None = None  # the policy's new state in the log, None when it was deleted


def gaps(snap: TenantSnapshot, opens: Callable[[str], bool] | None, start: datetime, end: datetime) -> list[Gap]:
    """The Conditional Access policies that were off at some point from ``start`` to ``end`` after having been on, and
    security defaults, oldest first. The audit log says when, and who did it; what it has no record of is known from
    the nightly reads, to between two of them. Each only for a reader who can open its report."""
    ask = Ask(snap, start - CHANGES_BACK, end)
    logged = list(_logged_switches(ask)) if opens is None or opens("admin-activity") else []
    switches = []
    for s in _nightly_switches(ask) if opens is None or opens("conditional-access") else ():
        said = [
            e for e in logged if (e.key, e.on) == (s.key, s.on) and s.event.earliest <= e.event.at <= s.event.latest
        ]
        for e in said:
            e.sure = True  # it was on the night before
        if not said:
            switches.append(s)
    switches += [e for e in logged if e.sure]
    switches.sort(key=lambda s: s.event.at)
    out: list[Gap] = []
    off_now: dict[str, Gap] = {}
    for s in switches:
        if s.on and s.key in off_now:
            off_now.pop(s.key).on = s.event
        elif not s.on and s.key not in off_now:
            out.append(gap := Gap(s.name, s.event))
            off_now[s.key] = gap
    return [g for g in out if g.off.earliest <= end and (g.on is None or g.on.latest >= start)]


def _switched(name: str, what: str, by: str = "") -> str:
    return f"{name} {what}" + (f" by {by}" if by else "")


def _off(state) -> str:
    return "set to report-only" if state == "enabledForReportingButNotEnforced" else "turned off"


def _logged_switches(ask: Ask) -> Iterator[_Switch]:
    def keep(category, activity) -> bool:
        return adminactivity.kind_of({"category": category, "activityDisplayName": activity}) in ("ca", "auth_policy")

    for raw in events.audits_between(ask.conn, ask.tenant_id, ask.start, ask.end, keep=keep):
        e = adminactivity.normalise(raw)
        at = parse_ts(e.get("time"))
        if at is None or e.get("result") != "success":
            continue
        changed = adminactivity.switched(raw)
        if changed is None:
            continue
        key, name, state, on, sure = changed
        what = "turned back on" if on else "deleted" if state is None else _off(state)
        key, name = key or DEFAULTS, name or ("A policy" if key else DEFAULTS)
        text = _switched(name, what, as_text(e.get("actor")))
        level = "ok" if on else "medium"
        event = Happening(
            at, "admin-activity", text, "", "Conditional Access", level, ip=as_text(e.get("ip")), record=e
        )
        yield _Switch(key, name, on, event, sure, state)


@dataclass
class Logged:
    """A time the audit log says a policy, or security defaults, was turned on or off."""

    at: datetime
    state: str | None  # its new state, None when it was deleted
    by: str
    name: str = ""


def switches(snap: TenantSnapshot, start: datetime, end: datetime) -> dict[str, list[Logged]]:
    """Those times by the policy's ID (``DEFAULTS`` for security defaults), oldest first. From the audit log, so only
    for a reader who can open Admin activity."""
    out: dict[str, list[Logged]] = {}
    for s in _logged_switches(Ask(snap, start, end)):
        out.setdefault(s.key, []).append(
            Logged(s.event.at, s.state, as_text((s.event.record or {}).get("actor")), s.name)
        )
    for found in out.values():
        found.sort(key=lambda e: e.at)
    return out


def _nightly_switches(ask: Ask) -> Iterator[_Switch]:
    rows = ask.conn.execute(
        "SELECT id, finished_at FROM runs WHERE tenant_id = ? AND collector = 'conditional_access'"
        f" AND status = 'succeeded' AND finished_at BETWEEN ? AND ? AND {READABLE} ORDER BY finished_at, id",
        (ask.tenant_id, ask.start.strftime(ISO), min(ask.end.strftime(ISO), ask.snap.as_of or "9")),
    ).fetchall()
    before: dict[str, tuple[str, str]] | None = None
    since = None
    for run in rows:
        now = {
            p["_id"]: (as_text(p.get("displayName")) or "A policy", as_text(p.get("state")))
            for p in objects_of(ask.conn, run["id"], "ca_policy")
        }
        for d in objects_of(ask.conn, run["id"], "security_defaults"):
            now[DEFAULTS] = (DEFAULTS, "enabled" if d.get("isEnabled") else "disabled")
        at = parse_ts(run["finished_at"])
        for key, (name, state) in (before or {}).items():
            was = state == "enabled"
            if key not in now and (key == DEFAULTS or not was):
                continue
            new_name, new = now.get(key, (name, None))
            if was == (new == "enabled"):
                continue
            what = "turned back on" if not was else "deleted" if new is None else _off(new)
            text = _switched(new_name, what)
            level = "medium" if was else "ok"
            event = Happening(at, "conditional-access", text, "", "Conditional Access", level, BETWEEN, since)
            yield _Switch(key, new_name, not was, event)
        before, since = now, at


# -- Has anyone been there before? -----------------------------------------------------------------------------------


@dataclass
class Before:
    """Whether someone had signed in from a country before the period, and who else here had."""

    last: date | None  # the last day they did before it
    others: int  # how many others had, before this person's first time in the period

    @property
    def first_for_anyone(self) -> bool:
        return self.last is None and not self.others


@dataclass
class BeenBefore:
    """Who has signed in from which countries, from the daily summaries."""

    since: date | None  # the first day of the record; None when there isn't one
    missing: bool  # part of the time from then on was never read
    found: dict[tuple[str, str], Before] = field(default_factory=dict)  # by account (ID or name) and country

    def of(self, row: dict) -> Before | None:
        """For a stored ``sign_in_location``."""
        for who in (row.get("userId"), row.get("user")):
            if isinstance(who, str) and (b := self.found.get((who.lower(), row.get("country")))):
                return b
        return None


def been_before(conn, tenant_id: int, countries: Iterable[str], start: datetime, end: datetime) -> BeenBefore:
    """For everyone who signed in from one of ``countries`` from ``start`` to ``end``: whether they, or anyone else
    here, had been there before. Quick for a large client: the database does the counting."""
    log_read = events.coverage(conn, tenant_id, "signins")
    kept = log_read.detailed_from
    if kept is None:
        return BeenBefore(None, False)
    known_from = datetime.fromtimestamp(kept, UTC).date()
    since = min(filter(None, (known_from, events.daily_from(conn, tenant_id))))
    began = int(datetime.combine(since, time(), UTC).timestamp())
    lost = any(hi > began and lo < start.timestamp() for lo, hi in log_read.gaps + log_read.lost)
    out = BeenBefore(since, lost)
    by_country: dict[str, list[events.Visit]] = {}
    for v in events.visits(conn, tenant_id, countries, start, end):
        by_country.setdefault(v.country, []).append(v)
    for country, visits in by_country.items():
        for v in visits:
            if v.first is None:
                continue
            others = sum(o is not v and (o.before is not None or (o.first or v.first) < v.first) for o in visits)
            for who in filter(None, (v.user_id, v.user)):
                out.found[who.lower(), country] = Before(v.before, others)
    return out
