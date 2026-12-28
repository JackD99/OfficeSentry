"""The answers of the email reports (``answers``): one sentence on what matters now, and one on what changed.

Reports with nothing worth a sentence keep their description: Mail flow by domain, whose figures already say it, and
the size trend, which is shown on Mailbox size."""

from __future__ import annotations

import re
from datetime import timedelta

from ..mailflow import BEC_KEYWORDS, inbox_rule_risk, tenant_domains
from ..snapshot import TenantSnapshot
from ..text import verb
from . import (
    distribution_lists,
    email_threats,
    mail_apps,
    mail_protection,
    mobile_devices,
    phishing_training,
    quarantine,
)
from .answer_rows import (
    Names,
    answer,
    apart_from,
    at,
    by_address,
    follow,
    give_ids,
    new,
    on,
    only,
    owned,
    people,
    since,
    table,
    things,
    undecided,
)
from .answers import ANSWERS, CHECKS, Asked, _joined, _n, _s, _sentence, _with, day
from .data_reports import Answer, Rows
from .identity_reports import Registration

LONG_REPLY = 60  # days an automatic reply is on before it looks forgotten
MONTH = 30


def _tile(asked: Asked, label: str):
    return next((t for t in [*asked.report.tiles, *asked.report.highlights] if t.label == label), None)


# -- What email protection stopped --------------------------------------------------------------------


def threats(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    clicked = asked.section(email_threats.CLICKED)
    past, during = (email_threats.OUTCOMES[k] for k in (email_threats.WENT_PAST, email_threats.DURING_SCAN))
    tile = _tile(asked, "Blocked links possibly opened")
    if clicked is None or tile is None:
        return None
    through = at(clicked, lambda r: r["What happened"] in (past, during))
    first = ()
    if through:
        first = _opened(asked, snap, clicked, through, all(clicked.rows[i][1] == during for i in through))
    elif asked.whole and tile.tone == "ok" and tile.foot.endswith(f"last {email_threats.KEEP_DAYS} days"):
        span = f" in the last {email_threats.KEEP_DAYS} days"
        if n := len(clicked.rows):
            what = "the one dangerous click" if n == 1 else f"{'both' if n == 2 else f'all {n:,}'} dangerous clicks"
            first = _sentence(_s(what, Rows(clicked.title)), _s(f"{span} {verb(n, 'was', 'were')} stopped"))
        else:
            first = _sentence(_s(f"nobody clicked a dangerous link{span}"))
    return Answer(first, _caught_since(asked, snap))


def _opened(asked: Asked, snap: TenantSnapshot, clicked, through: list[int], sure: bool):
    names, said = Names(asked, snap), table(clicked)
    who = {said[i]["Person"] for i in through}
    outcome = "What happened"
    did = "opened" if sure else "may have opened"
    if len(who) > 1 and len(who) < len(through):  # some more than once: count what was clicked, not who did
        return _sentence(_s(_n(len(through), "click"), only(clicked, through, outcome)),
                         _s(" on a dangerous link may have got through"))  # fmt: skip
    whose, n = people(names, clicked, through, "Person", "person", "people", outcome)
    link = "a dangerous link" if len(through) == n else "dangerous links"
    when = f" on {on(asked, said[through[0]]['When (UTC)'])}" if len(through) == 1 else ""
    parts = [whose, _s(f" {did} {link}{when}")]
    if n == 1 and asked.opens and asked.opens("mfa") and names.of(person := next(iter(who))):
        if Registration(snap).registered(names.ids.get(person.lower(), "")) is False:
            parts.append(_s(", and hasn't set up MFA"))
    return _sentence(*parts)


def _caught_since(asked: Asked, snap: TenantSnapshot):
    """This month's phishing and malware beside the month before's, when Microsoft has figures for every day of both and
    they're far enough apart to mean something."""
    today = asked.report.generated_at.date()
    status = (snap.objects(email_threats.COLLECTOR, "email_threats_status") or [{}])[0]
    if asked.report.parts.get("threats") != email_threats.READ or "threats" in (status.get("cut") or []):
        return ()
    figures = email_threats._threat_days(snap, (today - timedelta(days=2 * MONTH + 1)).isoformat())
    days = [figures.get((today - timedelta(days=back)).isoformat()) for back in range(1, 2 * MONTH + 1)]
    if None in days:
        return ()
    now, was = (
        sum(n for counts in half for (_, verdict, _), n in counts.items() if verdict in email_threats.THREATS)
        for half in (days[:MONTH], days[MONTH:])
    )
    if max(now, was) < 10 or abs(now - was) * 4 < max(now, was):
        return ()
    more = "more" if now > was else "less"
    counts = (
        f"{now:,} in the last {MONTH} days, against {was:,} in the {MONTH} before"
        if was
        else (f"{now:,} in the last {MONTH} days, and none in the {MONTH} before")
    )
    return _sentence(_s(f"{more} phishing and malware was caught than a month ago: {counts}"))


# -- Forwarding and rules -----------------------------------------------------------------------------


def _rule_ids(snap: TenantSnapshot) -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        found.setdefault((str(r.get("mailbox")).lower(), str(r.get("displayName"))), []).append(r["_id"])
    return found


def _one_rule(rules: dict, mailbox: str, name: str) -> str:
    """The id of the rule a row is about, or "" when its mailbox has two of that name."""
    found = rules.get((mailbox.lower(), name), [])
    return found[0] if len(found) == 1 else ""


SET_BY = re.compile(r'^Inbox rule "(.*)"( \(turned off\))?$', re.DOTALL)


def forwarding(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Forwarding")

    def make(index, known):
        rules = _rule_ids(known)

        def key(row) -> str:
            box = index.get(row["Mailbox"].lower(), row["Mailbox"].lower())
            rule = SET_BY.match(row["Set by"])
            by = _one_rule(rules, row["Mailbox"], rule[1]) if rule else "mailbox"
            return by and f"{box} {by} {row['Forwards to'].lower()}"

        return key

    old = give_ids(asked, snap, section.title, make, "Mailbox")
    names, said = Names(asked, snap), table(section)
    out = at(section, lambda r: r["flag"] in ("high", "medium"))
    rules, found = _rule_ids(snap), {}
    for i in out:
        rule = SET_BY.match(said[i]["Set by"])
        one = _one_rule(rules, said[i]["Mailbox"], rule[1]) if rule else names.ids.get(said[i]["Mailbox"].lower(), "")
        found[i] = f"{'rule' if rule else 'mailbox'}:{one}"
    left, accepted = undecided(asked, out, found)
    follow(asked, section.title)
    fresh = [i for i in out if section.moved and set(section.moved[i]) & {"New", "New here"}]
    then = ()
    if fresh and len(fresh) == _with(section, "New", "New here"):
        n = len(fresh)
        if n == len(out):
            words = "it was" if n == 1 else "both were" if n == 2 else "all of them were"
            then = _sentence(_s(f"{words} set up since {day(asked.since)}"))
        else:
            then = since(asked, _s(_n(n), new(section.title)), _s(f" of them {verb(n, 'has', 'have')} been set up"))
    elif not fresh and old is not None:
        then = _stopped(asked, snap, names)
    if left:
        whose, n = people(names, section, left, "Mailbox", "mailbox", "mailboxes", "Set by", "Forwards to")
        blocked = all(said[i]["Reaches outside"] == "No: blocked" for i in left)
        to = f" to {said[left[0]]['Forwards to']}" if len(left) == 1 and asked.matters else " outside"
        sends = verb(n, "forwards", "forward")
        stop = ", but it's blocked from leaving" if blocked else ""
        return Answer(_sentence(whose, _s(f" {sends} mail{to}{stop}")), then)
    if accepted:
        return Answer(apart_from(section, out, "nothing is forwarded outside", "Mailbox", "Set by"), then)
    clean = asked.whole and not out and snap.objects("mailboxes", "mailbox") and "low" not in section.flags
    return Answer(_sentence(_s("no mailbox forwards mail outside the organisation")) if clean else (), then)


def _stopped(asked: Asked, snap: TenantSnapshot, names: Names):
    """The one mailbox that forwarded outside then, is still here, and doesn't now."""
    section, was = asked.section("Forwarding"), asked.then("Forwarding")
    boxes = {m.get("ExternalDirectoryObjectId") or m["_id"] for m in snap.objects("mailboxes", "mailbox") or []}
    still = {k.split(" ", 1)[0] for k in section.keys}
    gone = {
        k.split(" ", 1)[0]
        for k, flag in zip(was.keys if was else [], was.flags if was else [], strict=False)
        if flag in ("high", "medium")
    } - still
    if len(gone) != 1 or not asked.matters or not gone <= boxes:
        return ()
    name = asked.matters.names.get(next(iter(gone)))
    return since(asked, _s(f"forwarding from {owned(name)} mailbox has stopped")) if name else ()


HIDES = re.compile(r"(Deletes|Moves to) ")  # and not one whose folder it couldn't name


def _about(rule: dict) -> str:
    """What a rule that hides mail looks for: "invoices and payments"."""
    conditions = rule.get("conditions") or {}
    words = " ".join(
        str(w) for k in ("bodyContains", "subjectContains", "bodyOrSubjectContains") for w in conditions.get(k) or []
    ).lower()
    many = {"invoice": "invoices", "payment": "payments", "transfer": "transfers", "password": "passwords",
            "account": "accounts"}  # fmt: skip
    hit = [many.get(k, k) for k in sorted(BEC_KEYWORDS) if k in many and re.search(rf"\b{k}", words)]
    return " and ".join(hit[:2])


def inbox_rules(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Rules to check")

    def make(_index, known):
        rules = _rule_ids(known)
        return lambda row: _one_rule(rules, row["Mailbox"], row["Rule"])

    for title in (section.title, "Rules that send mail elsewhere", "All inbox rules"):
        give_ids(asked, snap, title, make, "Mailbox")
    fresh = follow(asked, section.title)[section.title]
    names, said, every = Names(asked, snap), table(section), asked.section("All inbox rules")
    domains, by_id = tenant_domains(snap) or set(), {r["_id"]: r for r in snap.objects("inbox_rules", "inbox_rule")}
    risky = [i for i, r in enumerate(said) if r["flag"] in ("high", "medium")]
    known = _rule_ids(snap)
    found = {i: _one_rule(known, said[i]["Mailbox"], said[i]["Rule"]) for i in risky}
    rule = {i: by_id.get(found[i], {}) for i in risky}
    left, accepted = undecided(asked, risky, {i: f"rule:{found[i]}" for i in risky})
    then = ()
    if fresh:
        n = len(fresh)
        if n == len(section.rows):
            words = "it is" if n == 1 else "both are" if n == 2 else "all of them are"
            then = _sentence(_s(f"{words} new since {day(asked.since)}"))
        else:
            then = since(asked, _s(_n(n, "more rule"), new(section.title)), _s(f" {verb(n, 'needs', 'need')} checking"))
    if left:
        risk = {i: inbox_rule_risk(rule[i], domains) for i in left}
        out = [i for i in left if risk[i].external]
        hides = [i for i in left if i not in out and any(map(HIDES.match, risk[i].reasons))]
        clauses = []
        kinds = ((hides, "hides mail"), (out, "forwards mail outside"))
        for rows, does in kinds if hides or out else ((left, "needs checking"),):
            if not rows:
                continue
            whose, n = people(names, section, rows, "Mailbox", "mailbox", "mailboxes", "Rule")
            about = (
                f" about {_about(rule[rows[0]])}" if rows is hides and len(rows) == 1 and _about(rule[rows[0]]) else ""
            )
            if clauses and {said[i]["Mailbox"] for i in rows} == {said[i]["Mailbox"] for i in hides} and n == 1:
                clauses.append([_s("another", only(section, rows, "Rule", "Mailbox")), _s(f" that {does}")])
                continue
            clauses.append([*whose, _s(f" {verb(n, 'has', 'have')} a rule that {does}{about}")])
        both = [*clauses[0], _s(", and "), *clauses[1]] if len(clauses) == 2 else clauses[0]
        return Answer(_sentence(both), then)
    if accepted:
        return Answer(apart_from(section, risky, "no rule hides mail or sends it outside", "Mailbox", "Rule"))
    n = len(every.rows)
    if n > 1 and asked.whole and not section.rows:
        return Answer(
            _sentence(
                _s("none of the "), _s(f"{n:,} inbox rules", Rows(every.title)), _s(" hides mail or sends it outside")
            )
        )
    return Answer((), then)


# -- Mailboxes ----------------------------------------------------------------------------------------


def permissions(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    holders, every = asked.section("By person"), asked.section("Every permission")
    give_ids(asked, snap, holders.title, by_address("Person"), "Person")
    give_ids(asked, snap, every.title, by_address("Mailbox", "Person", "Access"))
    given = follow(asked, every.title)[every.title]
    names = Names(asked, snap)
    said, each = table(holders), table(every)
    then = ()
    if len(given) == 1 and asked.matters:
        row = each[given[0]]
        who, box = names.of(row["Person"]), names.of(row["Mailbox"])
        if who and box:
            got = {"Full access": f"was given full access to {box}", "Send as": f"was allowed to send as {box}"}
            got["Send on behalf"] = f"was allowed to send on behalf of {box}"
            words = got.get(row["Access"], f"was given a right over {box}: {row['Access'].lower()}")
            then = since(asked, _s(who, new(every.title)), _s(f" {words}"))
    elif given:
        n = len(given)
        then = since(asked, _s(_n(n, "permission"), new(every.title)), _s(f" {verb(n, 'has', 'have')} been given"))
    for status, words in (("Sign-in blocked", "whose sign-in is blocked"), ("Guest", "from outside"),
                          ("Outside the organisation", "from outside")):  # fmt: skip
        rows = [i for i, r in enumerate(said) if r["Account"] == status]
        if not rows:
            continue
        whose, n = people(names, holders, rows, "Person", "person", "people")
        boxes = {
            str(v) for i in rows for c in ("Full access", "Send as", "Send on behalf") for v in _parts(holders, i, c)
        } | {str(v).split(": ")[0] for i in rows for v in _parts(holders, i, "Other rights")}
        box = names.of(next(iter(boxes))) if len(boxes) == 1 else ""
        to = box if "@" in box else f"{owned(box)} mailbox" if box else "other mailboxes"
        note = "" if any("who has left" in p.text or "of them" in p.text for p in whose) else _more(whose, words)
        still = " still" if status == "Sign-in blocked" else ""
        return Answer(_sentence(whose, _s(f"{note}{still} {verb(n, 'has', 'have')} access to {to}")), then)
    if holders.rows and asked.whole and not any(holders.flags):
        return Answer(
            _sentence(_s("nobody from outside, and no blocked account, can open someone else's mailbox")), then
        )
    return Answer((), then)


def _more(whose: list, words: str) -> str:
    """The words that say more about these people: set off by commas after a name, straight on after "2 people"."""
    return f" {words}" if whose[-1].text.endswith((" person", " people")) else f", {words},"


def _parts(section, i: int, column: str) -> list[str]:
    cell = section.rows[i][section.columns.index(column)]
    return [p for p in getattr(cell, "parts", [str(cell)]) if p]


SIGN_IN_OPENED = "Sign-in opened"


def shared(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, was = asked.section("Shared and resource mailboxes"), asked.then("Shared and resource mailboxes")
    old = give_ids(asked, snap, section.title, by_address("Mailbox"))
    said, names = table(section), Names(asked, snap)
    open_ = [i for i, r in enumerate(said) if r["flag"]]
    then = ()
    if old is not None and was is not None:
        shut = {k for k, r in zip(was.keys, table(was), strict=True) if r["Sign-in allowed"] == "No"}
        opened = [i for i in open_ if section.keys[i] in shut]
        follow(asked, section.title, extra={section.title: {section.keys[i]: [SIGN_IN_OPENED] for i in opened}})
        if opened and len(opened) == _with(section, SIGN_IN_OPENED):
            n = len(opened)
            what = _s(_n(n), Rows(section.title, moved=(SIGN_IN_OPENED,)))
            couldn = "it couldn't be" if len(open_) == 1 else "neither could be" if n == len(open_) == 2 else ""
            on_day = f"on {day(asked.since)}"
            then = (
                _sentence(_s(f"{couldn} {on_day}")) if couldn else _sentence(what, _s(f" of them couldn't be {on_day}"))
            )
    left, accepted = undecided(asked, open_, {i: section.keys[i] for i in open_})
    if left:
        whose, n = people(names, section, left, "Mailbox", "shared mailbox", "shared mailboxes")
        return Answer(
            _sentence(
                whose, _s(f" can be signed in to directly, which {verb(n, 'it never needs', 'they never need')}")
            ),
            then,
        )
    if accepted:
        return Answer(apart_from(section, open_, "no shared mailbox can be signed in to", "Mailbox"), then)
    n = len(section.rows)
    if n > 1 and asked.whole and all(r["Sign-in allowed"] == "No" for r in said):
        none = "neither" if n == 2 else "none"
        return Answer(
            _sentence(
                _s(f"{none} of the "), _s(f"{n:,} mailboxes", Rows(section.title)), _s(" can be signed in to directly")
            )
        )
    return Answer((), then)


def sizes(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Mailboxes by size")
    names, said = Names(asked, snap), table(section)
    found = {str(s.get("mailbox")).lower(): s for s in snap.objects("mailbox_usage", "mailbox_size") or []}
    if not said or not said[0]["Used"]:
        return None
    full = [i for i, r in enumerate(said) if r["flag"] in ("high", "medium")]
    top = said[0]
    name = names.of(top["Mailbox"])
    if not name:
        return None
    size = found.get(top["Mailbox"].lower(), {})
    left = (size.get("sendQuotaBytes") or 0) - (size.get("totalBytes") or 0)
    link = only(section, [0], "Mailbox")
    if full:
        room = f"with {left / 1024**3:.1f} GB left" if left > 0 else "so it can't send"
        archive = " and no archive to move old mail to" if top["Archive"] == "No" and left > 0 else ""
        return Answer(_sentence(_s(f"{owned(name)} mailbox", link), _s(f" is {top['Used']} full, {room}{archive}")))
    if asked.whole and len(said) > 1:
        return Answer(_sentence(_s("the fullest mailbox is "), _s(f"{owned(name)}", link), _s(f", at {top['Used']}")))
    return None


HOLD_REMOVED = "Hold removed"


def holds(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    leavers, every = asked.section("Leavers without a hold"), asked.section("Every mailbox")
    names = Names(asked, snap)
    column = "Litigation hold"
    old = give_ids(asked, snap, every.title, by_address("Mailbox"))
    was, then = asked.then(every.title), ()
    if old is not None and was is not None:
        held = {k for k, r in zip(was.keys, table(was), strict=True) if r[column] == "Yes"}
        off = [i for i, r in enumerate(table(every)) if r[column] == "No" and every.keys[i] in held]
        follow(asked, every.title, extra={every.title: {every.keys[i]: [HOLD_REMOVED] for i in off}})
        if off and len(off) == _with(every, HOLD_REMOVED):
            n = len(off)
            what = _s(_n(n, "mailbox", "mailboxes"), Rows(every.title, moved=(HOLD_REMOVED,)))
            then = since(asked, what, _s(f" {verb(n, 'was', 'were')} taken off litigation hold"))
    if not leavers.rows:
        return Answer((), then)
    rows = list(range(len(leavers.rows)))
    whose, n = people(names, leavers, rows, "Mailbox", "person", "people")
    whose = [p if p.text != ", who has left," else _s("") for p in whose]
    look = verb(n, "who looks like a leaver", "who look like leavers")
    return Answer(_sentence(_s("no hold keeps the mail of "), whose, _s(_more(whose, look).rstrip(","))), then)


NOW_SUPPORTED = "Now supported"


def apps(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    old_ones, everyone = asked.section(mail_apps.UNSUPPORTED), asked.section(mail_apps.EVERYONE)
    versions, was = asked.section(mail_apps.VERSIONS), asked.then(mail_apps.UNSUPPORTED)
    old = give_ids(asked, snap, old_ones.title, by_address("Person"), "Person")
    give_ids(asked, snap, everyone.title, by_address("Person"), "Person")
    names, then = Names(asked, snap), ()
    if old is not None and was is not None:
        now, desktop = set(old_ones.keys), at(everyone, lambda r: r["Outlook for Windows"] or r["Outlook for Mac"])
        moved = [i for i in desktop if everyone.keys[i] in set(was.keys) - now]
        follow(asked, old_ones.title, extra={everyone.title: {everyone.keys[i]: [NOW_SUPPORTED] for i in moved}})
        if moved and len(moved) == _with(everyone, NOW_SUPPORTED):
            what = _s(_n(len(moved), "person", "people"), Rows(everyone.title, moved=(NOW_SUPPORTED,)))
            then = since(
                asked, what, _s(" moved to a supported one" if old_ones.rows else " moved off an unsupported one")
            )
    if old_ones.rows:
        whose, n = people(names, old_ones, list(range(len(old_ones.rows))), "Person", "person", "people")
        return Answer(
            _sentence(whose, _s(f" {verb(n, 'uses', 'use')} an Outlook that no longer gets security updates")), then
        )
    rows = table(versions)
    if asked.whole and rows and all(r["Support"].startswith("Supported") for r in rows):
        return Answer(_sentence(_s("everyone with Outlook on a computer has a version Microsoft still supports")), then)
    return Answer((), then)


# -- Quarantine, replies, lists and phones ------------------------------------------------------------


def held(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    released, targeted = asked.section(quarantine.LET_THROUGH), asked.section(quarantine.PEOPLE)
    names = Names(asked, snap)
    let = [i for i, flag in enumerate(released.flags) if flag]
    if let:
        said = table(released)
        if len(let) == 1:
            row, name = said[let[0]], names.of(said[let[0]]["Released to"])
            what = "malware message" if row["Why it was held"] == "Malware" else "phishing message"
            to = f" to {name}" if name else ""
            link = only(released, let, "Released to", "Received (UTC)")
            when = on(asked, row["Received (UTC)"])
            return Answer(_sentence(_s(f"one {what}", link), _s(f" was released{to}. It arrived on {when}")))
        link = only(released, let, "Released by", "Received (UTC)")
        return Answer(_sentence(_s(_n(len(let), "message"), link), _s(" held as phishing or malware were released")))
    counts = [int(r["Threats"]) for r in table(targeted)]
    total = sum(counts)
    if counts and total >= 6 and counts[0] * 3 >= total and counts.count(counts[0]) == 1 and len(counts) > 2:
        whose, _ = people(names, targeted, [0], "Person", "person", "people")
        got = f"{counts[0]:,} of the {total:,} phishing and malware messages"
        return Answer(_sentence(whose, _s(f" was sent {got} held in the last {MONTH} days")))
    if total and asked.whole and not released.rows and not asked.report.notice:
        return Answer(_sentence(_s("none of the phishing or malware that was held has been released")))
    return None


def replies(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = next(s for s in asked.report.sections if "First seen on" in s.columns)
    names, said = Names(asked, snap), table(section)
    limit = (asked.report.generated_at.date() - timedelta(days=LONG_REPLY)).isoformat()

    def forgotten(row) -> bool:
        started = row["From"] if row["From"] > row["First seen on"] else row["First seen on"]
        return bool(row["State"] == "On" and row["Account"] == "Active" and row["Type"] == "User"
                    and row["First seen on"] and started <= limit)  # fmt: skip

    late = [i for i, r in enumerate(said) if forgotten(r)]
    if not late:
        return None
    whose, n = people(names, section, late, "Mailbox", "person", "people")
    if n == 1:
        when = on(asked, said[late[0]]["First seen on"])
        if not names.of(said[late[0]]["Mailbox"]):
            return Answer(_sentence(_s("one automatic reply", only(section, late, "Mailbox")),
                                    _s(f" has been on since at least {when}")))  # fmt: skip
        return Answer(_sentence(whose, _s(f" has had an automatic reply on since at least {when}")))
    return Answer(_sentence(whose, _s(f" have had an automatic reply on for more than {LONG_REPLY} days")))


OPENED = "Opened to outside"


def lists(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, was = asked.section(distribution_lists.EVERY), asked.then(distribution_lists.EVERY)
    outside = "Accepts mail from outside"

    def make(_index, known):
        there = known.objects("distribution_lists", "distribution_list") or []
        by = {str(g.get("PrimarySmtpAddress")).lower(): g["_id"] for g in there}
        return lambda row: by.get(row["Address"].lower(), "")

    old, then = give_ids(asked, snap, section.title, make), ()
    if old is not None and was is not None:
        shut = {k for k, r in zip(was.keys, table(was), strict=True) if r[outside] == "No"}
        opened = [i for i, r in enumerate(table(section)) if r[outside] == "Yes" and section.keys[i] in shut]
        added = follow(asked, section.title, extra={section.title: {section.keys[i]: [OPENED] for i in opened}})
        clauses = []
        if opened and len(opened) == _with(section, OPENED):
            n = len(opened)
            clauses.append([_s(_n(n, "list"), Rows(section.title, moved=(OPENED,))),
                            _s(f" {verb(n, 'was', 'were')} opened to senders outside")])  # fmt: skip
        if n := len(added[section.title]):
            clauses.append([_s(_n(n, "new list"), new(section.title)), _s(f" {verb(n, 'was', 'were')} added")])
        then = since(asked, _joined(clauses)) if clauses else ()
    nobody = at(section, lambda r: r[outside] == "Yes" and r["Owners"] == "None")
    if not nobody:
        return Answer((), then)
    which = things(asked, section, nobody, "List", "list", "lists", "Address")
    n = len(nobody)
    return Answer(
        _sentence(_s("anyone outside can email "), which, _s(f", and nobody owns {verb(n, 'it', 'them')}")), then
    )


def phones(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    attention = asked.section(mobile_devices.ATTENTION)
    every = next(s for s in asked.report.sections if "First synced" in s.columns)
    names, said, each = Names(asked, snap), table(attention), table(every)
    start = (asked.report.generated_at - timedelta(days=MONTH)).date().isoformat()
    then, fresh = (), [i for i, r in enumerate(each) if r["First synced"] >= start]
    if fresh:
        n = len(fresh)
        if n == 1 and (name := names.of(each[fresh[0]]["Mailbox"])):
            link = only(every, fresh, "Mailbox", "Device", "First synced")
            then = _sentence(_s(f"{owned(name)} {each[fresh[0]]['Device']}", link),
                             _s(f" is new, from {on(asked, each[fresh[0]]['First synced'])}"))  # fmt: skip
        else:
            link = only(every, fresh, "First synced")
            then = _sentence(_s(_n(n, "device"), link), _s(f" synced for the first time in the last {MONTH} days"))
    blocked = at(attention, lambda r: "sign-in is blocked" in r["Why"])
    syncing = [i for i in blocked if said[i]["Why"].startswith("Still syncing")]
    if syncing:
        n = len(syncing)
        name = names.of(said[syncing[0]]["Mailbox"])
        if n == 1 and name:
            link = only(attention, syncing, "Mailbox", "Device")
            note = names.mark(said[syncing[0]]["Mailbox"]) or "whose sign-in is blocked"
            device = said[syncing[0]]["Device"]
            a = "an" if device[:1] in "AEIOUaeiou" else "a"
            return Answer(_sentence(_s(name, link), _s(f", {note}, still has {a} {device} getting mail")), then)
        link = only(attention, syncing, "Why", "Mailbox", "Device")
        words = verb(n, "belongs to someone whose sign-in is blocked", "belong to people whose sign-in is blocked")
        return Answer(
            _sentence(_s(_n(n, "phone or tablet", "phones and tablets"), link), _s(f" still getting mail {words}")),
            then,
        )
    idle = sorted((r["Last synced"], i) for i, r in enumerate(said) if "Not synced for" in r["Why"])
    if idle and (len(idle) == 1 or idle[0][0] < idle[1][0]) and (name := names.of(said[idle[0][1]]["Mailbox"])):
        i = idle[0][1]
        days = re.search(r"Not synced for (\d+) days", said[i]["Why"])[1]
        link = only(attention, [i], "Mailbox", "Device", "Last synced")
        return Answer(
            _sentence(_s(f"{owned(name)} {said[i]['Device']}", link), _s(f" hasn't synced for {days} days")), then
        )
    return Answer((), then)


# -- Domains, training, rules and auditing ------------------------------------------------------------

WEAK = ("Missing", "Weak", "Fail")
AREAS = ("SPF", "DMARC", "DKIM")
STANDING = ("Missing", "Fail", "Weak", "OK", "Pass")  # worst first
BETTER, WORSE = "Better", "Worse"


def email_domains(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Domains")
    said = table(section)
    give_ids(asked, snap, section.title, by_address("Domain"))
    then = _records_since(asked, section, said)
    bad = [i for i, r in enumerate(said) if r["flag"] in ("high", "medium")]
    settled = [i for i in bad if all(
        f"{said[i]['Domain']}:{a}" in asked.decided for a in AREAS if said[i][a] in WEAK)]  # fmt: skip
    bad = [i for i in bad if i not in settled]
    forged = [i for i in bad if said[i]["DMARC"] in WEAK]
    if forged:
        which = things(asked, section, forged, "Domain", "domain", "domains")
        why = ""
        if len(forged) == 1:
            row = said[forged[0]]
            if row["DMARC"] == "Missing":
                why = ". It has no DMARC record"
            elif "p=none" in row["What to fix"]:
                why = ". Its DMARC record only asks for reports"
        return Answer(_sentence(_s("forged mail from "), which, _s(f" is still delivered{why}")), then)
    for area, words in (("SPF", "an SPF record that needs fixing"), ("DKIM", "mail that isn't signed with DKIM")):
        if rows := [i for i in bad if said[i][area] in WEAK]:
            which = things(asked, section, rows, "Domain", "domain", "domains")
            return Answer(_sentence(which, _s(f" {verb(len(rows), 'has', 'have')} {words}")), then)
    n = len(said)
    if n and not settled and asked.whole and all(r["DMARC"] == "Pass" for r in said):
        where = _s(
            "the one domain" if n == 1 else "both domains" if n == 2 else f"all {n:,} domains", Rows(section.title)
        )
        return Answer(_sentence(_s("forged mail is stopped on "), where), then)
    return Answer((), then)


def _records_since(asked: Asked, section, said: list[dict]):
    """The one record that changed, and which way, or how many domains got better or worse."""
    was = asked.then(section.title)
    if was is None or was is section or len(set(section.keys)) != len(section.keys):
        return ()
    earlier = dict(zip(was.keys, table(was), strict=True))
    changed = [
        (i, area, earlier[k][area], said[i][area])
        for i, k in enumerate(section.keys)
        if k in earlier
        for area in AREAS
        if earlier[k][area] != said[i][area] and {earlier[k][area], said[i][area]} <= set(STANDING)
    ]
    better = {i for i, _, a, b in changed if STANDING.index(b) > STANDING.index(a)}
    worse = {i for i, _, a, b in changed if STANDING.index(b) < STANDING.index(a)}
    marks = {
        section.keys[i]: [v for v, on_it in ((WORSE, worse), (BETTER, better)) if i in on_it] for i in better | worse
    }
    follow(asked, section.title, extra={section.title: marks})
    if len(changed) == 1 and asked.matters:
        i, area, then, now = changed[0]
        what = _s(f"{area} on {said[i]['Domain']}", Rows(section.title, moved=(WORSE if i in worse else BETTER,)))
        return since(asked, what, _s(f" went from {then} to {now}"))
    clauses = []
    for found, value, words in ((worse, WORSE, "got worse"), (better, BETTER, "got better")):
        if found:
            clauses.append([_s(_n(len(found), "domain"), Rows(section.title, moved=(value,))), _s(f" {words}")])
    return since(asked, _joined(clauses)) if clauses else ()


def training(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section(phishing_training.KEEP_FALLING)
    if section is None:
        return None
    give_ids(asked, snap, section.title, by_address("Email"), "Email")
    todo = at(section, lambda r: r["Training"] != "Finished")
    if not todo:
        return None
    whose, n = people(Names(asked, snap), section, todo, "Email", "person", "people", "Training")
    none = all(table(section)[i]["Training"] == "None given" for i in todo)
    hasn = verb(n, "hasn't", "haven't") + (" been given any training" if none else " finished the training")
    return Answer(_sentence(whose, _s(f" {verb(n, 'keeps', 'keep')} falling for the tests and {hasn}")))


ALLOWS = re.compile(r"mail claiming to be from (.+) skip spam filtering")


def protection(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    rules, attention = asked.section(mail_protection.RULES), asked.section(mail_protection.ATTENTION)
    skips = at(rules, lambda r: r["On"] == "Yes" and mail_protection.SKIPS in r["Then"])
    if skips:
        which = things(asked, rules, skips, "Rule", "mail rule", "mail rules", "Then", "On", name=lambda t: f"“{t}”")
        lead = _s("the mail rule " if len(skips) == 1 and asked.matters else "")
        return Answer(_sentence(lead, which, _s(f" {verb(len(skips), 'lets', 'let')} mail skip the spam filter")))
    allowed = [(i, m[1]) for i, r in enumerate(table(attention)) if (m := ALLOWS.search(r["What to check"]))]
    if len(allowed) == 1 and asked.matters:
        i, whom = allowed[0]
        whom = whom if " and " in whom else " and ".join(whom.rsplit(", ", 1))
        link = only(attention, [i], "What to check", "Item", "Kind")
        return Answer(_sentence(_s("mail claiming to be from "), _s(whom, link), _s(" skips the spam filter")))
    if allowed:
        link = only(attention, [i for i, _ in allowed], "What to check", "Item", "Kind")
        n = len(allowed)
        policies = _s(_n(n, "spam policy", "spam policies"), link)
        return Answer(_sentence(policies, _s(f" {verb(n, 'lets', 'let')} some senders skip the filter by name alone")))
    tiles = {t.label: t for t in asked.report.tiles}
    preset = re.fullmatch(r"(Standard|Strict) for everyone", tiles["Preset protection"].foot)
    fine = all(tiles[k].tone == "ok" for k in ("Rules that skip spam filtering", "Allowed sender domains"))
    if preset and fine and asked.whole:
        return Answer(_sentence(_s(f"Microsoft's {preset[1]} protection covers everyone, and no rule gets around it")))
    return None


def auditing(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, was = asked.section("Organisation"), asked.then("Organisation")
    if section is None or not section.rows or str(section.rows[0][1]) != "Off":
        return None
    then = ()
    if was is not None and was.rows and str(was.rows[0][1]) == "On":
        then = _sentence(_s(f"on {day(asked.since)} it was on"))
    return Answer(_sentence(_s("mailbox auditing is off for the whole organisation")), then)


ANSWERS.update(
    {
        "email-threats": answer(threats),
        "mailboxes": answer(forwarding),
        "inbox-rules": answer(inbox_rules),
        "mailbox-permissions": answer(permissions),
        "shared-mailboxes": answer(shared),
        "mailbox-size": answer(sizes),
        "mailbox-holds": answer(holds),
        "mail-apps": answer(apps),
        "quarantine": answer(held),
        "auto-replies": answer(replies),
        "distribution-lists": answer(lists),
        "mobile-devices": answer(phones),
        "domains": answer(email_domains),
        "phishing-training": answer(training),
        "mail-protection": answer(protection),
        "mailbox-auditing": answer(auditing),
    }
)
CHECKS.update(
    {
        "mailboxes": ("external_forwarding",),
        "inbox-rules": ("suspicious_inbox_rules", "external_forwarding"),
        "shared-mailboxes": ("shared_mailbox_signin",),
        "domains": ("spf_record", "dmarc_policy", "dkim_enabled"),
    }
)
