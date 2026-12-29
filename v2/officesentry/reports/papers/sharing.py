"""Papers about sites, files, Teams and who outside can reach them."""

from __future__ import annotations

import re
from collections import Counter

from ...auditlog.operations import (
    ADMIN_OPENED,
    ANYONE_LINK,
    FORWARDING_SET,
    MAILBOX_EXPORT,
    RULE_DELETES_MAIL,
    RULE_FORWARDS_MAIL,
    RULE_HIDES_MAIL,
)
from ...text import nouns, plural, verb
from .. import cover_pictures_sharing as pictures
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, Where, blank, counted, number

ADMIN = "https://learn.microsoft.com/sharepoint/"
OWNERS = f"{ADMIN}manage-site-collection-administrators"
STOP_SHARING = f"{ADMIN}external-sharing-overview"
OUTSIDE_LIMITS = f"{ADMIN}turn-external-sharing-on-or-off"


def _least(r: Read, label: str) -> tuple[int, str]:
    """A figure and how to say it: (12, "12"), (12, "at least 12") when some couldn't be read, or (0, "") when it
    isn't a number at all."""
    said = r.said(label)
    found = re.fullmatch(r"(At least )?([\d,]+)( or more)?", said)
    if not found:
        return 0, ""
    more = "at least " if found[1] or found[3] else ""
    return int(found[2].replace(",", "")), more + found[2]


def _nothing_in(r: Read, title: str) -> bool:
    """Whether a table is empty because everything was read and there was nothing, rather than because some wasn't."""
    s = r.section(title)
    return bool(s and not s.rows and not (s.cut or s.matched) and not re.search(r", but | unknown|n't", s.empty))


def _yes(column: str):
    return lambda row: str(row.get(column)) in ("Yes", "True")


def _is(column: str, *values: str):
    return lambda row: str(row.get(column)) in values


def _isnt(column: str, *values: str):
    return lambda row: str(row.get(column)) not in values


def _some(value) -> int:
    """A count in a cell, with 0 for one that isn't known."""
    return value if isinstance(value, int) else 0


def _place(location) -> str:
    """The site a file is on, without its library."""
    return str(location).split(" / ")[0]


def _places(cell) -> str:
    return ", ".join(dict.fromkeys(_place(x) for x in getattr(cell, "parts", [cell])))


def _items(n: int) -> str:
    return plural(n, "file or folder", "files and folders")


def _start(n: int, one: str, many: str) -> str:
    """ "One file or folder is", "Two files and folders are": a number and its words, starting a sentence."""
    return f"{number(n)} {verb(n, one, many)}"


def _upper(words: str) -> str:
    return words[:1].upper() + words[1:]


# -- SharePoint sites ----------------------------------------------------------------------------------------------

OUT = "Sites shared outside the organisation"


def _sites_answer(r: Read) -> Answer | None:
    sites, (anyone, _), (guests, _) = r.count("Sites"), _least(r, "Anyone links"), _least(r, "Guest links")
    rows = r.rows(OUT)
    if not sites or not rows or len(rows) > sites or not r.count("Anyone links"):
        return None
    open_ = sum(_some(x["Anyone links"]) > 0 for x in rows)
    bits = [
        Bit("With links anyone can open", f"{open_:,}", open_, "red"),
        Bit("Shared with named people only", f"{len(rows) - open_:,}", len(rows) - open_, "amber"),
        Bit("No links outside", f"{sites - len(rows):,}", sites - len(rows), "blue"),
    ]
    say = f"{plural(anyone, 'link opens', 'links open')} without signing in"
    if guests:
        say += f", and {plural(guests, 'is', 'are')} for named people outside"
    return Answer(
        f"{len(rows)} of {sites:,} shared outside",
        f"{say}.",
        [b for b in bits if b.amount],
        ("Sites", "Anyone links", "Guest links"),
    )


def _sites_owner(r: Read) -> Owner | None:
    sites, (anyone, said), stale = r.count("Sites"), _least(r, "Anyone links"), r.count("Inactive sites")
    guests, _ = _least(r, "Guest links")
    if not sites or stale is None or not said:
        return None
    shared, idle = r.rows(OUT), r.rows("Inactive sites")
    text = [
        f"Your shared files live on {plural(sites, 'site')}, a little like a set of filing cabinets. Each one has "
        "its own list of who can open it."
    ]
    asks = []
    if anyone:
        text.append(
            f"{_upper(said)} {verb(anyone, 'link', 'links')} on them {verb(anyone, 'opens', 'open')} for "
            "whoever has it, with no sign-in. That's fine for a price list. It isn't for anything about a customer or "
            "a member of staff, because links get forwarded and nobody can see who used them."
        )
        asks.append(
            Ask(
                "Close the links that don't need to be public",
                "We'll go through them with whoever runs each site, and close the ones that aren't meant for everybody."
                "",
                "Tell us if you hand out any file in public on purpose, so we leave it alone.",
            )
        )
    if guests:
        be = "is" if guests == 1 else "are"
        text.append(
            f"{counted(guests, 'more link')} {be} for named people outside. Those need a sign-in or a code, so the "
            "question is only whether each person still needs it."
            if anyone
            else f"{counted(guests, 'link')} {be} for named people outside. Nothing opens without a sign-in or a code."
        )
        if not anyone:
            asks.append(
                Ask(
                    "Check who outside still needs access",
                    "People keep access until somebody takes it away, even after the work is done.",
                    "Look at the list of sites and tell us about any work that has finished.",
                )
            )
    if stale:
        text.append(
            f"{counted(stale, 'site')} {verb(stale, 'has', 'have')}n't been used for three months or more. "
            f"{verb(stale, 'It still takes', 'They still take')} up space, and whoever could open "
            f"{verb(stale, 'it', 'them')} still can."
        )
        names = " and ".join(str(x["Site"]) for x in idle[:2]) if len(idle) <= 2 else "the sites nobody uses"
        asks.append(
            Ask(
                f"Decide what happens to {names}",
                "We can put it away where it costs less and nobody can change it, or delete it. A deleted site can be "
                "brought back for 93 days."
                if stale == 1
                else "We can put them away where they cost less and nobody can change them, or delete them. A deleted "
                "site can be brought back for 93 days.",
                "Tell us who should decide, and whether you have to keep any records in there.",
            )
        )
    if anyone:
        story = Story(
            "Files open to anyone",
            f"{_upper(said)} {verb(anyone, 'link', 'links')} to your files {verb(anyone, 'opens', 'open')} "
            "without anybody signing in.",
            lambda ink: pictures.drawers(ink, sum(_some(x["Anyone links"]) > 0 for x in shared), sites),
            "Who can open your files",
        )
    elif shared:
        story = Story(
            "Files shared outside",
            f"Files on {len(shared)} of your {sites} sites are shared with people outside.",
            lambda ink: pictures.drawers(ink, len(shared), sites),
            "Who can open your files",
        )
    elif stale:
        story = Story(
            "Sites nobody uses",
            f"{counted(stale, 'site')} {verb(stale, 'has', 'have')}n't been opened for three months.",
            lambda ink: pictures.drawers(ink, stale, sites),
            "What's still being used",
        )
    elif _nothing_in(r, OUT):
        story = Story(
            "Nothing shared outside",
            f"Nothing on your {plural(sites, 'site')} is shared outside.",
            lambda ink: pictures.drawers(ink, 0, sites),
            "Your files stay with you",
        )
        text.append("Nothing on them is shared with anybody outside, and every one of them is in use.")
    else:
        return None
    rows = [(x["Site"], x["Anyone links"], x["Guest links"]) for x in shared]
    table = Table("Which sites", ("Site", "Links anyone can open", "Links for named people"), rows) if rows else None
    figures = [(said, verb(anyone, "link anyone can open", "links anyone can open"), "")] if anyone else []
    figures += [(str(stale), verb(stale, "site nobody uses", "sites nobody uses"), "")] if stale else []
    figures += [(f"{sites:,}", nouns(sites, "site") + " in all", "")] if len(figures) < 2 else []
    return Owner(story, "", text, figures, [], asks, table)


SITES = Paper(
    letter="It shows how much your shared sites hold, how much they're used, and what is shared outside.",
    answer=_sites_answer,
    blocks=(
        Block(
            OUT,
            "Close links open to anyone",
            "Open the site, find the file, then Manage access, and delete the link. The Shared files report lists the "
            "files. To stop new ones, set External file sharing on the site's Settings tab under Active sites in the "
            f"[SharePoint admin centre](sharepoint). [How sharing works]({STOP_SHARING}).",
            short="Anyone links",
            colour="red",
            noun="site",
            name="Site",
            under=("for named people {Guest links}", "for everyone here {Organisation links}"),
            when="Last activity",
            figure="Anyone links",
            only=lambda x: _some(x["Anyone links"]) > 0,
        ),
        Block(
            OUT,
            "Check links for outsiders",
            "Nothing on these opens without a sign-in or a code. Ask each site's owner whether the work has finished, "
            "and remove the people who are done from the file's Manage access.",
            short="Guest links",
            colour="amber",
            noun="site",
            name="Site",
            under=("for everyone here {Organisation links}",),
            when="Last activity",
            figure="Guest links",
            only=lambda x: not _some(x["Anyone links"]),
        ),
        Block(
            "Inactive sites",
            "Archive sites nobody uses",
            "Ask the owner first. Then select the site under Active sites in the [SharePoint admin centre](sharepoint) "
            "and choose Archive or Delete. Deleting a team's site deletes the team and its mailbox too. A deleted site "
            f"[can be restored for 93 days]({ADMIN}restore-deleted-site-collection), the rest of a team for 30.",
            short="Unused sites",
            colour="slate",
            noun="site",
            name="Site",
            under=("Owner", "Type"),
            when="Last activity",
            figure="Storage",
        ),
        Block(
            "All sites",
            how="Its owner, and how much it grew in 30 days.",
            title="Every site",
            name="Site",
            under=("Owner", "{30-day change}"),
            when="Last activity",
            figure="Storage",
            noun="site",
        ),
    ),
    owner=_sites_owner,
)


# -- OneDrive ------------------------------------------------------------------------------------------------------

LEFT = "OneDrives of people who've left"


def _drives_answer(r: Read) -> Answer | None:
    left, every = r.count("Belong to people who've left"), r.count("OneDrives")
    if not left or not every or left > every:
        return None
    rows = r.rows(LEFT)
    gone = sum(str(x["Account"]) == "Deleted" for x in rows)
    bits = [
        Bit("Account deleted", f"{gone:,}", gone, "red"),
        Bit("Account disabled", f"{left - gone:,}", left - gone, "amber"),
        Bit("In use", f"{every - left:,}", every - left, "blue"),
    ]
    say = f"Of {plural(every, 'OneDrive')}. Microsoft deletes one after its account goes, usually 30 days later."
    return Answer(f"{left:,} left behind", say, [b for b in bits if b.amount], ("Belong to people who've left",))


def _drives_owner(r: Read) -> Owner | None:
    left, every = r.count("Belong to people who've left"), r.count("OneDrives")
    outside = r.count("Files shared outside")
    if left is None or not every:
        return None
    rows = r.rows(LEFT)
    gone = [x for x in rows if str(x["Account"]) == "Deleted"]
    text = [
        "Everybody who works for you has a private space for their own files, called OneDrive. It belongs to the "
        "person, so when they leave, their files are easy to forget."
    ]
    asks = []
    if left:
        text.append(
            f"{_start(left, 'of them belongs to somebody who has', 'of them belong to people who have')} left. There "
            "may be customer work in there that nobody else has a copy of."
        )
        if gone:
            whose = _start(len(gone), "of those accounts has", "of those accounts have")
            text.append(
                f"{whose if left > 1 else 'That account has'} already been deleted. Microsoft removes the files too, "
                "usually 30 days after the account goes."
            )
        asks.append(
            Ask(
                "Save what's worth keeping",
                f"We'll give a manager access to the files of the {plural(left, 'person', 'people')} listed, move "
                "what's still needed somewhere the team can reach, and then close the space.",
                "For each name, tell us who should look through the files"
                + (", and please do it this week." if gone else "."),
            )
        )
    if outside:
        text.append(
            f"{counted(outside, 'file')} in somebody's OneDrive {verb(outside, 'is', 'are')} shared outside. Work that "
            "others depend on is safer on a shared site, where it doesn't leave with one person."
        )
        asks.append(
            Ask(
                "Check what people share themselves",
                f"We'll ask whoever shared {verb(outside, 'it', 'them')} whether it's still needed, and close what "
                "isn't.",
                "Nothing for now. We'll come back to you only if something looks wrong.",
            )
        )
    if left:
        story = Story(
            "Leavers' files still here",
            f"{counted(left, 'person')} {verb(left, 'has', 'have')} left, and their files are still here.",
            lambda ink: pictures.boxes(ink, left),
            "When people leave",
        )
    else:
        story = Story(
            "No files left behind",
            f"All {every} personal file spaces belong to somebody who still works here."
            if every > 1
            else "The one personal file space belongs to somebody who still works here.",
            lambda ink: pictures.boxes(ink, 0),
            "Everybody's files have an owner",
        )
        text.append("Every one of yours belongs to somebody who still has an account, so there's nothing to rescue.")
    full = r.rows("All OneDrives")
    if left:
        table = Table(
            "Whose they are",
            ("Person", "Last used", "Files", "Space used"),
            [(x["Person"], x["Last activity"], x["Files"], x["Storage"]) for x in rows],
        )
    else:
        table = Table(
            "Who has the most",
            ("Person", "Last used", "Space used"),
            [(x["Person"], x["Last activity"], x["Storage"]) for x in full],
            "The largest {shown} of {all}.",
        )
    figures = [
        (str(left), verb(left, "person has left files", "people have left files"), "") if left else None,
        (f"{every:,}", verb(every, "personal file space", "personal file spaces"), ""),
    ]
    return Owner(story, "", text, [f for f in figures if f and f[0]], [], asks, table)


DRIVES = Paper(
    letter="It shows whose personal files you keep, how much space they take, and whose belong to people who left.",
    answer=_drives_answer,
    blocks=(
        Block(
            LEFT,
            "Rescue leavers' files",
            "Open the person, then their OneDrive tab in the Microsoft 365 admin centre, and create a link to their "
            "files. Copy what's needed to a shared site before you remove the account: a move keeps [only the latest "
            "version](https://learn.microsoft.com/microsoft-365/identity/remove-former-employee-step-5). Start "
            "with deleted accounts, whose files are [kept for 30 days unless you've changed it]"
            f"({ADMIN}retention-and-deletion).",
            short="Leavers' files",
            colour="red",
            noun="person",
            name="Person",
            under=("Account {Account}", "files {Files}"),
            when="Last activity",
            figure="Storage",
        ),
        Block(
            "Sharing by person",
            "Check what people share",
            "Ask each person what's still needed, then have them remove the rest from the file's Manage access. Move "
            "anything a team relies on to a shared site. The Shared files report names the files.",
            short="Shared from OneDrive",
            colour="amber",
            noun="person",
            name="Person",
            under=(
                "open to anyone {Anyone links}",
                "shared with {People outside}",
                "for everyone here {Organisation-wide}",
            ),
            figure="Shared items",
        ),
        Block(
            "All OneDrives",
            title="Every OneDrive",
            name="Person",
            under=("{Of quota} of its limit", "active files {Active files (30 days)}"),
            when="Last activity",
            figure="Storage",
            ungrouped=True,
        ),
    ),
    owner=_drives_owner,
)


# -- Shared files --------------------------------------------------------------------------------------------------

ANYONE, NAMED, EVERYONE = (
    "Shared with anyone",
    "Shared with people outside the organisation",
    "Shared with the whole organisation",
)


def _shared_answer(r: Read) -> Answer | None:
    anyone, named, everyone = (
        r.count(x) for x in ("Shared with anyone", "Shared with people outside", "Shared organisation-wide")
    )
    if anyone is None or named is None or everyone is None or not anyone + named:
        return None
    bits = [
        Bit("Anyone with the link", f"{anyone:,}", anyone, "red"),
        Bit("Named people outside", f"{named:,}", named, "amber"),
        Bit("Everyone in the organisation", f"{everyone:,}", everyone, "blue"),
    ]
    said = ("Shared with anyone", "Shared with people outside", "Shared organisation-wide")
    if anyone:
        big, say = f"{anyone:,} open to anyone", f"{_items(anyone).capitalize()} with a link that needs no sign-in."
    else:
        big, say = f"{named:,} shared outside", "All with named people. Nothing opens without signing in."
    more = " Something shared in two ways is counted in both." if sum(b.amount > 0 for b in bits) > 1 else ""
    return Answer(big, say + more, [b for b in bits if b.amount], said)


def _shared_owner(r: Read) -> Owner | None:
    anyone, named, everyone = (
        r.count(x) for x in ("Shared with anyone", "Shared with people outside", "Shared organisation-wide")
    )
    forever = r.count("Anyone links with no expiry")
    if anyone is None or named is None or everyone is None:
        return None
    open_, given = r.rows(ANYONE), r.rows(NAMED)
    change = sum("Edit" in str(x["Access"]) for x in open_)
    text, asks = [], []
    if anyone:
        text.append(
            f"{_start(anyone, 'file or folder', 'files and folders')} can be opened by anybody who has the link. They "
            "don't sign in, so nobody can tell who has looked."
        )
        text.append(
            "That's how you'd share a brochure. It's the wrong way to share anything about a customer, a patient or "
            "a member of staff, because a link gets forwarded and keeps working."
        )
        if change:
            text.append(
                f"{counted(change, 'of them')} can be changed or deleted that way too, not only read."
                if anyone > 1
                else "It can be changed or deleted that way too, not only read."
            )
        asks.append(
            Ask(
                "Close links that shouldn't be public",
                "We'll swap each one for a link that only works for the people you choose. Whoever uses it now may ask "
                "for a new one.",
                "Look at the list and tell us which are meant for the public.",
            )
        )
        if forever:
            asks.append(
                Ask(
                    "Give open links an end date",
                    f"{counted(forever, 'link')} will keep working for ever. We can have new ones stop by themselves, "
                    "so nobody has to remember.",
                    "Tell us how long suits you. A month is usual.",
                )
            )
    if named:
        given_to = f"Another {named} {verb(named, 'is', 'are')}" if anyone else None
        text.append(
            f"{given_to or _start(named, 'file or folder is', 'files and folders are')} "
            "shared with named people outside, who have to prove who they are. That's the right way to do it. It's "
            "still worth asking whether each of them needs it today."
        )
        asks.append(
            Ask(
                "Check who outside still needs access",
                "Access stays until somebody removes it, long after a job or a contract has ended.",
                "Tell us who on the list you've finished working with.",
            )
        )
    if anyone:
        story = Story(
            "Files open to anyone",
            f"Anybody with the link can open {_items(anyone)} of yours, without signing in.",
            lambda ink: pictures.sheets(ink, anyone),
            "When a link lets anybody in",
        )
    elif named:
        story = Story(
            "Files shared outside",
            f"{_start(named, 'file or folder of yours is', 'files and folders of yours are')} shared with people "
            "you've chosen outside.",
            lambda ink: pictures.sheets(ink, named),
            "Who you share with",
        )
    elif _nothing_in(r, ANYONE) and _nothing_in(r, NAMED):
        story = Story(
            "Nothing shared outside",
            "None of your files is shared outside.",
            lambda ink: pictures.sheets(ink, 0),
            "Your files stay with you",
        )
        text.append(
            "We looked through your shared files and everybody's own. None can be opened by somebody outside, with or "
            "without signing in."
        )
    else:
        return None
    if everyone:
        text.append(
            f"{_start(everyone, 'file or folder has', 'files and folders have')} a link that works for everybody who "
            "works for you. That's fine for a policy or a rota, but not for pay."
        )
    rows = [(x["File or folder"], _place(x["Location"]), "Anybody with the link") for x in open_]
    rows += [(x["File or folder"], _place(x["Location"]), x["Shared with"]) for x in given]
    table = Table("What's shared, and who with", ("File or folder", "Where", "Who can open it"), rows) if rows else None
    figures = [
        (f"{anyone:,}", "open to anybody with the link", "") if anyone else None,
        (f"{named:,}", "shared with named people outside", ""),
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


SHARED = Paper(
    letter="It shows which of your files and folders are shared, with whom, and which open without signing in.",
    answer=_shared_answer,
    blocks=(
        Block(
            ANYONE,
            "Close links anyone can open",
            "Open the file, choose Manage access and delete the link. If it has to stay public, set it to view only "
            "with an end date. To set an end date on every new one, go to Policies, Sharing in the "
            "[SharePoint admin centre](sharepoint): a shorter limit [also shortens the links there "
            f"are]({OUTSIDE_LIMITS}).",
            short="Open to anyone",
            colour="red",
            name="{File or folder:name}",
            under=("{File or folder:folder}", "{Access} link", "password: {Password}"),
            when="Last modified",
            figure="Expires",
            group="Location",
        ),
        Block(
            NAMED,
            "Check access from outside",
            "Ask whoever runs the site. To remove somebody, open the file, choose Manage access and take them off. "
            "Somebody who only reads it doesn't need to be able to edit.",
            short="People outside",
            colour="amber",
            name="{File or folder:name}",
            under=("Shared with", "{File or folder:folder}", "can edit: {Can edit}"),
            when="Last modified",
            group="Location",
        ),
        Block(
            EVERYONE,
            "Check links for all staff",
            "Once somebody has opened one of these links, search and Copilot can find the file for them. Anything "
            "about pay, health or staff should be shared with named people instead.",
            short="Everyone here",
            colour="blue",
            name="{File or folder:name}",
            under=("{File or folder:folder}", "{Access} link"),
            when="Last modified",
            group="Location",
        ),
    ),
    owner=_shared_owner,
)


# -- Deleted users and groups --------------------------------------------------------------------------------------

USERS_SOON, GROUPS_SOON = "Users deleted for good within 7 days", "Groups deleted for good within 7 days"
RESTORE = "https://learn.microsoft.com/entra/"


def _soon(row: dict) -> bool:
    return str(row["Ends within"]) == "7 days"


def _deleted_answer(r: Read) -> Answer | None:
    users, groups = r.count("Deleted users"), r.count("Deleted groups and teams")
    if users is None or groups is None or not users + groups:
        return None
    soon = (r.count(USERS_SOON) or 0) + (r.count(GROUPS_SOON) or 0)
    bits = [
        Bit("Users, 7 days or less", str(r.count(USERS_SOON) or 0), r.count(USERS_SOON) or 0, "red"),
        Bit("Teams and groups, 7 days or less", str(r.count(GROUPS_SOON) or 0), r.count(GROUPS_SOON) or 0, "amber"),
        Bit("More than 7 days left", str(users + groups - soon), users + groups - soon, "slate"),
    ]
    big = f"{soon:,} going this week" if soon else f"{users + groups:,} can be brought back"
    say = f"Of {plural(users + groups, 'deleted user, team or group', 'deleted users, teams and groups')}. Microsoft "
    say += "keeps each for 30 days, and then nobody can bring it back."
    return Answer(big, say, [b for b in bits if b.amount], (USERS_SOON, GROUPS_SOON))


def _deleted_owner(r: Read) -> Owner | None:
    users, groups = r.count("Deleted users"), r.count("Deleted groups and teams")
    if users is None or groups is None:
        return None
    people, teams = r.rows("Deleted users"), r.rows("Deleted teams and groups")
    soon = [x for x in (*people, *teams) if _soon(x)]
    every = users + groups
    rows = sorted((*people, *teams), key=lambda x: _some(x["Days left"]))
    table = Table(
        "What can still come back",
        ("Name", "What it was", "Gone for good on"),
        [
            (x["Name"], x.get("Kind") or ("Guest" if str(x["Type"]) == "Guest" else "Person"), x["Deleted for good on"])
            for x in rows
        ],
    )
    said = " and ".join(
        s
        for s in (
            plural(users, "person", "people") if users else "",
            plural(groups, "team or group", "teams and groups") if groups else "",
        )
        if s
    )
    if not every:
        return Owner(
            Story(
                "Nothing deleted lately",
                "Nobody's account and no team has been deleted in the last 30 days.",
                lambda ink: pictures.hourglasses(ink, 0, 5),
                "Nothing to bring back",
            ),
            "",
            [
                "When a person or a team is deleted, Microsoft keeps it for 30 days in case it was a mistake. After "
                "that, the mail and files that went with it are gone.",
                "There's nothing in there at the moment, so there's nothing to check.",
            ],
        )
    text = [
        "When a person or a team is deleted, Microsoft keeps it for 30 days in case it was a mistake. Until then we "
        "can bring it back with its mail and files. After that nobody can, and neither can Microsoft.",
        f"In the last 30 days {said} {verb(every, 'was', 'were')} deleted.",
    ]
    asks = []
    if soon:
        text.append(
            f"{_start(len(soon), 'of those goes', 'of those go')} for good within a week."
            if every > 1
            else "It goes for good within a week."
        )
        story = Story(
            f"{number(len(soon))} gone after this week",
            f"{_start(len(soon), 'deleted account or team', 'deleted accounts and teams')} can't be brought back after "
            "this week.",
            lambda ink: pictures.hourglasses(ink, len(soon), every),
            "What goes for good",
        )
        asks.append(
            Ask(
                "Tell us if any of these was a mistake",
                "Bringing one back takes us a few minutes now. In a week it can't be done at all.",
                "Read the list. If you want something back, or aren't sure, reply before its date.",
            )
        )
    else:
        story = Story(
            "Deletions we can undo",
            f"{_upper(said)} {verb(every, 'was', 'were')} deleted lately, and can still come back.",
            lambda ink: pictures.hourglasses(ink, 0, every),
            "What was deleted",
        )
        text.append("None of them goes for good in the next week, so there's time to look.")
        asks.append(
            Ask(
                "Tell us if any of these was a mistake",
                "Until its date we can bring any of them back as it was.",
                "Read the list. If everything on it was meant, you needn't do anything.",
            )
        )
    figures = [(str(len(soon)), "going for good this week", "")] if soon else []
    figures += [(str(every), "deleted in the last 30 days", "")]
    return Owner(story, "", text, figures, [], asks, table)


DELETED = Paper(
    letter="It shows which people, teams and groups were deleted lately, and how long each can still be brought back.",
    answer=_deleted_answer,
    blocks=(
        Block(
            "Deleted users",
            "Check the deleted users",
            "Ask their manager. To bring one back, open [Users](people), then Deleted users, and "
            "choose Restore user. Their licence comes back too, "
            f"[even if you have none spare]({RESTORE}fundamentals/users-restore), so check your count afterwards.",
            short="Deleted users",
            colour="red",
            noun="user",
            name="Name",
            under=("Sign-in name", "Department", "Licences it held"),
            when="Deleted for good on",
            figure="Days left",
            ungrouped=True,
        ),
        Block(
            "Deleted teams and groups",
            "Check the deleted teams",
            "Ask its owner. To bring one back, open [Groups](groups), then Deleted groups, and choose "
            f"Restore group. Its files and chats [can take a day to return]({RESTORE}identity/users/"
            "groups-restore-deleted).",
            short="Deleted teams",
            colour="amber",
            noun="team or group",
            name="Name",
            under=("Kind", "Email"),
            when="Deleted for good on",
            figure="Days left",
            ungrouped=True,
        ),
    ),
    owner=_deleted_owner,
)


# -- Site access ---------------------------------------------------------------------------------------------------

NEEDING, REACH = "Sites needing an owner", "Guests and the sites they can reach"
PERMISSIONS = (("Its permissions", "permissions"),)


def _is_everyone(row: dict) -> bool:
    return str(row["Who"]).startswith("Everyone")


def _access_answer(r: Read) -> Answer | None:
    none, one, sites = (r.count(x) for x in ("Sites with no owner", "One owner only", "Sites"))
    if none is None or one is None or not sites or not none + one:
        return None
    foot = next((t.foot for t in r.report.tiles if t.label == "Sites"), "")
    unknown = int(found[1]) if (found := re.search(r"unknown for (\d+)", foot)) else 0
    rest = sites - none - one - unknown
    if rest < 0:
        return None
    bits = [
        Bit("No owner", f"{none:,}", none, "red"),
        Bit("One owner", f"{one:,}", one, "amber"),
        Bit("Not known", f"{unknown:,}", unknown, "slate"),
        Bit("Two owners or more", f"{rest:,}", rest, "blue"),
    ]
    say = f"Of {plural(sites, 'site')}. Nobody can approve access without an owner, and one is easily lost."
    return Answer(
        f"{none + one:,} {verb(none + one, 'needs', 'need')} an owner",
        say,
        [b for b in bits if b.amount],
        ("Sites with no owner", "One owner only", "Sites"),
    )


def _access_owner(r: Read) -> Owner | None:
    none, one, sites, guests, open_ = (
        r.count(x)
        for x in (
            "Sites with no owner",
            "One owner only",
            "Sites",
            "Guests with access",
            "Open to everyone in the organisation",
        )
    )
    if none is None or one is None or not sites or guests is None:
        return None
    needing, reach = r.rows(NEEDING), r.rows(REACH)
    text = [
        f"Your shared files are kept on {plural(sites, 'site')}. Each needs somebody in charge: a person who knows "
        "what's in it and says who may open it."
    ]
    asks = []
    if none:
        text.append(
            f"{_start(none, 'site has', 'sites have')} nobody. Usually whoever ran it has left. New people can't be "
            "let in, and old ones are never taken out."
        )
    if one:
        text.append(
            f"{_start(one, 'other has' if none else 'site has', 'others have' if none else 'sites have')} one person. "
            "That works until they're ill, or they leave."
        )
    if none or one:
        asks.append(
            Ask(
                "Put two people in charge of each site",
                "It takes us a few minutes a site, and nothing changes for anybody who uses it.",
                "Give us two names for each site on the list. They need to know the work, not computers.",
            )
        )
    if guests:
        text.append(
            f"{_start(guests, 'person', 'people')} from outside can open files on your sites. That's often right, but "
            "nobody is told when their work ends."
        )
        asks.append(
            Ask(
                "Check the visitors",
                f"{_start(guests, 'person', 'people')} from outside {verb(guests, 'keeps', 'keep')} access until "
                "somebody takes it away.",
                f"Tell us whether you still work with {' and '.join(str(x['Guest']) for x in reach)}."
                if 0 < len(reach) <= 2
                else "We'll send you their names. Tell us who you've finished working with.",
            )
        )
    if open_:
        asks.append(
            Ask(
                f"Check the {verb(open_, 'site', 'sites')} open to all staff",
                "Everybody who works for you can open what's there. It's right for news and policies, and wrong for "
                "pay or anything about one person.",
                "Tell us if that isn't what you want.",
            )
        )
    if none:
        story = Story(
            "Nobody in charge",
            f"{_start(none, 'of your sites has', 'of your sites have')} nobody to look after it."
            if none == 1
            else f"{number(none)} of your {sites} sites have nobody to look after them.",
            lambda ink: pictures.hooks(ink, none, sites),
            "Who's in charge",
        )
    elif one:
        story = Story(
            "Only one person in charge",
            f"{_start(one, 'of your sites depends', 'of your sites depend')} on a single person.",
            lambda ink: pictures.hooks(ink, one, sites),
            "Who's in charge",
        )
    elif not re.search("unknown", " ".join(t.foot for t in r.report.tiles)):
        story = Story(
            "Every site has owners",
            "Every one of your sites has at least two people in charge.",
            lambda ink: pictures.hooks(ink, 0, sites),
            "Who's in charge",
        )
    else:
        return None
    if needing:
        table = Table(
            "Sites that need somebody",
            ("Site", "In charge now", "Last used"),
            [(x["Site"], x["Owners"] if not blank(x["Owners"]) else "Nobody", x["Last activity"]) for x in needing],
        )
    elif reach:
        table = Table(
            "Who from outside can get in",
            ("Person", "Which sites"),
            [(x["Guest"], x["Which sites"]) for x in reach],
        )
    else:
        table = None
    figures = [
        (f"{none:,}", verb(none, "site with nobody in charge", "sites with nobody in charge"), "") if none else None,
        (f"{one:,}", verb(one, "site with one person in charge", "sites with one person in charge"), "")
        if one
        else None,
        (f"{guests:,}", verb(guests, "person from outside with access", "people from outside with access"), ""),
    ]
    return Owner(story, "", text, [f for f in figures if f][:2], [], asks, table)


ACCESS = Paper(
    letter="It shows who looks after each of your shared sites, and who can get in.",
    answer=_access_answer,
    where=Where(
        "Who can access each site",
        "Site",
        plain=(("Members", "Members"), ("Everyone in the organisation", "Open to all staff")),
        shaded=(("Guests", "Guests", "amber", "permissions"),),
        title="Every site",
    ),
    blocks=(
        Block(
            NEEDING,
            "Give every site two owners",
            "Ask who runs the work the site is for. In the [SharePoint admin centre](sharepoint), select it under "
            f"Active sites, then [Membership, and add them]({OWNERS}). For a team's site this makes them owners of the "
            "team too.",
            short="Owners",
            colour="red",
            noun="site",
            name="Site",
            under=("Problem", "now {Owners}", "Type"),
            when="Last activity",
            ungrouped=True,
        ),
        Block(
            REACH,
            "Check guests' access",
            "Ask the site's owner whether each one is still needed. How they got in says where to remove them: from "
            "the group in [Microsoft Entra](groups), or on the site under Site permissions.",
            short="Guests",
            colour="amber",
            noun="guest",
            name="Guest",
            under=("Which sites", "How"),
            figure="Sites",
        ),
        Block(
            "Access by site",
            "Check what all staff can open",
            "Open the site, then Site permissions, and take Everyone out of the group named here if it holds anything "
            "about pay, health or staff. Copilot and search find these files for everybody.",
            short="Open to all staff",
            colour="blue",
            noun="site",
            name="Site",
            under=("Who", "How"),
            figure="Can",
            only=_is_everyone,
        ),
        Block(
            "Access by site",
            how="The Site permissions report says who is in each site's own owners, members and visitors groups.",
            title="Teams, groups and people with access",
            short="Who can open what",
            name="Who",
            under=("How",),
            figure="Can",
            group="Site",
            opens=PERMISSIONS,
            only=lambda x: not _is_everyone(x) and not str(x["How"]).startswith("Site "),
        ),
        Block(
            "Site administrators",
            how="They have full control of everything on the site. Usually IT staff, so ask about anybody else.",
            name="Person or group",
            under=("Which sites",),
            figure="Sites",
            ungrouped=True,
        ),
    ),
    beside=("Who can access each site",),
    owner=_access_owner,
)


# -- Site permissions ----------------------------------------------------------------------------------------------

EACH, OWN = "Who has access to each site", "Lists and libraries with their own permissions"
_outside = _yes("Outside the organisation")


def _guest_owner(row: dict) -> bool:
    return _outside(row) and str(row["Role on the site"]) == "Owners"


def _guest_only(row: dict) -> bool:
    return _outside(row) and str(row["Role on the site"]) != "Owners"


def _permissions_answer(r: Read) -> Answer | None:
    guests, owners, open_ = (
        r.count(x) for x in ("Guests in any group", "Guests in an owners group", "Sites open to everyone")
    )
    if guests is None or owners is None or not guests or owners > guests:
        return None
    bits = [
        Bit("With full control", f"{owners:,}", owners, "red"),
        Bit("In another group", f"{guests - owners:,}", guests - owners, "amber"),
    ]
    say = "In your sites' own groups. "
    say += "One with full control can delete anything and let other people in." if owners else "None has full control."
    return Answer(
        plural(guests, "guest"),
        say,
        [b for b in bits if b.amount],
        ("Guests in any group", "Guests in an owners group"),
    )


def _permissions_owner(r: Read) -> Owner | None:
    guests, owners, open_, sites = (
        r.count(x) for x in ("Guests in any group", "Guests in an owners group", "Sites open to everyone", "Sites")
    )
    own, own_said = _least(r, OWN)
    if guests is None or owners is None or open_ is None or not sites:
        return None
    people = [x for x in r.rows("Access by person") if _outside(x)]
    text = [
        "Every site has a list of who can read it, who can change things, and who is in charge. We read those lists "
        f"for {verb(sites, 'your one site', f'all {sites} of your sites')}."
    ]
    asks = []
    if owners:
        text.append(
            f"{_start(owners, 'person', 'people')} from outside {verb(owners, 'is', 'are')} in charge of one of them. "
            f"{verb(owners, 'That person', 'Any of them')} can delete everything there, or let in anybody they like."
        )
        asks.append(
            Ask(
                "Take visitors out of charge",
                "They can keep reading and changing files if they need to. They just can't delete the site or let "
                "other people in.",
                "Nothing, unless an outside firm runs a site for you on purpose. If so, tell us which.",
            )
        )
    if guests > owners:
        more = guests - owners
        text.append(
            f"{_start(more, 'other person' if owners else 'person', 'other people' if owners else 'people')} from "
            f"outside {verb(more, 'has', 'have')} everyday access."
        )
    if guests:
        asks.append(
            Ask(
                "Check each visitor is still needed",
                "Access lasts until somebody takes it away, so it often outlives the work.",
                "Look at the list and tell us who you've finished working with.",
            )
        )
    else:
        text.append("Nobody from outside is on any of them.")
    if own:
        text.append(
            f"{_upper(own_said) if own > 9 or own_said[0] == 'a' else number(own)} "
            f"{verb(own, 'folder or list has', 'folders and lists have')} rules of {verb(own, 'its', 'their')} own. "
            "That's often done once for a good reason, then forgotten."
        )
        asks.append(
            Ask(
                "Tidy up the exceptions",
                f"{verb(own, 'One place doesn', 'Some places don')}'t follow the rules of the site "
                f"{verb(own, 'it is', 'they are')} on, so nobody can say at a glance who gets in.",
                "Tell us which should stay private, such as pay.",
            )
        )
    if owners:
        story = Story(
            "An outsider runs a site" if owners == 1 else "Outsiders run your sites",
            f"{_start(owners, 'person from outside runs', 'people from outside run')} one of your sites.",
            lambda ink: pictures.badges(ink, owners),
            "Who runs your sites",
        )
    elif guests:
        story = Story(
            "Outsiders on your sites",
            f"{_start(guests, 'person from outside is', 'people from outside are')} on your sites' lists.",
            lambda ink: pictures.badges(ink, guests),
            "Who's on the list",
        )
    elif not re.search("couldn't be read|stopped before", " ".join(r.report.notes)):
        story = Story(
            "No outsiders on your sites",
            "Nobody from outside is on the list for any of your sites.",
            lambda ink: pictures.badges(ink, 0),
            "Who's on the list",
        )
    else:
        return None
    if open_:
        text.append(
            f"{_start(open_, 'site is', 'sites are')} open to everybody who works for you. Check nothing private is "
            "there."
        )
    role = {"Owners": "In charge", "Members": "Can change files", "Visitors": "Can read"}
    table = None
    if people:
        table = Table(
            "Who from outside",
            ("Person", "What they can do", "Where"),
            [(x["Person"], role.get(str(x["Highest role"]), str(x["Highest role"])), x["Which sites"]) for x in people],
        )
    figures = [
        (f"{owners:,}", verb(owners, "visitor in charge", "visitors in charge"), "") if owners else None,
        (f"{guests:,}", verb(guests, "person from outside", "people from outside"), ""),
        (f"{sites:,}", verb(sites, "site read", "sites read"), "") if not owners else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks[:3], table)


SITE_PERMISSIONS = Paper(
    letter="It shows who runs each of your shared sites, who can change things there, and who is from outside.",
    answer=_permissions_answer,
    figures=("Guests in any group", "Guests in an owners group", "Sites open to everyone", OWN),
    blocks=(
        Block(
            EACH,
            "Take guests out of charge",
            "Open the site's permissions, then the group named here, and remove them. If they still work there, add "
            "them to the members group. If they came in through a team, remove them from [its group](groups).",
            short="Guests in charge",
            colour="red",
            noun="guest",
            name="Who",
            under=("SharePoint group", "Type"),
            group="Site",
            opens=PERMISSIONS,
            only=_guest_owner,
        ),
        Block(
            EACH,
            "Check the other guests",
            "Ask the site's owner. Remove the ones who are done from the group named here.",
            short="Other guests",
            colour="amber",
            noun="guest",
            name="Who",
            under=("SharePoint group", "Type"),
            figure="Role on the site",
            group="Site",
            opens=PERMISSIONS,
            only=_guest_only,
        ),
        Block(
            EACH,
            "Check sites open to all staff",
            "Everybody in the organisation gets in through the group named here, and search and Copilot show them "
            "what's inside. Take Everyone out of it if the site holds anything private.",
            short="Open to everyone",
            colour="blue",
            noun="site",
            name="Site",
            under=("Who", "SharePoint group"),
            figure="Role on the site",
            only=lambda x: _is_everyone(x) and not _outside(x),
        ),
        Block(
            OWN,
            "Check separate permissions",
            "Open it, then its settings, then Permissions for this library. If there's no reason any more, choose "
            "Delete unique permissions. That [takes away anybody who was only let in here]"
            f"({ADMIN}manage-permission-scope), so write down who they are first.",
            short="Own permissions",
            colour="slate",
            noun="place",
            name="List or library",
            under=("Site", "Type"),
            figure="Items",
            ungrouped=True,
        ),
        Block(
            "Subsites with their own permissions",
            how="These don't follow the site they're under, so check who can open them.",
            short="Subsites",
            name="Subsite",
            under=("Site",),
        ),
        Block(
            EACH,
            how="Owners normally have full control, members can edit and visitors can read.",
            title="Who else has access",
            short="Everyone else",
            name="Who",
            under=("SharePoint group", "Type"),
            figure="Role on the site",
            group="Site",
            opens=PERMISSIONS,
            only=lambda x: not _outside(x) and not _is_everyone(x),
        ),
    ),
    beside=("SharePoint groups", "Access by person"),
    owner=_permissions_owner,
)


# -- File and folder permissions -----------------------------------------------------------------------------------

EXPIRING, WHO_CAN = "Links expiring", "Who can access what"
_expired = _is("Status", "Expired")


def _files_answer(r: Read) -> Answer | None:
    outside, files = r.count("People outside with access"), r.count("Files and folders with their own permissions")
    if not outside or files is None:
        return None
    rows = [x for x in r.rows("Access by person") if str(x["Type"]).startswith("Guest")]
    if len(rows) != outside:
        return None
    edit = sum(_some(x["Of them, can edit"]) > 0 for x in rows)
    bits = [
        Bit("Can change files", f"{edit:,}", edit, "red"),
        Bit("Can only read them", f"{outside - edit:,}", outside - edit, "amber"),
    ]
    return Answer(
        f"{plural(outside, 'person', 'people')} outside",
        f"With access to some of the {_items(files)} shared beyond their own site.",
        [b for b in bits if b.amount],
        ("People outside with access",),
    )


def _files_owner(r: Read) -> Owner | None:
    files, outside, new, past, soon = (
        r.count(x)
        for x in (
            "Files and folders with their own permissions",
            "People outside with access",
            "Newly shared in 30 days",
            "Links past their expiry",
            "Expiring in 30 days",
        )
    )
    if files is None or outside is None or new is None or r.report.notice:
        return None
    text, asks = [], []
    if files:
        text.append(
            "Most files can only be opened by the team they belong to. "
            f"{_start(files, 'file or folder is', 'files and folders are')} different, because somebody shared "
            f"{verb(files, 'it', 'them')} with someone else."
        )
    if outside:
        text.append(
            f"{_start(outside, 'person', 'people')} outside can open some of {verb(files, 'it', 'them')}. We can say "
            "who they are, what they can open and who let them in. What we can't say is whether they still should."
        )
        asks.append(
            Ask(
                "Check the people outside",
                "Sharing takes seconds and nobody remembers to undo it. This is the list to go through.",
                "Tell us who you've finished working with. We'll do the rest.",
            )
        )
    if new:
        text.append(f"{_start(new, 'was', 'were')} shared in the last 30 days, so somebody will still remember why.")
    if soon:
        asks.append(
            Ask(
                f"Decide on the {verb(soon, 'link', 'links')} about to end",
                f"{_start(soon, 'link stops', 'links stop')} working in the next 30 days, and whoever uses "
                f"{verb(soon, 'it', 'them')} will be locked out.",
                "Nothing if the work is done. Otherwise tell us how much longer you need.",
            )
        )
    if outside:
        story = Story(
            f"{number(outside)} outsiders with access" if outside != 1 else "One outsider with access",
            f"{_start(outside, 'person', 'people')} from outside can open some of your files.",
            lambda ink: pictures.visitors(ink, outside),
            "Who can open what",
        )
    elif files:
        story = Story(
            "Nothing shared outside",
            f"{_start(files, 'file or folder is', 'files and folders are')} shared, and all of it stays with your own "
            "people.",
            lambda ink: pictures.visitors(ink, 0),
            "Who can open what",
        )
        text.append("Nobody outside can open any of it.")
    else:
        return None
    rows = []
    for x in r.rows("Access by person"):
        if str(x["Type"]).startswith("Guest"):
            can = "Can change files" if _some(x["Of them, can edit"]) else "Can read files"
            rows.append((x["Person or group"], f"{x['Files and folders']}", can, _places(x["Where"])))
    table = Table("Who they are", ("Person", "Files and folders", "What they can do", "Where"), rows) if rows else None
    figures = [
        (f"{outside:,}", verb(outside, "person outside", "people outside"), "") if outside else None,
        (f"{files:,}", verb(files, "file or folder shared", "files and folders shared"), ""),
        (f"{new:,}", "of them in the last 30 days", "") if not outside else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


FILES = Paper(
    letter="It shows which files and folders are shared beyond their own team, and who can open or change them.",
    answer=_files_answer,
    where=Where(
        "Access by person",
        "Person or group",
        plain=(("Type", "Who they are"),),
        shaded=(
            ("Files and folders", "Can open", "blue", WHO_CAN),
            ("Of them, can edit", "Can edit", "amber", WHO_CAN),
        ),
        title="Who has access, people outside first",
        most=6,
    ),
    blocks=(
        Block(
            WHO_CAN,
            "Check access from outside",
            "Ask whoever shared it. To end it, open the file, choose Manage access and remove the person or the link. "
            "Links that anyone can use are here too, and should go first.",
            short="People outside",
            colour="red",
            noun="entry",
            name="{File or folder:name}",
            under=("Who", "shared by {Shared by}", "{File or folder:folder}"),
            when="Shared on",
            figure="Can",
            group="Location",
            only=_yes("Outside"),
        ),
        Block(
            EXPIRING,
            "Renew links about to end",
            "Ask whoever uses it whether the work is done. If not, open the file, choose Manage access and set a later "
            "date on the link. Otherwise leave it, and it stops by itself.",
            short="Ending soon",
            colour="amber",
            noun="link",
            name="{File or folder:name}",
            under=("Who", "{Can} access", "Location"),
            when="Expires",
            figure="Days left",
            only=lambda x: not _expired(x),
        ),
        Block(
            EXPIRING,
            "Clear away ended links",
            "These open nothing now, but still show on the file and make it look shared. Open the file, choose Manage "
            "access and delete them.",
            short="Ended",
            colour="slate",
            noun="link",
            name="{File or folder:name}",
            under=("Who", "Location"),
            when="Expires",
            only=_expired,
        ),
        Block(
            "Newly shared",
            how="By Microsoft's sharing date, or when we first saw it.",
            title="Shared in the last 30 days",
            short="Newly shared",
            name="{File or folder:name}",
            under=("Shared with", "by {Shared by}", "Location"),
            when="Shared on",
            ungrouped=True,
        ),
        Block(
            WHO_CAN,
            how="Direct means they were given access to the file itself.",
            title="What people here can open",
            short="People here",
            name="{File or folder:name}",
            under=("Who", "How", "shared by {Shared by}"),
            when="Shared on",
            figure="Can",
            group="Location",
            only=lambda x: not _yes("Outside")(x),
        ),
    ),
    beside=("Files and folders", "Access by person"),
    owner=_files_owner,
)


# -- Teams ---------------------------------------------------------------------------------------------------------

QUIET, CHANNELS, CHANGE = "Inactive teams", "Private and shared channels", "What members and guests can change"
UPLOADED = _is("Source", "Custom upload")


def _guests_change(row: dict) -> bool:
    return _yes("Guests add channels")(row) or _yes("Guests delete channels")(row)


def _teams_answer(r: Read) -> Answer | None:
    teams, quiet, archived = (r.count(x) for x in ("Teams", QUIET, "Archived teams"))
    if not teams or not quiet or archived is None or quiet + archived > teams:
        return None
    rest = teams - quiet - archived
    bits = [
        Bit("Inactive", f"{quiet:,}", quiet, "amber"),
        Bit("Archived", f"{archived:,}", archived, "slate"),
        Bit("In use or new", f"{rest:,}", rest, "blue"),
    ]
    return Answer(
        f"{quiet:,} of {teams:,} not used",
        "Nothing in Teams or its site for 90 days.",
        [b for b in bits if b.amount],
        ("Teams", QUIET, "Archived teams"),
    )


def _teams_owner(r: Read) -> Owner | None:
    teams, quiet, guests, uploaded = (
        r.count(x) for x in ("Teams", QUIET, "Guests and outsiders in channels", "Custom uploaded apps")
    )
    if not teams or quiet is None:
        return None
    rows = r.rows(QUIET)
    text = [
        f"You have {plural(teams, 'team')} in Microsoft Teams. Each is a place to talk, meet and keep files together."
    ]
    asks = []
    if quiet:
        text.append(
            f"{_start(quiet, 'of them has', 'of them have')} been quiet for three months or more: "
            "nobody has written, met or opened a file there. An old team isn't "
            "dangerous by itself, but its files stay open to everybody who was ever in it, and it clutters the list "
            "people pick from."
        )
        asks.append(
            Ask(
                "Close the teams nobody uses",
                "We'd archive them. Everything in them can still be read, nobody can change it, and we can open one "
                "again at any time.",
                "Tell us which on the list you still need.",
            )
        )
    if guests:
        text.append(
            f"{_start(guests, 'person', 'people')} from outside {verb(guests, 'is', 'are')} in your private or shared "
            "conversations."
        )
        asks.append(
            Ask(
                "Check who from outside is in the room",
                "They see what's said and the files that go with it.",
                "Tell us if any of that work has ended.",
            )
        )
    if uploaded:
        text.append(
            f"{_start(uploaded, 'add-on was', 'add-ons were')} put in by hand, without the checks Microsoft makes on "
            "the ones in its shop."
        )
        names = {str(x["App"]) for x in r.rows("Apps in teams") if UPLOADED(x)}
        asks.append(
            Ask(
                "Find out where the add-ons came from" if uploaded > 1 else "Find out where the add-on came from",
                "It may be something you had made. If nobody knows, we'd take it out.",
                f"Tell us if you know what {' and '.join(sorted(names))} {verb(len(names), 'is', 'are')}."
                if 0 < len(names) <= 2
                else "Tell us if you've had any made for you.",
            )
        )
    if quiet:
        story = Story(
            f"{number(quiet)} teams nobody uses" if quiet != 1 else "A team nobody uses",
            f"Nobody has used {quiet} of your {teams} teams for three months."
            if teams > 1
            else "Nobody has used your team for three months.",
            lambda ink: pictures.rooms(ink, quiet, teams),
            "Teams nobody uses",
        )
    else:
        story = Story(
            "Every team is used" if teams > 1 else "Your team is used",
            f"Nobody has left a team behind: none of your {teams} has been quiet for three months."
            if teams > 1
            else "Your team is in use.",
            lambda ink: pictures.rooms(ink, 0, teams),
            "Where people work together",
        )
        text.append("None has been quiet for three months, so there's nothing to tidy away.")
    table = None
    if rows:
        table = Table(
            "The quiet ones",
            ("Team", "Last used", "Set up"),
            [(x["Team"], x["Last activity"], x["Created"]) for x in rows],
        )
    figures = [
        (f"{quiet:,} of {teams:,}", "teams nobody uses", "") if quiet else (f"{teams:,}", nouns(teams, "team"), ""),
        (f"{guests:,}", verb(guests, "person from outside", "people from outside"), "") if guests else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


TEAMS_LEARN = "https://learn.microsoft.com/microsoftteams/"
TEAMS = Paper(
    letter="It shows which of your teams are used, who from outside is in them, and which apps have been added.",
    answer=_teams_answer,
    blocks=(
        Block(
            "Apps in teams",
            "Check uploaded apps",
            "Ask the team's owner what it is and who made it. If nobody knows, remove it in the team under Manage "
            "team, Apps. To stop more, [turn off Upload custom "
            f"apps]({TEAMS_LEARN}teams-custom-app-policies-and-settings) in the Teams admin centre, under Teams apps, "
            "Setup policies.",
            short="Uploaded apps",
            colour="red",
            noun="app",
            name="App",
            under=("Team", "version {Version}"),
            only=UPLOADED,
        ),
        Block(
            "Guests and people from other organisations",
            "Check outsiders in channels",
            "Ask the channel's owner whether each is still needed. Remove them in Teams, from the channel's Manage "
            "channel, Members.",
            short="People outside",
            colour="amber",
            noun="person",
            name="Person",
            under=("Email", "Channel", "Who"),
            group="Team",
        ),
        Block(
            QUIET,
            "Archive the teams nobody uses",
            "Ask the owner first. In the Teams admin centre, open Teams, Manage teams, select it and choose Archive. "
            "Tick the box that makes its SharePoint site read-only too. [It can be undone]"
            f"({TEAMS_LEARN}archive-or-delete-a-team).",
            short="Unused teams",
            colour="amber",
            noun="team",
            name="Team",
            under=("Privacy", "channels {Channels}", "last used: {Last activity}", "site: {Site last used}"),
            when="Created",
            ungrouped=True,
        ),
        Block(
            CHANNELS,
            "Give these channels an owner",
            "Nobody can add or remove people without one. In the Teams admin centre, open the team, then Channels, and "
            "add an owner to the channel.",
            short="No owner",
            colour="slate",
            noun="channel",
            name="Channel",
            under=("Team", "Type", "members {Members}"),
            when="Created",
            only=lambda x: str(x["Owners"]) == "0",
        ),
        Block(
            CHANGE,
            "Stop guests changing channels",
            "In Teams, open the team's Manage team, then Settings, Guest permissions, and clear both boxes.",
            short="Guests' rights",
            colour="slate",
            noun="team",
            name="Team",
            under=("can add channels: {Guests add channels}", "can delete them: {Guests delete channels}"),
            only=_guests_change,
        ),
        Block(
            CHANNELS,
            how="Shared channels can hold people from other organisations, who never show up as guests.",
            title="Private and shared channels",
            short="Channels",
            name="Channel",
            under=(
                "Team",
                "Type",
                "owners {Owners}",
                "guests {Guests}",
                "from other organisations {From other organisations}",
            ),
            when="Created",
            figure="Members",
            only=lambda x: str(x["Owners"]) != "0",
        ),
        Block(
            "Every team",
            how="People from outside are counted in private and shared channels only.",
            name="Team",
            under=("Privacy", "channels {Channels}", "apps {Apps}", "active people {Active people (90 days)}"),
            when="Last activity",
            ungrouped=True,
        ),
        Block(
            "Apps in teams",
            how="From the Teams store, or approved by your organisation.",
            title="Other apps in teams",
            short="Other apps",
            name="App",
            under=("Team", "Source", "version {Version}"),
            only=lambda x: not UPLOADED(x),
        ),
    ),
    owner=_teams_owner,
)


# -- Files and mailbox access --------------------------------------------------------------------------------------

ATTENTION, MOST = "Needs attention", "Who did most"
LEARN = "https://learn.microsoft.com/"


def _why(row: dict) -> str:
    """What kind of thing the audit log found."""
    why = str(row["Why it matters"])
    if str(row["What"]) == "Mass delete":
        return "deleted"
    if why == ANYONE_LINK:
        return "link"
    if why in (FORWARDING_SET, RULE_FORWARDS_MAIL, RULE_DELETES_MAIL, RULE_HIDES_MAIL):
        return "mail"
    return "opened" if why in (ADMIN_OPENED, MAILBOX_EXPORT) else "other"


def _because(kind: str):
    return lambda row: _why(row) == kind


FOUND = (  # a kind, its words in the answer, its colour, and its words in an owner's list
    ("mail", "Mail sent on or hidden", "critical", "Mail redirected or hidden"),
    ("deleted", "Many files deleted", "red", "Many files deleted"),
    ("opened", "Mailbox opened or copied", "amber", "Mailbox opened"),
    ("link", "Open links made", "blue", "Open link made"),
    ("other", "Something else", "slate", "Something else"),
)


def _log_answer(r: Read) -> Answer | None:
    s, rows = r.section(ATTENTION), r.rows(ATTENTION)
    if not rows or s.matched or s.cut:
        return None
    n = Counter(map(_why, rows))
    bits = [Bit(words, f"{n[kind]:,}", n[kind], colour) for kind, words, colour, *_ in FOUND if n[kind]]
    since = f" since {found[1]}" if (found := re.search(r"since (\d+ \w+ \d+)", s.intro)) else ""
    return Answer(f"{len(rows):,} to ask about", f"Found in the audit log{since}. Most have an innocent reason.", bits)


def _log_owner(r: Read) -> Owner | None:
    s, rows = r.section(ATTENTION), r.rows(ATTENTION)
    deleted, opened = r.count("Files deleted"), r.count("Mailboxes opened by others")
    if s is None or s.matched or s.cut or deleted is None or opened is None:
        return None
    since = f"since {found[1]}" if (found := re.search(r"since (\d+ \w+ \d+)", s.intro)) else "lately"
    n = Counter(map(_why, rows))
    text = [
        "Microsoft keeps a diary of who deletes, shares and opens things in your company. We read it for the few "
        "entries that can mean trouble. We never see what's in a file or a message."
    ]
    asks = []
    if n["mail"]:
        text.append(
            "Some mail is being sent on, or moved out of sight, by a rule. People set these up for good reasons. So "
            "does somebody who has got into a mailbox, because it lets them read along without being seen."
        )
        asks.append(
            Ask(
                "Check the mail that's being redirected",
                f"{_start(n['mail'], 'change does', 'changes do')} this. We'll ask the people concerned, by phone "
                "rather than by email.",
                "Tell us if you asked for any of them.",
            )
        )
    if n["deleted"]:
        text.append(
            "A lot of files were deleted in a short time. It's usually a tidy-up. If it wasn't, a whole library can be "
            "put back as it was, but only for 30 days."
        )
        who = [str(x["Who"]) for x in rows if _why(x) == "deleted"]
        asks.append(
            Ask(
                "Ask whether the files were meant to go",
                "We can bring them back if we hear soon. After a month it gets much harder.",
                f"Ask {who[0]} what they were clearing out." if len(set(who)) == 1 else "Ask the people on the list.",
            )
        )
    if n["opened"]:
        text.append(
            "Somebody with admin rights opened or copied another person's mailbox. There should be a reason for it."
        )
        asks.append(
            Ask(
                "Confirm why a mailbox was opened",
                "It's right when somebody is ill or has left. It should never be a surprise.",
                "Tell us if you knew about it.",
            )
        )
    if n["link"] and len(asks) < 3:
        asks.append(
            Ask(
                "Check the link anybody can open",
                "Whoever has it can open the file without signing in.",
                "Tell us if the file is meant for the public.",
            )
        )
    if rows:
        story = Story(
            f"{number(len(rows))} things to explain" if len(rows) != 1 else "One thing to explain",
            f"{_start(len(rows), 'thing', 'things')} that happened in your mail and files "
            f"{verb(len(rows), 'needs', 'need')} an explanation.",
            lambda ink: pictures.steps(ink, len(rows)),
            "Who did what",
        )
    else:
        story = Story(
            "Nothing needs explaining",
            f"We found nothing in your mail and files that needs explaining {since}.",
            lambda ink: pictures.steps(ink, 0),
            "Who did what",
        )
        text.append(
            f"There was nothing {since}: no mail quietly sent elsewhere, no sudden clear-out of files, and no mailbox "
            "opened by an admin."
        )
    words = {kind: said for kind, *_, said in FOUND}
    table = None
    if rows:
        listed = [(str(x["When (UTC)"])[:10], x["Who"], words[_why(x)]) for x in rows]
        table = Table("What we'd ask about", ("When", "Who did it", "What"), listed)
    figures = [
        (f"{deleted:,}", verb(deleted, "file deleted", "files deleted"), "In 30 days"),
        (f"{opened:,}", verb(opened, "mailbox opened by others", "mailboxes opened by others"), "In 30 days"),
    ]
    return Owner(story, "", text, figures, [], asks[:3], table)


def _log_job(kind: str, do: str, how: str, short: str, colour: str, noun: str, **more) -> Block:
    return Block(
        ATTENTION,
        do,
        how,
        short=short,
        colour=colour,
        noun=noun,
        name=more.get("name", "Who"),
        under=more.get("under", ("What", "Mailbox or person", "Item")),
        when="When (UTC)",
        ungrouped=True,
        only=_because(kind),
    )


LOG = Paper(
    letter="It shows who deleted, shared and opened files and mailboxes lately, and what needs explaining.",
    answer=_log_answer,
    before="Ask people by phone or in person. If a mailbox has been taken over, whoever did it reads the replies.",
    blocks=(
        _log_job(
            "mail",
            "Check redirected mail",
            "Ask the mailbox's owner. If they didn't do it, treat the account as taken over: [reset the password, end "
            f"its sessions and remove the rule]({LEARN}defender-office-365/responding-to-a-compromised-email-account).",
            "Redirected mail",
            "critical",
            "change",
        ),
        _log_job(
            "deleted",
            "Ask about the deleted files",
            "If it wasn't meant, a library or OneDrive can be [put back to any moment in the last 30 days]"
            f"({LEARN}troubleshoot/sharepoint/security/handling-ransomware-in-sharepoint-online). Anything added since "
            "then goes, so agree the time first.",
            "Deleted files",
            "red",
            "time",
            under=("Item",),
        ),
        _log_job(
            "opened",
            "Ask why mail was opened",
            "Ask the admin who did it, and check there's a ticket or a request. If nobody can explain it, look at that "
            "admin's sign-ins.",
            "Opened mail",
            "amber",
            "time",
        ),
        _log_job(
            "link",
            "Check links anyone can open",
            "Open the file, choose Manage access, and delete the link unless the file is meant for the public.",
            "Open links",
            "blue",
            "link",
            name="{Item:name}",
            under=("by {Who}", "{Item:folder}"),
        ),
        _log_job(
            "other",
            "Look into these",
            "Auditing that was switched off hides whatever came after it, so turn it back on first.",
            "Other",
            "slate",
            "time",
            under=("What", "Item", "Why it matters"),
        ),
        Block(
            MOST,
            how="Deleted and downloaded files, and times somebody opened another person's mailbox.",
            columns=("Who", "Deleted", "Downloaded", "Synced", "Shared", "Mailboxes", "Rules and permissions"),
            most=15,
        ),
        Block(
            "Mailboxes opened by someone else",
            how="Mail read or sent by an admin, or by somebody who was given access.",
            short="Mailboxes",
            name="Mailbox",
            under=("What", "How", "Folders"),
            when="When (UTC)",
            group="Who",
        ),
        Block(
            "Mailbox and folder permissions",
            how="Access given or taken away.",
            short="Permissions",
            name="Given to",
            under=("{Access} to {Mailbox}", "by {Who}", "What"),
            when="When (UTC)",
        ),
        Block(
            "Sharing",
            how="Links made, used and removed, and people let in or refused.",
            name="{Item:name}",
            under=("What", "With", "by {Who}", "{Item:folder}"),
            when="When (UTC)",
            ungrouped=True,
        ),
        Block(
            "Files",
            how="Newest first. A deleted file's link stops working, so look in the site's recycle bin.",
            title="Files deleted, restored and downloaded",
            short="Files",
            name="{File:name}",
            under=("What", "{Who}", "{File:folder}"),
            when="When (UTC)",
            most=16,
            ungrouped=True,
        ),
    ),
    beside=("OneDrive sync", "Inbox rules and forwarding"),
    owner=_log_owner,
)


# -- Data protection -----------------------------------------------------------------------------------------------

COVER, SHORT = "What's protected where", "In short"
MAIN = ("Email", "SharePoint sites", "OneDrive", "Teams messages")
PURVIEW = f"{LEARN}purview/"


def _levels(r: Read) -> Counter:
    return Counter(str(x["Data loss rules"]) for x in r.rows(COVER) if str(x["Where"]) in MAIN)


def _protection_answer(r: Read) -> Answer | None:
    covered, levels = r.count("Places protected"), _levels(r)
    if covered is None or sum(levels.values()) != len(MAIN) or levels["Not known"]:
        return None
    bits = [
        Bit("Stops it", str(levels["Stops it"]), levels["Stops it"], "teal"),
        Bit("Stops it for some", str(levels["Stops it for some"]), levels["Stops it for some"], "blue"),
        Bit("Warns or reports only", str(levels["Warns or reports only"]), levels["Warns or reports only"], "slate"),
        Bit("Only being tested", str(levels["Testing only"]), levels["Testing only"], "amber"),
        Bit("Nothing", str(levels["Nothing"]), levels["Nothing"], "red"),
    ]
    say = "Places where a rule stops card numbers, health records and the like from leaving."
    return Answer(f"{covered} of 4 protected", say, [b for b in bits if b.amount], ("Places protected",))


def _protection_owner(r: Read) -> Owner | None:
    covered, testing, labels, bare = (
        r.count(x)
        for x in ("Places protected", "Policies only testing", "Labels people can use", "Places with nothing kept")
    )
    levels = _levels(r)
    if None in (covered, testing, labels, bare) or levels["Not known"]:
        return None
    all_ = len(MAIN)
    kept = [str(x["How long it's kept"]) for x in r.rows(COVER) if str(x["Where"]) in MAIN]
    bare = kept.count("Nothing")
    more = any("Needs E5" in str(x["Worth knowing"]) for x in r.rows(COVER))
    text = [
        "Private information can leave by email, in shared files or in a chat. Microsoft can look for things like card "
        "numbers and health records, and stop them before they go. It has to be told to."
    ]
    if covered == all_:
        text.append("Yours does that in email, both places your files are kept, and chat.")
    elif covered:
        gaps = [
            str(x["Where"])
            for x in r.rows(COVER)
            if str(x["Where"]) in MAIN and str(x["Data loss rules"]) != "Stops it"
        ]
        plain = {"Email": "email", "SharePoint sites": "shared files", "OneDrive": "people's own files"}
        left = [plain.get(g, "chat") for g in gaps]
        text.append(
            f"Yours does for {'most' if covered * 2 > all_ else 'some'} of it. What's left is "
            f"{' and '.join([', '.join(left[:-1]), left[-1]] if len(left) > 1 else left)}."
        )
    elif testing:
        text.append(
            f"The rules are written, but {verb(testing, 'it is', 'they are')} only being tried out. They note what "
            "they would have stopped, and let it go."
        )
    else:
        text.append("Yours hasn't been told to, so today it relies on everybody being careful.")
    if bare:
        text.append(
            ("There's a second gap. " if covered < all_ else "There's still a gap. ")
            + (
                "Nothing keeps"
                if bare == all_
                else f"In {number(bare).lower()} {verb(bare, 'place', 'places')}, nothing keeps"
            )
            + " a copy when something is deleted. Once it has gone from the recycle bin, nobody can get it back, even "
            "for a court or an inspector."
        )
    asks = []
    if testing:
        asks.append(
            Ask(
                "Switch on the rules being tried out",
                "We'll check what they would have stopped, so nobody's normal work gets blocked.",
                "Your go-ahead, and somebody to ask when we're not sure whether something is private.",
            )
        )
    elif covered < all_:
        asks.append(
            Ask(
                "Decide what must never leave",
                "We'd start by only noting what the rules would stop, and switch them on when they get it right."
                + (" Some of this needs a dearer Microsoft plan. We'd give you the price first." if more else ""),
                "Tell us what would hurt most if it got out: card numbers, health records, pay, contracts.",
            )
        )
    if bare:
        asks.append(
            Ask(
                "Decide how long to keep things",
                "A rule can keep a copy for as long as you have to, whatever people delete.",
                "Tell us how long the law or your insurer says you must keep records.",
            )
        )
    if not labels:
        asks.append(
            Ask(
                "Let people mark what's confidential",
                "Two or three labels are enough. A marked file can be locked so only your own people can open it.",
                "Tell us the words your staff would use, such as Private or Patients only.",
            )
        )
    if covered == all_:
        story = Story(
            "Private information is protected",
            "Rules stop private information leaving by email, files and chat.",
            lambda ink: pictures.umbrellas(ink, all_, all_),
            "What is protected",
        )
    elif covered:
        story = Story(
            "Protected in some places",
            f"Rules stop private information leaving by {covered} of the 4 usual ways out.",
            lambda ink: pictures.umbrellas(ink, covered, all_),
            "What is protected",
        )
    else:
        story = Story(
            "Private information isn't protected",
            "Nothing stops private information leaving by email, files or chat.",
            lambda ink: pictures.umbrellas(ink, 0, all_),
            "What is protected",
        )
    said = {"Stops it": "Yes", "Stops it for some": "For some people", "Testing only": "Being tried out"}
    said["Warns or reports only"] = "Only warns"
    named = {"SharePoint sites": "Shared files", "OneDrive": "People's own files", "Teams messages": "Chat"}
    rows = [
        (
            named.get(str(x["Where"]), str(x["Where"])),
            said.get(str(x["Data loss rules"]), "No"),
            "No copy" if str(x["How long it's kept"]) == "Nothing" else x["How long it's kept"],
        )
        for x in r.rows(COVER)
        if str(x["Where"]) in MAIN
    ]
    figures = [
        (f"{covered} of {all_}", "ways out that are guarded", ""),
        (f"{all_ - bare} of {all_}", "places that keep a copy", ""),
    ]
    table = Table("Where you stand", ("Where", "Stops private things leaving", "When it's deleted"), rows)
    return Owner(story, "", text, figures, [], asks, table)


def _asked(row: dict) -> bool:
    return str(row["What to do"]) not in ("Nothing", "", "–")


PROTECTION = Paper(
    letter="It shows what stops private information leaving your company, and what is kept when it's deleted.",
    answer=_protection_answer,
    where=Where(
        COVER,
        "Where",
        plain=(("Data loss rules", "Sensitive data"), ("How long it's kept", "Copy kept")),
        title="Each place",
        most=5,
    ),
    blocks=(
        Block(
            SHORT,
            "Close these gaps",
            "All of it is in the Microsoft Purview portal, under Solutions. Agree what's sensitive and how long to "
            f"keep it first. Microsoft's steps: [data loss rules]({PURVIEW}dlp-create-deploy-policy), [labels]"
            f"({PURVIEW}create-sensitivity-labels), [retention]({PURVIEW}create-retention-policies).",
            short="Gaps",
            colour="red",
            noun="gap",
            name="What to do",
            under=("Question", "Answer"),
            only=_asked,
            ungrouped=True,
        ),
        Block(
            "Data loss policies",
            "Finish testing policies",
            "Open the policy in Purview and look at what it would have stopped. When that's right, [turn it on]"
            f"({PURVIEW}dlp-simulation-mode-get-started), and tell people first if it will block anything.",
            short="Testing",
            colour="amber",
            noun="policy",
            name="Policy",
            under=("Covers", "rules {Rules}"),
            figure="Strongest action",
            only=_is("State", "Testing only"),
        ),
        Block(
            "Sensitivity labels",
            "Check unused labels",
            "In Purview, open Information Protection, then [Publishing policies, and choose Publish label]"
            f"({PURVIEW}create-sensitivity-labels). Delete the ones nobody needs.",
            short="Unused labels",
            colour="slate",
            noun="label",
            name="Label",
            under=("For", "encrypts: {Encrypts}"),
            only=_is("Who can use it", "Nobody"),
        ),
        Block(
            "Alert rules",
            "Switch alerts back on",
            "They're high severity and switched off, so nobody hears about them. In the [Defender portal](defender), "
            "open Policies & rules, then Alert policy.",
            short="Alerts off",
            colour="amber",
            noun="alert",
            name="Alert",
            under=("About", "would email {Emails}", "set up by {Set up by}"),
            only=lambda x: bool(x["flag"]),
        ),
        Block(
            "What each data loss rule does",
            how="What each rule looks for, and what happens when it finds it.",
            title="Data loss rules",
            name="Rule",
            under=("looks for {Looks for}", "{When}", "Policy"),
            figure="What it does",
        ),
        Block(
            "Data loss policies",
            title="Data loss policies in use",
            how="What each covers, and the most it does.",
            short="Policies",
            name="Policy",
            under=("Covers", "State", "rules {Rules}"),
            figure="Strongest action",
            only=_isnt("State", "Testing only"),
        ),
        Block(
            "Sensitivity labels",
            how="What people can put on files, emails and sites.",
            title="Labels people can use",
            short="Labels",
            name="Label",
            under=("For", "encrypts: {Encrypts}", "marks the page: {Marks the page}"),
            figure="Who can use it",
            only=_isnt("Who can use it", "Nobody"),
        ),
        Block(
            "Retention policies",
            how="A locked policy can't be shortened or switched off, even by an admin.",
            name="Policy",
            under=("Covers", "counted from: {Counted from}", "locked: {Locked}", "State"),
            figure="What happens",
        ),
        Block(
            "Retention labels",
            how="These keep one file or email for a time of its own.",
            name="Label",
            under=("counted from: {Counted from}", "makes it a record: {Makes it a record}"),
            figure="What happens",
        ),
    ),
    beside=(COVER, "Who is given labels"),
    owner=_protection_owner,
)


# -- Admin activity ------------------------------------------------------------------------------------------------

REVIEW, EVERY = "Changes to review", "All admin changes"


def _change(row: dict) -> str:
    """What kind of change it is, from why it needs a look."""
    why = str(row["Why it matters"])
    if why.startswith("Changes how users of a domain"):
        return "domain"
    if why.startswith("Admin role"):
        return "role"
    if why.startswith(("Conditional Access", "Security defaults")):
        return "protection"
    return "key" if why.startswith("New secret") else "app"


def _changed(kind: str):
    return lambda row: _change(row) == kind


CHANGES = (  # a kind, its words in the answer, its colour and its words for an owner
    ("domain", "How a domain signs in", "critical", "Changed how people at {} sign in"),
    ("role", "Admin roles given", "red", "Made {} an admin"),
    ("protection", "Protection switched off", "red", "Switched off a sign-in rule: {}"),
    ("app", "Access given to apps", "amber", "Gave the app {} access to your data"),
    ("key", "New app credentials", "blue", "Gave the app {} a new password"),
)


def _admin_answer(r: Read) -> Answer | None:
    s, rows, recent = r.section(REVIEW), r.rows(REVIEW), r.count("Changes to review in 30 days")
    if not rows or s.matched or s.cut or recent is None or recent > len(rows):
        return None
    n = Counter(map(_change, rows))
    bits = [Bit(words, f"{n[kind]:,}", n[kind], colour) for kind, words, colour, _ in CHANGES if n[kind]]
    since = f"Since {found[1]}. " if (found := re.search(r"since (\d+ \w+ \d+)", s.intro)) else ""
    was = f"{recent:,} of them {verb(recent, 'was', 'were')} in the last 30 days."
    return Answer(f"{len(rows):,} to confirm", since + was, bits, ("Changes to review in 30 days",))


def _admin_owner(r: Read) -> Owner | None:
    s, rows, recent, every, who = (
        r.section(REVIEW),
        r.rows(REVIEW),
        r.count("Changes to review in 30 days"),
        r.count("Admin changes"),
        r.count("People and apps making changes"),
    )
    if s is None or s.matched or s.cut or recent is None or every is None or who is None:
        return None
    rows = sorted(rows, key=lambda x: str(x["When (UTC)"]), reverse=True)[:recent]  # the same ones as the figure
    n = Counter(map(_change, rows))
    text = [
        "Admins can change who gets in, who else is an admin, and what other companies' apps may read. Somebody who "
        "breaks in does the same things first, so we go through these changes and ask about the ones that matter.",
        "No admin changed anything in the last 30 days."
        if not every
        else f"{_start(every, 'change was', 'changes were')} made in the last 30 days, by "
        f"{plural(who, 'person or app', 'people and apps')}. "
        + (
            f"{_start(recent, 'is', 'are') if every > 1 else 'It is'} worth confirming."
            if recent
            else f"{'It needs no' if every == 1 else 'None needs a'} second look."
        ),
    ]
    asks = []
    if n["domain"]:
        asks.append(
            Ask(
                "Confirm the change to how people sign in",
                "It decides who can prove they're one of your people. Done by the wrong person, it lets them sign in "
                "as anybody.",
                "Tell us today if nobody asked for it.",
            )
        )
    if n["protection"]:
        asks.append(
            Ask(
                "Put the sign-in rules back",
                f"{_start(n['protection'], 'change took', 'changes took')} away something that protects your accounts. "
                "That's often done to fix a problem, and forgotten.",
                "Tell us if there's a reason to leave them off.",
            )
        )
    if n["role"]:
        asks.append(
            Ask(
                "Check who was made an admin",
                "An admin can do nearly anything. The fewer you have, the less there is to lose.",
                "Look at the names, and tell us if any of them shouldn't be.",
            )
        )
    if (n["app"] or n["key"]) and len(asks) < 3:
        asks.append(
            Ask(
                "Check the apps that were let in",
                "Each can read some of your data without anybody signing in.",
                "Tell us if you don't know one of the names.",
            )
        )
    if recent:
        story = Story(
            f"{number(recent)} changes to confirm" if recent != 1 else "One change to confirm",
            f"{_start(recent, 'change', 'changes')} to the way your company is protected "
            f"{verb(recent, 'needs', 'need')} a second look.",
            lambda ink: pictures.switches(ink, recent),
            "Who changed what",
        )
    else:
        story = Story(
            "No changes to question",
            "No change in the last 30 days needs a second look.",
            lambda ink: pictures.switches(ink, 0),
            "Who changed what",
        )
        asks = []
    words = {kind: said for kind, *_, said in CHANGES}
    listed = [
        (str(x["When (UTC)"])[:10], words[_change(x)].format(x["Target"]), x["By"])
        for x in sorted(rows, key=lambda x: [k for k, *_ in CHANGES].index(_change(x)))
    ]
    table = Table("What we'd ask about", ("When", "What changed", "Who did it"), listed) if recent else None
    figures = [
        (f"{recent:,}", verb(recent, "change to confirm", "changes to confirm"), "In the last 30 days"),
        (f"{every:,}", verb(every, "change in all", "changes in all"), "In the last 30 days"),
    ]
    return Owner(story, "", text, figures if recent else figures[1:], [], asks[:3], table)


def _admin_job(kind: str, do: str, how: str, short: str, colour: str) -> Block:
    return Block(
        REVIEW,
        do,
        how,
        short=short,
        colour=colour,
        noun="change",
        name="Target",
        under=("Detail", "Change", "by {By}"),
        when="When (UTC)",
        ungrouped=True,
        only=_changed(kind),
    )


ADMIN_ACTIVITY = Paper(
    elsewhere=(EVERY,),
    letter="It shows what your administrators changed lately, and which changes somebody should confirm.",
    answer=_admin_answer,
    before="Ask the person named, by phone. An account that has been taken over answers its own email.",
    blocks=(
        _admin_job(
            "domain",
            "Confirm the domain change",
            "If nobody planned it, treat it as a break-in: sign-in for that domain can be faked. Set the domain back "
            "to managed, then reset the account that changed it.",
            "Domain sign-in",
            "critical",
        ),
        _admin_job(
            "role",
            "Check who was made an admin",
            "Ask why they need it. If they don't, open the role in [Microsoft Entra](entra), under Roles & admins, and "
            "remove them.",
            "New admins",
            "red",
        ),
        _admin_job(
            "protection",
            "Put sign-in protection back",
            "Open [Conditional Access](policies). Switch the policy on again, or make a deleted one anew. If it was "
            "meant, write down why.",
            "Protection off",
            "red",
        ),
        _admin_job(
            "app",
            "Check what apps were given",
            "Open the app under [Enterprise apps](apps), then Permissions. Take back what it doesn't need, or [stop it "
            f"signing in]({LEARN}entra/identity/enterprise-apps/disable-user-sign-in-portal) while you ask.",
            "App access",
            "amber",
        ),
        _admin_job(
            "key",
            "Check new app credentials",
            "Whoever holds one can sign in as the app. If nobody knows it, delete it under [App registrations]"
            "(app_registrations), Certificates & secrets.",
            "App credentials",
            "blue",
        ),
        Block(
            "Who made changes",
            how="Everybody, and every app, that changed something.",
            name="Who",
            under=("Type",),
            when="Last change (UTC)",
            figure="Changes",
            ungrouped=True,
        ),
        Block(
            EVERY,
            how="Changes that need no second look, and attempts that failed.",
            title="Other admin changes",
            short="Other changes",
            name="Change",
            under=("Target", "Detail", "by {By}", "Result"),
            when="When (UTC)",
            group="Area",
            only=lambda x: not x["flag"],
        ),
        Block(
            "Expected changes",
            how="Somebody has confirmed these, so they aren't counted above.",
            title="Changes already confirmed",
            short="Confirmed",
            name="Target",
            under=("Change", "Detail", "Why it was expected", "confirmed by {Confirmed by}"),
            when="When (UTC)",
        ),
    ),
    owner=_admin_owner,
)


# -- Apps and consents ---------------------------------------------------------------------------------------------

THIRD, REGISTERED, CERTIFICATES = (
    "Third-party apps with access",
    "App registrations and their credentials",
    "Single sign-on certificates",
)
APP, DONE = "{App>App ID}", ("OK", "No credentials")
MANAGE_APPS = f"{LEARN}entra/identity/enterprise-apps/"
REACH = (  # the start of a permission's name, and what it opens
    ("mail", "email"),
    ("exchange", "email"),
    ("full_access", "email"),
    ("imap", "email"),
    ("files", "files"),
    ("sites", "files"),
    ("calendars", "calendars"),
    ("onlinemeetings", "meetings"),
    ("chat", "chats"),
    ("channel", "chats"),
    ("contacts", "contacts"),
    ("rolemanagement", "admin settings"),
    ("application", "admin settings"),
    ("approleassignment", "admin settings"),
    ("policy", "admin settings"),
    ("domain", "admin settings"),
    ("directory", "accounts"),
    ("userauth", "accounts"),
    ("user", "names and job titles"),
    ("group", "teams and groups"),
)


def _reaches(*cells) -> str:
    """What permissions open, in words anybody knows."""
    out = []
    for name in re.findall(r"[A-Za-z_]+(?:\.[A-Za-z_]+)*", " ".join(str(c) for c in cells if not blank(c))):
        said = next((words for start, words in REACH if name.lower().startswith(start)), "")
        if name.lower().startswith("user.readwrite.all"):
            said = "accounts"
        if said and said not in out:
            out.append(said)
    out = [x for x in out if x != "names and job titles"] or out
    return _upper(" and ".join([", ".join(out[:-1]), out[-1]] if len(out) > 1 else out))


def _apps_answer(r: Read) -> Answer | None:
    every, look = r.count("Third-party apps"), r.count("Apps to review")
    if not every or not look or look > every:
        return None
    bits = [Bit("To review", f"{look:,}", look, "red"), Bit("The rest", f"{every - look:,}", every - look, "blue")]
    say = "Apps from other companies with powerful access, or from a publisher Microsoft hasn't verified."
    return Answer(
        f"{look:,} of {every:,} to review", say, [b for b in bits if b.amount], ("Third-party apps", "Apps to review")
    )


def _apps_owner(r: Read) -> Owner | None:
    every, look = r.count("Third-party apps"), r.count("Apps to review")
    expiring, expired = r.count("Credentials expiring"), r.count("Every credential expired")
    if every is None or look is None or expiring is None or expired is None:
        return None
    rows = r.rows(THIRD)
    flagged = [x for x in rows if x["flag"] in ("critical", "high", "medium")]
    text = [
        "When somebody signs in to another company's app with their work account, or we connect one for you, that app "
        "can be given a way in to some of your data. It stays open until somebody takes it back."
    ]
    asks = []
    if every:
        text.append(
            f"{_start(every, 'app has', 'apps have')} one. "
            + (
                f"{_start(look, 'of them needs', 'of them need')} a closer look, because of how much "
                f"{verb(look, 'it', 'they')} can open or because Microsoft hasn't checked who makes "
                f"{verb(look, 'it', 'them')}."
                if look
                else "None of them stands out."
            )
        )
    if look:
        names = [str(x["App"]) for x in flagged]
        asks.append(
            Ask(
                "Tell us whether you know these apps" if look > 1 else "Tell us whether you know this app",
                "If it's part of somebody's work, we'll cut it down to what it needs. If nobody knows it, we'll switch "
                "it off, and can switch it on again if we're wrong.",
                f"Ask around about {' and '.join(names)}."
                if 0 < len(names) <= 2
                else "Look at the list, and tell us who uses each one.",
            )
        )
    if expiring:
        text.append(
            f"{_start(expiring, 'connection stops', 'connections stop')} working within 30 days unless "
            f"{verb(expiring, 'it is', 'they are')} renewed."
        )
        asks.append(
            Ask(
                "Let us renew what's about to run out",
                "It's a small job now. If it's missed, whatever depends on it stops without warning.",
                "Tell us who supplies the systems that connect to Microsoft 365.",
            )
        )
    if expired:
        text.append(
            f"{_start(expired, 'connection has', 'connections have')} already run out. Either something has stopped, "
            "or nobody needs it."
        )
        asks.append(
            Ask(
                "Clear out what has stopped",
                f"{_start(expired, 'old connection', 'old connections')} can probably go.",
                "Tell us if anything that used to update itself doesn't any more.",
            )
        )
    if look:
        story = Story(
            f"{number(look)} apps to check" if look != 1 else "One app to check",
            "One app can open a lot of your data, or comes from a maker nobody has checked."
            if look == 1
            else f"{number(look)} apps can open a lot of your data, or come from makers nobody has checked.",
            lambda ink: pictures.plugs(ink, look, every),
            "Apps with access",
        )
    elif every:
        story = Story(
            "No apps to check",
            f"{_start(every, 'app from another company is', 'apps from other companies are')} connected, and none "
            "stands out.",
            lambda ink: pictures.plugs(ink, 0, every),
            "Apps with access",
        )
    else:
        story = Story(
            "No outside apps connected",
            "No other company's app has access to your data.",
            lambda ink: pictures.plugs(ink, 0, 0),
            "Apps with access",
        )
        text.append("Nobody else's app has one at the moment.")
    listed = [
        (
            x["App"],
            re.sub(r"\s*\((unverified|verified)\)$", "", str(x["Publisher"])).replace("Unverified", "Not known"),
            _reaches(x["Application permissions"], x["Consented for everyone"], x["Consented by users"])
            or "Sign-in only",
        )
        for x in [*flagged, *(y for y in rows if y not in flagged)]
    ]
    table = Table("What each can open", ("App", "Made by", "What it can open"), listed) if listed else None
    figures = [
        (f"{every:,}", verb(every, "app with access", "apps with access"), ""),
        (f"{look:,}", "to look at", "") if look else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks[:3], table)


def _wants_owner(row: dict) -> bool:
    return blank(row["Owners"]) and str(row["Status"]) in DONE


APPS = Paper(
    letter="It shows which other companies' apps are connected to your Microsoft 365, and what each can open.",
    answer=_apps_answer,
    blocks=(
        Block(
            THIRD,
            "Check the powerful apps",
            "Ask who uses it. Open the app, then Permissions, and [take back what it doesn't need]"
            f"({MANAGE_APPS}manage-application-permissions). If nobody knows it, set [Enabled for users to sign-in]"
            f"({MANAGE_APPS}disable-user-sign-in-portal) to No under Properties. That can be undone.",
            short="To review",
            colour="red",
            noun="app",
            name=APP,
            under=(
                "Publisher",
                "Risk",
                "for {Consented by users}",
                "added here: {Secrets and certificates added here}",
            ),
            ungrouped=True,
            only=lambda x: bool(x["flag"]),
        ),
        Block(
            REGISTERED,
            "Renew these before they run out",
            "Open the app, then Certificates & secrets, and add a new one. Give it to whatever uses the app before the "
            "old one ends, then delete the old one.",
            short="Expiring",
            colour="amber",
            noun="app",
            name=APP,
            under=("Credentials", "owner {Owners}", "another lasts until {Another lasts until}"),
            when="Next expiry",
            only=_is("Status", "Expiring soon", "One expiring soon"),
        ),
        Block(
            CERTIFICATES,
            "Replace sign-in certificates",
            "Open the app, then Single sign-on, [SAML Certificates, New certificate]"
            f"({MANAGE_APPS}tutorial-manage-certificates-for-federated-single-sign-on). Give it to the app's supplier, "
            "and make it active when they're ready. People can't sign in if only one side has changed.",
            short="Certificates",
            colour="amber",
            noun="app",
            name=APP,
            under=("Status", "another lasts until {Another lasts until}"),
            when="Certificate runs out",
            only=lambda x: bool(x["flag"]),
        ),
        Block(
            REGISTERED,
            "Remove apps that have run out",
            "Every credential has expired, so nothing can sign in as the app. Ask its owner whether something has "
            "stopped. If not, delete it under [App registrations](app_registrations): it can be restored for 30 days.",
            short="Run out",
            colour="slate",
            noun="app",
            name=APP,
            under=("Credentials", "owner {Owners}"),
            when="Created",
            only=_is("Status", "All expired"),
        ),
        Block(
            REGISTERED,
            "Give these apps an owner",
            "Open the app, then Owners, and add somebody who knows what it's for. Without one, nobody can say what "
            "breaks when it changes.",
            short="No owner",
            colour="slate",
            noun="app",
            name=APP,
            under=("Credentials", "lasts until {Next expiry}"),
            when="Created",
            only=_wants_owner,
        ),
        Block(
            THIRD,
            title="Other apps with access",
            how="No powerful permissions. What each can do is after its maker.",
            short="Other apps",
            name=APP,
            under=(
                "Publisher",
                "Application permissions",
                "for everyone: {Consented for everyone}",
                "Consented by users",
            ),
            only=lambda x: not x["flag"],
        ),
        Block(
            "Who can use each app",
            how="Everyone here includes guests. To limit an app, open its Properties and set Assignment required.",
            name=APP,
            under=("Given to", "people {People}", "groups {Groups}"),
            figure="Who can sign in",
            ungrouped=True,
        ),
        Block(
            REGISTERED,
            title="Other app registrations",
            short="Registrations",
            name=APP,
            under=("Credentials", "owner {Owners}"),
            when="Next expiry",
            only=lambda x: str(x["Status"]) in DONE and not _wants_owner(x),
        ),
        Block(
            CERTIFICATES,
            title="Other sign-in certificates",
            short="Other certificates",
            name=APP,
            when="Certificate runs out",
            only=lambda x: not x["flag"],
        ),
    ),
    owner=_apps_owner,
)


# -- Unused apps ---------------------------------------------------------------------------------------------------

ENTERPRISE, OWN_APPS = "Enterprise apps", "App registrations"


def _unused_answer(r: Read) -> Answer | None:
    unused, access = r.count("Unused for 90+ days"), r.count("Unused but still has access")
    foot = next((t.foot for t in r.report.tiles if t.label == "Unused for 90+ days"), "")
    every = int(found[1].replace(",", "")) if (found := re.search(r"Of ([\d,]+) enabled", foot)) else 0
    if not unused or access is None or not access <= unused <= every:
        return None
    bits = [
        Bit("Unused, and can reach data", f"{access:,}", access, "red"),
        Bit("Unused, with no access", f"{unused - access:,}", unused - access, "amber"),
        Bit("In use or new", f"{every - unused:,}", every - unused, "blue"),
    ]
    return Answer(
        f"{unused:,} of {every:,} not used",
        "No sign-in for 90 days or more, or none that Microsoft knows of.",
        [b for b in bits if b.amount],
        ("Unused for 90+ days", "Unused but still has access"),
    )


def _unused_owner(r: Read) -> Owner | None:
    unused, access = r.count("Unused for 90+ days"), r.count("Unused but still has access")
    keys, used = r.count("Unused with working credentials"), r.count("Used in the last 30 days")
    if unused is None or access is None or used is None:
        return None
    rows = [x for x in r.rows(ENTERPRISE) if x["flag"]]
    text = [
        "Over the years a company connects a lot of apps: a survey here, a trial there. When people stop using one, "
        "its way in to your data stays open."
    ]
    asks = []
    if unused:
        text.append(
            f"{_start(unused, 'of yours has', 'of yours have')}n't been used for three months or more. "
            + (
                f"{'It' if unused == 1 else number(access) + ' of those'} can still open something of yours. If the "
                f"company behind {'it' if access == 1 else 'one'} is broken into, that's a way in to you as well."
                if access
                else f"{'It' if unused == 1 else 'They'} can't open anything of yours, so it's only a tidy-up."
            )
        )
    if access:
        asks.append(
            Ask(
                "Take back what unused apps can open",
                "We'd switch each one off for a month before removing it. If somebody misses it, it takes a minute to "
                "switch on again.",
                "Look at the names, and tell us about any that's only used once in a while, such as at year end.",
            )
        )
    if keys:
        text.append(
            f"{_start(keys, 'connection that was', 'connections that were')} set up for you still "
            f"{verb(keys, 'has', 'have')} a working password, and nothing uses {verb(keys, 'it', 'them')}."
        )
        asks.append(
            Ask(
                "Cancel passwords nothing uses",
                "Anybody who kept a copy could still use one.",
                "Nothing. We'll check with your suppliers first.",
            )
        )
    if access:
        story = Story(
            f"{number(access)} unused apps have access" if access != 1 else "One unused app has access",
            f"{_start(access, 'app nobody uses can', 'apps nobody uses can')} still open your data.",
            lambda ink: pictures.bulbs(ink, access),
            "Nobody's using them",
        )
    elif unused:
        story = Story(
            f"{number(unused)} apps nobody uses" if unused != 1 else "One app nobody uses",
            f"{_start(unused, 'app is', 'apps are')} connected that nobody uses.",
            lambda ink: pictures.bulbs(ink, unused),
            "Nobody's using them",
        )
        asks.append(
            Ask("Remove what nobody uses", "It's one less thing to look after.", "Tell us if you want to keep any.")
        )
    else:
        story = Story(
            "No unused apps",
            "Every app that can open your data is one you still use.",
            lambda ink: pictures.bulbs(ink, 0),
            "Nothing to remove",
        )
        text.append("Yours are all in use, or new, so there's nothing to take away.")
    table = None
    if rows:
        listed = [
            (
                x["App"],
                x["Last sign-in"] if not blank(x["Last sign-in"]) else "Never seen",
                _reaches(x["Application permissions"], x["Delegated permissions"]) or "Nothing",
            )
            for x in rows
        ]
        table = Table("The ones nobody uses", ("App", "Last used", "What it can open"), listed)
    figures = [
        (f"{unused:,}", verb(unused, "app nobody uses", "apps nobody uses"), "") if unused else None,
        (f"{used:,}", "used in the last 30 days", ""),
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


UNUSED_APPS = Paper(
    letter="It shows which connected apps nobody uses any more, and what they can still open.",
    answer=_unused_answer,
    blocks=(
        Block(
            ENTERPRISE,
            "Remove unused apps first",
            "Ask whoever added it. Open it under [Enterprise apps](apps), then Properties, and set [Enabled for users "
            f"to sign-in]({MANAGE_APPS}disable-user-sign-in-portal) to No. Delete it once a month has gone by and "
            "nobody has asked.",
            short="Still have access",
            colour="red",
            noun="app",
            name="App",
            under=(
                "on its own: {Application permissions}",
                "for {Consented for}: {Delegated permissions}",
                "Made by",
            ),
            when="Last sign-in",
            figure="",
            ungrouped=True,
            only=lambda x: x["flag"] in ("critical", "high", "medium"),
        ),
        Block(
            OWN_APPS,
            "Delete keys nobody uses",
            "Open the app under [App registrations](app_registrations), then Certificates & secrets, and delete them. "
            "Check first that no script or supplier runs once a year.",
            short="Unused keys",
            colour="amber",
            noun="app",
            name="App",
            under=("Working credentials", "reaches {Can reach}", "Activity"),
            when="Work until",
            only=lambda x: bool(x["flag"]),
        ),
        Block(
            ENTERPRISE,
            "Delete other unused apps",
            "They can't reach anything, so there's no hurry. Delete each under [Enterprise apps](apps), Properties.",
            short="Other unused",
            colour="slate",
            noun="app",
            name="App",
            under=("Made by", "Activity"),
            when="Last sign-in",
            only=_is("flag", "low"),
        ),
        Block(
            ENTERPRISE,
            title="Apps in use, switched off or new",
            how="When each last signed in, and how it's used.",
            short="In use",
            name="App",
            under=("Made by", "Used", "for {Consented for}"),
            when="Last sign-in",
            only=lambda x: not x["flag"],
        ),
    ),
    owner=_unused_owner,
)


# -- AI tools ------------------------------------------------------------------------------------------------------

TOOLS = "AI tools"
_allowed = _is("Decision", "Allowed")


def _ai_answer(r: Read) -> Answer | None:
    rows, undecided = r.rows(TOOLS), r.count("Not allowed yet")
    if not rows or not undecided or r.facts.get("unread") or undecided > len(rows):
        return None
    reach = sum(not _allowed(x) and str(x["Access"]) == "Can reach data" for x in rows)
    bits = [
        Bit("Can reach data, not decided", str(reach), reach, "red"),
        Bit("Not decided", str(undecided - reach), undecided - reach, "amber"),
        Bit("Allowed", str(len(rows) - undecided), len(rows) - undecided, "teal"),
    ]
    say = "Nobody has said yet whether these tools are all right to use."
    return Answer(f"{undecided} to decide on", say, [b for b in bits if b.amount], ("Not allowed yet",))


def _ai_owner(r: Read) -> Owner | None:
    reach, undecided, people = (
        r.count(x) for x in ("AI tools that can reach data", "Not allowed yet", "People who connected one")
    )
    if r.facts.get("state") != "read" or r.facts.get("unread") or reach is None or undecided is None or people is None:
        return None
    rows = r.rows(TOOLS)
    devices, said = _least(r, "Company devices with one")
    text = []
    if rows:
        text.append(
            "AI tools save people time, and they're easy to start using. When somebody connects one to their work "
            "account, it can read what they can: their files, their calendar, sometimes their email."
        )
        text.append(
            f"{_start(people, 'of your people has', 'of your people have')} connected one."
            + (f" It's installed on {said} company {verb(devices, 'device', 'devices')}." if devices else "")
            if people
            else f"Nobody has connected one to their work account, but it's installed on {said} company "
            f"{verb(devices, 'device', 'devices')}."
            if devices
            else "Nobody has connected one to their own work account."
        )
        text.append(
            "What goes into a tool like that can leave your control. A paid business version usually promises not to "
            "learn from what you give it. A free one may not."
        )
    asks = []
    if undecided:
        asks.append(
            Ask(
                "Decide which tools are welcome",
                "We'll then disconnect the ones you don't want, and leave the rest alone.",
                "Go down the list and say yes or no to each. If you're not sure, ask whoever uses it what for.",
            )
        )
        asks.append(
            Ask(
                "Tell everybody the rule",
                "Most people only want to know what's allowed. Half a page is enough: which tools, and what never goes "
                "into them.",
                "Tell us if you'd like a first draft from us.",
            )
        )
    if undecided:
        story = Story(
            f"{number(undecided)} AI tools not approved" if undecided != 1 else "One AI tool not approved",
            f"Your people use {plural(undecided, 'AI tool')} you haven't decided on yet.",
            lambda ink: pictures.bubbles(ink, undecided),
            "AI at work",
        )
    elif rows:
        story = Story(
            "Every AI tool approved",
            f"{_start(len(rows), 'AI tool is', 'AI tools are')} in use, and you've agreed to "
            f"{'it' if len(rows) == 1 else 'every one'}.",
            lambda ink: pictures.bubbles(ink, 0),
            "AI at work",
        )
    else:
        story = Story(
            "No AI tools found",
            "We found no AI tools connected to your work accounts or company devices.",
            lambda ink: pictures.bubbles(ink, 0),
            "AI at work",
        )
        text = [
            "We looked for the best-known AI tools, on your work accounts and on the devices we manage. We found none.",
            "People may still use one in a web browser, where we can't see it. It's worth telling them what's allowed.",
        ]
    table = None
    if rows:
        waiting = [x for x in rows if not _allowed(x)]
        listed = [
            (
                x["Tool"],
                x["Can reach"] if not blank(x["Can reach"]) else "Nothing at work",
                "0" if blank(x["People"]) else str(x["People"]),
                "–" if blank(x["Devices"]) else str(x["Devices"]),
            )
            for x in waiting or rows
        ]
        table = Table(
            "To decide on" if waiting else "What's in use", ("Tool", "What it can open", "People", "Devices"), listed
        )
    figures = [
        (f"{people:,}", verb(people, "person who connected one", "people who connected one"), "") if people else None,
        (f"{reach:,}", verb(reach, "tool that can open your data", "tools that can open your data"), "")
        if rows
        else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


AI = Paper(
    letter="It shows which AI tools your people use at work, what each can open, and which you have approved.",
    answer=_ai_answer,
    chart=False,
    blocks=(
        Block(
            TOOLS,
            "Decide on these AI tools",
            "Ask whoever decides, and mark the ones they're happy with as allowed in Office Sentry. For one they don't "
            "want, open it under [Enterprise apps](apps), then Properties, and set [Enabled for users to sign-in]"
            f"({MANAGE_APPS}disable-user-sign-in-portal) to No. Remove installed copies in [Intune](intune).",
            short="To decide",
            colour="red",
            noun="tool",
            name="Tool",
            under=("reaches {Can reach}", "devices {Devices}", "Decision", "Maker"),
            when="Last used",
            figure="People",
            ungrouped=True,
            only=lambda x: not _allowed(x),
        ),
        Block(
            TOOLS,
            title="Allowed tools",
            how="Agreed as all right to use.",
            name="Tool",
            under=("reaches {Can reach}", "devices {Devices}", "Maker"),
            when="Last used",
            figure="People",
            only=_allowed,
        ),
        Block(
            "People with an AI tool",
            how="Who connected each tool to their work account. Everyone means an admin approved it for all.",
            short="People",
            name="Person",
            group="Tool",
        ),
        Block(
            "Devices with an AI tool",
            how="Company devices only. Personal ones are counted, never named.",
            short="Devices",
            name="Device",
            under=("Person", "version {Version}"),
            group="Tool",
        ),
    ),
    owner=_ai_owner,
)


# -- AI agents -----------------------------------------------------------------------------------------------------

AGENT_LIST = "AI agents"
AGENT_HELP = f"{LEARN}entra/agent-id/"
_stopped = _is("State", "Switched off by Microsoft")


def _agents_answer(r: Read) -> Answer | None:
    every, look, rows = r.count("AI agents"), r.count("Need a look"), r.rows(AGENT_LIST)
    if not every or not look or len(rows) != every or look > every:
        return None
    off = sum(map(_stopped, rows))
    bits = [
        Bit("Reach data or hold a role", str(look - off), look - off, "red"),
        Bit("Switched off by Microsoft", str(off), off, "amber"),
        Bit("The rest", str(every - look), every - look, "blue"),
    ]
    say = "Agents with an identity of their own, which can work with nobody signed in."
    return Answer(f"{look} of {every} to check", say, [b for b in bits if b.amount], (AGENT_LIST, "Need a look"))


def _agents_owner(r: Read) -> Owner | None:
    every, look, new = r.count("AI agents"), r.count("Need a look"), r.count("New agents in 30 days")
    rows = r.rows(AGENT_LIST)
    if every is None or look is None or new is None or r.facts.get("unread") or len(rows) != every:
        return None
    text = [
        "An AI agent is a small assistant that does a job by itself, such as sorting mail or answering common "
        "questions. Some have their own account, and work whether or not anybody is at a desk."
    ]
    stopped = [x for x in rows if _stopped(x)]
    reach = [x for x in rows if x["flag"] == "high" and not _stopped(x)]
    asks = []
    if reach:
        n = len(reach)
        text.append(
            f"{_start(n, 'of yours can', 'of yours can')} open email or files, or change settings, with nobody "
            "watching. That may be exactly what it's for. Somebody should be able to say so."
        )
        asks.append(
            Ask(
                "Name somebody for each agent",
                "They answer for what it does, and tell us when it's no longer needed.",
                f"Tell us who looks after {' and '.join(str(x['Agent']) for x in reach)}."
                if n <= 2
                else "Look at the list, and give us a name for each.",
            )
        )
    if stopped:
        n = len(stopped)
        text.append(
            f"Microsoft has switched {verb(n, 'one', str(n))} off itself, which it does when it sees something it "
            "doesn't allow."
        )
        asks.append(
            Ask(
                "Find out what Microsoft stopped",
                "If a job isn't getting done any more, this may be why. We'll ask whoever made it before we do "
                "anything.",
                f"Tell us if you've missed {' and '.join(str(x['Agent']) for x in stopped)}."
                if n <= 2
                else "Tell us if something has stopped working.",
            )
        )
    if look:
        story = Story(
            f"{number(look)} AI agents to check" if look != 1 else "One AI agent to check",
            f"{_start(look, 'of your AI agents needs', 'of your AI agents need')} a closer look.",
            lambda ink: pictures.robots(ink, look, every),
            "Your AI agents",
        )
    elif every:
        story = Story(
            "No AI agents to check",
            f"{_start(every, 'AI agent works', 'AI agents work')} for you, and none can reach anything private by "
            "itself.",
            lambda ink: pictures.robots(ink, 0, every),
            "Your AI agents",
        )
    else:
        story = Story(
            "No AI agents found",
            "Nobody has set up an AI agent with an account of its own.",
            None,
            "Your AI agents",
        )
        text.append("You have none at the moment. When somebody makes the first, we'll see it and ask what it's for.")
    state = {"On": "Working", "Off": "Switched off", "Switched off by Microsoft": "Stopped by Microsoft"}
    listed = [
        (
            x["Agent"],
            state.get(str(x["State"]), x["State"]),
            _reaches(x["Application permissions"]) or "Nothing by itself",
        )
        for x in [*(y for y in rows if y["flag"]), *(y for y in rows if not y["flag"])]
    ]
    table = Table("Your agents", ("Agent", "Now", "What it can open"), listed) if listed else None
    figures = [
        (f"{every:,}", verb(every, "agent in all", "agents in all"), ""),
        (f"{new:,}", "new in the last 30 days", "") if new else None,
    ]
    return Owner(story, "", text, [f for f in figures if f], [], asks, table)


AGENTS = Paper(
    letter="It shows which AI agents work in your Microsoft 365, and what each can open by itself.",
    answer=_agents_answer,
    blocks=(
        Block(
            AGENT_LIST,
            "Check what agents reach",
            "Ask whoever made it what it's for. If nobody can say, [disable it]"
            f"({AGENT_HELP}disable-agent-identities) in [Microsoft Entra](entra), under Agents, Agent identities. It "
            "can be switched on again.",
            short="Agents to check",
            colour="red",
            noun="agent",
            name="Agent",
            under=("Application permissions", "role {Admin roles}", "State", "made with {Made with}"),
            when="Created",
            only=lambda x: x["flag"] == "high" and not _stopped(x),
        ),
        Block(
            AGENT_LIST,
            "Check what Microsoft stopped",
            "Microsoft does this when an app breaks its terms. You can't switch it back on or delete it: look at [what "
            f"it did and who used it]({MANAGE_APPS}protect-against-consent-phishing), then ask whoever made it.",
            short="Stopped agents",
            colour="amber",
            noun="agent",
            name="Agent",
            under=("Application permissions", "role {Admin roles}", "made with {Made with}"),
            when="Created",
            only=_stopped,
        ),
        Block(
            AGENT_LIST,
            title="Other agents",
            how="Whether each is on, and what it can do.",
            name="Agent",
            under=("State", "Application permissions", "role {Admin roles}", "made with {Made with}"),
            when="Created",
            only=lambda x: x["flag"] != "high",
        ),
        Block(
            "What agents can reach",
            how="Every permission an agent holds. On its own means with nobody signed in.",
            short="Permissions",
            name="Permission",
            under=("API", "How"),
            when="Given",
            group="Agent",
        ),
    ),
    owner=_agents_owner,
)


PAPERS: dict[str, Paper] = {
    "sharepoint": SITES,
    "onedrive": DRIVES,
    "shared-files": SHARED,
    "site-access": ACCESS,
    "site-permissions": SITE_PERMISSIONS,
    "file-permissions": FILES,
    "teams": TEAMS,
    "files-and-mailboxes": LOG,
    "data-protection": PROTECTION,
    "deleted-items": DELETED,
    "admin-activity": ADMIN_ACTIVITY,
    "apps": APPS,
    "unused-apps": UNUSED_APPS,
    "ai-tools": AI,
    "agents": AGENTS,
}
