"""Who may still get a scheduled email or an alert (``mail_access``): asked at every send, for every kind of email, and
the list of those left out (``left_out``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html import unescape
from types import SimpleNamespace

import pytest

from officesentry import alert_email, alerts, delivery, left_out, mail_access, month_end, roles, store
from officesentry import db as db_module
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import SENT, _smtp_ready, fake_smtp, sends  # noqa: F401
from tests.test_email import _schedule as _email

NOW = datetime(2026, 10, 9, 9, 0, tzinfo=UTC)
SAM = "sam@msp.com"


@pytest.fixture
def both(db, two_tenants):
    for t in two_tenants:
        seed_tenant(db, t)
    _smtp_ready(db)
    return two_tenants


@pytest.fixture
def boss(app, db):
    make_user(db, "boss")
    browser = app.test_client()
    login(browser, "boss")
    return browser


def _text(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return unescape(resp.get_data(as_text=True))


def _row(db, table: str, row_id: int):
    return db.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()


def _schedule(db, tenant_id, people, kind="report", reports=("review",), frequency="monthly", **values) -> int:
    ids = [delivery.add_contact(db, of, "", address) for of, address in people]
    return _email(db, tenant_id, ids, kind, reports, frequency, **values)


def _last(db):
    return db.execute("SELECT * FROM email_deliveries ORDER BY id DESC LIMIT 1").fetchone()


def _went_to() -> set[str]:
    return {a.lower() for s in sends() for a in s[3]}


# -- Who an address belongs to ---------------------------------------------------------------------------------------


def _sort(db, address, needs, about=None, **contact):
    cid = delivery.add_contact(db, contact.get("tenant_id"), "", address)
    row = _row(db, "contacts", cid)
    gets, left = mail_access.sort_out(db, [row], needs, about or mail_access.About(schedule_id=1))
    return bool(gets), left[0].why if left else ""


def _needs(*tenants, caps=("reports.security",), anywhere=()):
    return mail_access.Needs(
        {t: frozenset(caps) for t in tenants}, {t: f"Client {t}" for t in tenants}, frozenset(anywhere)
    )


def test_an_address_with_no_account_goes_on(db, two_tenants):
    assert _sort(db, "helpdesk@msp.com", _needs(*two_tenants)) == (True, "")


def test_what_the_account_with_the_address_can_open_decides(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, SAM, role="analyst", tenants=[alpha])
    assert _sort(db, "Sam@MSP.com", _needs(alpha)) == (True, "")
    assert _sort(db, SAM, _needs(bravo)) == (False, f"the account can't see Client {bravo}")
    assert _sort(db, SAM, _needs(alpha, bravo)) == (False, "the account can't see 1 of its 2 clients")
    who = _row(db, "users", uid)
    roles.set_overrides(db, "boss", who, [roles.Override("reports.security", alpha, False)])
    assert _sort(db, SAM, _needs(alpha))[1].startswith("the account doesn't have “")
    assert _sort(db, SAM, _needs(alpha, caps=("reports.email",))) == (True, "")
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    assert _sort(db, SAM, _needs(alpha, caps=("reports.email",))) == (False, "the account is disabled")


def test_the_microsoft_name_counts_and_the_alert_address_does_not(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "sam", role="analyst", tenants=[alpha])
    db.execute("UPDATE users SET entra_upn = 'sam@entra.com', alert_email = 'helpdesk@msp.com' WHERE id = ?", (uid,))
    assert not _sort(db, "SAM@entra.com", _needs(bravo))[0]
    # Anybody sets their own alert address, so it never stops a mailbox others read.
    assert _sort(db, "helpdesk@msp.com", _needs(bravo)) == (True, "")


def test_with_several_accounts_one_that_opens_everything_is_enough(db, two_tenants):
    make_user(db, SAM, role="analyst")
    assert not _sort(db, SAM, _needs(*two_tenants))[0]
    other = make_user(db, "sam.admin")
    db.execute("UPDATE users SET entra_upn = ? WHERE id = ?", (SAM, other))
    assert _sort(db, SAM, _needs(*two_tenants)) == (True, "")


def test_a_clients_own_account_is_asked_for_the_client_not_for_what_its_portal_shows(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "kim@alpha.com", role="client", tenants=[alpha])
    assert _sort(db, "kim@alpha.com", _needs(alpha, caps=("billing.view",)), tenant_id=alpha) == (True, "")
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (uid,))
    mail_access.client_lost(db, _row(db, "users", uid), [alpha])
    assert not _sort(db, "kim@alpha.com", _needs(alpha), tenant_id=alpha)[0]


def test_a_clients_contact_whose_sign_in_was_never_for_that_client_goes_on(boss, db, two_tenants):
    alpha, bravo = two_tenants
    who = "director@group.com"
    uid = make_user(db, who, role="client", tenants=[bravo])
    assert _sort(db, who, _needs(alpha), tenant_id=alpha) == (True, "")
    assert not _sort(db, who, _needs(alpha, bravo))[0]  # but not an email across clients
    for tenants, gets in ([alpha, bravo], True), ([bravo], False), ([alpha, bravo], True):
        boss.post(f"/admin/users/{uid}", data={"role": "client", "tenants": tenants})
        assert _sort(db, who, _needs(alpha), tenant_id=alpha)[0] is gets
    boss.post(f"/admin/users/{uid}", data={"role": "client", "tenants": [bravo], "disabled": "1"})
    assert _sort(db, who, _needs(alpha), tenant_id=alpha) == (False, "the account is disabled")


def test_a_second_account_with_the_address_is_asked_about_again(boss, db, two_tenants):
    uid = make_user(db, SAM)
    _sort(db, SAM, _needs(*two_tenants))
    cid = db.execute("SELECT id FROM contacts").fetchone()[0]
    for how in ({"disabled": "1"}, None):
        mail_access.decide(db, cid, mail_access.GONE, mail_access.About(), mail_access.KEEP, "boss")
        url = f"/admin/users/{uid}" + ("" if how else "/delete")
        boss.post(url, data={"role": "admin", **(how or {})})
        assert not _sort(db, SAM, _needs(*two_tenants))[0]
        db.execute("UPDATE users SET disabled = 0")


def test_keeping_holds_for_that_email_and_reason_only(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, SAM, role="analyst", tenants=[alpha])
    one, two = _schedule(db, bravo, [(None, SAM)]), _schedule(db, bravo, [])
    cid = db.execute("SELECT id FROM contacts").fetchone()[0]
    about = mail_access.About(schedule_id=one)
    mail_access.decide(db, cid, mail_access.ACCESS, about, mail_access.KEEP, "boss")
    assert _sort(db, SAM, _needs(bravo), about)[0]
    assert not _sort(db, SAM, _needs(bravo), mail_access.About(schedule_id=two))[0]
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    assert not _sort(db, SAM, _needs(bravo), about)[0]
    # A leaver's mailbox somebody else reads: every email, and still once the account is deleted.
    mail_access.decide(db, cid, mail_access.GONE, mail_access.About(), mail_access.KEEP, "boss")
    assert _sort(db, SAM, _needs(bravo), mail_access.About(schedule_id=two))[0]
    mail_access.account_gone(db, _row(db, "users", uid))
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    assert _sort(db, SAM, _needs(bravo), about)[0]


# -- Every sender ----------------------------------------------------------------------------------------------------


@pytest.fixture
def lost(db, both):
    """Sam sees Alpha only, and is on every kind of email beside a mailbox with no account."""
    make_user(db, SAM, role="analyst", tenants=[both[0]])
    return both


@pytest.mark.parametrize(
    "reports", [(), ("upcoming",), ("today",), ("views",)], ids=["digest", "coming up", "ledger", "views"]
)
def test_an_email_across_clients_leaves_out_whoever_misses_one(app, db, lost, vault, reports):
    sid = _schedule(db, None, [(None, SAM), (None, "desk@msp.com")], "digest", reports, "weekly")
    if reports == ("views",):
        delivery.set_schedule_views(db, sid, [delivery.ScheduledView("mailboxes", "Mine", "", "csv")])
    row = _row(db, "email_schedules", sid)
    assert delivery.send_schedule(app, db, vault, row, now=NOW) is None
    assert _went_to() == {"desk@msp.com"}
    assert _last(db)["left_out"] == f"{SAM} (the account can't see 1 of its 2 clients)"


def test_a_clients_report_only_asks_for_that_client(app, db, lost, vault):
    alpha, bravo = lost
    for tenant, error in ((alpha, None), (bravo, "nobody on it may still get it")):
        SENT.clear()
        row = _row(db, "email_schedules", _schedule(db, tenant, [(None, SAM)], reports=["review"]))
        said = delivery.send_schedule(app, db, vault, row)
        assert (said is None) if error is None else (error in said)
        assert _went_to() == ({SAM} if error is None else set())
    failed = _last(db)
    assert failed["status"] == "failed" and "can't see Bravo Inc" in failed["error"]
    assert delivery.retry_delivery(app, db, vault, failed, "boss") is not None  # a retry asks again
    db.execute("UPDATE users SET all_tenants = 1 WHERE username = ?", (SAM,))
    assert delivery.retry_delivery(app, db, vault, _last(db), "boss") is None and _went_to() == {SAM}


def test_a_report_they_may_not_open_keeps_the_email_from_them(app, db, both, vault):
    uid = make_user(db, SAM, role="analyst", tenants=[both[0]])
    row = _row(db, "email_schedules", _schedule(db, both[0], [(None, SAM)], reports=["review", "data:mailboxes"]))
    assert delivery.who_gets(db, row)[1] == []
    roles.set_overrides(db, "boss", _row(db, "users", uid), [roles.Override("reports.email", None, False)])
    assert [x.reason for x in delivery.who_gets(db, row)[1]] == [mail_access.ACCESS]


def test_a_new_findings_alert_goes_by_client(app, db, lost, vault):
    alpha, bravo = lost
    aid = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (NULL, 'high', '2026-01-01T00:00:00Z')"
    ).lastrowid
    delivery.set_recipients(db, "alert", aid, [delivery.add_contact(db, None, "", SAM)])
    db.execute("UPDATE findings SET first_seen = '2026-01-01T00:00:00Z' WHERE id IN (SELECT MIN(id) FROM findings)")
    for tenant in lost:
        SENT.clear()
        db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
            " VALUES (?, 'legacy_auth', 'old', 'critical', 'Old', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            (tenant,),
        )
        new = db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
            " VALUES (?, 'legacy_auth', 'new', 'critical', 'New', '', '2026-10-09T08:00:00Z', '2026-10-09T08:00:00Z')",
            (tenant,),
        ).lastrowid
        delivery.after_sync(app, db, vault, store.get_tenant(db, tenant), [new], once_key=f"run:{tenant}")
        assert _went_to() == ({SAM} if tenant == alpha else set())
    failed = _last(db)
    assert failed["status"] == "failed" and failed["retry_at"] is None and SAM in failed["left_out"]
    assert "nobody is left" in delivery.retry_delivery(app, db, vault, failed, "boss")
    db.execute("UPDATE users SET all_tenants = 1 WHERE username = ?", (SAM,))
    assert delivery.retry_delivery(app, db, vault, failed, "boss") is None and _went_to() == {SAM}


def test_changes_by_email_go_to_those_who_see_the_client(app, db, lost, vault):
    delivery.add_contact(db, None, "", SAM)
    db.execute("INSERT INTO settings (key, value) VALUES ('alerts.email', '1')")
    for tenant in lost:
        SENT.clear()
        t = store.get_tenant(db, tenant)
        message = alerts.Message("activity.changes", "Changed", "", "http://x", dict(t))
        took = alert_email.send(db, alerts.Alerting("http://x", vault, app), message, alerts.settings(db))
        assert took is (tenant == lost[0]) and _went_to() == ({SAM} if took else set())
    assert _last(db)["status"] == "failed" and "Bravo Inc" in _last(db)["error"]


def test_an_approved_month_checks_too(app, db, lost, vault):
    alpha, bravo = lost
    delivery.add_contact(db, bravo, "", "pat@bravo.com")
    team = delivery.add_contact(db, None, "", SAM)
    plan = month_end.save_plan(db, {**_plan(), "bcc_team": 1}, "boss")
    month_end.apply_plan(db, month_end.get_plan(db, plan), [bravo], "boss", "UTC", NOW)
    s = db.execute("SELECT * FROM email_schedules WHERE tenant_id = ?", (bravo,)).fetchone()
    delivery.set_recipients(db, "schedule", s["id"], [team])
    tenant = store.get_tenant(db, bravo)
    files = [("a.pdf", "application/pdf", b"x")]
    error = delivery.send_frozen(app, db, vault, s, tenant, "2026-09", files, user="boss", now=NOW)
    assert "nobody on it may still get it" in error and not sends()
    assert not month_end.emailed(month_end.get_plan(db, plan), db, bravo)


def _plan() -> dict:
    return {
        "name": "Monthly",
        "reports": ["review"],
        "include_xlsx": 0,
        "delivery": "email",
        "mode": "approval",
        "subject": "",
        "message": "",
        "day_of_month": 1,
        "hour": 8,
        "timezone": "",
        "bcc_team": 0,
    }


def test_the_timer_says_once_that_nobody_is_left_and_sends_once_somebody_is(app, db, lost, vault, cfg):
    sid = _schedule(db, None, [(None, SAM)], "digest", (), "weekly", day_of_week=0)
    for minute in range(3):
        delivery.tick(app, db, vault, cfg, NOW + timedelta(minutes=minute))
    rows = db.execute("SELECT status, error, left_out FROM email_deliveries").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "failed" and "Left out: sam@msp.com" in rows[0]["error"]
    assert _row(db, "email_schedules", sid)["last_status"] == "failed" and not sends()
    db.execute("UPDATE users SET all_tenants = 1 WHERE username = ?", (SAM,))
    delivery.tick(app, db, vault, cfg, NOW + timedelta(minutes=5))
    assert _went_to() == {SAM}


# -- Accounts that go ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["disabled", "deleted"])
@pytest.mark.parametrize("ticked", [True, False])
def test_the_address_comes_off_in_the_same_step(boss, db, two_tenants, how, ticked):
    alpha, _ = two_tenants
    uid = make_user(db, SAM, role="analyst", tenants=[alpha])
    db.execute("UPDATE users SET alert_email = 'helpdesk@msp.com' WHERE id = ?", (uid,))
    for tenant, address in ((None, SAM), (alpha, SAM), (None, "helpdesk@msp.com")):
        delivery.add_contact(db, tenant, "", address)
    page = _text(boss.get(f"/admin/users/{uid}"))
    assert page.count('name="remove_contacts" value="own" checked') == 2  # beside Disable, and beside Delete
    assert page.count('name="remove_contacts" value="alerts">') == 2  # others may read that one
    form = {"remove_contacts": "own"} if ticked else {}
    if how == "disabled":
        said = _text(
            boss.post(
                f"/admin/users/{uid}",
                data={"role": "analyst", "tenants": [str(alpha)], "disabled": "1", **form},
                follow_redirects=True,
            )
        )
    else:
        said = _text(boss.post(f"/admin/users/{uid}/delete", data=form, follow_redirects=True))
    there = [r[0] for r in db.execute("SELECT email FROM contacts ORDER BY id")]
    assert there == (["helpdesk@msp.com"] if ticked else [SAM, SAM, "helpdesk@msp.com"])
    assert ("Took sam@msp.com off the emails of your team and Alpha Ltd" in said) is ticked
    for c in db.execute("SELECT * FROM contacts").fetchall():  # and if it stays, it's left out from now on
        gets, _ = mail_access.sort_out(db, [c], _needs(alpha), mail_access.About(schedule_id=1))
        assert bool(gets) is (c["email"] == "helpdesk@msp.com")


def test_saving_an_account_that_stays_enabled_takes_nothing_off(boss, db, two_tenants):
    uid = make_user(db, SAM, role="analyst", tenants=[two_tenants[0]])
    delivery.add_contact(db, None, "", SAM)
    boss.post(f"/admin/users/{uid}", data={"role": "analyst", "remove_contacts": "own"})
    assert db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1


def test_the_update_finds_addresses_whose_account_was_deleted_before_it(tmp_path):
    conn = db_module.connect(tmp_path / "old.db")
    files = db_module.migration_files()
    for version, path in files:
        if version == 90:
            who = {"gone@msp.com": 1, "early@msp.com": 1, "back@msp.com": 1, "desk@msp.com": 0}
            for address, deleted in who.items():
                made = "2026-05-01T00:00:00Z" if address != "early@msp.com" else "2026-07-01T00:00:00Z"
                conn.execute("INSERT INTO contacts (email, created_at) VALUES (?, ?)", (address.upper(), made))
                if deleted:
                    conn.execute(
                        "INSERT INTO audit_log (ts, action, detail) VALUES ('2026-06-01T00:00:00Z', 'user_deleted', ?)",
                        (address,),
                    )
            make_user(conn, "back@msp.com")
        conn.executescript(path.read_text(encoding="utf-8"))
    gone = [r[0] for r in conn.execute("SELECT email FROM contacts WHERE account_gone_at IS NOT NULL")]
    conn.close()
    assert gone == ["GONE@MSP.COM"]  # not one added since, nor one whose account is back


# -- The list --------------------------------------------------------------------------------------------------------


@pytest.fixture
def listed(db, lost):
    """Sam on the digest and Bravo's report, and a deleted account's address on Alpha's."""
    alpha, bravo = lost
    ids = SimpleNamespace(alpha=alpha, bravo=bravo)
    ids.digest = _schedule(db, None, [(None, SAM)], "digest", (), "weekly")
    ids.bravos = _schedule(db, bravo, [(None, SAM)], last_period="2099-01")
    ids.alphas = _schedule(db, alpha, [(None, "old@msp.com"), (None, SAM)], last_period="2099-01")
    db.execute("UPDATE contacts SET account_gone_at = '2026-10-01T00:00:00Z' WHERE email = 'old@msp.com'")
    return ids


def test_the_list_says_who_which_emails_and_why(boss, db, listed):
    found = left_out.everything(db)
    assert [(a.email, a.reason, [m.about.schedule_id for m in a.missed]) for a in found.addresses] == [
        ("old@msp.com", "gone", [listed.alphas]),
        (SAM, "access", [listed.digest, listed.bravos]),
    ]
    assert set(found.nobody) == {f"schedule:{listed.digest}", f"schedule:{listed.bravos}"}
    page = _text(boss.get("/emails"))
    assert "2 addresses no longer get some emails" in page and "The account was deleted." in page
    assert "Bravo Inc" in page and "the account can't see 1 of its 2 clients" in page
    today = _text(boss.get("/today"))
    assert "2 addresses no longer get some emails" in today and "/emails#left-out" in today


def _press(browser, what, email=SAM, reason="access"):
    return browser.post(f"/emails/left-out/{what}", data={"email": email, "reason": reason}, follow_redirects=True)


def test_keep_sending_is_for_settings_and_goes_in_the_log(app, boss, db, vault, listed):
    assert "goes on getting those emails" in _text(_press(boss, "keep"))
    assert [a.email for a in left_out.everything(db).addresses] == ["old@msp.com"]
    log = db.execute("SELECT * FROM audit_log WHERE action = 'email_address_kept'").fetchone()
    assert log["username"] == "boss" and SAM in log["detail"] and "Client digest · every client" in log["detail"]
    assert delivery.send_schedule(app, db, vault, _row(db, "email_schedules", listed.digest), now=NOW) is None
    assert _went_to() == {SAM}
    make_user(db, "ann", role="analyst", all_tenants=True)
    ann = app.test_client()
    login(ann, "ann")
    assert _press(ann, "keep", "old@msp.com", "gone").status_code == 403


def test_keep_sending_asks_for_the_password(app, db, listed, monkeypatch):
    from officesentry.web import email

    assert email.keep_sending.confirms


def test_remove_and_leave_out(boss, db, listed):
    _press(boss, "remove", "old@msp.com", "gone")
    assert db.execute("SELECT 1 FROM contacts WHERE email = 'old@msp.com'").fetchone() is None
    _press(boss, "leave")
    found = left_out.everything(db)
    assert found.to_look_at == [] and len(found.addresses) == 1  # still left out, only not mentioned
    assert "no longer get" not in _text(boss.get("/emails"))
    # On another email it can't get, it's back on the list.
    _schedule(db, listed.bravo, [(None, SAM)], reports=["evidence"], last_period="2099-01")
    assert [a.email for a in left_out.everything(db).to_look_at] == [SAM]


def test_somebody_with_one_client_sees_that_clients_emails_only(app, db, listed):
    make_user(db, "ann", role="analyst", tenants=[listed.alpha])
    ann = app.test_client()
    login(ann, "ann")
    page = _text(ann.get("/emails"))
    assert "old@msp.com" in page and "Bravo" not in page and "Keep sending</button>" not in page
    assert _press(ann, "leave").status_code == 404  # Sam misses nothing they can see


def test_changing_what_an_email_sends_asks_again_about_who_was_kept(boss, db, listed):
    _press(boss, "keep")
    contacts = [r[0] for r in db.execute("SELECT contact_id FROM email_schedule_recipients WHERE schedule_id = 2")]
    form = {
        "reports": ["review"],
        "frequency": "monthly",
        "day_of_month": "1",
        "hour": "8",
        "contacts": [str(c) for c in contacts],
        "message": "Hello",
        "include_xlsx": "1",
    }
    url = f"/schedules/{listed.bravos}/edit"
    boss.post(url, data=form)
    row = _row(db, "email_schedules", listed.bravos)
    assert row["message"] == "Hello" and delivery.who_gets(db, row)[1] == []
    page = _text(boss.post(url, data={**form, "reports": ["review", "evidence"]}, follow_redirects=True))
    assert "It won't go to sam@msp.com (the account can't see Bravo Inc)" in page


def test_the_team_is_told_once_for_each_address(app, db, vault, cfg, listed):
    delivery.add_contact(db, None, "", "desk@msp.com")
    assert left_out.tell(app, db, vault, cfg, NOW)
    said = sends()[-1][2]
    assert "2 addresses no longer get some emails" in said["Subject"]
    body = said.as_string()
    assert "Bravo" not in body  # it goes to the whole team
    for hours in (0.5, 2, 30):
        assert not left_out.tell(app, db, vault, cfg, NOW + timedelta(hours=hours))
    make_user(db, "kay@msp.com", role="analyst")
    delivery.set_recipients(db, "schedule", listed.bravos, [delivery.add_contact(db, None, "", "kay@msp.com")])
    assert left_out.tell(app, db, vault, cfg, NOW + timedelta(hours=40))
    assert "1 address no longer gets some emails" in sends()[-1][2]["Subject"]


def test_alerts_about_office_sentry_leave_out_whoever_is_gone(app, boss, db, vault, cfg, listed):
    for address in ("off@msp.com", "desk@msp.com"):
        delivery.add_contact(db, None, "", address)
    make_user(db, "off@msp.com", role="analyst")
    db.execute("UPDATE users SET disabled = 1 WHERE username = 'off@msp.com'")
    assert left_out.tell(app, db, vault, cfg, NOW)
    assert "Nobody gets these by email." not in _text(boss.get("/admin/status"))
    # Sam still has an account, and these hold no client's data.
    assert _went_to() == {SAM, "desk@msp.com"}
    assert _last(db)["left_out"].count("the account") == 2
    db.execute("DELETE FROM contacts WHERE email IN (?, 'desk@msp.com')", (SAM,))
    assert delivery.system_contacts(db)[0] == []
    assert "Nobody gets these by email." in _text(boss.get("/admin/status"))


# -- Client groups ---------------------------------------------------------------------------------------------------


def test_deleting_a_group_pauses_its_emails_until_somebody_chooses(app, boss, db, vault, cfg, lost):
    alpha, bravo = lost
    gid = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('Gold', '2026-01-01')").lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (gid, alpha))
    sid = _schedule(db, None, [(None, SAM)], "digest", (), "weekly")
    db.execute("UPDATE email_schedules SET group_id = ? WHERE id = ?", (gid, sid))
    old = _row(db, "email_schedules", sid)
    assert delivery.who_gets(db, old)[1] == []  # Sam sees all of Gold
    assert "will be paused until you choose who it covers" in _text(boss.get(f"/admin/groups/{gid}"))
    page = _text(boss.post(f"/admin/groups/{gid}/delete", follow_redirects=True))
    assert "1 email that covered it is paused" in page
    delivery.tick(app, db, vault, cfg, NOW)
    for press in ("toggle", "send"):
        page = _text(boss.post(f"/schedules/{sid}/{press}", follow_redirects=True))
        assert "It covered the client group “Gold”, which has been deleted" in page
    assert not sends() and not _row(db, "email_schedules", sid)["enabled"]
    # A send that had already read the email doesn't widen to every client either.
    data = delivery.digest_data(db, "weekly", NOW, old["group_id"])
    assert data["tenants"] == 0
    contact = db.execute("SELECT id FROM contacts").fetchone()[0]
    form = {"frequency": "weekly", "day_of_week": "0", "hour": "8", "contacts": [str(contact)]}
    boss.post(f"/schedules/{sid}/edit", data=form)
    boss.post(f"/schedules/{sid}/toggle")
    row = _row(db, "email_schedules", sid)
    assert row["enabled"] and row["group_deleted"] is None and row["group_id"] is None
