"""A mailbox's, a group's and a site's page, with the answer first (``reports/glance.py``, ``reports/problems.py``):
what isn't shown or wasn't read is never called fine, each problem is there once, and every link leads somewhere."""

import io
import re

import openpyxl
import pytest

from officesentry import client_portal, month_end, store
from officesentry.reports import (
    data_reports,
    glance,
    group_page,
    mailbox_page,
    object_page,
    problems,
    site_page,
    ticket_text,
)
from officesentry.reports.problems import SAME
from officesentry.reports.profile.base import Attention, Part
from tests import sharepoint_data as sd
from tests.conftest import login, make_user
from tests.test_group_page import SALES_SITE, _seed
from tests.test_site_page import FINANCE
from tests.test_ticket_text import reader

SALES = SALES_SITE["siteId"]
KINDS = {
    "mailboxes": (mailbox_page, glance.mailbox, "u1"),
    "groups": (group_page, glance.group, "g2"),
    "sites": (site_page, glance.site, FINANCE),
}


@pytest.fixture
def alpha(db, two_tenants):
    _seed(db, two_tenants[0])
    return two_tenants[0]


def _page(db, tenant_id, kind, one=None, **kwargs):
    module, _, first = KINDS[kind]
    kwargs.setdefault("opens", data_reports.everything)
    return module.build(db, store.get_tenant(db, tenant_id), one or first, **kwargs)


def _clean(page):
    page.attention, page.findings, page.closed, page.followed, page.cut = [], [], [], None, False
    for p in page.parts:
        p.partly, p.unavailable = False, ""
        if p.summary in glance.UNSURE:
            p.summary = "None"
    return page


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_needs_attention_only_when_everything_was_read(db, alpha, kind):
    lead = KINDS[kind][1]
    said = lead(_clean(_page(db, alpha, kind)))
    assert said.lead.endswith(" Nothing needs attention.")
    for spoil in (
        lambda p: p.parts.append(Part("x", "X", unavailable="Microsoft didn't answer.")),
        lambda p: p.parts.append(Part("x", "X", partly=True)),
        lambda p: p.closed.append("Sign-ins"),
        lambda p: setattr(p, "findings", None),
        lambda p: setattr(p, "cut", True),
    ):
        spoil(page := _clean(_page(db, alpha, kind)))
        said = lead(page)
        assert "Nothing needs attention" not in said.lead and said.tone != "ok"


@pytest.mark.parametrize("kind", KINDS)
def test_a_client_is_never_told_all_is_well_when_a_check_is_left_out(client, db, alpha, kind, monkeypatch):
    """On the page, in what's copied for a ticket or in a download, with nothing else wrong."""
    one = KINDS[kind][2]
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    client_portal.save(db, client_portal.EVERYTHING, "test")
    db.execute("DELETE FROM findings")
    db.commit()
    monkeypatch.setattr(object_page.Subject, "flag", lambda *a, **k: None)
    path = f"/tenants/{alpha}/{kind}/{one}"

    def told():
        book = openpyxl.load_workbook(io.BytesIO(client.get(path + ".xlsx").data))
        cells = " ".join(str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row)
        page = client.get(path)
        assert page.status_code == 200
        return page.text + cells

    month_end.leave_out(db, alpha, month_end.current_period("UTC"), "check:admin_mfa", "admin")
    db.commit()
    assert "Nothing needs attention" not in told()
    said = {}
    for without in ((), {"admin_mfa"}):
        page = _page(db, alpha, kind, without=without)
        page.attention, page.followed = [], None
        said[bool(without)] = "Nothing needs attention" in ticket_text.thing(db, page)
        assert ("Nothing to do" in {t.foot for t in page.tiles}) is not bool(without)
    assert said == {False: True, True: False}


@pytest.mark.parametrize("kind", KINDS)
def test_no_finding_is_lost_or_on_two_lines(db, alpha, kind):
    page = _page(db, alpha, kind)
    before = {f["id"] for f in page.findings}
    problems.once(page)
    after = [f["id"] for a in page.attention for f in a.findings] + [f["id"] for f in page.accepted]
    assert sorted(after) == sorted(before) and before


@pytest.mark.parametrize(
    "rule, line, detail",
    [
        ("ownerless_groups", ("owners", "Only owner is disabled (Bob): nobody active approves members"), "No owner"),
        ("mailbox_quota", ("size", "The mailbox is 97% full: at 100% it stops sending"), "48.0 GB of 49.5 GB"),
        ("site_owners", ("team", "The group that owns the site has no active owner"), "No enabled owner"),
    ],
)
def test_a_line_and_its_finding_are_one(db, alpha, rule, line, detail):
    page = _page(db, alpha, "groups")
    found = {"id": 1, "rule_key": rule, "detail": detail, "severity": "high", "title": "T", "subject": "x"}
    found |= {"object_id": "x", "first_seen": "2026-06-01T00:00:00Z", "accepted_at": None, "accepted_until": None}
    page.attention, page.findings, page.accepted = [Attention("low", line[1], line[0])], [found], []
    problems.once(page)
    (only,) = page.attention
    assert only.severity == "high" and only.findings == (found,) and only.text == line[1]
    assert rule in SAME


def test_two_forwards_stay_apart(db, alpha):
    """A finding joins the line that names the same address, not any line about forwarding."""
    page = _page(db, alpha, "mailboxes")
    found = {"id": 1, "rule_key": "external_forwarding", "detail": "Mailbox forwarding to other@else.com"}
    found |= {"severity": "high", "title": "T", "subject": "Ann", "object_id": "u1", "accepted_until": None}
    found |= {"first_seen": "2026-06-01T00:00:00Z", "accepted_at": None}
    line = Attention("high", "All mail is forwarded to ann@gmail.com, outside the organisation.", "forwarding")
    page.attention, page.findings = [line], [found]
    problems.once(page)
    assert len(page.attention) == 2


def test_what_couldnt_be_read_isnt_nothing_to_show(db, alpha):
    """Rules read for only some mailboxes, and a team's site that couldn't be told apart."""
    db.execute("UPDATE runs SET status = 'partial' WHERE collector = 'auto_replies'")
    page = _page(db, alpha, "mailboxes")
    assert "auto_reply" not in {p.key for p in glance.folded(page)[1]}
    group = _page(db, alpha, "groups")
    shown, empty = glance.folded(group)
    assert {p.key: p for p in shown}["files"].holds == "No site found"
    assert "files" not in {p.key for p in empty}


@pytest.mark.parametrize("kind", KINDS)
def test_every_part_is_on_the_page_once_and_every_link_leads_to_one(client, db, alpha, kind):
    make_user(db, "admin")
    login(client, "admin")
    one = KINDS[kind][2]
    page = _page(db, alpha, kind)
    for layout in ("compare", "previous"):
        db.execute("UPDATE users SET layout = ?", (layout,))
        db.commit()
        text = client.get(f"/tenants/{alpha}/{kind}/{one}").text
        ids = re.findall(r'\bid="([^"]+)"', text)
        assert len(ids) == len(set(ids))
        assert {f"part-{p.key}" for p in page.parts} | {"history", "answer"} <= set(ids)
        main = text[text.index('<main id="main"') :]
        assert set(re.findall(r'href="#([^"]+)"', main)) <= set(ids)
        said = int(re.search(r"(\d+) things? needs? attention", main)[1])
        assert said == main.split('id="attention"')[1].split("</section>")[0].count('<span class="sevtext')


@pytest.mark.parametrize("kind", KINDS)
def test_someone_without_findings_isnt_told_by_the_top_of_the_page(client, db, alpha, kind):
    reader(db, "narrow", alpha, "reports.security", "reports.identity")
    login(client, "narrow")
    text = client.get(f"/tenants/{alpha}/{kind}/{KINDS[kind][2]}").text
    top = text.split('id="answer"')[1].split("Everything else")[0]
    assert "of-finding" not in top and "Nothing needs attention" not in text
    assert "You can't open findings for this client" in top


def test_the_first_sentence_says_what_matters(db, alpha):
    def lead(kind, one=None):
        return KINDS[kind][1](_page(db, alpha, kind, one)).lead

    assert lead("mailboxes").startswith("It's 97% full")
    assert lead("groups").startswith("Nobody active owns it. It has 3 members, 2 guests.")
    assert lead("groups", "s1").startswith("Its owners aren't known.")
    assert lead("sites").startswith("Anyone with a link can open something on it without signing in.")


def test_a_shared_file_isnt_inside_only(db, two_tenants):
    """Microsoft's counts of a site's links can be behind the scan that found the file."""
    behind = [
        s | {"anonymousLinkCount": 0, "secureLinkForGuestCount": 0, "externalSharing": False} for s in sd.SITE_USAGE
    ]
    _seed(db, two_tenants[0], sharepoint_kw={"sites": behind})
    page = _page(db, two_tenants[0], "sites")
    sharing = next(p for p in page.parts if p.key == "sharing")
    assert (sharing.summary, sharing.tone) == ("Shared with anyone", "bad")
    assert glance.site(page).lead.startswith("Anyone with a link can open something on it")


@pytest.mark.parametrize("scanned", [True, False])
def test_a_site_isnt_called_inside_only_to_someone_who_cant_open_shared_files(db, two_tenants, scanned):
    """The words are the same whether or not the scan they can't see found something."""
    behind = [
        s | {"anonymousLinkCount": 0, "secureLinkForGuestCount": 0, "externalSharing": False} for s in sd.SITE_USAGE
    ]
    _seed(db, two_tenants[0], sharepoint_kw={"sites": behind})
    if not scanned:
        db.execute("DELETE FROM runs WHERE collector = 'shared_files'")
    page = _page(db, two_tenants[0], "sites", opens=lambda key: key != "shared-files")
    sharing = next(p for p in page.parts if p.key == "sharing")
    assert (sharing.summary, sharing.tone) == ("Not all checked", None)
    assert glance.site(page).lead.startswith("Whether anything on it is shared outside can't all be seen here.")
