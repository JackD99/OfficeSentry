"""Papers about accounts, groups, starters, leavers and sign-ins."""

from __future__ import annotations

import re
from collections import Counter

from ...coverage import CARE
from ...outsiders import address
from ...text import plural
from .. import cover_pictures as pictures
from .. import cover_pictures_people as drawn
from ..cells import display
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, Where, amount, blank, number

LEARN = "https://learn.microsoft.com/"


def some(n: int, one: str, many: str) -> str:
    """ "One account is" or "Four accounts are", starting a sentence."""
    return f"{number(n)} {one if n == 1 else many}"


def within(words: str) -> str:
    """The same words in the middle of a sentence."""
    return words[:1].lower() + words[1:]


def listing(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}" if words else ""


def foot(r: Read, label: str) -> int | None:
    """The first whole number in the small words under a figure ("Of 55 people who can sign in")."""
    found = next((t for t in (*r.report.tiles, *r.report.highlights) if t.label == label), None)
    said = re.search(r"\d[\d,]*", str(found.foot or "")) if found else None
    return int(said[0].replace(",", "")) if said else None


def column_is(column: str, *values: str):
    return lambda row: str(row.get(column)) in values


def flagged(row: dict) -> bool:
    return bool(row.get("flag"))


# -- MFA coverage: what somebody does about each gap is a job of its own ---------------------------------------------

OPEN = ("No MFA", "Set up, not required", "Not required")
WAITING, WEAK = "Required, not set up", "Set up, but not the kind required"


# Accounts nobody sits at: asking for MFA would only stop what uses them.
NOBODYS = tuple(CARE[kind]["mfa"] for kind in ("service", "sync"))
KEPT_SAFE = CARE["emergency"]["mfa"]


def _nobodys(row: dict) -> bool:
    return any(said in str(row.get("What it means")) for said in NOBODYS)


def _gap(*gaps: str):
    return lambda row: str(row.get("Gap")) in gaps and not _nobodys(row)


def _of(r: Read, *gaps: str) -> list[dict]:
    return [x for x in r.rows("Accounts with a gap") if str(x["Gap"]) in gaps]


def _mfa_answer(r: Read) -> Answer | None:
    safe, said = r.count("Fully protected"), r.said("Fully protected")
    everyone = said.partition(" of ")[2]
    if safe is None or not everyone.isdigit():
        return None
    gaps = [
        ("A password alone gets in", len(_of(r, *OPEN)), "critical"),
        ("Asked for MFA, not set up", len(_of(r, WAITING)), "amber"),
        ("Not the method they're asked for", len(_of(r, WEAK)), "blue"),
    ]
    if safe + sum(n for _, n, _ in gaps) != int(everyone):  # a gap this doesn't know, or rows left out of the PDF
        return None
    bits = [Bit("Protected", str(safe), safe, "teal"), *(Bit(w, str(n), n, c) for w, n, c in gaps if n)]
    return Answer(f"{said} protected", "Set up a second step, and always asked for it.", bits, ("Fully protected",))


def _mfa_owner(r: Read) -> Owner | None:
    safe, said = r.count("Fully protected"), r.said("Fully protected")
    if safe is None or " of " not in said or r.section("Accounts with a gap") is None:
        return None
    if (r.section("Accounts with a gap").uncut or r.section("Accounts with a gap")).rows and not r.rows(
        "Accounts with a gap"
    ):
        return None
    everyone = int(said.partition(" of ")[2].replace(",", ""))
    bare, waiting, weak = _of(r, *OPEN), _of(r, WAITING), _of(r, WEAK)
    left = len(bare) + len(waiting)  # those with the wrong kind do have a second step
    todo = left + len(weak)
    if safe + todo != everyone:  # a gap this doesn't know
        return None
    machines = [x for x in (*bare, *waiting) if _nobodys(x)]
    open_, asked = [x for x in bare if not _nobodys(x)], [x for x in waiting if not _nobodys(x)]
    admins = [x for x in (*bare, *waiting, *weak) if not blank(x["Admin roles"])]
    does = (
        "has a second step when they sign in, and is" if safe == 1 else "have a second step when they sign in, and are"
    )
    lead = f"{number(safe)} of your {plural(everyone, 'person', 'people')} {does} always asked for it."
    text = [
        "A stolen password is how most break-ins to email and files start. A second step, such as a tap in an app on "
        "somebody's phone, stops nearly all of them, because the password alone no longer gets in."
    ]
    if not todo:
        story = Story(
            "Everybody is protected", lead, lambda ink: pictures.doors(ink, 0), "A password isn't enough here"
        )
        text.append("Nobody is left without one, so there's nothing for you to do. We'll tell you if that changes.")
        return Owner(story, "", text, [(said, "people protected", "")])
    if asked:
        n = len(asked)
        text.append(
            f"{number(n)} {'person has' if n == 1 else 'people have'} been told to set it up and "
            f"{'hasn' if n == 1 else 'haven'}'t yet. Until they do, whoever has their password could set it up in "
            "their place, and lock them out."
        )
    if bare:
        n = len(bare)
        text.append(
            f"{number(n)} {'account opens' if n == 1 else 'accounts open'} with a password and nothing else."
            + (
                " That includes an administrator's, which can change anything."
                if any(not blank(x["Admin roles"]) for x in bare)
                else ""
            )
        )
    if machines:
        n = len(machines)
        text.append(
            f"{number(n)} {'looks like an account' if n == 1 else 'look like accounts'} a program uses, not a "
            "person. Nobody is there to answer a second step."
        )
    if weak:
        n = len(weak)
        text.append(
            f"{number(n)} {'person has' if n == 1 else 'people have'} a second step, but not the kind "
            "they're asked for, so they could be locked out."
        )
    text = [*text[:3], " ".join(text[3:])] if len(text) > 4 else text
    asks = []
    if open_:
        asks.append(
            Ask(
                "Close the accounts a password opens" if len(open_) > 1 else "Close the account a password opens",
                "We'd switch the second step on for "
                + ("each of them" if len(open_) > 1 else "it")
                + ". An account kept for emergencies gets a security key in your safe, not somebody's phone.",
                "Tell us if anything, such as a scanner or an old system, still signs in with one of these.",
            )
        )
    if asked:
        kept = any(KEPT_SAFE in str(x["What it means"]) for x in asked) and not open_
        asks.append(
            Ask(
                "Have everybody set it up this week",
                "It takes about two minutes, on their own phone or with a small key we can supply."
                + (" An account kept for emergencies gets a security key in your safe." if kept else ""),
                "Send the message from you. People do it when their own manager asks.",
            )
        )
    if weak:
        asks.append(
            Ask(
                "Give the right kind to whoever has the wrong one",
                "It has to be a passkey, a security key or Windows Hello. A code or a tap in an app isn't enough.",
                "Tell us when they can spare ten minutes with us.",
            )
        )
    if machines:
        asks.append(
            Ask(
                "Move programs off accounts with a password",
                "We'd find out what uses each one and give it a safer way in, so that nothing stops working.",
                "Tell us if you know what any of them is for.",
            )
        )
    rows = [
        (
            str(x["Account"]),
            "Administrator" if not blank(x["Admin roles"]) else "",
            "Password alone" if x in bare else "Needs another kind" if x in weak else "Hasn't set it up",
        )
        for x in (*bare, *waiting, *weak)
    ]
    if not admins:
        rows = [(a, c) for a, _, c in rows]
    columns = ("Account", "", "What's missing") if admins else ("Account", "What's missing")
    if left:
        doesnt = (
            "doesn't have a second step at sign-in, or isn't"
            if left == 1
            else ("don't have a second step at sign-in, or aren't")
        )
        story = Story(
            f"{left:,} without a second step",
            f"{number(left)} of your {plural(everyone, 'person', 'people')} {doesnt} asked for it.",
            pictures.keys,
            "Who a password alone would let in",
        )
    else:
        n = len(weak)
        story = Story(
            f"{n:,} could be locked out",
            f"Everybody has a second step, but {within(number(n))} of your {plural(everyone, 'person', 'people')} "
            f"{'needs' if n == 1 else 'need'} a different kind.",
            pictures.keys,
            "Who could be locked out",
        )
    return Owner(
        story,
        lead,
        text,
        [(said, "people protected", ""), (f"{todo:,}", "still to do", "")],
        [],
        asks[:3],
        Table("Who's left", columns, rows, "{shown} of {all}, administrators first. We can send you them all."),
    )


# -- All users -------------------------------------------------------------------------------------------------------


def _members(r: Read) -> list[dict]:
    return [x for x in r.rows("Every account") if x["Type"] == "Member"]


def _users_answer(r: Read) -> Answer | None:
    accounts, n = r.facts.get("accounts"), r.count("Accounts")
    if not accounts or len(accounts) != n:
        return None
    blocked = sum(not a["allowed"] for a in accounts.values())
    outside = sum(a["allowed"] and a["outside"] for a in accounts.values())
    bits = [
        Bit("Work here and can sign in", f"{n - blocked - outside:,}", n - blocked - outside, "blue"),
        Bit("From outside, and can sign in", f"{outside:,}", outside, "amber"),
        Bit("Can't sign in", f"{blocked:,}", blocked, "slate"),
    ]
    return Answer(plural(n, "account"), "", [b for b in bits if b.amount], ("Accounts", "Sign-in blocked"))


def _users_owner(r: Read) -> Owner | None:
    n, blocked = r.count("Accounts"), r.count("Sign-in blocked")
    if not n or blocked is None:
        return None
    lost, paid = r.count("Report to a blocked manager"), foot(r, "Sign-in blocked")
    guests = sum(x["Type"] != "Member" for x in r.rows("Every account"))
    alone = r.count("Members with no manager") or 0
    lead = f"There {'is' if n == 1 else 'are'} {plural(n, 'account')} in your Microsoft 365" + (
        f", and {within(some(guests, 'belongs', 'belong'))} to somebody from another organisation." if guests else "."
    )
    text = [
        "Each account is a way in to your email and files. The list is only right if it matches who works for you "
        "today, and you can tell that faster than we can."
    ]
    loose = []
    be, hold = ("'s", "has") if paid == 1 else ("'re", "have")
    if lost:
        loose.append(f"{some(lost, 'person reports', 'people report')} to a manager whose account is switched off")
    if paid:
        who = some(paid, "account that", "accounts that")
        loose.append(f"{within(who) if loose else who}{be} switched off still {hold} a licence")
    if loose:
        text.append(
            f"{', and '.join(loose)}. These are usually left behind when somebody leaves, and they mean approvals go "
            "nowhere or a bill keeps coming."
        )
    if alone:
        text.append(
            f"{some(alone, 'account has', 'accounts have')} no manager on record. That's right for whoever runs the "
            "business and for shared accounts, and a gap for anybody else."
        )
    asks = [
        Ask(
            "Check the list against who works here",
            "We'd switch off anybody who has gone, and keep their email and files for you.",
            "Send us the names of anybody who has left, or moved to another team, since you last told us.",
        )
    ]
    if lost:
        asks.append(
            Ask(
                "Give everybody a manager who's still here",
                "Approvals and requests go to whoever is on record, so the wrong name holds things up.",
                "Tell us who they report to now.",
            )
        )
    rows = [
        (str(x["Name"] or x["Manager"]), str(x["Reports"]))
        for x in r.rows("Managers")
        if x["Sign-in"] == "Blocked" and not blank(x["Reports"])
    ]
    off = f"{some(blocked, 'is', 'are')} switched off"
    if loose:
        story = Story(
            "Switched-off accounts to tidy up",
            f"Of your {plural(n, 'account')}, {within(off)}, and not everything was tidied up behind "
            f"{'it' if blocked == 1 else 'them'}.",
            lambda ink: drawn.people(ink, n, blocked),
            "What was left behind",
        )
    else:
        story = Story(
            f"{plural(n, 'account')} on your list",
            f"{plural(n, 'account')} can hold your email and files. Do they all still belong?",
            lambda ink: drawn.people(ink, n, 0),
            "Check it against who works here",
        )
    figures = [(f"{n:,}", "accounts", ""), (f"{blocked:,}", "switched off", "")]
    if guests:
        figures.append((f"{guests:,}", "from outside", ""))
    return Owner(
        story,
        lead,
        text,
        figures,
        [],
        asks,
        Table("Managers whose account is switched off", ("Manager", "Who reports to them"), rows) if rows else None,
    )


# -- People to look at first -----------------------------------------------------------------------------------------

WRONG, DAMAGE, EASY = "Something looks wrong now", "Could do a lot of damage", "Easy to steal"


def _first_answer(r: Read) -> Answer | None:
    n, parts = r.count("People to look at first"), [r.count(x) for x in (WRONG, DAMAGE, EASY)]
    everyone = foot(r, "People to look at first")
    if not n or None in parts or sum(parts) != n:
        return None
    colours = ("critical", "red", "amber")
    bits = [Bit(w, f"{x:,}", x, c) for w, x, c in zip((WRONG, DAMAGE, EASY), parts, colours, strict=True) if x]
    say = f"Of {everyone:,} who can sign in. Each person is in one list only, under their most serious reason."
    return Answer(
        f"{plural(n, 'person', 'people')} to look at",
        say if everyone else "",
        bits,
        ("People to look at first", WRONG, DAMAGE, EASY),
    )


def _first_owner(r: Read) -> Owner | None:
    n, wrong, damage, easy = (r.count(x) for x in ("People to look at first", WRONG, DAMAGE, EASY))
    everyone = foot(r, "People to look at first")
    if None in (n, wrong, damage, easy) or not everyone:
        return None
    text = [
        "Most break-ins start with somebody's password, not with clever software. Whoever has it reads the email, "
        "waits, and then changes the bank details on an invoice or asks a colleague to pay one."
    ]
    if not n:
        part = any(x["How it went"] != "Looked at" for x in r.rows("What was looked at"))
        text.append(
            "We looked for signs that an account is being misused, for people with a lot of control, and for "
            "accounts that would be easy to take over."
            + (" Some checks need licences you don't have, so this covers what we can see." if part else "")
        )
        return Owner(
            Story(
                "Nobody found to worry about",
                f"We looked at {plural(everyone, 'person', 'people')} who can sign in, and nobody needs a second look.",
                lambda ink: drawn.people(ink, everyone, 0),
                "What we looked at",
            ),
            "",
            text,
            [(f"{everyone:,}", "people looked at", "")],
        )
    asks, rows = [], r.rows("Who to look at")
    if wrong:
        text.append(
            f"On {within(some(wrong, 'account', 'accounts'))} something looks wrong today. It may be innocent, "
            "because people set odd things up for good reasons. It's also what a thief does first, so it's worth "
            "asking."
        )
        asks.append(
            Ask(
                "Ask them about it today",
                "If they set it up themselves, we tidy it up together. If they didn't, we treat the account as "
                "stolen, change the password and check what was read.",
                f"Tell {'them' if wrong > 1 else 'this person'} to expect our call, so they know it's really us.",
            )
        )
    if damage:
        text.append(
            f"{some(damage, 'person', 'people')} could do a lot of damage if their account were stolen, because they "
            "can change how your systems work, and it's easier to steal than it should be."
        )
        asks.append(
            Ask(
                "Protect the most powerful accounts",
                "We'd give them the strongest kind of sign-in, and a separate account for the powerful work.",
                "Tell us who still needs that much control.",
            )
        )
    if easy:
        text.append(
            f"For {within(some(easy, 'person', 'people'))} it's less urgent. At least two smaller things, such as "
            "sign-in or the computer they use, make their account easier to steal than most."
        )
        asks.append(
            Ask(
                "Then put the rest right, a few at a time",
                "We'd start with the second step at sign-in, because it stops most stolen passwords.",
                "Let people know we'll be in touch, and that you asked us to.",
            )
        )
    if wrong:
        headline = "One account looks wrong" if wrong == 1 else f"{number(wrong)} accounts look wrong"
        lit, deck = (
            wrong,
            f"Something looks wrong on {within(some(wrong, 'account', 'accounts'))}. A short talk would settle it.",
        )
    elif damage:
        headline, lit = some(damage, "powerful account to protect", "powerful accounts to protect"), damage
        deck = f"{some(damage, 'person', 'people')} could do a lot of damage if their account were stolen."
    else:
        headline, lit = some(easy, "easily stolen account", "easily stolen accounts"), easy
        deck = f"{some(easy, 'person has', 'people have')} an account that would be easy to take over."
    why = lambda x: re.split(r"(?<=\.) (?=[A-Z])", str(x["What stands out"]))[0].rstrip(".")  # noqa: E731
    listed = [(str(x["Name"] or x["Account"]), why(x)) for x in rows if x["Why first"] == (WRONG if wrong else DAMAGE)]
    title = "Who to ask, and about what" if wrong else "Whose accounts to protect first"
    return Owner(
        Story(headline, deck, lambda ink: drawn.people(ink, everyone, lit), "Ask them about it first" if wrong else ""),
        f"{some(n, 'person is', 'people are')} worth a look, out of {everyone:,} who can sign in.",
        text,
        [
            (f"{x:,}", w, "")
            for x, w in ((wrong, "to ask today"), (damage, "to protect next"), (easy, "after that"))
            if x
        ],
        [],
        asks,
        Table(title, ("Person", "The first thing we'd ask about"), listed) if listed else None,
    )


# -- Inactive accounts -----------------------------------------------------------------------------------------------

IDLE = "Inactive members", "Inactive guests"
OFF = "Disabled accounts still holding licences or roles"
AGES = (  # as Inactive for says them, the longest first
    ("Never signed in", "critical"),
    ("Over a year", "red"),
    ("6 to 12 months", "amber"),
    ("90 days to 6 months", "blue"),
)


def _idle_answer(r: Read) -> Answer | None:
    counts = [r.count(x) for x in IDLE]
    if None in counts or not sum(counts):
        return None
    ages = Counter(str(x["Inactive for"]) for title in IDLE for x in r.rows(title))
    if set(ages) - {a for a, _ in AGES} or sum(ages.values()) != sum(counts):
        return None
    return Answer(
        f"{plural(sum(counts), 'account')} nobody uses",
        "They can all still sign in. By how long it has been:",
        [Bit(a, f"{ages[a]:,}", ages[a], c) for a, c in AGES if ages[a]],
    )


def _idle_owner(r: Read) -> Owner | None:
    members, guests = (r.count(x) for x in IDLE)
    if members is None or guests is None:
        return None
    waiting, off = r.count("Invitations never accepted") or 0, r.count("Disabled but still assigned") or 0
    n, rows = members + guests, [*r.rows(IDLE[0]), *r.rows(IDLE[1])]
    paid, admins = foot(r, IDLE[0]) if members else 0, sum(not blank(x["Admin roles"]) for x in rows)
    text = [
        "Nobody notices when an unused account is used. If its password leaks, a stranger can read and send email "
        "for weeks before anyone asks who it was."
    ]
    asks = []
    if members:
        extra = f" {number(paid)} of them {'has' if paid == 1 else 'have'} a licence you pay for." if paid else ""
        text.append(
            f"{some(members, 'account of yours hasn', 'accounts of yours haven')}'t been used for at least three "
            f"months.{extra} Some people may only be away, so nothing is switched off until you've looked."
        )
        asks.append(
            Ask(
                "Switch off the accounts of people who've gone",
                "We'd keep their email and files, and take back any licence.",
                "Look at the names in the list, and tell us who has left and who is only away.",
            )
        )
    if guests:
        text.append(
            f"{some(guests, 'belongs', 'belong')} to somebody from another organisation, who can still open what was "
            "shared with them."
            + (" We'd look at the one that can also change your settings first." if admins == 1 else "")
        )
    if guests or waiting:
        asks.append(
            Ask(
                "Remove guests who've finished",
                "Taking the account away closes everything that was shared with it. They can be invited again.",
                "Tell us which of them you still work with.",
            )
        )
    if off:
        text.append(
            f"{some(off, 'account that', 'accounts that')}{chr(39)}{'s' if off == 1 else 're'} already switched off "
            f"still {'has' if off == 1 else 'have'} a licence or administrator rights."
        )
        asks.append(
            Ask(
                "Finish closing the ones already off",
                "A licence nobody can use still costs money, and old rights come back if the account is ever reopened.",
            )
        )
    listed = [
        (str(x.get("Account") or x.get("Guest")), "Guest" if "Guest" in x else "Yours", str(x["Last sign-in"]))
        for x in sorted(rows, key=lambda x: blank(x["Admin roles"]))
    ]
    if n:
        story = Story(
            some(n, "account nobody uses", "accounts nobody uses"),
            f"{some(n, 'account still works', 'accounts still work')}, though nobody has signed in for three months.",
            lambda ink: drawn.windows(ink, n),
            "They can all still sign in",
        )
    elif off or waiting:
        story = Story(
            "Finish closing old accounts",
            "Every account that works is being used, and there's a little left to tidy up.",
            lambda ink: drawn.windows(ink, 0),
        )
    else:
        text.append("There's nothing for you to do. We look again every time this report is made.")
        story = Story(
            "Every account is used",
            "Nobody who can sign in has been away for three months or more.",
            lambda ink: drawn.windows(ink, 0),
            "Nothing to switch off",
        )
    figures = (
        [
            (f"{members:,}", "of yours not used", ""),
            (f"{guests:,}", "guest not seen" if guests == 1 else "guests not seen", ""),
        ]
        if n
        else []
    )
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Do you know these accounts?", ("Account", "Whose", "Last signed in"), listed) if listed else None,
    )


# -- New starters ----------------------------------------------------------------------------------------------------

LEFT, SOON, UNSURE = "Something left to do", "Not started yet", "Nothing found, but not everything was checked"
READY, OUTSIDE = "All set", "From outside, nothing to set up"
MISSING = {  # what "What" says, for an owner
    "Licence": "the licence their team has",
    "Second factor": "a second step at sign-in",
    "Teams and groups": "a team their colleagues are in",
    "Device": "a computer or phone we look after",
    "Directory details": "their manager or department on record",
    "First sign-in": "a first sign-in that worked",
    "Admin role": "a check on the administrator rights they were given",
}


def _starters_answer(r: Read) -> Answer | None:
    found = r.facts.get("statuses")
    if not found or set(found) - {LEFT, SOON, UNSURE, READY, OUTSIDE}:
        return None
    n, left = sum(found.values()), found.get(LEFT, 0)
    kinds = ((LEFT, "red"), (SOON, "blue"), (UNSURE, "amber"), (READY, "teal"), (OUTSIDE, "slate"))
    bits = [Bit(k, f"{found[k]:,}", found[k], c) for k, c in kinds if found.get(k)]
    big = f"{left:,} of {n:,} with something left to do" if left else plural(n, "new starter")
    return Answer(big, "", bits, ("New starters", "With something left to do", "Not started yet"))


def _starters_owner(r: Read) -> Owner | None:
    found = r.facts.get("statuses")
    if found is None:
        return None
    n, left, soon = sum(found.values()), found.get(LEFT, 0), found.get(SOON, 0)
    if not n:
        return Owner(
            Story(
                "Nobody new has joined",
                "Nobody has joined in the last 90 days.",
                lambda ink: drawn.badges(ink, 1, 0),
                "Nothing to set up",
            ),
            "",
            [
                "No account has been added for anybody new, so there's nothing left to set up.",
                "If somebody has started and isn't here, or starts soon, tell us and we'll have everything ready.",
            ],
        )
    text = [
        "Somebody who can't open what they need in their first weeks finds a way round it, often by borrowing a "
        "colleague's sign-in. Getting it right early saves them time and keeps your systems safer."
    ]
    whose = "Your new starter" if n == 1 else f"{number(left)} of your {within(number(n))} new starters"
    asks = []
    if left:
        kinds = [MISSING[k] for k in MISSING if any(x["What"] == k and x["Status"] == LEFT for x in r.rows(ITEMS))]
        if kinds:
            text.append(f"What we found missing: {listing(kinds)}. Some of it may be on purpose.")
        asks.append(
            Ask(
                "Finish setting them up",
                "We'd do this with them, in one short session.",
                "Tell us if anybody's meant to have something different from the rest of their team.",
            )
        )
        story = Story(
            some(left, "new starter isn't ready", "new starters aren't ready"),
            f"{whose} {'is' if left == 1 else 'are'} still missing something.",
            lambda ink: drawn.badges(ink, n, left),
            "What they're still missing",
        )
    elif found.get(UNSURE):
        text.append("We couldn't check everything, so something small may still be missing.")
        story = Story(
            "Nothing missing so far",
            "We found nothing left to do for "
            f"{'your new starter' if n == 1 else f'your {within(number(n))} new starters'}.",
            lambda ink: drawn.badges(ink, n, 0),
        )
    else:
        text.append("They have what the rest of their team has. If you see a name you don't know, tell us today.")
        story = Story(
            "Your new starter is ready" if n == 1 else "Your new starters are ready",
            f"{'Your new starter has' if n == 1 else f'Your {within(number(n))} new starters have'} nothing left to "
            "set up."
            if not soon
            else f"Nothing is left to set up for {'the one' if n == 1 else within(number(n))} who joined.",
            lambda ink: drawn.badges(ink, n, 0),
            "Everything's in place",
        )
    if soon:
        text.append(
            f"{some(soon, 'account is', 'accounts are')} waiting for somebody who hasn't started. We'd finish the "
            "rest on their first day."
        )
        asks.append(
            Ask(
                "Have everything ready for the first day",
                "They get a working laptop and a sign-in on the morning they arrive.",
                "Tell us when they start, and what they'll be doing.",
            )
        )
    rows = [
        (
            str(x["Name"] or x["Account"]),
            str(x["Added"]),
            str(x["What's left"]) if x["Status"] == LEFT else str(x["Status"]),
        )
        for x in r.rows("New starters")
    ]
    figures = [(f"{n:,}", "joined in 90 days", ""), *([(f"{left:,}", "not quite ready", "")] if left else [])]
    return Owner(
        story, "", text, figures, [], asks, Table("Who has joined", ("Person", "Account added", "What's left"), rows)
    )


# -- Leavers ---------------------------------------------------------------------------------------------------------

ITEMS, KEPT = "What's left for each person", "What's left on each account"
OPEN_STILL = {  # what "What" says, for an owner
    "Licence": "a licence you may still be paying for",
    "Forwarding": "email that's still sent on",
    "Shared files": "files still shared with others",
    "Mailbox access": "a way into a colleague's mailbox",
    "Phone": "a phone that had your email on it",
    "Device": "a computer",
    "Group owner": "a team nobody else can manage",
    "List owner": "an email list nobody else can manage",
    "Admin role": "administrator rights",
    "Azure role": "rights over your cloud servers",
}


def _leavers_answer(r: Read) -> Answer | None:
    still, closed = r.count("Leavers with something open"), r.count("Leavers fully closed")
    if still is None or closed is None or not still + closed:
        return None
    bits = [Bit("Something still open", f"{still:,}", still, "red"), Bit("Fully closed", f"{closed:,}", closed, "teal")]
    return Answer(
        f"{still:,} of {plural(still + closed, 'leaver')} not closed" if still else "Every leaver is closed",
        "They can't sign in any more. Take the rights away first, and don't rush the mailbox.",
        [b for b in bits if b.amount],
        ("Leavers with something open", "Leavers fully closed"),
    )


def _leavers_owner(r: Read) -> Owner | None:
    still, closed = r.count("Leavers with something open"), r.count("Leavers fully closed")
    if still is None or closed is None:
        return None
    tell = Ask(
        "Tell us the day somebody leaves",
        "We can switch the account off and close everything behind it the same day.",
        "Ask whoever looks after your staff records to copy us in.",
    )
    if not still:
        deck = (
            f"{some(closed, 'person has', 'people have')} left, and nothing of theirs is still open."
            if closed
            else "No account here belongs to somebody whose sign-in was switched off."
        )
        return Owner(
            Story(
                "Every leaver is fully closed" if closed else "No leavers to close",
                deck,
                lambda ink: drawn.coats(ink, 0),
            ),
            "",
            [
                "When somebody leaves, their licences, phone, files and rights should go with them. Nothing is "
                "waiting to be done.",
                "We can only see accounts that have been switched off. If somebody has gone and we weren't told, "
                "their account still works, so let us know.",
            ],
            [(f"{closed:,}", "fully closed", "")] if closed else [],
        )
    has = {str(x["What"]) for x in r.rows(KEPT) if x["flag"]}
    kinds = [words for k, words in OPEN_STILL.items() if k in has]
    month = r.said("Leavers' licences a month")
    text = [
        f"{'They' if still > 1 else 'This person'} can't sign in any more, which is the most important part. The rest "
        "of the account wasn't closed behind them."
    ]
    if kinds:
        text.append(f"What's left {'between them ' if still > 1 else ''}includes {listing(kinds)}.")
    if {"Admin role", "Azure role"} & has:
        text.append(
            "The administrator rights should go first. If the account were ever opened again, they'd come back."
        )
    if amount(month):
        text.append(f"The licences alone come to {month} a month. We'd keep the email and files before we remove any.")
    rows = [(str(x["Name"] or x["Account"]), str(x["Still open"])) for x in r.rows("Still open")]
    figures = [(f"{still:,}", "not fully closed" if still > 1 else "person not fully closed", "")]
    if amount(month):
        figures.append((month, "a month on their licences", ""))
    return Owner(
        Story(
            some(still, "leaver not fully closed", "leavers not fully closed"),
            f"{some(still, 'person who has left still has', 'people who have left still have')} something open here.",
            lambda ink: drawn.coats(ink, still),
            "What's still open",
        ),
        "",
        text,
        figures,
        [],
        [
            Ask(
                "Close what's left",
                "We'd save their email and files first, then take back the licences, the devices and the rights.",
                "Tell us who should have their email and files, and where their computer and phone are.",
            ),
            tell,
        ],
        Table("Who, and what's still open", ("Person", "Still open"), rows),
    )


# -- Guests and sharing ----------------------------------------------------------------------------------------------

EVERYONE, ANY_LINK, ANY_APP = "Everyone, including guests", "Anyone, including anonymous links", "Any app"


def _set(r: Read, setting: str) -> str:
    return next((str(x["Value"]) for x in r.rows("External access settings") if x["Setting"] == setting), "")


def _too_open(row: dict) -> bool:
    return str(row.get("Value")) in (EVERYONE, ANY_LINK, ANY_APP)


def _guests_answer(r: Read) -> Answer | None:
    n, stale = r.count("Guests"), r.count("Guests to review")
    if n is None or stale is None:
        return None
    bits = [
        Bit("To check", f"{stale:,}", stale, "amber"),
        Bit("Nothing stands out", f"{n - stale:,}", n - stale, "blue"),
    ]
    big = f"{stale:,} of {plural(n, 'guest')} to check" if stale else plural(n, "guest") if n else "No guests"
    return Answer(big, "", [b for b in bits if b.amount], ("Guests", "Guests to review"))


def _guests_owner(r: Read) -> Owner | None:
    n, stale = r.count("Guests"), r.count("Guests to review")
    if n is None or stale is None:
        return None
    dated = not n or any(x["Last sign-in"] != "Unknown" for x in r.rows("Guest accounts"))
    invites, links = (
        _set(r, "Who can invite guests") == EVERYONE,
        _set(r, "SharePoint and OneDrive sharing") == ANY_LINK,
    )
    apps = _set(r, "User consent to apps") == ANY_APP
    never = "never accepted the invitation"
    late = f", or {never}" if any(x["Invitation"] != "Accepted" for x in r.rows("Guest accounts")) else ""
    text, asks = [], []
    if n:
        text.append(
            "A guest is somebody from another organisation with an account in your systems. It lets them work with "
            "you without a password of yours, and it stays until somebody takes it away."
        )
    if stale:
        text.append(
            f"{some(stale, 'guest hasn', 'guests haven')}'t "
            + (f"signed in for three months{late}." if dated else "accepted the invitation.")
            + " Whatever was shared with them is still shared."
        )
        asks.append(
            Ask(
                "Remove guests who've finished",
                "Taking the account away closes everything shared with it. They can be invited again in a minute.",
                "Look at the names in the list, and tell us who you still work with.",
            )
        )
    if invites:
        text.append("Anybody here can invite a guest, and guests can invite others you've never met.")
        asks.append(
            Ask(
                "Decide who can invite people in",
                "We'd suggest your own staff, or a few named people, and not the guests themselves.",
                "Tell us who should be able to.",
            )
        )
    if links:
        text.append(
            "Files can also be shared with a link that works for whoever has it. Nobody signs in, so you can't tell "
            "who opened it."
        )
        asks.append(
            Ask(
                "Make links open only for the right person",
                "We'd ask people to sign in, or prove their address, before a shared file opens.",
                "Tell us about anything you share with the public on purpose.",
            )
        )
    if apps and len(asks) < 3:
        text.append("Anybody here can let an outside app read their email and files, without asking first.")
        asks.append(
            Ask(
                "Have us check new apps first",
                "People ask, and we look at who made the app and what it wants before it gets in.",
                "Let people know that a request may take a day.",
            )
        )
    if stale:
        story = Story(
            some(stale, "guest not seen lately", "guests not seen lately")
            if dated
            else some(stale, "unanswered invitation", "unanswered invitations"),
            f"{'Your only guest' if n == 1 else f'{number(stale)} of your {within(number(n))} guests'} "
            + (f"{'hasn' if stale == 1 else 'haven'}'t been seen for three months{late}." if dated else f"{never}."),
            lambda ink: drawn.table(ink, n, stale),
            "They can still get in" if dated else "",
        )
    elif invites or links or apps:
        story = Story(
            "Outside access is too open",
            "Your guest list is in order, but it's easier than it should be to let somebody else in."
            if n
            else "You have no guests, but it's easier than it should be to let somebody in.",
            lambda ink: drawn.table(ink, n, 0),
            "Who can let people in",
        )
    else:
        text.append("Only people you've chosen can invite a guest or share outside, so there's nothing for you to do.")
        story = Story(
            "No guests to question" if n else "No guests here",
            f"{some(n, 'guest', 'guests')} from other organisations, and none that we'd question."
            if n
            else "Nobody from another organisation has an account in your systems.",
            lambda ink: drawn.table(ink, n, 0),
        )
    rows = [
        (
            str(x["Name"] or x["Guest"]),
            str(x["From"]),
            "Never accepted" if x["Invitation"] == "Not accepted" else str(x["Last sign-in"]),
        )
        for x in r.rows("Guest accounts")
        if x["flag"]
    ]
    figures = [(f"{n:,}", "guest" if n == 1 else "guests", ""), *([(f"{stale:,}", "to look at", "")] if stale else [])]
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Do you still work with them?", ("Guest", "From", "Last seen"), rows) if rows else None,
    )


# -- Outside organisations -------------------------------------------------------------------------------------------

ORGANISATIONS, WAYS = "Outside organisations", "What each person has"
GETS_MAIL, HAS_ROLE = "Gets mail automatically", "Holds an admin role"
HAS = {  # what "Through" says, for an owner
    "Mail forwarding": "email sent to them",
    "Email lists": "a place on an email list",
    "Admin role": "administrator rights",
    "Azure role": "rights over your cloud servers",
    "Files and folders": "shared files",
    "SharePoint sites": "a shared site",
    "Teams and groups": "a place in a team",
    "Private and shared channels": "a shared conversation",
    "Account here": "an account",
}


def _outside_answer(r: Read) -> Answer | None:
    rows, n = r.rows(ORGANISATIONS), r.count("Outside organisations")
    if not n or len(rows) != n:
        return None
    quiet = [x for x in rows if x["flag"] and x["Status"] not in (GETS_MAIL, HAS_ROLE)]
    parts = (
        (GETS_MAIL, sum(x["Status"] == GETS_MAIL for x in rows), "critical"),
        (HAS_ROLE, sum(x["Status"] == HAS_ROLE for x in rows), "red"),
        ("Accounts gone quiet", len(quiet), "amber"),
    )
    bits = [Bit(w, f"{x:,}", x, c) for w, x, c in parts if x]
    rest = n - sum(x for _, x, _ in parts)
    if rest:
        bits.append(Bit("Nothing stands out", f"{rest:,}", rest, "blue"))
    first = n - rest
    return Answer(
        f"{first:,} of {plural(n, 'organisation')} to look at" if first else plural(n, "outside organisation"),
        "",
        bits,
        ("Outside organisations", "To look at first"),
    )


def _outside_owner(r: Read) -> Owner | None:
    n, first = r.count("Outside organisations"), r.count("To look at first")
    if n is None or first is None:
        return None
    if not n:
        return Owner(
            Story(
                "No outside organisations found",
                "We found no other organisation that can reach something of yours.",
                lambda ink: drawn.offices(ink, 1, 0),
            ),
            "",
            ["No account, file, team or email here is open to another organisation, in what we can see."],
        )
    rows = r.rows(ORGANISATIONS)
    status = Counter(str(x["Status"]) for x in rows if x["flag"])
    mail, admin = status[GETS_MAIL], status[HAS_ROLE]
    quiet, own = sum(status.values()) - mail - admin, r.count("Personal addresses") or 0
    text = [
        "Suppliers, accountants and clients get a way in while you work together. It might be an account, a shared "
        "folder or a place in a team. It rarely gets closed when the work ends, because nobody is told."
    ]
    asks = []
    if mail:
        text.append(
            f"{some(mail, 'organisation is', 'organisations are')} sent email from here automatically. Somebody may "
            "have set that up to be helpful. It's also how a thief keeps reading after a password is changed."
        )
        asks.append(
            Ask(
                "Stop email leaving by itself",
                "We'd turn it off wherever nobody here agreed to it, and check the account it comes from.",
                "Tell us if you know about any of the ones in the list.",
            )
        )
    if admin:
        text.append(
            f"{some(admin, 'has', 'have')} administrator rights here, so somebody who doesn't work for you can change "
            "your systems."
        )
        asks.append(
            Ask(
                "Take back administrator rights",
                "If they still need them for a job, we'd give only what it takes, and an end date.",
                "Tell us whether that work is finished.",
            )
        )
    if quiet:
        text.append(f"{some(quiet, 'has an account it hasn', 'have accounts they haven')}'t used for three months.")
    if own:
        text.append(
            f"{some(own, 'person uses', 'people use')} a personal address. That access doesn't end when they change "
            "jobs."
        )
    asks.append(
        Ask(
            "Close the door behind finished work" if first else "Read the list once a year",
            "Once you tell us a job is over, we close everything that organisation has in one go.",
            "Mark the names you no longer work with, and send the list back.",
        )
    )
    has = lambda x: listing([HAS.get(p.strip(), p.strip()) for p in str(x["Through"]).split(",")]).capitalize()  # noqa: E731
    listed = [
        (str(x["Organisation"]), has(x)) for x in (*(x for x in rows if x["flag"]), *(x for x in rows if not x["flag"]))
    ]
    people = foot(r, "Outside organisations")
    figures = [(f"{n:,}", "organisation" if n == 1 else "organisations", "")]
    if first:
        figures.append((f"{first:,}", "to look at first", ""))
    elif people:
        figures.append((f"{people:,}", "person" if people == 1 else "people", ""))
    can = some(n, "other organisation can", "other organisations can")
    return Owner(
        Story(
            some(first, "outside organisation to check", "outside organisations to check"),
            f"{can} reach something of yours, and {within(some(first, 'needs', 'need'))} a closer look.",
            lambda ink: drawn.offices(ink, n, first),
            "What they can reach here",
        )
        if first
        else Story(
            "Nothing found out of place",
            f"{can} reach something of yours, and nothing about {'it' if n == 1 else 'them'} looks wrong.",
            lambda ink: drawn.offices(ink, n, 0),
            "Who can reach something here",
        ),
        "",
        text,
        figures,
        [],
        asks,
        Table("Do you still work with them?", ("Organisation", "What they have"), listed),
    )


# -- Groups and Teams ------------------------------------------------------------------------------------------------

ALONE = "Single owner"


def _groups_answer(r: Read) -> Answer | None:
    n, none, one = (r.count(x) for x in ("Teams and groups", "Teams and groups without an owner", "Only one owner"))
    if not n or none is None or one is None or none + one > n:
        return None
    bits = [
        Bit("No owner who can sign in", f"{none:,}", none, "red"),
        Bit("Only one owner", f"{one:,}", one, "amber"),
        Bit("Two or more owners", f"{n - none - one:,}", n - none - one, "blue"),
    ]
    big = f"{none:,} of {plural(n, 'team or group', 'teams and groups')} without an owner"
    return Answer(
        big if none else plural(n, "team or group", "teams and groups"),
        "",
        [b for b in bits if b.amount],
        ("Teams and groups", "Teams and groups without an owner", "Only one owner"),
    )


def _groups_owner(r: Read) -> Owner | None:
    n, none, one = (r.count(x) for x in ("Teams and groups", "Teams and groups without an owner", "Only one owner"))
    if n is None or none is None or one is None:
        return None
    unused, guests = r.count("Unused Microsoft 365 groups"), r.count("With guests")
    if not n:
        return Owner(
            Story("No teams yet", "Nobody here has made a team or a group.", lambda ink: drawn.meetings(ink, 1, 0)),
            "",
            ["When somebody makes one, it gets an owner, who decides who comes in and what's kept."],
        )
    text = [
        "Each team has its own files and conversations. Its owner decides who comes in, says yes to guests, and says "
        "when it's finished with."
    ]
    asks = []
    if none:
        text.append(
            f"{some(none, 'has', 'have')} nobody doing that, usually because the owner left. The team carries on, and "
            "nobody checks who can still read what's in it."
        )
        asks.append(
            Ask(
                "Put somebody in charge of each one",
                "It takes a minute each, and they'll be asked about new members and guests from then on.",
                "Give us a name for each team in the list.",
            )
        )
    if one:
        text.append(
            f"{number(one)} {'more ' if none else ''}{'depends' if one == 1 else 'depend'} on one person, so "
            f"{'it' if one == 1 else 'they'} will be in the same place the day that person leaves."
        )
        asks.append(
            Ask(
                "Name a second owner for the others",
                "Then a holiday or a resignation doesn't leave a team with nobody to ask.",
                "Ask each owner who they'd choose.",
            )
        )
    if unused:
        text.append(f"{some(unused, 'group hasn', 'groups haven')}'t been used for at least three months.")
        asks.append(
            Ask(
                "Close the ones nobody uses",
                "Fewer places to look means people find things faster. A closed group can be brought back for a month.",
                "Tell us if anything in them has to be kept.",
            )
        )
    if guests:
        text.append(
            f"{some(guests, 'has', 'have')} somebody from another organisation in {'it' if guests == 1 else 'them'}."
        )
    among = f" of your {within(number(n))} teams and groups"
    if none:
        story = Story(
            "Nobody in charge",
            f"{'Your only team or group' if n == 1 else f'{number(none)}{among}'} {have(none)} no owner who can "
            "still sign in.",
            lambda ink: drawn.meetings(ink, n, none),
            "No owner who can sign in",
        )
    elif one:
        story = Story(
            some(one, "group with one owner", "groups with one owner"),
            f"{'Your only team or group' if n == 1 else f'{number(one)}{among}'} "
            f"{'depends' if one == 1 else 'depend'} on a single person.",
            lambda ink: drawn.meetings(ink, n, one),
            "What happens when they leave",
        )
    elif unused:
        story = Story(
            some(unused, "group nobody uses", "groups nobody uses"),
            f"Every team has its owners, and {within(some(unused, 'group', 'groups'))} may be ready to close.",
            lambda ink: drawn.meetings(ink, n, 0),
        )
    else:
        text.append("Each of yours has at least two, so there's nothing for you to do.")
        story = Story(
            "Every team has two owners",
            f"{'Your team has' if n == 1 else 'All your teams and groups have'} at least two owners who work here.",
            lambda ink: drawn.meetings(ink, n, 0),
            "Somebody's looking after each one",
        )
    rows = [
        (str(x["Team or group"]), "Only one owner" if x["Problem"] == ALONE else "Nobody in charge", _owner_said(x))
        for x in r.rows("Needs attention")
    ]
    figures = [(f"{n:,}", "teams and groups" if n > 1 else "team or group", "")]
    figures += [
        (f"{x:,}", w, "") for x, w in ((none, "with no owner"), (one, "with one owner"), (unused, "not used")) if x
    ]
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Who should look after these?", ("Team or group", "", "Owner now"), rows) if rows else None,
    )


def have(n: int) -> str:
    return "has" if n == 1 else "have"


def _addresses(guests) -> str:
    """The addresses guests are known by, not the sign-in names Microsoft makes from them."""
    return ", ".join(address({"mail": x.strip()}) for x in display(guests).split(","))


def _owner_said(row: dict) -> str:
    return "Nobody" if blank(row["Owners"]) else str(row["Owners"]).replace("(disabled)", "(can't sign in)")


# -- Group membership ------------------------------------------------------------------------------------------------

LISTS = "By team or group"


def _membership_answer(r: Read) -> Answer | None:
    rows = r.rows(LISTS)
    if not rows or r.count("Teams and groups checked") != len(rows):
        return None
    kinds = Counter(str(x["Kind"]) for x in rows)
    colours = ("blue", "teal", "slate", "amber", "free")
    if len(kinds) > len(colours):
        return None
    return Answer(
        f"{len(rows):,} teams, groups and lists" if len(rows) > 1 else "1 team, group or list",
        "By kind. The next pages say who is in each, and what each person is in.",
        [Bit(k, f"{n:,}", n, c) for (k, n), c in zip(kinds.most_common(), colours, strict=False)],
        ("Teams and groups checked",),
    )


def _membership_owner(r: Read) -> Owner | None:
    rows, inside, nowhere = r.rows(LISTS), r.count("People in at least one"), r.count("People in none")
    if not rows or inside is None or nowhere is None:
        return None
    n, open_to = len(rows), [x for x in rows if not blank(x["Guests"])]
    text = [
        "Putting somebody in a team or group is how they get to its files, email and conversations. People are added "
        "when they need something, and hardly ever taken out.",
        f"{some(inside, 'person is', 'people are')} in at least one"
        + (
            f", and {within(some(nowhere, 'is', 'are'))} in none, which can be right for a shared account or a room."
            if nowhere
            else "."
        ),
    ]
    asks = []
    if open_to:
        text.append(
            f"{some(len(open_to), 'has', 'have')} somebody from another organisation in "
            f"{'it' if len(open_to) == 1 else 'them'}. They can read what's there today, and whatever is added "
            "tomorrow."
        )
        asks.append(
            Ask(
                "Check the guests first",
                "If the work is over, we take them out, and nothing changes for anybody else.",
                "Look at the list, and tell us who no longer needs to be there.",
            )
        )
    asks.append(
        Ask(
            "Ask each team to read its own list",
            "The people in a team know who shouldn't be there. We can send each owner their own page.",
            "Ask them to answer by a date you choose. Once a year is enough for most.",
        )
    )
    many = "Your one team, group or list decides" if n == 1 else f"{number(n)} teams, groups and lists decide"
    listed = [(str(x["Name"]), str(x["Members"]), _addresses(x["Guests"])) for x in open_to]
    return Owner(
        Story(
            some(len(open_to), "group includes guests", "groups include guests")
            if open_to
            else "No guests in your groups",
            f"{many} who sees what"
            + (f", and {within(some(len(open_to), 'includes', 'include'))} somebody from outside." if open_to else "."),
            lambda ink: drawn.circles(ink, n, len(open_to)),
            "Do they all still belong?",
        ),
        "",
        text,
        [
            (f"{n:,}", "teams, groups and lists" if n > 1 else "team, group or list", ""),
            (f"{inside:,}", "people in at least one" if inside != 1 else "person in at least one", ""),
            *([(f"{len(open_to):,}", "with a guest", "")] if open_to else []),
        ],
        [],
        asks,
        Table("Where people from outside are", ("Team or group", "Members", "From outside"), listed)
        if listed
        else None,
    )


# -- Empty, nested and dynamic groups ----------------------------------------------------------------------------------

ADMINS, RULES, EXPIRING = "Role-assignable groups", "Dynamic groups", "Expiring soon"
BLOCKED, EMPTY, NESTED = "Blocked members", "Empty groups", "Groups inside groups"


def _to_sort(r: Read) -> dict[str, list[dict]]:
    return {t: [x for x in r.rows(t) if x["flag"]] for t in (ADMINS, RULES, EXPIRING, BLOCKED, EMPTY, NESTED)}


def _structure_answer(r: Read) -> Answer | None:
    n, todo = len(r.rows("Every group")), _to_sort(r)
    if not n:
        return None
    words = (
        (ADMINS, "Admin groups to check", "critical"),
        (RULES, "Rules not working", "red"),
        (EXPIRING, "Expiring soon", "amber"),
        (BLOCKED, "Hold blocked accounts", "blue"),
        (EMPTY, "Empty", "slate"),
        (NESTED, "Nested too deep", "teal"),
    )
    bits = [Bit(w, f"{len(todo[t]):,}", len(todo[t]), c) for t, w, c in words if todo[t]]
    k = sum(map(len, todo.values()))
    if not k:
        return Answer(plural(n, "group"), "None of them needs anything done.")
    return Answer(
        f"{plural(k, 'thing')} to sort out", f"In {plural(n, 'group')}. A group can be in more than one list.", bits
    )


def _structure_owner(r: Read) -> Owner | None:
    n = len(r.rows("Every group"))
    if not n:
        return None
    todo = _to_sort(r)
    k, guests = sum(map(len, todo.values())), [x for x in todo[ADMINS] if amount(x["Guests"])]
    text = [
        "Groups decide who can open what. One change to a group changes it for everybody inside, so a muddle here "
        "gives people access nobody meant to give, or takes it away without a word."
    ]
    asks = []
    if guests:
        text.append(
            f"{some(len(guests), 'group', 'groups')} made for administrators {have(len(guests))} somebody from "
            "outside your business in it. Whoever is in that group can be given control of your systems."
        )
        asks.append(
            Ask(
                "Take the guest out of the administrators' group",
                "If they need to work on your systems, we'd give them just that, for as long as the job takes.",
                "Tell us who they are to you, and whether the work is finished.",
            )
        )
    if todo[EXPIRING]:
        text.append(
            f"{some(len(todo[EXPIRING]), 'team or group', 'teams or groups')} will be deleted soon, files and all, "
            "unless somebody uses or renews it."
        )
        asks.append(
            Ask(
                "Decide what to keep before it's deleted",
                "Keeping one takes a click. After it's deleted, there are 30 days to bring it back, and then it's "
                "gone.",
                "Look at the list, and tell us which ones you want.",
            )
        )
    if todo[RULES]:
        text.append(
            f"{some(len(todo[RULES]), 'group', 'groups')} should fill "
            f"{'itself' if len(todo[RULES]) == 1 else 'themselves'} by a rule and "
            f"{'has' if len(todo[RULES]) == 1 else 'have'} stopped, so new people are missed and leavers stay in."
        )
    small = len(todo[BLOCKED]) + len(todo[EMPTY]) + len(todo[NESTED])
    if small or todo[RULES]:
        asks.append(
            Ask(
                "Let us tidy up the rest",
                "Small things left behind by people and projects that have moved on. It needs nothing from you.",
            )
        )
    rows = [
        (str(x["Group"]), str(x["Expires"]), "Nobody" if blank(x["Owners"]) else str(x["Owners"]))
        for x in r.rows(EXPIRING)
    ]
    if guests:
        story = Story(
            "A guest among administrators" if len(guests) == 1 else "Guests among administrators",
            f"Of your {plural(n, 'group')}, {within(some(len(guests), 'is', 'are'))} for administrators and "
            f"{have(len(guests))} somebody from outside in {'it' if len(guests) == 1 else 'them'}.",
            lambda ink: drawn.cartons(ink, n, len(guests)),
            "Who has administrator rights",
        )
    elif k:
        story = Story(
            some(k, "group problem to fix", "group problems to fix"),
            f"We found {within(number(k))} {'thing' if k == 1 else 'things'} to put right in how your groups are set "
            "up.",
            lambda ink: drawn.cartons(ink, n, min(k, n)),
            "What we'd put right",
        )
    else:
        text.append("Yours are in order. There's nothing for you to do.")
        story = Story(
            "Your groups are in order",
            f"We checked {plural(n, 'group')}, and none of them needs putting right.",
            lambda ink: drawn.cartons(ink, n, 0),
        )
    return Owner(
        story,
        "",
        text,
        [(f"{n:,}", "groups" if n > 1 else "group", ""), *([(f"{k:,}", "to sort out", "")] if k else [])],
        [],
        asks,
        Table("Keep or let go?", ("Team or group", "Deleted on", "Owner"), rows) if rows else None,
    )


PAPERS = {
    "mfa": Paper(
        letter="It shows who has a second step when they sign in, and who is still protected by a password alone.",
        answer=_mfa_answer,
        blocks=(
            Block(
                "Accounts with a gap",
                "Cover the accounts a password alone opens",
                "Include them in a [Conditional Access](policies) policy that requires MFA, and have them set it up. "
                "Do administrators first. Give an emergency account a security key, and keep it out of the policy.",
                short="No MFA",
                colour="critical",
                noun="account",
                only=_gap(*OPEN),
                name="Account",
                under=("{Admin roles}", "MFA set up: {MFA set up}", "left out of {Excluded from}"),
            ),
            Block(
                "Accounts with a gap",
                "Move programs off accounts with a password",
                "These look like accounts a program uses, by their names, and nobody is there to answer an MFA prompt. "
                "Find out what uses each one and move it to an app of its own. The account directory sync uses stays: "
                "limit where it can sign in from.",
                short="Service accounts",
                colour="slate",
                noun="account",
                only=_nobodys,
                name="Account",
                under=("{Admin roles}", "{Gap}", "asked by {Required by}"),
                ungrouped=True,
            ),
            Block(
                "Accounts with a gap",
                "Get people to set MFA up",
                "They're asked at their next sign-in. Until they've done it, whoever has the password can set it up "
                "in their place. If somebody can't be reached, reset their password.",
                short="Not set up",
                colour="amber",
                noun="person",
                only=_gap(WAITING),
                name="Account",
                under=("{Admin roles}", "asked by {Required by}"),
                ungrouped=True,
            ),
            Block(
                "Accounts with a gap",
                "Move people to the method their policy asks for",
                "They have MFA, but not the kind they're asked for, so they could be locked out. Help them register "
                "a passkey, a security key or Windows Hello. The Authenticator app's codes and prompts don't count.",
                short="Wrong method",
                colour="blue",
                noun="person",
                only=_gap(WEAK),
                name="Account",
                under=("{Admin roles}", "asked by {Required by}"),
            ),
            Block(
                "How MFA is required",
                name="Setting",
                under=("Value",),
                title="What asks for MFA here",
                short="Settings",
            ),
            Block(
                "Protected accounts",
                name="Account",
                under=("{Admin roles}", "{Methods}"),
                ungrouped=True,
                short="Protected",
            ),
            Block("Guests", name="Guest", under=("asked by {Required by}", "left out of {Excluded from}")),
        ),
        owner=_mfa_owner,
    ),
    "all-users": Paper(
        letter="It shows who has an account in your Microsoft 365, and which accounts are switched off.",
        answer=_users_answer,
        figures=("Report to a blocked manager", "Members with no manager"),
        where=Where(
            "Departments",
            "Department",
            plain=(("Members", "People"), ("Licensed", "Licensed"), ("No manager", "No manager")),
            title="By department",
            most=12,
        ),
        blocks=(
            Block(
                "Managers",
                "Give people a manager who still works here",
                "These managers can't sign in, so approvals and staff records sent to them go nowhere. Open each "
                "person who reports to them in [Entra](people), then change the manager under [Job "
                f"information]({LEARN}entra/fundamentals/how-to-manage-user-profile-info). Change synced accounts in "
                "Active Directory instead.",
                short="Blocked managers",
                colour="amber",
                noun="manager",
                only=column_is("Sign-in", "Blocked"),
                name="{Name>Manager}",
                under=("still the manager of {Reports}",),
                figure="Direct reports",
            ),
            Block(
                "Every account",
                "Take back licences from blocked accounts",
                "Nobody can use these. Keep the mailbox and OneDrive of anybody who has left, then remove the "
                "licence. If it comes from a group, take the account out of the group.",
                short="Blocked, licensed",
                colour="red",
                noun="account",
                only=lambda x: x.get("Sign-in") == "Blocked" and not blank(x.get("Licences")),
                name="{Name>Account}",
                under=("{Account}", "{Licences}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "Every account",
                title="Who works here",
                how="Everybody with an account of yours that can sign in, by department. Compare it with who's on "
                "the payroll. The date is their last sign-in.",
                short="People",
                colour="blue",
                noun="account",
                only=lambda x: x.get("Type") == "Member" and x.get("Sign-in") == "Allowed",
                name="{Name>Account}",
                under=("{Job title}", "reports to {Manager}", "{Licences}"),
                when="Last sign-in",
                group="Department",
                most=400,
            ),
            Block(
                "Every account",
                title="People from outside",
                how="They sign in with another organisation's account. Guests and sharing says which of them to check.",
                short="From outside",
                colour="slate",
                noun="account",
                only=lambda x: x.get("Type") != "Member",
                name="{Name>Account}",
                under=("{Email}", "{Type}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "Every account",
                title="Blocked, with no licence",
                how="Shared mailboxes, rooms and people who have left. Nothing here needs doing.",
                short="Blocked",
                colour="slate",
                noun="account",
                only=lambda x: x.get("Type") == "Member" and x.get("Sign-in") != "Allowed" and blank(x.get("Licences")),
                name="{Name>Account}",
                under=("{Account}",),
                when="Last sign-in",
                ungrouped=True,
            ),
        ),
        beside=("Departments",),
        owner=_users_owner,
    ),
    "people-first": Paper(
        letter="It shows whose accounts we'd look at first, and why.",
        answer=_first_answer,
        blocks=(
            Block(
                "Who to look at",
                "Ask these people about it today",
                "Ring them, don't email: if the account is stolen, the thief reads the answer. If they didn't set it "
                "up, reset the password, sign them out everywhere, and remove the rule or forwarding.",
                short="Ask today",
                colour="critical",
                noun="person",
                only=column_is("Why first", WRONG),
                name="{Name>Account}",
                under=("{Department}", "{What stands out}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "Who to look at",
                "Protect the accounts that could do most damage",
                "Check they still need the rights, then give them a passkey or the Authenticator app and a separate "
                "admin account with no mailbox.",
                short="Most damage",
                colour="red",
                noun="person",
                only=column_is("Why first", DAMAGE),
                name="{Name>Account}",
                under=("{Department}", "{What stands out}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "Who to look at",
                "Then make the rest harder to steal",
                "Each has two or more things to fix. Do both in one visit: the sign-in first, then the computer.",
                short="Easy to steal",
                colour="amber",
                noun="person",
                only=column_is("Why first", EASY),
                name="{Name>Account}",
                under=("{What stands out}",),
                when="Last sign-in",
                group="Department",
            ),
            Block(
                "What to do about each reason",
                title="What to do about each reason",
                how="The number is how many of the people above it applies to. The report named has everybody else.",
                short="Each reason",
                colour="blue",
                name="Reason",
                under=("{What to do}", "see {Report}"),
                figure="People above",
                ungrouped=True,
            ),
            Block(
                "What was looked at",
                title="What wasn't looked at",
                how="These say nothing about anybody, good or bad.",
                short="Not looked at",
                colour="slate",
                only=lambda x: x.get("How it went") != "Looked at",
                name="What",
                under=("{How it went}",),
            ),
        ),
        owner=_first_owner,
    ),
    "inactive": Paper(
        letter="It shows which accounts nobody has used for three months or more, and whether they can still sign in.",
        answer=_idle_answer,
        figures=(),
        blocks=(
            Block(
                "Inactive members",
                "Find out who has left, and block their sign-in",
                "Ask their manager first, because somebody may be on long leave. Block the sign-in in "
                "[Entra](people), wait a few weeks, then keep the mailbox and files and take the licence back.",
                short="Your accounts",
                colour="red",
                noun="account",
                name="Account",
                under=("{Admin roles}", "{Licences}"),
                when="Last sign-in",
                figure="Days",
                ungrouped=True,
            ),
            Block(
                "Inactive guests",
                "Remove guests who have finished",
                "Ask whoever invited them. Start with any that hold an admin role. A deleted guest can be [restored "
                f"for 30 days]({LEARN}entra/fundamentals/how-to-create-delete-users), and invited again later.",
                short="Guests",
                colour="amber",
                noun="guest",
                name="Guest",
                under=("{Admin roles}", "invited {Invited}", "invitation: {Invitation}"),
                when="Last sign-in",
                figure="Days",
                ungrouped=True,
            ),
            Block(
                "Disabled accounts still holding licences or roles",
                "Finish closing the accounts already blocked",
                "Remove the admin roles, because they come back if the account is opened again. Then keep the "
                "mailbox and files, and take the licences off. Leavers, fully closed lists everything else on them.",
                short="Blocked accounts",
                colour="critical",
                noun="account",
                name="Account",
                under=("{Admin roles}", "{Licences}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "Invitations never accepted",
                "Delete invitations nobody took up",
                "Whoever finds the email can still use the link. Delete the guest in [Entra](people). Send a new "
                "invitation if they ask.",
                short="Old invitations",
                colour="blue",
                noun="invitation",
                name="Guest",
                under=("invited {Invited}",),
                figure="Days waiting",
                ungrouped=True,
            ),
        ),
        owner=_idle_owner,
    ),
    "new-starters": Paper(
        letter="It shows who has joined in the last 90 days, and whether everything they need is set up.",
        answer=_starters_answer,
        figures=("No second factor set up",),
        blocks=(
            Block(
                "What's left for each person",
                "Finish setting people up",
                "Work through one person at a time, with them if you can. What they should have is what most of "
                "their department has, so check with their manager before you change a licence or a group.",
                short="Left to do",
                colour="red",
                noun="thing",
                only=column_is("Status", LEFT),
                name="What",
                under=("{What's missing}", "{What to do}"),
                group="Account",
            ),
            Block(
                "What's left for each person",
                "Have this ready before their first day",
                "Their account is made and hasn't been used. The second factor and the computer wait until they're "
                "here.",
                short="Before day one",
                colour="blue",
                noun="thing",
                only=column_is("Status", SOON),
                name="What",
                under=("{What's missing}", "{What to do}"),
                group="Account",
            ),
            Block(
                "New starters",
                title="Everybody who has joined",
                how="Compare this with who HR says has started. An account nobody asked for is worth a question.",
                short="Who has joined",
                colour="slate",
                noun="person",
                name="{Name>Account}",
                under=("{Account}", "{Department}", "last signed in {Last sign-in}"),
                when="Added",
                group="Status",
            ),
        ),
        owner=_starters_owner,
    ),
    "leavers": Paper(
        letter="It shows whether anything is still open for people who have left, such as a licence or a mailbox.",
        answer=_leavers_answer,
        figures=("Leavers' licences a month", "Forwarding and shared files"),
        where=Where(
            "Still open",
            "Account",
            plain=(("Last sign-in", "Last sign-in"), ("Licences a month", "Licences a month")),
            title="Who has something open",
        ),
        blocks=(
            Block(
                "What's left on each account",
                "Close what each leaver left open",
                "Take admin roles off first. Save the mailbox and files next, [in Microsoft's "
                f"order]({LEARN}microsoft-365/identity/remove-former-employee), and remove licences last, because "
                "Microsoft deletes the mailbox 30 days after its licence goes.",
                short="Still open",
                colour="red",
                noun="thing",
                only=flagged,
                name="{What}: {What's left}",
                under=("What to do",),
                group="Account",
            ),
            Block(
                "What's left on each account",
                title="What to decide before you delete an account",
                how="These can stay for now. Agree with their manager who gets what.",
                short="Mailbox and files",
                colour="slate",
                noun="thing",
                only=lambda x: not x.get("flag"),
                name="{What}: {What's left}",
                under=("What to do",),
                group="Account",
            ),
            Block(
                "Nothing left open",
                title="Leavers with nothing left open",
                short="Closed",
                colour="teal",
                noun="person",
                name="{Name>Account}",
                under=("{Department}", "still kept: {Still kept}"),
                when="Last sign-in",
                ungrouped=True,
            ),
        ),
        beside=("Still open",),
        owner=_leavers_owner,
    ),
    "guests": Paper(
        letter="It shows who from outside has an account in your systems, and who can invite more.",
        answer=_guests_answer,
        blocks=(
            Block(
                "Guest accounts",
                "Check these guests are still needed",
                "Ask whoever works with them. If the work is over, delete the guest in [Entra](people): files, teams "
                "and sites shared with that account close with it. You can [restore it for 30 "
                f"days]({LEARN}entra/fundamentals/how-to-create-delete-users).",
                short="Guests to check",
                colour="amber",
                noun="guest",
                only=flagged,
                name="{Name>Guest}",
                under=("{Guest}", "invited {Invited}", "invitation: {Invitation}"),
                when="Last sign-in",
                group="From",
            ),
            Block(
                "External access settings",
                "Tighten who can let people in",
                f"Limit [who can invite guests]({LEARN}entra/external-id/external-collaboration-settings-configure) "
                "to members or chosen people. Turn off [links that work for "
                f"anyone]({LEARN}sharepoint/turn-external-sharing-on-or-off), after asking who publishes files on "
                f"purpose. Send [app requests]({LEARN}entra/identity/enterprise-apps/configure-user-consent) to an "
                "admin.",
                short="Settings to change",
                colour="red",
                noun="setting",
                only=_too_open,
                name="Setting",
                under=("now: {Value}",),
                ungrouped=True,
            ),
            Block(
                "External access settings",
                title="The other settings",
                short="Other settings",
                colour="slate",
                noun="setting",
                only=lambda x: not _too_open(x),
                name="Setting",
                under=("Value",),
                ungrouped=True,
            ),
            Block(
                "Guest accounts",
                title="Guests in use",
                how="Seen in the last 90 days, or already blocked.",
                short="In use",
                colour="teal",
                noun="guest",
                only=lambda x: not x.get("flag"),
                name="{Name>Guest}",
                under=("{Guest}", "invited {Invited}"),
                when="Last sign-in",
                ungrouped=True,
            ),
        ),
        owner=_guests_owner,
    ),
    "outside-organisations": Paper(
        letter="It shows which other organisations can reach something of yours, and how.",
        answer=_outside_answer,
        figures=("Personal addresses",),
        blocks=(
            Block(
                "What each person has",
                "Check who agreed to email being sent out",
                "Ask the person whose mailbox it comes from. If they didn't set it up, turn it off and treat their "
                "account as stolen: reset the password and sign them out everywhere.",
                short="Email going out",
                colour="critical",
                noun="address",
                only=lambda x: x.get("Through") == "Mail forwarding" and flagged(x),
                name="Who",
                under=("What",),
                group="Organisation",
            ),
            Block(
                "What each person has",
                "Take back admin rights from outside",
                "Remove the role if the work is over. If it isn't, give the narrowest role that does the job, with "
                "an end date if you have [Privileged Identity Management](entra).",
                short="Admin rights",
                colour="red",
                noun="role",
                only=column_is("Through", "Admin role", "Azure role"),
                name="Who",
                under=("{Through}: {What}",),
                ungrouped=True,
            ),
            Block(
                "What each person has",
                "Remove accounts nobody uses",
                "Ask whoever works with them, then delete the guest in [Entra](people). What was shared with the "
                "account closes with it.",
                short="Unused accounts",
                colour="amber",
                noun="account",
                only=lambda x: x.get("Through") == "Account here" and flagged(x),
                name="Who",
                under=("Details",),
                ungrouped=True,
            ),
            Block(
                "Outside organisations",
                title="Every organisation, and how it gets in",
                how="Those to look at first are at the top. When the work with one has finished, the next table has "
                "everything to close.",
                short="Organisations",
                colour="blue",
                noun="organisation",
                columns=("Organisation", "People", "Through", "Files and folders", "Of them, can edit", "Last sign-in"),
                widths=(27, 9, 30, 10, 10, 14),
                ungrouped=True,
            ),
            Block(
                "Personal addresses",
                title="People using a personal address",
                how="Access doesn't end when they change jobs. Ask them for a work address where they have one.",
                short="Personal addresses",
                colour="slate",
                noun="address",
                name="Address",
                under=("{Name}", "{Through}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                "What each person has",
                title="What each organisation can reach",
                how="To close one, delete its accounts here, then stop sharing the files. A link that needs no "
                "account stays open until you remove it.",
                short="What they reach",
                colour="slate",
                noun="way in",
                only=lambda x: (
                    not flagged(x)
                    or x.get("Through") not in ("Mail forwarding", "Admin role", "Azure role", "Account here")
                ),
                name="Who",
                under=("{Through}: {What}", "{Details}"),
                group="Organisation",
            ),
        ),
        owner=_outside_owner,
    ),
    "groups": Paper(
        letter="It shows who looks after each of your teams and groups, and which of them are still used.",
        answer=_groups_answer,
        blocks=(
            Block(
                "Needs attention",
                "Give each of these an owner who works here",
                "Ask who uses it most, then add two owners. The Microsoft 365 admin centre has a [list of teams with "
                f"no owner]({LEARN}microsoft-365/identity/ownerless-groups-teams) you can work down.",
                short="No owner",
                colour="red",
                noun="team or group",
                only=lambda x: x.get("Problem") != ALONE,
                name="Team or group",
                under=("{Type}", "{Problem}"),
                ungrouped=True,
            ),
            Block(
                "Needs attention",
                "Add a second owner",
                "Do it before the only one leaves. Any owner can add another in Teams, under Manage team.",
                short="One owner",
                colour="amber",
                noun="team or group",
                only=column_is("Problem", ALONE),
                name="Team or group",
                under=("{Type}", "only owner {Owners}"),
                ungrouped=True,
            ),
            Block(
                "Unused Microsoft 365 groups",
                "Ask whether these are still needed",
                "If they aren't, delete them in [Entra](groups). A deleted group can be [brought back for 30 "
                f"days]({LEARN}entra/identity/users/groups-restore-deleted), with its files and mail.",
                short="Not used",
                colour="blue",
                noun="group",
                name="Group",
                under=("{Visibility}", "members: {Members}", "owner {Owners}"),
                when="Last activity",
                ungrouped=True,
            ),
            Block(
                "Guests in teams and groups",
                title="Guests, and what they're in",
                how="They can read the files and conversations of each one.",
                short="Guests",
                colour="slate",
                noun="guest",
                name="Guest",
                group="Team or group",
            ),
            Block(
                "Teams and groups",
                title="Every team and group",
                how="Teams and Microsoft 365 groups. A public one can be joined by anybody who works here.",
                short="Every one",
                colour="slate",
                noun="team or group",
                columns=("Name", "Team", "Visibility", "Owners", "Members", "Guests", "Created"),
                widths=(24, 8, 11, 29, 9, 8, 11),
                ungrouped=True,
            ),
            Block(
                "Settings", title="Settings for teams and groups", name="Setting", under=("Value",), short="Settings"
            ),
            Block(
                "Other groups",
                title="Other kinds of group",
                short="Other groups",
                columns=("Kind", "Groups", "Synced from on-premises", "Dynamic membership"),
                ungrouped=True,
            ),
        ),
        owner=_groups_owner,
    ),
    "group-membership": Paper(
        letter="It shows who is in each team, group and email list, including anybody from outside.",
        answer=_membership_answer,
        blocks=(
            Block(
                LISTS,
                title="Who is in each team, group and list",
                how="Send each owner their own, and ask who shouldn't be there. The spreadsheet has every name.",
                short="By group",
                colour="blue",
                noun="team, group or list",
                name="Name",
                under=("owners: {Owners}", "{Member list}", "{Note}"),
                figure="Members",
                group="Kind",
            ),
            Block(
                "By person",
                title="What each person is in",
                how="Use it when somebody changes job or leaves. It has the groups they were added to, not the ones "
                "they're in because a group is inside another.",
                short="By person",
                colour="blue",
                noun="person",
                only=lambda x: bool(amount(x.get("Teams and groups"))),
                name="Account",
                under=("{Member of}",),
                figure="Teams and groups",
                ungrouped=True,
                most=160,
            ),
            Block(
                "By person",
                title="People in no team, group or list",
                how="That's normal for a room or a shared mailbox. Anybody else may be missing emails and files.",
                short="In none",
                colour="slate",
                noun="person",
                only=lambda x: not amount(x.get("Teams and groups")),
                name="Account",
                ungrouped=True,
                most=160,
            ),
        ),
        beside=("Every membership",),
        owner=_membership_owner,
    ),
    "group-structure": Paper(
        letter="It shows whether your groups are in order, including any that give administrator rights.",
        answer=_structure_answer,
        figures=(),
        blocks=(
            Block(
                ADMINS,
                "Check who is in the groups that give admin rights",
                f"Everybody in one of [these groups]({LEARN}entra/identity/role-based-access-control/groups-concept) "
                "gets its admin roles, and its owners can add anybody. Take guests out, and make sure there's an "
                "owner.",
                short="Admin groups",
                colour="critical",
                noun="group",
                only=flagged,
                name="Group",
                under=("members: {Members}", "from outside: {Guests}", "owner {Owners}"),
                ungrouped=True,
            ),
            Block(
                RULES,
                "Get these rules working again",
                "Until you do, joiners aren't added and leavers aren't removed. Resume a paused rule in "
                "[Entra](groups). Microsoft stopped the memberOf preview, so write a rule that doesn't use it, or "
                f"[see what replaces it]({LEARN}entra/identity/users/groups-dynamic-rule-advanced).",
                short="Rules",
                colour="red",
                noun="rule",
                only=flagged,
                name="Group",
                under=("{Processing}", "{Rule}"),
                figure="Members",
                ungrouped=True,
            ),
            Block(
                EXPIRING,
                "Renew what's still used before it's deleted",
                f"Ask its owner, then [renew it]({LEARN}entra/identity/users/groups-lifecycle) in Entra. One in use "
                "renews itself, so these may be finished with. After it's deleted, you have 30 days to bring it back.",
                short="Expiring",
                colour="amber",
                noun="group",
                name="Group",
                under=("{Kind}", "owner {Owners}", "members: {Members}"),
                when="Expires",
                figure="Days left",
                ungrouped=True,
            ),
            Block(
                BLOCKED,
                "Take blocked accounts out of groups",
                "If one is ever unblocked, it gets all of this back. Leave it if the person is only away.",
                short="Blocked",
                colour="blue",
                noun="group",
                name="Group",
                under=("{Kind}", "{Blocked accounts}"),
                ungrouped=True,
            ),
            Block(
                EMPTY,
                "Delete empty groups nobody needs",
                "Check first that no policy, licence or app uses the group, because an empty one can still be in a "
                "rule.",
                short="Empty",
                colour="slate",
                noun="group",
                only=flagged,
                name="Group",
                under=("{Kind}", "{Membership}", "{Email}"),
                when="Created",
                ungrouped=True,
            ),
            Block(
                NESTED,
                "Flatten groups nested too deep",
                "Three levels or more, and nobody can tell who gets what. Add the people or the inner group straight "
                "to the group that gives the access.",
                short="Nested",
                colour="teal",
                noun="group",
                only=flagged,
                name="Group",
                under=("{Kind}", "holds {Groups inside}", "is in {Inside of}"),
                figure="Levels below",
                ungrouped=True,
            ),
            *(
                Block(
                    table,
                    title=title,
                    how=how,
                    short=short,
                    colour="slate",
                    noun="group",
                    only=lambda x: not flagged(x),
                    name="Group",
                    under=under,
                    ungrouped=True,
                )
                for table, title, short, how, under in (
                    (
                        ADMINS,
                        "Other admin groups",
                        "Other admin",
                        "Nothing wrong was found with these. Everybody in one gets its admin roles.",
                        ("members: {Members}", "owner {Owners}"),
                    ),
                    (
                        RULES,
                        "Rules that work",
                        "Rules, working",
                        "Entra keeps these up to date by itself.",
                        ("{Rule}", "members: {Members}"),
                    ),
                    (
                        EMPTY,
                        "Other empty groups",
                        "Other empty",
                        "New, or synced from Active Directory, where they may hold things that never reach Microsoft "
                        "365.",
                        ("{Kind}", "{Membership}"),
                    ),
                    (
                        NESTED,
                        "Other nested groups",
                        "Other nested",
                        "Everybody in the inner group gets what the outer one gives.",
                        ("holds {Groups inside}", "is in {Inside of}"),
                    ),
                )
            ),
            Block(
                "Every group",
                short="Every group",
                colour="slate",
                noun="group",
                columns=("Group", "Kind", "Membership", "Members", "Created", "Expires"),
                widths=(32, 24, 12, 10, 11, 11),
                ungrouped=True,
            ),
        ),
        owner=_structure_owner,
    ),
}
