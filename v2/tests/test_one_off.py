"""Email this: one report sent once from its page, after seeing exactly what goes (one_off.py)."""

import json
import re
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, delivery, issued, mailer, one_off, store
from officesentry.permissions import SEE
from officesentry.reports.export import pdf_available
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import SENT, FakeSMTP, _smtp_ready, fake_smtp, sends  # noqa: F401
from tests.test_limited_roles import _limited


@pytest.fixture
def alpha(db, two_tenants):
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    seed_tenant(db, two_tenants[0])
    _smtp_ready(db)
    return two_tenants[0]


@pytest.fixture
def staff(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    return client


@pytest.fixture
def pat(db, alpha):
    return delivery.add_contact(db, alpha, "Pat", "pat@alpha.example")


@pytest.fixture
def sam(db, alpha):
    return delivery.add_contact(db, None, "Sam", "sam@msp.example")


def _make(client, tenant, contacts, key="all-users", query="", fmt="xlsx", **more):
    """Fill the form in. Returns the page that shows it."""
    resp = client.post(
        f"/tenants/{tenant}/email-this/{key}{query}", data={"contacts": contacts, "format": fmt, "subject": "", **more}
    )
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return resp.headers["Location"]


def _seen(page: str) -> dict:
    return {"seen": re.search(r'name="seen" value="(\w+)"', page)[1]}


def _send(client, url):
    page = client.get(url).get_data(as_text=True)
    return client.post(url + "/send", data=_seen(page), follow_redirects=True)


def _files():
    msg = sends()[-1][2]
    return {p.get_filename(): p.get_payload(decode=True) for p in msg.walk() if p.get_filename()}


def _rows(data: bytes, title: str) -> list[str]:
    book = load_workbook(BytesIO(data))
    sheet = next(s for s in book if s.title == title)
    return [" ".join(str(c.value) for c in row if c.value is not None) for row in sheet.iter_rows()]


def _view(db, client, tenant):
    """A filter from the page itself: one that leaves some rows of All users."""
    page = client.get(f"/tenants/{tenant}/data/all-users").get_data(as_text=True)
    assert f"/tenants/{tenant}/email-this/all-users" in page
    return "?f=all-users/type:Guest&hide=all-users/department"


def test_a_filtered_report_goes_as_it_was_shown(staff, db, alpha, pat, sam):
    query = _view(db, staff, alpha)
    page = staff.get(f"/tenants/{alpha}/data/all-users{query}").get_data(as_text=True)
    assert re.search(r'email-this/all-users\?[^"]*Guest', page)
    url = _make(staff, alpha, [pat, sam], query=query, message="The list you asked for")
    shown = staff.get(url).get_data(as_text=True)
    assert "pat@alpha.example, with a hidden copy to sam@msp.example" in shown and not sends()
    looked_at = staff.get(url + "/files/0").data
    downloaded = staff.get(f"/tenants/{alpha}/data/all-users.xlsx{query}").data
    title = load_workbook(BytesIO(looked_at)).sheetnames[-1]
    assert _rows(looked_at, title) == _rows(downloaded, title)

    assert "Sent to pat@alpha.example, sam@msp.example" in _send(staff, url).get_data(as_text=True)
    (_, _, msg, to), files = sends()[0], _files()
    assert set(to) == {"pat@alpha.example", "sam@msp.example"} and "sam@" not in msg["To"]
    assert list(files.values()) == [looked_at] and "The list you asked for" in str(msg)
    (kept,) = issued.history(db, alpha)
    assert issued.get(db, alpha, kept["files"][0]["id"])["data"] == looked_at
    assert "pat@alpha.example" in staff.get(f"/tenants/{alpha}/report-history").get_data(as_text=True)
    row = db.execute("SELECT * FROM email_deliveries").fetchone()
    assert (row["status"], row["schedule_id"], row["sent_by"]) == ("sent", None, "admin")
    assert db.execute("SELECT detail FROM audit_log WHERE action = 'report_emailed'").fetchone()
    # Sent, so it's gone: nothing is left to send twice.
    assert not db.execute("SELECT 1 FROM report_draft_files").fetchone() and staff.get(url).status_code == 404


def test_following_somebody_doesnt_offer_to_email_everybody(staff, db, alpha):
    """The page shows one person's rows, and an email would hold them all."""
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    person = snap.objects("users", "user")[0]["_id"]
    url = f"/tenants/{alpha}/data/all-users"
    assert "/email-this/" in staff.get(url).get_data(as_text=True)
    assert "/email-this/" not in staff.get(f"{url}?about=users/{person}").get_data(as_text=True)


def test_other_people_or_another_look_means_seeing_it_again(staff, db, alpha, pat, sam):
    url = _make(staff, alpha, [pat, sam])
    seen = _seen(staff.get(url).get_data(as_text=True))
    db.execute("DELETE FROM contacts WHERE id = ?", (sam,))
    again = staff.post(url + "/send", data=seen, follow_redirects=True).get_data(as_text=True)
    assert "has changed since you opened this" in again and "sam@" not in again and not sends()
    db.execute("UPDATE settings SET value = 'Other IT' WHERE key = 'brand_name'")
    assert "has changed" in staff.post(url + "/send", data=_seen(again), follow_redirects=True).get_data(as_text=True)
    assert "has changed" in staff.post(url + "/send", follow_redirects=True).get_data(as_text=True) and not sends()
    _send(staff, url)
    assert len(sends()) == 1


def test_an_account_that_lost_its_access_is_left_out(staff, db, alpha, pat):
    uid = make_user(db, "jo@msp.example", role="analyst", tenants=[alpha])
    jo = delivery.add_contact(db, None, "Jo", "jo@msp.example")
    url = _make(staff, alpha, [pat, jo])
    seen = _seen(staff.get(url).get_data(as_text=True))
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    again = staff.post(url + "/send", data=seen, follow_redirects=True).get_data(as_text=True)
    assert "has changed" in again and "Left out: Jo" in again and not sends()


def test_it_warns_about_names_and_what_the_client_doesnt_see(staff, db, alpha, pat, sam):
    choice = client_portal.Choice(frozenset({"history"}), frozenset({"mfa"}), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=alpha)
    page = staff.get(_make(staff, alpha, [pat])).get_data(as_text=True)
    assert 'id="names-people"' in page and 'id="unusual"' in page and "which their people can open" in page
    assert 'id="unusual"' not in staff.get(_make(staff, alpha, [pat], key="mfa")).get_data(as_text=True)
    team = staff.get(_make(staff, alpha, [sam])).get_data(as_text=True)  # nobody at the client gets it
    assert 'id="names-people"' not in team and 'id="unusual"' not in team


def test_a_copy_for_the_team_isnt_in_the_clients_history(staff, db, alpha, sam):
    page = _send(staff, _make(staff, alpha, [sam])).get_data(as_text=True)
    assert "Sent to sam@msp.example." in page and "report history." not in page
    assert sends() and not issued.history(db, alpha)


def test_findings_leave_out_what_the_clients_copy_does(staff, db, alpha, pat, sam, monkeypatch):
    key = db.execute("SELECT rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (alpha,)).fetchone()[
        0
    ]
    monkeypatch.setattr(one_off, "_left_out", lambda *a: frozenset({key}))
    assert 'id="left-out"' in staff.get(_make(staff, alpha, [pat], key="findings")).get_data(as_text=True)
    assert 'id="left-out"' not in staff.get(_make(staff, alpha, [sam], key="findings")).get_data(as_text=True)
    theirs, ours = (
        json.loads(r["about"])["tables"][0][1] for r in db.execute("SELECT about FROM report_drafts ORDER BY id")
    )
    assert theirs < ours


def test_a_check_left_out_since_means_making_it_again(staff, db, alpha, pat, monkeypatch):
    key = db.execute("SELECT rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (alpha,)).fetchone()[
        0
    ]
    url = _make(staff, alpha, [pat], key="findings")
    seen = _seen(staff.get(url).get_data(as_text=True))
    monkeypatch.setattr(one_off, "_left_out", lambda *a: frozenset({key}))
    page = staff.get(url).get_data(as_text=True)
    assert 'id="out-since"' in page and "/send" not in page
    page = staff.post(url + "/send", data=seen, follow_redirects=True).get_data(as_text=True)
    assert "since this was made" in page and not sends()
    _send(staff, _make(staff, alpha, [pat], key="findings"))
    assert len(sends()) == 1


def test_a_failed_send_can_be_tried_again_and_isnt_kept(staff, db, alpha, pat):
    url = _make(staff, alpha, [pat])
    FakeSMTP.fail_with = OSError("no route")
    page = _send(staff, url).get_data(as_text=True)
    assert "Sending failed" in page and 'id="failed"' in page and not issued.history(db, alpha)
    emails = staff.get(f"/tenants/{alpha}/schedules").get_data(as_text=True)
    assert "Failed" in emails and "/retry" not in emails  # it's sent again from its own page
    FakeSMTP.fail_with = None
    _send(staff, url)
    assert len(sends()) == 1 and issued.history(db, alpha)


def test_two_presses_send_one(staff, app, db, vault, alpha, pat):
    url = _make(staff, alpha, [pat])
    db.execute("UPDATE report_drafts SET sending_at = ?", (one_off.datetime.now(one_off.UTC).strftime(one_off.ISO),))
    assert "being sent now" in _send(staff, url).get_data(as_text=True) and not sends()
    db.execute("UPDATE report_drafts SET sending_at = datetime('now', '-1 hour')")
    db.execute("UPDATE report_drafts SET sending_at = strftime('%Y-%m-%dT%H:%M:%SZ', sending_at)")
    assert 'id="stopped"' in staff.get(url).get_data(as_text=True)
    _send(staff, url)
    assert len(sends()) == 1


def test_changing_it_keeps_what_was_filled_in(staff, db, alpha, pat):
    url = _make(staff, alpha, [pat], message="First go", query="?f=all-users/type:Guest")
    change = re.search(r'href="([^"]*draft=\d+)"', staff.get(url).get_data(as_text=True))[1].replace("&amp;", "&")
    form = staff.get(change).get_data(as_text=True)
    assert "First go" in form and re.search(rf'value="{pat}"\s+checked', form) and "Guest" in form
    resp = staff.post(change, data={"contacts": [pat], "format": "xlsx", "message": "Second"})
    assert resp.status_code == 302 and db.execute("SELECT COUNT(*) FROM report_drafts").fetchone()[0] == 1


def test_what_cant_be_sent_says_why(staff, db, two_tenants, alpha, pat):
    bravo = two_tenants[1]
    theirs = delivery.add_contact(db, bravo, "Lee", "lee@bravo.example")
    form = {"contacts": [theirs], "format": "xlsx"}  # another client's contact isn't one of this one's
    assert "Choose who" in staff.post(f"/tenants/{alpha}/email-this/all-users", data=form).get_data(as_text=True)
    who = f"/tenants/{alpha}/email-this/mfa?f=accounts/row-who:Admin"
    assert "Email it without that filter" in staff.get(who).get_data(as_text=True)
    form = {"contacts": [theirs], "format": "xlsx"}
    page = staff.post(f"/tenants/{bravo}/email-this/all-users", data=form).get_data(as_text=True)
    assert "nothing to send" in page  # nothing was ever read there
    assert staff.get(f"/tenants/{alpha}/email-this/nope").status_code == 404
    url = _make(staff, alpha, [pat])
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    page = staff.get(url).get_data(as_text=True)
    assert "is paused" in page and "Send now" not in page
    assert not db.execute("SELECT 1 FROM email_deliveries").fetchone()


def test_without_email_set_up_it_can_be_looked_at_but_not_sent(staff, db, alpha, pat):
    url = _make(staff, alpha, [pat])
    seen = _seen(staff.get(url).get_data(as_text=True))
    db.execute("DELETE FROM settings WHERE key LIKE 'mail_%' OR key LIKE 'smtp_%'")
    form = staff.get(f"/tenants/{alpha}/email-this/all-users").get_data(as_text=True)
    assert "Email isn't set up yet." in form and "Set up email" in form
    page = staff.get(url).get_data(as_text=True)
    assert "Set up email first" in page and "Send now" not in page
    staff.post(url + "/send", data=seen)
    assert not sends()


def test_only_somebody_who_opens_the_report_sends_or_sees_it(app, client, db, alpha, pat):
    from officesentry import roles

    make_user(db, "admin")
    login(client, "admin")
    url = _make(client, alpha, [pat])
    uid = make_user(db, "ann", role="analyst", tenants=[alpha])
    ann = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    assert roles.access_for(db, ann).can("emails.manage", alpha)
    client = app.test_client()
    login(client, "ann")
    assert client.get(url).status_code == 200
    for lost in one_off.capabilities(db, "all-users") | {"export", "emails.manage"}:
        db.execute("DELETE FROM user_access")
        db.execute(
            "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at, created_by)"
            " VALUES (?, ?, NULL, 0, 'x', 'x')",
            (uid, lost),
        )
        for path in (url, url + "/body", url + "/files/0", f"/tenants/{alpha}/email-this/all-users"):
            assert client.get(path).status_code == 403, (lost, path)
        assert client.post(url + "/send").status_code == 403


def test_it_goes_after_a_day(staff, db, alpha, pat):
    url = _make(staff, alpha, [pat])
    db.execute("UPDATE report_drafts SET created_at = '2026-01-01T00:00:00Z'")
    assert staff.get(url).status_code == 404
    one_off.prune(db)
    assert not db.execute("SELECT 1 FROM report_draft_files").fetchone()


def test_too_big_for_microsoft_is_said_before_sending(staff, db, alpha, pat, monkeypatch):
    url = _make(staff, alpha, [pat])
    db.execute("INSERT INTO settings (key, value) VALUES ('mail_transport', 'graph')")
    monkeypatch.setattr(mailer, "GRAPH_MAX_ATTACHMENT_BYTES", 10)
    assert 'id="too-big"' in staff.get(url).get_data(as_text=True)


@pytest.mark.skipif(not pdf_available(), reason="needs WeasyPrint")
def test_a_pdf_and_both(staff, db, alpha, pat, monkeypatch):
    from officesentry.web import printing

    monkeypatch.setattr(printing, "PDF_MAX_ROWS", 1)
    url = _make(staff, alpha, [pat], fmt="pdf")
    assert 'id="cut"' in staff.get(url).get_data(as_text=True)
    assert staff.get(url + "/files/0").data.startswith(b"%PDF")
    url = _make(staff, alpha, [pat], fmt="both")
    assert 'id="cut"' not in staff.get(url).get_data(as_text=True)
    _send(staff, url)
    assert [name.rsplit(".", 1)[1] for name in _files()] == ["pdf", "xlsx"]


def test_a_column_from_another_report_goes_only_between_people_who_open_both(client, db, alpha, pat):
    query = "?with=forwarding:all-users/department&f=forwarding/department-from-all-users:Sales"
    choice = client_portal.Choice(frozenset({"history"}), frozenset({"mailboxes"}), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=alpha)
    mail_only = [c for c in SEE if c != "reports.identity"]
    _limited(db, "mail-only@msp.example", [*mail_only, "emails.manage"], [alpha])
    make_user(db, "admin")
    both, one = (delivery.add_contact(db, None, "", a) for a in ("admin", "mail-only@msp.example"))
    db.execute("UPDATE contacts SET email = 'admin@msp.example' WHERE id = ?", (both,))
    login(client, "admin")
    url = _make(client, alpha, [pat, both, one], key="mailboxes", query=query)
    page = client.get(url).get_data(as_text=True)
    assert "Left out: mail-only@msp.example" in page and "portal" in page  # the client's portal doesn't show All users
    looked_at = client.get(url + "/files/0").data
    assert any(
        "Sales" in row for title in load_workbook(BytesIO(looked_at)).sheetnames for row in _rows(looked_at, title)
    )
    client.post("/logout")
    login(client, "mail-only@msp.example")
    for path in ("", "/body", "/files/0"):
        assert client.get(url + path).status_code == 403, path
    assert client.post(url + "/send").status_code == 403
    form = f"/tenants/{alpha}/email-this/mailboxes{query}"
    assert "Take that column out first" in client.get(form).get_data(as_text=True).replace("&#39;", "'")
    before = db.execute("SELECT COUNT(*) FROM report_drafts").fetchone()[0]
    client.post(form, data={"contacts": [pat], "format": "xlsx", "subject": "", "message": ""})
    assert db.execute("SELECT COUNT(*) FROM report_drafts").fetchone()[0] == before
    client.post("/logout")
    login(client, "admin")
    _send(client, url)
    assert "mail-only@msp.example" not in sends()[-1][3]
    assert {r[0] for r in db.execute("SELECT kind FROM issued_reports")} == {"view:mailboxes+all-users"}
