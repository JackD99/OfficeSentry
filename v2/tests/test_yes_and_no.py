"""A yes or a no from a client's own page (``client_portal.py``, ``web/client_home.py``): only to what's asked now, on
this client's approved copy, kept with who said it and in what words. It changes nothing but what the team is told."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest

from officesentry import client_portal as portal
from officesentry import home, month_end, store
from officesentry.reports import monthly_review
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_client_pages import _plan
from tests.test_month_end import this_month

ITEM = "check:risky_app_permissions"
TITLE = "Remove an app that can still read your mail"


@pytest.fixture
def alpha(db, two_tenants, full_client_portal):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    # Leave the app as the first thing asked.
    for r in monthly_review.build(db, store.get_tenant(db, alpha)).failing:
        if f"check:{r.key}" != ITEM:
            month_end.leave_out(db, alpha, this_month(), f"check:{r.key}", "admin")
    make_user(db, "priya", role="client", tenants=[alpha])
    make_user(db, "sam", role="client", tenants=[alpha])
    return alpha


def _page(client) -> str:
    resp = client.get("/")
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


def _version(page: str) -> str:
    return re.search(r'name="version" value="([^"]+)"', page)[1]


def _say(client, tenant_id, kind, message="", version=None, item=ITEM, **extra):
    version = _version(_page(client)) if version is None else version
    form = {"kind": kind, "item": item, "message": message, "version": version, **extra}
    return client.post(f"/tenants/{tenant_id}/client-portal/reply", data=form)


def _open(db, tenant_id) -> list[tuple]:
    return [(r["username"], r["kind"], r["message"]) for r in portal.waiting(db, [tenant_id])]


def _finding(db, tenant_id):
    return dict(
        db.execute(
            "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = 'risky_app_permissions'", (tenant_id,)
        ).fetchone()
    )


def test_an_answer_reaches_the_team_with_who_said_it_and_what_was_asked(client, app, db, alpha):
    login(client, "priya")
    page = _page(client)
    assert "Yes, go ahead" in page and "No, leave it as it is" in page
    before = _finding(db, alpha)
    assert _say(client, alpha, "yes", "<b>Left</b> in May", asked="Forged", title="Forged").status_code == 302
    [r] = portal.waiting(db, [alpha])
    assert (r["title"], r["username"], r["kind"]) == (TITLE, "priya", "yes")
    assert r["asked"].startswith("Mail Sync Pro can read your mail") and r["asked"].endswith("for us to remove it.")
    assert _finding(db, alpha) == before  # nothing is closed or accepted
    logged = db.execute("SELECT detail FROM audit_log WHERE action = 'client_reply'").fetchone()[0]
    assert logged == f"yes {r['id']}"  # never what they wrote
    page = _page(client)
    assert "You said yes" in page and "Change your answer" in page and "<b>Left</b>" not in client.get("/").text

    other = app.test_client()
    login(other, "sam")
    assert "priya said yes" in _page(other)
    make_user(db, "owner")
    staff = app.test_client()
    login(staff, "owner")
    path = f"/tenants/{alpha}/client-portal"
    page = staff.get(path).text
    assert "Yes, go ahead" in page and "They were asked: Mail Sync Pro" in page and "&lt;b&gt;Left" in page
    assert f"priya said yes to “{TITLE}”" in unescape(staff.get("/today").text)
    assert staff.post(path + "/answer", data={"id": r["id"], "answer": "Thank you"}).status_code == 302
    assert "Thank you" in _page(client)


def test_a_no_takes_back_a_yes_and_each_person_has_their_own(client, app, db, alpha):
    login(client, "priya")
    assert _say(client, alpha, "yes").status_code == 302
    assert _say(client, alpha, "no", "Finance use it").status_code == 302
    assert _open(db, alpha) == [("priya", "no", "Finance use it")]
    other = app.test_client()
    login(other, "sam")
    assert _say(other, alpha, "yes").status_code == 302
    assert len(_open(db, alpha)) == 2
    page = _page(client)
    assert "You said no" in page and "sam said yes" in page and page.count("Withdraw answer") == 1
    mine = next(r["id"] for r in portal.waiting(db, [alpha]) if r["username"] == "priya")
    withdraw = f"/tenants/{alpha}/client-portal/withdraw"
    assert other.post(withdraw, data={"id": mine}).status_code == 404
    assert client.post(withdraw, data={"id": mine}).status_code == 302
    assert "You said" not in _page(client) and _open(db, alpha) == [("sam", "yes", "")]


def test_only_what_is_asked_now_can_be_answered(client, db, alpha, two_tenants):
    _, bravo = two_tenants
    login(client, "priya")
    version = _version(_page(client))
    assert _say(client, alpha, "yes", version="0" * 32).status_code == 302
    assert _say(client, alpha, "yes", version="").status_code == 302
    assert not _open(db, alpha)
    assert "changed since you opened this page" in _page(client)
    assert _say(client, alpha, "maybe", version=version).status_code == 400
    assert _say(client, alpha, "yes", version=version, item="check:guest_admins").status_code == 404
    assert _say(client, bravo, "yes", version=version).status_code == 404
    # A request that needs more than a yes or a no doesn't take one.
    month_end.put_back(db, alpha, this_month(), "check:guest_admins")
    assert _say(client, alpha, "yes", item="check:guest_admins").status_code == 400
    assert not _open(db, alpha) and not _open(db, bravo)


def test_an_old_answer_does_not_stand_for_a_new_request(client, db, alpha):
    login(client, "priya")
    assert _say(client, alpha, "yes").status_code == 302
    unpack(db)
    day = (datetime.now(UTC) - timedelta(days=150)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "UPDATE objects SET data = replace(data, (SELECT json_extract(data, '$.last')), ?) WHERE kind = 'app_activity'"
        " AND json_extract(data, '$.last') < ?",
        (day, day),
    )
    page = _page(client)
    assert "You said yes" in page and "What we need from you has changed since then." in page
    assert "Change your answer" not in page and "Yes, go ahead" in page


def test_nobody_answers_for_the_client_or_before_the_month_is_approved(client, db, alpha):
    make_user(db, "owner")
    login(client, "owner")
    assert _say(client, alpha, "yes", version="x").status_code == 403
    assert client.post(f"/tenants/{alpha}/client-portal/preview").status_code == 302
    assert "Yes, go ahead" not in _page(client)
    assert _say(client, alpha, "yes", version="x").status_code == 403
    client.post("/client-portal/exit")
    client.post("/logout")
    _plan(db, [alpha])  # this month now waits for approval
    login(client, "priya")
    assert "Yes, go ahead" not in _page(client)
    assert _say(client, alpha, "yes", version="x").status_code == 404  # there's nothing to answer yet
    assert not _open(db, alpha)


def test_a_portal_without_replies_takes_no_answer(client, db, alpha):
    choice = portal.Choice(portal.EVERYTHING.pages - {"replies"})
    login(client, "priya")
    version = _version(_page(client))
    portal.save(db, choice, "admin")
    assert "Yes, go ahead" not in _page(client)
    assert _say(client, alpha, "yes", version=version).status_code in (403, 404)


def test_yes_and_no_share_a_daily_limit(client, db, alpha, monkeypatch):
    monkeypatch.setattr(portal, "DONE_A_DAY", 2)
    login(client, "priya")
    assert _say(client, alpha, "yes").status_code == 302 and _say(client, alpha, "no").status_code == 302
    assert _say(client, alpha, "yes").status_code == 429


def test_the_page_says_when_what_was_agreed_is_done(client, app, db, alpha):
    login(client, "priya")
    assert _say(client, alpha, "yes").status_code == 302
    month_end.put_back(db, alpha, this_month(), "check:guest_admins")
    unpack(db)
    db.execute("DELETE FROM objects WHERE object_id = 'sp-evil'")
    done = "You said yes on "
    assert done not in _page(client)  # passed, but by data read before they said so
    ago = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE client_replies SET created_at = ?", (ago,))
    page = _page(client)
    assert done in page and "this passed when we checked on" in page and TITLE not in page
    other = app.test_client()
    login(other, "sam")
    assert "priya said yes on " in _page(other)
    month_end.leave_out(db, alpha, this_month(), ITEM, "admin")
    assert done not in _page(client)
    month_end.put_back(db, alpha, this_month(), ITEM)
    db.execute("UPDATE client_replies SET created_at = '2026-01-01T00:00:00Z'")
    assert done not in _page(client)


def test_a_no_is_the_start_of_the_reason_for_accepting_the_risk(client, app, db, alpha):
    login(client, "priya")
    assert _say(client, alpha, "no", 'Finance "use" it').status_code == 302
    make_user(db, "owner")
    staff = app.test_client()
    login(staff, "owner")
    sheet = f"/findings/{_finding(db, alpha)['id']}/sheet"
    text = staff.get(sheet).text
    assert 'value="The client chose to leave this as it is on ' in text and "Finance &#34;use&#34; it" in text
    assert "priya" not in text
    assert "The client chose" not in client.get(sheet).text
    assert _say(client, alpha, "yes").status_code == 302
    assert "The client chose" not in staff.get(sheet).text


def test_replies_from_before_are_kept(db, alpha):
    uid = db.execute("SELECT id FROM users WHERE username = 'priya'").fetchone()[0]
    portal.reply(db, alpha, ITEM, "Old", "question", "Which app?", {"id": uid, "username": "priya"})
    [entry] = [e for e in home._reply_entries(db, {alpha: store.get_tenant(db, alpha)})]
    assert "asked about “Old”" in entry.text
    assert not portal.decided(portal.replies_for(db, alpha)[ITEM])
