"""Papers about who can sign in and how: Conditional Access, admins, apps and settings."""

from __future__ import annotations

import re
from collections.abc import Callable

from ...countries import named
from ...coverage import BREAK_GLASS_NAME
from ...text import plural
from .. import cover_pictures_access as drawn
from ..cells import display
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, amount, blank, counted, number

LEARN = "https://learn.microsoft.com/"
PASSKEYS = f"{LEARN}entra/identity/authentication/how-to-authentication-passkeys-fido2"
REMOVE_ROLE = f"{LEARN}entra/identity/role-based-access-control/groups-remove-assignment"
EXPIRY = f"{LEARN}microsoft-365/admin/manage/set-password-expiration-policy"
SMTP = f"{LEARN}exchange/clients-and-mobile-in-exchange-online/authenticated-client-smtp-submission"
REVOKE = f"{LEARN}entra/identity/users/users-revoke-access"
OLD_CLIENTS = f"{LEARN}entra/identity/conditional-access/policy-block-legacy-authentication"
CROSS_TENANT = f"{LEARN}entra/external-id/cross-tenant-access-settings-b2b-collaboration"
LOCATIONS = f"{LEARN}entra/identity/conditional-access/concept-assignment-network"
TAKEN = f"{LEARN}defender-office-365/responding-to-a-compromised-email-account"
RELAY = (
    f"{LEARN}exchange/mail-flow-best-practices/how-to-set-up-a-multifunction-device-or-application-to-send-email-"
    "using-microsoft-365-or-office-365"
)
ACTIONS = f"{LEARN}defender-xdr/microsoft-secure-score-improvement-actions"
MANAGE = f"{LEARN}defender-xdr/manage-incidents"
DEVELOPER = f"{LEARN}entra/identity/role-based-access-control/delegate-app-roles"
CONSENT = f"{LEARN}entra/identity/enterprise-apps/configure-admin-consent-workflow"
RISK = f"{LEARN}entra/id-protection/howto-identity-protection-remediate-unblock"

# -- What the papers here share --------------------------------------------------------------------------------------


class Jobs:
    """Which job each of a table's rows is: the first whose words its column has, so nothing is told to do twice.
    ``but`` says of a row and the job it would be whether it's one after all."""

    def __init__(self, column: str, but: Callable[[dict, str], bool] | None = None, **words: tuple[str, ...]):
        self.column, self.but, self.words = column, but, words

    def of(self, row: dict) -> str:
        said = str(row.get(self.column) or "")
        job = next((job for job, words in self.words.items() if any(w in said for w in words)), "")
        return "" if job and self.but and not self.but(row, job) else job

    def only(self, *jobs: str) -> Callable[[dict], bool]:
        return lambda row: self.of(row) in jobs

    def rows(self, r: Read, table: str, *jobs: str) -> list[dict]:
        return [x for x in _rows(r, table) if self.of(x) in jobs]


def _rows(r: Read, title: str) -> list[dict]:
    """Every row of a table, including those a PDF leaves out for length."""
    s = r.section(title)
    if s is None:
        return []
    s = s.uncut or s
    flags = [*s.flags, *[None] * (len(s.rows) - len(s.flags))]
    return [dict(zip(s.columns, row, strict=True)) | {"flag": f} for row, f in zip(s.rows, flags, strict=True)]


def _flagged(row: dict) -> bool:
    return bool(row.get("flag"))


def _fine(row: dict) -> bool:
    return not row.get("flag")


def _either(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _bits(*parts: tuple[str, int, str]) -> list[Bit]:
    return [Bit(label, f"{n:,}", n, colour) for label, n, colour in parts if n]


def _who(account) -> str:
    """An account as a client knows it: a guest by their own address, not the one Microsoft makes from it."""
    name, guest, _ = str(account).partition("#EXT#")
    return "@".join(name.rsplit("_", 1)) if guest else name


def _old_way(row: dict) -> bool:
    """Open to old sign-ins, and not an emergency account, which is left out of the rules on purpose."""
    return str(row.get("Legacy sign-in blocked")) == "No" and not _emergency(row)


def _emergency(row: dict) -> bool:
    return bool(BREAK_GLASS_NAME.search(str(row.get("Account") or "")))


def _place(codes) -> str:
    """Countries by name, as a table has them: "France, United States" for "FR, US"."""
    return ", ".join(named(c).removeprefix("the ") or c for c in str(codes).split(", "))


def _borrows(row: dict) -> str:
    return "Only when switched on" if str(row.get("How assigned")).startswith("Eligible") else ""


def _foot(r: Read, label: str) -> str:
    """What a figure says under itself."""
    return next((str(t.foot or "") for t in (*r.report.tiles, *r.report.highlights) if t.label == label), "")


# -- Admins and roles ------------------------------------------------------------------------------------------------

HOLDERS, EMERGENCY, GROUPS = "Privileged role holders", "Break-glass accounts", "Exchange's own admin groups"
ACTIVATING = "What activating a role asks for"
ADMINS = Jobs(
    "What to check",
    # An emergency account is meant to be out of the policies, and has a table of its own.
    but=lambda row, job: job != "mfa" or not _emergency(row),
    left=("Disabled account",),
    mfa=("No MFA set up", "MFA isn't required"),
    outside=("Guest account", "Account from outside"),
    synced=("Synced from on-premises",),
    idle=("No sign-in for",),
    other=("App with an admin role", "Role given to a group"),
)
EXCHANGE = Jobs(
    "What to check",
    left=("Disabled account",),
    mfa=("No MFA set up",),
    outside=("Account from outside",),
    other=("Check who's in", "App with admin rights"),
)


def _admins_answer(r: Read) -> Answer | None:
    holders = _rows(r, HOLDERS)
    if not holders:
        return None
    n = {job: len(ADMINS.rows(r, HOLDERS, job)) for job in ("mfa", "outside", "synced", "idle", "left", "other", "")}
    spare = {str(x["Account"]) for x in _rows(r, EMERGENCY) if str(x["What to check"]) != "Nothing"}
    kept = sum(1 for x in ADMINS.rows(r, HOLDERS, "") if str(x["Account"]) in spare)
    todo = sum(k for job, k in n.items() if job) + kept
    bits = _bits(
        ("No second step", n["mfa"], "critical"),
        ("From outside", n["outside"], "red"),
        ("Not used", n["idle"] + n["left"], "amber"),
        ("Synced from on-premises", n["synced"], "amber"),
        ("App or group", n["other"], "blue"),
        ("Kept for emergencies", kept, "slate"),
        ("Nothing to do here", n[""] - kept, "teal"),
    )
    say = "Accounts, apps and groups that can change security settings, people or data."
    if not todo:
        return Answer(f"{plural(len(holders), 'administrator')}, none to put right", say, bits)
    return Answer(f"{todo} of {plural(len(holders), 'administrator')} to look at", say, bits)


def _admins_owner(r: Read) -> Owner | None:
    n, bare = r.count("Privileged accounts"), r.count("Admins without MFA")
    holders = _rows(r, HOLDERS)
    if not n or not holders:
        return None
    text = [
        "An administrator's account can reset anybody's password, read anybody's email and switch protection off. "
        "It's the one a thief wants most, so there should be few of them, and each should be harder to open than an "
        "ordinary account."
    ]
    known = all(str(x["MFA set up"]) == "Yes" for x in holders if str(x["Kind"]) in ("User", "Guest"))
    asks, outside = [], ADMINS.rows(r, HOLDERS, "outside")
    open_to_all = f"{number(n)} {_either(n, 'account', 'accounts')} can change how your systems work"
    if bare:
        without = [x for x in holders if "No MFA set up" in str(x["What to check"])]
        spare = [x for x in without if _emergency(x)]
        story = Story(
            f"{number(bare)} password-only {_either(bare, 'administrator', 'administrators')}",
            f"{open_to_all}, and {number(bare).lower()} of them {_either(bare, 'has', 'have')} no second sign-in step.",
            lambda ink: drawn.rack(ink, n, bare),
            "Administrators need a second step",
        )
        text.append(
            f"{number(bare)} of yours {_either(bare, 'has', 'have')} only a password. Anybody who guesses or steals "
            "that password has the run of everything."
            + (" It's the account kept for emergencies, which is easy to forget." if len(spare) == bare == 1 else "")
        )
        asks.append(
            Ask(
                "Add a second step to every administrator",
                "It's the most useful thing on this page. For an account kept for emergencies we'd use a small "
                "security key that stays in your safe.",
                "Agree who holds that key." if spare else "Let each of them know we'll be in touch to set it up.",
            )
        )
    elif bare == 0 and known:
        story = Story(
            "Administrators all have two steps",
            f"{open_to_all}, and everybody who uses one has a second sign-in step.",
            lambda ink: drawn.rack(ink, n, 0),
            "How your administrators are protected",
        )
        text.append("That's how it should be: a stolen password isn't enough to get in as one of them.")
    else:
        story = Story(
            f"{number(n)} {_either(n, 'account runs', 'accounts run')} your systems",
            f"{open_to_all}.",
            lambda ink: drawn.rack(ink, n, 0),
            "Who runs your systems",
        )
    if r.said("Break-glass accounts") == "None found":
        asks.append(
            Ask(
                "Keep a spare way in",
                "There's no account set aside for emergencies. If a setting goes wrong or a phone is lost, everybody "
                "who can fix it could be locked out at once.",
                "Agree where its security key is kept, and who may use it.",
            )
        )
    if outside:
        k = len(outside)
        asks.append(
            Ask(
                f"Check {_either(k, 'the outsider', f'the {k} outsiders')} still "
                f"{_either(k, 'needs', 'need')} these rights",
                f"{counted(k, 'account')} with these rights {_either(k, 'belongs', 'belong')} to somebody outside the "
                "company. If their work is finished, the rights should go too.",
                f"Tell us whether {_either(k, 'they are', 'each is')} still working for you.",
            )
        )
    full = r.count("Global Administrators")
    if full and full > 4:
        asks.append(
            Ask(
                "Have fewer people with full control",
                f"{number(full)} accounts can do anything at all. Microsoft suggests between 2 and 4.",
                "Tell us who really needs it. The others can have a smaller role.",
            )
        )
    if not asks:
        text.append("There's nothing here for you to do. We look at this list again whenever it changes.")
    figures = [(str(n), "can change your systems", "")]
    if full is not None:
        figures.append((str(full), "of them with full control", ""))
    kinds = {"App": "A program, not a person", "Group": "A group of people", "Guest": "Outside the company"}
    rows = [
        (
            _who(x["Account"]),
            kinds.get(str(x["Kind"]), "Kept for emergencies" if _emergency(x) else _borrows(x)),
            {"Yes": "Yes", "No": "No"}.get(str(x["MFA set up"]), "Not known" if str(x["Kind"]) != "App" else "–"),
        )
        for x in holders
    ]
    table = Table("Who can change your systems", ("Account", "", "Second step"), rows)
    return Owner(story, "", text, figures, [], asks[:3], table)


# -- Routes to admin -------------------------------------------------------------------------------------------------

ROUTES, ROUTE_APPS = "Who could end up with admin rights", "Apps that could hand out admin rights"
CONTROL, SWITCH = ("Through a group", "Through an app"), "Can switch on a role"


def _controls(row: dict) -> bool:
    return any(w in str(row.get("Route")) for w in CONTROL)


def _switches(row: dict) -> bool:
    return not _controls(row) and SWITCH in str(row.get("Route"))


def _routes_answer(r: Read) -> Answer | None:
    people, full = _rows(r, ROUTES), r.count("Could reach full control")
    if full is None or not people:
        return None
    some = [x for x in people if _controls(x)]
    switch = [x for x in people if _switches(x)]
    bits = _bits(
        ("Through a group or app they control", len(some), "red"),
        ("Can switch on a role", len(switch), "blue"),
        ("Another way", len(people) - len(some) - len(switch), "amber"),
    )
    return Answer(
        f"{plural(len(people), 'account')} could become an admin",
        f"{number(full)} of them could reach full control."
        if 0 < full < len(people)
        else ("Full control, over everything." if full else "None of them could reach full control."),
        bits,
        ("Could reach full control", "Through something they control", "Can switch on a role"),
    )


def _routes_owner(r: Read) -> Owner | None:
    people, apps = _rows(r, ROUTES), _rows(r, ROUTE_APPS)
    if r.count("Could reach full control") is None or r.count(ROUTE_APPS) is None:
        return None
    n, control = len(people), [x for x in people if _controls(x)]
    text = [
        "Some accounts can't change your systems today, but could give themselves the right to. Often nobody meant "
        "it: somebody set up a program years ago, and still owns it, and the program can do anything."
    ]
    if not n and not apps:
        if r.report.gaps:  # something wasn't looked at, so it can't be called good news
            return None
        story = Story(
            "No hidden administrators found",
            "We looked for accounts and programs that could give themselves full control, and found none.",
            lambda ink: drawn.side_doors(ink, 0),
            "Nobody else found with these rights",
        )
        return Owner(story, "", [*text, "There's nothing for you to do. We look again every time we collect."])
    asks = []
    if control:
        k = len(control)
        asks.append(
            Ask(
                _either(k, "Close the way in nobody planned", f"Close the {k} ways in nobody planned"),
                f"{counted(k, 'person')} {_either(k, 'looks', 'look')} after a program or a group that can make "
                "anybody an administrator. We'd move that to an administrator, and nothing they do every day changes.",
                f"Let {_either(k, 'them', 'each of them')} know, so it isn't a surprise.",
            )
        )
    if apps:
        k = len(apps)
        asks.append(
            Ask(
                _either(k, "Check the program with these rights", f"Check the {k} programs with these rights"),
                "They run by themselves, with nobody signed in. A backup may need it. Something you stopped using "
                "doesn't.",
                "Tell us which of these you still use: " + ", ".join(str(x["App"]) for x in apps[:4]) + ".",
            )
        )
    switch = [x for x in people if _switches(x)]
    if switch:
        k = len(switch)
        asks.append(
            Ask(
                "Ask for approval first",
                f"{counted(k, 'person')} can switch administrator rights on when they need them, which is a good way "
                "to work. It's better still when a second person has to agree.",
                "Tell us who should be asked.",
            )
        )
    if n:
        story = Story(
            f"{number(n)} could become {_either(n, 'an administrator', 'administrators')}",
            f"{counted(n, 'account')} could make {_either(n, 'itself', 'themselves')} an administrator without "
            "anybody being asked."
            if not switch
            else f"{counted(n, 'account')} {_either(n, 'is not an administrator', 'are not administrators')} today, "
            "but could become one.",
            lambda ink: drawn.side_doors(ink, n),
            "How they could get these rights",
        )
    else:
        k = len(apps)
        story = Story(
            f"{number(k)} {_either(k, 'program', 'programs')} with administrator power",
            f"{counted(k, 'program')} could give anybody administrator rights, with nobody signed in.",
            lambda ink: drawn.rack(ink, k, k),
            "Programs that can change everything",
        )
    ways = {True: "Through something they look after", False: "Can switch it on"}
    rows = [(_who(x["Account"]), ways[_controls(x)] if _controls(x) or _switches(x) else "Another way") for x in people]
    table = Table("Who it is", ("Account", "How"), rows) if rows else None
    figures = [(str(n), "could become an administrator", ""), (str(len(apps)), "programs with these rights", "")]
    return Owner(story, "", text, [f for f in figures if f[0] != "0"], [], asks, table)


# -- Intune admins ---------------------------------------------------------------------------------------------------

MANAGERS = "People who can manage devices"
DEVICES = Jobs(
    "What to check",
    left=("Disabled account",),
    mfa=("No MFA set up",),
    outside=("Guest account", "Account from outside"),
)


def _people(rows: list[dict]) -> int:
    """How many people a table with a row for each of their roles has."""
    return len({str(x["Account"]) for x in rows})


def _intune_answer(r: Read) -> Answer | None:
    n = r.count("Can manage devices")
    if not n:
        return None
    mfa = _people(DEVICES.rows(r, MANAGERS, "mfa"))
    outside = _people(DEVICES.rows(r, MANAGERS, "outside"))
    if mfa + outside > n or r.count("Intune admins without MFA") != mfa:
        return None
    bits = _bits(
        ("No MFA", mfa, "critical"),
        ("From outside", outside, "amber"),
        ("Nothing to do here", n - mfa - outside, "teal"),
    )
    return Answer(
        f"{plural(n, 'person')} can wipe a device",
        "Or lock it, or change its settings, as far as their role allows.",
        bits,
        ("Can manage devices", "Intune admins without MFA"),
    )


def _intune_owner(r: Read) -> Owner | None:
    n, bare = r.count("Can manage devices"), r.count("Intune admins without MFA")
    if not n:
        return None
    rows = [x for x in _rows(r, MANAGERS) if DEVICES.of(x) != "left"]
    outside = {str(x["Account"]) for x in rows if any(w in str(x["What to check"]) for w in DEVICES.words["outside"])}
    deck = f"{counted(n, 'person')} can lock or erase the company's laptops and phones from anywhere"
    text = [
        "That's useful when a laptop is stolen: we can erase it before anybody reads what's on it. It also means that "
        "whoever gets into one of these accounts could do it to every device at once."
    ]
    asks = []
    if bare:
        deck += f", and {number(bare).lower()} of them {_either(bare, 'has', 'have')} no second sign-in step."
        asks.append(
            Ask(
                f"Protect {_either(bare, 'the account', f'the {bare} accounts')} with only a password",
                "A stolen password would be enough to erase your devices. With a second step it isn't.",
                f"Let {_either(bare, 'its owner', 'their owners')} know we'll be in touch to set it up.",
            )
        )
    else:
        deck += ", and none of them is known to be without a second sign-in step." if bare == 0 else "."
    if outside:
        k = len(outside)
        asks.append(
            Ask(
                f"Check {_either(k, 'the outsider', f'the {k} outsiders')} still {_either(k, 'needs', 'need')} it",
                f"{number(k)} of these accounts {_either(k, 'belongs', 'belong')} to somebody outside the company.",
                "Tell us whether they're still working for you.",
            )
        )
    if not asks and bare == 0:
        text.append("There's nothing for you to do here. We'll tell you if somebody is added.")
    people: dict[str, tuple] = {}
    for x in rows:
        name = str(x["Account"])
        reach = "Every device" if "Everything" in str(x["Over"]) or "All devices" in str(x["Over"]) else str(x["Over"])
        if name not in people or reach == "Every device":
            mfa = str(x["MFA set up"])
            people[name] = (_who(name), reach, mfa if mfa in ("Yes", "No") else "Not known")
    return Owner(
        Story(
            f"{number(n)} can erase laptops",
            deck,
            lambda ink: drawn.crowd(ink, n, bare or 0),
            "Who can erase a laptop",
        ),
        "",
        text,
        [(str(n), _either(n, "person can do this", "people can do this"), "")],
        [],
        asks,
        Table("Who can do it", ("Account", "Which devices", "Second step"), list(people.values())),
    )


# -- Administrative units --------------------------------------------------------------------------------------------

UNITS, SCOPED = "Every unit", "Scoped admins"


def _paused(row: dict) -> bool:
    return "paused" in str(row.get("Membership"))


def _hollow(row: dict) -> bool:
    """Nobody in it, or nobody looking after it."""
    empty = not any(row.get(c) for c in ("Users", "Groups", "Devices"))
    return not _paused(row) and (empty or row.get("Scoped admins") == 0)


def _units_answer(r: Read) -> Answer | None:
    units = _rows(r, UNITS)
    if not units:
        return None
    paused, hollow = sum(map(_paused, units)), sum(map(_hollow, units))
    bits = _bits(
        ("Rule paused", paused, "amber"),
        ("Doing nothing", hollow, "slate"),
        ("Working", len(units) - paused - hollow, "teal"),
    )
    todo = paused + hollow
    big = f"{todo} of {plural(len(units), 'unit')} to look at" if todo else f"{plural(len(units), 'unit')}, all in use"
    return Answer(big, "Each lets an admin look after some of the company instead of all of it.", bits)


def _units_owner(r: Read) -> Owner | None:
    units, admins = _rows(r, UNITS), _rows(r, SCOPED)
    n = r.count("Scoped admins")
    if not units or n is None:
        return None
    blocked = [x for x in admins if str(x["Sign-in"]) == "Blocked"]
    idle = [x for x in units if _hollow(x)]
    text = [
        "Most administrators can change things for everybody. You can also give somebody the same tools for one "
        "office or team only, so a mistake or a stolen password stays inside it."
    ]
    asks = []
    if blocked:
        names = ", ".join(dict.fromkeys(str(x["Name"]) for x in blocked[:3]))
        text.append(
            f"{number(len(blocked))} of these roles still {_either(len(blocked), 'belongs', 'belong')} to an account "
            "that can't sign in any more, so that part of the company may have nobody looking after it."
        )
        asks.append(
            Ask(
                "Name somebody to take over",
                f"{names} can't sign in any more. We'd take the role away and give it to whoever does the job now.",
                "Tell us who that is.",
            )
        )
    if idle:
        k = len(idle)
        asks.append(
            Ask(
                f"Decide about {_either(k, 'the part', f'the {k} parts')} nobody uses",
                f"{', '.join(str(x['Unit']) for x in idle[:4])}: set up, but with nobody in "
                f"{_either(k, 'it', 'them')} or nobody looking after {_either(k, 'it', 'them')}.",
                f"Tell us whether you still want {_either(k, 'it', 'them')}. If not, we'll clear it away.",
            )
        )
    if not asks:
        text.append("Each one is in use, so there's nothing for you to do.")
    k = len(units)
    deck = f"{counted(n, 'person')} {_either(n, 'looks', 'look')} after only their own part of the company."
    if not n:
        deck = f"{counted(k, 'part')} of the company can be looked after separately, but nobody has been given one."
    return Owner(
        Story(
            f"{number(n)} {_either(n, 'admin', 'admins')} with limited reach"
            if n
            else "No local administrators chosen",
            deck,
            lambda ink: drawn.windows(ink, k, sum(1 for x in units if x["Scoped admins"])),
            "Who looks after which part",
        ),
        "",
        text,
        [(str(k), _either(k, "part set up", "parts set up"), ""), (str(n), "looking after them", "")],
        [],
        asks,
        Table(
            "Who looks after what",
            ("Part of the company", "Looked after by"),
            [(str(x["Unit"]), str(x["Admins"]) if x["Scoped admins"] else "Nobody") for x in units],
        ),
    )


# -- PIM role activations --------------------------------------------------------------------------------------------

ACTIVATED = "Completed activations"


def _pim_owner(r: Read) -> Owner | None:
    n, rows = r.count(ACTIVATED), _rows(r, ACTIVATED)
    what = (
        "Administrator rights are safest when they're borrowed: somebody asks for them, does the job, and they switch "
        "off again after a few hours. A password stolen on an ordinary day then opens an ordinary account."
    )
    if n is None:
        if "P2" not in _foot(r, ACTIVATED):
            return None
        story = Story(
            "Admin rights never switch off",
            "Your licences don't include borrowing administrator rights for an hour or two, so whoever has them has "
            "them all day.",
            lambda ink: drawn.clocks(ink, 6),
            "Why your admin rights stay on",
        )
        return Owner(
            story,
            "",
            [
                what,
                "It needs a dearer licence for each administrator, and it isn't the first thing to spend on. Two free "
                "habits do most of the good: keep administrators few, and give each of them a separate account for "
                "that work. We'll suggest the licence if that changes.",
            ],
            [("All day", "admin rights are on", "")],
        )
    if not n:
        story = Story(
            "Nobody used temporary admin rights",
            "Nobody switched on administrator rights in the time this covers.",
            lambda ink: drawn.clocks(ink, 0),
            "Temporary admin rights",
        )
        return Owner(
            story,
            "",
            [what, "There's nothing for you to do. If nobody ever needs them, we can take them away."],
            [("0", "times anybody used them", "")],
        )
    people = len({str(x["Account"]) for x in rows})
    story = Story(
        f"Admin rights used {plural(n, 'time')}",
        f"{counted(people, 'person')} switched on administrator rights {plural(n, 'time')} when they needed them.",
        lambda ink: drawn.clocks(ink, min(n, 6)),
        "Who switched on admin rights",
    )
    text = [
        what,
        "This is the list of when that happened. A name you don't expect, or a time when nobody was working, is worth "
        "a question.",
    ]
    table = Table(
        "The latest",
        ("When", "Who", "What for"),
        [(display(x["When (UTC)"]), _who(x["Account"]), str(x["Admin role"])) for x in rows],
    )
    return Owner(
        story, "", text, [(str(n), "times", ""), (str(people), _either(people, "person", "people"), "")], [], [], table
    )


# -- Access reviews --------------------------------------------------------------------------------------------------

REVIEWS, ROUNDS = "Access reviews", "Every round"
REVIEW_JOBS = Jobs(
    "What to check",
    ignored=("Nobody decided", "less than half"),
    undecided=("left undecided", "Hasn't run in the last year"),
)


def _to_remove(row: dict) -> bool:
    return not REVIEW_JOBS.of(row) and bool(row.get("To be removed"))


def _reviews_answer(r: Read) -> Answer | None:
    rows = r.rows(REVIEWS)
    if not rows:
        return None
    ignored, half = (len(REVIEW_JOBS.rows(r, REVIEWS, job)) for job in ("ignored", "undecided"))
    takes = sum(_to_remove(x) for x in rows)
    say = "A review only helps when somebody who knows the people answers it."
    n, bits = ignored + half, []
    for label, count, colour in (
        ("Few or no answers", ignored, "red"),
        ("Left half done", half, "amber"),
        ("Removals to check", takes, "blue"),
        ("Nothing to do", len(rows) - n - takes, "teal"),
    ):
        bits += [Bit(label, f"{count:,}", count, colour)] if count else []
    big = f"{n} of {plural(len(rows), 'review')} unanswered" if n else f"{plural(len(rows), 'review')}, all answered"
    return Answer(big, say, bits)


def _reviews_owner(r: Read) -> Owner | None:
    n = r.count(REVIEWS)
    if n is None:
        return None
    text = [
        "People change jobs, projects end and suppliers move on, but their access stays until somebody takes it away. "
        "A review asks whoever knows them one question: does this person still need it?"
    ]
    if not n:
        return Owner(
            Story(
                "Nobody checks old access",
                "No regular check is set up of who still needs what they can open.",
                lambda ink: drawn.checklist(ink, 6, 0),
                "Why old access needs checking",
            ),
            "",
            text,
            asks=[
                Ask(
                    "Start with administrators and guests",
                    "Every three months, each is confirmed or taken away. Your licences already include it.",
                    "Tell us who should answer for each.",
                )
            ],
        )
    reviews, ignored = _rows(r, REVIEWS), REVIEW_JOBS.rows(r, REVIEWS, "ignored")
    rows = [
        (
            str(x["Review"]),
            "Not yet" if blank(x["Last finished"]) else display(x["Last finished"]),
            str(x["Decided"] or ""),
        )
        for x in reviews
    ]
    table = Table("Your reviews", ("Review", "Last finished", "Answered"), rows)
    removed = sum(x["To be removed"] or 0 for x in reviews)
    if removed:
        text.append(
            f"Reviewers decided that {plural(removed, 'person', 'people')} no longer "
            f"{_either(removed, 'needs', 'need')} their access. We'll make sure it has gone."
        )
    figures = [(str(n), _either(n, "review set up", "reviews set up"), "")]
    if not ignored:
        done = [x for x in reviews if not blank(x["Last finished"]) and not REVIEW_JOBS.of(x)]
        if len(done) != n:
            return None
        story = Story(
            "Old access is being checked",
            f"{counted(n, 'review')} {_either(n, 'asks', 'ask')} who still needs what they can open, and people "
            f"answered {_either(n, 'it', 'them')}.",
            lambda ink: drawn.checklist(ink, n, n),
            "How old access is checked",
        )
        return Owner(story, "", [*text, "There's nothing for you to do."], figures, [], [], table)
    worst = ignored[0]
    done, _, every = str(worst["Decided"]).partition(" of ")
    if not every.isdigit():
        return None
    figures.append((str(worst["Decided"]), "answered in the last one", ""))
    return Owner(
        Story(
            "An access review went unanswered",
            f"Reviewers were asked whether {every} people still need their access, and "
            f"answered for {number(int(done)).lower()}.",
            lambda ink: drawn.checklist(ink, int(every), int(done)),
            "Few people answered the review",
        ),
        "",
        [*text, "Everybody nobody answers for keeps their access, so an ignored review changes nothing."],
        figures,
        [],
        [
            Ask(
                f"Have somebody answer “{worst['Review']}”",
                f"The last round went to {str(worst['Reviewed by']).lower()}. A review works when it goes to one or "
                "two people who know they'll be asked, and takes them ten minutes.",
                "Give us a name, and we'll send the next round to them.",
            )
        ],
        table,
    )


# -- Passwords and sign-in methods -----------------------------------------------------------------------------------

CODES, STRONGEST = "Text and voice codes ending", "Strongest method"
METHODS, AGE = "Sign-in methods by person", "Password age"
METHOD_JOBS = Jobs(
    "What to do",
    none=("No second factor",),
    admin=("Admin without",),
    phone=("Only a phone",),
    asked=("Asked for a text",),
)
AGE_JOBS = Jobs("What it means", unused=("Never signed in",), old=("no MFA",))
STRENGTHS = (  # as the report orders them
    ("Phishing-resistant", "Passkey, key or Windows Hello", "teal"),
    ("Authenticator app or token", "Authenticator app", "blue"),
    ("Phone (SMS or voice call)", "Text or call only", "amber"),
    ("None", "Password alone", "critical"),
)


def _methods_answer(r: Read) -> Answer | None:
    people = {str(x["Strength"]): x["People"] for x in _rows(r, STRONGEST)}
    said = r.said("Phishing-resistant")
    if (
        not people
        or set(people) - {s for s, _, _ in STRENGTHS}
        or said.partition(" of ")[2] != str(sum(people.values()))
    ):
        return None
    bits = _bits(*((label, people.get(strength, 0), colour) for strength, label, colour in STRENGTHS))
    say = "A copy of Microsoft's sign-in page can fool the others, or they have only a password."
    return Answer(f"{said} have the strongest kind", say, bits, ("Phishing-resistant",))


def _methods_owner(r: Read) -> Owner | None:
    phone = r.count("Phone is the only second factor")
    everyone = r.said("Phishing-resistant").partition(" of ")[2].replace(",", "")
    if phone is None or not everyone.isdigit() or r.section(CODES) is None:
        return None
    total, codes = int(everyone), _rows(r, CODES)
    none = next((x["People"] for x in _rows(r, STRONGEST) if str(x["Strength"]) == "None"), 0)
    admins = METHOD_JOBS.rows(r, METHODS, "admin")
    text = [
        "After the password, Microsoft asks for a second step to prove it's really you. It can be a tap in an app, a "
        "fingerprint, a small key, or a code sent by text. The code by text is the weakest: it can be read, "
        "redirected or talked out of somebody."
    ]
    asks = []
    if codes:
        n, ends = len(codes), display(min(str(x["Codes end"]) for x in codes))
        story = Story(
            f"{number(n)} still {_either(n, 'relies', 'rely')} on texts",
            f"Microsoft stops sending sign-in codes by text or call on {ends}, and {plural(n, 'account')} "
            f"{_either(n, 'has', 'have')} nothing else.",
            lambda ink: drawn.crowd(ink, total, n),
            "Codes by text are ending",
        )
        text.append(
            f"From then on, {_either(n, 'that person has', 'those people have')} to set up something new before they "
            "can get to their email. It's much easier done now, with somebody to help, than on the morning it happens."
        )
        asks.append(
            Ask(
                f"Move {_either(n, 'one person', f'{n} people')} off text codes",
                "We'd set up the free app on their phone, or a small key if they'd rather not use their own phone. It "
                "takes about five minutes each.",
                "Tell them we'll be in touch, and that it comes from you.",
            )
        )
    else:
        story = Story(
            "Nobody relies on text codes",
            "Microsoft is about to stop sending sign-in codes by text, and nobody here depends on them.",
            lambda ink: drawn.crowd(ink, total, 0),
            "Ready for the end of texts",
        )
        text.append("Nobody will be stopped at sign-in when that happens.")
    if admins:
        k = len(admins)
        asks.append(
            Ask(
                f"Give {_either(k, 'the administrator', f'the {k} administrators')} a security key",
                "They can change anything, so they get the most convincing fake sign-in pages. A key only works on the "
                "real one.",
            )
        )
    if none:
        text.append(
            f"{number(none)} of your {total:,} people have no second step at all. The MFA coverage report has their "
            "names, and what we suggest."
            if none > 1
            else "One person has no second step at all. The MFA coverage report has their name, and what we suggest."
        )
    if not asks and not none:
        text.append("There's nothing for you to do.")
    figures = [
        (r.said("Phishing-resistant"), "have the strongest kind", ""),
        (str(phone), "rely on a text or call", ""),
    ]
    table = Table(
        "Who needs something new",
        ("Account", "Codes stop"),
        [(_who(x["Account"]), display(x["Codes end"])) for x in codes],
    )
    return Owner(story, "", text, figures, [], asks, table if codes else None)


# -- Conditional Access ----------------------------------------------------------------------------------------------

POLICIES, COVERED = "Policies", "Coverage by account"
ON_PAPER = "never applies"


def _uncovered(row: dict) -> bool:
    return str(row.get("MFA required by")) == "Nothing"


def _on_trial(row: dict) -> bool:
    return str(row.get("State")).startswith("Report-only")


def _ca_counts(r: Read) -> tuple[int, int, int] | None:
    """Accounts, how many aren't asked for MFA, and how many of those are kept for emergencies."""
    rows = _rows(r, COVERED)
    none = [x for x in rows if _uncovered(x)]
    if not rows or r.count("No policy requires MFA") != len(none):
        return None
    return len(rows), len(none), sum(map(_emergency, none))


def _ca_answer(r: Read) -> Answer | None:
    if (found := _ca_counts(r)) is None:
        return None
    total, none, spare = found
    bits = _bits(
        ("Always asked", total - none, "teal"),
        ("Not asked", none - spare, "critical"),
        ("Kept for emergencies", spare, "slate"),
    )
    say = "Enabled accounts that a policy asks for MFA in every app."
    return Answer(f"{total - none:,} of {total:,} are asked for MFA", say, bits, ("No policy requires MFA",))


def _ca_owner(r: Read) -> Owner | None:
    if (found := _ca_counts(r)) is None:
        return None
    total, none, spare = found
    missed, trial = none - spare, [x for x in _rows(r, POLICIES) if _on_trial(x)]
    bare = r.count("Asked, but MFA not set up") or 0
    legacy = r.count("Legacy sign-in allowed") and sum(map(_old_way, _rows(r, COVERED)))
    said = f"{total - none:,} of your {total:,} accounts are always asked for a second step when they sign in"
    said += f", but {bare:,} of them {_either(bare, 'has', 'have')} not set one up." if bare else "."
    aside = f" {number(spare)} more {_either(spare, 'is', 'are')} kept for emergencies, and left out on purpose."
    if missed:
        story = Story(
            f"Sign-in rules miss {_either(missed, 'one account', f'{missed} accounts')}",
            f"{number(missed)} of your {total:,} accounts can sign in with a password and nothing else.",
            lambda ink: drawn.crowd(ink, total, missed),
            "Who your sign-in rules miss",
        )
        lead = said + (aside if spare else "")
    elif bare:
        story = Story(
            "Asked for, not set up",
            said,
            lambda ink: drawn.crowd(ink, total, bare),
            "Who hasn't set up the second step",
        )
        lead = aside.strip() if spare else ""
    elif legacy:
        story = Story(
            "A way round your sign-in rules",
            f"Your rules ask {total - none:,} of your {total:,} accounts for a second step. Old email programs can "
            f"still get round them for {legacy:,}.",
            lambda ink: drawn.crowd(ink, total, legacy),
            "How a password alone still gets in",
        )
        lead = aside.strip() if spare else ""
    else:
        story = Story(
            f"Two-step sign-in covers {plural(total - none, 'account')}",
            said + (aside if spare else ""),
            lambda ink: drawn.crowd(ink, total, 0),
            "Who your sign-in rules cover",
        )
        lead = ""
    text = [
        "Microsoft lets us write rules about signing in: who is asked for a second step, from where, and on which "
        "computers. Nobody notices a good set of rules, except somebody with a stolen password."
    ]
    asks = []
    if missed:
        asks.append(
            Ask(
                f"Bring {_either(missed, 'the last account', f'the last {missed} accounts')} under the rules",
                "Until then a stolen password is enough to open "
                f"{_either(missed, 'it', 'them')}. We'd set the second step up first, so nobody is locked out.",
                "Tell us if a scanner or an old system signs in with one of them.",
            )
        )
    if bare:
        until = _either(bare, "this person sets", "these people set")
        text.append(
            f"A rule only helps once somebody has a second step to use. Until {until} one up, whoever has the "
            "password can get in, or set it up in their place."
        )
        asks.append(
            Ask(
                f"Help the last {_either(bare, 'person', f'{bare} people')} set it up",
                "It takes about five minutes each. The report called MFA coverage has their names.",
                "Tell people it's coming, and that it's really from us.",
            )
        )
    if legacy:
        text.append(
            f"There's a way round the rules, too. {number(legacy)} {_either(legacy, 'account', 'accounts')} can still "
            "be used by old email programs, which never ask for a second step."
        )
        asks.append(
            Ask(
                "Close the way round for old programs",
                "We'd watch for a week or two first, so we know what still signs in the old way before we close it.",
                "Tell us about printers, scanners or systems that send email by themselves.",
            )
        )
    if trial:
        k = len(trial)
        asks.append(
            Ask(
                f"Decide about the {_either(k, 'rule', f'{k} rules')} on trial",
                f"{_either(k, 'It records', 'They record')} what would have happened, and "
                f"{_either(k, 'stops', 'stop')} nobody. The report called Conditional Access in practice says who "
                "would notice.",
                "Agree a day to switch on the ones that are ready.",
            )
        )
    if not asks:
        text.append("There's nothing for you to do. We'll tell you if an account slips outside the rules.")
    figures = [(f"{total - none:,} of {total:,}", "accounts always asked", "")]
    if bare:
        figures.append((f"{bare:,}", "asked, but not set up", ""))
    if r.count("Policies on") is not None:
        broken = sum(ON_PAPER in str(x.get("State")) for x in _rows(r, POLICIES))
        cant = f"{number(broken)} more can't work without another licence" if broken else ""
        figures.append(
            (r.said("Policies on"), "rules switched on and working" if broken else "rules switched on", cant)
        )
    rows = [
        (_who(x["Account"]), "Kept for emergencies" if _emergency(x) else "Can use a password alone")
        for x in sorted((x for x in _rows(r, COVERED) if _uncovered(x)), key=_emergency)
    ]
    table = Table("Who the rules leave out", ("Account", ""), rows) if rows else None
    return Owner(story, lead, text, figures, [], asks[:3], table)


SESSIONS = "Session controls"


def _sessions_owner(r: Read) -> Owner | None:
    n, rows = r.count("Policies that control sessions"), _rows(r, SESSIONS)
    if n is None:
        return None
    live = [x for x in rows if str(x["State"]) == "On"]
    text = [
        "Once you've signed in, Microsoft remembers you, often for months. That's handy on your own laptop. On a "
        "shared computer, or one that's been stolen, it means whoever sits down next is you."
    ]
    if not live:
        ask = Ask(
            "Start with administrators",
            "They can change everything, so they should sign in again every working day. It takes seconds. Everybody "
            "else can go longer.",
            "Tell us about any computer that several people share.",
        )
        trial = f"{counted(n, 'rule')} about it {_either(n, 'is', 'are')} written, but not switched on."
        return Owner(
            Story(
                "No time limit on sign-ins",
                trial if n else "No rule says when people have to sign in again.",
                lambda ink: drawn.clocks(ink, 0),
                "No rule asks people again",
            ),
            "",
            [
                *text,
                "A limit asks for the password and the second step again after a set time, so a forgotten sign-in "
                "stops working by itself.",
            ],
            [("0", "limits switched on", "")],
            asks=[ask],
        )
    k = len(live)
    often = [
        (
            str(x["Policy"]).replace(" — ", ": "),
            "Not set" if blank(x["Sign-in frequency"]) else str(x["Sign-in frequency"]),
        )
        for x in live
    ]
    return Owner(
        Story(
            "Sign-ins have a time limit",
            f"{counted(k, 'rule')} {_either(k, 'limits', 'limit')} how long somebody stays signed in before they have "
            "to prove who they are again.",
            lambda ink: drawn.clocks(ink, min(k, 6)),
            "How long people stay signed in",
        ),
        "",
        [
            *text,
            "Yours runs out by itself. If people tell you they're asked too often, let us know: a rule that annoys "
            "everybody teaches them to click yes without reading.",
        ],
        [(str(k), _either(k, "rule switched on", "rules switched on"), "")],
        [],
        [],
        Table("The rules", ("Rule", "Sign in again"), often),
    )


CHANGES = "Policy changes"


def _history_owner(r: Read) -> Owner | None:
    n, gaps, rows = r.count(CHANGES), r.count("Not compared"), _rows(r, CHANGES)
    if n is None:
        return None
    text = [
        "Your sign-in rules decide who gets in. If somebody loosens one, by mistake or on purpose, nothing looks "
        "different until it matters. So we compare the rules every day, and keep a list of what changed."
    ]
    if gaps:
        text.append(
            f"On {plural(gaps, 'day')} there was nothing to compare with, so a change made then wouldn't be here."
        )
    if not n:
        story = Story(
            "No rule changes seen",
            "We saw no changes to your sign-in rules in the last 90 days.",
            lambda ink: drawn.calendar(ink, 90, 0),
            "We compare your sign-in rules",
        )
        text.append("There's nothing for you to do.")
        return Owner(story, "", text, [("0", "changes seen", "")])
    rules = len({str(x["Policy"]) for x in rows})
    story = Story(
        f"{number(n)} sign-in rule {_either(n, 'change', 'changes')}",
        f"{counted(n, 'change')} {_either(n, 'was', 'were')} made to {plural(rules, 'sign-in rule')} in the "
        f"last 90 days.",
        lambda ink: drawn.calendar(ink, 90, n),
        "What changed in your sign-in rules",
    )
    text.append("Most changes are work somebody asked for. One that nobody remembers asking for is worth a question.")
    table = Table(
        "What changed",
        ("When", "Rule", "Change"),
        [(display(x["Seen (UTC)"]), str(x["Policy"]).replace(" — ", ": "), str(x["Change"])) for x in rows],
    )
    figures = [(str(n), _either(n, "change", "changes"), ""), (str(rules), _either(rules, "rule", "rules"), "")]
    ask = Ask("Tell us if one is a surprise", "We can look up who made it and put it back.")
    return Owner(story, "", text, figures, [], [ask], table)


TRIAL, STOPPED = "Report-only policies", "Who would be stopped"
MORE, OTHERS, TURNED_AWAY = "Who would be asked for more", "What the other policies did", "Who was stopped"
READY = ("Would only ask for more", "Nobody would notice")


def _ready(row: dict) -> bool:
    return str(row.get("If switched on")) in READY


def _reached_nobody(row: dict) -> bool:
    return str(row.get("What it did")).startswith(("Applied to nobody", "Can't apply"))


def _practice_answer(r: Read) -> Answer | None:
    trial = _rows(r, TRIAL)
    if trial:
        stop = sum(str(x["If switched on"]) == "Would stop people" for x in trial)
        ready = sum(map(_ready, trial))
        bits = _bits(
            ("Would stop people", stop, "red"),
            ("Ready to switch on", ready, "teal"),
            ("Can't tell yet", len(trial) - stop - ready, "slate"),
        )
        said = ("Policies that would stop people",)
        big = f"{ready} of {plural(len(trial), 'policy', 'policies')} ready to switch on"
        return Answer(big, "In report-only, counted over the last 30 days.", bits, said)
    done = _rows(r, OTHERS)
    if not done:
        return None
    did = [str(x["What it did"]) for x in done]
    stopped, more = did.count("Stopped sign-ins"), did.count("Asked for more")
    nobody = did.count("Applied to nobody")
    bits = _bits(
        ("Stopped somebody", stopped, "amber"),
        ("Asked for more", more, "blue"),
        ("Applied to nobody", nobody, "slate"),
        ("Met by everybody", len(did) - stopped - more - nobody, "teal"),
    )
    big = f"{stopped or 'None'} of {plural(len(did), 'policy', 'policies')} stopped somebody"
    return Answer(
        big, "In the last 30 days. Nothing is waiting in report-only.", bits, ("Policies that stopped people",)
    )


def _practice_owner(r: Read) -> Owner | None:
    trial, done = _rows(r, TRIAL), _rows(r, OTHERS)
    stop, people = r.count("Policies that would stop people"), r.count("People they'd stop")
    turned, hit = r.count("Policies that stopped people"), {str(x["Account"]) for x in _rows(r, TURNED_AWAY)}
    if turned is None or not (trial or done) or (trial and (stop is None or people is None)):
        return None
    what = (
        "Before a new sign-in rule is switched on, it can run on trial. It writes down who it would have stopped, and "
        "lets everybody in as usual. This looks at the last 30 days of those notes."
    )
    n, asks = len(trial), []
    if stop:
        names = [
            (_who(x["Account"]), ", ".join(str(x["Devices"]).split(", ")[:2]), display(x["Last (UTC)"]))
            for x in _rows(r, STOPPED)
        ]
        story = Story(
            "New sign-in rules aren't ready",
            f"{number(stop)} of your {_either(n, 'one rule', f'{n} rules')} on trial would have stopped "
            f"{plural(people, 'person', 'people')} who got in last month.",
            lambda ink: drawn.barriers(ink, n, stop),
            "Who the new rules would stop",
        )
        ask = Ask(
            f"Get {_either(people, 'one person', f'{people} people')} ready first",
            "Most need their computer set up properly, and then the rule won't notice them. After that it can go on, "
            "and it stops strangers instead.",
            "Tell us if any of them use a computer of their own for work.",
        )
        table = Table("Who would have been stopped", ("Account", "Computer", "Last time"), names)
        figures = [
            (str(n), "rules on trial", ""),
            (str(people), _either(people, "person stopped", "people stopped"), ""),
        ]
        return Owner(
            story,
            "",
            [what, "If we switched them on today, those people would ring you first."],
            figures,
            [],
            [ask],
            table,
        )
    ready = [x for x in trial if _ready(x)]
    if ready:
        k = len(ready)
        story = Story(
            _either(k, "A sign-in rule is ready", f"{number(k)} sign-in rules are ready"),
            f"{counted(k, 'rule')} on trial would have stopped nobody last month.",
            lambda ink: drawn.barriers(ink, n, k),
            "The trial stopped nobody",
        )
        asks.append(
            Ask(
                f"Switch {_either(k, 'it', 'them')} on",
                "While a rule is on trial it protects nobody. Some people may be asked for a second step they weren't "
                "asked for before.",
                "Agree a day, and let people know the day before.",
            )
        )
        return Owner(story, "", [what], [(str(k), _either(k, "rule ready", "rules ready"), "")], [], asks)
    if trial:
        return None
    if turned:
        story = Story(
            f"Sign-in rules stopped {_either(len(hit), 'one person', f'{len(hit)} people')}",
            f"Your sign-in rules stopped {plural(len(hit), 'person', 'people')} last month.",
            lambda ink: drawn.crowd(ink, len(hit), len(hit)),
            "Who your sign-in rules stopped",
        )
        rows = [(_who(x["Account"]), display(x["Last (UTC)"]), _place(x["Countries"])) for x in _rows(r, TURNED_AWAY)]
        asks.append(
            Ask(
                f"Check with {_either(len(hit), 'them', 'each of them')}",
                "If it was them, they couldn't work and we'll fix it. If it wasn't, somebody else has their password.",
                "Ask whether they were turned away, and tell us what they say.",
            )
        )
        return Owner(
            story,
            "",
            [
                "Your sign-in rules turn away sign-ins that don't look right: the wrong country, or a computer we "
                "don't know. It's either a stranger, or one of your people having a bad morning."
            ],
            [(str(len(hit)), _either(len(hit), "person stopped", "people stopped"), "")],
            [],
            asks,
            Table("Who was stopped", ("Account", "When", "Where from"), rows),
        )
    story = Story(
        "Sign-in rules stopped nobody",
        "Every sign-in rule is switched on, and none of them got in anybody's way last month.",
        lambda ink: drawn.barriers(ink, len(done), 0),
        "Your rules got in nobody's way",
    )
    return Owner(
        story,
        "",
        ["That's what good rules look like. There's nothing for you to do."],
        [(str(len(done)), "rules looked at", "")],
    )


# -- Trusted organisations and locations -----------------------------------------------------------------------------

DEFAULTS, ORGS, PLACES = "Default for other organisations", "Organisations with their own settings", "Named locations"


def _unused(row: dict) -> bool:
    return str(row.get("Used by")) == "Not used"


def _trust_answer(r: Read) -> Answer | None:
    trusts = r.said("Outside MFA trusted")
    places = _rows(r, PLACES)
    if trusts not in ("Yes", "No"):
        return None
    wide, idle = sum(map(_flagged, places)), sum(1 for x in places if _unused(x) and _fine(x))
    bits = _bits(
        ("Locations too wide", wide, "amber"),
        ("Locations not used", idle, "slate"),
        ("Locations in use", len(places) - wide - idle, "teal"),
    )
    if trusts == "Yes":
        say = "A guest who passed MFA at home, wherever that is, isn't asked for it here."
        return Answer("Every organisation's MFA is accepted", say, bits, ("Outside MFA trusted",))
    say = "Guests are asked for MFA here, unless their organisation has settings of its own."
    return Answer("Other organisations' MFA isn't accepted", say, bits, ("Outside MFA trusted",))


def _trust_owner(r: Read) -> Owner | None:
    trusts, partners = r.said("Outside MFA trusted"), r.count("Partner organisations")
    if trusts not in ("Yes", "No") or partners is None:
        return None
    wide = [x for x in _rows(r, PLACES) if _flagged(x) and str(x["Trusted"]) == "Yes"]
    text = [
        "You work with other companies: accountants, suppliers, us. When their people open something you've shared, "
        "somebody has to check it's really them. That can be you, or it can be their own company."
    ]
    asks = []
    if trusts == "Yes":
        story = Story(
            "Any company's checks are trusted",
            "When a guest signs in, their own company says who they are, and you take its word.",
            lambda ink: drawn.bridges(ink, 4),
            "How guests prove who they are",
        )
        text.append(
            "That saves guests from proving it twice, and it's sensible for companies you know. For everybody else it "
            "means your front door is only as good as theirs."
        )
        asks.append(
            Ask(
                "Accept it only from companies you know",
                "Everybody else's people would set up a second step with you, once. It takes them a couple of minutes.",
                "Send us a list of the companies you work with most.",
            )
        )
    else:
        story = Story(
            "Guests are checked by you",
            "When somebody from another company signs in, you check who they are yourselves.",
            lambda ink: drawn.bridges(ink, min(partners, 4)),
            "How guests prove who they are",
        )
    if wide:
        k = len(wide)
        asks.append(
            Ask(
                f"Remove {_either(k, 'a trusted place', f'{k} trusted places')} that "
                f"{_either(k, 'covers', 'cover')} too much",
                f"{', '.join(str(x['Location']) for x in wide[:3])} {_either(k, 'was', 'were')} set up as a safe "
                f"place to sign in from, but {_either(k, 'it takes', 'they take')} in millions of strangers' "
                "connections too."
                if any("/8" in str(x["Ranges or countries"]) for x in wide)
                else f"{', '.join(str(x['Location']) for x in wide[:3])} {_either(k, 'was', 'were')} set up as a safe "
                f"place to sign in from, but {_either(k, 'covers', 'cover')} far more than an office.",
                "Tell us if anybody still uses it.",
            )
        )
    if not asks:
        text.append("There's nothing for you to do.")
    return Owner(story, "", text, [(str(partners), "companies with rules of their own", "")], [], asks)


# -- Sign-in activity ------------------------------------------------------------------------------------------------

DOUBTED, GUESSED = "Risky sign-ins", "Accounts with repeated failures"
ABROAD, BARE = "Successful sign-ins from unusual countries", "Successful sign-ins without MFA"
EVERYONE = "Every account"


def _new_place(row: dict) -> bool:
    return not str(row.get("Seen before")).startswith("Yes")


def _signins_answer(r: Read) -> Answer | None:
    rows, total = _rows(r, EVERYONE), r.count("Sign-ins")
    if not rows or not total:
        return None
    n = {c: sum(x[c] or 0 for x in rows) for c in ("With MFA", "Without MFA", "Failed", "Prompts", "Succeeded")}
    if n["Without MFA"] != r.count("Sign-ins without MFA") or n["With MFA"] + n["Without MFA"] > n["Succeeded"]:
        return None
    bits = _bits(
        ("Got in with MFA", n["With MFA"], "teal"),
        ("Got in with a password only", n["Without MFA"], "amber"),
        ("Got in, not known how", n["Succeeded"] - n["With MFA"] - n["Without MFA"], "slate"),
        ("Asked for something more", n["Prompts"], "blue"),
        ("Failed", n["Failed"], "red"),
    )
    if n["Succeeded"] + n["Prompts"] + n["Failed"] != total:
        return None
    big = f"{n['Without MFA']:,} of {n['Succeeded']:,} got in with only a password"
    return Answer(big, "Sign-ins by people in the last 7 days.", bits, ("Sign-ins", "Sign-ins without MFA"))


def _signins_owner(r: Read) -> Owner | None:
    total, guessed = r.count("Sign-ins"), _rows(r, GUESSED)
    if not total or r.count("Unusual countries") is None or r.section(ABROAD) is None:
        return None
    new, doubted = [x for x in _rows(r, ABROAD) if _new_place(x)], _rows(r, DOUBTED)
    people, places = {str(x["Account"]) for x in new}, {str(x["Country"]) for x in new}
    text = [
        f"We read the list of everybody who signed in last week, {total:,} times in all, and look for what doesn't "
        "fit: a new country, a run of wrong passwords, a sign-in Microsoft wasn't sure about."
    ]
    n, asks, table = len(people), [], None
    if new:
        story = Story(
            f"Sign-ins from {_either(len(places), 'a new country', f'{len(places)} new countries')}",
            f"{counted(n, 'person')} signed in last week from {plural(len(places), 'country', 'countries')} they "
            "hadn't signed in from before.",
            lambda ink: drawn.globe(ink, len(places)),
            "Who signed in from somewhere new",
        )
        text.append(
            "It's usually a holiday or a work trip. When it isn't, somebody else has the password, so it's worth one "
            "short question."
        )
        asks.append(
            Ask(
                f"Ask {_either(n, 'this person', 'these people')} if they were away",
                "If somebody wasn't, tell us the same day. We'll change the password and sign everybody out of the "
                "account.",
                "Look down the list. You'll know most of the answers already.",
            )
        )
        table = Table(
            "Who signed in from where",
            ("Account", "Country", "When"),
            [(_who(x["Account"]), _place(x["Country"]), display(x["Last success (UTC)"])) for x in new],
        )
    elif doubted:
        k = len(doubted)
        story = Story(
            f"{number(k)} doubtful {_either(k, 'sign-in', 'sign-ins')} last week",
            f"Microsoft wasn't sure that {plural(k, 'sign-in')} last week {_either(k, 'was', 'were')} really your "
            f"{_either(k, 'person', 'people')}.",
            lambda ink: drawn.lamps(ink, k, k),
            "Which sign-ins Microsoft doubts",
        )
    elif guessed:
        k = len(guessed)
        story = Story(
            "Somebody is guessing passwords",
            f"{counted(k, 'account')} had five or more wrong tries last week.",
            lambda ink: drawn.rack(ink, k, k),
            "Which accounts were guessed at",
        )
    else:
        story = Story(
            "No unusual sign-ins found",
            f"{total:,} sign-ins last week, and nothing about them that didn't fit.",
            lambda ink: drawn.globe(ink, 0),
            "Nothing stood out last week",
        )
    if doubted:
        k = len(doubted)
        text.append(
            f"Microsoft also marked {plural(k, 'sign-in')} as doubtful. We check those with the person, whatever the "
            "list says."
            if new
            else "We check each one with the person before we do anything else."
        )
    if guessed:
        got_in = sum(1 for x in guessed if x["Succeeded"])
        k = len(guessed)
        text.append(
            f"{counted(k, 'account')} had a run of wrong passwords, which is what guessing looks like. "
            + (
                f"Nobody got into {_either(k, 'it', 'them')}."
                if not got_in
                else f"{number(got_in)} of them also signed in, so we're checking that it was the right person."
            )
        )
    bare = r.count("Sign-ins without MFA")
    figures = [(f"{total:,}", "sign-ins last week", "")]
    if bare:
        figures.append((f"{bare:,}", "with only a password", ""))
        asks.append(
            Ask(
                "Ask for the second step more often",
                f"{number(bare)} sign-ins last week got in on a password alone. That happens when somebody hasn't set "
                "up the second step yet, or when no rule covers the app they used. The report on MFA coverage says "
                "who, and what it takes to close the gap.",
            )
        )
    if not asks:
        text.append("There's nothing for you to do.")
    return Owner(story, "", text, figures, [], asks, table)


# -- Risky users and risk detections ---------------------------------------------------------------------------------

AT_RISK, SETTLED = "At risk now", "Recently resolved"
SEEN, DETECTED = "What was detected", "Every detection"


def _gone(row: dict) -> bool:
    return str(row.get("Account deleted")) == "Yes"


def _here(row: dict) -> bool:
    return not _gone(row)


def _risk_answer(r: Read) -> Answer | None:
    n = r.count("At risk")
    rows = [x for x in _rows(r, AT_RISK) if _here(x)]
    if n is None or n != len(rows):
        return None
    if not n:
        return Answer("Nobody is at risk", "Microsoft has no open doubts about any account.", [], ("At risk",))
    levels = [str(x["Risk level"]) for x in rows]
    bits = _bits(
        ("High risk", levels.count("High"), "critical"),
        ("Medium risk", levels.count("Medium"), "amber"),
        ("Low risk or not said", n - levels.count("High") - levels.count("Medium"), "blue"),
    )
    say = "Microsoft thinks somebody else may be using them."
    return Answer(f"{plural(n, 'account')} at risk", say, bits, ("At risk", "High risk"))


def _risk_owner(r: Read) -> Owner | None:
    n, rows = r.count("At risk"), [x for x in _rows(r, AT_RISK) if _here(x)]
    if n is None or n != len(rows):
        return None
    what = (
        "Microsoft watches every sign-in for signs that it isn't the right person: a password found in a leaked list, "
        "a country they've never been to, two places at once."
    )
    fixed = r.count("Risky users recently resolved")
    figures = [(str(n), _either(n, "account at risk", "accounts at risk"), "")]
    if fixed:
        figures.append((str(fixed), "dealt with in 90 days", ""))
    if not n:
        story = Story(
            "No accounts at risk",
            "Microsoft has no open doubts about who is using your accounts.",
            lambda ink: drawn.lamps(ink, 6, 0),
            "Microsoft has no open doubts",
        )
        return Owner(story, "", [what, "There's nothing for you to do. We'll ring you if that changes."], figures)
    sure = [x for x in rows if "compromised" in str(x["Risk state"])]
    text = [what]
    if sure:
        k = len(sure)
        text.append(
            f"For {_either(k, 'one', str(k))} of these it's more than a doubt: an administrator has confirmed that "
            f"somebody else got in. {_either(k, 'That account comes', 'Those accounts come')} first."
        )
    text.append(
        "For each one we change the password, sign it out everywhere, and look for what a thief leaves behind, such as "
        "a rule that forwards email."
    )
    ask = Ask(
        f"Help us reach {_either(n, 'this person', 'these people')} today",
        "We need to ask one thing: was it you? If it was, we clear the warning. If it wasn't, we finish cleaning up.",
        "Ring them. Don't email, because somebody else may be reading it.",
    )
    states = [
        (_who(x["Account"]), str(x["Risk level"]), "Somebody got in" if x in sure else "Not checked yet") for x in rows
    ]
    return Owner(
        Story(
            f"{number(n)} {_either(n, 'account', 'accounts')} at risk",
            f"Microsoft thinks somebody else may be using {_either(n, 'one', str(n))} of your accounts.",
            lambda ink: drawn.lamps(ink, n, n),
            "Somebody else may have access",
        ),
        "",
        text,
        figures,
        [],
        [ask],
        Table("Which accounts", ("Account", "Risk", "Where it stands"), states),
    )


def _detections_answer(r: Read) -> Answer | None:
    left, total = r.count("Detections still open"), r.count("Detections")
    if left is None or total is None or left > total:
        return None
    bits = _bits(("Still open", left, "red"), ("Dealt with", total - left, "teal"))
    big = f"{left} of {plural(total, 'warning')} still open" if total else "No warnings"
    say = "Open means the password hasn't been reset, and no admin has dismissed it."
    return Answer(big, say if total else "", bits, ("Detections still open", "Detections"))


def _detections_owner(r: Read) -> Owner | None:
    left, total = r.count("Detections still open"), r.count("Detections")
    if left is None or total is None or left > total:
        return None
    what = (
        "Each time something about a sign-in looks wrong, Microsoft writes down what it saw. The report on risky users "
        "says which accounts to deal with. This one says why."
    )
    if not total:
        return Owner(
            Story(
                "No suspicious sign-ins seen",
                "Microsoft saw nothing suspicious about anybody's sign-in.",
                lambda ink: drawn.lamps(ink, 6, 0),
                "Microsoft saw nothing wrong",
            ),
            "",
            [what, "There's nothing for you to do."],
        )
    table = Table(
        "What was seen",
        ("What", "How often", "Still open"),
        [
            (str(x["What was seen"]), plural(x["Detections"], "time"), str(x["Still open"] or "No"))
            for x in _rows(r, SEEN)
        ],
    )
    figures = [(str(total), _either(total, "warning", "warnings"), ""), (str(left), "still open", "")]
    if not left:
        story = Story(
            "Every sign-in warning dealt with",
            f"Microsoft warned about {plural(total, 'sign-in')}, and {_either(total, 'it has', 'all have')} "
            f"been dealt with.",
            lambda ink: drawn.lamps(ink, total, 0),
            "What Microsoft warned about",
        )
        return Owner(story, "", [what, "There's nothing for you to do."], figures, [], [], table)
    story = Story(
        f"{number(left)} {_either(left, 'sign-in warning', 'sign-in warnings')} still open",
        f"Microsoft saw something wrong {plural(total, 'time')}, and {number(left).lower()} "
        f"{_either(left, 'has', 'have')} not been dealt with.",
        lambda ink: drawn.lamps(ink, total, left),
        "What Microsoft warned about",
    )
    text = [what, "We deal with the open ones by changing the password, or by asking the person whether it was them."]
    return Owner(story, "", text, figures, [], [], table)


# -- Legacy sign-ins -------------------------------------------------------------------------------------------------

OLD, MAILBOXES = "Legacy sign-ins in the last 30 days", "What each mailbox allows"
OLD_WAY = "Used SMTP AUTH recently"


def _smtp_on(row: dict) -> bool:
    return str(row.get("SMTP AUTH")).startswith("On")


def _smtp_idle(row: dict) -> bool:
    return _smtp_on(row) and str(row.get(OLD_WAY)) == "No"


def _smtp_busy(row: dict) -> bool:
    return _smtp_on(row) and str(row.get(OLD_WAY)) != "No"


def _legacy_answer(r: Read) -> Answer | None:
    boxes, said = _rows(r, MAILBOXES), r.said("SMTP AUTH allowed")
    if not boxes or not said.startswith(f"{sum(map(_smtp_on, boxes)):,} of "):
        return None
    idle, busy = sum(map(_smtp_idle, boxes)), sum(map(_smtp_busy, boxes))
    bits = _bits(
        ("On, and used or not known", busy, "red"),
        ("On, and not used lately", idle, "amber"),
        ("Off", len(boxes) - idle - busy, "teal"),
    )
    say = "SMTP AUTH takes a password and never asks for MFA. Scanners and old systems use it to send email."
    return Answer(f"{said} mailboxes allow SMTP AUTH", say, bits, ("SMTP AUTH allowed",))


def _legacy_owner(r: Read) -> Owner | None:
    used, said, boxes = r.count("Signed in with an old protocol"), r.said("SMTP AUTH allowed"), _rows(r, MAILBOXES)
    n = r.count("SMTP AUTH allowed")
    if used is None or n is None or " of " not in said or not boxes:
        return None
    total = len(boxes)
    text = [
        "Before phones and apps could ask for a second step, programs signed in to email with a password and nothing "
        "else. That old way still works for scanners, printers and older systems. It works for a thief too."
    ]
    figures = [(said, "mailboxes allow it", ""), (str(used), "used it last month", "")]
    if not n and not used:
        story = Story(
            "Password-only email is off",
            f"None of your {total:,} mailboxes can be used with a password alone to send email.",
            lambda ink: drawn.pigeonholes(ink, total, 0),
            "A password alone is not enough",
        )
        return Owner(story, "", [*text, "Yours are closed, and nobody got in that way last month."], figures)
    idle, asks = sum(map(_smtp_idle, boxes)), []
    if used:
        asks.append(
            Ask(
                f"Find out what is still using {_either(used, 'it', 'them')}",
                "It's often a scanner that emails documents, or a system that sends invoices. We'd move it to a newer "
                "way of sending, and nobody should notice.",
                "Tell us what sends email by itself in your office.",
            )
        )
    if idle:
        asks.append(
            Ask(
                f"Shut it on {_either(idle, 'the one mailbox', f'the {idle} mailboxes')} not using it",
                "Nothing has used it there lately, so nobody should notice. If something stops sending, we can switch "
                "it back on in minutes.",
                "Nothing, unless you know of something that sends email only now and then.",
            )
        )
    names = {str(x["Account"]): display(x["Last success"]) for x in _rows(r, OLD) if x["Succeeded"]}
    rows = [(_who(a), f"Used on {when}") for a, when in names.items()]
    rows += [
        (_who(x["Mailbox"]), "Open, not used lately") for x in boxes if _smtp_idle(x) and str(x["Mailbox"]) not in names
    ]
    if n:
        deck = f"{said} mailboxes can still send email with a password and no second step."
    else:
        deck = f"{counted(used, 'account')} signed in last month in an old way that never asks for a second step."
    return Owner(
        Story(
            f"{number(n)} {_either(n, 'mailbox allows', 'mailboxes allow')} password-only email"
            if n
            else f"{number(used)} {_either(used, 'account', 'accounts')} used password-only sign-in",
            deck,
            lambda ink: drawn.pigeonholes(ink, total, n or used),
            "Where a password alone works",
        ),
        "",
        text,
        figures,
        [],
        asks,
        Table("Where it's open, or was used", ("Mailbox", ""), rows) if rows else None,
    )


# -- Secure Score ----------------------------------------------------------------------------------------------------

LATELY, WHERE_POINTS, MONTHS = "Changes in the last 30 days", "Where the points are", "Month by month"


def _easy(row: dict) -> bool:
    return str(row.get("User impact")) == "Low" and str(row.get("Effort")) == "Low"


def _harder(row: dict) -> bool:
    return not _easy(row)


def _lost(row: dict) -> bool:
    return str(row.get("Change")).startswith(("-", "−"))


def _score_parts(r: Read) -> tuple[float, float] | None:
    """The points there are now and the most there could be, from "73.8 of 194 points"."""
    found = re.match(r"([\d,.]+) of ([\d,.]+) points", _foot(r, "Secure Score"))
    if not found:
        return None
    now, most = (float(x.replace(",", "")) for x in found.groups())
    return (now, most) if 0 <= now <= most and most else None


def _score_answer(r: Read) -> Answer | None:
    parts = _score_parts(r)
    if parts is None:
        return None
    now, most = parts
    rows = _rows(r, WHERE_POINTS)
    easy, rest = (sum(amount(x["Points available"]) or 0 for x in rows if t(x)) for t in (_easy, _harder))
    bits = [Bit("Points you have", f"{now:g}", now, "teal")]
    bits += [Bit("Easy to get", f"{easy:.1f}", easy, "amber")] if easy else []
    bits += [Bit("Harder to get", f"{rest:.1f}", rest, "slate")] if rest else []
    if abs(now + easy + rest - most) > 0.5:  # something's missing, so only what's sure is said
        bits = [bits[0], Bit("Still to get", f"{most - now:.1f}", most - now, "slate")]
    say = "Microsoft's own list of settings, and how much of it is in place. Nobody needs all of it."
    return Answer(f"{r.said('Secure Score')} in place", say, bits, ("Secure Score", "Points available"))


def _score_owner(r: Read) -> Owner | None:
    said, parts = r.said("Secure Score"), _score_parts(r)
    if parts is None or not re.fullmatch(r"[\d.]+%", said):
        return None
    share, change = float(said[:-1]) / 100, r.said("Change in 30 days")
    moved = re.match(r"([+−-]?)([\d.]+) percentage point", change)
    easy = [x for x in _rows(r, WHERE_POINTS) if _easy(x)]
    text = [
        "Microsoft keeps a list of settings that make a business harder to break into, and gives points for each one "
        "that's in place. It's a fair guide to what's left to do. It isn't an exam: some items won't suit you, and "
        "nobody gets full marks."
    ]
    headline, deck = f"Your security score is {said}", f"{said} of what Microsoft recommends is in place."
    if moved and float(moved[2]):
        up = moved[1] in ("+", "")
        headline = "Your security score is up" if up else "Your security score has dropped"
        deck = (
            f"{said} of what Microsoft recommends is in place, {'up' if up else 'down'} {moved[2]} points in a month."
        )
        if not up:
            text.append(
                "It can slip because something was switched off, or because Microsoft added to the list. We'll find "
                "out which."
            )
    elif moved:
        headline = "Your security score is unchanged"
        deck = f"{said} of what Microsoft recommends is in place, the same as a month ago."
    asks = []
    if easy:
        k = len(easy)
        asks.append(
            Ask(
                f"Let us do the {_either(k, 'easy one', f'{k} easy ones')} next",
                f"Microsoft says {_either(k, 'it takes', 'they take')} little work and people will hardly notice. We'd "
                "look at each first, and leave out any that would get in your way.",
                "Give us the go-ahead, and tell us which weeks to avoid.",
            )
        )
    rows = [(str(x["Month"]), str(x["Secure Score"])) for x in _rows(r, MONTHS)]
    if not asks:
        text.append("There's nothing for you to do.")
    figures = [(said, "in place now", "")]
    if moved:
        figures.append((change.replace(" percentage", ""), "in 30 days", ""))
    return Owner(
        Story(headline, deck, lambda ink: drawn.climb(ink, share), "What the score is made of"),
        "",
        text,
        figures,
        [],
        asks,
        Table("Month by month", ("Month", "In place"), rows) if len(rows) > 1 else None,
    )


# -- Security alerts -------------------------------------------------------------------------------------------------

INCIDENTS, ALERTS = "Open incidents", "Open alerts"
ABOUT_STAFF = ("Data loss prevention", "Data Loss Prevention", "Insider risk", "Insider Risk")


def _about_staff(row: dict) -> bool:
    return any(w in str(row.get("Source")) for w in ABOUT_STAFF)


def _waiting(row: dict) -> bool:
    return str(row.get("Picked up")) == "No" and not _about_staff(row)


def _being_done(row: dict) -> bool:
    return str(row.get("Picked up")) != "No" and not _about_staff(row)


def _alerts_answer(r: Read) -> Answer | None:
    n, waiting = r.count(ALERTS), r.count("Not picked up")
    if n is None or waiting is None or waiting > n:
        return None
    if not n:
        return Answer("No open alerts", "", [], (ALERTS, "Not picked up"))
    bits = _bits(("Nobody has it yet", waiting, "red"), ("Being looked at", n - waiting, "teal"))
    big = (
        f"{waiting} of {plural(n, 'open alert')} not picked up"
        if waiting
        else f"{plural(n, 'open alert')}, all in hand"
    )
    return Answer(big, "Still new in Defender, and assigned to nobody.", bits, (ALERTS, "Not picked up"))


def _alerts_owner(r: Read) -> Owner | None:
    n, waiting, rows = r.count(ALERTS), r.count("Not picked up"), _rows(r, ALERTS)
    if n is None or waiting is None or len(rows) != n:
        return None
    done, staff = r.count("Alerts recently resolved"), [x for x in rows if _about_staff(x)]
    what = (
        "Microsoft Defender watches your email, computers and accounts, and raises an alert when something looks like "
        "an attack. Many turn out to be harmless. Somebody has to look at each one to know."
    )
    figures = [(str(n), _either(n, "alert open", "alerts open"), "")]
    if done:
        figures.append((str(done), "dealt with in 30 days", ""))
    if not n:
        story = Story(
            "No security alerts open",
            "Microsoft Defender has nothing waiting to be looked at.",
            lambda ink: drawn.lamps(ink, 6, 0),
            "Nothing is waiting",
        )
        return Owner(story, "", [what, "There's nothing for you to do."], figures)
    high, text = r.count("High severity"), [what]
    if high:
        text.append(
            f"{number(high)} of the open ones {_either(high, 'is', 'are')} rated high, so "
            f"{_either(high, 'it comes', 'they come')} first."
        )
    asks = []
    if staff:
        k = len(staff)
        asks.append(
            Ask(
                f"Choose who sees {_either(k, 'the alert', f'the {k} alerts')} about your people",
                f"{_either(k, 'It is', 'They are')} about how your own staff handle files, so "
                f"{_either(k, 'it', 'they')} may be a matter for you or whoever does your HR. We don't look further "
                "until you say so.",
                "Give us one name.",
            )
        )
    if waiting:
        story = Story(
            f"{number(waiting)} security {_either(waiting, 'alert', 'alerts')} still waiting",
            f"Microsoft raised {plural(n, 'alert')} that {_either(n, 'is', 'are')} still open, and nobody has started "
            f"on {number(waiting).lower() if waiting < n else _either(n, 'it', 'them')}.",
            lambda ink: drawn.lamps(ink, n, waiting),
            "What is waiting, and why",
        )
        text.append("The next step is ours: give each one a name, find out what it was, and close it.")
    else:
        story = Story(
            "Every security alert in hand",
            f"{counted(n, 'alert')} {_either(n, 'is', 'are')} open, and somebody is working on "
            f"{_either(n, 'it', 'each one')}.",
            lambda ink: drawn.lamps(ink, n, 0),
            "Somebody is on each alert",
        )
    table = Table(
        "What is open",
        ("Alert", "How serious", "Started on"),
        [
            (
                "About one of your people" if _about_staff(x) else str(x["Alert"]),
                str(x["Severity"]),
                str(x["Picked up"]),
            )
            for x in rows
        ],
    )
    return Owner(story, "", text, figures, [], asks, table)


# -- Tenant settings -------------------------------------------------------------------------------------------------

SETTINGS, REQUESTS = "Settings", "Admin consent requests"


def _unread(row: dict) -> bool:
    return str(row.get("Value")).startswith("Not reported")


def _settings_counts(r: Read) -> tuple[int, int, int] | None:
    rows = _rows(r, SETTINGS)
    wrong, unread = sum(map(_flagged, rows)), sum(1 for x in rows if _unread(x) and _fine(x))
    if not rows or r.count("Not as recommended") != wrong:
        return None
    return len(rows), wrong, unread


def _settings_answer(r: Read) -> Answer | None:
    if (found := _settings_counts(r)) is None:
        return None
    total, wrong, unread = found
    bits = _bits(
        ("To change", wrong, "amber"),
        ("As recommended", total - wrong - unread, "teal"),
        ("Not reported by Microsoft", unread, "slate"),
    )
    big = f"{wrong} of {plural(total, 'setting')} to change" if wrong else "No settings to change"
    if not wrong and unread:
        big = f"No settings to change, {unread} not known"
    return Answer(big, "What people and guests can do without asking an admin.", bits, ("Not as recommended",))


def _settings_owner(r: Read) -> Owner | None:
    if (found := _settings_counts(r)) is None:
        return None
    total, wrong, unread = found
    if unread == total:
        return None
    requests = any(str(x["Value"]) == "Off" for x in _rows(r, REQUESTS))
    text = [
        "Out of the box, Microsoft lets everybody do quite a lot: register apps, sign up for trials, invite guests. "
        "Most people never will. It's tidier, and safer, if somebody is asked first."
    ]
    if unread:
        text.append(
            f"Microsoft didn't tell us about {unread} of the {total} settings, so we'll look at "
            f"{_either(unread, 'that one', 'those')} by hand."
        )
    asks = []
    if wrong:
        asks.append(
            Ask(
                f"Let us change {_either(wrong, 'one setting', f'{wrong} settings')}",
                "Everyday work stays the same. Somebody who does need it can ask us, and we'll switch it on for them.",
                "Tell us if anybody builds apps or tries out new services for you.",
            )
        )
    if requests:
        asks.append(
            Ask(
                "Give people a way to ask for an app",
                "When somebody wants to connect a new app to your data and can't, they hit a dead end. With this on, "
                "they press a button, we look at the app, and answer.",
                "Tell us whether you'd like to be asked too.",
            )
        )
    if wrong:
        story = Story(
            f"{number(wrong)} {_either(wrong, 'setting', 'settings')} too open",
            f"Of {total} settings about what people can do without asking, {_either(wrong, 'one', str(wrong))} "
            f"{_either(wrong, 'is', 'are')} looser than we'd advise.",
            lambda ink: drawn.switches(ink, total, wrong),
            "What people can do without asking",
        )
    else:
        story = Story(
            "Nothing found too open" if unread else "The settings are right",
            f"{number(total - unread)} of {total} settings about what people can do without asking "
            f"{_either(total - unread, 'is', 'are')} as we'd advise."
            if unread
            else f"All {total} settings about what people can do without asking are as we'd advise.",
            lambda ink: drawn.switches(ink, total, 0),
            "What people can do without asking",
        )
        if not asks:
            text.append("There's nothing for you to do.")
    figures = [(str(wrong), "to change", ""), (str(total - wrong - unread), "as we'd advise", "")]
    if unread:
        figures.append((str(unread), "to look at by hand", ""))
    return Owner(story, "", text, figures, [], asks)


PAPERS: dict[str, Paper] = {
    "admins": Paper(
        letter="It shows who can change how your Microsoft 365 works, and how well those accounts are protected.",
        answer=_admins_answer,
        owner=_admins_owner,
        blocks=(
            Block(
                HOLDERS,
                "Put a second step on every administrator",
                "Have them set up a passkey or the Authenticator app at aka.ms/security-info, then put their role in a "
                "[Conditional Access](policies) policy that requires MFA. Do it in that order, or whoever knows "
                "the password could set up theirs.",
                short="No MFA",
                colour="critical",
                noun="account",
                only=ADMINS.only("mfa"),
                name="Account",
                under=("{Roles}", "{What to check}", "last signed in {Last sign-in}"),
            ),
            Block(
                EMERGENCY,
                "Get the emergency account ready to use",
                "Microsoft's advice is [two of them](https://learn.microsoft.com/entra/identity/role-based-access-"
                "control/security-emergency-access), cloud-only, on the .onmicrosoft.com domain, each with a passkey "
                "or security key kept in a safe. Leave them out of any policy that could block them, and sign in with "
                "each every 90 days to prove it works.",
                short="Emergency account",
                noun="account",
                only=lambda row: str(row.get("What to check")) != "Nothing",
                name="Account",
                under=("{What to check}", "signs in with: {Sign-in methods}", "last signed in {Last sign-in}"),
            ),
            Block(
                HOLDERS,
                "Ask whether outsiders still need the role",
                f"If the work is done, [remove the role]({REMOVE_ROLE}) under Roles & admins, then the account. If it "
                "isn't, give them the smallest role that does the job, for as long as it lasts.",
                short="Outsiders",
                colour="red",
                noun="account",
                only=ADMINS.only("outside"),
                name="Account",
                under=("{Roles}", "{What to check}"),
                when="Last sign-in",
            ),
            Block(
                GROUPS,
                "Check who Exchange counts as an admin",
                "These people were added in the [Exchange admin centre](exchange), under Roles > Admin roles, so they "
                "aren't on Entra ID's list. Give each one MFA, or take them out of the group.",
                short="Exchange admins",
                noun="member",
                only=EXCHANGE.only("left", "mfa", "outside", "other"),
                name="Member",
                under=("{Group}", "{What it allows}", "{What to check}"),
            ),
            Block(
                HOLDERS,
                "Take the role off accounts nobody uses",
                f"[Remove it]({REMOVE_ROLE}) under Roles & admins > the role > Assignments. If the role came through a "
                "group, take them out of the group instead.",
                short="Not used",
                colour="amber",
                noun="account",
                only=ADMINS.only("left", "idle"),
                name="Account",
                under=("{Roles}", "{What to check}"),
                when="Last sign-in",
            ),
            Block(
                HOLDERS,
                "Give synced admins a cloud-only account",
                "Whoever controls the on-premises server controls a synced account. Make a separate cloud-only account "
                "for the admin work, give it the role and MFA, test it, then take the role off the synced one.",
                short="Synced",
                colour="amber",
                noun="account",
                only=ADMINS.only("synced"),
                name="Account",
                under=("{Roles}", "{What to check}"),
                when="Last sign-in",
            ),
            Block(
                HOLDERS,
                "Check the apps and groups with a role",
                "An app holds its role with no second step, so ask who looks after it and whether it still needs it. "
                "For a group, open it and check everybody in it should be an admin.",
                short="Apps and groups",
                colour="blue",
                noun="holder",
                only=ADMINS.only("other"),
                name="Account",
                under=("{Kind}", "{Roles}"),
            ),
            Block(
                ACTIVATING,
                "Ask for more before a role switches on",
                "In [Entra](entra), under ID Governance > Privileged Identity Management > Microsoft Entra roles > "
                "Roles, open the role and choose Role settings > Edit. Require MFA for every role, and somebody's "
                "approval for Global Administrator. Choose two approvers.",
                short="Switching on a role",
                noun="role",
                only=_flagged,
                columns=("Role", "People eligible", "MFA", "Approval", "Lasts up to"),
            ),
            Block(
                HOLDERS,
                title="Everybody else with a role",
                how="An emergency account is here too, with its job above.",
                short="Other admins",
                colour="slate",
                noun="account",
                only=ADMINS.only(""),
                columns=("Account", "Roles", "How assigned", "MFA set up", "Last sign-in"),
                widths=(32, 30, 13, 10, 15),
            ),
            Block(
                ACTIVATING,
                title="Roles people can switch on",
                how="What each role asks for first.",
                short="Switching on a role",
                colour="slate",
                noun="role",
                only=lambda row: _fine(row) and bool(row.get("People eligible")),
                columns=("Role", "People eligible", "MFA", "Approval", "Lasts up to"),
            ),
            Block(
                GROUPS,
                title="Others in Exchange's admin groups",
                how="Added in Exchange itself, so they may not be on the other tables here.",
                short="Exchange groups",
                colour="slate",
                noun="member",
                only=EXCHANGE.only(""),
                name="Member",
                under=("{Group}", "{What it allows}"),
            ),
            Block(
                "Other roles",
                title="Smaller and read-only roles",
                short="Smaller roles",
                how="These allow less, or only let somebody look.",
                name="Account",
                under=("{Roles}",),
            ),
        ),
    ),
    "routes-to-admin": Paper(
        letter="It shows who could give themselves administrator rights they don't have today, and how.",
        answer=_routes_answer,
        owner=_routes_owner,
        blocks=(
            Block(
                ROUTES,
                "Close the routes through an app or a group",
                "Whoever owns a group chooses who is in it, and whoever owns an app can sign in as it. Take them off "
                "as owner, in [Entra](entra) under Enterprise apps or [Groups](groups), and make an administrator the "
                "owner.",
                short="Close routes",
                noun="account",
                only=_controls,
                name="Account",
                under=("{Could reach}", "{How}"),
            ),
            Block(
                ROUTE_APPS,
                "Check the apps with this much power",
                "Ask who looks after each one and what it's for. If it doesn't need this, revoke the permission in "
                "[Entra](entra), under Enterprise apps > the app > Permissions > Admin consent. Do it with "
                "whoever runs it: the app may stop.",
                short="Apps",
                noun="app",
                columns=("App", "What it can do", "Made by", "Owners here"),
                widths=(20, 40, 18, 22),
            ),
            Block(
                ROUTES,
                "Check what switching a role on asks for",
                "Under ID Governance > Privileged Identity Management > Microsoft Entra roles > Roles, open the role "
                "and choose [Role settings](https://learn.microsoft.com/entra/id-governance/privileged-identity-"
                "management/pim-how-to-change-default-settings). Require MFA and, for Global Administrator, somebody's "
                "approval.",
                short="Switching on",
                colour="blue",
                noun="account",
                only=_switches,
                name="Account",
                under=("{How}",),
            ),
            Block(
                ROUTES,
                "Check the roles that can do more than they say",
                "Some smaller roles can reset an administrator's password or change what an app may do. Give people "
                "the smallest role that covers their work.",
                short="Strong roles",
                colour="amber",
                noun="account",
                only=lambda row: not _controls(row) and not _switches(row),
                columns=("Account", "Could reach", "How", "What to do"),
                widths=(22, 12, 34, 32),
            ),
            Block(
                "What was looked at",
                title="What couldn't be looked at",
                how="A route through one of these wouldn't show here.",
                short="Not looked at",
                colour="slate",
                only=lambda row: str(row.get("How it went")).startswith(("Not collected", "Couldn't", "Left out")),
                name="What",
                under=("{How it went}",),
            ),
        ),
    ),
    "intune-admins": Paper(
        letter="It shows who can lock, wipe or change the company's laptops and phones.",
        answer=_intune_answer,
        owner=_intune_owner,
        blocks=(
            Block(
                MANAGERS,
                "Put MFA on everybody who can wipe a device",
                "Have them set up a passkey or the Authenticator app at aka.ms/security-info, then include them in a "
                "[Conditional Access](policies) policy that requires it. An emergency account gets a security key and "
                "stays out of the policy.",
                short="No MFA",
                colour="critical",
                noun="role",
                only=DEVICES.only("mfa"),
                name="Account",
                under=("{Role}", "{Through}", "{Over}"),
            ),
            Block(
                MANAGERS,
                "Ask whether outsiders still need it",
                "Intune's own roles go to groups, so take the person out of the group named here. You can see which "
                "group holds which role in [Intune](intune), under Tenant administration > Roles > All roles > the "
                "role > Assignments.",
                short="Outsiders",
                colour="amber",
                noun="role",
                only=DEVICES.only("outside"),
                name="Account",
                under=("{Role}", "through {Through}", "{Over}", "MFA set up: {MFA set up}"),
            ),
            Block(
                MANAGERS,
                "Take the role off disabled accounts",
                "The role comes back if anybody switches the account on again. Take them out of the group the role "
                "came through.",
                short="Disabled",
                colour="blue",
                noun="role",
                only=DEVICES.only("left"),
                name="Account",
                under=("{Role}", "through {Through}"),
            ),
            Block(
                MANAGERS,
                title="Everybody else who can manage devices",
                how="They can change, lock or wipe devices, as far as their role allows.",
                short="Others",
                colour="slate",
                noun="role",
                only=DEVICES.only(""),
                columns=("Account", "Role", "Through", "Over", "MFA set up"),
            ),
            Block(
                "Intune roles in use",
                how="Given to a group, so whoever is in it holds the role.",
                short="Intune roles",
                columns=("Role", "Groups that hold it", "People", "Over"),
            ),
        ),
    ),
    "admin-units": Paper(
        letter="It shows which parts of the company have administrators of their own, and who they are.",
        answer=_units_answer,
        owner=_units_owner,
        beside=("Members",),
        blocks=(
            Block(
                SCOPED,
                "Take the role off accounts that are blocked",
                "Somebody whose sign-in is blocked has usually left. In [Entra](entra), under Roles & admins > Admin "
                "units, open the unit and remove them from its roles, then give the role to whoever took over.",
                short="Blocked admins",
                colour="amber",
                noun="role",
                only=lambda row: str(row.get("Sign-in")) == "Blocked",
                name="Account",
                under=("{Role}", "in {Unit}"),
            ),
            Block(
                UNITS,
                "Restart the rules that are paused",
                "People who joined or moved since aren't in the right unit. Open the unit's "
                "[membership rule](https://learn.microsoft.com/entra/identity/role-based-access-control/admin-units-"
                "members-dynamic), check it still says what you want, and resume it. Or change Membership type to "
                "Assigned, which keeps whoever is in it now.",
                short="Paused rules",
                noun="unit",
                only=_paused,
                columns=("Unit", "Users", "Groups", "Devices", "Admins"),
            ),
            Block(
                UNITS,
                "Fill or delete the units doing nothing",
                "A unit with nobody in it, or no admin, changes nothing. Ask whoever set it up. Deleting one leaves "
                "its people, groups and devices as they are.",
                short="Doing nothing",
                colour="slate",
                noun="unit",
                only=_hollow,
                columns=("Unit", "Users", "Groups", "Devices", "Scoped admins"),
            ),
            Block(
                UNITS,
                title="Units that are working",
                how="Each has people in it and somebody to look after it.",
                short="Working units",
                colour="teal",
                noun="unit",
                only=lambda row: not _paused(row) and not _hollow(row),
                columns=("Unit", "Membership", "Restricted", "Users", "Groups", "Devices", "Admins"),
            ),
            Block(
                SCOPED,
                title="Who looks after which unit",
                how="These roles cover one unit, not the whole company.",
                short="Unit admins",
                colour="slate",
                noun="role",
                only=lambda row: str(row.get("Sign-in")) != "Blocked",
                name="Account",
                under=("{Role}", "in {Unit}", "{Type}"),
            ),
        ),
    ),
    "pim-activations": Paper(
        letter="It shows who switched on administrator rights for a while, and when.",
        owner=_pim_owner,
        blocks=(
            Block(
                ACTIVATED,
                title="Who switched on a role, and when",
                how="Ask about a name you don't expect, or a time when nobody was working. What each role asks for "
                "first is on Admins and roles.",
                short="Activations",
                noun="activation",
                name="Account",
                under=("{Admin role}", "started by {Initiated by}"),
                when="When (UTC)",
            ),
        ),
    ),
    "access-reviews": Paper(
        letter="It shows how often somebody checks who still needs their access, and whether they answer.",
        answer=_reviews_answer,
        owner=_reviews_owner,
        blocks=(
            Block(
                REVIEWS,
                "Get somebody to answer these",
                "In [Entra](entra), under ID Governance > Access reviews, open the review and send it to one or two "
                "people who know who's in it. Turn reminders on. Don't choose Remove access for people nobody answers "
                "for yet: a [missed round removes "
                "everybody](https://learn.microsoft.com/entra/id-governance/create-access-review).",
                short="Unanswered",
                noun="review",
                only=REVIEW_JOBS.only("ignored"),
                columns=("Review", "Covers", "Reviewed by", "How often", "Last finished", "Decided"),
            ),
            Block(
                REVIEWS,
                "Finish the ones left half done",
                "In [Entra](entra), under ID Governance > Access reviews, see who hasn't been decided on and ask the "
                "reviewer. If the review has stopped running, start it again or delete it.",
                short="Half done",
                noun="review",
                only=REVIEW_JOBS.only("undecided"),
                columns=("Review", "Reviewed by", "Last finished", "Decided", "What to check"),
            ),
            Block(
                REVIEWS,
                "Make sure the removals happened",
                "Open the review's last round. If it says Completed and not Result applied, "
                "[select Apply](https://learn.microsoft.com/entra/id-governance/complete-access-review). It can't take "
                "people out of a group synced from on-premises, so do those by hand.",
                short="Removals",
                colour="blue",
                noun="review",
                only=_to_remove,
                name="Review",
                under=("{Covers}", "finished {Last finished}"),
                figure="To be removed",
            ),
            Block(
                REVIEWS,
                title="Reviews with nothing to do",
                short="Other reviews",
                colour="teal",
                noun="review",
                only=lambda row: not REVIEW_JOBS.of(row) and not _to_remove(row),
                columns=("Review", "Covers", "Reviewed by", "How often", "Last finished", "What to check"),
            ),
            Block(
                ROUNDS,
                title="Every round",
                how="From about the last year. One that few people answered comes first.",
                short="Rounds",
                colour="slate",
                ungrouped=True,
                columns=("Review", "Ends", "State", "Kept", "To be removed", "Not reviewed", "Who decided"),
            ),
        ),
    ),
    "auth-methods": Paper(
        letter="It shows how people prove who they are when they sign in, and how strong that is.",
        answer=_methods_answer,
        owner=_methods_owner,
        beside=(STRONGEST, "Methods registered"),
        figures=(
            "Admins without phishing-resistant",
            "Phone is the only second factor",
            "No self-service reset",
            "Password over a year old",
        ),
        blocks=(
            Block(
                METHODS,
                "Set MFA up for people who have none",
                "MFA coverage says who is asked for it already, and the order to do them in. Give an emergency account "
                "a security key, not somebody's phone.",
                short="No second step",
                colour="critical",
                noun="person",
                only=METHOD_JOBS.only("none"),
                name="Account",
                under=("{Admin roles}",),
                ungrouped=True,
            ),
            Block(
                CODES,
                "Move people off text and voice codes",
                "After the date shown they have to register a passkey before they can sign in, and "
                "[nobody can opt out](https://learn.microsoft.com/entra/identity/authentication/concept-sms-voice-"
                "retirement). Get each of them to add the Authenticator app or a passkey at aka.ms/security-info while "
                "their text code still works.",
                short="Text codes",
                colour="amber",
                noun="person",
                name="Account",
                under=("{Who}", "{Methods}"),
                when="Codes end",
                ungrouped=True,
            ),
            Block(
                METHODS,
                "Give admins a passkey or security key",
                "In [Entra](entra), under Authentication methods > Policies, open "
                f"[Passkey (FIDO2)]({PASSKEYS}), switch it on and include these accounts. They add the key at "
                "aka.ms/security-info. Then require phishing-resistant MFA for admin roles, once every one of them has "
                "it.",
                short="Admins",
                colour="red",
                noun="admin",
                only=METHOD_JOBS.only("admin"),
                name="Account",
                under=("{Admin roles}", "has {Methods}"),
            ),
            Block(
                AGE,
                "Change old passwords that have no second step",
                "Nobody has changed these for over a year, and the password is all it takes to get in. In "
                "[Users](people), open the person and choose Reset password. Set MFA up in the same call.",
                short="Old passwords",
                colour="amber",
                noun="account",
                only=AGE_JOBS.only("old"),
                name="Account",
                under=("last signed in {Last sign-in}",),
                when="Password last changed",
            ),
            Block(
                AGE,
                "Block accounts nobody has ever used",
                "They probably still have the password they were made with, which more than one person may know. In "
                "[Users](people), open the account and clear Account enabled. If it's for a shared mailbox, blocking "
                "sign-in doesn't stop people opening the mailbox.",
                short="Never used",
                colour="amber",
                noun="account",
                only=AGE_JOBS.only("unused"),
                name="Account",
                under=("password set {Password last changed}",),
            ),
            Block(
                "Sign-in methods policy",
                "Change these settings",
                "In [Entra](entra), under Authentication methods. Microsoft Authenticator, text message and the other "
                "methods are under Policies, and system-preferred MFA is under Settings. Move people off text codes "
                "before you switch text messages off.",
                short="Settings",
                noun="setting",
                only=_flagged,
                columns=("Setting", "Current", "Recommended", "Why"),
                widths=(26, 18, 20, 36),
                ungrouped=True,
            ),
            Block(
                METHODS,
                "Ask for the stronger method first",
                "They have the app or a passkey, but Microsoft asks for a text or call first. System-preferred MFA, "
                "under Authentication methods > Settings, always asks for the strongest one they have.",
                short="Asked by text",
                colour="blue",
                noun="person",
                only=METHOD_JOBS.only("asked"),
                name="Account",
                under=("asked first for {Asked for first}",),
            ),
            Block(
                "Password expiry policy",
                "Stop making people change good passwords",
                "Forced changes lead to weaker ones. Once everybody has MFA, choose Set passwords to never expire in "
                f"the [Microsoft 365 admin centre]({EXPIRY}), "
                "under Settings > Org settings > Security & privacy > Password expiration policy.",
                short="Expiry",
                noun="domain",
                only=_flagged,
                name="Domain",
                under=("changed every {Passwords expire after}",),
            ),
            Block(
                "Authentication strengths in Conditional Access",
                title="Policies that ask for a stronger method",
                how="Phishing-resistant MFA for admin roles is the usual first one.",
                short="Policies",
                colour="slate",
                noun="policy",
                columns=("Policy", "State", "Authentication strength", "Applies to", "Except"),
            ),
        ),
    ),
    "conditional-access": Paper(
        letter="It shows what your sign-in rules ask for, and which accounts they cover.",
        answer=_ca_answer,
        owner=_ca_owner,
        beside=("Device requirements",),
        blocks=(
            Block(
                COVERED,
                "Ask these accounts for MFA",
                "Add them to a [Conditional Access](policies) policy that requires MFA for all apps, or take them out "
                "of the group that's left out. Have them set MFA up first.",
                short="Not asked",
                colour="critical",
                noun="account",
                only=lambda row: _uncovered(row) and not _emergency(row),
                name="Account",
                under=("{Admin roles}", "{Type}", "left out of {Excluded from}"),
            ),
            Block(
                COVERED,
                "Block the old ways to sign in",
                f"[Add a policy]({OLD_CLIENTS}) for all users: Conditions > Client apps > Exchange ActiveSync clients "
                "and Other clients, then Block access. Start in Report-only and read Legacy sign-ins to see what would "
                "stop. Leave the emergency account out.",
                short="Old sign-ins",
                colour="amber",
                noun="account",
                only=_old_way,
                name="Account",
                under=("{Admin roles}",),
                ungrouped=True,
                most=8,
            ),
            Block(
                POLICIES,
                "Decide about the policies still in report-only",
                "They protect nobody yet. Conditional Access in practice says who each would stop. When one is ready, "
                "open it in [Conditional Access](policies) and move Enable policy to On.",
                short="Report-only",
                colour="blue",
                noun="policy",
                only=_on_trial,
                columns=("Policy", "Applies to", "Except", "Conditions", "Requires"),
                widths=(30, 16, 26, 16, 12),
            ),
            Block(
                POLICIES,
                "Fix or delete the policies that can't work",
                "They're on, but need Entra ID P2, which there's no licence for. Buy one, or delete them so nobody "
                "counts on them.",
                short="Can't work",
                colour="amber",
                noun="policy",
                only=lambda row: ON_PAPER in str(row.get("State")),
                columns=("Policy", "Applies to", "Conditions", "Requires"),
            ),
            Block(
                COVERED,
                title="Emergency accounts, left out on purpose",
                how="Leave them out, so a broken policy can't lock everybody out. Give each a passkey or security key.",
                short="Emergency",
                colour="slate",
                noun="account",
                only=lambda row: _uncovered(row) and _emergency(row),
                name="Account",
                under=("{Admin roles}",),
            ),
            Block(
                POLICIES,
                title="Policies that are on",
                how="Who each one covers, and what it asks for.",
                short="On",
                colour="teal",
                noun="policy",
                only=lambda row: str(row.get("State")) == "On",
                columns=("Policy", "Applies to", "Except", "Apps", "Conditions", "Requires"),
                widths=(27, 19, 25, 10, 10, 9),
            ),
            Block(
                POLICIES,
                title="Policies that are off",
                how="They do nothing while they're off.",
                short="Off",
                colour="slate",
                noun="policy",
                only=lambda row: str(row.get("State")) == "Off",
                columns=("Policy", "Applies to", "Conditions", "Requires"),
            ),
        ),
    ),
    "ca-sessions": Paper(
        letter="It shows how long people stay signed in before they're asked who they are again.",
        owner=_sessions_owner,
        blocks=(
            Block(
                SESSIONS,
                title="How long people stay signed in",
                how="Only the policies marked On do this. Microsoft suggests a [short limit for "
                f"admins]({LEARN}entra/identity/conditional-access/concept-session-lifetime) and shared computers.",
                short="Sessions",
                noun="policy",
                columns=(
                    "Policy",
                    "State",
                    "Sign-in frequency",
                    "Persistent browser",
                    "App-enforced restrictions",
                    "Defender for Cloud Apps",
                ),
            ),
        ),
    ),
    "ca-history": Paper(
        letter="It shows what has changed in your sign-in rules over the last 90 days.",
        owner=_history_owner,
        blocks=(
            Block(
                CHANGES,
                title="What changed, newest first",
                how="Not sure who made one? In [Entra](entra), under Monitoring & health > Audit logs, set Service to "
                f"[Conditional "
                f"Access]({LEARN}entra/identity/conditional-access/troubleshoot-policy-changes-audit-log). "
                f"Microsoft keeps it for 30 days.",
                short="Changes",
                noun="change",
                ungrouped=True,
                columns=("Seen (UTC)", "Policy", "Change", "Field", "Before", "After"),
                widths=(12, 26, 11, 13, 19, 19),
            ),
        ),
    ),
    "ca-in-practice": Paper(
        letter="It shows what your sign-in rules did over the last 30 days, and what rules on trial would do.",
        answer=_practice_answer,
        owner=_practice_owner,
        blocks=(
            Block(
                STOPPED,
                "Help these people before you switch it on",
                "Enrol the computer in [Intune](devices), leave the person out of the policy, or agree that "
                "they should be stopped.",
                short="Would be stopped",
                colour="red",
                noun="person",
                group="Policy",
                name="Account",
                under=("{Devices}", "{Countries}", "last on {Last (UTC)}"),
                figure="Sign-ins",
            ),
            Block(
                MORE,
                "Set MFA up for these people first",
                "The policy asks for MFA and they don't have it. Until they set it up, whoever knows the password "
                "could do it in their place.",
                short="No MFA yet",
                colour="amber",
                noun="person",
                only=_flagged,
                name="Account",
                under=("{Policy}",),
                figure="Sign-ins",
            ),
            Block(  # for somebody who may not know who has MFA
                MORE,
                title="People who'd be asked for more",
                how="What each policy asks for is under it.",
                short="Asked for more",
                colour="blue",
                noun="person",
                only=lambda row: "MFA set up" not in row,
                name="Account",
                under=("{Policy}",),
                figure="Sign-ins",
            ),
            Block(
                TRIAL,
                "Switch on the policies that stop nobody",
                "Open each in [Conditional Access](policies) and move Enable policy to On. If it asks people for more, "
                "tell them the day before. A custom control is another product's prompt: check that it's still "
                "in use first.",
                short="Ready",
                colour="teal",
                noun="policy",
                only=_ready,
                columns=("Policy", "If switched on", "People asked for more", "Already met it", "Asks for"),
            ),
            Block(
                TURNED_AWAY,
                "Ask who was stopped whether it was them",
                "If it was, enrol the computer or change the policy. If it wasn't, somebody has their password: in "
                f"[Users](people), reset it and [revoke their sessions]({REVOKE}).",
                short="Stopped",
                colour="amber",
                noun="person",
                name="Account",
                under=("{Policy}", "{Apps}", "{Devices}", "{Countries}"),
                when="Last (UTC)",
                figure="Sign-ins",
            ),
            Block(
                OTHERS,
                "Check the policies that reached nobody",
                "Open each in [Conditional Access](policies) and look at who and what it covers. One that waits for "
                "something rare, such as a risky sign-in, is fine.",
                short="Reached nobody",
                colour="blue",
                noun="policy",
                only=_reached_nobody,
                name="Policy",
                under=("{What it did}",),
                ungrouped=True,
            ),
            Block(
                TRIAL,
                title="Policies that aren't ready",
                how="The first job has the people in the way.",
                short="Not ready",
                colour="slate",
                noun="policy",
                only=lambda row: not _ready(row),
                columns=(
                    "Policy",
                    "If switched on",
                    "People stopped",
                    "Sign-ins it would stop",
                    "Already met it",
                    "Asks for",
                ),
            ),
            Block(
                OTHERS,
                title="What the policies that are on did",
                how="Over the last 30 days.",
                short="Policies on",
                colour="slate",
                noun="policy",
                only=lambda row: not _reached_nobody(row),
                columns=("Policy", "What it did", "People stopped", "Times it asked for more", "People it applied to"),
            ),
        ),
    ),
    "trusted-access": Paper(
        letter="It shows which other companies and which places your sign-in rules trust.",
        answer=_trust_answer,
        owner=_trust_owner,
        blocks=(
            Block(
                DEFAULTS,
                "Stop accepting every organisation's MFA",
                f"In [Entra](entra), under External Identities > [Cross-tenant access settings]({CROSS_TENANT}), add "
                "the organisations you know and trust their MFA. Then in Default settings > Edit inbound defaults > "
                "Trust settings, clear it for the rest. Other guests then set MFA up here.",
                short="Everybody's MFA",
                colour="amber",
                noun="setting",
                only=_flagged,
                name="Setting",
                under=("now: {Their people here (inbound)}",),
            ),
            Block(
                PLACES,
                "Narrow the locations that cover too much",
                f"Under Conditional Access > [Named locations]({LOCATIONS}), change each to the office's own address. "
                "If nobody remembers it, clear Mark as trusted location, then delete it.",
                short="Too wide",
                colour="amber",
                noun="location",
                only=_flagged,
                columns=("Location", "Ranges or countries", "Trusted", "Used by", "Last changed"),
            ),
            Block(
                PLACES,
                "Delete the locations no policy uses",
                "Ask first whether somebody plans to use one. A trusted location can't be deleted until you clear Mark "
                "as trusted location.",
                short="Not used",
                colour="blue",
                noun="location",
                only=lambda row: _fine(row) and _unused(row),
                columns=("Location", "Kind", "Ranges or countries", "Trusted", "Last changed"),
            ),
            Block(
                PLACES,
                title="Locations your policies use",
                how="Nothing about these looks too wide.",
                short="In use",
                colour="teal",
                noun="location",
                only=lambda row: _fine(row) and not _unused(row),
                columns=("Location", "Ranges or countries", "Trusted", "Used by"),
            ),
            Block(
                ORGS,
                title="Organisations with their own settings",
                how="Microsoft gives only the ID. Entra shows the name, under Cross-tenant access settings > "
                "Organizational settings. Default means it follows the table below.",
                short="Organisations",
                noun="organisation",
                columns=(
                    "Tenant ID",
                    "Relationship",
                    "B2B collaboration in",
                    "B2B collaboration out",
                    "Trusts their MFA",
                    "Trusts their devices",
                ),
                widths=(28, 14, 15, 15, 14, 14),
            ),
            Block(
                DEFAULTS,
                title="What everybody else gets",
                how="For every organisation without settings of its own.",
                short="Defaults",
                colour="slate",
                noun="setting",
                only=_fine,
                columns=("Setting", "Their people here (inbound)", "Your people there (outbound)"),
            ),
        ),
    ),
    "sign-ins": Paper(
        letter="It shows who signed in over the last week, from where, and what didn't look right.",
        answer=_signins_answer,
        owner=_signins_owner,
        beside=("Sign-ins by app", EVERYONE),
        before="Did somebody get in who shouldn't have? Start with the first two jobs. If the person says it wasn't "
        f"them, [reset the password and revoke their sessions]({REVOKE}) the same day.",
        blocks=(
            Block(
                DOUBTED,
                "Ask about the sign-ins Microsoft doubts",
                "Ring the person. If it wasn't them, reset the password in [Users](people), revoke their sessions, and "
                f"check their [MFA methods and inbox rules]({TAKEN}).",
                short="In doubt",
                noun="sign-in",
                ungrouped=True,
                name="Account",
                under=("{Risk level} risk", "{Result}", "{App}", "{Country}", "{IP address}"),
                when="When (UTC)",
            ),
            Block(
                ABROAD,
                "Ask about the countries that are new for somebody",
                "Travel explains most of them. If the person doesn't recognise one, somebody else has the password: "
                "reset it and sign the account out everywhere.",
                short="New country",
                colour="amber",
                noun="sign-in",
                only=_new_place,
                group="Country",
                name="Account",
                under=("{Cities}", "{Apps}"),
                when="Last success (UTC)",
            ),
            Block(
                GUESSED,
                "Protect the accounts somebody is guessing at",
                "Make sure each has MFA. If it also signed in, ask the person whether that was them. If nobody needs "
                "the account, block it in [Users](people).",
                short="Guessing",
                colour="red",
                noun="account",
                columns=("Account", "Wrong password", "Locked out", "Succeeded", "Countries", "Last failure reason"),
            ),
            Block(
                "Addresses with many failures",
                "Find out where the wrong passwords come from",
                "The office's own address is people mistyping. If any other address got in as well, treat that account "
                "as stolen.",
                short="Addresses",
                noun="address",
                columns=(
                    "IP address",
                    "Countries",
                    "Accounts tried",
                    "Failed sign-ins",
                    "Successful sign-ins from here",
                ),
            ),
            Block(
                BARE,
                "Require MFA for accounts that never use it",
                "None of their sign-ins needed more than a password. MFA coverage says why each one isn't asked. Fix "
                "it in [Conditional Access](policies).",
                short="Never MFA",
                colour="amber",
                noun="account",
                only=lambda row: row.get("flag") == "medium",
                name="Account",
                under=("{Apps}",),
                figure="Without MFA",
            ),
            Block(
                "Sign-ins from unmanaged devices",
                "Decide about computers nobody manages",
                "Enrol them in [Intune](devices), or require a managed device in [Conditional Access](policies). Some "
                "browsers don't say which device they're on, so check first.",
                short="Unmanaged",
                colour="blue",
                noun="account",
                name="Account",
                under=("{Systems}", "{Apps}"),
                figure="On unmanaged devices",
            ),
            Block(
                "Sign-ins by country",
                title="Where sign-ins came from",
                how="By where Microsoft places the address.",
                short="Countries",
                ungrouped=True,
                columns=("Country", "Succeeded", "Failed", "Accounts", "Unusual"),
            ),
            Block(
                "Failure reasons",
                title="Why sign-ins didn't finish",
                how="A prompt is part of a normal sign-in, though Microsoft records it as a failure.",
                short="Reasons",
                ungrouped=True,
                columns=("What it means", "Kind", "Sign-ins", "Accounts"),
            ),
        ),
    ),
    "risky-users": Paper(
        letter="It shows which accounts Microsoft thinks somebody else may be using.",
        answer=_risk_answer,
        owner=_risk_owner,
        blocks=(
            Block(
                AT_RISK,
                "Make these accounts safe",
                f"Ring the person. If it wasn't them, open them in [Entra](entra) under ID Protection > Risky users "
                f"and [reset the password]({RISK}), then check their [MFA methods, inbox rules and app "
                f"consents]({TAKEN}). If it was them, choose Dismiss user risk.",
                short="At risk",
                colour="critical",
                noun="account",
                only=_here,
                ungrouped=True,
                name="Account",
                under=("{Risk level} risk", "{Risk state}", "{Detail}"),
                when="Last updated (UTC)",
            ),
            Block(
                AT_RISK,
                "Dismiss the accounts that are deleted",
                "Nobody can sign in with them now. Choose Dismiss user risk so they stop showing here.",
                short="Deleted",
                colour="slate",
                noun="account",
                only=_gone,
                name="Account",
                under=("{Risk level} risk",),
                when="Last updated (UTC)",
            ),
            Block(
                SETTLED,
                title="Dealt with in the last 90 days",
                how="By a new password, or by an admin who decided it was the right person.",
                short="Dealt with",
                colour="teal",
                name="Account",
                under=("{Outcome}", "{How}"),
                when="Resolved (UTC)",
            ),
        ),
    ),
    "risk-detections": Paper(
        letter="It shows what Microsoft found suspicious about sign-ins, and what has been dealt with.",
        answer=_detections_answer,
        owner=_detections_owner,
        blocks=(
            Block(
                SEEN,
                title="What was seen, and what each needs",
                how="Risky users has the accounts to work through. This is why they're there.",
                short="What was seen",
                noun="kind",
                ungrouped=True,
                columns=("What was seen", "Detections", "Still open", "Accounts", "Last seen (UTC)", "What to do"),
                widths=(20, 10, 10, 10, 16, 34),
            ),
            Block(
                DETECTED,
                title="Every warning",
                how="Open ones first. A warning can come hours after the sign-in it's about.",
                short="Every warning",
                colour="slate",
                noun="warning",
                ungrouped=True,
                columns=("Detected (UTC)", "Account", "What was seen", "Risk level", "State", "Place", "IP address"),
            ),
        ),
    ),
    "legacy-auth": Paper(
        letter="It shows where a password alone is still enough to use email, and who signs in that way.",
        answer=_legacy_answer,
        owner=_legacy_owner,
        blocks=(
            Block(
                OLD,
                "Move these to a newer way of sending",
                "Find the scanner or system behind each. Send its email through "
                f"[a connector or High Volume Email]({RELAY}) instead, test it, then switch the old way off for that "
                "mailbox.",
                short="Still used",
                colour="red",
                noun="account",
                only=lambda row: bool(row.get("Succeeded")),
                name="Account",
                under=("{Client}", "from {IP addresses}", "{Countries}"),
                when="Last success",
            ),
            Block(
                MAILBOXES,
                "Find out what still uses SMTP AUTH here",
                "Each of these used it lately, or Microsoft didn't say. Find what sends the email before you switch it "
                "off.",
                short="In use",
                colour="amber",
                noun="mailbox",
                only=_smtp_busy,
                name="Mailbox",
                under=("{SMTP AUTH}", "used lately: {Used SMTP AUTH recently}"),
            ),
            Block(
                MAILBOXES,
                "Switch SMTP AUTH off where nobody uses it",
                f"For all of them: [Exchange admin centre](exchange) > Settings > Mail flow > [Turn off SMTP AUTH "
                f"protocol for your organization]({SMTP}). A mailbox with its own setting keeps it, so anything that "
                "still sends can stay on by itself.",
                short="Not used",
                colour="amber",
                noun="mailbox",
                only=_smtp_idle,
                name="Mailbox",
                under=("{SMTP AUTH}",),
                ungrouped=True,
            ),
            Block(
                OLD,
                title="Tries that didn't get in",
                how="Usually somebody guessing a password. Make sure the account has MFA.",
                short="Blocked tries",
                colour="slate",
                noun="account",
                only=lambda row: not row.get("Succeeded"),
                name="Account",
                under=("{Client}", "{Countries}", "{IP addresses}"),
                figure="Failed",
            ),
        ),
    ),
    "secure-score": Paper(
        letter="It shows how much of Microsoft's security advice is in place, and what's left to do.",
        beside=(MONTHS,),
        answer=_score_answer,
        owner=_score_owner,
        blocks=(
            Block(
                LATELY,
                "Find out why these lost points",
                "Open each in [Defender](defender) under Secure Score > Recommended actions and read its history. "
                "Something may have been switched off.",
                short="Lost points",
                colour="red",
                noun="action",
                only=_lost,
                columns=("Control", "Category", "Points then", "Points now", "Change"),
            ),
            Block(
                WHERE_POINTS,
                "Do the easy ones first",
                "Open "
                f"[Recommended actions]({ACTIONS}) for the steps. If another product already does the job, mark it "
                "Resolved through third party and keep the points. Changes take a day or two to count.",
                short="Easy",
                colour="amber",
                noun="action",
                only=_easy,
                name="Control",
                under=("{Category}", "{Points now} of {Most possible} points now"),
                figure="Points available",
            ),
            Block(
                WHERE_POINTS,
                "Plan the ones people will notice",
                "Try each on a few people first. If it doesn't suit, mark it Risk accepted and say why, so "
                "nobody raises it again.",
                short="To plan",
                colour="blue",
                noun="action",
                only=_harder,
                name="Control",
                under=("{Category}", "{User impact} impact", "{Effort} effort"),
                figure="Points available",
            ),
            Block(
                LATELY,
                title="What gained points this month",
                how="Done lately, or counted lately.",
                short="Gained",
                colour="teal",
                noun="action",
                only=lambda row: not _lost(row),
                name="Control",
                under=("{Category}", "from {Points then} to {Points now} points"),
            ),
        ),
    ),
    "security-alerts": Paper(
        letter="It shows what Microsoft Defender has warned about, and whether somebody is looking at it.",
        answer=_alerts_answer,
        owner=_alerts_owner,
        blocks=(
            Block(
                INCIDENTS,
                "Work through the incidents",
                "An incident groups the alerts from one attack, so start here. Open it, assign it to somebody, and "
                f"when you know what it was, set it to [Resolved with a classification]({MANAGE}). That closes its "
                "alerts too.",
                short="Incidents",
                noun="incident",
                columns=("Incident", "Severity", "Status", "Assigned to", "Alerts", "Created (UTC)", "Link"),
                widths=(32, 9, 11, 19, 7, 12, 10),
            ),
            Block(
                ALERTS,
                "Pick up the alerts nobody has",
                "Assign each to somebody. For an account, look at its sign-ins, inbox rules and MFA methods. For a "
                "device, open what Defender found.",
                short="Not picked up",
                noun="alert",
                only=_waiting,
                columns=("Alert", "Severity", "Accounts", "Devices", "Created (UTC)", "Link"),
                widths=(34, 9, 23, 12, 12, 10),
            ),
            Block(
                ALERTS,
                "Agree who looks at these",
                "They're about the company's own people and files. Ask who should see them, and don't open them "
                "further until you know.",
                short="About staff",
                colour="blue",
                noun="alert",
                only=_about_staff,
                columns=("Alert", "Severity", "Source", "Created (UTC)", "Link"),
                widths=(38, 10, 28, 13, 11),
            ),
            Block(
                ALERTS,
                title="Alerts somebody is working on",
                how="Chase any that has been open for more than a few days.",
                short="In hand",
                colour="teal",
                noun="alert",
                only=_being_done,
                columns=("Alert", "Severity", "Assigned to", "Accounts", "Created (UTC)", "Link"),
                widths=(32, 9, 21, 16, 12, 10),
            ),
            Block(
                "Recently resolved",
                title="Closed in the last 30 days",
                how="With what whoever closed each said it was.",
                short="Closed",
                colour="slate",
                noun="alert",
                columns=("Alert", "Severity", "Outcome", "Accounts", "Devices", "Resolved (UTC)"),
            ),
        ),
    ),
    "tenant-settings": Paper(
        letter="It shows what people and guests can do without asking anybody first.",
        answer=_settings_answer,
        owner=_settings_owner,
        blocks=(
            Block(
                SETTINGS,
                "Change these settings",
                "In [Entra](entra), most are under Users > User settings, and the ones about guests are under External "
                "Identities > External collaboration settings. Somebody who builds apps can have the "
                f"[Application Developer role]({DEVELOPER}) instead.",
                short="To change",
                colour="amber",
                noun="setting",
                only=_flagged,
                columns=("Setting", "Value", "Recommended"),
            ),
            Block(
                REQUESTS,
                "Let people ask for an app",
                "In [Entra](entra), under Enterprise apps > Consent and permissions > [Admin consent "
                f"settings]({CONSENT}), let users request consent and choose who reviews it. Pick somebody who will "
                "answer within a day.",
                short="App requests",
                colour="blue",
                noun="setting",
                only=lambda row: str(row.get("Value")) == "Off",
                columns=("Setting", "Value", "Recommended"),
            ),
            Block(
                SETTINGS,
                "Check these by hand",
                "Microsoft didn't report them, so they may not be right. Most are in [Entra](entra) under Users > User "
                "settings.",
                short="Not reported",
                colour="slate",
                noun="setting",
                only=lambda row: _fine(row) and _unread(row),
                name="Setting",
                under=("should be: {Recommended}",),
            ),
            Block(
                SETTINGS,
                title="Settings that are right",
                how="These match what's recommended.",
                short="Right",
                colour="teal",
                noun="setting",
                only=lambda row: _fine(row) and not _unread(row),
                name="Setting",
                under=("{Value}",),
            ),
            Block(
                REQUESTS,
                title="Asking for an app",
                how="For people who can't approve one themselves.",
                short="App requests",
                colour="teal",
                noun="setting",
                only=lambda row: str(row.get("Value")) != "Off",
                columns=("Setting", "Value", "Recommended"),
            ),
        ),
    ),
}
