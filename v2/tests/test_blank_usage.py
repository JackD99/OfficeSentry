"""Microsoft's usage reports can leave a number blank: emails, Teams messages, calls, meetings, Office installs and
Copilot use. That isn't 0, so nobody's licence looks unused for it. Microsoft is simulated at the HTTP level
(``tests.seed``)."""

from __future__ import annotations

import pytest

from officesentry import store, usage
from officesentry.collectors import usage as collector
from officesentry.reports import data_reports
from officesentry.reports.sharepoint import NOT_KNOWN
from officesentry.snapshot import TenantSnapshot
from officesentry.values import sum_or_none
from tests import usagedata as ud
from tests.conftest import login, make_user
from tests.seed import seed_tenant

STANDARD, COPILOT = "MICROSOFT 365 BUSINESS STANDARD", "MICROSOFT 365 COPILOT"
ANN, CAROL = "ann@x.com", "carol@x.com"
PEOPLE = [
    ud.active_user(ANN, [STANDARD, COPILOT], exchange=1, teams=1),
    ud.active_user(CAROL, [STANDARD, COPILOT], exchange=1, teams=1),
]
GIVEN = [(None, None), ("", None), (0, 0), ("7", 7)]


def _who(upn):
    return {"reportRefreshDate": ud.REFRESHED, "userPrincipalName": upn, "displayName": upn[:3].title()}


def _email(upn, n):
    return {**_who(upn), "sendCount": n, "receiveCount": n, "readCount": n}


def _teams(upn, n):
    counts = ("teamChatMessageCount", "privateChatMessageCount", "callCount", "meetingCount")
    return {**_who(upn), **dict.fromkeys(counts, n)}


def _installs(upn, n):
    row = {"productType": "MICROSOFT 365 APPS FOR ENTERPRISE", "lastActivatedDate": ud.days_ago(9)}
    row |= {**dict.fromkeys(("windows", "mac", "ios", "android", "windows10Mobile"), n), "activatedOnSharedComputer": n}
    return {**_who(upn), "userActivationCounts": [row]}


def _apps(upn, says):
    """The Office apps report's row for somebody: used nothing, or it doesn't say."""
    row = ud.app_user(upn, 1)
    row["details"] = [{"reportPeriod": 30, **{k: says for k in row["details"][0] if k != "reportPeriod"}}]
    return row


@pytest.fixture
def seed(db, two_tenants, monkeypatch):
    """Ann's numbers are left blank and Carol's are 5, unless said otherwise."""

    def run(blank=None, other=5, people=PEOPLE, **more):
        for name, row in (("EMAIL", _email), ("TEAMS", _teams), ("ACTIVATIONS", _installs)):
            monkeypatch.setattr(ud, name, [row(ANN, blank), row(CAROL, other)])
        use = {"active": people, "apps": [_apps(ANN, None), _apps(CAROL, False)], **more}
        seed_tenant(db, two_tenants[0], usage_kw=use)
        return TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))

    return run


def _table(db, snap, key, title):
    report = data_reports.build(db, snap.tenant, key)
    section = next(s for s in report.sections if s.title == title)
    return report, {str(r[0]): dict(zip(section.columns, map(str, r), strict=True)) for r in section.rows}


@pytest.mark.parametrize(("given", "kept"), GIVEN)
def test_a_blank_is_kept_as_not_known_and_a_0_as_0(given, kept):
    rows = collector.merge_active_users(PEOPLE)
    collector.merge_email(rows, [_email(ANN, given)])
    collector.merge_teams(rows, [_teams(ANN, given)])
    collector.merge_activations(rows, [_installs(ANN, given)])
    ann = rows[ANN]
    twice = None if kept is None else kept * 2  # chats and channel messages are two numbers
    assert ann["email"] == {"sent": kept, "received": kept, "read": kept}
    assert ann["teamsCounts"] == {"messages": twice, "calls": kept, "meetings": kept}
    assert (ann["activations"][0]["windows"], ann["activations"][0]["mac"]) == (kept, kept)
    assert ann["activations"][0]["mobile"] == (None if kept is None else kept * 3)
    days = collector.copilot_days([{"adoptionByDate": [{"reportDate": "2026-12-01", "anyAppActiveUsers": given}]}])
    assert days[0][1]["active"] == kept


def test_a_total_with_part_of_it_missing_is_not_known():
    assert sum_or_none([1, 2]) == 3 and sum_or_none([]) == 0
    assert sum_or_none([1, None]) is None


def test_the_usage_report_says_not_known_and_names_what_is_missing(db, seed):
    report, counts = _table(db, seed(), "usage", "Activity counts")
    assert list(counts[ANN].values())[1:] == [NOT_KNOWN] * 5
    assert list(counts[CAROL].values())[1:] == ["5", "5", "10", "5", "5"]
    assert any("emails sent for 1 person" in n and "meetings for 1 person" in n for n in report.notes)
    assert any("PCs for 1 person" in n for n in report.notes)
    _, installs = _table(db, seed(), "usage", "Office installs")
    assert [installs[ANN][k] for k in ("PCs", "Macs", "Phones and tablets", "Shared computer")] == [NOT_KNOWN] * 4
    assert installs[CAROL]["PCs"] == "5"


def test_nothing_is_said_about_blanks_when_there_are_none(db, seed):
    report, counts = _table(db, seed(blank=0), "usage", "Activity counts")
    assert counts[ANN]["Emails sent"] == "0"
    assert not any("report left out" in n for n in report.notes)


def test_not_knowing_about_the_desktop_apps_is_not_a_saving(db, seed):
    """Carol is known not to use them. Microsoft doesn't say for Ann."""
    snap = seed()
    _, moves = _table(db, snap, "licence-rightsizing", "Could move to a cheaper licence")
    assert "desktop Office apps" in moves[CAROL]["Why"] and "desktop" not in moves.get(ANN, {}).get("Why", "")
    report, last = _table(db, snap, "usage", "Last active in each service")
    assert (last[ANN]["Office apps on"], last[CAROL]["Office apps on"]) == (NOT_KNOWN, "None")
    assert next(t for t in report.tiles if t.label == "Desktop Office apps").foot.startswith("0 of 1")
    assert snap.metric("usage.desktop_apps") is None


def test_a_licence_is_not_taken_from_a_mailbox_that_may_still_get_email():
    row = {"licensed": {"exchange": True}, "active": {}, "email": {"received": None}}
    (found,) = usage.rightsize(row, ["O365_BUSINESS_PREMIUM"])
    assert found.action == "Convert to a shared mailbox" and "didn't say" in found.why
    (found,) = usage.rightsize({**row, "email": {"received": 0}}, ["O365_BUSINESS_PREMIUM"])
    assert found.action == "Remove the licence"


def test_blank_copilot_use_is_not_known_and_its_total_says_so(db, seed):
    held = [ud.copilot_user(ANN, 1, word=1), ud.copilot_user(CAROL, 1, word=1)]
    days = {
        0: [{**ud.copilot_by_date(ANN, None), "isActive": None}, ud.copilot_by_date(CAROL, 6)],
        1: [ud.copilot_by_date(ANN, 3), ud.copilot_by_date(CAROL, 1)],
    }
    snap = seed(copilot=held, by_date=days)
    report, people = _table(db, snap, "copilot", "People with Copilot")
    actions, used = ("Copilot actions, last 7 days", "Days used, last 7 days")
    assert (people[ANN][actions], people[ANN][used]) == (NOT_KNOWN, NOT_KNOWN)
    assert (people[CAROL][actions], people[CAROL][used]) == ("7", "2")
    assert next(t for t in report.tiles if t.label == actions).value == "At least 7"
    assert snap.metric("copilot.actions_7d") is None  # a gap in the history, not a drop


def test_who_could_use_copilot_next_says_not_known(db, seed):
    plain = [ud.active_user(u, [STANDARD], exchange=1, teams=1) for u in (ANN, CAROL)]
    _, following = _table(db, seed(people=plain), "copilot", "Who could use Copilot next")
    assert list(following) == [CAROL, ANN]
    assert [following[ANN][k] for k in ("Meetings", "Teams messages", "Emails sent")] == [NOT_KNOWN] * 3


def test_a_persons_and_a_mailboxs_page_say_not_known(client, db, seed):
    snap = seed()
    make_user(db, "sam", all_tenants=True)
    login(client, "sam")
    user = next(u for u in snap.objects("users", "user") if u["userPrincipalName"].lower() == ANN)
    page = client.get(f"/tenants/{snap.tenant['id']}/users/{user['_id']}")
    assert page.status_code == 200
    assert b"not known sent, not known received" in page.data and b"Messages not known, meetings not known" in page.data
    box = next(b for b in snap.objects("mailboxes", "mailbox") if b["PrimarySmtpAddress"].lower() == ANN)
    page = client.get(f"/tenants/{snap.tenant['id']}/mailboxes/{box['_id']}")
    assert page.status_code == 200 and page.data.count(b"Not known") >= 3
