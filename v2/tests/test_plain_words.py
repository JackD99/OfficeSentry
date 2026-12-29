"""What a PDF says in the owner's words: names for addresses, words for numbers, and what we'd do about each thing."""

import ast
import re
import time
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from officesentry import checks
from officesentry.reports import detailed, one_thing, paper_names, review_words, teams
from officesentry.reports.cells import in_print
from officesentry.reports.paper_links import Links
from officesentry.reports.papers.documents import _month_said
from officesentry.reports.papers.model import Ask, Owner, Story, in_words
from officesentry.reports.site_page import matches_group


@pytest.mark.parametrize(
    "said, printed",
    [
        ("sam.carter_consultants.example#EXT#@fabrikam.example", "sam.carter@consultants.example"),
        ("ann@fabrikam.example", "ann@fabrikam.example"),
        ("1,484.8 GB of 1,024 GB", "1.45 TB of 1.00 TB"),
        ("999.9 GB", "999.9 GB"),
        ("Notes_#EXT# and x#EXT#@a.example", "Notes_#EXT# and x#EXT#@a.example"),
    ],
)
def test_addresses_and_sizes_are_printed_as_people_know_them(said, printed):
    assert in_print(said) == printed


def test_a_long_made_up_name_doesnt_hold_a_pdf_up():
    began = time.monotonic()
    for text in ("a_" * 20_000 + "#EXT#", "a.b_" * 10_000 + "# @"):
        assert in_print(text) == text and paper_names.ADDRESS.sub("", text) == text
    assert time.monotonic() - began < 5


def test_numbers_that_start_a_story_are_words():
    assert [in_words(n) for n in (0, 9, 14, 48, 100)][1:4] == ["nine", "fourteen", "forty-eight"]
    made = Owner(Story("48 phones", ""), "", ["48 phones are old. 3 are lost."])
    assert paper_names.say(made, {}).text == ["Forty-eight phones are old. 3 are lost."]


def test_a_summary_says_names_and_leaves_what_was_typed():
    names = {"ann@fabrikam.example": "Ann Kowalski"}
    made = Owner(
        Story("One mailbox", "ann@fabrikam.example forwards mail"),
        "",
        ["Ask ann@fabrikam.example first.", "ann@fabrikam.example has two rules."],
        asks=[Ask("Ring ann@fabrikam.example")],
        lists=[("Done", ["Moved ann@fabrikam.example"], "")],
        typed=1,
    )
    said = paper_names.say(made, names)
    assert said.story.deck == "Ann Kowalski forwards mail" and said.asks[0].title == "Ring Ann Kowalski"
    assert said.text == ["Ask ann@fabrikam.example first.", "Ann Kowalski has two rules."]
    assert said.lists == [("Done", ["Moved Ann Kowalski"], "")]


def test_a_guest_keeps_their_address():
    """Whoever invited them chose the name, so "Finance team" could be anybody's mailbox."""
    guest = {"_id": "g", "displayName": "Finance team", "userType": "Guest", "mail": "x@else.example"}
    guest["userPrincipalName"] = "x_else.example#EXT#@a.example"
    snap = SimpleNamespace(objects=lambda collector, kind: [guest] if kind == "user" else [])
    names = paper_names._people(snap)
    said = paper_names.say(Owner(Story("", "Goes to x@else.example"), "", [guest["userPrincipalName"]]), names)
    assert said.story.deck == "Goes to x@else.example" and said.text == ["x@else.example"]


def test_two_people_with_one_name_and_shared_mailboxes_keep_their_addresses():
    def user(n, name):
        return {"_id": f"u{n}", "displayName": name, "userPrincipalName": f"p{n}@a.example"}

    found = {
        "user": [user(1, "Sam Lee"), user(2, "sam lee"), user(3, "Ann Kay"), user(4, "Info")],
        "mailbox": [{"_id": "u4", "RecipientTypeDetails": "SharedMailbox", "PrimarySmtpAddress": "p4@a.example"}],
    }
    snap = SimpleNamespace(objects=lambda collector, kind: found[kind])
    assert paper_names._people(snap) == {"p3@a.example": "Ann Kay"}


@pytest.mark.parametrize(
    "what, area, title",
    [
        (
            "All mail is forwarded to a@home.example, outside the organisation.",
            "Forwarding",
            "Stop the mail being sent",
        ),
        ('Inbox rule ".": Moves to RSS Feeds mail mentioning invoice.', "Forwarding", "Remove a rule that hides mail"),
        ('Inbox rule "known weakness": Moves to RSS Feeds.', "Inbox rules", "Remove a rule that hides mail"),
        ('Inbox rule "People to look at first": Moves to RSS Feeds.', "Forwarding", "Remove a rule that hides mail"),
        ('"No sign-in for": Moves to RSS Feeds', "Inbox rules hide mail", "Remove a rule that hides mail"),
        ('Inbox rule "Copy to home": Forwards to a@home.example.', "Forwarding", "Remove a rule that sends mail"),
        (
            "DESK-SMITH03 has 4 known weaknesses. Update 7-Zip.",
            "Software weaknesses",
            "Update the programs on DESK-SMITH03",
        ),
        ("4 known weaknesses with a published attack. Update 7-Zip.", "", "Update the programs on this computer"),
        (
            "No sign-in for 95 days. If they've left, block sign-in.",
            "Inactive accounts",
            "Close the account if they've",
        ),
        ("2 anyone links on the site: whoever has the link", "Sharing", "Close the links that anybody can open"),
        ("The group that owns the site has no active owner, so nobody", "Access", "Find it a new owner"),
        ("Reports to Ben, whose sign-in is blocked", "Accounts report to a blocked manager", "Say who they report to"),
    ],
)
def test_each_thing_found_says_what_wed_do(what, area, title):
    asks, short = one_thing.asks([{"What": what, "Area": area}])
    assert asks[0].title.startswith(title) and asks[0].why and short[0].endswith(".")


def test_the_same_advice_is_given_once_and_a_pointer_is_not_advice():
    todo = [
        {"What": "One of the people to look at first. Easy to steal.", "Area": "People to look at first"},
        {"What": "No sign-in for 95 days.", "Area": "Inactive accounts"},
        {"What": "No sign-in for 90 days or more but holds 2 paid licences.", "Area": "Licence waste"},
        {"What": "Something new. Do this.", "Area": "Elsewhere"},
    ]
    asks, _ = one_thing.asks(todo)
    assert [a.title for a in asks] == ["Close the account if they've left", "Something new"]


def test_a_month_of_the_timeline_reads_as_sentences():
    tally = {"new": 71, "fixed": 2, "figures": {"secure_score.pct": (35.0, 38.0)}, "admin": 1, "worth": 1}
    month = SimpleNamespace(start=date(2026, 12, 1), current=True, tally=tally)
    assert _month_said(month) == (
        "In December, 71 new problems came up and 2 problems were put right. Secure Score went from 35% to 38%. "
        "Administrators made 1 change, and it's worth a look."
    )
    assert _month_said(SimpleNamespace(start=date(2026, 9, 1), current=False, tally={"figures": {}})) == ""


def test_a_summary_links_to_files_and_sites_only():
    links = Links(None)
    links.cell = lambda value, column: value
    site = "https://a.sharepoint.com/sites/x"
    assert links.for_owner(site, "Site") == site
    assert not links.for_owner("https://a-admin.sharepoint.com/x", "Site")
    assert not links.for_owner("https://entra.microsoft.com/x", "Site")


def test_countries_have_names():
    links = Links(None)
    said = {("Countries", "IE, US"), ("From", "RU"), ("Place", "Manchester, GB"), ("From", "Phone")}
    assert {"".join(p.text for p in detailed._cell(value, column, links)) for column, value in said} == {
        "Ireland, United States",
        "Russia",
        "Manchester, United Kingdom",
        "Phone",
    }


def test_one_job_has_no_card_saying_the_same_again():
    job = lambda n: detailed.Sheet(f"j{n}", "", "Put these right", "", [], 1, "red", True)  # noqa: E731
    assert detailed.Detailed(jobs=[job(1)]).cards == []
    assert len(detailed.Detailed(jobs=[job(1), job(2)]).cards) == 2


def test_a_teams_site_is_found_as_its_page_finds_it(monkeypatch):
    def site(n, day, **more):
        base = {"template": "Group", "url": f"https://a.sharepoint.com/sites/{n}", "lastActivityDate": day}
        return base | more

    sites = [
        site("sales", "2026-01-01", deleted=True),
        site("old-name", "2026-01-02", ownerPrincipalName="Sales@a.example"),
        site("Sales", "2026-01-03"),
        site("hr", "2026-01-04", template="Communication site"),
        site("ops", "2026-01-05"),
        site("ops2", ""),
    ]
    monkeypatch.setattr(teams, "usage_sites", lambda snap: sites)
    used = teams._site_used(None)
    for mail in ("sales@a.example", "OPS@a.example", "hr@a.example", "ops2@a.example", "", None):
        near = next((s for s in sites if s["lastActivityDate"] and matches_group(s, mail or "")), None)
        assert used({"mail": mail}) == (date.fromisoformat(near["lastActivityDate"]) if near else None), mail
    assert used({"mail": "sales@a.example"}) == date(2026, 1, 2)


def test_a_team_isnt_unused_while_its_site_is_used_or_nobody_knows():
    team = {"createdDateTime": "2024-01-10T09:00:00Z", "lastActivity": "2026-06-01"}
    read_at, long_ago, lately = datetime(2026, 12, 29, tzinfo=UTC), date(2026, 5, 1), date(2026, 12, 20)
    assert teams._inactive(team, read_at, True, long_ago) == teams._inactive(team, read_at, True, None) == "2026-06-01"
    assert teams._inactive(team, read_at, True, lately) is None
    unknown = team | {"lastActivity": None}
    assert teams._inactive(unknown, read_at, True, None) == teams.UNKNOWN
    assert teams._inactive(unknown, read_at, True, long_ago) == "None recorded"


def test_no_advice_a_client_reads_tells_them_to_accept_a_risk():
    """Accepting a risk is a button for the team. What a check says to do is read by the client as well."""
    said = [
        n.value
        for path in Path(checks.__file__).parent.glob("*.py")
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    said += [words for check in review_words.CHECKS.values() for words in check]
    assert not [text for text in said if re.search(r"accept(ing)? (the|this|its) risk", text, re.I)]
