"""The papers about computers, phones, Azure and Microsoft's notices: their own checks. ``test_papers`` has the ones
every paper shares."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from officesentry import deadlines
from officesentry.reports.data_reports import DataReport, Many, Section, Tile
from officesentry.reports.papers import devices
from officesentry.reports.papers.model import Read

from .paperdata import demo, summary_words  # noqa: F401 - demo is a fixture


def _weaknesses(r):
    """What the three biggest updates close together, and what's left."""
    counts = sorted((x["Weaknesses"] for x in r.rows("Updates that close the most")), reverse=True)
    every = r.count("Known weaknesses")
    return [f"{sum(counts[:3]):,}", f"{every - sum(counts[:3]):,}"]


def _policies(r):
    """Every policy for the devices, and how many of them somebody has."""
    tables = ("Compliance policies", "Configuration profiles", "Endpoint security and settings catalog")
    every = sum(len(r.rows(t)) for t in (*tables, "App protection for phones"))
    return [str(every), str(every - r.count("Policies assigned to nobody"))]


def _started(r):
    """The computers that have been started, set up or not."""
    states = [x["State"] for x in r.rows("Autopilot computers")]
    return [str(len(states) - states.count("Never set up"))]


# What a row says when another table's job has it: the recovery keys to save, and the threats to remove.
ELSEWHERE = {
    "laptop-protection": "Threat to deal with",
}
WORKED_OUT = {"software-weaknesses": _weaknesses, "autopilot": _started, "intune-policies": _policies}


def report(tiles: dict, **tables) -> Read:
    """A report with these figures and, by a table's title with underscores, its rows as {column: cell}."""
    made = DataReport("made-up", "Made up", "", {"name": "Contoso"}, datetime(2026, 12, 28, tzinfo=UTC))
    made.tiles = [Tile(k, v) for k, v in tiles.items()]
    for title, rows in tables.items():
        columns = list(dict.fromkeys(c for row in rows for c in row if c != "flag"))
        table = Section(title.replace("_", " "), columns)
        for row in rows:
            table.add([row.get(c, "") for c in columns], row.get("flag"))
        made.sections.append(table)
    return Read(made)


def words(found) -> str:
    return summary_words(found)


# -- the Detailed PDF ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(devices.PAPERS))
def test_every_flagged_row_is_in_a_job_or_a_list(demo, key):  # noqa: F811
    paper = devices.PAPERS[key]
    for made in demo.reports(key):
        read = Read(made)
        for title in {b.table for b in paper.blocks}:
            picks = [b.only for b in paper.blocks if b.table == title]
            left = [r for r in read.rows(title) if r["flag"] and not any(p is None or p(r) for p in picks)]
            left = [r for r in left if ELSEWHERE.get(key) not in (r.get("Problems"), r.get("Protection"))]
            assert not left, (title, made.tenant["name"], left[:3])


# -- the Summary, when figures are small or missing ------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(devices.PAPERS))
def test_a_summary_gives_up_when_nothing_was_read(key):
    assert devices.PAPERS[key].owner(report({})) is None


@pytest.mark.parametrize("key", sorted(devices.PAPERS))
def test_a_summary_never_calls_an_unread_figure_good_news(demo, key):  # noqa: F811
    for made in demo.reports(key):
        unread = {k: [replace(t, value="Not known") for t in getattr(made, k)] for k in ("tiles", "highlights")}
        assert devices.PAPERS[key].owner(Read(replace(made, **unread))) is None, made.tenant["name"]


def _phones(live=0, waiting=0, old=0, every=5):
    why = ["Still syncing mail although the person's sign-in is blocked"] * live
    why += ["Waiting for an admin to allow or block it"] * waiting + ["Not synced for 120 days"] * old
    rows = [{"Mailbox": "a@contoso.example", "Device": "iPhone", "Why": Many([w])} for w in why]
    tiles = {
        "Mobile devices": every,
        "Leavers' devices": live,
        "Waiting for approval": waiting,
        "Not synced in 90 days": old,
    }
    return report(tiles, Devices_that_need_attention=rows)


def test_a_client_with_one_of_something_is_told_about_it_as_one():
    assert devices._of(1, 1, "laptop") == "Your only laptop"
    assert devices._of(2, 2, "laptop") == "All 2 of your laptops"
    assert devices._of(1, 2, "laptop") == "One of your 2 laptops"


def test_phones_say_the_worst_thing_first():
    owner = devices.PAPERS["mobile-devices"].owner
    assert owner(_phones(live=1, old=2)).story.deck.startswith("One phone still gets company email")
    assert "Two of the 5 phones" in owner(_phones(old=2)).story.deck
    assert "One of the 5 phones with company email is waiting" in owner(_phones(waiting=1)).story.deck
    good = owner(_phones())
    assert good.story.headline == "Every phone still in use" and not good.asks


def _apple(left, what="Apple push certificate", stops="Phones", **tiles):
    row = {"What": what, "Apple account": "it@contoso.example", "Runs out": "2027-01-13", "Days left": left}
    computers = [{"State": "Set up"}] * 3
    figures = {"Autopilot computers": 3, "Never set up": 0} | tiles
    return report(figures, Autopilot_computers=computers, Apple_certificates_and_tokens=[row | {"What stops": stops}])


def test_an_apple_certificate_leads_only_when_it_is_close():
    owner = devices.PAPERS["autopilot"].owner
    assert owner(_apple(16)).story.headline == "16 days left"
    assert owner(_apple(1)).story.headline == "1 day left"
    assert owner(_apple("Expired")).story.headline == "Apple certificate has run out"
    cancelled = owner(_apple(200, stops="Apple says it's no longer valid. Phones"))
    assert cancelled.story.headline == "Apple certificate has run out"
    later = owner(_apple(60))
    assert later.story.headline == "Every computer set itself up" and later.asks[0].title == "Renew Apple's certificate"
    token = owner(_apple(20, "Apple app purchase token"))
    assert token.story.headline == "Every computer set itself up" and "every phone" not in words(token)
    assert not owner(_apple(300)).asks


def test_a_laptop_plan_with_nothing_due_asks_for_nothing():
    owner = devices.PAPERS["laptop-replacement"].owner
    rows = [{"Replace": "In 2 to 3 years", "User": "", "Model": "", "Why": ""}] * 4
    good = owner(report({"Replace now": 0, "Within 12 months": 0}, Every_laptop=rows))
    assert good.story.headline == "No laptops to replace yet" and not good.asks
    unsure = [*rows, {"Replace": "Age not known", "User": "", "Model": "", "Why": ""}]
    assert owner(report({"Replace now": 0, "Within 12 months": 0}, Every_laptop=unsure)) is None


def test_no_cloud_computers_is_not_the_same_as_not_knowing():
    owner = devices.PAPERS["cloud-pcs"].owner
    assert owner(report({"Cloud PCs": 0, "Unused Cloud PCs": 0})).story.headline == "No cloud computers"
    assert owner(report({"Cloud PCs": 4, "Unused Cloud PCs": "Not known"})) is None


def _servers(*states):
    bad = sum(b not in ("Backed up", "Not known") for b, _ in states)
    late = sum(u == "Security updates waiting" for _, u in states)
    rows = [{"Server": f"srv-{i}", "Backup": b, "Last backup": "", "Updates": u} for i, (b, u) in enumerate(states)]
    tiles = {"Servers": len(states), "Servers without a good backup": bad, "Missing security updates": late}
    return report(tiles, Every_server=rows)


def test_a_server_nobody_could_check_is_never_good_news():
    owner = devices.PAPERS["azure-backup"].owner
    fine = ("Backed up", "Up to date")
    assert owner(_servers(fine)).story.deck == "Your only server in Azure has a recent copy to go back to."
    assert owner(_servers(fine, ("Not known", "Up to date"))) is None
    assert "Security updates are in place" not in words(owner(_servers(fine, ("Backed up", "Never checked"))))
    assert owner(_servers(fine, ("No Azure Backup", "Up to date"))).story.headline == "One server without Azure backups"
    assert owner(_servers(fine, ("Backups stopped", "Up to date"))).story.headline == "Backups that aren't there"


def test_azure_spending_is_good_news_only_when_everything_was_read():
    owner = devices.PAPERS["azure-overview"].owner
    figures = {"Spent this month": "£300.00", "Could stop paying a year": 0, "Services being retired": 0}
    budgets = [{"State": "Within"}]
    subscriptions = [{"Subscription": "Main", "Spent this month": 300.0, "Budget": 600.0}]
    read = lambda f: report(f, Budgets=budgets, Subscriptions=subscriptions)  # noqa: E731
    assert owner(read(figures)).story.headline == "Azure is within budget"
    assert owner(read(figures | {"Could stop paying a year": "Not known"})) is None


def test_service_health_says_everything_is_up_only_when_it_is():
    owner = devices.PAPERS["service-health"].owner
    figures = {"Open service incidents": 0, "Open advisories": 0, "Action needed": 0}
    fine = [{"Service": "Exchange Online", "Status": "Service operational"}] * 2
    good = owner(report(figures, Status_now=fine, Open_issues=[]))
    assert good.story.headline == "Every Microsoft service is working" and not good.asks
    down = [*fine, {"Service": "Microsoft Teams", "Status": "Service interruption", "flag": "medium"}]
    assert owner(report(figures, Status_now=down)).story.headline == "One Microsoft service has problems"
    assert owner(report(figures)) is None  # Microsoft listed no services


def test_a_rewritten_announcement_counts_the_dates_that_moved():
    owner = devices.PAPERS["message-revisions"].owner
    figures = {"Revisions": 3, "Listing changes": 0, "Collections not compared": 0}
    moved, other = ({"Title": "A change", "After": [f"{field}: 2027-03-01"]} for field in ("Action due", "Updated"))
    found = owner(report(figures, Revisions=[moved, other, other]))
    assert ("1", "date moved", "") in found.figures and "One of those moved a date" in words(found)
    assert owner(report(figures | {"Revisions": 0, "Collections not compared": 2})) is None


def test_deadlines_are_said_in_plain_words():
    known = {d.title for d in deadlines.DEADLINES}
    assert set(devices.PLAINLY) <= known, set(devices.PLAINLY) - known
