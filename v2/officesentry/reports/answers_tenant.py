"""What the tenant and licence reports say under their titles (``answers``): one function for each, added to
``ANSWERS`` when this is loaded. The words they share with the device reports are in ``answers_devices``.

Licences and subscriptions says why the bill moved, which is arithmetic: how many of each licence are paid for now and
were then, at the price each has now, so a price that was corrected never looks like growth.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta

from .. import data_protection as dp
from .. import domain_names as names
from ..devices import parse_day
from ..snapshot import TenantSnapshot
from ..text import verb
from . import (
    cloud_pcs,
    copilot,
    data_protection,
    domain_registration,
    licence_features,
    microsoft_deadlines,
    month_changes,
    phone_calls,
    phone_numbers,
    security_alerts,
    service_health,
    subscriptions,
)
from .answers import ANSWERS, CHECKS, Asked, _follow, _joined, _n, _s, _sentence, day
from .answers_devices import NAMED, as_of, cell, follow, gone, none_of, of_all, on_day, places, quoted, since, things
from .data_reports import Answer, Part, Rows, Section, people_index
from .identity_reports import Money, _label
from .matters import GLOBAL_ADMIN, HAS_LEFT
from .views import CHANGED

BILL_DAYS = 90  # licences are bought by the month or the year, so a month says little about the bill


def _today(asked: Asked):
    return asked.report.generated_at.date()


def _dated(words: str, today: date) -> str:
    """A date in the words of a table, "15 Aug 2026", as sentences say it."""
    return re.sub(
        r"\b\d{1,2} [A-Z][a-z]{2} \d{4}\b", lambda m: on_day(datetime.strptime(m[0], "%d %b %Y").date(), today), words
    )


def _short(name: str) -> str:
    """A licence as people call it: "Business Premium", "Windows 365"."""
    return (
        "Windows 365"
        if name.startswith("Windows 365 ")
        else name.removeprefix("Microsoft 365 ").removeprefix("Microsoft ")
    )


# -- Licences and subscriptions -------------------------------------------------------------------------------------


def bought(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts = asked.report.facts
    if not facts or not facts["known"]:
        return None
    return Answer(_renews(asked, facts), _bill_since(asked, snap))


def _renews(asked: Asked, facts: dict) -> tuple[Part, ...]:
    """What has expired, else what comes up next. The status comes first: a licence in its grace period has expired,
    and its date is when people lose it, not when it renews."""
    subs = [s for s in facts["subs"] if s["id"] not in asked.decided and not s["free"]]
    today, table = _today(asked), subscriptions.RENEWALS
    rows = lambda s: Rows(table, {"Subscription ID": s["row"]})  # noqa: E731
    grace = [s for s in subs if s["status"] == "Grace period" and s["days"] is not None and s["days"] >= 0]
    if grace:
        s = min(grace, key=lambda s: s["when"])
        lose = "people lose it" if s["used"] else "it goes"
        return _sentence(_s(_short(s["name"]), rows(s)), _s(f" has expired, and {lose} on {on_day(s['when'], today)}"))
    if stopped := [s for s in subs if s["status"] in ("Suspended", "Locked out") and s["used"] > s["working"]]:
        return _sentence(
            _s(_short(stopped[0]["name"]), rows(stopped[0])), _s(" is suspended, so people who have it can't use it")
        )
    trials = [
        s for s in subs if s["status"] == "Trial" and s["used"] and s["days"] is not None and 0 <= s["days"] <= 30
    ]
    if trials:
        s = min(trials, key=lambda s: s["when"])
        ends = f" is a trial that people are using, and it ends on {on_day(s['when'], today)}"
        return _sentence(_s(_short(s["name"]), rows(s)), _s(ends))
    ahead = [s for s in subs if s["status"] == "Active" and s["days"] is not None and s["days"] >= 0]
    if not ahead:
        return ()
    first = min(s["when"] for s in ahead)
    next_ = [s for s in ahead if s["when"] == first]
    if len(next_) > 1:
        listed = Rows(table, {"Subscription ID": [s["row"] for s in next_]})
        said = [_s(_n(len(next_), "subscription"), listed), _s(" are next up for renewal")]
    else:
        said = [_s(_short(next_[0]["name"]), rows(next_[0])), _s(" is next up for renewal")]
    cost = sum(s["cost"] or 0 for s in next_)
    known = cost and all(s["cost"] is not None for s in next_)
    price = f", at {Money(cost, facts['currency'])} a month" if known else ""
    return _sentence(said, _s(f", on {on_day(first, today)}{price}"))


def _bill_since(asked: Asked, snap: TenantSnapshot) -> tuple[Part, ...]:
    """ "£27.10 a month more than 90 days ago: one more Business Premium and one more Domestic Calling Plan.\""""
    report, table, days = asked.report, asked.section(subscriptions.SUBSCRIPTIONS), BILL_DAYS
    start = report.generated_at - timedelta(days=days)
    old, _why = month_changes.then(snap.conn, snap.tenant, report, start, snap)
    if old is None:
        old, start, days = asked.old, None, month_changes.DEFAULT_DAYS
    if old is None or table is None or not old.facts.get("known"):
        return ()
    asked = replace(asked, old=old, since=start.date() if start else asked.since)
    now, then = report.facts["bill"], old.facts["bill"]
    moved = {}
    for sku in dict.fromkeys([*now, *then]):
        here, was = now.get(sku), then.get(sku)
        # A licence that went from free to paid, or the other way, wasn't bought or dropped: say nothing of it.
        if (here is None and sku in table.keys) or (was is None and sku in _free_then(old)):
            return ()
        if step := (here["paid"] if here else 0) - (was["paid"] if was else 0):
            moved[sku] = (step, here or was)
    follow(asked, {table.title: {sku: [_direction(step)] for sku, (step, _) in moved.items()}})
    if not moved:
        return ()
    lost = [x["name"] for sku, (_, x) in moved.items() if sku not in table.keys]
    listed = {sku: m for sku, m in moved.items() if sku in table.keys}
    # What moved the bill most comes first, and what moved it the same way as the total before what didn't.
    worth = {sku: step * (x["price"] or 0) for sku, (step, x) in moved.items()}
    less = sum(worth.values()) < 0
    order = sorted(listed, key=lambda k: ((listed[k][0] < 0) != less, -abs(worth[k])))
    said = []
    most = 3 if len(moved) <= 3 else 2
    for sku in order[:most]:
        step, licence = listed[sku]
        named = Rows(table.title, {"Licence": licence["name"]}, moved=(_direction(step),))
        said.append([_s(f"{_n(abs(step))} {'more' if step > 0 else 'fewer'} {_short(licence['name'])}", named)])
    if rest := order[most:]:
        others = Rows(table.title, {"Licence": [listed[k][1]["name"] for k in rest]}, moved=(MORE, FEWER))
        said.append([_s(_n(len(rest), "other change"), others)])
    if lost:
        said.append([_s(f"no more {gone({_short(n) for n in lost})}")])
    if any(x["price"] is None for _, x in moved.values()):
        return _sentence(
            _joined(said), _s(f" than {days} days ago")
        )  # part of it has no price, so no total can be true
    total = round(sum(step * x["price"] for step, x in moved.values()), 2)
    if not total:
        return _sentence(_s(f"the monthly cost is the same as {days} days ago, with "), _joined(said))
    changed = Rows(table.title, moved=(MORE, FEWER), by="licence")
    amount = f"{Money(abs(total), report.facts['currency'])} a month {'more' if total > 0 else 'less'}"
    # Its rows add up to it, unless a licence that has gone altogether is part of it.
    return _sentence(_s(amount, *(() if lost else (changed,))), _s(f" than {days} days ago: "), _joined(said))


MORE, FEWER = "More bought", "Fewer bought"


def _direction(step: int) -> str:
    return MORE if step > 0 else FEWER


def _free_then(old) -> set:
    table = next((s for s in old.sections if s.title == subscriptions.SUBSCRIPTIONS), None)
    return set(table.keys) - set(old.facts["bill"]) if table else set()


# -- Licence waste --------------------------------------------------------------------------------------------------

WASTE, REVIEW = "Waste by subscription", "Accounts to review"
MOST = 60  # percent of the waste one licence has to be behind
LEFT_BEHIND = "Disabled since"


def waste(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, accounts = asked.section(WASTE), asked.section(REVIEW)
    if table is None or accounts is None or not table.rows:
        return None
    then = _left_behind(asked, snap, accounts)
    at = table.columns.index("Waste / month")
    lost = [(float(r[at]), i) for i, r in enumerate(table.rows) if isinstance(r[at], Money) and r[at]]
    wasted = [i for i, flag in enumerate(table.flags) if flag]
    if len(wasted) > 1 and len(lost) == len(wasted):  # with one unpriced, a share of the money isn't a share of it all
        most, i = max(lost)
        share = int(most * 100 // sum(money for money, _ in lost))
        if share >= MOST:
            name = cell(table, table.rows[i], "Licence")
            said = _sentence(
                _s(_short(name), Rows(WASTE, {"Licence": name})), _s(f" makes up {share}% of the wasted money")
            )
            return Answer(said, then)
    if wasted or accounts.rows or not asked.whole or len(asked.report.notes):
        return Answer((), then)
    n = len(table.rows)
    said = _s(of_all(n, "paid licence", "kinds of paid licence"), Rows(WASTE))
    return Answer(
        _sentence(said, _s(f" {verb(n, 'is', 'are')} fully used: none spare, none on an account nobody uses")), then
    )


def _left_behind(asked: Asked, snap: TenantSnapshot, accounts: Section) -> tuple[Part, ...]:
    """The accounts that have been disabled since, and still hold a licence they held then."""
    if not asked.old or not accounts.rows:
        return ()
    then = {u["_id"]: u for u in as_of(snap, asked).objects("users", "user") or []}
    users = snap.objects("users", "user") or []
    ids = {_label(u): u["_id"] for u in users}
    if len(ids) != len(users):  # two accounts shown the same way can't be told apart in the table
        return ()
    accounts.keys = [ids[cell(accounts, r, "Account")] for r in accounts.rows]
    left = {
        key: [LEFT_BEHIND]
        for key, r in zip(accounts.keys, accounts.rows, strict=True)
        if cell(accounts, r, "Status") == "Disabled"
        and then.get(key, {}).get("accountEnabled")
        and then[key].get("skuIds")
    }
    old = asked.then(REVIEW)
    before = {_label(u): i for i, u in then.items()}
    if old is not None and all(cell(old, r, "Account") in before for r in old.rows):
        old.keys = [before[cell(old, r, "Account")] for r in old.rows]
        _follow(asked, set(then), {REVIEW: left})
    if not left or not accounts.moved:
        return ()
    n = len(left)
    rows = Rows(REVIEW, moved=(LEFT_BEHIND,))
    return _sentence(
        _s(f"since {day(asked.since)}, "),
        _s(_n(n, "account"), rows),
        _s(f" {verb(n, 'has', 'have')} been disabled and still {verb(n, 'holds', 'hold')} a licence"),
    )


# -- Licence right-sizing -------------------------------------------------------------------------------------------

MOVES, REMOVE = "Could move to a cheaper licence", "Remove the licence"


def rightsizing(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(MOVES)
    if table is None:
        return None
    has, to, saving = (table.columns.index(c) for c in ("Has", "Could move to", "Saving / month"))
    groups: dict[tuple[str, str], list] = {}
    for r in table.rows:
        if isinstance(r[saving], Money) and r[saving]:
            groups.setdefault((str(r[has]), str(r[to])), []).append(r[saving])
    if not groups or len(table.rows) == 1:
        return None
    (current, target), found = max(groups.items(), key=lambda g: sum(g[1]))
    rows = Rows(MOVES, {"Has": current, "Could move to": target})
    if sum(str(r[has]) == current and str(r[to]) == target for r in table.rows) != len(found):
        return None  # some of them have no price
    total = Money(sum(found), found[0].currency)
    people = _s(_n(len(found), "person", "people"), rows)
    if target == REMOVE:
        dont = verb(len(found), "doesn't", "don't")
        doing = [_s(f"taking {_short(current)} away from "), people, _s(f" who {dont} use it")]
    else:
        doing = [_s("moving "), people, _s(f" from {_short(current)} to {_short(target)}")]
    return Answer(_sentence(doing, _s(f" would be the biggest saving, at {total} a month")))


# -- Licence features -----------------------------------------------------------------------------------------------


def features(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(licence_features.BLOCKED)
    if table is None:
        return None
    count: dict[str, dict[str, int]] = {}
    for r in table.rows:
        needs = count.setdefault(cell(table, r, "Needs"), {"Report": 0, "Check": 0})
        needs[cell(table, r, "Kind")] += 1
    if not count:
        return None
    name, kinds = max(count.items(), key=lambda c: (c[1]["Report"], c[1]["Check"]))
    said = [
        [_s(_n(kinds[kind], kind.lower()), Rows(table.title, {"Needs": name, "Kind": kind}))]
        for kind in ("Report", "Check")
        if kinds[kind]
    ]
    n = sum(kinds.values())
    return Answer(_sentence(_s(f"{name} is the biggest gap: "), _joined(said), _s(f" {verb(n, 'needs', 'need')} it")))


# -- Microsoft 365 usage --------------------------------------------------------------------------------------------

SERVICES, LAST = "Usage by service", "Last active in each service"
STOPPED = "Stopped"


def using(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    services, last, facts = asked.section(SERVICES), asked.section(LAST), asked.report.facts
    if services is None or last is None or not facts:
        return None
    then: tuple[Part, ...] = ()
    if asked.old and not facts["hidden"] and not asked.old.facts.get("hidden", True):
        before = asked.old.facts["active"]
        quit_ = [k for k, active in facts["active"].items() if not active and before.get(k)]
        follow(asked, {LAST: {k: [STOPPED] for k in quit_}})
        if quit_:
            n = len(quit_)
            rows = Rows(LAST, moved=(STOPPED,))
            then = _sentence(
                _s(_n(n, "person", "people"), rows),
                _s(f" {verb(n, 'has', 'have')} stopped using anything{since(asked)}"),
            )
    nobody = [
        i
        for i, r in enumerate(services.rows)
        if cell(services, r, "Active") == "0" and int(cell(services, r, "Licensed"))
    ]
    if nobody and len(nobody) < len(services.rows) and asked.whole:
        what = things(services, nobody, "Service", ("service", "services"), Rows(SERVICES, {"Active": "0"}))
        it = verb(len(nobody), "it", "them")
        return Answer(
            _sentence(_s("nobody has used "), what, _s(f" in the last 30 days, though people have a licence for {it}")),
            then,
        )
    return Answer((), then)


# -- Microsoft 365 Copilot ------------------------------------------------------------------------------------------


def copilots(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    unused, people = asked.section(copilot.UNUSED), asked.section("People with Copilot")
    if unused is None or people is None or not people.rows or not asked.report.facts.get("known"):
        return None
    if n := sum(cell(unused, r, "Why") == "Never used" for r in unused.rows):
        rows = _s(_n(n, "person", "people"), Rows(copilot.UNUSED, {"Why": "Never used"}))
        return Answer(_sentence(rows, _s(f" with a Copilot licence {verb(n, 'has', 'have')} never used it")))
    if unused.rows:
        return None
    n = len(people.rows)
    if any(cell(people, r, "Last used Copilot").startswith(("N", "n")) for r in people.rows) or not asked.whole:
        return None
    rows = _s(of_all(n, "person", "people"), Rows("People with Copilot"))
    return Answer(_sentence(rows, _s(f" with a Copilot licence {verb(n, 'has', 'have')} used it in the last 30 days")))


# -- Windows 365 Cloud PCs ------------------------------------------------------------------------------------------


def cloud(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts, unused, every = asked.report.facts, asked.section(cloud_pcs.UNUSED), asked.section(cloud_pcs.EVERY)
    if not facts or unused is None or every is None or not every.rows:
        return None
    if facts["idle"]:
        idle = [pc for pc in facts["idle"] if pc["id"] not in asked.decided and pc["cost"]]
        if not idle or not asked.matters:  # a Cloud PC is called after its person
            return None
        pc = max(idle, key=lambda pc: pc["cost"])
        if sum(cell(unused, r, "Cloud PC") == pc["name"] for r in unused.rows) != 1:
            return None
        cost = next(
            str(r[unused.columns.index("Cost / month")])
            for r in unused.rows
            if cell(unused, r, "Cloud PC") == pc["name"]
        )
        why = (
            _dated(pc["why"], _today(asked))
            .replace("Not used since", "hasn't been used since")
            .replace("Its user's", "its user's")
        )
        return Answer(
            _sentence(
                _s(pc["name"], Rows(cloud_pcs.UNUSED, {"Cloud PC": pc["name"]})),
                _s(f" costs {cost} a month, and {why}"),
            )
        )
    if not asked.whole or not facts["known"] or facts["never"]:
        return None
    if any(every.flags):
        return None  # one that failed or is being removed isn't in use
    n = len(every.rows)
    return Answer(
        _sentence(
            _s(of_all(n, "Cloud PC"), Rows(cloud_pcs.EVERY)),
            _s(f" {verb(n, 'has', 'have')} been used in the last 30 days"),
        )
    )


# -- Teams phone numbers and calls ----------------------------------------------------------------------------------


def numbers(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    unused, every = asked.section(phone_numbers.UNUSED), asked.section(phone_numbers.EVERY)
    spare, facts = asked.section(phone_numbers.NO_NUMBER), asked.report.facts
    if unused is None or every is None or not facts:
        return None
    if spare is not None and spare.rows:
        if not asked.matters or len(spare.rows) > NAMED or not all(cell(spare, r, "Name") for r in spare.rows):
            return None  # the figure says how many; a sentence would only repeat it
        what = things(spare, range(len(spare.rows)), "Name", ("person", "people"), Rows(spare.title))
        one = len(spare.rows) == 1
        return Answer(
            _sentence(what, _s(f" {'has' if one else 'each have'} a Calling Plan and no number to use it with"))
        )
    if not every.rows or unused.rows or facts["cut"] or not facts["users"] or spare is None or not asked.whole:
        return None
    if any(every.flags) or any(cell(every, r, "Used for") == phone_numbers.phones.UNKNOWN for r in every.rows):
        return None
    n = len(every.rows)
    return Answer(
        _sentence(
            _s(of_all(n, "phone number"), Rows(every.title)),
            _s(f" {verb(n, 'is', 'are')} given to somebody or something in use"),
        )
    )


def calls(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    rung = asked.section(phone_calls.RUNG)
    if rung is None or not rung.rows or not asked.matters:  # its table is private, so a copy that's sent has none of it
        return None
    top = max(rung.rows, key=lambda r: int(cell(rung, r, "Calls")))
    number, times = cell(rung, top, "Number"), int(cell(rung, top, "Calls"))
    if sum(cell(rung, r, "Number") == number for r in rung.rows) > 1:
        return None
    start = re.search(r"since (.+?),", rung.intro)
    when = f" since {_dated(start[1], _today(asked))}" if start else ""
    said = f" isn't given to anyone, but still gets calls: {times:,}{when}"
    return Answer(_sentence(_s(number, Rows(rung.title, {"Number": number})), _s(said)))


# -- Tenant settings ------------------------------------------------------------------------------------------------

SETTINGS, CONSENT, GUESTS = "Settings", "Admin consent requests", "Guest access to the directory"


def settings(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, consent = asked.section(SETTINGS), asked.section(CONSENT)
    if table is None or consent is None:
        return None
    then = _settings_since(asked, [table, consent])
    guests = next((i for i, r in enumerate(table.rows) if cell(table, r, "Setting") == GUESTS), None)
    if guests is not None and table.flags[guests] == "medium" and not asked.decided:  # its check has one finding
        said = _sentence(
            _s("guests", Rows(SETTINGS, {"Setting": GUESTS})),
            _s(" can look up every person and group here, as staff can"),
        )
        return Answer(said, then)
    unknown = any(cell(table, r, "Value") == "Not reported" for r in table.rows)
    if any(table.flags) or any(consent.flags) or unknown or not asked.whole:
        return Answer((), then)
    n = len(table.rows)
    return Answer(
        _sentence(
            _s(of_all(n, "setting"), Rows(SETTINGS)), _s(" for what people and guests can do are as recommended")
        ),
        then,
    )


def _settings_since(asked: Asked, tables: Sequence[Section]) -> tuple[Part, ...]:
    if not asked.old:
        return ()
    for section in [*tables, *(s for t in tables if (s := asked.then(t.title)))]:
        section.keys = [cell(section, r, "Setting") for r in section.rows]
    follow(asked)
    # Turned on or off, or a choice made: not one Microsoft has only now begun to report.
    turned = [
        (section, i)
        for section in tables
        if section.moved
        for i in places(section, CHANGED)
        if "Not reported" not in (str(section.was[i].get(1, "")), cell(section, section.rows[i], "Value"))
    ]
    if not turned:
        return ()
    if len(turned) > 1:
        rows = [
            Rows(s.title, {"Setting": [cell(s, s.rows[i], "Setting") for t, i in turned if t is s]})
            for s in tables
            if any(t is s for t, _ in turned)
        ]
        return _sentence(_s(_n(len(turned), "setting"), *rows), _s(f" have changed{since(asked)}"))
    section, i = turned[0]
    setting = cell(section, section.rows[i], "Setting")
    was, now = str(section.was[i].get(1, "")), cell(section, section.rows[i], "Value")
    link = _s(quoted(setting), Rows(section.title, {"Setting": setting}))
    return _sentence(link, _s(f" has gone from {was or 'blank'} to {now}{since(asked)}"))


# -- Service health -------------------------------------------------------------------------------------------------


def health(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    issues, status = asked.section(service_health.OPEN), asked.section(service_health.STATUS)
    action = asked.section(service_health.ACTION)
    if issues is None or status is None or action is None:
        return None
    outages = [r for r in issues.rows if cell(issues, r, "Kind") == "Incident"]
    if outages:
        r = outages[0]  # the newest
        title, service, id_ = (cell(issues, r, c) for c in ("Title", "Service", "ID"))
        said = f" has a problem Microsoft is working on: {title[:1].lower() + title[1:]}"
        return Answer(_sentence(_s(service, Rows(issues.title, {"ID": id_})), _s(said.rstrip("."))))
    parts = asked.report.parts
    if (
        issues.rows
        or any(status.flags)
        or not status.rows
        or any(v != "read" for v in parts.values())
        or not asked.whole
    ):
        return None
    n = len(status.rows)
    return Answer(
        _sentence(_s(of_all(n, "service"), Rows(status.title)), _s(f" {verb(n, 'is', 'are')} working normally"))
    )


# -- Security alerts ------------------------------------------------------------------------------------------------


def alerts(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, resolved = asked.section(security_alerts.ALERTS), asked.section(security_alerts.RESOLVED)
    if table is None or resolved is None or asked.report.parts.get("alerts") != "read":
        return None
    facts = asked.report.facts
    if table.rows:
        return Answer(_about_whom(asked, snap, table, facts) or _waiting(asked, table, facts))
    incidents = asked.section(security_alerts.INCIDENTS)
    if not asked.whole or asked.report.notes or asked.report.parts.get("incidents") != "read" or incidents.rows:
        return None
    n = len(resolved.rows)
    if not n:  # nothing has ever come in: what reports here may not be set up
        return None
    were = f" {verb(n, 'was', 'were')} resolved in the last 30 days"
    return Answer(_sentence(_s("no alerts are open. "), _s(_n(n).capitalize(), Rows(resolved.title)), _s(were)))


def _about_whom(asked: Asked, snap: TenantSnapshot, table: Section, facts: dict) -> tuple[Part, ...]:
    """ "One of the 4 open alerts is about Alfie Nankivell, a Global Administrator."""
    if not asked.matters:
        return ()
    index, marks = people_index(snap), asked.matters.marks
    about = [
        [i for u in facts[k]["users"] if (i := index.get(u.lower()))] if k not in asked.decided else []
        for k in table.keys
    ]
    who = [tuple(dict.fromkeys(marks[i] for i in ids if i in marks)) for ids in about]
    n, total = sum(map(bool, who)), len(table.rows)
    if not n or (total > 1 and 2 * n > total):
        return ()
    table.who = who
    value = GLOBAL_ADMIN if any(GLOBAL_ADMIN in w for w in who) else HAS_LEFT
    at = [i for i, w in enumerate(who) if value in w]
    people = {p for i in at for p in about[i] if marks.get(p) == value}
    name = asked.matters.names.get(next(iter(people)), "") if len(people) == 1 else ""
    words = {
        GLOBAL_ADMIN: (", a Global Administrator", "a Global Administrator", "Global Administrators"),
        HAS_LEFT: (", who has left", "somebody who has left", "people who have left"),
    }[value]
    whom = name + words[0] if name else words[1] if len(people) == 1 else words[2]
    rows = Rows(table.title, who=(value,))
    lead = (
        [_s("the one open alert", Rows(table.title))]
        if total == 1
        else [_s(_n(len(at)), rows), _s(" of the "), _s(f"{total:,} open alerts", Rows(table.title))]
    )
    return _sentence(lead, _s(f" {verb(len(at), 'is', 'are')} about {whom}"))


def _waiting(asked: Asked, table: Section, facts: dict) -> tuple[Part, ...]:
    """How long the oldest nobody has picked up has waited, which no figure says."""
    left = [k for k in table.keys if facts[k]["waiting"] and facts[k]["created"] and k not in asked.decided]
    if not left:
        if any(f["waiting"] for f in facts.values()):
            return ()
        n = len(table.rows)
        return _sentence(_s("somebody is dealing with "), _s(of_all(n, "open alert"), Rows(table.title)))
    oldest = min(left, key=lambda k: facts[k]["created"])
    opened = cell(table, table.rows[table.keys.index(oldest)], "Created (UTC)")
    rows = Rows(table.title, {"Created (UTC)": opened})
    if sum(cell(table, r, "Created (UTC)") == opened for r in table.rows) > 1:
        return ()
    came = on_day(facts[oldest]["created"], _today(asked))
    if len(table.rows) == 1:
        return _sentence(_s("nobody has picked up "), _s("the one open alert", rows), _s(f", which came in on {came}"))
    return _sentence(_s("one alert", rows), _s(f" has been open since {came}, and nobody has picked it up"))


# -- Data protection ------------------------------------------------------------------------------------------------

STARTED, ENDED = "Turned on", "Turned off"


def protecting(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Only what the page's own answers leave out: the rule that looks as if it protects and doesn't."""
    table = asked.section(data_protection.POLICIES)
    if table is None or not table.rows:
        return None
    then: tuple[Part, ...] = ()
    state = lambda s: {k: cell(s, r, "State") for k, r in zip(s.keys, s.rows, strict=True)}  # noqa: E731
    now, on = state(table), dp.STATES[dp.ON]
    if asked.old and (old := asked.then(table.title)):
        before = state(old)
        both = [k for k in now if k in before]
        up = [k for k in both if now[k] == on != before[k]]
        down = [k for k in both if before[k] == on and now[k] in (dp.STATES[dp.OFF], dp.STATES[dp.TESTING])]
        follow(asked, {table.title: {k: [STARTED] for k in up} | {k: [ENDED] for k in down}})
        clauses = []
        for found, mark, words in ((down, ENDED, "off"), (up, STARTED, "on")):
            if found:
                rows = Rows(table.title, moved=(mark,))
                what = things(
                    table,
                    places(table, mark),
                    "Policy",
                    ("policy", "policies"),
                    rows,
                    quote=True,
                    named=bool(asked.matters),
                )
                clauses.append([*what, _s(f" {verb(len(found), 'has', 'have')} been turned {words}")])
        then = _sentence(_s(f"since {day(asked.since)}, "), _joined(clauses)) if clauses else ()
    testing = [i for i, k in enumerate(table.keys) if now[k] == dp.STATES[dp.TESTING] and k not in asked.decided]
    if not testing or (
        len(testing) > NAMED and any(now[k] == dp.STATES[dp.TESTING] for k in asked.decided if k in now)
    ):
        return Answer((), then)
    what = things(
        table,
        testing,
        "Policy",
        ("policy", "policies"),
        Rows(table.title, {"State": dp.STATES[dp.TESTING]}),
        quote=True,
        named=bool(asked.matters),
    )
    does = verb(len(testing), "is only testing, so it stops nothing", "are only testing, so they stop nothing")
    return Answer(_sentence(what, _s(f" {does}")), then)


# -- Microsoft deadlines --------------------------------------------------------------------------------------------

KINDS = {
    "Person": ("person", "people"),
    "Account": ("account", "accounts"),
    "Computer": ("computer", "computers"),
    "App": ("app", "apps"),
    "Dynamic group": ("group", "groups"),
}


def deadlines(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, who = asked.section(microsoft_deadlines.TABLE), asked.section(microsoft_deadlines.WHO)
    if table is None or who is None:
        return None
    if not table.rows:
        ruled_out = asked.section(microsoft_deadlines.NOTHING)
        if not asked.whole or asked.section(microsoft_deadlines.NOT_CHECKED).rows or len(ruled_out.rows) < 2:
            return None
        rows = _s(none_of(len(ruled_out.rows), "change"), Rows(ruled_out.title))
        return Answer(_sentence(rows, _s(" Microsoft has planned affects this client")))
    hit = [r for r in table.rows if cell(table, r, "Here") == "Affected"]
    ahead = [r for r in hit if cell(table, r, "Days left") != "Passed"]
    if not (row := next(iter(ahead or hit), None)):
        return None
    title = cell(table, row, "What's ending")
    behind = [i for i, r in enumerate(who.rows) if cell(who, r, "What's ending") == title]
    if not behind:
        return None
    kinds = {cell(who, who.rows[i], "Kind") for i in behind}
    noun = KINDS.get(next(iter(kinds)), ("thing", "things")) if len(kinds) == 1 else ("thing", "things")
    whom = _s(f"{_n(len(behind), *noun)}", Rows(who.title, {"What's ending": title}))
    if len(behind) == 1 and asked.matters:
        shown = cell(who, who.rows[behind[0]], "Name")
        whom = _s(asked.matters.names.get(people_index(snap).get(shown.lower(), ""), shown), *whom.rows)
    link = _s(
        title[:1].lower() + title[1:] if title[1:2].islower() and not title.startswith(PROPER) else title,
        Rows(table.title, {"What's ending": title}),
    )
    if not ahead:
        return Answer(_sentence(link, _s(" has already ended, and still affects "), whom))
    return Answer(_sentence(_s("the next thing to end that's used here is "), link, _s(". It affects "), whom))


PROPER = ("Windows", "Conditional", "Exchange", "SharePoint", "Azure", "Entra", "Microsoft")


# -- Domain names ---------------------------------------------------------------------------------------------------

WRONG = {
    names.RAN_OUT: "has run out",
    names.EXTENDED: "may not have been paid for",
    names.HELD: "is on hold",
    names.NO_RECORD: "isn't in its registry any more",
}


def domains(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, facts, today = asked.section(domain_registration.TABLE), asked.report.facts, _today(asked)
    if table is None or not facts:
        return None
    row = lambda name: Rows(table.title, {"Domain": name})  # noqa: E731
    changed = {k: d for k, f in facts.items() if (d := parse_day(f["changed"])) and d >= asked.since}
    then: tuple[Part, ...] = ()
    if changed:
        name = max(changed, key=changed.get)
        # When it was noticed: names are looked up about once a week.
        others = " and others" if len(changed) > 1 else ""
        said = f"{others} {'have' if others else 'has'} new name servers, first seen on {day(changed[name])}"
        then = _sentence(_s("the domain " if len(changed) == 1 else "the domains "), _s(name, row(name)), _s(said))
    wrong = [k for k, f in facts.items() if f["state"] in WRONG]
    if wrong:
        k = min(wrong, key=lambda k: list(WRONG).index(facts[k]["state"]))
        return Answer(_sentence(_s("the domain "), _s(k, row(k)), _s(f" {WRONG[facts[k]['state']]}")), then)
    ending = [k for k, f in facts.items() if f["state"] == names.ENDS]
    if ending:
        k = min(ending, key=lambda k: facts[k]["due"])
        first = " is the first to run out," if len(ending) > 1 else " runs out"
        return Answer(
            _sentence(_s("the domain "), _s(k, row(k)), _s(f"{first} on {on_day(facts[k]['due'], today)}")), then
        )
    if not asked.whole or any(f["state"] != names.IN_DATE for f in facts.values()):
        return Answer((), then)
    n = len(facts)
    if n == 1:
        return Answer(
            _sentence(
                _s("the domain "),
                _s(next(iter(facts)), row(next(iter(facts)))),
                _s(" doesn't run out in the next 90 days"),
            ),
            then,
        )
    return Answer(_sentence(_s(none_of(n, "domain"), Rows(table.title)), _s(" runs out in the next 90 days")), then)


ANSWERS |= {
    "subscriptions": bought,
    "licences": waste,
    "licence-rightsizing": rightsizing,
    "licence-features": features,
    "usage": using,
    "copilot": copilots,
    "cloud-pcs": cloud,
    "phone-numbers": numbers,
    "phone-calls": calls,
    "tenant-settings": settings,
    "service-health": health,
    "security-alerts": alerts,
    "data-protection": protecting,
    "microsoft-deadlines": deadlines,
    "domain-names": domains,
}
CHECKS |= {
    "subscriptions": ("subscriptions_lapsing",),
    "cloud-pcs": ("cloud_pcs_unused",),
    "tenant-settings": ("guest_access_level",),
    "security-alerts": ("defender_alerts",),
    "data-protection": ("dlp_test_mode",),
}
