"""The licence papers' own checks. ``test_papers`` has the ones every paper shares."""

import pytest

from officesentry.reports.papers import PAPERS
from officesentry.reports.papers.model import Read, amount

from .test_papers_people import made, says


def _waste(r):
    """Every licence paid for, and what the listed accounts hold costs together."""
    held = sum(amount(x["Cost / month"]) or 0 for x in r.rows("Accounts to review"))
    return [str(sum(x["Purchased"] for x in r.rows("Waste by subscription"))), f"{held:,.2f}"]


def _spare(r):
    """Bought and not with anybody, from "77 of 83"."""
    used, bought = r.said("Licences in use").split(" of ")
    return [str(int(bought) - int(used))]


WORKED_OUT = {"licences": _waste, "subscriptions": _spare}


# -- what each Summary says for none, one and many ------------------------------------------------------------------


def subscriptions(used, cost, held, coming=()):
    """held: (licence, how many, what they cost a month). coming: (licence, status, when)."""
    columns = ["Licence", "Purchased", "Trial", "Cost / month"]
    return made(
        "subscriptions",
        [("Licences in use", used, ""), ("Monthly cost", cost, "")],
        {
            "Subscriptions": (columns, [[n, many, "", c] for n, many, c in held], [None] * len(held)),
            "Renewals and expiry": (
                ["Licence", "Status", "Licences", "Next renewal or end"],
                [[n, status, 5, when] for n, status, when in coming],
                [None] * len(coming),
            ),
        },
    )


@pytest.mark.parametrize(
    "report, headline, has, hasnt",
    [
        (
            subscriptions("1 of 1", "£5.00", [("Basic", 1, "£5.00")]),
            "£5.00 a month",
            "You pay for one licence, and it is with somebody",
            "Most of",
        ),
        (
            subscriptions("8 of 20", "£95.00", [("Premium", 15, "£90.00"), ("Basic", 5, "£5.00")]),
            "£95.00 a month",
            "12 licences aren't with anybody",
            "lapsing",
        ),
        (
            subscriptions("8 of 9", "Not priced", [("Premium", 9, "")], [("Visio", "Trial", "2026-07-01")]),
            "8 of 9 licences used",
            "One licence isn't with anybody",
            "Not priced",
        ),
        (subscriptions("Not checked", "£5.00", [("Basic", 1, "£5.00")]), "", "", "£"),
    ],
)
def test_what_licences_cost_with_and_without_prices(report, headline, has, hasnt):
    said = says(report)
    assert said.startswith(headline) and has in said and hasnt not in said


def test_a_trial_is_something_to_decide_and_a_renewal_something_to_plan():
    ends = [("Visio", "Trial", "2026-07-01"), ("Basic", "Active", "2026-08-01")]
    owner = PAPERS["subscriptions"].owner(Read(subscriptions("1 of 1", "£5.00", [("Basic", 1, "£5.00")], ends)))
    assert [a.title for a in owner.asks] == ["Decide on what's about to stop", "Plan the renewal with us"]
    assert "Visio" in owner.asks[0].you and [r[3] for r in owner.table.rows] == ["Trial", "Renews or ends"]


@pytest.mark.parametrize(
    "gone, swapped, month, headline",
    [
        (0, 0, "£0.00", "No cheaper licences found"),
        (1, 0, "£5.00", "£5.00 a month to save"),
        (0, 1, "Not priced", "One licence to change"),
        (4, 12, "£50.00", "£50.00 a month to save"),
    ],
)
def test_right_sizing_says_which_licences_and_only_saves_money_it_knows(gone, swapped, month, headline):
    n = gone + swapped
    rows = [["a@b.example", "Standard", w, "£1.00"] for w in ["Remove the licence"] * gone + ["Basic"] * swapped]
    tiles = [("People who could move", n, ""), ("Saving / month", month, ""), ("Saving / year", "£60.00", "")]
    columns = ["Person", "Has", "Could move to", "Saving / month"]
    report = made("licence-rightsizing", tiles, {"Could move to a cheaper licence": (columns, rows, [None] * n)})
    said = says(report)
    assert said.startswith(headline) and ("£" in said) == ("£" in month and n > 0)
    assert len(PAPERS[report.key].owner(Read(report)).asks) == bool(gone) + bool(swapped)


@pytest.mark.parametrize(
    "now, before, cost, given, taken, headline, has",
    [
        (1, 1, "No change", 0, 0, "Same number of licences", "nobody was given a licence"),
        (9, 8, "+£5.00", 1, 0, "One more licence", "one more than on 1 May, and £5.00 a month more"),
        (8, 20, "-£60.00", 0, 12, "12 fewer licences", "12 licences were taken back, and none was given out"),
        (8, 7, "Not priced", 3, 2, "One more licence", "3 licences were given to somebody and two were taken back"),
    ],
)
def test_licence_changes_up_down_and_the_same(now, before, cost, given, taken, headline, has):
    tiles = [
        ("Change in licences bought", now - before, f"{now} now, {before} on 1 May"),
        ("Change in monthly cost", cost, ""),
        ("Assigned in the last 30 days", given, ""),
        ("Removed in the last 30 days", taken, ""),
    ]
    said = says(made("licence-changes", tiles))
    assert said.startswith(headline) and has in said


def test_licence_changes_gives_up_without_a_month_to_compare():
    assert says(made("licence-changes", [("Change in licences bought", "Not known yet", "")])) == ""


@pytest.mark.parametrize(
    "active, licensed, headline",
    [
        (1, 1, "Everybody uses Microsoft 365"),
        (30, 30, "Everybody uses Microsoft 365"),
        (1, 2, "One person uses nothing"),
        (9, 30, "21 people use nothing"),
    ],
)
def test_usage_counts_who_used_nothing(active, licensed, headline):
    table = (["Service", "Active", "Licensed", "Active share"], [["Email", active, licensed, "90%"]], [None])
    report = made("usage", [("Active people", "90%", f"{active} of {licensed} licensed")], {"Usage by service": table})
    assert says(report).startswith(headline)


@pytest.mark.parametrize(
    "people, using, cost, charged, headline",
    [
        (0, "", "£0.00", 0, "Nobody has Copilot yet"),
        (1, "1 of 1 people", "£0.00", 0, "Everybody with Copilot uses it"),
        (12, "12 of 12 people", "£0.00", 1, "Everybody with Copilot uses it"),
        (1, "0 of 1 people", "£24.00", 0, "One person isn't using Copilot"),
        (30, "11 of 30 people", "Not priced", 2, "19 people aren't using Copilot"),
        (
            3,
            "0 of 3 people",
            "£24.00",
            0,
            "Three people aren't using Copilot. Three people aren't using Copilot Not one of the three people",
        ),
        (3, "Microsoft hasn't said", "£0.00", 0, ""),
        ("Not checked", "", "", 0, ""),
    ],
)
def test_copilot_for_nobody_one_and_many(people, using, cost, charged, headline):
    tiles = [
        ("People with Copilot", people, ""),
        ("Using Copilot", "", using),
        ("Unused Copilot cost / month", cost, ""),
    ]
    charges = {"Copilot Business extra charges": (["What"], [["Pay as you go"]] * charged, [None] * charged)}
    said = says(made("copilot", tiles, charges))
    assert said.startswith(headline) and bool(said) == bool(headline)
    assert ("£24.00" in said) == (cost == "£24.00") and "Not priced" not in said
    assert ("Set a limit" in said) == bool(charged)


@pytest.mark.parametrize(
    "stands, headline, words",
    [
        ([("Nothing", None)], "Nothing found to fix first", "Nothing we checked needs doing first"),
        ([("Not known: it couldn't be read", None)], "Nothing found to fix first", "We couldn't check everything"),
        ([("1 site", "medium")], "Tidy up before Copilot", "one thing to put right"),
        ([("1 site", "medium")] * 2 + [("Nothing", None)], "Tidy up before Copilot", "two things to put right"),
    ],
)
def test_ready_for_copilot_says_when_it_couldnt_look(stands, headline, words):
    tiles = [(w, 0, "") for w in ("Sites anyone here can open", "Files shared with everyone", "Sites with no owner")]
    rows, flags = [["Open sites", w] for w, _ in stands], [f for _, f in stands]
    said = says(
        made("copilot-ready", tiles, {"Before you switch it on": (["What to check", "Where it stands"], rows, flags)})
    )
    assert said.startswith(headline) and words in said


@pytest.mark.parametrize(
    "numbers, idle, without, headline",
    [
        (0, 0, 0, "No phone numbers here"),
        (1, 0, 0, "Every number is used"),
        (1, 1, 1, "One spare number"),
        (40, 12, 2, "12 spare numbers"),
        (5, "Not known", 0, ""),
    ],
)
def test_phone_numbers_none_one_and_many(numbers, idle, without, headline):
    tiles = [
        ("Phone numbers", numbers, ""),
        ("Unused phone numbers", idle, ""),
        ("Calling Plans without a number", without, "£18.00 a month"),
    ]
    said = says(made("phone-numbers", tiles))
    assert said.startswith(headline) and bool(said) == bool(headline) and ("£18.00" in said) == bool(without)


@pytest.mark.parametrize(
    "abroad, cost, headline, has, hasnt",
    [
        ([0], "£2.00", "£2.00 on calls", "One person rang", "of them called"),
        ([0, 0], None, "18 phone calls made", "none of the calls went abroad", "£"),
        ([3, 1], "£2.00", "£2.00 on calls", "all of them called abroad", "none of"),
        ([3, 0, 0], None, "27 phone calls made", "one of them called abroad", "£"),
        (None, None, "18 phone calls made", "Two people rang", "abroad"),  # Microsoft can't say where calls went
    ],
)
def test_calls_abroad_are_only_mentioned_when_microsoft_traces_them(abroad, cost, headline, has, hasnt):
    traced = abroad is not None
    columns = [
        "Person",
        "Name",
        "Calls made",
        *(["Calls abroad"] if traced else []),
        *(["Cost in all"] if cost else []),
    ]
    rows = [
        [f"p{i}@acme.example", f"P{i}", 9, *([a] if traced else []), *([cost] if cost else [])]
        for i, a in enumerate(abroad or [0, 0])
    ]
    tiles = [("Calls made", 9 * len(rows), "80 minutes in and out since 1 Apr 2026")]
    tiles += [("Cost last month", cost, "May 2026; £1.00 so far this month")] if cost else []
    said = says(made("phone-calls", tiles, {"Who made the calls": (columns, rows, [None] * len(rows))}))
    assert said.startswith(headline) and has in said and hasnt not in said


@pytest.mark.parametrize(
    "have, headline", [(7, "All seven tools included"), (6, "One tool not included"), (0, "Seven tools not")]
)
def test_licence_features_all_some_and_none(have, headline):
    rows = [["Intune", "Yes" if k < have else "No"] for k in range(7)]
    table = {"What your licences cover": (["Feature", "Covered"], rows, [None] * 7)}
    assert says(made("licence-features", [("Features covered", f"{have} of 7", "")], table)).startswith(headline)
