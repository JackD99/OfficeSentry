"""The people and group papers' own checks: figures a Summary adds up, and what it says for none, one and many."""

import re
from datetime import UTC, datetime

import pytest

from officesentry.coverage import CARE
from officesentry.reports import cover_pictures
from officesentry.reports.data_reports import DataReport, Section, Tile
from officesentry.reports.papers import PAPERS
from officesentry.reports.papers.model import Read

from .paperdata import demo, summary_words  # noqa: F401 - demo is a fixture


def _idle(r):
    return [str(len(r.rows("Inactive members")) + len(r.rows("Inactive guests")))]


def _tidy(r):
    tables = ("Role-assignable groups", "Dynamic groups", "Expiring soon", "Blocked members", "Empty groups")
    return [str(sum(bool(x["flag"]) for t in (*tables, "Groups inside groups") for x in r.rows(t)))]


def _rooms(r):
    return [str(sum(bool(str(x["Guests"] or "")) for x in r.rows("By team or group")))]


WORKED_OUT = {"inactive": _idle, "group-structure": _tidy, "group-membership": _rooms}


def made(key: str, tiles=(), tables=None, facts=None) -> DataReport:
    """A report with only these figures, (label, value, small words), and tables, {title: (columns, rows, flags)}."""
    r = DataReport(key, "A report", "What it says.", {"id": 1, "name": "Acme"}, datetime(2026, 6, 1, tzinfo=UTC))
    r.tiles = [Tile(label, value, foot) for label, value, foot in tiles]
    for title, (columns, rows, flags) in (tables or {}).items():
        s = Section(title, columns)
        for row, flag in zip(rows, flags, strict=True):
            s.add(row, flag)
        r.sections.append(s)
    r.facts = facts or {}
    return r


def says(report: DataReport) -> str:
    """Its Summary's words, once its cover has been drawn, or "" when it gives up."""
    found = PAPERS[report.key].owner(Read(report))
    if found is None:
        return ""
    if found.story.picture:
        assert found.story.picture(cover_pictures.ink("#2a4a6e")).startswith("<svg")
    words = f"{found.story.headline}. {summary_words(found)}"
    assert "—" not in words and "None" not in words.split() and "  " not in words, words
    assert len(found.story.headline.split()) <= 5 and len(found.asks) <= 3 and len(found.figures) <= 4
    assert not re.search(
        r"(?<! of )\b(One|one|1) (accounts|people|guests|groups|teams|organisations|numbers|licences)\b", words
    )
    return words


# -- people to look at first ---------------------------------------------------------------------------------------


def first(wrong, damage, easy):
    rows = [("Something looks wrong now", wrong), ("Could do a lot of damage", damage), ("Easy to steal", easy)]
    total = "Not known" if "Not known" in (wrong, damage, easy) else wrong + damage + easy
    columns = ["Account", "Name", "Department", "Why first", "What stands out", "Last sign-in"]
    who = [
        [f"p{n}@acme.example", f"P{n}", "", why, "Sends mail to a@b.example. Another thing.", "Never"]
        for why, many in rows
        for n in range(many if isinstance(many, int) else 0)
    ]
    tiles = [("People to look at first", total, "Of 40 people who can sign in"), *((w, n, "") for w, n in rows)]
    looked = (["What", "How it went", "Report"], [["Devices", "Looked at", ""]], [None])
    return made(
        "people-first", tiles, {"Who to look at": (columns, who, ["high"] * len(who)), "What was looked at": looked}
    )


@pytest.mark.parametrize(
    "counts, headline",
    [
        ((1, 0, 0), "One account looks wrong"),
        ((12, 3, 4), "12 accounts look wrong"),
        ((0, 1, 5), "One powerful account to protect"),
        ((0, 0, 1), "One easily stolen account"),
        ((0, 0, 0), "Nobody found to worry about"),
    ],
)
def test_who_to_ask_first_goes_by_the_most_serious_reason(counts, headline):
    assert says(first(*counts)).startswith(headline)


def test_nobody_stands_out_isnt_said_when_that_isnt_known():
    assert says(first("Not known", 0, 0)) == ""
    assert PAPERS["people-first"].answer(Read(first("Not known", 0, 0))) is None


def test_the_table_gives_the_first_reason_whole():
    table = PAPERS["people-first"].owner(Read(first(1, 0, 0))).table
    assert table.rows == [("P0", "Sends mail to a@b.example")]


# -- inactive accounts ---------------------------------------------------------------------------------------------


def inactive(members, guests, waiting=0, off=0):
    a = ["Account", "Inactive for", "Last sign-in", "Days", "Licences", "Admin roles"]
    g = ["Guest", "Inactive for", "Last sign-in", "Days", "Licences", "Admin roles"]
    row = lambda n: [f"x{n}@acme.example", "Over a year", "Never", 400, "", ""]  # noqa: E731
    many = lambda n: n if isinstance(n, int) else 0  # noqa: E731
    return made(
        "inactive",
        [
            ("Inactive members", members, f"{members} with a paid licence"),
            ("Inactive guests", guests, "No sign-in for 90+ days, or never"),
            ("Invitations never accepted", waiting, ""),
            ("Disabled but still assigned", off, ""),
        ],
        {
            "Inactive members": (a, [row(n) for n in range(many(members))], ["low"] * many(members)),
            "Inactive guests": (g, [row(n) for n in range(many(guests))], ["low"] * many(guests)),
        },
    )


@pytest.mark.parametrize(
    "counts, headline",
    [
        ((1, 0), "One account nobody uses"),
        ((40, 30, 2, 1), "70 accounts nobody uses"),
        ((0, 0, 0, 1), "Finish closing old accounts"),
        ((0, 0), "Every account is used"),
    ],
)
def test_inactive_accounts_none_one_and_many(counts, headline):
    assert says(inactive(*counts)).startswith(headline)


def test_sign_ins_nobody_could_read_arent_good_news():
    assert says(inactive("Not checked", "Not checked")) == ""


# -- new starters --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statuses, headline",
    [
        ({}, "Nobody new has joined"),
        ({"All set": 1}, "Your new starter is ready"),
        ({"All set": 3, "Not started yet": 1}, "Your new starters are ready"),
        ({"Something left to do": 1}, "One new starter isn't ready"),
        ({"Something left to do": 2, "All set": 9}, "Two new starters aren't ready"),
        ({"Nothing found, but not everything was checked": 1, "All set": 2}, "Nothing missing so far"),
    ],
)
def test_new_starters_say_ready_only_when_everything_was_checked(statuses, headline):
    assert says(made("new-starters", facts={"statuses": statuses})).startswith(headline)


# -- leavers -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "still, closed, headline",
    [
        (0, 0, "No leavers to close"),
        (0, 1, "Every leaver is fully closed"),
        (1, 0, "One leaver not fully closed"),
        (14, 3, "14 leavers not fully closed"),
    ],
)
def test_leavers_none_one_and_many(still, closed, headline):
    tiles = [("Leavers with something open", still, ""), ("Leavers fully closed", closed, "")]
    assert says(made("leavers", tiles)).startswith(headline)


# -- guests --------------------------------------------------------------------------------------------------------


def guests(n, stale, invite="Admins and members", sharing="Existing guests only", seen="2026-01-02"):
    rows = [[f"g{k}@b.example", f"G{k}", "b.example", "Accepted", seen] for k in range(n)]
    return made(
        "guests",
        [("Guests", n, ""), ("Guests to review", stale, "")],
        {
            "External access settings": (
                ["Setting", "Value"],
                [["Who can invite guests", invite], ["SharePoint and OneDrive sharing", sharing]],
                [None, None],
            ),
            "Guest accounts": (
                ["Guest", "Name", "From", "Invitation", "Last sign-in"],
                rows,
                ["low"] * stale + [None] * (n - stale),
            ),
        },
    )


@pytest.mark.parametrize(
    "report, headline",
    [
        (guests(1, 1), "One guest not seen lately"),
        (guests(12, 4), "Four guests not seen lately"),
        (guests(3, 1, seen="Unknown"), "One unanswered invitation"),
        (guests(3, 0, invite="Everyone, including guests"), "Outside access is too open"),
        (guests(0, 0, sharing="Anyone, including anonymous links"), "Outside access is too open"),
        (guests(2, 0), "No guests to question"),
        (guests(0, 0), "No guests here"),
    ],
)
def test_guests_and_who_can_invite_them(report, headline):
    assert says(report).startswith(headline)


# -- outside organisations -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statuses, headline",
    [
        ([], "No outside organisations found"),
        ([("No account here", None)], "Nothing found out of place"),
        ([("Gets mail automatically", "high")], "One outside organisation to check"),
        (
            [("Holds an admin role", "high")] * 2 + [("No account used for 90 days", "medium")] * 9,
            "11 outside organisations to check",
        ),
    ],
)
def test_outside_organisations_none_one_and_many(statuses, headline):
    rows = [
        [f"o{n}.example", 1, ["Files and folders", "Account here"], "Never", s] for n, (s, _) in enumerate(statuses)
    ]
    flags = [f for _, f in statuses]
    tiles = [
        ("Outside organisations", len(rows), f"{len(rows)} people between them"),
        ("To look at first", sum(map(bool, flags)), ""),
    ]
    table = {"Outside organisations": (["Organisation", "People", "Through", "Last sign-in", "Status"], rows, flags)}
    report = made("outside-organisations", tiles, table)
    assert says(report).startswith(headline)
    if rows:
        assert PAPERS[report.key].owner(Read(report)).table.rows[0][1] == "Shared files and an account"


# -- groups --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "counts, headline",
    [
        ((0, 0, 0, 0), "No teams yet"),
        ((1, 1, 0, 1), "Nobody in charge"),
        ((40, 12, 3, 0), "Nobody in charge"),
        ((1, 0, 1, 0), "One group with one owner"),
        ((5, 0, 0, 1), "One group nobody uses"),
        ((5, 0, 0, 0), "Every team has two owners"),
        ((1, 0, 0, 0), "Every team has two owners"),
        (("Not known", 0, 0, 0), ""),
    ],
)
def test_groups_and_who_looks_after_them(counts, headline):
    labels = ("Teams and groups", "Teams and groups without an owner", "Only one owner", "Unused Microsoft 365 groups")
    said = says(made("groups", [(w, n, "") for w, n in zip(labels, counts, strict=True)]))
    assert said.startswith(headline) and bool(said) == bool(headline)


@pytest.mark.parametrize("n, with_guest", [(1, 0), (1, 1), (14, 11)])
def test_group_membership_counts_the_groups_with_a_guest(n, with_guest):
    rows = [[f"G{k}", "Team", 3, "x@b.example" if k < with_guest else ""] for k in range(n)]
    tiles = [("People in at least one", 1, ""), ("People in none", 1, "")]
    table = {"By team or group": (["Name", "Kind", "Members", "Guests"], rows, [None] * n)}
    said = says(made("group-membership", tiles, table))
    assert ("from outside" in said.split(".")[1]) == bool(with_guest)


def structure(guests=0, empty=0, expiring=0):
    every = (["Group"], [["A"], ["B"]], [None, None])
    return made(
        "group-structure",
        tables={
            "Every group": every,
            "Role-assignable groups": (["Group", "Members", "Guests"], [["A", 2, 1]] * guests, ["medium"] * guests),
            "Empty groups": (["Group"], [["B"]] * empty, ["low"] * empty),
            "Expiring soon": (["Group", "Expires", "Owners"], [["B", "2027-01-01", ""]] * expiring, ["low"] * expiring),
        },
    )


@pytest.mark.parametrize(
    "report, headline",
    [
        (structure(guests=1), "A guest among administrators"),
        (structure(guests=2, empty=1, expiring=1), "Guests among administrators"),
        (structure(empty=1), "One group problem to fix"),
        (structure(empty=2, expiring=9), "11 group problems to fix"),
        (structure(), "Your groups are in order"),
    ],
)
def test_group_structure_says_the_worst_first(report, headline):
    assert says(report).startswith(headline)


# -- all users -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "blocked, paid, lost, headline",
    [
        (0, "", 0, "30 accounts on your list"),
        (2, "1 still licensed", 0, "Switched-off accounts to tidy up"),
        (12, "", 3, "Switched-off accounts to tidy up"),
    ],
)
def test_all_users_only_mentions_loose_ends_there_are(blocked, paid, lost, headline):
    tiles = [
        ("Accounts", 30, ""),
        ("Sign-in blocked", blocked, paid),
        ("Report to a blocked manager", lost, ""),
        ("Members with no manager", 0, ""),
    ]
    said = says(made("all-users", tiles))
    assert said.startswith(headline) and ("licence" in said.split("What we", 1)[0].split("we'd", 1)[0]) == bool(paid)


# -- MFA coverage --------------------------------------------------------------------------------------------------

EMERGENCY = "What it means. " + CARE["emergency"]["mfa"]


def mfa(safe=2, **gaps):
    """``gaps``: what each account's gap is, or (gap, what it means), by the account's name."""
    columns = ["Account", "Admin roles", "Gap", "MFA set up", "Required by", "Excluded from", "What it means"]
    rows = []
    for who, said in gaps.items():
        gap, means = said if isinstance(said, tuple) else (said, "What it means.")
        rows.append([who, "", gap, "", "", "", means])
    return made(
        "mfa",
        [("Fully protected", f"{safe} of {safe + len(gaps)}", "")],
        {"Accounts with a gap": (columns, rows, ["medium"] * len(rows))},
    )


def _jobs(report) -> dict[str, list[str]]:
    rows = Read(report).rows("Accounts with a gap")
    blocks = [b for b in PAPERS["mfa"].blocks if b.table == "Accounts with a gap"]
    return {b.short: found for b in blocks if (found := [r["Account"] for r in rows if b.only(r)])}


WAITS, WRONG = "Required, not set up", "Set up, but not the kind required"


def test_somebody_with_the_wrong_kind_of_mfa_isnt_said_to_have_none():
    words = says(mfa(a=WAITS, b=WAITS, c="No MFA", d=WRONG))
    assert words.startswith("3 without a second step.") and "Three of your 6 people don't have" in words
    owner = PAPERS["mfa"].owner(Read(mfa(a=WAITS, b=WAITS, c="No MFA", d=WRONG)))
    assert ("4", "still to do", "") in owner.figures and len(owner.table.rows) == 4
    assert any("passkey, a security key or Windows Hello" in a.why for a in owner.asks)
    assert "Everybody has a second step" in says(mfa(d=WRONG))
    [weak] = [b for b in PAPERS["mfa"].blocks if b.short == "Wrong method"]
    assert "a passkey, a security key or Windows Hello" in weak.how and "or the Authenticator app" not in weak.how


def test_one_protected_person_has_and_two_have():
    assert "One of your 2 people has a second step when they sign in, and is always" in says(mfa(1, a=WAITS))
    assert "Two of your 3 people have a second step when they sign in, and are always" in says(mfa(2, a=WAITS))


def test_a_service_account_isnt_told_to_set_mfa_up():
    report = mfa(svc=(WAITS, "What it means. " + CARE["service"]["mfa"]))
    words = says(report)
    assert "on their own phone" not in words and "a program uses" in words
    assert _jobs(report) == {"Service accounts": ["svc"]}
    both = mfa(svc=(WAITS, "What it means. " + CARE["service"]["mfa"]), ann=WAITS, key=("No MFA", EMERGENCY))
    assert _jobs(both) == {"No MFA": ["key"], "Service accounts": ["svc"], "Not set up": ["ann"]}
    assert "One person has been told to set it up" in says(both)


def test_a_gap_it_doesnt_know_is_left_to_the_report():
    assert says(mfa(a=WAITS, b="Unknown")) == ""
