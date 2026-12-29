"""The papers about files, sharing and apps: their own checks. ``test_papers`` has the ones every paper shares."""

import copy
import re

import pytest

from officesentry.reports.papers import sharing
from officesentry.reports.papers.model import Read

from .paperdata import demo, summary_words  # noqa: F401 - demo is a fixture


def _sites(r):
    """How long Microsoft keeps a deleted site, which the report doesn't say."""
    return ["93"]


def _deleted(r):
    """Users with teams and groups: all of them, and those in their last week."""
    rows = [*r.rows("Deleted users"), *r.rows("Deleted teams and groups")]
    return [str(len(rows)), str(sum(x["Days left"] <= 7 for x in rows))]


def _site_permissions(r):
    """The guests who aren't in an owners group."""
    return [str(r.count("Guests in any group") - r.count("Guests in an owners group"))]


WORKED_OUT = {"sharepoint": _sites, "deleted-items": _deleted, "site-permissions": _site_permissions}


# -- a client with none, one, or nothing checked --------------------------------------------------------------------

GOOD = {  # what a Summary says when there's nothing wrong, for the reports that can say it from their figures alone
    "shared-files": "Nothing shared outside",
    "files-and-mailboxes": "Nothing needs explaining",
    "deleted-items": "Nothing deleted lately",
    "admin-activity": "No changes to question",
    "apps": "No outside apps connected",
    "unused-apps": "No unused apps",
    "ai-tools": "No AI tools found",
    "agents": "No AI agents found",
}


def _cut(report, n: int) -> Read:
    """The report as it would be with ``n`` of everything."""
    report = copy.deepcopy(report)
    for figure in (*report.tiles, *report.highlights):
        if re.fullmatch(r"[\d,]+", str(figure.value)):
            figure.value = n
    for s in report.sections:
        s.rows, s.flags = s.rows[:n], s.flags[:n]
    return Read(report)


def _first(demo, key):  # noqa: F811
    return demo.reports(key)[0]


@pytest.mark.parametrize("key", sharing.PAPERS)
def test_nothing_is_said_about_what_was_not_checked(demo, key):  # noqa: F811
    report = copy.deepcopy(_first(demo, key))
    for figure in (*report.tiles, *report.highlights):
        figure.value = "Not checked"
    report.sections, report.facts = [], {}
    paper = sharing.PAPERS[key]
    assert paper.owner(Read(report)) is None
    assert paper.answer is None or paper.answer(Read(report)) is None


@pytest.mark.parametrize("key", sharing.PAPERS)
def test_none_is_good_news_and_never_a_job(demo, key):  # noqa: F811
    read, paper = _cut(_first(demo, key), 0), sharing.PAPERS[key]
    assert paper.answer is None or paper.answer(read) is None
    if key not in GOOD:
        return
    made = paper.owner(read)
    assert made.story.headline == GOOD[key] and not made.asks and made.table is None


@pytest.mark.parametrize("key", sharing.PAPERS)
def test_one_of_something_reads_right(demo, key):  # noqa: F811
    made = sharing.PAPERS[key].owner(_cut(_first(demo, key), 1))
    said = summary_words(made)
    assert not re.search(r"\b(1|One)( \w+)? (are|have|were|need|do)\b", said), said
    assert not re.search(r"(?<!of )\b1 (?!person\b)\w+[^s\W]s\b", said), said
    assert len(made.story.headline.split()) <= 5 and made.story.deck[-1] in ".?"


def test_admin_changes_listed_are_the_ones_counted(demo):  # noqa: F811
    """The report keeps older changes to review too. The Summary is about the last 30 days, and so is its list."""
    for report in demo.reports("admin-activity"):
        read = Read(report)
        recent = read.count("Changes to review in 30 days")
        assert len(sharing.ADMIN_ACTIVITY.owner(read).table.rows) == recent <= len(read.rows(sharing.REVIEW))


def test_data_protection_counts_the_places_it_lists(demo):  # noqa: F811
    for report in demo.reports("data-protection"):
        made = sharing.PROTECTION.owner(Read(report))
        kept = sum(when != "No copy" for *_, when in made.table.rows)
        stops = sum(said == "Yes" for _, said, _ in made.table.rows)
        assert [f[0] for f in made.figures] == [f"{stops} of 4", f"{kept} of 4"]


def test_agents_to_check_are_the_ones_counted(demo):  # noqa: F811
    """An agent with something smaller to know about is listed with the rest, so the job is as long as the answer."""
    jobs = [b for b in sharing.AGENTS.blocks if b.do]
    for report in demo.reports("agents"):
        report = copy.deepcopy(report)
        table = next(s for s in report.sections if s.title == sharing.AGENT_LIST)
        table.flags = [f or "medium" for f in table.flags]
        read = Read(report)
        assert sum(any(b.only(x) for b in jobs) for x in read.rows(sharing.AGENT_LIST)) == read.count("Need a look")


@pytest.mark.parametrize(
    "held, said",
    [
        (["Mail.Read", "Files.Read.All"], "Email and files"),
        (["RoleManagement.ReadWrite.Directory", "User.Read"], "Admin settings"),
        (["User.Read", "openid"], "Names and job titles"),
        (["openid", "profile"], ""),
    ],
)
def test_permissions_in_plain_words(held, said):
    assert sharing._reaches(" ".join(held)) == said
