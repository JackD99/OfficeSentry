"""What the reports on identity and access say under their titles (``answers``): sign-ins, admins, Conditional Access,
guests and the rest of that menu.

Each function is one report's, and gets ``Asked``. Where a sentence uses something from another report, it asks
``Asked.opens`` for that one first and says nothing of it when the reader can't open it, or when nobody is reading (a
copy that's sent). A copy that's sent names nobody either: ``People`` gives no names then, and each sentence counts
instead.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta

from .. import happenings, outsiders, signins
from .. import identity_protection as ip
from ..countries import named as country_named
from ..coverage import BREAK_GLASS_NAME
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import verb
from . import (
    access_reviews,
    admin_units,
    all_users,
    auth_methods,
    azure_security,
    ca_in_practice,
    data_reports,
    deleted_items,
    intune_admins,
    leavers,
    mail_reports,
    new_starters,
    outside_organisations,
    people_first,
    risk_detections,
    risky_users,
    routes_to_admin,
    sign_in_reports,
    trusted_access,
)
from .answers import ANSWERS, CHECKS, GAPS, NEW, NEW_HERE, OPEN, Asked, _follow, _joined, _n, _s, _with, day
from .answers import _sentence as _run_together
from .answers import mfa as mfa_coverage
from .data_reports import Answer, Part, Rows, Section, people_index
from .identity_reports import Registration
from .matters import GLOBAL_ADMIN, HAS_LEFT

FEW = 3  # as many as this are named, and more are counted

# What happened to a row, or what's known of who it's about, as the Filter menu says it.
BECAME_ADMIN = "Became an admin"
SWITCHED_ON = "Switched on"
ADDED = "Added"
BLOCKED = "Blocked"
STRONGER = "Added a passkey or security key"
CLEARED = "Cleared"
CLOSED = "Closed"
NO_MFA = "No MFA"
PASSWORD_ONLY = "Signed in on a password alone"  # noqa: S105


def _address(user: dict) -> str:
    """The address somebody from outside is known by: "ann@theirs.com" for ann_theirs.com#EXT#@ours.com."""
    given = str(user.get("mail") or user.get("userPrincipalName") or "")
    at, _, domain = given.partition("#EXT#")[0].rpartition("_")
    return f"{at}@{domain}" if "#EXT#" in given and at and "." in domain else given


class People:
    """What a sentence calls the people it's about: their name, or the whole address of someone from outside. Nothing
    in a copy that's sent."""

    def __init__(self, asked: Asked, snap: TenantSnapshot):
        self.named = asked.matters is not None
        self.names = asked.matters.names if asked.matters else {}
        self.marks = asked.matters.marks if asked.matters else {}
        users = snap.objects("users", "user") or []
        self.outside = {u["_id"]: _address(u) for u in users if outsiders.from_outside(u)} if self.named else {}
        # Kept for a day somebody is locked out, so nobody signing in with one, or its having no MFA, isn't news.
        self.emergency = {
            u["_id"]
            for u in users
            if BREAK_GLASS_NAME.search(f"{u.get('displayName') or ''} {u.get('userPrincipalName') or ''}")
        }

    def name(self, uid, label: str = "") -> str:
        """ "" when there's no name to give: an ID is never one."""
        if not self.named:
            return ""
        found = self.outside.get(uid) or self.names.get(uid) or str(label or "")
        if found == uid:
            return ""
        spare = BREAK_GLASS_NAME.search(found) and "@" not in found and not found.lower().endswith("account")
        return f"the {found} account" if spare else found

    def aside(self, uid, *leave_out: str) -> str:
        """ ", a Global Administrator": why someone matters, after their name."""
        mark = self.marks.get(uid)
        if mark is None or mark in leave_out:
            return ""
        return {GLOBAL_ADMIN: ", a Global Administrator", HAS_LEFT: ", who has left"}.get(mark, "")


def _sentence(*parts: Part | list[Part]) -> tuple[Part, ...]:
    """``answers``'s, leaving an email address that starts one as it's written."""
    said = _run_together(*parts)
    given = next(p for part in parts for p in (part if isinstance(part, list) else [part]) if p.text)
    if "@" not in given.text.split()[0]:
        return said
    return (Part(given.text[0] + said[0].text[1:], said[0].rows), *said[1:])


def _which(found: list[tuple[str, Rows]], everyone: Rows, noun: str, many: str | None = None) -> list[Part]:
    """The things a sentence is about, each opening its own row: by name when there are few and all have one, else
    how many. ``found`` is what each is called and its row; ``everyone`` opens exactly as many rows."""
    if len(found) <= FEW and all(name for name, _ in found):
        return _joined([[_s(name, rows)] for name, rows in found])
    return [_s(_n(len(found), noun, many), everyone)]


def _row(section: Section, key) -> Rows:
    """The one row of a table with this id, by what its first column says."""
    at = section.keys.index(key)
    return Rows(section.title, {section.columns[0]: str(section.rows[at][0])})


def _keyed(section: Section | None, *values: str) -> list:
    """The ids of the rows something happened to, in the table's order."""
    if section is None or len(section.moved) != len(section.rows):
        return []
    return [k for k, moved in zip(section.keys, section.moved, strict=True) if set(moved) & set(values)]


def _known_then(asked: Asked) -> set:
    return {k for s in asked.old.sections for k in s.keys} if asked.old else set()


def _since(asked: Asked, clauses: list[list[Part]]) -> tuple[Part, ...]:
    """Two of the things that changed at most, the most important first, with the date at the end."""
    return _sentence(_joined(clauses[:2]), _s(f" since {day(asked.since)}")) if clauses else ()


def _on(when: datetime | date) -> str:
    return day(when.date() if isinstance(when, datetime) else when)


def _they(first: tuple[Part, ...], then: tuple[Part, ...]) -> tuple[Part, ...]:
    """The second sentence, calling whoever it starts with "they" when the first named only them."""
    if len(then) < 2 or not then[0].rows or [p.text for p in first if p.rows] != [then[0].text]:
        return then
    rest = then[1].text
    rest = f" have {rest[5:]}" if rest.startswith(" has ") else rest
    return (Part("They", then[0].rows), Part(rest, then[1].rows), *then[2:])


def _all_of_it(asked: Asked) -> bool:
    """Whether a report put together from others has all of them: what somebody can't open is left out of theirs, so it
    can't be compared with one that had everything, nor called clean."""
    return asked.opens is None or data_reports.whole(asked.report.key, asked.opens)


def _arrived(asked: Asked, title: str, value: str = NEW_HERE, was_in: str = "") -> list:
    """The ids that are on a table now and weren't then, in a report whose tables aren't compared by What changed, with
    each marked. With ``was_in``, only those that were on that table then."""
    now, then = asked.section(title), asked.then(was_in or title)
    if now is None or then is None or not _all_of_it(asked) or not asked.whole:
        return []
    before = set(then.keys)
    if len(now.keys) != len(now.rows) or len(then.keys) != len(then.rows):
        return []
    here = [k for k in now.keys if (k in before if was_in else k not in before)]
    now.moved = [(value,) if k in set(here) else () for k in now.keys]
    now.since = f"{asked.since.day} {asked.since:%b}"
    return here


# -- Sign-ins -----------------------------------------------------------------------------------------


def sign_ins(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """The sign-in to ask somebody about: one Microsoft rates risky that got in, then one from a country nobody here,
    or not this person, had signed in from before."""
    facts, people = asked.report.facts, People(asked, snap)
    doubted = _risky(asked, facts, people)
    abroad = _abroad(asked, facts, people)
    said = [s for s in (doubted, abroad) if s]
    if said:
        return Answer(said[0], said[1] if len(said) > 1 else ())
    repeated, unusual = asked.section(sign_in_reports.REPEATED), asked.section(sign_in_reports.UNUSUAL)
    signed_in = asked.section(sign_in_reports.EVERYONE)
    if not asked.whole or facts["cut"] or facts["risky"] or not signed_in.rows or repeated.rows or unusual.rows:
        return None
    fails = f"no account had {signins.REPEATED_FAILURES} or more failed sign-ins"
    return Answer(_sentence(_s(f"nobody signed in from an unusual country, and {fails}")))


def _risky(asked: Asked, facts: dict, people: People) -> tuple[Part, ...]:
    table = asked.section(sign_in_reports.RISKY)
    got_in = [
        r
        for r in facts["risky"] or []
        if r.get("succeeded") is True
        and signins.risk_severity(r.get("level"), r.get("state"))
        and r.get("userId") not in asked.decided
    ]
    if table is None or not got_in:
        return ()
    who = {r.get("userId") or r.get("user"): r for r in sorted(got_in, key=lambda r: str(r.get("time") or ""))}
    if len(who) == 1:
        (uid, r), at = next(iter(who.items())), parse_ts(next(iter(who.values())).get("time"))
        name = people.name(uid, r.get("user"))
        rows = Rows(table.title, {"Account": str(r.get("user")), "Result": "Signed in"}, flagged=True)
        when = f" on {_on(at)}" if at and len(got_in) == 1 else ""
        doubt = "an admin has confirmed it wasn't them" if r.get("state") == "confirmedCompromised" else ""
        doubt = doubt or "Microsoft doubts it was them"
        return _sentence(_s(name or "somebody", rows), _s(f" got in{when}, and {doubt}"))
    names = [
        (people.name(uid, r.get("user")), Rows(table.title, {"Account": str(r.get("user")), "Result": "Signed in"}))
        for uid, r in who.items()
    ]
    if len(names) <= FEW and all(n for n, _ in names):
        return _sentence(_joined([[_s(n, rows)] for n, rows in names]), _s(" got in, and Microsoft doubts it was them"))
    rows = Rows(table.title, {"Result": "Signed in"}, flagged=True)
    if len(got_in) != sum(r.get("succeeded") is True and _open(r) for r in facts["risky"]):
        return ()  # some of them have been decided about, so there's no table of just these
    return _sentence(_s(_n(len(got_in), "sign-in"), rows), _s(" got in that Microsoft doubts was the account's owner"))


def _open(r: dict) -> bool:
    return bool(signins.risk_severity(r.get("level"), r.get("state")))


def _abroad(asked: Asked, facts: dict, people: People) -> tuple[Part, ...]:
    if not facts["recorded"]:
        return ()
    table = sign_in_reports.UNUSUAL
    visits = [(r, b) for r, b in facts["abroad"] if b is not None and b.last is None]
    first = [r for r, b in visits if b.first_for_anyone]
    found = first or [r for r, _ in visits]
    if not found or not all(country_named(r.get("country")) for r in found):
        return ()

    def rows(r: dict) -> Rows:
        return Rows(table, {"Account": str(r.get("user")), "Country": str(r.get("country"))})

    if len(found) == 1:
        r = found[0]
        at, name = parse_ts(r.get("lastSuccess")), people.name(r.get("userId"), r.get("user"))
        when = f" on {_on(at)}" if at and r.get("succeeded") == 1 else ""
        before = "nobody here had before" if first else "hadn't before"
        said = f" signed in from {country_named(r['country'])}{when}, and {before}"
        return _sentence(_s(name or "somebody", rows(r)), _s(said))
    names = [(people.name(r.get("userId"), r.get("user")), r) for r in found]
    before = "from countries nobody here had before" if first else "from a country that's new for them"
    if len(found) <= FEW and all(n for n, _ in names) and len({n for n, _ in names}) == len(names):
        if len({r["country"] for r in found}) == 1:
            each = [[_s(n, rows(r))] for n, r in names]
            before = "and nobody here had before" if first else "and hadn't before"
            return _sentence(_joined(each), _s(f" signed in from {country_named(found[0]['country'])}, {before}"))
        each = [[_s(n, rows(r)), _s(f" ({country_named(r['country'])})")] for n, r in names]
        return _sentence(_joined(each), _s(f" signed in {before}"))
    if len({r.get("userId") or r.get("user") for r in found}) != len(found):
        return ()  # one person in two countries: neither a count of people nor of sign-ins opens as many rows
    section = asked.section(table)
    at = section.columns.index("Seen before")
    values = {str(row[at]) for row in section.rows if str(row[at]).startswith("First time")}
    if first:
        values = {v for v in values if v == "First time for anyone here"}
    return _sentence(
        _s(_n(len(found), "person", "people"), Rows(table, {"Seen before": sorted(values)})), _s(f" signed in {before}")
    )


# -- MFA coverage -------------------------------------------------------------------------------------


def mfa(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """MFA coverage's own sentence, and how many of the accounts a password alone gets into were really signed in to
    that way in the last week. That is Sign-in activity's to say, so only to somebody who opens it."""
    answer = mfa_coverage(asked, snap)
    if answer is None or not answer.first or snap.as_of or not (asked.opens and asked.opens("sign-ins")):
        return answer
    status, gaps = signins.status(snap), asked.section(GAPS)
    open_ = {i for i, c in asked.report.facts["members"].items() if c.kind in OPEN}
    led = answer.first[0].text.startswith("A password alone")
    if not led or not status or not status.get("available") or status.get("truncated") or gaps is None:
        return answer
    read = snap.read_at("sign_ins", asked.report.generated_at)
    if asked.report.generated_at - read > timedelta(days=2):
        return answer
    alone = {
        r.get("userId")
        for r in snap.objects("sign_ins", "sign_in_account") or []
        if isinstance(r.get("singleFactor"), int) and r["singleFactor"] > 0
    } & open_
    if not alone:
        return answer
    gaps.who = [(PASSWORD_ONLY,) if k in alone else () for k in gaps.keys]
    *said, last = answer.first
    k, rows = len(alone), Rows(GAPS, who=(PASSWORD_ONLY,))
    if len(open_) == 1:
        more = [_s(", and "), _s("it", rows), _s(" was signed in to that way last week")]
    else:
        whom = "both" if k == len(open_) == 2 else f"all {k:,}" if k == len(open_) else _n(k)
        more = [_s(", and "), _s(whom, rows), _s(f" {verb(k, 'was', 'were')} signed in to that way last week")]
    return Answer((*said, Part(last.text.removesuffix("."), last.rows), *more, _s(".")), answer.then)


# -- Admins and roles ---------------------------------------------------------------------------------

PRIVILEGED, GLASS = "Privileged role holders", "Break-glass accounts"
GA = "Global Administrator"


def admins(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    roles, registered = asked.report.facts["roles"], asked.report.facts["registered"]
    table, who = asked.section(PRIVILEGED), People(asked, snap)
    then = _admins_since(asked, snap, who) if asked.old else ()
    holders = {i: p for i, p in roles.items() if p["type"] == "user" and p["privileged"] and p["enabled"] is not False}
    bare = {i: p for i, p in holders.items() if registered.get(i) is False}
    top = [i for i in table.keys if i in bare and bare[i]["global_admin"]]
    spare = [i for i in bare if i in who.emergency]
    lead = [i for i in top if i not in spare and i not in asked.decided]
    if lead:
        every = Rows(table.title, {"Roles": GA, "MFA set up": "No", table.flag_name: ["critical", "high"]})
        shown = lead if len(lead) <= FEW and who.named else top
        said = _which([(who.name(i, bare[i]["label"]), _row(table, i)) for i in shown], every, GA)
        n = len(shown)
        if said[0].text[:1].isdigit() or said[0].text.startswith("one "):
            return Answer(_sentence(said, _s(f" {verb(n, 'has', 'have')} no MFA")), then)
        if n == 1:
            return Answer(_sentence(said, _s(f", a {GA}, has no MFA")), then)
        return Answer(_sentence(said, _s(f" are {GA}s without MFA")), then)
    return Answer(_admins_well(asked, table, holders, registered, bare, spare, who), then)


def _admins_well(asked, table, holders, registered, bare, spare, who) -> tuple[Part, ...]:
    """When every admin has set up MFA, or all but an emergency account."""
    if not asked.whole or not holders or any(registered.get(i) is None for i in holders):
        return ()
    fine = [i for i in holders if i not in bare]
    if len(bare) > 1 or set(bare) - set(spare) or not fine:
        return ()
    listed = [i for i, row in zip(table.keys, table.rows, strict=True) if str(row[4]) == "Yes"]
    if len(listed) != len(fine):
        return ()  # a blocked account that holds a role is in the table too
    n = len(fine)
    rows = Rows(table.title, {"MFA set up": "Yes"})
    if not bare:
        whom = "the one person" if n == 1 else "both people" if n == 2 else f"all {n:,} people"
        return _sentence(_s(whom, rows), _s(f" with an admin role {verb(n, 'has', 'have')} set up MFA"))
    name = who.name(spare[0], bare[spare[0]]["label"]) or "one account"
    # Its own name says so already, when there is one.
    looks = "" if BREAK_GLASS_NAME.search(name) else ", which looks like the emergency account"
    return _sentence(
        _s("everyone with an admin role has set up MFA except "), _s(name, _row(table, spare[0])), _s(looks)
    )


def _standing(p: dict | None) -> set[str]:
    """The privileged roles somebody holds or can switch on, as the table names them. None of one they've switched on
    for a few hours, which comes and goes."""
    return {*p["privileged_roles"], *p["privileged_eligible_roles"]} if p else set()


def _admins_since(asked: Asked, snap: TenantSnapshot, who: People) -> tuple[Part, ...]:
    now, before = asked.report.facts["roles"], asked.old.facts.get("roles") or {}
    table, ours = asked.section(PRIVILEGED), snap.own_app_ids
    people = {
        i
        for i in now.keys() | before.keys()
        if (now.get(i) or before.get(i))["type"] == "user"
        and not any(p and p["activated"] for p in (now.get(i), before.get(i)))
    }
    top, new = [], []
    for i in table.keys:
        if i not in people or not (gained := _standing(now[i]) - _standing(before.get(i))):
            continue
        if GA in gained:
            top.append(i)
        elif not _standing(before.get(i)):
            new.append(i)
    apps = [
        i
        for i in table.keys
        if now[i]["type"] == "servicePrincipal"
        and now[i]["appId"] not in ours
        and _standing(now[i])
        and i not in before
    ]
    _follow(asked, _known_then(asked), {PRIVILEGED: {i: [BECAME_ADMIN] for i in (*top, *new, *apps)}})
    clauses = []

    def rows(*ids) -> list[tuple[str, Rows]]:
        return [(who.name(i, now[i]["label"]), _row(table, i)) for i in ids]

    few = who.named and len(top) <= FEW and len(new) <= FEW
    if few or not (top and new):
        for ids, what, whats in ((top, f"a {GA}", f"{GA}s"), (new, "an admin", "admins")):
            if not ids:
                continue
            said = _which(
                rows(*ids), Rows(table.title, {"Kind": _kinds(table, ids)}, moved=(BECAME_ADMIN,)), "person", "people"
            )
            role = _only_role(now[ids[0]]) if ids is new and len(ids) == 1 else ""
            became = f" {verb(len(ids), 'has', 'have')} become {role or (what if len(ids) == 1 else whats)}"
            clauses.append([*said, _s(became)])
    else:
        n = len(top) + len(new)
        every = Rows(table.title, {"Kind": _kinds(table, [*top, *new])}, moved=(BECAME_ADMIN,))
        clauses.append([_s(_n(n, "person", "people"), every), _s(" have become admins")])
    if apps and who.named and len(apps) == 1:
        clauses.append(
            [_s(f"“{now[apps[0]]['label']}”", _row(table, apps[0])), _s(", an app, has been given an admin role")]
        )
    # Whoever stopped has no row to open, so they're named or not mentioned.
    gone = [i for i in people if GA in _standing(before.get(i)) and GA not in _standing(now.get(i))]
    ended = [i for i in people if _standing(before.get(i)) and not _standing(now.get(i)) and i not in gone]
    for ids, what in ((gone, f"a {GA}"), (ended, "an admin")):
        names = sorted(who.name(i, before[i]["label"]) for i in ids)
        if len(names) == 1 and names[0]:
            clauses.append([_s(f"{names[0]} has stopped being {what}")])
    return _since(asked, clauses)


def _kinds(table: Section, ids: Iterable) -> list[str]:
    return sorted({str(row[1]) for k, row in zip(table.keys, table.rows, strict=True) if k in set(ids)})


def _only_role(p: dict) -> str:
    """ "an Exchange Administrator", when that's all of what someone was given."""
    held = _standing(p)
    if len(held) != 1 or "(" in (role := next(iter(held))) or not role.endswith("Administrator"):
        return ""
    return f"{'an' if role[0] in 'AEIOU' and not role.startswith('User') else 'a'} {role}"


# -- Conditional Access coverage ----------------------------------------------------------------------

POLICIES, ACCOUNTS = "Policies", "Coverage by account"
RECENT = 90  # days since a policy that's still off was switched off, for it to be news


def conditional_access(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    who, policies, accounts = People(asked, snap), asked.section(POLICIES), asked.section(ACCOUNTS)
    if asked.section("Security Defaults") is not None:
        if any(str(row[1]) == "On" for row in policies.rows) or not asked.whole:
            return None
        return Answer(
            _sentence(_s("Security Defaults is on: everyone has to set up MFA, and old ways of signing in are blocked"))
        )
    off = _switched_off(asked, snap, policies)
    then = _policies_since(asked, policies) if asked.old else ()
    return Answer(off or _covered(asked, accounts, policies, who), then)


def _switched_off(asked: Asked, snap: TenantSnapshot, policies: Section) -> tuple[Part, ...]:
    """The policy switched off latest that's still off. When and by whom can come from the audit log, which is Admin
    activity's, so ``happenings`` is told who's reading; for a copy that's sent it only looks at this report's own."""
    end = asked.report.generated_at
    opens = asked.opens or (lambda key: key == "conditional-access")
    found = [
        g
        for g in happenings.gaps(snap, opens, end - timedelta(days=RECENT), end)
        if g.on is None and g.name != happenings.DEFAULTS and g.off.earliest >= end - timedelta(days=RECENT)
    ]
    states = {str(row[0]): str(row[1]) for row in policies.rows}
    named = Counter(str(row[0]) for row in policies.rows)
    found = [g for g in found if named[g.name] == 1 and states[g.name] in ("Off", "Report-only")]
    if not found:
        return ()
    gap = max(found, key=lambda g: g.off.at)
    first, last = gap.off.earliest.date(), gap.off.latest.date()
    when = f"on {_on(last)}" if first == last else f"between {_between(first, last)}"
    what, so = (
        ("was switched off", "") if states[gap.name] == "Off" else ("was set to report-only", ", so it stops nobody")
    )
    name = _s(f"“{gap.name}”" if asked.matters else "one policy", Rows(POLICIES, {"Policy": gap.name}))
    return _sentence(name, _s(f" {what} {when}{so}"))


def _between(first: date, last: date) -> str:
    return (
        f"{first.day} and {day(last)}"
        if (first.year, first.month) == (last.year, last.month)
        else f"{day(first)} and {day(last)}"
    )


def _covered(asked: Asked, accounts: Section, policies: Section, who: People) -> tuple[Part, ...]:
    if not any(str(row[1]) == "On" for row in policies.rows) or not accounts.rows or not asked.whole:
        return ()
    legacy = [str(row[4]) == "Yes" for row in accounts.rows]
    if not any(legacy):
        return _sentence(_s("old ways of signing in, which can't ask for MFA, aren't blocked by any policy that's on"))
    left = [i for i, row in enumerate(accounts.rows) if str(row[3]) == "Nothing"]
    if any(not legacy[i] for i in range(len(legacy)) if i not in left):
        return ()
    skips = "can't sign in the old ways that skip it"
    if not left:
        return _sentence(_s(f"every account has to use MFA and {skips}"))
    names = [who.name(accounts.keys[i], str(accounts.rows[i][0])) for i in left]
    if len(left) > FEW or not all(names):
        return ()
    each = [[_s(n, _row(accounts, accounts.keys[i]))] for n, i in zip(names, left, strict=True)]
    return _sentence(_s("everyone except "), _joined(each), _s(f" has to use MFA and {skips}"))


def _policies_since(asked: Asked, policies: Section) -> tuple[Part, ...]:
    old = asked.then(POLICIES)
    before = dict(zip(old.keys, (str(r[1]) for r in old.rows), strict=False)) if old else {}
    now = dict(zip(policies.keys, (str(r[1]) for r in policies.rows), strict=True))
    on = [k for k, state in now.items() if state == "On" and before.get(k, "On") != "On"]
    added = [k for k, state in now.items() if state == "On" and k not in before]
    marks = {k: [SWITCHED_ON] for k in on} | {k: [ADDED] for k in added}
    _follow(asked, _known_then(asked), {POLICIES: marks})
    names = {k: str(r[0]) for k, r in zip(policies.keys, policies.rows, strict=True)}
    clauses = []
    for ids, mark, what in ((on, SWITCHED_ON, "switched on"), (added, ADDED, "added")):
        if ids:
            found = [(f"“{names[k]}”" if asked.matters and len(ids) == 1 else "", _row(policies, k)) for k in ids]
            said = _which(found, Rows(POLICIES, moved=(mark,)), "policy", "policies")
            clauses.append([*said, _s(f" {verb(len(ids), 'has', 'have')} been {what}")])
    return _since(asked, clauses)


# -- Conditional Access in practice -------------------------------------------------------------------


def ca_in_practice_(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """What would happen if a policy on trial were switched on: who it would stop, or that nobody would notice."""
    trying, stop = asked.section(ca_in_practice.TRYING), asked.section(ca_in_practice.WOULD_STOP)
    index, who = people_index(snap), People(asked, snap)
    # A past day's month is the one before it.
    when, all_of = (" in the month before",) * 2 if snap.as_of else (" last month", " all last month")
    stops = [row for row in trying.rows if str(row[1]) == ca_in_practice.STOPS]
    if stops:
        row = max(stops, key=lambda r: r[2])
        policy = str(row[0])
        listed = [r for r in stop.rows if str(r[1]) == policy]
        if len(listed) != row[2] or sum(str(r[0]) == policy for r in trying.rows) != 1:
            return None  # too many to list, or two policies of one name: no table opens as many as it says
        title = f"“{policy}”" if asked.matters else "a report-only policy"
        first = _s("switching on "), _s(title, Rows(trying.title, {"Policy": policy})), _s(" would have stopped ")
        uid = index.get(str(listed[0][0]).lower())
        if len(listed) == 1 and (name := who.name(uid, str(listed[0][0]))):
            whom = [
                _s(name, Rows(stop.title, {"Account": str(listed[0][0]), "Policy": policy})),
                _s(who.aside(uid) and f"{who.aside(uid)},"),
            ]
        else:
            whom = [_s(_n(len(listed), "person", "people"), Rows(stop.title, {"Policy": policy}))]
        return Answer(_sentence(*first, whom, _s(when)))
    quiet = [str(row[0]) for row in trying.rows if str(row[1]) == ca_in_practice.UNNOTICED]
    if quiet and asked.whole and not asked.report.notes:
        rows = Rows(trying.title, {ca_in_practice.VERDICT: ca_in_practice.UNNOTICED})
        found = [(f"“{q}”" if asked.matters and len(quiet) == 1 else "", rows) for q in quiet]
        said = _which(found, rows, "report-only policy", "report-only policies")
        return Answer(_sentence(said, _s(f" could have been on{all_of} without anyone noticing")))
    return None


# -- Accounts nobody uses -----------------------------------------------------------------------------


def inactive(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts, who = asked.report.facts, People(asked, snap)
    members, guests = asked.section("Inactive members"), asked.section("Inactive guests")
    if not facts["activity"] or members is None or guests is None:
        return None
    held = [
        (table, k)
        for table in (members, guests)
        for k, flag in zip(table.keys, table.flags, strict=True)
        if flag == "high"
    ]
    lead = [(t, k) for t, k in held if k not in asked.decided and k not in who.emergency]
    then = _inactive_since(asked, members, guests, who, [k for _, k in lead]) if asked.old else ()
    if lead:
        if who.named and len(lead) <= FEW:
            names = [[_s(who.name(k, _row_name(t, k)), _row(t, k))] for t, k in lead]
            n = len(lead)
            has = verb(n, "holds an admin role and hasn't", "hold admin roles and haven't")
            return Answer(_sentence(_joined(names), _s(f" {has} signed in for 90 days or more")), then)
        rows = tuple(Rows(t.title, {t.flag_name: "high"}) for t in (members, guests) if "high" in t.flags)
        n = len(held)
        said = Part(_n(n, "account"), rows)
        has = verb(n, "holds an admin role and hasn't", "hold admin roles and haven't")
        return Answer(_sentence(said, _s(f" {has} been used for 90 days or more")), then)
    if asked.whole and not members.rows and not guests.rows and sum(facts["accounts"].values()) > 1:
        return Answer(
            _sentence(_s("every account people can sign in to is new or has been used in the last 90 days")), then
        )
    return Answer((), then)


def _row_name(section: Section, key) -> str:
    return str(section.rows[section.keys.index(key)][0])


def _inactive_since(asked: Asked, members: Section, guests: Section, who: People, named: list) -> tuple[Part, ...]:
    """``named`` is who the first sentence has just been about."""
    before = asked.old.facts.get("accounts") or {}
    _follow(asked, set(before))
    tables = [t for t in (members, guests) if _with(t, NEW_HERE)]
    more = [(t, k) for t in tables for k in _keyed(t, NEW_HERE)]
    if {k for _, k in more} <= who.emergency | set(named):
        more = []
    clauses = []
    if more:
        if who.named and len(more) == 1:
            t, k = more[0]
            said = [_s(who.name(k, _row_name(t, k)), _row(t, k))]
        else:
            rows = tuple(Rows(t.title, moved=(NEW_HERE,)) for t in tables)
            said = [Part(_n(len(more), "more account"), rows)]
        clauses.append([*said, _s(f" {verb(len(more), 'has', 'have')} reached 90 days without a sign-in")])
    now = {k for t in (members, guests) for k in t.keys}
    allowed = asked.report.facts["accounts"]
    was = {k for s in asked.old.sections[:2] for k in s.keys}
    back = [n for k in was - now if allowed.get(k) and (n := who.name(k))]
    if len(back) == 1:
        clauses.append([_s(f"{back[0]} is in use again")])
    if not more:
        return _since(asked, clauses)
    # The date goes first here: "without a sign-in since 24 November" would say something else.
    return _sentence(_s(f"since {day(asked.since)}, "), _joined(clauses))


# -- Risky users --------------------------------------------------------------------------------------


def risky(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    said, live = _at_risk(asked, snap)
    return Answer(said, _risky_since(asked, live, bool(said)) if asked.old else ())


def _at_risk(asked: Asked, snap: TenantSnapshot) -> tuple[tuple[Part, ...], list]:
    """Who is at risk and why, and which of them matter most. Why comes from Risk detections, and who has no MFA from
    MFA coverage."""
    table, who = asked.section(risky_users.AT_RISK), People(asked, snap)
    live = [k for k, row in zip(table.keys, table.rows, strict=True) if str(row[5]) != "Yes"]
    if not live:
        clear = asked.whole and not table.rows and not asked.report.notes
        return _sentence(_s("Microsoft doesn't rate any account here as at risk")) if clear else (), live
    lead = [k for k in live if k not in asked.decided]
    if not lead:
        return (), live
    bare = set()
    if asked.opens and asked.opens("mfa"):
        registration = Registration(snap)
        bare = {k for k in live if registration.registered(k) is False}
    if len(live) == 1:
        k = live[0]
        name, why = who.name(k, _row_name(table, k)), _why(asked, snap, k)
        what = who.aside(k)
        if k in bare:
            what += (
                " and has no MFA" if who.marks.get(k) == HAS_LEFT else " with no MFA" if what else ", who has no MFA"
            )
        what = what and f"{what},"
        what = f"{what} is at risk{why}"
        return _sentence(_s(name or "one account", _row(table, k)), _s(what)), live
    marks = {k: [*([who.marks[k]] if k in who.marks else []), *([NO_MFA] if k in bare else [])] for k in lead}
    # As anywhere else, a mark on half the rows or more picks nobody out.
    held = Counter(v for found in marks.values() for v in found)
    marks = {k: tuple(v for v in found if 2 * held[v] < len(table.rows)) for k, found in marks.items()}
    clauses = []
    if any(marks.values()):
        table.who = [marks.get(k, ()) for k in table.keys]
        for value, one, many in (
            (GLOBAL_ADMIN, "is a Global Administrator", "are Global Administrators"),
            (HAS_LEFT, "belongs to someone who has left", "belong to people who have left"),
            (NO_MFA, "has no MFA", "have no MFA"),
        ):
            if found := [k for k in table.keys if value in marks.get(k, ())]:
                n = len(found)
                clauses.append([_s(_n(n), Rows(table.title, who=(value,))), _s(f" {verb(n, one, many)}")])
    if clauses:
        every = Rows(table.title, {"Account deleted": "No"})
        return _sentence(
            _s("of "), _s(f"the {len(live)} accounts", every), _s(" at risk, "), _joined(clauses[:2])
        ), live
    if who.named and len(lead) <= FEW:
        names = [[_s(who.name(k, _row_name(table, k)), _row(table, k)), _s(_why(asked, snap, k))] for k in lead]
        return _sentence(_s("at risk now: "), _joined(names)), live
    return (), live


# Why, after "is at risk". A kind that isn't here gives no reason: Microsoft's name for it would be no help.
WHY = {
    "leakedCredentials": "their password has leaked",
    "passwordSpray": "their password was guessed",
    "anonymizedIPAddress": "someone signed in from a hidden address",
    "attackerinTheMiddle": "they signed in through an attacker's page",
    "unfamiliarFeatures": "a sign-in came from an unfamiliar place or device",
    "unlikelyTravel": "sign-ins came from places too far apart to travel between",
    "impossibleTravel": "sign-ins came from places too far apart to travel between",
    "anomalousToken": "a sign-in may have been stolen",
    "maliciousIPAddress": "a sign-in came from an address attackers use",
    "userReportedSuspiciousActivity": "they reported an MFA request they didn't make",
    "suspiciousInboxForwarding": "their mail was set to forward somewhere suspicious",
}


def _why(asked: Asked, snap: TenantSnapshot, uid: str) -> str:
    """The newest open detection behind it, for a reader who opens Risk detections."""
    if not (asked.opens and asked.opens("risk-detections")):
        return ""
    found = [
        r
        for r in snap.objects("risk_detections", "risk_detection") or []
        if isinstance(r, dict) and r.get("userId") == uid and risk_detections.is_open(r) and r.get("kind") in WHY
    ]
    if not found:
        return ""
    return f" ({WHY[max(found, key=lambda r: (ip.severity(r) == 'high', str(r.get('detected') or '')))['kind']]})"


def _risky_since(asked: Asked, live: list, said: bool) -> tuple[Part, ...]:
    table, resolved = asked.section(risky_users.AT_RISK), asked.section(risky_users.RESOLVED)
    _follow(asked, _known_then(asked))
    clauses = []
    new, rows = _keyed(table, NEW, NEW_HERE), Rows(table.title, moved=(NEW, NEW_HERE))
    if new and set(new) <= set(live):
        n = len(new)
        if said and n == len(live):
            whom = "that" if n == 1 else "both" if n == 2 else f"all {n:,}"
            clauses.append([_s(whom, rows), _s(f" {verb(n, 'is', 'are')} new")])
        else:
            clauses.append([_s(_n(n, "account"), rows), _s(f" {verb(n, 'has', 'have')} been marked at risk")])
    old = asked.then(risky_users.AT_RISK)
    was = set(old.keys) if old else set()
    if asked.whole and len(set(resolved.keys)) == len(resolved.rows):
        resolved.moved = [(CLEARED,) if k in was else () for k in resolved.keys]
        resolved.since = f"{asked.since.day} {asked.since:%b}"
        if n := _with(resolved, CLEARED):
            words = _n(n) if clauses else _n(n, "account")
            clauses.append(
                [_s(words, Rows(resolved.title, moved=(CLEARED,))), _s(f" {verb(n, 'has', 'have')} been cleared")]
            )
    return _since(asked, clauses)


# -- Passwords and sign-in methods --------------------------------------------------------------------


def methods(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, who = asked.section(auth_methods.PEOPLE), People(asked, snap)
    if table is None or not table.rows:
        return None
    strongest = {k: str(row[3]) for k, row in zip(table.keys, table.rows, strict=True)}
    admin = [k for k, row in zip(table.keys, table.rows, strict=True) if str(row[1]) == "Yes"]
    then = _methods_since(asked, table, strongest) if asked.old else ()
    phone = [k for k in admin if strongest[k] == auth_methods.PHONE]
    if lead := [k for k in phone if k not in asked.decided]:
        shown = lead if who.named and len(lead) <= FEW else phone
        every = Rows(table.title, {"Admin": "Yes", "Strongest method": auth_methods.PHONE})
        found = [(who.name(k, _row_name(table, k)), _row(table, k)) for k in shown]
        said = _which(found, every, "admin")
        n = len(shown)
        named = len(said) > 1 or said[0].text == found[0][0]
        role = (
            (", an admin, has" if n == 1 else ", all admins, have" if n > 2 else ", both admins, have")
            if named
            else f" {verb(n, 'has', 'have')}"
        )
        return Answer(_sentence(said, _s(f"{role} only a phone to prove who they are")), then)
    if asked.whole and admin and all(strongest[k] == auth_methods.PHISHING_RESISTANT for k in admin):
        n = len(admin)
        whom = "the one admin has" if n == 1 else "both admins have" if n == 2 else f"all {n} admins have"
        a, _, b = whom.rpartition(" ")
        return Answer(
            _sentence(_s(a, Rows(table.title, {"Admin": "Yes"})), _s(f" {b} a passkey, security key or the like")), then
        )
    return Answer((), then)


def _methods_since(asked: Asked, table: Section, now: dict[str, str]) -> tuple[Part, ...]:
    old, best = asked.then(auth_methods.PEOPLE), auth_methods.PHISHING_RESISTANT
    before = dict(zip(old.keys, (str(r[3]) for r in old.rows), strict=False)) if old else {}
    known = lambda v: v not in (None, auth_methods.UNKNOWN)  # noqa: E731
    gained = {k for k, v in now.items() if v == best and known(before.get(k)) and before[k] != best}
    lost = {k for k, v in now.items() if before.get(k) == best and known(v) and v != best}
    no_longer = "No longer has a passkey or security key"
    marks = {k: [STRONGER] for k in gained} | {k: [no_longer] for k in lost}
    _follow(asked, _known_then(asked), {table.title: marks})
    clauses = []
    if n := len(lost):
        rows = Rows(table.title, moved=(no_longer,))
        clauses.append(
            [_s(_n(n, "person", "people"), rows), _s(f" {verb(n, 'has', 'have')} lost their passkey or security key")]
        )
    if n := len(gained):
        rows = Rows(table.title, moved=(STRONGER,))
        clauses.append(
            [_s(_n(n, "person", "people"), rows), _s(f" {verb(n, 'has', 'have')} added a passkey or security key")]
        )
    return _since(asked, clauses)


# -- Routes to admin ----------------------------------------------------------------------------------

HOW = {
    routes_to_admin.CONTROLLED[0]: "a group they control",
    routes_to_admin.CONTROLLED[1]: "an app they control",
}


def routes(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Who could reach the most without anyone agreeing to it. Somebody who switches a role on is what PIM is for."""
    people, apps, who = asked.section(routes_to_admin.PEOPLE), asked.section(routes_to_admin.APPS), People(asked, snap)
    then: tuple[Part, ...] = ()
    if asked.old and not asked.report.gaps and not asked.old.gaps:
        if new := _arrived(asked, people.title):
            rows = Rows(people.title, moved=(NEW_HERE,))
            said = _which(
                [(who.name(k, _row_name(people, k)), _row(people, k)) for k in new[:1]]
                if len(new) == 1
                else [("", rows)] * len(new),
                rows,
                "person",
                "people",
            )
            then = _since(asked, [[*said, _s(f" {verb(len(new), 'has', 'have')} gained a route to admin rights")]])
    for k, row, flag in zip(people.keys, people.rows, people.flags, strict=True):
        through = [r for r in getattr(row[3], "parts", (str(row[3]),)) if r in HOW]
        if flag not in ("high", "medium") or not through or k in asked.decided or "blocked" in str(row[1]):
            continue
        what = "full control" if str(row[2]) == routes_to_admin.FULL else "admin rights"
        name = who.name(k, _row_name(people, k)) or "somebody"
        return Answer(
            _sentence(_s(name, _row(people, k)), _s(f" could give themselves {what} through {HOW[through[0]]}")), then
        )
    for k, row, flag in zip(apps.keys, apps.rows, apps.flags, strict=True):
        if flag == "medium" and str(row[4]) == "Nobody" and str(row[3]) == "This client":
            title = (
                f"“{row[0]}”, an app nobody here looks after," if asked.matters else "an app nobody here looks after"
            )
            return Answer(_sentence(_s(title, _row(apps, k)), _s(" could give anyone admin rights")), then)
    if not people.rows and not apps.rows and asked.whole and not asked.report.gaps and _all_of_it(asked):
        return Answer(_sentence(_s("no group, app or role was found that lets anyone make themselves an admin")), then)
    return Answer((), then)


# -- Intune admins ------------------------------------------------------------------------------------


def intune(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Only those with one of Intune's own roles: Admins and roles speaks for the rest."""
    table, who = asked.section(intune_admins.PEOPLE), People(asked, snap)
    then: tuple[Part, ...] = ()
    own = [i for i, row in enumerate(table.rows) if str(row[2]) == "Intune"]

    def called(rows: list[int]) -> list[tuple[str, Rows]]:
        found = {}
        for i in rows:
            label = str(table.rows[i][0])
            found[table.people[i]] = (
                who.name(table.people[i], label),
                Rows(table.title, {"Account": label, "From": "Intune"}),
            )
        return list(found.values())

    if asked.old:
        _follow(asked, _known_then(asked))
        new = [i for i in own if table.moved and NEW in table.moved[i]]
        held = {str(k).partition("|")[0] for k in _known_then(asked)}
        new = [i for i in new if table.people[i] not in held]
        found = called(new)
        if found and len(found) <= FEW and all(n for n, _ in found):
            said = _joined([[_s(n, rows)] for n, rows in found])
            then = _since(asked, [[*said, _s(f" {verb(len(found), 'has', 'have')} been able to manage devices")]])
    bare = called([i for i in own if str(table.rows[i][5]) == "No" and table.flags[i] == "high"])
    if bare and len(bare) <= FEW and all(n for n, _ in bare):
        said = _joined([[_s(n, rows)] for n, rows in bare])
        return Answer(_sentence(said, _s(f" can manage devices and {verb(len(bare), 'has', 'have')} no MFA")), then)
    live = [row for row, flag in zip(table.rows, table.flags, strict=True) if flag != "low"]
    if asked.whole and live and not asked.report.notes and all(str(row[5]) == "Yes" for row in live):
        return Answer(_sentence(_s("everyone who can manage devices has set up MFA")), then)
    return Answer((), then)


# -- Administrative units -----------------------------------------------------------------------------


def units(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, who = asked.section(admin_units.ADMINS), People(asked, snap)
    if table is None or not asked.old:
        return None
    _follow(asked, _known_then(asked))
    if not (new := _keyed(table, NEW)):
        return None
    if len(new) == 1:
        at = table.keys.index(new[0])
        row = table.rows[at]
        if name := who.name(table.people[at], str(row[0])):
            rows = Rows(table.title, {"Account": str(row[0]), "Role": str(row[2]), "Unit": str(row[3])}, moved=(NEW,))
            return Answer((), _since(asked, [[_s(name, rows), _s(f" has been made an admin of {row[3]}")]]))
    rows = Rows(table.title, moved=(NEW,))
    n = len(new)
    return Answer(
        (), _since(asked, [[_s(_n(n, "admin role"), rows), _s(f" {verb(n, 'has', 'have')} been given over a unit")]])
    )


# -- PIM role activations -----------------------------------------------------------------------------

OFTEN = 3  # times in 30 days


def activations(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Who switches Global Administrator on most, when it's often enough to wonder whether they need all of it."""
    table, who = asked.section("Completed activations"), People(asked, snap)
    if not table.rows or not who.named or any("gaps" in note for note in asked.report.notes):
        return None  # with some of them missing, somebody else may have done it more
    today = asked.report.generated_at.date()
    recent = Counter(
        str(row[1])
        for row in table.rows
        if str(row[2]) == GA and (at := parse_ts(str(row[0]))) and 0 <= (today - at.date()).days <= 30
    )
    if not recent:
        return None
    (label, n), *rest = recent.most_common(2)
    if n < OFTEN or (rest and rest[0][1] == n):
        return None
    name = who.name(people_index(snap).get(label.lower()), label)
    rows = Rows(table.title, {"Account": label, "Admin role": GA}, age=("When (UTC)", "lt30"))
    return Answer(
        _sentence(
            _s(name),
            _s(f" has switched on {GA} "),
            _s(f"{n} times", rows),
            _s(" in the last 30 days, more than anyone"),
        )
    )


# -- Trusted organisations ----------------------------------------------------------------------------


def trusted(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Organisations given settings of their own. Microsoft gives only an ID for each, so they're counted."""
    table = asked.section(trusted_access.PARTNERS)
    if table is None or not asked.old:
        return None
    _follow(asked, _known_then(asked))
    if not (n := _with(table, NEW)):
        return None
    rows = Rows(table.title, moved=(NEW,))
    return Answer(
        (),
        _since(
            asked,
            [
                [
                    _s(_n(n, "organisation"), rows),
                    _s(f" {verb(n, 'has', 'have')} been given access settings of {verb(n, 'its', 'their')} own"),
                ]
            ],
        ),
    )


# -- New starters and leavers -------------------------------------------------------------------------

# What somebody "was added on 17 October and" still needs, by the checklist's name for it.
LEFT_TO_DO = {
    "Second factor": "still hasn't set up MFA",
    "Licence": "still needs the licence sorting out",
    "Teams and groups": "still isn't in all the teams and groups they need",
    "Device": "still has no device",
    "First sign-in": "still hasn't signed in",
}


def starters(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts, who = asked.report.facts, People(asked, snap)
    table = asked.section(new_starters.PEOPLE)
    late = [
        (uid, label, made, [LEFT_TO_DO[a] for a in areas if a in LEFT_TO_DO])
        for uid, label, made, areas in facts["waiting"]
        if made and (facts["read"] - made).days > 7
    ]
    order = {k: i for i, k in enumerate(table.keys)}
    late = [x for x in late if x[3] and x[0] not in who.emergency]
    if late:
        flag = lambda x: {"high": 0, "medium": 1}.get(table.flags[order[x[0]]], 2)  # noqa: E731
        uid, label, made, areas = min(late, key=lambda x: (flag(x), x[2]))
        name = who.name(uid, label) or "one new starter"
        return Answer(_sentence(_s(name, _row(table, uid)), _s(f" was added on {_on(made)} and {areas[0]}")))
    here = {s: n for s, n in facts["statuses"].items() if s != new_starters.OUTSIDE}
    if asked.whole and facts["whole"] and _all_of_it(asked) and set(here) == {new_starters.READY}:
        n = sum(here.values())
        whom = "the one new starter" if n == 1 else "both new starters" if n == 2 else f"all {n} new starters"
        rows = Rows(table.title, {"Status": new_starters.READY})
        return Answer(_sentence(_s(whom, rows), _s(f" {verb(n, 'is', 'are')} fully set up")))
    return None


STILL = {
    "Licence": "a licence",
    "Forwarding": "mail being forwarded",
    "Mailbox access": "access to other people's mailboxes",
    "Phone": "a phone or tablet",
    "Shared files": "files shared with others",
    "Device": "a device",
    "Group owner": "a group nobody else looks after",
    "List owner": "an email list nobody else looks after",
    "Admin role": "an admin role",
    "Azure role": "a role in Azure",
}


def left(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """What the first leaver on the list still has, rather than only who. The table is worst first."""
    still, items, closed = (asked.section(t) for t in (leavers.OPEN, leavers.ITEMS, leavers.CLOSED))
    who, then = People(asked, snap), ()
    if done := _arrived(asked, closed.title, CLOSED, was_in=still.title) if asked.old else []:
        n = len(done)
        then = _since(
            asked,
            [
                [
                    _s(_n(n, "leaver"), Rows(closed.title, moved=(CLOSED,))),
                    _s(f" {verb(n, 'has', 'have')} been fully closed"),
                ]
            ],
        )
    if still.rows:
        label = str(still.rows[0][0])
        flagged = {str(r[1]): None for r, f in zip(items.rows, items.flags, strict=True) if str(r[0]) == label and f}
        areas = [STILL[a] for a in flagged if a in STILL][:FEW]
        name = who.name(still.keys[0], label) or "one leaver"
        if not areas:
            return Answer((), then)
        rows = Rows(still.title, {"Account": label})
        return Answer(_sentence(_s(name, rows), _s(" still has "), _joined([[_s(a)] for a in areas])), then)
    sure = asked.whole and _all_of_it(asked) and asked.report.tiles[0].value != leavers.NOT_KNOWN
    if sure and closed.rows:
        n = len(closed.rows)
        whom = "the one leaver" if n == 1 else "both leavers" if n == 2 else f"all {n} leavers"
        return Answer(_sentence(_s(whom, Rows(closed.title)), _s(f" {verb(n, 'is', 'are')} fully closed")), then)
    return Answer((), then)


# -- People from outside ------------------------------------------------------------------------------

GUEST_ACCOUNTS = "Guest accounts"


def guests(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, who = asked.section(GUEST_ACCOUNTS), People(asked, snap)
    if table is None or not table.rows:
        return None
    then: tuple[Part, ...] = ()
    if asked.old:
        _follow(asked, _known_then(asked))
        if n := _with(table, NEW):
            then = _since(
                asked,
                [[_s(_n(n, "guest"), Rows(table.title, moved=(NEW,))), _s(f" {verb(n, 'has', 'have')} been added")]],
            )
    waiting = [k for k, row in zip(table.keys, table.rows, strict=True) if str(row[5]) == "Not accepted"]
    if lead := [k for k in waiting if k not in asked.decided]:
        rows = Rows(table.title, {"Invitation": "Not accepted"})
        if len(waiting) == 1:
            row = table.rows[table.keys.index(lead[0])]
            made = parse_ts(str(row[4]))
            when = f" in {made:%B %Y}" if made else ""
            name = who.name(lead[0], str(row[0])) or "one guest"
            return Answer(_sentence(_s(name, rows), _s(f" was invited{when} and hasn't accepted")), then)
        return Answer(
            _sentence(
                _s(f"{_n(len(waiting))} of the {len(table.rows):,} guests", rows), _s(" never accepted the invitation")
            ),
            then,
        )
    if asked.whole and "low" not in table.flags and not any(str(row[6]) == "Unknown" for row in table.rows):
        n = len(table.rows)
        whom = "the one guest" if n == 1 else "both guests" if n == 2 else f"all {n:,} guests"
        return Answer(
            _sentence(
                _s(whom, Rows(table.title)), _s(" accepted the invitation and signed in within the last 90 days")
            ),
            then,
        )
    return Answer((), then)


def outside(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """An organisation whose accounts have gone quiet, and what it can still open."""
    table = asked.section(outside_organisations.ORGANISATIONS)
    named = asked.matters is not None
    for row in table.rows:
        name, status, last = str(row[0]), str(row[6]), parse_ts(str(row[5]))
        if status != outside_organisations.IDLE or name == outside_organisations.UNKNOWN:
            continue
        ways = [OPENS[w] for w in getattr(row[2], "parts", (str(row[2]),)) if w in OPENS]
        seen = f"has signed in since {day(last.date())}" if last else "has ever signed in"
        if last and last.year != asked.report.generated_at.year:
            seen += f" {last.year}"
        end = _s(f" {seen}, and they can still reach ") if ways else _s(f" {seen}, and the accounts are still here")
        whose = _s(name if named else "one organisation", Rows(table.title, {"Organisation": name}))
        return Answer(_sentence(_s("nobody from "), whose, end, _joined([[_s(w)] for w in ways[:FEW]]) if ways else []))
    return None


OPENS = {
    outside_organisations.ROLE: "an admin role",
    outside_organisations.AZURE: "Azure",
    outside_organisations.FILES: "files",
    outside_organisations.SITES: "SharePoint sites",
    outside_organisations.GROUPS: "teams or groups",
    outside_organisations.CHANNELS: "shared channels",
}


# -- Deleted, reviewed, synced ------------------------------------------------------------------------


def deleted(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """What goes for good next, a team or a licensed person before anything else."""
    found = []
    for title in (deleted_items.USERS, deleted_items.GROUPS):
        table = asked.section(title)
        for row, flag in zip(table.rows, table.flags, strict=True) if table else ():
            goes = table.columns.index("Deleted for good on")
            if row[-1] == deleted_items.SOON and (at := parse_ts(str(row[goes]))) and str(row[0]) not in ("", "None"):
                found.append((flag != "medium", at, table, row))
    if not found:
        return None
    first = min(found, key=lambda f: f[:2])
    _, at, table, row = first
    second = table.columns[1]
    kind = str(row[1 if table.title == deleted_items.GROUPS else 2]).lower()
    word = {"team": "a team", "member": "", "guest": "a guest"}.get(kind, "a group" if "group" in kind else "")
    rows = Rows(
        table.title,
        {
            "Name": str(row[0]),
            second: str(row[1]),
            "Deleted for good on": str(row[table.columns.index("Deleted for good on")]),
        },
    )
    if not asked.matters:
        name, about = word or "one account", ""
    else:
        name, about = str(row[0]), f", {word}," if word else ""
    return Answer(_sentence(_s(name, rows), _s(f"{about} can't be restored after {day(at.date())}")))


def reviews(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(access_reviews.REVIEWS)
    ignored = [str(row[0]) for row, flag in zip(table.rows, table.flags, strict=True) if flag == "medium"]
    if not ignored:
        return None
    if len(ignored) == 1:
        name = _s(f"“{ignored[0]}”" if asked.matters else "one review", Rows(table.title, {"Review": ignored[0]}))
        return Answer(_sentence(_s("few or no decisions were made in the last round of "), name))
    rows = Rows(table.title, {table.flag_name: "medium"})
    return Answer(_sentence(_s(_n(len(ignored), "review"), rows), _s(" had few or no decisions in the last round")))


def hybrid(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    from .. import hybrid as sync

    status, now = sync.sync_status(snap), asked.report.generated_at
    if not status or not status.get("enabled"):
        return None
    read, last = sync.read_at(snap, now), parse_ts(status.get("lastSyncDateTime"))
    admins_ = asked.section("Synced admin accounts")
    rows = Rows("Sync status", {"Setting": "Directory sync runs"})
    if sync.sync_problem(status, read, now):
        if not last:
            return None
        late = f" haven't reached Microsoft 365 since {day(last.date())}"
        return Answer(_sentence(_s("changes made on the client's own servers", rows), _s(late)))
    passwords = status.get("passwordSyncChecked") and not sync.password_sync_problem(status, read, now)
    if asked.whole and sync.read_lately(read, now) and passwords and admins_ is not None and not admins_.rows:
        return Answer(
            _sentence(
                _s("accounts and passwords are syncing, and no admin account comes from the client's own servers")
            )
        )
    return None


# -- Legacy sign-ins ----------------------------------------------------------------------------------


def legacy(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Who still signs in with something that can't ask for MFA, and whether they matter."""
    table, who, index = asked.section(mail_reports.LEGACY_ROWS.table), People(asked, snap), people_index(snap)
    if table is None:
        return None
    then: tuple[Part, ...] = ()
    ok = [i for i, row in enumerate(table.rows) if row[2]]
    using = list(dict.fromkeys(str(table.rows[i][0]) for i in ok))
    if (old := asked.then(table.title)) and who.named:
        was = {str(row[0]) for row in old.rows if row[2]}
        stopped = sorted(n for u in was - set(using) if (n := who.name(index.get(u.lower()), u)))
        if len(stopped) == 1:
            then = _since(asked, [[_s(f"{stopped[0]} has stopped signing in the old way")]])
    if not using:
        if not asked.whole:
            return Answer((), then)
        return Answer(_sentence(_s("nobody has signed in with an old mail protocol in the last 30 days")), then)
    top = [u for u in using if who.marks.get(index.get(u.lower())) == GLOBAL_ADMIN]
    mail_only = all(str(table.rows[i][1]) == "Authenticated SMTP" for i in ok)
    if len(using) == 1:
        name = who.name(index.get(using[0].lower()), using[0]) or "one account"
        aside = who.aside(index.get(using[0].lower()))
        what = (
            f"{aside and ','} has signed in the old way that can't ask for MFA in the last 30 days"
            f"{', to send mail' if mail_only else ''}"
        )
        rows = Rows(table.title, {"Account": using[0]}, flagged=True)
        return Answer(_sentence(_s("only "), _s(name, rows), _s(f"{aside}{what}")), then)
    if top and 2 * len(top) < len(using) and len(top) <= FEW:
        every = Rows(table.title, flagged=True)
        if len(ok) != len(using):
            return Answer((), then)
        names = [[_s(who.name(index[u.lower()], u), Rows(table.title, {"Account": u}, flagged=True))] for u in top]
        n = len(top)
        said = _s(f" {verb(n, 'is a Global Administrator', 'are Global Administrators')}")
        return Answer(
            _sentence(
                _s("of "),
                _s(f"the {len(using)} accounts", every),
                _s(" that signed in the old way that can't ask for MFA in the last 30 days, "),
                _joined(names),
                said,
            ),
            then,
        )
    return Answer((), then)


# -- All users ----------------------------------------------------------------------------------------


def everyone(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    every, managers, who = asked.section(all_users.EVERY), asked.section(all_users.MANAGERS), People(asked, snap)
    then = _everyone_since(asked, every, who) if asked.old else ()
    gone = [i for i, row in enumerate(managers.rows) if str(row[2]) == all_users.BLOCKED]
    lead = []
    for i in gone:
        team = [
            k
            for k, row, flag in zip(every.keys, every.rows, every.flags, strict=True)
            if flag == "medium" and str(row[6]) == str(managers.rows[i][1])
        ]
        if team and not set(team) <= set(asked.decided):
            lead.append((i, team))
    if len(lead) == 1:
        i, team = lead[0]
        name = who.name(managers.keys[i], str(managers.rows[i][0])) or "one blocked account"
        rows = _row(managers, managers.keys[i])
        if len(team) == 1 and (person := who.name(team[0])):
            return Answer(
                _sentence(
                    _s(name, rows),
                    _s(" is blocked, and "),
                    _s(person, _row(every, team[0])),
                    _s(" still reports to them"),
                ),
                then,
            )
        reports = Rows(every.title, {"Manager": str(managers.rows[i][1])}, flagged=True)
        if who.named and len(team) > 1:
            return Answer(
                _sentence(
                    _s(name, rows),
                    _s(" is blocked, and "),
                    _s(_n(len(team), "person", "people"), reports),
                    _s(" still report to them"),
                ),
                then,
            )
        return Answer(_sentence(_s(name, rows), _s(" is still somebody's manager")), then)
    if lead:
        rows = Rows(managers.title, {"Sign-in": all_users.BLOCKED})
        return Answer(_sentence(_s(_n(len(gone), "blocked account"), rows), _s(" are still somebody's manager")), then)
    return Answer((), then)


def _everyone_since(asked: Asked, every: Section, who: People) -> tuple[Part, ...]:
    now, before = asked.report.facts["accounts"], asked.old.facts.get("accounts") or {}
    blocked = {k for k, a in now.items() if k in before and before[k]["allowed"] and not a["allowed"]}
    _follow(asked, set(before), {every.title: {k: [BLOCKED] for k in blocked}})
    clauses = []
    for mark, ids, what in (
        (NEW, _keyed(every, NEW), "been added"),
        (BLOCKED, _keyed(every, BLOCKED), "been blocked"),
    ):
        if not ids:
            continue
        found = [(who.name(k, _row_name(every, k)) if len(ids) == 1 else "", _row(every, k)) for k in ids]
        said = _which(found, Rows(every.title, moved=(mark,)), "account")
        clauses.append([*said, _s(f" {verb(len(ids), 'has', 'have')} {what}")])
    return _since(asked, clauses)


# -- People to look at first --------------------------------------------------------------------------


def first(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """The person at the top, and the first of the reasons the table gives. The table only holds reasons from reports
    the reader can open."""
    table, who = asked.section(people_first.PEOPLE), People(asked, snap)
    then: tuple[Part, ...] = ()
    if asked.old and not asked.report.gaps and not asked.old.gaps:
        if n := len(new := _arrived(asked, table.title)):
            rows = Rows(table.title, moved=(NEW_HERE,))
            found = [(who.name(k, _row_name(table, k)) if n == 1 else "", rows) for k in new]
            joined = [*_which(found, rows, "person", "people"), _s(f" {verb(n, 'has', 'have')} joined this list")]
            then = _since(asked, [joined])
    if not table.rows:
        sure = asked.whole and not asked.report.gaps and _all_of_it(asked)
        return Answer(_sentence(_s("nobody's account stands out in what was looked at")) if sure else (), then)
    row, name = table.rows[0], who.name(table.keys[0], _row_name(table, table.keys[0]))
    if str(row[3]) != people_first.NOW or not name:
        return Answer((), then)
    for start, said in REASONS:
        if str(row[4]).startswith(start):
            return Answer(_sentence(_s("start with "), _s(name, _row(table, table.keys[0])), _s(f": {said}")), then)
    return Answer((), then)


# How each reason that something is wrong now begins, and what a sentence says of it.
REASONS = (
    ("An admin confirmed", "an admin has confirmed someone else had the account"),
    ("Microsoft thinks", "Microsoft thinks someone else may be using the account"),
    ("Sends a copy of every email outside", "a copy of every email they get is sent outside"),
    ("Sends every email outside", "every email they get is sent outside"),
    ("Set to send", "their mail is set to be sent outside, though it's being stopped"),
    ("An inbox rule sends mail outside", "an inbox rule sends their mail outside"),
    ("Clicked", "they may have gone on to a dangerous website"),
)


# -- Azure --------------------------------------------------------------------------------------------


def azure(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(azure_security.REACH)
    then: tuple[Part, ...] = ()
    risky_ = [i for i, row in enumerate(table.rows) if str(row[3]) in azure_security.RISKY]
    if asked.old:
        _follow(asked, _known_then(asked))
        if table.moved:
            new = [i for i in risky_ if NEW in table.moved[i]]
            n = len(new)
            if n:
                rows = Rows(table.title, {"Anyone can reach": list(azure_security.RISKY)}, moved=(NEW,))
                then = _since(
                    asked,
                    [
                        [
                            _s(_n(n, "more address", "more addresses"), rows),
                            _s(f" {verb(n, 'has', 'have')} been opened up"),
                        ]
                    ],
                )
    lead = [i for i in risky_ if table.keys[i] not in asked.decided and str(table.rows[i][1])]
    if not lead:
        return Answer((), then) if then else None
    names = list(dict.fromkeys(str(table.rows[i][1]) for i in lead))
    every = Rows(table.title, {"Anyone can reach": list(azure_security.RISKY)})
    if asked.matters and len(names) <= FEW:
        found = [(n, Rows(table.title, {"Used by": n, "Anyone can reach": list(azure_security.RISKY)})) for n in names]
        said = _joined([[_s(n, rows)] for n, rows in found])
    else:
        said = [_s(_n(len(risky_), "address", "addresses"), every)]
    return Answer(_sentence(_s("anyone on the internet can try to get into "), said), then)


def _flowing(says: Callable) -> Callable:
    def answer(asked: Asked, snap: TenantSnapshot) -> Answer | None:
        given = says(asked, snap)
        return given and Answer(given.first, _they(given.first, given.then))

    return answer


# -- Declared -----------------------------------------------------------------------------------------

MINE: dict[str, Callable] = {
    "sign-ins": sign_ins,
    "mfa": mfa,
    "admins": admins,
    "conditional-access": conditional_access,
    "ca-in-practice": ca_in_practice_,
    "inactive": inactive,
    "risky-users": risky,
    "auth-methods": methods,
    "routes-to-admin": routes,
    "intune-admins": intune,
    "admin-units": units,
    "pim-activations": activations,
    "trusted-access": trusted,
    "new-starters": starters,
    "leavers": left,
    "guests": guests,
    "outside-organisations": outside,
    "deleted-items": deleted,
    "access-reviews": reviews,
    "hybrid": hybrid,
    "legacy-auth": legacy,
    "all-users": everyone,
    "people-first": first,
    "azure-security": azure,
}
ANSWERS.update({key: _flowing(says) for key, says in MINE.items()})
CHECKS.update(
    {
        "sign-ins": ("risky_sign_ins",),
        "admins": ("admin_mfa",),
        "inactive": ("stale_users",),
        "risky-users": ("risky_users",),
        "auth-methods": ("phone_only_mfa", "admin_phishing_resistant"),
        "routes-to-admin": ("admin_routes",),
        "guests": ("pending_guests",),
        "all-users": ("blocked_manager",),
        "azure-security": ("azure_open_to_internet",),
    }
)
