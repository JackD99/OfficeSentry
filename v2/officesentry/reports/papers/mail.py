"""Papers about mailboxes, mail and domains."""

from __future__ import annotations

from ...text import plural
from .. import cover_pictures as pictures
from .. import cover_pictures_mail as mail_pictures
from ..cells import display
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, amount, blank, counted, number

LEARN = "https://learn.microsoft.com/"
TAKEN_OVER = LEARN + "defender-office-365/responding-to-a-compromised-email-account"
ALL_OF_THEM = "{shown} of {all}. We can send you them all."


def _all(r: Read, title: str) -> list[dict] | None:
    """Every row of a table, or None when the report has no such table or not all of it, so it can't be counted."""
    s = r.section(title)
    if s is None or s.matched > len(s.rows) or (s.uncut and len(s.uncut.rows) > len(s.rows)):
        return None
    return r.rows(title)


def _are(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _some(n: int, of: int, one: str, many: str) -> str:
    """ "Two of your 5 lists", "Both your lists", "All 3 of your lists" or "Your list", starting a sentence."""
    if of == 1:
        return f"Your {one}"
    if n == of:
        return f"Both your {many}" if n == 2 else f"All {of} of your {many}"
    return f"{number(n)} of your {of} {many}"


def _flag(*flags: str | None):
    return lambda row: row["flag"] in flags


def _names(cell) -> list[str]:
    return [x.strip() for x in str(cell).split(",") if x.strip()] if not blank(cell) else []


# -- Mail forwarding -------------------------------------------------------------------------------------------------


def _blocked(x: dict) -> bool:
    return str(x["Reaches outside"]).startswith("No")


def _certain(forwards: list[dict]) -> bool:
    """Whether these do get outside. When only some mailboxes may forward, the report can't say which are let out."""
    return all(str(x["Reaches outside"]) == "Yes" for x in forwards)


def _forwards(r: Read):
    """The forwards outside that can get there, those that can't, and everything else in the list."""
    rows = _all(r, "Forwarding")
    if rows is None or r.count("Forwarding outside") is None or r.count("Forwarding inside") is None:
        return None
    out = [x for x in rows if x["flag"] in ("high", "medium")]
    return [x for x in out if not _blocked(x)], [x for x in out if _blocked(x)], [x for x in rows if x not in out]


def _forwarding_answer(r: Read) -> Answer | None:
    found, n = _forwards(r), r.count("Forwarding outside")
    if not found or not n:
        return None
    leaves, stopped, _ = found
    inside, unsure = r.rows("Forwarding"), _flag("low")
    bits = [
        Bit("Can leave" if _certain(leaves) else "May get out", str(len(leaves)), len(leaves), "red"),
        Bit("Blocked on the way out", str(len(stopped)), len(stopped), "amber"),
        Bit("Turned off, or not known", str(sum(map(unsure, inside))), sum(map(unsure, inside)), "blue"),
        Bit(
            "To colleagues", str(sum(x["flag"] is None for x in inside)), sum(x["flag"] is None for x in inside), "teal"
        ),
    ]
    return Answer(
        f"{counted(n, 'mailbox')} {_are(n, 'forwards', 'forward')} outside",
        f"{plural(len(leaves) + len(stopped), 'forward')} to addresses outside the organisation"
        + (", and every one is blocked." if not leaves else "."),
        [b for b in bits if b.amount],
        ("Forwarding outside",),
    )


def _forwarding_owner(r: Read) -> Owner | None:
    found, n = _forwards(r), r.count("Forwarding outside")
    if not found or n is None:
        return None
    leaves, stopped, _ = found
    table = Table(
        "Where it's set to go",
        ("Mailbox", "Goes to"),
        [(str(x["Mailbox"]), str(x["Forwards to"])) for x in (*leaves, *stopped)],
        ALL_OF_THEM,
    )
    if not n:
        story = Story(
            "No email forwarded outside",
            "No mailbox passes its email on to an address outside the business.",
            lambda ink: mail_pictures.leaving(ink, 0),
            "Nothing is passed on automatically",
        )
        text = [
            "A mailbox can be set to send a copy of everything it gets to another address. It's handy, and it's also "
            "what somebody does who has got into a mailbox and wants to keep reading it.",
            "None of yours sends mail outside that way, so there's nothing for you to do. We keep checking.",
        ]
        return Owner(story, "", text, [("0", "mailboxes passing mail outside", "")])
    these = counted(n, "mailbox")
    why = (
        "Usually somebody set it up to read work email at home, or so that their bookkeeper gets the invoices. It's "
        "also what somebody does who has got into a mailbox and wants to keep reading it, so each one needs a reason."
    )
    if not leaves:
        return Owner(
            Story(
                "Forwarding outside is blocked",
                f"{these} {_are(n, 'tries', 'try')} to pass email to an outside address, and all of it is blocked.",
                lambda ink: mail_pictures.leaving(ink, 0),
                "Every attempt was stopped",
            ),
            "The business's settings stop email being passed outside automatically.",
            [
                why,
                "Because it's blocked, whoever wrote to you may get a message back saying their email couldn't be "
                "passed on. That looks odd to a customer, so it's worth switching off.",
            ],
            [(str(n), f"{_are(n, 'mailbox', 'mailboxes')} trying", ""), ("0", "getting through", "")],
            [],
            [
                Ask(
                    f"Switch {_are(len(stopped), 'it', 'them')} off",
                    "Nothing is lost, because none of that mail arrives now.",
                    "Tell us if somebody needs their email in another place, and we'll find a safer way.",
                )
            ],
            table,
        )
    sure = _certain(leaves)
    lost = [x for x in leaves if str(x["Keeps a copy"]) == "No"]
    text = [why, "Once an email is outside, you no longer decide who reads it, or how long it's kept."]
    if lost:
        text.append(
            f"{number(len(lost))} of them {_are(len(lost), 'keeps', 'keep')} no copy here. If you ever need that "
            "email back, for a complaint or a contract, it's only at the outside address."
        )
    return Owner(
        Story(
            f"{these} {_are(n, 'forwards', 'forward')} outside" if sure else f"{these} set to forward",
            f"{these} {_are(n, 'passes', 'pass')} email on to an address outside the business."
            if sure
            else f"{these} {_are(n, 'is', 'are')} set to pass email on to an address outside the business.",
            lambda ink: mail_pictures.leaving(ink, n),
            "Where your email is copied",
        ),
        "It happens by itself, every time an email arrives."
        if sure
        else "Some mailboxes here are allowed to and others aren't, so not all of it may be getting through.",
        text,
        [(str(n), f"{_are(n, 'mailbox', 'mailboxes')} set to do it", "")],
        [],
        [
            Ask(
                "Keep the ones you agreed to, and stop the rest",
                "We'd look into any that the person says they didn't set up, in case somebody else did.",
                "Look at the list and tell us which ones you know about.",
            ),
            Ask(
                "Let only named people do it",
                "After that, nobody can switch it on for themselves, and neither can somebody who has their password.",
                "Tell us whose work depends on it.",
            ),
        ],
        table,
    )


# -- Inbox rules -----------------------------------------------------------------------------------------------------


def _sends_on(x: dict) -> bool:
    return "Forwards to" in str(x["Why it stands out"]) or "Redirects to" in str(x["Why it stands out"])


def _rule(kind: str):
    def chosen(x: dict) -> bool:
        off = x["flag"] == "low"
        return off if kind == "off" else not off and _sends_on(x) == (kind == "sends")

    return chosen


def _rules_answer(r: Read) -> Answer | None:
    n, every = r.count("Rules to check"), r.count("Inbox rules")
    if not n or not every or n > every:
        return None
    bits = [Bit("To check", str(n), n, "red"), Bit("Nothing odd about them", str(every - n), every - n, "teal")]
    return Answer(
        f"{plural(n, 'rule')} to check",
        f"Out of {every:,} inbox rules. Somebody who has got into a mailbox often makes one, to hide replies or copy "
        "mail out.",
        [b for b in bits if b.amount],
        ("Rules to check", "Inbox rules"),
    )


def _rules_owner(r: Read) -> Owner | None:
    n, every, rows = r.count("Rules to check"), r.count("Inbox rules"), _all(r, "Rules to check")
    if n is None or every is None or rows is None:
        return None
    what = (
        "People set up rules in their email so that it sorts itself: newsletters into one folder, invoices into "
        "another. Somebody who breaks into a mailbox makes them too, to hide the replies they don't want seen."
    )
    if not n:
        return Owner(
            Story(
                "No suspicious inbox rules",
                f"Not one of the {every:,} automatic rules in your mailboxes looks out of place."
                if every
                else "Nobody has an automatic rule in their mailbox, so there are none to hide anything.",
                lambda ink: mail_pictures.letters(ink, max(every, 60), 0),
                "Nothing hides or forwards email",
            ),
            "",
            [what, "We found nothing like that here, so there's nothing for you to do. We keep checking."],
            [(f"{every:,}", "rules checked", "")],
        )
    out = [x for x in rows if _sends_on(x)]
    hide = [x for x in rows if not _sends_on(x)]
    text = [what]
    if hide:
        text.append(
            f"{number(len(hide))} of these {_are(len(hide), 'moves or deletes', 'move or delete')} email in a way "
            "that keeps it out of sight. If that wasn't the person's own doing, they could be missing messages, such "
            "as a query about a payment."
        )
    if out:
        text.append(
            f"{number(len(out))} {_are(len(out), 'sends', 'send')} email to an address outside the business. There "
            "may be a good reason, such as a bookkeeper who needs the invoices."
        )
    return Owner(
        Story(
            f"{counted(n, 'rule')} to ask about",
            f"{number(n)} of the {every:,} automatic rules in your mailboxes {_are(n, 'needs', 'need')} a reason.",
            lambda ink: mail_pictures.letters(ink, every, n),
            _are(n, "This rule needs a reason", "These rules need a reason"),
        ),
        "Most have an ordinary answer. The quickest way to find out is to ask.",
        text,
        [(f"{n:,}", "to ask about", ""), (f"{every:,}", "rules in all", "")],
        [],
        [
            Ask(
                f"Let us ask {_are(len({x['Mailbox'] for x in rows}), 'the person', 'each person on the list')}",
                "If they don't know the rule, we change their password that day and check what else was done.",
                "Tell them to expect our call, so they know it's really us.",
            )
        ],
        Table(
            "Whose they are",
            ("Mailbox", "Rule", "What it does"),
            [
                (
                    str(x["Mailbox"]),
                    f"“{x['Rule']}”",
                    "Sends mail outside" if _sends_on(x) else "Keeps mail out of sight",
                )
                for x in rows
            ],
            ALL_OF_THEM,
        ),
    )


# -- Mailbox permissions ---------------------------------------------------------------------------------------------

BY_PERSON = ("has the whole of {Full access}", "sends as {Send as}", "sends for {Send on behalf}", "{Other rights}")


def _permissions_answer(r: Read) -> Answer | None:
    people, boxes, odd = (r.count(x) for x in ("People with access", "Mailboxes others use", "Access to review"))
    if not people or boxes is None or odd is None or odd > people:
        return None
    bits = [
        Bit("Working here", str(people - odd), people - odd, "teal"),
        Bit("Closed, guest or outside accounts", str(odd), odd, "red"),
    ]
    return Answer(
        counted(people, "person"),
        f"can open {plural(boxes, 'mailbox')} that {_are(boxes, 'isn', 'aren')}'t their own, or send from "
        f"{_are(boxes, 'it', 'them')}.",
        [b for b in bits if b.amount],
        ("People with access", "Mailboxes others use", "Access to review"),
    )


def _permissions_owner(r: Read) -> Owner | None:
    people, boxes, odd = (r.count(x) for x in ("People with access", "Mailboxes others use", "Access to review"))
    rows = _all(r, "By person")
    if people is None or boxes is None or odd is None or rows is None:
        return None
    if not people:
        return Owner(
            Story(
                "No shared mailbox access",
                "Nobody can open a mailbox that isn't their own.",
                lambda ink: mail_pictures.leaving(ink, 0),
                "Nobody opens anybody else's",
            ),
            "",
            [
                "Mailboxes can be shared: an assistant reads a director's, or a team shares one for enquiries. We "
                "looked for that, and nobody has access to anybody else's.",
                "There's nothing for you to do.",
            ],
        )
    text = [
        f"Here, {plural(people, 'person')} can open {plural(boxes, 'mailbox')} that {_are(boxes, 'isn', 'aren')}'t "
        "their own, or send email as it. That's normal for an address such as accounts, which a team answers between "
        "them."
    ]
    figures = [
        (f"{people:,}", f"{_are(people, 'person', 'people')} with access", ""),
        (str(boxes), f"{_are(boxes, 'mailbox', 'mailboxes')} they can use", ""),
    ]
    odd_rows = [x for x in rows if x["flag"]]
    if not odd:
        text.append(
            "All of them have a working account here. Look at the list once a year, because people change jobs and "
            "keep what they had in the last one."
        )
        story = Story(
            "No unexpected mailbox access",
            f"{counted(people, 'person')} {_are(people, 'uses', 'use')} a mailbox that isn't their own, and all of "
            "them work here.",
            lambda ink: mail_pictures.rack(ink, 0),
            "Everybody with access works here",
        )
        return Owner(story, "", text, figures, [], [], _who_reads(r))
    text.append(
        f"{number(odd)} of them {_are(odd, 'isn', 'aren')}'t somebody you'd expect: a guest from another business, or "
        "an account that's closed. A closed account can't be used today, but the access comes back with it if it's "
        "ever opened again."
    )
    seen = {"Guest": "A guest from outside", "Sign-in blocked": "Account closed"}
    return Owner(
        Story(
            _are(odd, "One person's access to check", f"{number(odd)} people's access to check"),
            f"{number(odd)} of the {people:,} people who can use somebody else's mailbox "
            + ("is a guest, or has an account that's closed." if odd == 1 else "are guests, or have a closed account."),
            lambda ink: mail_pictures.rack(ink, odd),
            "Guests and closed accounts",
        ),
        "Mailboxes are shared one at a time, and hardly anybody remembers to undo it.",
        text,
        [*figures, (str(odd), "to look at", "")],
        [],
        [
            Ask(
                "Take that access away",
                "It takes minutes, and nobody who works here notices.",
                "Tell us if any of them still helps you, such as an accountant.",
            )
        ],
        Table(
            "Who to look at",
            ("Person", "Who they are", "Mailbox"),
            [
                (
                    _outside_name(x["Person"]),
                    seen.get(str(x["Account"]), str(x["Account"])),
                    ", ".join(
                        dict.fromkeys([*_names(x["Full access"]), *_names(x["Send as"]), *_names(x["Send on behalf"])])
                    ),
                )
                for x in odd_rows
            ],
            ALL_OF_THEM,
        ),
    )


def _outside_name(who) -> str:
    """A guest's own address, which their account's name has the wrong way round: "sam_shop.com#EXT#@client"."""
    name, guest, _ = str(who).partition("#EXT#")
    return "@".join(name.rsplit("_", 1)) if guest else name


def _who_reads(r: Read) -> Table | None:
    rows = r.rows("By mailbox")
    return Table(
        "Who can open what",
        ("Mailbox", "People"),
        [(str(x["Mailbox"]), ", ".join(_names(x["Full access"])[:4]) or "Only to send from") for x in rows],
        ALL_OF_THEM,
    )


# -- Shared mailboxes ------------------------------------------------------------------------------------------------

SHARED = "Shared and resource mailboxes"


def _shared_answer(r: Read) -> Answer | None:
    n, said, rows = r.count("Can be signed in to"), r.said("Can be signed in to"), _all(r, SHARED)
    if n is None or not rows or " of " not in said:
        return None
    unknown = sum(str(x["Sign-in allowed"]) == "Unknown" for x in rows)
    bits = [
        Bit("Can be signed in to", str(n), n, "red"),
        Bit("Not known", str(unknown), unknown, "slate"),
        Bit("Closed, as they should be", str(len(rows) - n - unknown), len(rows) - n - unknown, "teal"),
    ]
    if bits[2].amount < 0:
        return None
    say = "People reach these through their own account, so the mailbox's own sign-in should be blocked."
    return Answer(f"{said} can be signed in to", say, [b for b in bits if b.amount], ("Can be signed in to",))


def _shared_owner(r: Read) -> Owner | None:
    n, rows = r.count("Can be signed in to"), _all(r, SHARED)
    if n is None or not rows:
        return None
    unknown = [x for x in rows if str(x["Sign-in allowed"]) == "Unknown"]
    what = (
        "Shared mailboxes, such as info or accounts, are for a team. Each person opens them from their own account, "
        "so we always know who did what."
    )
    if not n:
        if unknown:
            return None
        return Owner(
            Story(
                "No shared mailbox sign-ins open",
                f"Not one of your {len(rows)} shared mailboxes and rooms can be signed in to on its own."
                if len(rows) > 1
                else "Your one shared mailbox can't be signed in to on its own.",
                lambda ink: pictures.doors(ink, 0),
                "Each is opened by its own team",
            ),
            "",
            [what, "The mailboxes have sign-ins of their own too, and all of those are closed. Nothing for you to do."],
        )
    text = [
        what,
        f"{number(n)} of them can also be opened directly, with a password of {_are(n, 'its', 'their')} own. Nobody "
        "is the owner of that password, so nobody would notice if it were guessed.",
    ]
    used = [x for x in rows if x["flag"] == "high"]
    if used:
        text.append(
            f"{number(len(used))} {_are(len(used), 'was', 'were')} signed in to in the last 30 days, so somebody "
            "uses it that way. We'd find out who first, and give them access from their own account."
        )
    return Owner(
        Story(
            f"{counted(n, 'mailbox')} open to sign-in",
            f"{_some(n, len(rows), 'shared mailbox', 'shared mailboxes and rooms')} can be signed in to directly.",
            lambda ink: pictures.doors(ink, n),
            _are(n, "A password nobody looks after", "Passwords nobody looks after"),
        ),
        "The team that uses it won't notice when it's closed.",
        text,
        [(f"{n} of {len(rows)}", "can be opened directly", "")],
        [],
        [
            Ask(
                f"Close {_are(n, 'that way in', 'those ways in')}",
                "Everybody who reads the mailbox today carries on as they do now.",
                "Tell us if a machine or a website signs in with one of these, such as a scanner that sends email.",
            )
        ],
        Table(
            "Which ones",
            ("Mailbox", "Last signed in to"),
            [(str(x["Mailbox"]), str(x["Last sign-in"])) for x in rows if str(x["Sign-in allowed"]) == "Yes"],
            ALL_OF_THEM,
        ),
    )


# -- Mailbox sizes, and how they grow --------------------------------------------------------------------------------

SIZES = "Mailboxes by size"
OLDER = "Mail older than two years then moves there by itself, unless the client has a retention policy of their own."


def _full(x: dict) -> float | None:
    return amount(x.get("Used"))


def _size_answer(r: Read) -> Answer | None:
    n, rows = r.count("Over 90% of quota"), _all(r, SIZES)
    if n is None or not rows:
        return None
    half = sum(50 <= (_full(x) or 0) < 90 and not x["flag"] for x in rows)
    unknown = sum(_full(x) is None for x in rows)
    left = len(rows) - n - half - unknown
    if left < 0:
        return None
    bits = [
        Bit("Over 90% full", str(n), n, "red"),
        Bit("Half to 90%", str(half), half, "amber"),
        Bit("Less than half", str(left), left, "teal"),
        Bit("No limit known", str(unknown), unknown, "slate"),
    ]
    big = f"{counted(n, 'mailbox')} nearly full" if n else "Nothing is nearly full"
    say = f"{plural(len(rows), 'mailbox')} hold {r.said('Total size')}. A full one can't send."
    return Answer(big, say, [b for b in bits if b.amount], ("Over 90% of quota", "Total size"))


def _size_owner(r: Read) -> Owner | None:
    n, rows, total = r.count("Over 90% of quota"), _all(r, SIZES), r.said("Total size")
    if n is None or not rows or not amount(total):
        return None
    every = len(rows)
    if not n:
        return Owner(
            Story(
                "No mailbox is nearly full",
                f"Not one of your {every:,} mailboxes is close to full.",
                lambda ink: mail_pictures.stuffed(ink, 0),
                "Nobody is about to run out",
            ),
            "",
            [
                "Each mailbox has a limit. When it's reached, that person can't send email until they've made room.",
                f"The largest of yours holds {r.said('Largest')}, which is well inside its limit. There's nothing "
                "for you to do, and we'll tell you before anybody gets close.",
            ],
            [(total, "of email", ""), (r.said("Largest"), "in the largest mailbox", "")],
        )
    tight = [x for x in rows if x["flag"]]
    plain = [x for x in tight if str(x["Archive"]) != "Yes"]
    text = [
        "Each mailbox has a limit. When it's reached, that person can't send email until they've made room, and it "
        "tends to happen on a busy day.",
    ]
    if plain:
        none = (
            f"Not one of these {n} has"
            if len(plain) == n > 1
            else f"{number(len(plain))} of these {_are(len(plain), 'has', 'have')} no"
        )
        text.append(
            ("It has no archive" if n == 1 else f"{none} {'an archive' if len(plain) == n else 'archive'}")
            + ". An archive is a second mailbox beside the first: older email moves there by itself, and stays easy to "
            "search."
        )
    asks = []
    if plain:
        asks.append(
            Ask(
                f"Give {_are(len(plain), 'it', 'them')} an archive",
                "Nothing is deleted, and older email can still be searched.",
                "Your go-ahead. We'd tell you first if one needs a licence that costs more.",
            )
        )
    if len(tight) > len(plain):
        asks.append(
            Ask(
                "Clear out what's large and old",
                f"{number(len(tight) - len(plain))} already {_are(len(tight) - len(plain), 'has', 'have')} an archive "
                "and still nearly fill up. Large attachments are usually why.",
                "Ask them to put an hour aside, and we'll show them what's taking the room.",
            )
        )
    return Owner(
        Story(
            f"{counted(n, 'mailbox')} almost full",
            f"{counted(n, 'mailbox')} {_are(n, 'is', 'are')} close to the point where {_are(n, 'it', 'they')} can't "
            "send any more.",
            lambda ink: mail_pictures.stuffed(ink, n),
            "A full mailbox can't send",
        ),
        f"The other {every - n:,} have room." if every - n > 1 else "",
        text,
        [(str(n), f"{_are(n, 'mailbox', 'mailboxes')} over 90% full", ""), (total, "of email in all", "")],
        [],
        asks,
        Table(
            "Which ones",
            ("Mailbox", "Holds", "Full"),
            [(str(x["Mailbox"]), str(x["Size"]), str(x["Used"])) for x in tight],
            ALL_OF_THEM,
        ),
    )


GROWTH, MONTHS = "Growth by mailbox", "Total size by month"


def _trend_answer(r: Read) -> Answer | None:
    change, total = r.said("Change in the last month"), r.said("Total mailbox size")
    if amount(change.lstrip("+-")) is None or not amount(total):
        return None
    say = f"in the last month. All the mailboxes together hold {total}."
    return Answer(change, say, [], ("Change in the last month", "Total mailbox size"))


def _trend_owner(r: Read) -> Owner | None:
    change, total, full = (
        r.said("Change in the last month"),
        r.said("Total mailbox size"),
        r.count("Full within 90 days"),
    )
    months = [(str(x["Month"]), str(x["Total size"])) for x in _all(r, MONTHS) or ()]
    if amount(change.lstrip("+-")) is None or full is None or not amount(total) or len(months) < 2:
        return None
    sizes = [amount(size) or 0 for _, size in reversed(months)]
    soon = [x for x in _all(r, GROWTH) or () if x["flag"]]
    grew = not change.startswith("-")
    text = [
        f"Your mailboxes hold {total} of email between them, {change.lstrip('+-')} {'more' if grew else 'less'} than "
        "a month ago. The amount doesn't cost you anything by itself. It matters because each mailbox has a limit, and "
        "a full one can't send."
    ]
    asks = []
    if full:
        text.append(
            f"At the rate {_are(full, 'it grows', 'they grow')} now, {plural(full, 'mailbox')} will be "
            f"full within three months, or {_are(full, 'is', 'are')} already."
        )
        asks.append(
            Ask(
                "Make room before it matters",
                "Older email moves into an archive beside the mailbox, where it can still be searched.",
                "Your go-ahead. We'd tell you first if it needs a different licence.",
            )
        )
    else:
        text.append("None of them will fill up in the next three months at this rate, so there's nothing to do now.")
    dated = [(str(x["Mailbox"]), str(x["Size now"]), str(x["Forecast full"])) for x in soon]
    return Owner(
        Story(
            f"{counted(full, 'mailbox')} {_are(full, 'is', 'are')} filling up"
            if full
            else "No mailbox filling up soon",
            f"{counted(full, 'mailbox')} will be full within three months, or {_are(full, 'is', 'are')} already."
            if full
            else f"Your mailboxes hold {total}, and none will fill up in the next three months.",
            lambda ink: mail_pictures.stacks(ink, sizes),
            f"{total} of email held",
        ),
        "",
        text,
        [(change, "in the last month", ""), (total, "of email in all", "")],
        [],
        asks,
        Table("The next to fill up", ("Mailbox", "Holds", "Full on"), dated, ALL_OF_THEM)
        if dated
        else Table("Month by month", ("Month", "Email held"), months, "The last {shown} of {all} months."),
    )


# -- Holds and archives ----------------------------------------------------------------------------------------------

EVERY_BOX, GONE = "Every mailbox", "Leavers without a hold"


def _held(x: dict) -> bool:
    return str(x["Litigation hold"]) == "Yes" or str(x["Retention or eDiscovery hold"]) == "Yes"


def _holds_answer(r: Read) -> Answer | None:
    rows, said = _all(r, EVERY_BOX), r.said("Mailboxes on litigation hold")
    if not rows or " of " not in said:
        return None
    legal = sum(str(x["Litigation hold"]) == "Yes" for x in rows)
    other = sum(_held(x) for x in rows) - legal
    unread = sum(not _held(x) and str(x["Retention or eDiscovery hold"]) == "Not read" for x in rows)
    none = len(rows) - legal - other - unread
    bits = [
        Bit("Litigation hold", str(legal), legal, "teal"),
        Bit("Another kind of hold", str(other), other, "blue"),
        Bit("Not read", str(unread), unread, "slate"),
        Bit("No hold", str(none), none, "free"),
    ]
    say = "A hold keeps mail even when somebody deletes it, or their account goes."
    return Answer(f"{said} on litigation hold", say, [b for b in bits if b.amount], ("Mailboxes on litigation hold",))


def _holds_owner(r: Read) -> Owner | None:
    n, said, rows = r.count("Leavers' mailboxes without a hold"), r.said("Mailboxes on litigation hold"), _all(r, GONE)
    held = r.count("Mailboxes on litigation hold")
    if n is None or held is None or rows is None:
        return None
    everyone = said.partition(" of ")[2]
    kept = (
        f"{number(held)} of your {everyone} mailboxes {_are(held, 'is', 'are')} set to keep everything for legal "
        "reasons, even what somebody deletes."
        if held
        else "None of your mailboxes is set to keep everything for legal reasons."
    )
    if not n:
        return Owner(
            Story(
                "No leaver's email at risk",
                "Nobody who has left has a mailbox here that isn't being kept.",
                lambda ink: mail_pictures.drawers(ink, 0),
                "Nobody left without a hold",
            ),
            "",
            [
                kept,
                "When somebody leaves, their email goes with their account unless it's kept on purpose. We found "
                "nobody like that, so there's nothing for you to do. Tell us if you have to keep email for a certain "
                "number of years, and we'll check that it is.",
            ],
            [(said, "mailboxes kept in full", "")],
        )
    return Owner(
        Story(
            _are(n, "One leaver's email isn't kept", f"{number(n)} leavers' email isn't kept"),
            f"{counted(n, 'mailbox')} of somebody who looks to have left {_are(n, 'isn', 'aren')}'t set to be kept."
            if n == 1
            else f"{counted(n, 'mailbox')} of people who look to have left aren't set to be kept.",
            lambda ink: mail_pictures.drawers(ink, n),
            "It goes with the account",
        ),
        "The email is still there today. It goes when the account is deleted.",
        [
            "When somebody leaves, their email goes with their account unless it's kept on purpose. You may want it "
            "later: for a customer who says something was agreed, or a question about an invoice.",
            kept + " You may have to keep some for longer than you'd like, or for less time than you do.",
        ],
        [(str(n), "to decide on", ""), (said, "mailboxes kept in full", "")],
        [],
        [
            Ask(
                f"Decide about {_are(n, 'this one', 'each of these')}",
                "If you want it, we keep it before the account goes, and if not, we can take the licence back.",
                "Keep, or let go, for each name listed.",
            )
        ],
        Table(
            "Whose they are",
            ("Mailbox", "Why we ask", "Holds"),
            [
                (
                    str(x["Mailbox"]),
                    "Account closed"
                    if str(x["Why it looks like a leaver"]) == "Sign-in blocked"
                    else "Turned into a shared mailbox",
                    str(x["Mailbox size"]),
                )
                for x in rows
            ],
            ALL_OF_THEM,
        ),
    )


# -- Mailbox auditing ------------------------------------------------------------------------------------------------


def _auditing_answer(r: Read) -> Answer | None:
    state, n = r.said("On by default"), r.count("Mailboxes")
    if state not in ("On", "Off") or not n:
        return None
    if state == "On":
        say = (
            f"It covers the organisation, whatever the {plural(n, 'mailbox')} say themselves. There's nothing to "
            "change. Rooms and equipment aren't covered by it, and neither is anybody given a bypass, which this can't "
            "see."
        )
        return Answer("Mailbox auditing is on", say, [], ("On by default", "Mailboxes", "Flag off", "Flag unknown"))
    say = f"Nothing that's done in the {plural(n, 'mailbox')} is recorded, even where the mailbox says it is."
    return Answer("Mailbox auditing is off", say, [], ("On by default", "Mailboxes", "Flag off", "Flag unknown"))


def _auditing_owner(r: Read) -> Owner | None:
    state, n = r.said("On by default"), r.count("Mailboxes")
    if state not in ("On", "Off") or not n:
        return None
    what = (
        "Microsoft can keep a record of what's done in a mailbox: who opened it, what they deleted, and whether they "
        "sent something as somebody else. Nobody looks at it day to day."
    )
    if state == "On":
        return Owner(
            Story(
                "Mailbox activity is recorded",
                "Your business keeps a record of what's done in its mailboxes.",
                lambda ink: mail_pictures.logbook(ink, True),
                "The record is switched on",
            ),
            "",
            [
                what,
                "It matters on the day something goes wrong. If somebody gets into a mailbox, the record is how we "
                "tell which emails they saw, and so whether you have to tell anybody.",
                "Yours is on, so there's nothing for you to do.",
            ],
            [(f"{n:,}", "mailboxes here", "")],
        )
    return Owner(
        Story(
            "Mailbox activity isn't recorded",
            "Nobody could tell you what was done in your mailboxes last week.",
            lambda ink: mail_pictures.logbook(ink, False),
            "The record is switched off",
        ),
        "Microsoft switches this on for everybody. Here, it's been switched off.",
        [
            what,
            "It matters on the day something goes wrong. If somebody gets into a mailbox, the record is how we tell "
            "which emails they saw, and so whether you have to tell anybody. Without it we'd have to assume the worst.",
        ],
        [(f"{n:,}", "mailboxes with no record", "")],
        [],
        [
            Ask(
                "Switch it back on",
                "It costs nothing, and nobody notices. It only records from the day it's switched on.",
                "Your go-ahead, unless you know why it was switched off.",
            )
        ],
    )


# -- Mail apps -------------------------------------------------------------------------------------------------------

OLD_OUTLOOK, OLD_WAYS, PAID = (
    "People on an unsupported Outlook",
    "POP, IMAP and SMTP apps",
    "Licence includes desktop Outlook",
)


def _apps_answer(r: Read) -> Answer | None:
    old, desktop, users = (r.count(x) for x in ("Unsupported Outlook", "Desktop Outlook", "Mail app users"))
    if old is None or desktop is None or users is None or old > desktop or not users:
        return None
    if not old:
        return None
    bits = [
        Bit("On an unsupported Outlook", str(old), old, "red"),
        Bit("On another version", str(desktop - old), desktop - old, "free"),
    ]
    return Answer(
        f"{old} of {desktop} on an old Outlook",
        f"{plural(desktop, 'person')} {_are(desktop, 'uses', 'use')} Outlook on a computer. These versions get no "
        "security fixes any more.",
        [b for b in bits if b.amount],
        ("Unsupported Outlook", "Desktop Outlook"),
    )


def _apps_owner(r: Read) -> Owner | None:
    old, ways, users = (r.count(x) for x in ("Unsupported Outlook", "POP, IMAP or SMTP", "Mail app users"))
    people = _all(r, OLD_OUTLOOK)
    if old is None or ways is None or not users or people is None:
        return None
    if not old:
        text = [
            f"We looked at what the {users:,} people who used email in the last 30 days read it with. Nobody is on "
            "an Outlook that we know Microsoft has stopped fixing."
        ]
        versions = r.rows("Outlook versions")
        unknown = sum(amount(x["People"]) or 0 for x in versions if str(x["Support"]) == "Not known")
        if unknown:
            text.append(
                f"Microsoft couldn't say which Outlook {plural(int(unknown), 'person')} used, so we can't either."
            )
        asks = []
        if ways:
            text.append(_older_ways(ways))
            asks.append(_older_ask())
        else:
            text.append("There's nothing for you to do.")
        return Owner(
            Story(
                "No outdated Outlook found",
                "Nobody is on an Outlook that we know has stopped getting security fixes.",
                lambda ink: pictures.laptops(ink, 0),
                "Nobody seen on an old version",
            ),
            "",
            text,
            [(f"{users:,}", "people using email", ""), (str(ways), "using older ways to read it", "")],
            [],
            asks,
        )
    paid = sum(str(x[PAID]) == "Yes" for x in people)
    text = [
        "Outlook reads whatever anybody sends it. That's why it needs fixing as new tricks are found, and these "
        f"{_are(old, 'copy', 'copies')} stopped being fixed when Microsoft ended support for "
        f"{_are(old, 'it', 'them')}. {_are(old, 'It still works', 'They still work')}, so nobody would know."
    ]
    if paid:
        text.append(
            f"{'All' if paid == old and old > 1 else number(paid)} of them already {_are(paid, 'has', 'have')} a "
            "licence that includes the current Outlook. You're paying for it, and it only has to be installed."
        )
    if ways:
        text.append(_older_ways(ways))
    asks = [
        Ask(
            f"Update {_are(old, 'this person', 'these people')}",
            "It means installing the current one, and they keep their email and calendar."
            if paid == old
            else "It means installing the current one. Where the licence doesn't include Outlook, we'd suggest "
            "the version in the browser, or tell you what a licence costs.",
            "Tell us if any of them depends on an add-on, such as one from your accounts system.",
        )
    ]
    if ways:
        asks.append(_older_ask())
    return Owner(
        Story(
            f"{counted(old, 'person')} on outdated Outlook",
            f"{counted(old, 'person')} {_are(old, 'reads', 'read')} email in an Outlook that no longer gets security "
            "fixes.",
            lambda ink: pictures.laptops(ink, old),
            "Outlook without security fixes",
        ),
        "",
        text,
        [(str(old), "on an old Outlook", ""), (f"{users:,}", "people using email", "")],
        [],
        asks,
        Table(
            "Who has it",
            ("Person", "Version", "Fixes ended"),
            [(str(x["Person"]), str(x["Outlook"]), str(x["Support ended"])) for x in people],
            ALL_OF_THEM,
        ),
    )


def _older_ways(n: int) -> str:
    return (
        f"{counted(n, 'person')} also {_are(n, 'uses', 'use')} an older kind of connection, usually an app on a phone "
        "or a scanner that sends email. Those are harder to protect than Outlook is."
    )


def _older_ask() -> Ask:
    return Ask(
        "Move off the older connections",
        "Once nobody needs them we can switch them off, and there's one less way in.",
        "Ask those people what they use, or let us.",
    )


FIRST = {
    "mailboxes": Paper(
        letter="It shows which mailboxes pass email on by themselves, where it goes, and what stops it leaving the "
        "business.",
        answer=_forwarding_answer,
        blocks=(
            Block(
                "Forwarding",
                "Stop the forwards nobody approved",
                "Ask each person about the address. To stop a mailbox's own forwarding, open it in the [Exchange admin "
                "centre](mailboxes) and choose Manage email forwarding. They delete a rule in Outlook themselves. If "
                f"they don't know about it, treat the [account as taken over]({TAKEN_OVER}) first.",
                short="Going out",
                colour="red",
                noun="forward",
                only=lambda x: x["flag"] in ("high", "medium") and not _blocked(x),
                name="Mailbox",
                under=(
                    "to {Forwards to}",
                    "{Set by}",
                    "gets outside: {Reaches outside}",
                    "copy kept here: {Keeps a copy}",
                ),
                ungrouped=True,
            ),
            Block(
                "Forwarding",
                "Switch off the forwards that only bounce",
                "The policy blocks these, so whoever wrote can get a bounce message. Ask who set each one up and why. "
                "It's still a sign of a [taken over account](" + TAKEN_OVER + ") if they don't know.",
                short="Blocked",
                colour="amber",
                noun="forward",
                only=lambda x: x["flag"] in ("high", "medium") and _blocked(x),
                name="Mailbox",
                under=("to {Forwards to}", "{Set by}"),
                ungrouped=True,
            ),
            Block(
                "What stops forwarding",
                "Allow forwarding only for the people who need it",
                "In [Microsoft Defender](defender), go to Policies & rules, Threat policies, Anti-spam. Set Automatic "
                "forwarding rules to Off in the default outbound policy, and make a custom outbound policy for the "
                "named few. Anybody left out starts to bounce straight away.",
                short="The policy",
                colour="amber",
                noun="policy",
                only=_flag("medium"),
                name="Setting",
                under=("{Applies to}", "{Automatic forwarding outside}"),
            ),
            Block(
                "Forwarding",
                "Tidy up forwards that do nothing, or can't be named",
                "Each is turned off, or goes to somebody Exchange couldn't name. Delete it if nobody misses it.",
                short="Loose ends",
                colour="blue",
                noun="forward",
                only=_flag("low"),
                name="Mailbox",
                under=("to {Forwards to}", "{Set by}"),
            ),
            Block(
                "Forwarding",
                title="Forwards to colleagues",
                short="Inside",
                only=_flag(None),
                name="Mailbox",
                under=("to {Forwards to}", "{Set by}"),
            ),
            Block(
                "What stops forwarding",
                title="What lets mail out, and what stops it",
                short="Settings",
                only=_flag(None, "low"),
                name="Setting",
                under=("{Applies to}", "{Automatic forwarding outside}"),
                ungrouped=True,
            ),
        ),
        owner=_forwarding_owner,
    ),
    "inbox-rules": Paper(
        letter="It shows the automatic rules in your people's mailboxes, and any that hide email or send it outside.",
        answer=_rules_answer,
        beside=("Rules that send mail elsewhere",),
        blocks=(
            Block(
                "Rules to check",
                "Ask about the rules that hide mail",
                "Phone the person: whoever made the rule could be reading their email. If they don't know it, reset "
                f"their password and follow Microsoft's steps for a [taken over account]({TAKEN_OVER}). Note what the "
                "rule does before you delete it, because it shows what they were after.",
                short="Hiding mail",
                colour="critical",
                noun="rule",
                only=_rule("hides"),
                name="Mailbox",
                under=("rule “{Rule}”", "{Why it stands out}", "{What it does}"),
                ungrouped=True,
            ),
            Block(
                "Rules to check",
                "Find out why these send mail outside",
                "Ask the person and their manager whether it's needed. If it is, a shared mailbox or a policy for that "
                "one person is safer. If they don't know about it, treat the "
                f"[account as taken over]({TAKEN_OVER}).",
                short="Sending out",
                colour="red",
                noun="rule",
                only=_rule("sends"),
                name="Mailbox",
                under=("rule “{Rule}”", "{What it does}"),
                ungrouped=True,
            ),
            Block(
                "Rules to check",
                "Delete the risky rules that are turned off",
                "They do nothing now, but one click turns them back on. The person deletes them in Outlook, under "
                "Rules.",
                short="Turned off",
                colour="blue",
                noun="rule",
                only=_rule("off"),
                name="Mailbox",
                under=("rule “{Rule}”", "{Why it stands out}"),
            ),
            Block(
                "All inbox rules",
                title="Every rule that's turned on",
                short="Every rule",
                only=lambda x: str(x["Enabled"]) != "No",
                name="Mailbox",
                under=("“{Rule}”", "{Conditions}", "{Actions}"),
                ungrouped=True,
            ),
            Block(
                "All inbox rules",
                title="Rules that are turned off",
                short="Off",
                only=lambda x: str(x["Enabled"]) == "No",
                name="Mailbox",
                under=("“{Rule}”", "{Conditions}", "{Actions}"),
                ungrouped=True,
            ),
        ),
        owner=_rules_owner,
    ),
    "mailbox-permissions": Paper(
        letter="It shows who can open or send from a mailbox that isn't their own.",
        answer=_permissions_answer,
        beside=("Every permission",),
        blocks=(
            Block(
                "By person",
                "Take access away from people outside",
                "Open each mailbox in the [Exchange admin centre](mailboxes), choose Manage mailbox delegation, and "
                "remove them from every permission it lists. Ask the mailbox's owner first: an accountant may still "
                "need it, and a shared folder or a Microsoft 365 group does the same more safely.",
                short="Outside",
                colour="red",
                noun="person",
                only=_flag("critical", "high"),
                name="Person",
                under=("{Account}", *BY_PERSON),
                ungrouped=True,
            ),
            Block(
                "By person",
                "Take access away from blocked accounts",
                "They can't use it while sign-in is blocked, but it comes back if the account does. Remove them under "
                "Manage mailbox delegation in the [Exchange admin centre](mailboxes), and check somebody else still "
                "looks after the mailbox.",
                short="Blocked",
                colour="amber",
                noun="person",
                only=_flag("medium"),
                name="Person",
                under=BY_PERSON,
                ungrouped=True,
            ),
            Block(
                "By person",
                "Clear up names that aren't in the directory",
                "These are usually accounts that were deleted. Remove them the same way, in the "
                "[Exchange admin centre](mailboxes).",
                short="No account",
                colour="blue",
                noun="name",
                only=_flag("low"),
                name="Person",
                under=BY_PERSON,
                ungrouped=True,
            ),
            Block(
                "By mailbox",
                title="Who can use each mailbox",
                short="By mailbox",
                name="Mailbox",
                under=(
                    "opened by {Full access}",
                    "sent as by {Send as}",
                    "sent on behalf of by {Send on behalf}",
                    "{Other rights}",
                ),
                ungrouped=True,
            ),
            Block(
                "By person",
                title="People with a working account, and what they can use",
                short="By person",
                only=_flag(None),
                name="Person",
                under=BY_PERSON,
            ),
        ),
        owner=_permissions_owner,
    ),
    "shared-mailboxes": Paper(
        letter="It shows your shared mailboxes and rooms, who uses them, and whether anybody can sign in to them "
        "directly.",
        answer=_shared_answer,
        blocks=(
            Block(
                SHARED,
                "Find out who signs in to these, then block it",
                "Somebody signed in directly in the last 30 days. Look at the sign-ins in [Microsoft Entra](people), "
                "give that person access from their own account, then block the mailbox's. If nobody knows who it was, "
                f"treat the [account as taken over]({TAKEN_OVER}).",
                short="In use",
                colour="critical",
                noun="mailbox",
                only=_flag("critical", "high"),
                name="Mailbox",
                under=("{Type}", "opened by {Full access}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                SHARED,
                "Block sign-in on these mailboxes",
                "In the Microsoft 365 admin centre, find the account under Active users and choose Block sign-in. "
                "People who open the mailbox from their own account notice nothing. Check first that no scanner or "
                "website sends email with its password.",
                short="Block sign-in",
                colour="amber",
                noun="mailbox",
                only=_flag("medium"),
                name="Mailbox",
                under=("{Type}", "opened by {Full access}"),
                when="Last sign-in",
                ungrouped=True,
            ),
            Block(
                SHARED,
                title="The others, and who uses them",
                short="The others",
                only=_flag(None, "low"),
                name="Mailbox",
                under=(
                    "{Type}",
                    "sign-in allowed: {Sign-in allowed}",
                    "opened by {Full access}",
                    "sent as by {Send as}",
                ),
                figure="Size",
                ungrouped=True,
            ),
        ),
        owner=_shared_owner,
    ),
    "mailbox-size": Paper(
        letter="It shows how full each mailbox is, and which ones are close to the point where they can't send.",
        answer=_size_answer,
        blocks=(
            Block(
                SIZES,
                "Turn on an archive for these",
                "In the [Exchange admin centre](mailboxes), open the mailbox, Others, Manage mailbox archive. "
                + OLDER
                + " It needs Exchange Online Plan 2 or the archiving add-on, and it isn't instant: ask them to clear "
                "large attachments today.",
                short="Nearly full",
                colour="red",
                noun="mailbox",
                only=lambda x: bool(x["flag"]) and str(x["Archive"]) != "Yes",
                name="Mailbox",
                under=("{Type}", "{Size} of {Stops sending at}", "deleted items kept {Recoverable items}"),
                figure="Used",
                ungrouped=True,
            ),
            Block(
                SIZES,
                "Find out why the archive isn't making room",
                "By default it only takes mail older than two years. Look at the mailbox's retention policy, or ask "
                "the person to clear large attachments. A shorter [retention tag]"
                f"({LEARN}purview/archive-mailboxes) moves mail sooner.",
                short="Archive on",
                colour="amber",
                noun="mailbox",
                only=lambda x: bool(x["flag"]) and str(x["Archive"]) == "Yes",
                name="Mailbox",
                under=("{Type}", "{Size} of {Stops sending at}", "deleted items kept {Recoverable items}"),
                figure="Used",
                ungrouped=True,
            ),
            Block(
                SIZES,
                title="Mailboxes with room",
                short="With room",
                only=_flag(None),
                name="Mailbox",
                under=("{Used} of {Stops sending at}", "archive: {Archive}"),
                figure="Size",
                most=20,
            ),
        ),
        owner=_size_owner,
    ),
    "mailbox-trend": Paper(
        letter="It shows how fast your mailboxes are growing, and when each one will be full.",
        answer=_trend_answer,
        blocks=(
            Block(
                GROWTH,
                "Make room in the ones about to fill up",
                "Turn on the archive in the [Exchange admin centre](mailboxes): open the mailbox, then Others, Manage "
                "mailbox archive. " + OLDER + " The dates assume they keep growing as they have.",
                short="Filling up",
                colour="red",
                noun="mailbox",
                only=lambda x: bool(x["flag"]),
                name="Mailbox",
                under=("{Size now} of {Stops sending at}", "grows {Growth a month} a month"),
                when="Forecast full",
                ungrouped=True,
            ),
            Block(
                GROWTH,
                how="Fastest first. The dates assume each one keeps growing as it has.",
                title="How fast the others grow",
                short="The others",
                only=_flag(None),
                name="Mailbox",
                under=("{Size now} now", "full: {Forecast full}"),
                figure="Growth a month",
                most=20,
            ),
            Block(
                MONTHS, title="Month by month", short="By month", name="Month", under=("{Change}",), figure="Total size"
            ),
        ),
        owner=_trend_owner,
    ),
    "mailbox-holds": Paper(
        letter="It shows which mailboxes are set to keep everything, and whether the email of people who have left is "
        "among them.",
        answer=_holds_answer,
        blocks=(
            Block(
                GONE,
                "Decide what happens to leavers' mail",
                "Ask the client whether it has to be kept. To keep it, turn on "
                f"[litigation hold]({LEARN}microsoft-365/admin/misc/create-litigation-hold-mac) before you remove the "
                "licence: the account's Mail tab in the Microsoft 365 admin centre, then Manage litigation hold. It "
                "needs Exchange Online Plan 2 or the archiving add-on. Deleting the account without a hold loses the "
                "mail after 30 days.",
                short="Leavers",
                colour="amber",
                noun="mailbox",
                name="Mailbox",
                under=("{Type}", "{Why it looks like a leaver}", "archive: {Archive}"),
                figure="Mailbox size",
                ungrouped=True,
            ),
            Block(
                "Large mailboxes without an archive",
                "Turn on an archive for the largest",
                "In the [Exchange admin centre](mailboxes), open the mailbox, Others, Manage mailbox archive. " + OLDER,
                short="Archives",
                colour="blue",
                noun="mailbox",
                name="Mailbox",
                under=("{Type}", "{Mailbox size} of {Stops sending at}"),
                figure="Used",
                ungrouped=True,
            ),
            Block(
                EVERY_BOX,
                how="Mail in these is kept even when somebody deletes it.",
                title="On litigation hold",
                short="Litigation hold",
                only=lambda x: str(x["Litigation hold"]) == "Yes",
                name="Mailbox",
                under=("{Type}", "{Account}", "archive: {Archive}"),
                figure="Mailbox size",
                colour="slate",
                ungrouped=True,
            ),
            Block(
                EVERY_BOX,
                how="A retention policy or an eDiscovery case covers these, and sets how much is kept and "
                "for how long.",
                title="Kept another way",
                short="Other holds",
                only=lambda x: _held(x) and str(x["Litigation hold"]) != "Yes",
                name="Mailbox",
                under=("{Type}", "{Account}", "archive: {Archive}"),
                figure="Mailbox size",
                colour="slate",
                ungrouped=True,
            ),
            Block(
                EVERY_BOX,
                title="Mailboxes with no hold we know of",
                short="No hold",
                how="Nothing we can see keeps this mail once somebody deletes it for good.",
                only=lambda x: not _held(x),
                name="Mailbox",
                under=("{Type}", "{Account}", "another hold: {Retention or eDiscovery hold}", "archive: {Archive}"),
                figure="Mailbox size",
                colour="slate",
                ungrouped=True,
                most=10,
            ),
        ),
        owner=_holds_owner,
    ),
    "mailbox-auditing": Paper(
        letter="It shows whether a record is kept of what's done in your mailboxes.",
        answer=_auditing_answer,
        beside=("Mailbox settings",),
        elsewhere=("Organisation",),
        blocks=(
            Block(
                "Organisation",
                "Turn mailbox auditing back on",
                "Nothing in the admin centres does it. In Exchange Online PowerShell, run Set-OrganizationConfig "
                "-AuditDisabled $false, then check with Get-OrganizationConfig. Microsoft explains "
                f"[what it records]({LEARN}purview/audit-mailboxes). It only records from then on.",
                short="Turn it on",
                colour="red",
                noun="setting",
                only=lambda x: str(x["State"]) == "Off",
                name="Setting",
                under=("{State}",),
            ),
        ),
        owner=_auditing_owner,
    ),
    "mail-apps": Paper(
        letter="It shows what your people read their email with, and whether it still gets security fixes.",
        answer=_apps_answer,
        beside=("Everyone's mail apps",),
        blocks=(
            Block(
                OLD_OUTLOOK,
                "Install the Outlook they already have a licence for",
                "Take the old Office off first, then install Microsoft 365 Apps. [Microsoft's upgrade guide]"
                f"({LEARN}microsoft-365-apps/end-of-support/plan-upgrade-older-versions-office) covers doing it for "
                "many at once. Ask about add-ins, because an old one may not load in the new version.",
                short="Licence held",
                colour="red",
                noun="person",
                only=lambda x: str(x[PAID]) == "Yes",
                name="Person",
                under=("{Outlook}", "support ended {Support ended}"),
                when="Last used email",
                ungrouped=True,
            ),
            Block(
                OLD_OUTLOOK,
                "Find another way for people whose licence has no Outlook",
                "Their licence doesn't include desktop Outlook, so updating means a different licence. Outlook on the "
                "web costs nothing more and may be enough.",
                short="No licence",
                colour="amber",
                noun="person",
                only=lambda x: str(x[PAID]) != "Yes",
                name="Person",
                under=("{Outlook}", "support ended {Support ended}"),
                when="Last used email",
                ungrouped=True,
            ),
            Block(
                OLD_WAYS,
                "Move people off POP, IMAP and SMTP",
                "Ask what uses it: often an old phone app or a scanner. When nothing does, open the mailbox in the "
                "[Exchange admin centre](mailboxes), choose Manage email apps settings, turn IMAP and POP3 off. SMTP "
                "is Authenticated SMTP, under the person's Mail tab in the Microsoft 365 admin centre.",
                short="Older apps",
                colour="amber",
                noun="person",
                name="Person",
                under=("uses {Uses}", "also {Also uses}"),
                when="Last used email",
                ungrouped=True,
            ),
            Block(
                "Outlook versions",
                how="What people connected with in the last 30 days.",
                title="Every version of Outlook in use",
                short="Versions",
                columns=("Outlook", "On", "People", "Support"),
                ungrouped=True,
            ),
        ),
        owner=_apps_owner,
    ),
}


# -- What's caught ---------------------------------------------------------------------------------------------------

CLICKED, LOOSE, LET_PAST = "Dangerous links clicked", "Weaker than Microsoft recommends", "Allowed past the filter"
CAUGHT = ("Phishing caught", "Malware caught", "Spam caught")


def _threats_answer(r: Read) -> Answer | None:
    phishing, malware, spam = (r.count(x) for x in CAUGHT)
    if phishing is None or malware is None or spam is None:
        return None
    n = phishing + malware + spam
    bits = [
        Bit("Phishing", f"{phishing:,}", phishing, "red"),
        Bit("Malware", f"{malware:,}", malware, "critical"),
        Bit("Spam", f"{spam:,}", spam, "slate"),
    ]
    return Answer(
        f"{n:,} {_are(n, 'email', 'emails')} caught",
        "In the last 90 days. Most were held or sent to Junk.",
        [b for b in bits if b.amount],
        CAUGHT,
    )


def _threats_owner(r: Read) -> Owner | None:
    phishing, malware, spam = (r.count(x) for x in CAUGHT)
    if phishing is None or malware is None or spam is None:
        return None
    bad, n = phishing + malware, phishing + malware + spam
    opened, loose, past = (
        r.count(x) for x in ("Blocked links possibly opened", "Settings below Standard", "Allowed past the filter")
    )
    text = [
        "A dangerous email pretends to come from a bank, a supplier or somebody you work with. It wants a password, a "
        "payment, or one click."
    ]
    asks = []
    if opened:
        text.append(
            f"{counted(opened, 'link')} that {_are(opened, 'was', 'were')} blocked may have been opened anyway. We "
            "can't tell from here whether a password was typed, so it's worth asking."
        )
        asks.append(
            Ask(
                f"Ask about the {_are(opened, 'link', 'links')}",
                "If a password was typed, we change it and check what else was done with it.",
                "Tell them to expect our call, so they know it's really us.",
            )
        )
    if past:
        text.append(
            f"{counted(past, 'sender')} or {_are(past, 'link', 'links')} {_are(past, 'is', 'are')} let past the filter "
            "on purpose, usually because something kept landing in Junk. Whoever copies that name gets past it too."
        )
    if loose:
        text.append(f"{counted(loose, 'setting')} {_are(loose, 'is', 'are')} looser than Microsoft recommends.")
        asks.append(
            Ask(
                f"Tighten the {_are(loose, 'setting', 'settings')}",
                "It costs nothing, though a little more email may go to Junk.",
                "Your go-ahead, and tell us if something you expected doesn't arrive.",
            )
        )
    rows = _all(r, LET_PAST) if past else None
    if rows:
        asks.append(
            Ask(
                "Trim what's let past",
                "The fewer names on the list, the fewer there are to copy.",
                "Tell us which of those listed you still deal with.",
            )
        )
    if not asks:
        text.append("There's nothing for you to do.")
    return Owner(
        Story(
            f"{counted(bad, 'dangerous email')} caught" if bad else "No dangerous email found",
            f"{number(bad)} of the {n:,} emails caught in the last 90 days {_are(bad, 'was', 'were')} dangerous, not "
            "just junk."
            if bad
            else (
                f"{number(n)} junk {_are(n, 'email was', 'emails were')} caught in the last 90 days, and nothing "
                "dangerous was found."
            ),
            lambda ink: mail_pictures.letters(ink, max(n, 1), bad),
            f"{counted(opened, 'link')} may have been opened"
            if opened
            else "The filter could be tighter"
            if loose or past
            else "The filter is doing its job",
        ),
        "",
        text,
        [
            (f"{phishing:,}", "pretending to be somebody", ""),
            (f"{malware:,}", "carrying a virus", ""),
            (f"{spam:,}", "just junk", ""),
        ],
        [],
        asks,
        Table(
            "What's let past",
            ("Name", "Kind", "Until"),
            [(str(x["Allowed"]), str(x["Kind"]), str(x["Ends"])) for x in rows],
            ALL_OF_THEM,
        )
        if rows
        else None,
    )


# -- Mail flow -------------------------------------------------------------------------------------------------------

BY_DOMAIN, BY_DAY = "Mail per domain", "Mail per day"


def _flow_answer(r: Read) -> Answer | None:
    messages, failed = r.count("Messages"), r.count("Messages that failed")
    rows = _all(r, BY_DOMAIN)
    if not messages or failed is None or not rows:
        return None
    arrived, junk, held = (int(sum(amount(x[c]) or 0 for x in rows)) for c in ("Delivered", "Junk", "Quarantined"))
    bits = [
        Bit("Delivered", f"{arrived:,}", arrived, "teal"),
        Bit("Sent to Junk", f"{junk:,}", junk, "slate"),
        Bit("Quarantined", f"{held:,}", held, "amber"),
        Bit("Failed", f"{failed:,}", failed, "red"),
    ]
    return Answer(
        f"{failed:,} of {messages:,} failed" if failed else f"{messages:,} messages, and no failures",
        "A message to several people counts once for each.",
        [b for b in bits if b.amount],
        ("Messages", "Delivered", "Quarantined", "Messages that failed"),
    )


def _flow_owner(r: Read) -> Owner | None:
    messages, failed = r.count("Messages"), r.count("Messages that failed")
    domains, days = _all(r, BY_DOMAIN), _all(r, BY_DAY)
    if not messages or failed is None or domains is None:
        return None
    if not failed:
        return Owner(
            Story(
                "No email failed",
                f"Not one of your last {messages:,} emails failed.",
                lambda ink: mail_pictures.letters(ink, messages, 0),
                "No failures to look into",
            ),
            "",
            [
                "We counted every email your business sent and received, once for each person it was for. Some went to "
                "Junk or were held for a check, which is the filter doing its job.",
                "There's nothing for you to do.",
            ],
            [(f"{messages:,}", "emails counted", ""), (r.said("Delivered"), "delivered", "")],
        )
    text = [
        "Some email always fails: an address typed wrong, a mailbox that's full, a company that has closed. Whoever "
        "sent it usually gets a message back, and often misses it."
    ]
    sent = int(sum(amount(x["Failed"]) or 0 for x in days or () if x["Direction"] == "Sent"))
    if sent:
        text.append(
            f"{number(sent)} of these {_are(sent, 'was an email', 'were emails')} your people sent. An order or a "
            "quote that never arrives looks, to the customer, like one you never sent."
        )
    high = any(x["flag"] for x in domains)
    if high:
        text.append("That's more than we'd expect, so it's worth finding the reason.")
    else:
        text.append("It's a small share, and there's nothing for you to do.")
    return Owner(
        Story(
            f"{counted(failed, 'email')} never arrived",
            f"{number(failed)} of your last {messages:,} emails {_are(failed, 'wasn', 'weren')}'t delivered.",
            lambda ink: mail_pictures.letters(ink, messages, failed),
            "More than we'd expect" if high else "A small share of the total",
        ),
        "",
        text,
        [
            (f"{messages:,}", "emails counted", ""),
            (r.said("Delivered"), "delivered", ""),
            (f"{failed:,}", "failed", ""),
        ],
        [],
        [
            Ask(
                "Let us find out why",
                "Microsoft keeps the reason for each, so if one fault is behind most of them it can be put right.",
                "Tell us about any customer who says your email didn't come.",
            )
        ]
        if high
        else [],
    )


# -- Quarantine ------------------------------------------------------------------------------------------------------

WAITING, TARGETED, LET_OUT = "Waiting for release", "Most targeted people", "Phishing and malware released"
KINDS = {"Malware": "critical", "High confidence phishing": "red", "Phishing": "amber"}


def _quarantine_answer(r: Read) -> Answer | None:
    waiting, held, kinds = r.count(WAITING), r.count("All quarantined"), _all(r, "Quarantined by kind")
    if waiting is None or held is None or kinds is None:
        return None
    bits = [
        Bit(str(x["Kind"]), str(x["Messages"]), amount(x["Messages"]) or 0, KINDS.get(str(x["Kind"]), "slate"))
        for x in kinds
        if amount(x["Messages"])
    ]
    known = [b for b in bits if b.colour != "slate"]
    other = int(sum(b.amount for b in bits if b.colour == "slate"))
    return Answer(
        f"{waiting} waiting for release" if waiting else "Nobody is waiting",
        f"{plural(held, 'message')} {_are(held, 'was', 'were')} held in the last 30 days.",
        [*known, *([Bit("Spam, bulk mail and other", f"{other:,}", other, "slate")] if other else [])],
        (WAITING, "All quarantined"),
    )


def _quarantine_owner(r: Read) -> Owner | None:
    waiting, held, bad, people, out = (
        r.count(x) for x in (WAITING, "All quarantined", "Phishing and malware", "People targeted", "Threats released")
    )
    rows = _all(r, WAITING)
    if waiting is None or held is None or bad is None or people is None or out is None or rows is None:
        return None
    if not held:
        return Owner(
            Story(
                "No email held back",
                "No email was held back for a check in the last 30 days.",
                lambda ink: mail_pictures.pile(ink, 0),
                "Nothing waiting for a check",
            ),
            "",
            [
                "Suspicious email is normally put to one side, where nobody can open it by mistake. In the last 30 "
                "days there wasn't any.",
                "There's nothing for you to do.",
            ],
        )
    text = [
        f"Suspicious email is put to one side, so nobody opens it by mistake. {number(bad)} of these pretended to be "
        f"somebody else or carried a virus, and {_are(people, 'was', 'were')} sent to {plural(people, 'person')}."
        if bad
        else "Suspicious email is put to one side, so nobody opens it by mistake. What was held this time was junk."
    ]
    asks = []
    if waiting:
        text.append(
            f"{counted(waiting, 'email')} {_are(waiting, 'is', 'are')} waiting because somebody here asked for "
            f"{_are(waiting, 'it', 'them')}. The filter does stop good email now and then."
        )
        risky = sum(x["flag"] == "high" for x in rows)
        asks.append(
            Ask(
                "Check before anything is let out",
                ("It looks" if waiting == 1 else f"{number(risky)} of them {_are(risky, 'looks', 'look')}")
                + " dangerous, so we'd ring the sender first."
                if risky
                else f"{_are(waiting, 'It looks', 'They look')} like ordinary mail, so it won't take long.",
                "Tell the people listed to expect our call.",
            )
        )
    if out:
        text.append(
            f"{counted(out, 'dangerous email')} {_are(out, 'was', 'were')} let out to somebody's inbox. That's worth a "
            "question."
        )
        asks.append(
            Ask(
                f"Ask about the {_are(out, 'one that was', 'ones that were')} let out",
                "If a link was opened or a password typed, the sooner we know the better.",
                "Tell your people they won't be in trouble for saying so.",
            )
        )
    if not asks:
        text.append("Nobody is waiting for any of it, and there's nothing for you to do.")
    return Owner(
        Story(
            f"{counted(waiting, 'held email')} {_are(waiting, 'needs', 'need')} checking"
            if waiting
            else f"{held:,} emails held, nobody waiting",
            f"{number(waiting)} of the {held:,} emails held back in the last 30 days {_are(waiting, 'is', 'are')} "
            "waiting for somebody to decide."
            if waiting
            else f"{number(held)} {_are(held, 'email was', 'emails were')} held back in the last 30 days, and nobody "
            "is waiting for one.",
            lambda ink: mail_pictures.pile(ink, waiting),
            f"{number(bad)} of them {_are(bad, 'was', 'were')} dangerous" if bad else "Only junk was held",
        ),
        "",
        text,
        [
            (str(waiting), "waiting", ""),
            (f"{held:,}", "held in 30 days", ""),
            (f"{bad:,}", "of them dangerous", ""),
        ],
        [],
        asks,
        Table(
            "Who is waiting",
            ("Person", "Email from", "Held as"),
            [(str(x["Requested for"]), str(x["From"]), str(x["Why it was held"])) for x in rows],
            ALL_OF_THEM,
        )
        if rows
        else None,
    )


# -- Automatic replies -----------------------------------------------------------------------------------------------

REPLIES, OLD_REPLIES = "Mailboxes with an automatic reply", "On for over 30 days"


def _replying(x: dict) -> bool:
    return str(x["State"]) in ("On", "On (scheduled)")


def _gone(x: dict) -> bool:
    return str(x.get("Account")) == "Sign-in blocked"


def _replies_answer(r: Read) -> Answer | None:
    on, old, rows = r.count("Replying now"), r.count(OLD_REPLIES), _all(r, REPLIES)
    if on is None or old is None or rows is None:
        return None
    left = sum(_gone(x) for x in rows if _replying(x) and not x["flag"])
    bits = [
        Bit("On for over 30 days", str(old), old, "amber"),
        Bit("Accounts that are blocked", str(left), left, "slate"),
        Bit("Others", str(on - old - left), on - old - left, "teal"),
    ]
    return Answer(
        f"{on} replying now" if on else "Nobody is replying",
        "Mailboxes that answer every email by themselves.",
        [b for b in bits if b.amount > 0],
        ("Replying now", OLD_REPLIES),
    )


def _replies_owner(r: Read) -> Owner | None:
    on, old, rows = r.count("Replying now"), r.count(OLD_REPLIES), _all(r, REPLIES)
    if on is None or old is None or rows is None:
        return None
    if not old:
        return Owner(
            Story(
                "No forgotten automatic replies",
                f"{counted(on, 'mailbox')} {_are(on, 'answers', 'answer')} email by {_are(on, 'itself', 'themselves')} "
                f"today, and {_are(on, 'it', 'not one')} looks forgotten."
                if on > 1
                else (
                    "One mailbox answers email by itself today, and it doesn't look forgotten."
                    if on
                    else "Not one mailbox here is answering email by itself today."
                ),
                lambda ink: mail_pictures.notices(ink, on, 0),
                "Nothing looks out of date",
            ),
            "",
            [
                "An automatic reply tells people you're away. It helps while it's true. Left on afterwards, it sends "
                "customers somewhere else.",
                "We look for people who still work here and have had one on for over 30 days. There aren't any, so "
                "there's nothing for you "
                "to do.",
            ],
            [(str(on), "answering now", "")],
        )
    late = [x for x in rows if x["flag"]]
    text = [
        "An automatic reply tells people you're away. It helps while it's true. Left on afterwards, it tells every "
        "customer who writes that nobody is there."
    ]
    said = str(late[0]["Reply to outside senders"]) if late else ""
    if len(late) == 1 and said and not blank(said) and len(said) < 160:
        text.append(f"This is what they read: “{said}”")
    text.append(
        f"{_are(old, 'It may be right', 'They may be right')}, if somebody is on a long absence. More often it was "
        "forgotten."
    )
    return Owner(
        Story(
            _are(old, "One automatic reply looks forgotten", f"{number(old)} automatic replies look forgotten"),
            ("The mailbox" if on == 1 else f"{number(old)} of the {plural(on, 'mailbox')}")
            + f" that {_are(on, 'answers', 'answer')} email by "
            f"{_are(on, 'itself', 'themselves')} {_are(old, 'has', 'have')} done it for over 30 days.",
            lambda ink: mail_pictures.notices(ink, on, old),
            "On for over 30 days",
        ),
        "",
        text,
        [(str(old), "on for over 30 days", ""), (str(on), "answering now", "")],
        [],
        [
            Ask(
                f"Switch {_are(old, 'it', 'them')} off",
                "Customers stop being told to wait, or to try somebody else.",
                f"Ask {_are(old, 'that person', 'those people')} whether they're back, or let us.",
            )
        ],
        Table(
            "Whose they are",
            ("Mailbox", "On since at least"),
            [(str(x["Mailbox"]), str(x.get("First seen on", ""))) for x in late],
            ALL_OF_THEM,
        )
        if late
        else None,
    )


# -- Distribution lists ----------------------------------------------------------------------------------------------

LISTS = "Lists that need attention"


def _unused(x: dict) -> bool:
    return any(w.startswith(("No members", "No mail in")) for w in _names(x["Why"]))


def _nobodys(x: dict) -> bool:
    return any(w in ("No owner", "Only leavers own it") for w in _names(x["Why"]))


def _wide_open(x: dict) -> bool:
    return "Anyone outside can mail" in str(x["Why"])


def _lists_answer(r: Read) -> Answer | None:
    n, rows = r.count("Distribution lists"), _all(r, LISTS)
    if not n or rows is None or len(rows) > n:
        return None
    bits = [
        Bit("To sort out", str(len(rows)), len(rows), "amber"),
        Bit("In order", str(n - len(rows)), n - len(rows), "teal"),
    ]
    return Answer(
        f"{len(rows)} of {plural(n, 'list')} to sort out" if rows else f"{plural(n, 'list')}, all in order",
        "A list passes each email to everybody on it.",
        [b for b in bits if b.amount],
        ("Distribution lists",),
    )


def _in_words(x: dict) -> str:
    """What's wrong with a list, for somebody who doesn't look after it."""
    out = []
    for w in _names(x["Why"]):
        if w == "No members":
            out.append("Nobody is on it")
        elif w in ("No owner", "Only leavers own it"):
            out.append("Nobody in charge" if w == "No owner" else "Whoever ran it has left")
        elif w.startswith("No mail in"):
            out.append("Not used lately")
        else:
            out.append("Anybody can write to it")
    return ", ".join([out[0], *(w[0].lower() + w[1:] for w in out[1:])]) if out else ""


def _lists_owner(r: Read) -> Owner | None:
    n, rows = r.count("Distribution lists"), _all(r, LISTS)
    lost, empty = r.count("Lists without an owner"), r.count("Empty lists")
    if not n or rows is None or lost is None or empty is None:
        return None
    what = "A group address, such as sales or accounts, passes each email to everybody on its list."
    if not rows:
        return Owner(
            Story(
                "All group addresses looked after",
                f"{_some(n, n, 'group address', 'group addresses')} {_are(n, 'has', 'have')} somebody on "
                f"{_are(n, 'it', 'them')} and somebody in charge.",
                lambda ink: mail_pictures.badges(ink, n, 0),
                "Somebody is in charge of each",
            ),
            "",
            [what, "There's nothing for you to do."],
            [(str(n), "group addresses", "")],
        )
    text = [what]
    if lost:
        text.append(
            f"{_are(lost, 'One has', f'{number(lost)} have')} nobody in charge, or somebody who has left. Then people "
            "who leave stay on the list, and people who join miss what's sent to it."
        )
    if empty:
        text.append(
            f"{_are(empty, 'One has', f'{number(empty)} have')} nobody on {_are(empty, 'it', 'them')}, so whatever is "
            "sent there reaches no one."
        )
    asks = []
    kept, unused = [x for x in rows if _nobodys(x) and not _unused(x)], [x for x in rows if _unused(x)]
    if kept:
        asks.append(
            Ask(
                "Put somebody in charge",
                "They say who should be on it when somebody joins or leaves.",
                "A name for " + _listed([str(x["List"]) for x in kept]) + ".",
            )
        )
    if unused:
        asks.append(
            Ask(
                f"Close the {_are(len(unused), 'one', 'ones')} nobody uses",
                "A shorter list of addresses is easier to keep right.",
                "Tell us if you want to keep " + _listed([str(x["List"]) for x in unused], "or") + ".",
            )
        )
    if any(_wide_open(x) for x in rows):
        asks.append(
            Ask(
                "Keep strangers off the big ones",
                "Anybody on the internet can write to everybody at once, which is how junk gets sent to a whole "
                "business.",
                "Tell us if customers need to use any of them.",
            )
        )
    return Owner(
        Story(
            f"{counted(lost, 'group address')} nobody runs"
            if lost
            else f"{counted(len(rows), 'group address')} to tidy",
            f"{_some(lost, n, 'group address', 'group addresses')} "
            f"{_are(lost, 'has', 'have')} nobody looking after {_are(lost, 'it', 'them')}."
            if lost
            else f"{_some(len(rows), n, 'group address', 'group addresses')} "
            f"{_are(len(rows), 'needs', 'need')} a decision from you.",
            lambda ink: mail_pictures.badges(ink, n, lost or len(rows)),
            "Nobody keeps the list right" if lost else "Unused, empty or open to anyone",
        ),
        "",
        text,
        [(str(n), "group addresses", ""), (str(lost), "with nobody in charge", "")],
        [],
        asks,
        Table(
            "Which ones",
            ("Name", "People on it", "What we found"),
            [(str(x["List"]), str(x["Members"]), _in_words(x)) for x in rows],
            ALL_OF_THEM,
        ),
    )


def _listed(names: list[str], word: str = "and") -> str:
    """Two or three names in a sentence, or how many when there are more."""
    if len(names) > 3:
        return f"each of the {len(names)} listed" if word == "and" else f"any of the {len(names)} listed"
    return f" {word} ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


# -- Mail rules and protection ---------------------------------------------------------------------------------------

GAPS, SKIPS, FREE = "Needs attention", "Rules that skip spam filtering", "Allowed sender domains"
SAFE_LISTS = LEARN + "defender-office-365/create-safe-sender-lists-in-office-365"


def _skips(x: dict) -> bool:
    return "skip spam filtering" in str(x["What to check"])


def _copies(x: dict) -> bool:
    return "outside the organisation" in str(x["What to check"])


def _connector(x: dict) -> bool:
    return str(x["Kind"]) == "Connector"


def _protection_answer(r: Read) -> Answer | None:
    rows = _all(r, GAPS)
    if rows is None or r.count(SKIPS) is None or r.count(FREE) is None:
        return None
    if not rows:
        return Answer("Nothing to fix", "In the rules, connectors and policies we could read.")
    bits = [
        Bit(word, str(n), n, colour)
        for word, flag, colour in (("High", "high", "red"), ("Medium", "medium", "amber"), ("Low", "low", "blue"))
        if (n := sum(x["flag"] == flag for x in rows))
    ]
    return Answer(
        plural(len(rows), "thing") + " to fix", "In the rules, connectors and policies that handle mail.", bits
    )


def _protection_owner(r: Read) -> Owner | None:
    skips, free, out, rows = r.count(SKIPS), r.count(FREE), r.count("Rules sending mail outside"), _all(r, GAPS)
    if skips is None or free is None or out is None or rows is None:
        return None
    ways, text, asks = skips + free, [], []
    # A server let past by its address isn't a name anybody can write on an email.
    by_name = not any(_skips(x) and "these servers" in str(x["What to check"]) for x in rows)
    if ways:
        text += [
            f"A filter checks each email before it reaches you. {_are(ways, 'This lets', 'These let')} email in "
            "without that check" + (", going by the name on the front, which anybody can write." if by_name else "."),
            f"Usually somebody added {_are(ways, 'it', 'them')} because a supplier's email kept going to Junk. There's "
            "a safer way to do that: let it in only when it's proved to be them.",
        ]
        asks.append(
            Ask(
                f"Close {_are(ways, 'it', 'them')}, and keep the supplier",
                "Real email from them still arrives, and fakes using their name are checked.",
                "Tell us which suppliers' email you can't afford to miss.",
            )
        )
    else:
        text.append(
            "A filter checks each email before it reaches you. We looked for rules and lists that let email in without "
            "that check, and found nothing."
        )
    if out:
        text.append(
            f"{counted(out, 'rule')} also {_are(out, 'sends', 'send')} some of your email to somebody outside, every "
            "time and by itself."
        )
        asks.append(
            Ask(
                "Check who gets your email",
                "It may be right, for an archive or an accountant, but it's worth knowing it's there.",
                "Tell us whether each one in the list is still wanted.",
            )
        )
    policies = [x for x in rows if not _skips(x) and not _copies(x) and x["flag"] in ("high", "medium")]
    if policies:
        asks.append(
            Ask(
                "Tighten the filter",
                f"{counted(len(policies), 'setting')} {_are(len(policies), 'is', 'are')} looser than we'd like, such "
                "as which attachments are let in.",
                "Your go-ahead. A little more may be held for a check at first.",
            )
        )
    if not asks:
        text.append("There's nothing for you to do.")
    shown = [x for x in rows if _skips(x) or _copies(x)]
    return Owner(
        Story(
            f"{counted(ways, 'way')} past your filter"
            if ways
            else "Your email is copied outside"
            if out
            else "Filter settings to tighten"
            if asks
            else "No filter gaps found",
            f"{number(ways)} {_are(ways, 'rule or name lets', 'rules or names let')} email in without your junk filter "
            "checking it."
            if ways
            else f"{counted(out, 'rule')} {_are(out, 'sends', 'send')} some of your email to somebody outside the "
            "business."
            if out
            else "Nothing we found lets email in without going through your junk filter.",
            lambda ink: mail_pictures.leaving(ink, out) if out and not ways else mail_pictures.fence(ink, ways),
            "Anybody can use those names"
            if ways and by_name
            else "Email let in without a check"
            if ways
            else "It goes every time, by itself"
            if out
            else "Nothing found that skips it",
        ),
        "",
        text,
        [(str(ways), f"{_are(ways, 'way', 'ways')} past the filter", ""), (str(out), "sending your email out", "")],
        [],
        asks,
        Table(
            "What we found",
            ("Name", "What it does"),
            [
                ("Your junk filter" if "policy" in str(x["Kind"]) else str(x["Item"]), str(x["What to check"]))
                for x in shown
            ],
            ALL_OF_THEM,
        )
        if shown
        else None,
    )


# -- Phishing training -----------------------------------------------------------------------------------------------

AGAIN, UNFINISHED, SIMULATIONS = (
    "People who keep falling for simulations",
    "Training still to do",
    "Simulations",
)


def _fell(r: Read) -> tuple[int, int] | None:
    """How many simulated emails worked, and how many were sent, from the simulations themselves."""
    rows = _all(r, SIMULATIONS)
    if not rows:
        return None
    fell, sent = (int(sum(amount(x[c]) or 0 for x in rows)) for c in ("Fell for it", "People"))
    return (fell, sent) if sent and fell <= sent else None


def _training_answer(r: Read) -> Answer | None:
    found, share = _fell(r), r.said("Fell for one")
    if not found or "%" not in share:
        return None
    fell, sent = found
    bits = [
        Bit("Fell for it", f"{fell:,}", fell, "red"),
        Bit("Didn't", f"{sent - fell:,}", sent - fell, "teal"),
    ]
    return Answer(
        f"{share} fell for one",
        f"{plural(sent, 'simulated email')} in the last 12 months.",
        [b for b in bits if b.amount],
        ("Fell for one",),
    )


def _training_owner(r: Read) -> Owner | None:
    found, again, todo = _fell(r), r.count("Keep falling for them"), r.count("Training to finish")
    if not found or again is None or todo is None:
        return None
    fell, sent = found
    rows = sorted(r.rows(SIMULATIONS), key=lambda x: str(x["Sent"]))
    reported = int(sum(amount(x["Reported"]) or 0 for x in rows))
    text = [
        "These are practice emails. They look like a scam, so people learn what gives one away. It's better to learn "
        "on these than on a real one."
    ]
    first, last = rows[0], rows[-1]
    a, b = (amount(x["Fell for it"]) or 0 for x in (first, last))
    better = b / (amount(last["People"]) or 1) < a / (amount(first["People"]) or 1)
    if len(rows) > 1:
        text.append(
            f"The first one caught {int(a)} of {first['People']} people, and the latest caught {int(b)} of "
            f"{last['People']}." + (" That's the right direction." if better else "")
        )
    text.append(
        f"{number(reported)} {_are(reported, 'was', 'were')} reported. That's the habit that protects you: one "
        "person speaks up, and everybody is warned."
        if reported
        else "Nobody reported one. That's the habit worth building: one person speaks up, and everybody is warned."
    )
    asks = []
    if again:
        asks.append(
            Ask(
                f"Give {plural(again, 'person')} some extra help",
                "They've been caught more than once, and a quiet word works better than a warning.",
                "Your agreement that nobody gets into trouble for it.",
            )
        )
    if todo:
        asks.append(
            Ask(
                "Finish the training",
                f"{counted(todo, 'short course')} {_are(todo, 'is', 'are')} still to do.",
                "Give people the time for it in working hours.",
            )
        )
    asks.append(
        Ask(
            "Keep sending them",
            "People forget, and one every few months keeps it fresh.",
            "Your go-ahead, and don't warn anybody.",
        )
    )
    return Owner(
        Story(
            f"{counted(fell, 'practice scam')} worked" if fell else "No practice scam worked",
            f"{number(fell)} of the {plural(sent, 'practice scam email')} sent to your people worked."
            if fell
            else f"Not one of the {plural(sent, 'practice scam email')} sent to your people worked.",
            lambda ink: mail_pictures.letters(ink, sent, fell),
            "Nobody fell for one"
            if not fell
            else "Fewer are falling for them"
            if better
            else "People still fall for them",
        ),
        "",
        text,
        [
            (r.said("Fell for one"), "fell for one", ""),
            (r.said("Reported one"), "reported one", ""),
            (str(todo), _are(todo, "course to finish", "courses to finish"), ""),
        ],
        [],
        asks,
        Table(
            "Each one so far",
            ("Email", "Sent", "Fell for it"),
            [(str(x["Simulation"]), str(x["Sent"]), f"{x['Fell for it']} of {x['People']}") for x in reversed(rows)],
            ALL_OF_THEM,
        ),
    )


# -- Email domains ---------------------------------------------------------------------------------------------------

FORGED = "DMARC not enforced"
WRONG = ("Missing", "Weak", "Fail")
EMAIL_AUTH = LEARN + "defender-office-365/email-authentication-"


def _wrong(column: str):
    return lambda x: str(x[column]) in WRONG


def _silent(x: dict) -> bool:
    """A domain that sends no mail, and needs the two records that say so."""
    return str(x["DKIM"]) == "Not needed"


def _domains_answer(r: Read) -> Answer | None:
    n, forged, rows = r.count("Domains checked"), r.count(FORGED), _all(r, "Domains")
    if not n or forged is None or rows is None:
        return None
    unknown = sum(str(x["DMARC"]) == "Couldn't check" for x in rows)
    bits = [
        Bit("Can be faked", str(forged), forged, "red"),
        Bit("Couldn't check", str(unknown), unknown, "slate"),
        Bit("Fakes are refused", str(n - forged - unknown), n - forged - unknown, "teal"),
    ]
    return Answer(
        f"{forged} of {n} can be faked" if forged else f"{n - unknown} of {n} refuse fakes",
        "Their DMARC record doesn't tell other mail systems to turn away email that isn't from them."
        if forged
        else "Their DMARC record tells other mail systems to turn away email that isn't from them.",
        [b for b in bits if b.amount],
        ("Domains checked", FORGED),
    )


def _domains_owner(r: Read) -> Owner | None:
    n, forged, rows = r.count("Domains checked"), r.count(FORGED), _all(r, "Domains")
    if not n or forged is None or rows is None:
        return None
    unknown = sum(str(x["DMARC"]) == "Couldn't check" for x in rows)
    if not forged:
        if unknown:
            return None
        return Owner(
            Story(
                "Protected against fake email",
                f"{_some(n, n, 'domain name', 'domain names')} {_are(n, 'tells', 'tell')} other companies' email "
                "systems to refuse fakes.",
                lambda ink: mail_pictures.seals(ink, n, n),
                "Fakes should be turned away",
            ),
            "",
            [
                "Anybody can write your address on an email, the way anybody can write it on an envelope. What stops "
                "them is a notice you publish, telling other systems to turn those away.",
                "Yours is in place, so there's nothing for you to do. A few systems ignore the notice, so your "
                "customers should still ring you before they change any bank details.",
            ],
            [(str(n), _are(n, "domain name", "domain names"), "")],
        )
    quiet = sum(_silent(x) and _wrong("DMARC")(x) for x in rows)
    text = [
        "Anybody can write your address on an email, the way anybody can write it on an envelope. A notice you publish "
        "tells other systems to turn those away. Yours is missing, or only asks them to watch.",
        "What it leads to is a customer who gets your invoice, from your address, with somebody else's bank details.",
    ]
    if quiet:
        text.append(
            f"{_are(quiet, 'One of these is a name', f'{number(quiet)} of these are names')} you don't send email "
            f"from. {_are(quiet, 'That one is', 'Those are')} quick to close."
        )
    return Owner(
        Story(
            "Your email can be faked",
            "Somebody else could send email that looks like it comes from "
            + (
                "your domain name."
                if n == 1
                else f"any of your {n} domain names."
                if forged == n
                else f"{number(forged).lower()} of your {n} domain names."
            ),
            lambda ink: mail_pictures.seals(ink, n, n - forged),
            "Fakes aren't turned away",
        ),
        "",
        text,
        [(f"{forged} of {n}", "can be faked", "")],
        [],
        [
            Ask(
                "Let us turn fakes away",
                "We do it in steps over a few weeks, and watch each one, so none of your own email is turned away too.",
                "Tell us everything that sends email as you: the website, newsletters, invoices, the booking system.",
            )
        ],
        Table(
            "Your domain names",
            ("Name", "You send email from it", "Fakes"),
            [
                (
                    str(x["Domain"]),
                    "No" if _silent(x) else "Yes",
                    "Let through"
                    if _wrong("DMARC")(x)
                    else "Not known"
                    if str(x["DMARC"]) == "Couldn't check"
                    else "Refused",
                )
                for x in rows
            ],
            ALL_OF_THEM,
        ),
    )


# -- Domain names ----------------------------------------------------------------------------------------------------

EVERY_NAME, ENDING = "Every domain name", "Runs out soon"
AT_RISK = ("Ran out", "Check it's paid for", "On hold", "No record of it")
UNDATED = ("No date published", "No public lookup", "Couldn't check", "Not checked yet")


def _renewal(*states: str):
    return lambda x: str(x["Renewal"]) in states


def _moved(x: dict) -> bool:
    return not blank(x["Name servers changed"])


def _names_answer(r: Read) -> Answer | None:
    n, now, soon, undated = (r.count(x) for x in ("Domain names", "Need someone now", "Run out in 90 days", "No date"))
    rows = _all(r, EVERY_NAME)
    if not n or now is None or soon is None or undated is None or rows is None:
        return None
    fine = sum(_renewal("In date")(x) for x in rows)
    bits = [
        Bit("Need someone now", str(now), now, "red"),
        Bit("Run out in 90 days", str(soon), soon, "amber"),
        Bit("No date to go by", str(n - now - soon - fine), n - now - soon - fine, "slate"),
        Bit("In date", str(fine), fine, "teal"),
    ]
    big = f"{now} to sort out now" if now else f"{soon} run out soon" if soon > 1 else "1 runs out soon"
    return Answer(
        big if now or soon else f"{fine} of {n} in date",
        "If a name isn't renewed, email and websites on it stop.",
        [b for b in bits if b.amount > 0],
        ("Domain names", "Need someone now", "Run out in 90 days", "No date"),
    )


def _names_owner(r: Read) -> Owner | None:
    n, now, soon, rows = (*(r.count(x) for x in ("Domain names", "Need someone now", "Run out in 90 days")), None)
    rows = _all(r, EVERY_NAME)
    if not n or now is None or soon is None or rows is None:
        return None
    text = [
        "A domain name is rented by the year. If nobody renews it, email and the website stop, and in the end somebody "
        "else can take it."
    ]
    risk, ending, moved = ([x for x in rows if f(x)] for f in (_renewal(*AT_RISK), _renewal(ENDING), _moved))
    undated = [x for x in rows if _renewal(*UNDATED)(x)]
    asks = []
    if risk:
        asks.append(
            Ask(
                f"Find out where {_are(len(risk), 'it stands', 'they stand')} today",
                "Ringing the company it's registered with settles it.",
                "Who pays for it, and who has the account there. Often that's one person, or a web designer.",
            )
        )
    if ending:
        asks.append(
            Ask(
                f"Make sure {_are(len(ending), 'it renews', 'they renew')}",
                "Most renew by themselves, unless the card on the account has run out.",
                "Who has the account at the company it's registered with, if it isn't us.",
            )
        )
    if moved:
        x = moved[0]
        text.append(
            f"The settings that say where email and the website go were changed for {x['Domain']} on "
            f"{display(x['Name servers changed'])}. A new website does that. So does somebody who has got into the "
            "account."
            if len(moved) == 1
            else f"The settings that say where email and the website go were changed for {len(moved)} of them. A new "
            "website does that. So does somebody who has got into the account."
        )
        asks.append(
            Ask(
                "Tell us the change was meant",
                "If it wasn't, email could be going to somebody else.",
                "Ask whoever looks after your website.",
            )
        )
    if undated:
        text.append(
            f"We couldn't get a date for {plural(len(undated), 'name')}. Not every kind of name has a public one."
        )
    if risk:
        headline, inside = (
            f"{counted(now, 'domain name')} at risk",
            f"{_are(now, 'It needs', 'They need')} somebody now",
        )
        deck = (
            f"{_some(now, n, 'domain name', 'domain names')} {_are(now, 'needs', 'need')} somebody to look at it now."
        )
        deck = deck if now == 1 else deck.replace(" at it ", " at them ")
        text.append(
            "It ran out, and was carried over for a short time by itself. That doesn't show anybody has paid."
            if len(risk) == 1 and str(risk[0]["Renewal"]) == "Check it's paid for"
            else "What we found is in the list."
        )
    elif ending:
        headline = f"{counted(soon, 'domain name')} {_are(soon, 'expires', 'expire')} soon"
        inside = f"Check that {_are(soon, 'it renews', 'they renew')}"
        deck = (
            f"{ending[0]['Domain']} runs out on {display(ending[0]['Runs out'])}."
            if soon == 1
            else f"{_some(soon, n, 'domain name', 'domain names')} run out in the next 90 days."
        )
        if soon == 1 and len(deck) > 70:
            deck = f"{_some(1, n, 'domain name', 'domain names')} runs out on {display(ending[0]['Runs out'])}."
    elif moved:
        headline = _are(len(moved), "One domain's settings changed", f"{number(len(moved))} domains' settings changed")
        inside = "Check that it was meant"
        deck = (
            f"The settings that run {moved[0]['Domain']} were changed on {display(moved[0]['Name servers changed'])}."
            if len(moved) == 1 and len(str(moved[0]["Domain"])) < 30
            else f"The settings that run {number(len(moved)).lower()} of your domain names were changed."
        )
    elif len(undated) == n:
        return None
    else:
        fine = n - len(undated)
        headline = "Your domain name is current" if n == 1 else f"{number(fine)} domain names in date"
        headline = "All domain names in date" if fine == n > 1 else headline
        inside = "Nothing to renew yet" if fine == n else "Some have no date to check"
        deck = f"{_some(fine, n, 'domain name', 'domain names')} {_are(fine, 'is', 'are')} in date."
        text.append("There's nothing for you to do.")
    lit = len(risk) or len(ending) or len(moved)
    listed = [*risk, *ending, *(x for x in moved if x not in risk and x not in ending)]
    listed += [x for x in rows if x not in listed]
    return Owner(
        Story(headline, deck, lambda ink: mail_pictures.shops(ink, n, lit), inside),
        "",
        text,
        [(str(n), _are(n, "domain name", "domain names"), "")],
        [],
        asks,
        Table(
            "Your domain names",
            ("Name", "What we found" if risk else "Runs out", "Registered with"),
            [
                (
                    str(x["Domain"]),
                    str(x["Renewal"]) if risk else "Not known" if blank(x["Runs out"]) else str(x["Runs out"]),
                    str(x["Registered with"]),
                )
                for x in listed
            ],
            ALL_OF_THEM,
        ),
    )


NAME_UNDER = ("{What to do}", "with {Registered with}")

SECOND = {
    "email-threats": Paper(
        letter="It shows the dangerous email and junk that was caught, how it was caught, and what is let past the "
        "filter.",
        answer=_threats_answer,
        beside=("Where it was going", "All link clicks"),
        blocks=(
            Block(
                CLICKED,
                "Ask whether they went on to the page",
                f"Ring them today. If they typed a password, treat the [account as taken over]({TAKEN_OVER}): reset "
                "the password and sign them out everywhere.",
                short="Links opened",
                colour="red",
                noun="click",
                only=_flag("critical", "high", "medium", "low"),
                name="Person",
                under=("{What happened}", "{Link to}", "in {Clicked in}"),
                when="When (UTC)",
                ungrouped=True,
            ),
            Block(
                LET_PAST,
                "Cut back what's let past the filter",
                "In [Microsoft Defender](defender), go to Policies & rules, Threat policies, "
                "[Tenant Allow/Block Lists]("
                + LEARN
                + "defender-office-365/tenant-allow-block-list-about). Delete what nobody needs. Swap a whole domain "
                "for the one address, with an end date.",
                short="Let past",
                colour="amber",
                noun="entry",
                name="Allowed",
                under=("{What to check}", "ends: {Ends}", "last used {Last used}", "“{Note}”"),
                ungrouped=True,
            ),
            Block(
                LOOSE,
                "Bring these up to Microsoft's Standard",
                "In [Microsoft Defender](defender), go to Policies & rules, Threat policies, [Configuration analyzer]("
                + LEARN
                + "defender-office-365/configuration-analyzer-for-security-policies). Tick each one under Standard "
                "recommendations and choose Apply recommendation.",
                short="Settings",
                colour="amber",
                noun="setting",
                only=_flag("critical", "high", "medium", "low"),
                name="Setting",
                under=("{Kind}: {Policy}", "now {Now}, Standard is {Standard}", "{Applies to}"),
                ungrouped=True,
            ),
            Block(
                CLICKED,
                how="Nobody got to the page from these. The people who click most are the ones to help.",
                title="Clicks that were stopped",
                short="Stopped",
                only=_flag(None),
                name="Person",
                under=("{Link to}", "in {Clicked in}"),
                when="When (UTC)",
                ungrouped=True,
            ),
            Block(
                "How it was caught",
                how="What each check caught in 90 days.",
                title="What caught it",
                short="Caught by",
                name="Caught by",
                under=("{What it means}",),
                figure="All",
                colour="slate",
                most=6,
                ungrouped=True,
            ),
        ),
        owner=_threats_owner,
    ),
    "mail-flow": Paper(
        letter="It shows how much email your business sends and receives, and how much of it never arrives.",
        answer=_flow_answer,
        blocks=(
            Block(
                BY_DOMAIN,
                "Find out why mail is failing",
                "In the [Exchange admin centre](exchange), go to Mail flow, Message trace, and start a trace with the "
                f"delivery status Failed. Open a few: [Message events]({LEARN}exchange/monitoring/"
                "trace-an-email-message/message-trace-modern-eac) says why. The same address or reason keeps coming "
                "up.",
                short="Failing",
                colour="amber",
                noun="domain",
                only=_flag("critical", "high", "medium", "low"),
                name="Domain",
                under=(
                    "{Failed} failed",
                    "{Received} received",
                    "{Sent} sent",
                    "{Between colleagues} between colleagues",
                ),
                figure="Failed share",
                ungrouped=True,
            ),
            Block(
                BY_DAY,
                how="Start the trace on the worst of these.",
                title="Days when mail failed",
                short="Days",
                only=lambda x: bool(amount(x["Failed"])),
                name="Date",
                under=("{Direction}", "{Domain}", "{Delivered} delivered"),
                figure="Failed",
                colour="slate",
                ungrouped=True,
                most=16,
            ),
            Block(
                BY_DOMAIN,
                how="Few or no failures here.",
                title="The other domains",
                short="Domains",
                only=_flag(None),
                name="Domain",
                under=(
                    "{Received} received",
                    "{Sent} sent",
                    "{Between colleagues} between colleagues",
                    "{Failed} failed",
                ),
                figure="Delivered",
                colour="slate",
                ungrouped=True,
            ),
            Block(
                "Top phishing recipients",
                how="Over the last 30 days. They're the ones to protect first.",
                title="Who gets the most phishing",
                short="Phishing",
                name="Recipient",
                figure="Phishing messages",
                colour="slate",
                most=10,
            ),
            Block(
                "Top spam recipients",
                how="Over the last 30 days.",
                title="Who gets the most spam",
                short="Spam",
                name="Recipient",
                figure="Spam messages",
                colour="slate",
                most=10,
            ),
        ),
        owner=_flow_owner,
    ),
    "quarantine": Paper(
        letter="It shows the suspicious email that was held back, who it was for, and who is waiting for some of it.",
        answer=_quarantine_answer,
        beside=("Quarantined by kind",),
        blocks=(
            Block(
                WAITING,
                "Check these before you let them out",
                "They were held as phishing or malware. In [Microsoft Defender](defender), open [Quarantine]("
                + LEARN
                + "defender-office-365/quarantine-admin-manage-messages-files) and preview the message. Ring the "
                "sender on a number you already have, and deny it if there's any doubt.",
                short="Check first",
                colour="red",
                noun="message",
                only=_flag("critical", "high"),
                name="Requested for",
                under=("from {From}", "{Why it was held}", "deleted on {Deleted on (UTC)}"),
                when="Received (UTC)",
                ungrouped=True,
            ),
            Block(
                WAITING,
                "Release the ones they were expecting",
                "These are ordinary mail the filter stopped. In [Microsoft Defender](defender), open Quarantine and "
                "release or deny each one. They can't be got back after the date they're deleted.",
                short="Release",
                colour="blue",
                noun="message",
                only=_flag("medium", "low", None),
                name="Requested for",
                under=("from {From}", "{Why it was held}", "deleted on {Deleted on (UTC)}"),
                when="Received (UTC)",
                ungrouped=True,
            ),
            Block(
                LET_OUT,
                "Ask what happened to the ones let out",
                "Ask whether they opened a link or a file, or answered it. If they gave a password away, treat the "
                f"[account as taken over]({TAKEN_OVER}).",
                short="Let out",
                colour="amber",
                noun="message",
                name="Released to",
                under=("from {From}", "{Why it was held}", "released by: {Released by}"),
                when="Received (UTC)",
                ungrouped=True,
            ),
            Block(
                TARGETED,
                how="Phishing and malware held for each of them in 30 days. Protect these people first.",
                title="The people it's aimed at",
                short="Aimed at",
                only=lambda x: bool(amount(x["Threats"])),
                name="Person",
                under=(
                    "{High confidence phishing} certain phishing",
                    "{Phishing} likely phishing",
                    "{Malware} malware",
                    "{Spam and bulk} spam and bulk",
                ),
                figure="Threats",
                colour="slate",
                ungrouped=True,
                most=20,
            ),
        ),
        owner=_quarantine_owner,
    ),
    "auto-replies": Paper(
        letter="It shows which mailboxes answer by themselves, what they say, and how long they have been doing it.",
        answer=_replies_answer,
        blocks=(
            Block(
                REPLIES,
                "Ask whether these should still be on",
                "If they're back, they turn it off in Outlook. Or do it for them: open the mailbox in the "
                "[Exchange admin centre](mailboxes), Others, [Manage automatic replies]("
                + LEARN
                + "troubleshoot/exchange/user-and-shared-mailboxes/set-automatic-replies).",
                short="Forgotten?",
                colour="amber",
                noun="mailbox",
                only=_flag("critical", "high", "medium", "low"),
                name="Mailbox",
                under=(
                    "since at least {First seen on}",
                    "outside, it goes to: {Replies outside the organisation}",
                    "“{Reply to outside senders}”",
                ),
                ungrouped=True,
            ),
            Block(
                REPLIES,
                how="Check that whoever each one names still works here.",
                title="Answering for a blocked account",
                short="Blocked accounts",
                only=lambda x: not x["flag"] and _replying(x) and _gone(x),
                name="Mailbox",
                under=("outside, it goes to: {Replies outside the organisation}", "“{Reply to outside senders}”"),
                ungrouped=True,
            ),
            Block(
                REPLIES,
                how="Nothing here looks forgotten.",
                title="The other replies",
                short="Others",
                only=lambda x: not x["flag"] and not (_replying(x) and _gone(x)),
                name="Mailbox",
                under=(
                    "{State}",
                    "from {From}",
                    "until {Until}",
                    "outside, it goes to: {Replies outside the organisation}",
                    "“{Reply to outside senders}”",
                ),
                ungrouped=True,
            ),
        ),
        owner=_replies_owner,
    ),
    "distribution-lists": Paper(
        letter="It shows your group addresses, who is on each one, and who looks after them.",
        answer=_lists_answer,
        beside=("Members",),
        elsewhere=("Every list",),
        blocks=(
            Block(
                LISTS,
                "Delete the lists nobody uses",
                "Ask before you do: some are only used once a year. In the [Exchange admin centre](mail_groups), "
                "choose the list and Delete group. Mail to it bounces from then on.",
                short="Unused",
                colour="amber",
                noun="list",
                only=_unused,
                name="List",
                under=("{Why}", "members: {Members}"),
                when="Last mail received",
                ungrouped=True,
            ),
            Block(
                LISTS,
                "Give each of these an owner",
                "Pick somebody who knows who should be on it. In the [Exchange admin centre](mail_groups), open the "
                "list and add them on the Members tab.",
                short="No owner",
                colour="amber",
                noun="list",
                only=lambda x: _nobodys(x) and not _unused(x),
                name="List",
                under=("{Why}", "owned by {Owners}", "members: {Members}"),
                when="Last mail received",
                ungrouped=True,
            ),
            Block(
                LISTS,
                "Stop outsiders writing to everybody",
                "In the [Exchange admin centre](mail_groups), open the list, then Settings, Delivery management, and "
                "allow only people inside the organisation. Ask first whether customers use the address.",
                short="Open to all",
                colour="amber",
                noun="list",
                only=_wide_open,
                name="List",
                under=("members: {Members}", "owned by {Owners}"),
                when="Last mail received",
                ungrouped=True,
            ),
            Block(
                "Every list",
                how="Outside members, and lists anybody outside can write to, are worth a look when you're here.",
                title="The other lists",
                short="Others",
                only=_flag(None),
                name="List",
                under=(
                    "{Address}",
                    "{Type}",
                    "owned by {Owners}",
                    "outside members: {External members}",
                    "takes mail from outside: {Accepts mail from outside}",
                    "last mail {Last mail received}",
                ),
                figure="Members",
                colour="slate",
                ungrouped=True,
            ),
        ),
        owner=_lists_owner,
    ),
    "mail-protection": Paper(
        letter="It shows the rules and filters your email goes through, and any gaps in them.",
        answer=_protection_answer,
        blocks=(
            Block(
                GAPS,
                "Close the ways round the spam filter",
                "Allow the one address you need in the Tenant Allow/Block Lists of [Microsoft Defender](defender) "
                "instead. If it has to be a rule, make it also check that the sender [passed DMARC]("
                + SAFE_LISTS
                + "). Then take the name off, or turn the rule off.",
                short="Filter gaps",
                colour="red",
                noun="setting",
                only=_skips,
                name="Item",
                under=("{Kind}", "{What to check}"),
                ungrouped=True,
            ),
            Block(
                GAPS,
                "Check the rules that send mail outside",
                "Ask who needs it and whether it still goes to the right place. If nobody knows, turn the rule off in "
                "the [Exchange admin centre](exchange), under Mail flow, Rules.",
                short="Sent outside",
                colour="red",
                noun="rule",
                only=lambda x: _copies(x) and not _skips(x),
                name="Item",
                under=("{What to check}",),
                ungrouped=True,
            ),
            Block(
                GAPS,
                "Check these connectors",
                "They're in the [Exchange admin centre](exchange), under Mail flow, Connectors. Change one out of "
                "hours: a mistake stops mail.",
                short="Connectors",
                colour="amber",
                noun="connector",
                only=lambda x: _connector(x) and not _skips(x) and not _copies(x),
                name="Item",
                under=("{What to check}",),
                ungrouped=True,
            ),
            Block(
                GAPS,
                "Turn on Microsoft's Standard protection",
                "It puts these right at once, and comes before the policies here. In [Microsoft Defender]("
                "defender), go to Policies & rules, Threat policies, [Preset Security Policies]("
                + LEARN
                + "defender-office-365/preset-security-policies).",
                short="Policies",
                colour="amber",
                noun="setting",
                only=lambda x: not _skips(x) and not _copies(x) and not _connector(x) and "policy" in str(x["Kind"]),
                name="Item",
                under=("{Kind}", "{What to check}"),
                ungrouped=True,
            ),
            Block(
                GAPS,
                "Look at the rest",
                "Ask who set each one up and whether it's still needed. They're in the "
                "[Exchange admin centre](exchange), under Mail flow.",
                short="The rest",
                colour="blue",
                noun="setting",
                only=lambda x: (
                    not _skips(x) and not _copies(x) and not _connector(x) and "policy" not in str(x["Kind"])
                ),
                name="Item",
                under=("{Kind}", "{What to check}"),
                ungrouped=True,
            ),
            Block(
                "Mail flow rules",
                how="The lowest priority number runs first.",
                title="Every mail flow rule",
                short="Rules",
                columns=("Rule", "Priority", "On", "If", "Then", "Except if", "Last changed"),
                ungrouped=True,
            ),
            Block(
                "Connectors",
                how="Where mail is handed to another system, or taken from one.",
                title="Every connector",
                short="Every connector",
                name="Connector",
                under=("{Direction}", "{Type}", "on: {On}", "{Domains}", "{Servers}", "encryption: {Encryption}"),
                ungrouped=True,
            ),
            Block(
                "Protection policies",
                how="What each one is set to now.",
                title="Every protection policy",
                short="Every policy",
                name="Policy",
                under=("{Kind}", "{Applies to}", "{Preset}", "{Settings}"),
                ungrouped=True,
            ),
            Block(
                "Mailboxes with limits of their own",
                how="These don't follow the usual limits, so look here when somebody's mail is refused.",
                title="Mailboxes with limits of their own",
                short="Limits",
                name="Mailbox",
                under=(
                    "written to by: {Who can write to it}",
                    "sends up to {Largest it can send}",
                    "receives up to {Largest it can receive}",
                    "{Recipients a message} recipients a message",
                ),
            ),
        ),
        owner=_protection_owner,
    ),
    "phishing-training": Paper(
        letter="It shows how your people did with practice scam emails, and what training is still to do.",
        answer=_training_answer,
        blocks=(
            Block(
                AGAIN,
                "Sit down with the people who keep falling for them",
                "Go through the last one together and what gave it away. Keep it private: people who are embarrassed "
                "stop reporting.",
                short="Caught again",
                colour="amber",
                noun="person",
                name="{Person>Email}",
                under=("caught {Times caught} times", "training: {Training}"),
                when="Last fell for one",
                ungrouped=True,
            ),
            Block(
                UNFINISHED,
                "Chase the training they haven't finished",
                "Ask their manager to give them the time. What each person has left is in "
                f"[Microsoft Defender](defender), under "
                f"[Attack simulation training]({LEARN}defender-office-365/attack-simulation-training-simulations).",
                short="Training",
                colour="amber",
                noun="course",
                name="{Person>Email}",
                under=("{Training}", "{Status}"),
                when="Assigned",
                ungrouped=True,
            ),
            Block(
                SIMULATIONS,
                how="Fewer people falling for them, and more reporting them, is what you're after.",
                title="Every simulation",
                short="Simulations",
                columns=("Simulation", "Sent", "Technique", "People", "Fell for it", "Share who fell", "Reported"),
                ungrouped=True,
            ),
            Block(
                "Everyone tested",
                how="Over the last 12 months.",
                title="Everyone who was tested",
                short="Everyone",
                columns=("Person", "Simulations", "Clicked", "Fell for", "Reported", "Training"),
                ungrouped=True,
            ),
        ),
        owner=_training_owner,
    ),
    "domains": Paper(
        letter="It shows whether somebody else could send email that looks like it comes from you.",
        answer=_domains_answer,
        figures=("Domains checked", FORGED, "DKIM not signing"),
        blocks=(
            Block(
                "Domains",
                "Correct SPF",
                "One TXT record at the DNS host, naming every service that sends as this domain and ending in -all. "
                f"[Microsoft's steps]({EMAIL_AUTH}spf-configure) have the value. A second SPF record breaks the first.",
                short="SPF",
                colour="red",
                noun="domain",
                only=lambda x: _wrong("SPF")(x) and not _silent(x),
                name="Domain",
                under=("SPF: {SPF}", "{What to fix}"),
                ungrouped=True,
            ),
            Block(
                "Domains",
                "Turn on DKIM signing",
                "In [Microsoft Defender](defender), go to Policies & rules, Threat policies, Email authentication "
                f"settings, [DKIM]({EMAIL_AUTH}dkim-configure). Add the two CNAME records it shows at the DNS host, "
                "then turn signing on.",
                short="DKIM",
                colour="amber",
                noun="domain",
                only=lambda x: _wrong("DKIM")(x) and not _silent(x),
                name="Domain",
                under=("DKIM: {DKIM}", "mail goes to {Receives mail via}"),
                ungrouped=True,
            ),
            Block(
                "Domains",
                "Move DMARC to reject",
                f"Do this once SPF and DKIM pass. "
                f"[Go from p=none to quarantine, then reject]({EMAIL_AUTH}dmarc-configure), and read the reports "
                "between steps. Going too fast stops the client's own mail.",
                short="DMARC",
                colour="red",
                noun="domain",
                only=lambda x: _wrong("DMARC")(x) and not _silent(x),
                name="Domain",
                under=("DMARC: {DMARC}", "SPF: {SPF}", "DKIM: {DKIM}"),
                ungrouped=True,
            ),
            Block(
                "Domains",
                "Lock the domains that send no mail",
                "Two TXT records at the DNS host: “v=spf1 -all” on the domain, and “v=DMARC1; p=reject;” on _dmarc. "
                "Check first that no website or system sends from it.",
                short="Send no mail",
                colour="blue",
                noun="domain",
                only=lambda x: _silent(x) and (_wrong("SPF")(x) or _wrong("DMARC")(x)),
                name="Domain",
                under=("SPF: {SPF}", "DMARC: {DMARC}"),
                ungrouped=True,
            ),
            Block(
                "Domains",
                "Make other servers encrypt what they send",
                f"Last, and optional. [Publish an MTA-STS policy]({LEARN}exchange/security-and-compliance/"
                "enhance-mail-flow-using-strict-transport-security) in testing mode first. A mistake in enforce mode "
                "stops mail coming in.",
                short="Encryption",
                colour="blue",
                noun="domain",
                only=_wrong("MTA-STS"),
                name="Domain",
                under=("MTA-STS: {MTA-STS}", "TLS-RPT: {TLS-RPT}"),
                ungrouped=True,
            ),
            Block(
                "Domains",
                how="Where each one stands, check by check.",
                title="Every domain, check by check",
                short="Every domain",
                columns=("Domain", "Receives mail via", "SPF", "DKIM", "DMARC", "MTA-STS", "TLS-RPT"),
                ungrouped=True,
            ),
            Block(
                "Published records",
                how="As public DNS has them now, to copy from.",
                title="The records as they are",
                short="Records",
                columns=("Domain", "SPF record", "DMARC record", "MTA-STS policy", "MX"),
                ungrouped=True,
            ),
        ),
        owner=_domains_owner,
    ),
    "domain-names": Paper(
        letter="It shows when each of your domain names runs out, and who it is registered with.",
        answer=_names_answer,
        blocks=(
            Block(
                EVERY_NAME,
                "Sort these out today",
                "Sign in at the company it's registered with, or ring them. Find out who pays and whether it's gone "
                "through.",
                short="Today",
                colour="red",
                noun="name",
                only=_renewal(*AT_RISK),
                name="Domain",
                under=("{Renewal}", *NAME_UNDER),
                when="Runs out",
                ungrouped=True,
            ),
            Block(
                EVERY_NAME,
                "Make sure these renew",
                "Check that renewal is switched on, and that the card on the account hasn't run out.",
                short="Renew",
                colour="amber",
                noun="name",
                only=_renewal(ENDING),
                name="Domain",
                under=("with {Registered with}", "{Days left} days left"),
                when="Runs out",
                ungrouped=True,
            ),
            Block(
                EVERY_NAME,
                "Check the new name servers were meant",
                "Ask whoever looks after the website. If nobody made the change, get into the account at the company "
                "it's registered with, change its password and put the old ones back.",
                short="Name servers",
                colour="amber",
                noun="name",
                only=_moved,
                name="Domain",
                under=("now {Name servers}", "before: {Name servers before}", "with {Registered with}"),
                when="Name servers changed",
                ungrouped=True,
            ),
            Block(
                EVERY_NAME,
                "Find out when these run out",
                "The public registry doesn't say. Look in the account at the company it's registered with, and put the "
                "date in your calendar.",
                short="No date",
                colour="blue",
                noun="name",
                only=lambda x: _renewal(*UNDATED[:3])(x) and not _moved(x),
                name="Domain",
                under=("{Renewal}", *NAME_UNDER),
                ungrouped=True,
            ),
            Block(
                EVERY_NAME,
                how="Nothing to do for these.",
                title="In date",
                short="In date",
                only=lambda x: _renewal("In date", UNDATED[3])(x) and not _moved(x),
                name="Domain",
                under=("with {Registered with}", "name servers {Name servers}"),
                when="Runs out",
                ungrouped=True,
            ),
        ),
        owner=_names_owner,
    ),
}

PAPERS: dict[str, Paper] = {**FIRST, **SECOND}
