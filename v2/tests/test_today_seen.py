"""What's new on Today is each person's own (today_seen.py): opening the page marks nothing, a line is new until they
open it or mark it as seen, and new again when something is added to it."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import home, today_seen, upcoming
from tests.conftest import login, make_user
from tests.test_home import ISO, _failed_run, _finding

JSON = {"Accept": "application/json"}


def _at(**ago) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).strftime(ISO)


def _page(client) -> str:
    return client.get("/today").get_data(as_text=True)


def _new(page: str) -> int:
    """Lines drawn as new."""
    return len(re.findall(r'<li class="ledger-line"', page))


def _today(db, user_id, now=None):
    now = now or datetime.now(UTC)
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    seen = today_seen.load(db, user_id, home.base_for(user, now))
    return home.today(db, db.execute("SELECT * FROM tenants").fetchall(), now, seen=seen)


def _collected(db, tenant_id, ago: timedelta) -> None:
    at = (datetime.now(UTC) - ago).strftime(ISO)
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'users', 'succeeded', 'schedule', ?, ?)",
        (tenant_id, at, at),
    )


def test_opening_today_marks_nothing_and_opening_a_line_marks_that_one(client, db, two_tenants):
    alpha, bravo = two_tenants
    _finding(db, alpha, "mfa_registration", "high")
    _finding(db, bravo, "mfa_registration", "high")
    ana, _ = make_user(db, "ana"), make_user(db, "ben")
    login(client, "ana")
    assert _new(_page(client)) == _new(_page(client)) == 2
    db.execute("UPDATE users SET today_opened_at = ? WHERE id = ?", (_at(hours=9), ana))  # back the next morning
    assert _new(_page(client)) == 2
    # What today.js sends when the line is opened: only that client's line, only for ana.
    form = {"line": "finding:mfa_registration:high"}
    assert client.post(f"/tenants/{alpha}/today/seen", data=form, headers=JSON).get_json() == {"seen": 1}
    page = _page(client)
    assert _new(page) == 1 and "1 new high finding needs attention." in page
    assert "1 item already seen or older, still open" in page
    row = db.execute("SELECT resolved_at, accepted_at, snoozed_until FROM findings LIMIT 1").fetchone()
    assert tuple(row) == (None, None, None)  # the finding itself is as it was
    client.post("/logout")
    login(client, "ben")
    assert _new(_page(client)) == 2


def test_a_later_finding_of_the_same_check_is_new_and_a_line_can_be_new_again(client, db, two_tenants):
    alpha, _ = two_tenants
    _finding(db, alpha, "mfa_registration", "high", age=timedelta(hours=3))
    ana = make_user(db, "ana")
    login(client, "ana")
    form = {"line": "finding:mfa_registration:high"}
    # Marked on a page made an hour ago, so a finding from half an hour ago hasn't been seen.
    client.post(f"/tenants/{alpha}/today/seen", data=form | {"at": _at(hours=1)})
    assert [e.new for e in _today(db, ana).entries] == [False]
    _finding(db, alpha, "mfa_registration", "high", age=timedelta(minutes=30))
    assert [(e.new, e.count) for e in _today(db, ana).entries] == [(True, 1), (False, 1)]
    client.post(f"/tenants/{alpha}/today/seen", data=form | {"new": "1"})
    assert [(e.new, e.count) for e in _today(db, ana).entries] == [(True, 2)]


def test_what_nobody_saw_outlasts_the_week_and_what_was_seen_does_not_come_back(db, two_tenants):
    alpha, _ = two_tenants
    ana = make_user(db, "ana")
    db.execute("UPDATE users SET today_from = ?", (_at(days=60),))
    _finding(db, alpha, "mfa_registration", "critical", age=timedelta(days=12))  # while they were away
    _finding(db, alpha, "old", "critical", age=timedelta(days=40))
    data = _today(db, ana)
    assert [(e.key, e.new) for e in data.entries] == [("finding:mfa_registration", True)]
    today_seen.mark(db, ana, data.entries, datetime.now(UTC))
    data = _today(db, ana)
    assert data.entries == [] and data.past == []  # and the mark is kept, or the line would be new again
    later = _today(db, ana, datetime.now(UTC) + timedelta(days=31))
    assert later.past == [(alpha, "finding:mfa_registration:critical")]


def test_a_failing_collection_is_not_new_every_night(db, two_tenants):
    alpha, _ = two_tenants
    ana = make_user(db, "ana")
    _collected(db, alpha, timedelta(days=3))
    _failed_run(db, alpha, timedelta(hours=30))
    line = _today(db, ana).entries[0]
    today_seen.mark(db, ana, [line], datetime.now(UTC) - timedelta(hours=20))
    _failed_run(db, alpha, timedelta(hours=6))  # the next night, the same
    assert [e.new for e in _today(db, ana).entries if e.kind == "collection"] == [False]
    db.execute("DELETE FROM runs WHERE status = 'failed'")
    _collected(db, alpha, timedelta(hours=5))
    _failed_run(db, alpha, timedelta(hours=1))  # it worked in between: a new failure
    assert [e.new for e in _today(db, ana).entries if e.kind == "collection"] == [True]
    # Working again: nothing to list, and the mark goes.
    _collected(db, alpha, timedelta(minutes=5))
    assert _today(db, ana).past == [(alpha, "collection")]


def test_a_deadline_is_new_again_only_when_one_is_added_or_it_needs_attention_now():
    day = date(2026, 12, 23)

    def line(*items):
        deadlines = [
            upcoming.Item(None, upcoming.TRIAL, title, "", day + timedelta(days=days), days, "medium")
            for title, days in items
        ]
        return home.Entry("due", "warn", "Due", datetime(2026, 12, 23, tzinfo=UTC), {"id": 1}, "x", deadlines=deadlines)

    seen = line(("Visio", 6), ("Copilot", 5)).parts
    assert not line(("Visio", 3), ("Copilot", 2)).parts - seen  # only the days went by
    assert not line(("Visio", 3)).parts - seen  # one was renewed
    assert line(("Visio", 3), ("Copilot", 2), ("Project", 7)).parts - seen
    assert line(("Visio", 1)).parts - seen  # it's for today now
    assert line(("Visio", -1)).parts - seen


def test_a_snooze_that_ended_is_new_again(db, two_tenants):
    alpha, _ = two_tenants
    ana = make_user(db, "ana")
    _finding(db, alpha, "mfa_registration", "high", age=timedelta(hours=9))
    today_seen.mark(db, ana, _today(db, ana).entries, datetime.now(UTC) - timedelta(hours=8))
    assert not _today(db, ana).new
    db.execute("UPDATE findings SET snoozed_until = ?", (_at(hours=1),))
    assert len(_today(db, ana).new) == 1


def test_mark_all_as_seen_covers_the_clients_on_the_page(client, db, two_tenants):
    alpha, bravo = two_tenants
    _finding(db, alpha, "mfa_registration", "high")
    _finding(db, bravo, "mfa_registration", "high", age=timedelta(hours=3))
    _failed_run(db, bravo, timedelta(hours=2))
    group = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('North', ?)", (_at(),)).lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, bravo))
    ana = make_user(db, "ana")
    login(client, "ana")
    client.get(f"/today?group={group}", follow_redirects=True)
    # Nothing that came in after the page was made.
    client.post("/today/seen", data={"at": _at(hours=2, minutes=30)})
    assert [e.kind for e in _today(db, ana).new if e.tenant["id"] == bravo] == ["collection"]
    page = client.post("/today/seen", follow_redirects=True).get_data(as_text=True)
    assert "1 line marked as seen, for you only." in page and "Mark all as seen" not in page
    assert [e.tenant["id"] for e in _today(db, ana).new] == [alpha]  # outside the group: still new
    assert "Mark all as seen" in client.get("/today?group=", follow_redirects=True).get_data(as_text=True)


def test_marks_stay_within_what_the_person_sees(client, db, two_tenants):
    alpha, bravo = two_tenants
    _finding(db, alpha)
    make_user(db, "ana", role="analyst", tenants=[bravo])
    make_user(db, "carol", role="client", tenants=[alpha])
    form = {"line": "finding:mfa_registration:high"}
    login(client, "ana")
    assert client.post(f"/tenants/{alpha}/today/seen", data=form).status_code == 404
    client.post("/today/seen")
    assert client.post(f"/tenants/{bravo}/today/seen", data={"line": "users"}).status_code == 400
    assert "Alpha Ltd" not in _page(client)
    client.post("/logout")
    login(client, "carol")
    assert client.post(f"/tenants/{alpha}/today/seen", data=form).status_code == 403
    assert client.post("/today/seen").status_code == 403
    assert db.execute("SELECT COUNT(*) FROM today_seen").fetchone()[0] == 0


def test_marks_go_with_the_person_and_the_client(db, two_tenants):
    alpha, bravo = two_tenants
    ana, ben = make_user(db, "ana"), make_user(db, "ben")
    for tenant_id in two_tenants:
        _finding(db, tenant_id)
    for user_id in (ana, ben):
        today_seen.mark(db, user_id, _today(db, user_id).entries, datetime.now(UTC))
    db.execute("DELETE FROM users WHERE id = ?", (ana,))
    db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    assert [tuple(r) for r in db.execute("SELECT user_id, tenant_id FROM today_seen")] == [(ben, bravo)]


@pytest.mark.parametrize("why, state", [("consented_at", "hasn't approved access yet"), ("failed", "couldn't be read")])
def test_the_page_says_which_clients_it_knows_nothing_new_about(client, db, two_tenants, why, state):
    alpha, bravo = two_tenants
    _collected(db, alpha, timedelta(hours=1))
    if why == "failed":
        _failed_run(db, bravo)
    else:
        db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (bravo,))
    make_user(db, "ana")
    make_user(db, "bo", role="analyst", tenants=[alpha])
    login(client, "ana")
    page = _page(client)
    assert f"Up-to-date data from 1 of 2 clients. Bravo Inc {state}." in page.replace("&#39;", "'")
    assert "Waiting for data" in page
    client.post("/logout")
    login(client, "bo")
    page = _page(client)
    assert "Up-to-date data from your client." in page and "Bravo Inc" not in page
