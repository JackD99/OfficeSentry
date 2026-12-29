"""Confirming it's you before a change an intruder would want (web/confirm.py): a signed-in browser isn't enough."""

from __future__ import annotations

import html
import inspect
import re
from pathlib import Path

import pytest

from officesentry import totp
from officesentry.config import load_config, setup_token
from officesentry.desks import DESKS
from officesentry.web import create_app
from officesentry.web.confirm import MAX_FAILURES
from tests.conftest import PASSWORD, login, make_user
from tests.test_login_security import enrol, next_code
from tests.test_retention import finding, iso

NOTHING_SAVED = "it saves nothing, or only asks Microsoft how a setup already confirmed is going"
STAFF_WORK = "everyday work inside the portal: nothing leaves it and nobody gains access"
OWN_SCREEN = "changes only what this person sees"
STOPS_ACCESS = "it takes access away, which should never wait for a code"
SENT_TO_KNOWN = "it only sends to people who already get these emails; adding one is confirmed"
OWN_CHECK = "it has its own password or code check, or comes before signing in"

# Every POST route that doesn't ask first, and why. A new route goes here or gets @confirm_first.
NOT_CONFIRMED = {
    "share.revoke": STOPS_ACCESS,
    "reach.check": NOTHING_SAVED,  # looks at the portal's own address and the services it needs, and keeps the answer
    # AI assistants: signed in by an API token, never a browser, and every tool only reads.
    "mcp.endpoint": NOTHING_SAVED,
    "across.add_backup_product": STAFF_WORK,
    "across.remove_backup_product": STAFF_WORK,
    "across.save_rows_view": OWN_SCREEN,
    "admin.app_updated_by_hand": STAFF_WORK,
    "admin.cancel_rollover": STAFF_WORK,
    "admin.cancel_setup": NOTHING_SAVED,
    "admin.check_setup": NOTHING_SAVED,
    "admin.old_certificate_removed": STAFF_WORK,
    "admin.test_rollover": NOTHING_SAVED,
    "alerts.send_test": SENT_TO_KNOWN,
    "api_pages.admin_revoke": STOPS_ACCESS,
    "api_pages.revoke": STOPS_ACCESS,
    "assistant_pages.admin_revoke": STOPS_ACCESS,
    "assistant_pages.revoke_mine": STOPS_ACCESS,
    "audit_addon.cancel_setup": NOTHING_SAVED,
    "audit_addon.check": NOTHING_SAVED,
    "audit_addon.check_setup": NOTHING_SAVED,
    "audit_addon.mark_sent": STAFF_WORK,
    "audit_addon.switch_off": STAFF_WORK,
    "audit_addon.switch_on": STAFF_WORK,
    "azure.check": NOTHING_SAVED,
    "azure.switch_off": STAFF_WORK,
    "azure.switch_on": STAFF_WORK,
    "extra_data.mark_sent": STAFF_WORK,
    "extra_data.save_many": STAFF_WORK,
    "extra_data.start": STAFF_WORK,
    "extra_data.stop": STOPS_ACCESS,
    "auth.choose_appearance": OWN_SCREEN,
    "auth.choose_design": OWN_SCREEN,
    "auth.end_other_sessions": STOPS_ACCESS,
    "auth.end_session": STOPS_ACCESS,
    "auth.login": OWN_CHECK,
    "auth.login_code": OWN_CHECK,
    "auth.logout": STOPS_ACCESS,
    "auth.new_password": OWN_CHECK,
    "auth.setup": OWN_CHECK,
    "new_server.look": OWN_CHECK,
    "new_server.start": OWN_CHECK,
    "new_server.now": OWN_CHECK,
    "auth.two_step_setup": OWN_CHECK,
    "autotask.check": NOTHING_SAVED,
    "autotask.retry": SENT_TO_KNOWN,
    "autotask.test": SENT_TO_KNOWN,
    "connectwise.check": NOTHING_SAVED,
    "connectwise.retry": SENT_TO_KNOWN,
    "connectwise.test": SENT_TO_KNOWN,
    "halopsa.check": NOTHING_SAVED,
    "halopsa.retry": SENT_TO_KNOWN,
    "halopsa.test": SENT_TO_KNOWN,
    "documentation.check": NOTHING_SAVED,
    "documentation.leftover": STAFF_WORK,
    "documentation.switch_off": STAFF_WORK,
    # The copies stay where an Administrator already sends them; changing where, or how often, is confirmed.
    "backups.check_cloud": STAFF_WORK,
    # The newest backup, to storage an Administrator confirmed.
    "backups.send_newest": STAFF_WORK,
    "backups.test_cloud": STAFF_WORK,
    "backups.now": STAFF_WORK,
    # They only keep data from leaving, in the first day after somebody changed where it goes.
    "backups.cloud_stop": STOPS_ACCESS,
    "backups.stop_from_alert": STOPS_ACCESS,
    "branding.settings": STAFF_WORK,
    "client_portal.answer": STAFF_WORK,
    "client_portal.leave": OWN_SCREEN,
    "client_portal.preview": OWN_SCREEN,
    "client_portal.reply": STAFF_WORK,
    # What a client's own people see of their own client: never another client's, and never someone new.
    "client_portal.save_client": STAFF_WORK,
    "client_portal.save_settings": STAFF_WORK,
    "client_portal.withdraw": STAFF_WORK,
    "client_tools.needed": STAFF_WORK,
    # Making the app asks first (``defender_app.setup``). Marking a link sent is a note, and the check only signs in.
    "defender_app.cancel_setup": NOTHING_SAVED,
    "defender_app.check": NOTHING_SAVED,
    "defender_app.check_setup": NOTHING_SAVED,
    "defender_app.mark_sent": STAFF_WORK,
    "designs.create": STAFF_WORK,
    "designs.delete": STAFF_WORK,
    "designs.delete_for_good": STAFF_WORK,
    "designs.duplicate": STAFF_WORK,
    "designs.name_version": STAFF_WORK,
    "designs.put_back": STAFF_WORK,
    "designs.rename": STAFF_WORK,
    "designs.restore_version": STAFF_WORK,
    "designs.save": STAFF_WORK,
    "email.delete_alert": STAFF_WORK,
    "email.delete_contact": STOPS_ACCESS,
    "email.delete_schedule": STAFF_WORK,
    "email.leave_out": STAFF_WORK,
    "email.mark_first_report": STAFF_WORK,
    "email.remove_left_out": STOPS_ACCESS,
    "email.retry": SENT_TO_KNOWN,
    "email.send_now": SENT_TO_KNOWN,
    "email.toggle_schedule": SENT_TO_KNOWN,
    "expected_changes.say": STAFF_WORK,
    "favourites.clear_recent": OWN_SCREEN,
    "change_plan.mark": STAFF_WORK,
    "change_plan.word": STAFF_WORK,
    "favourites.toggle": OWN_SCREEN,
    "finding.hand": STAFF_WORK,
    "finding.note": STAFF_WORK,
    # Grades count more for every client. It's one way, so the page asks once more, but shows nobody anything new.
    "grade.start": STAFF_WORK,
    "finding.outside": STAFF_WORK,
    "groups.create": STAFF_WORK,
    "home.choose": OWN_SCREEN,
    "home.hand_line": STAFF_WORK,
    "home.seen_all": OWN_SCREEN,
    "home.seen_line": OWN_SCREEN,
    "home.snooze_line": STAFF_WORK,
    # Asks for the password itself: it's where a download goes for that.
    "downloads.ask": OWN_CHECK,
    # Ticks on a list. The changes themselves are made, and confirmed, on their own pages.
    "key_checklist.finish": STAFF_WORK,
    "key_checklist.mark": STAFF_WORK,
    "key_checklist.start": STAFF_WORK,
    "leaving.save": STAFF_WORK,
    # Work goes only to a colleague who can already open it on that client, and stays in the portal.
    "my_work.hand": STAFF_WORK,
    "my_work.hand_many": STAFF_WORK,
    "my_work.in_hand": STAFF_WORK,
    "my_work.set_date": STAFF_WORK,
    # What the finding's own page does, for more of them. The page before saving says how many, and it can be undone.
    "old_findings.decide": STAFF_WORK,
    "old_findings.undo": STAFF_WORK,
    "real_clients.answer": STAFF_WORK,
    # A page to look at, then an email to people already on the client's or the team's list.
    "one_off.compose": STAFF_WORK,
    "one_off.send": SENT_TO_KNOWN,
    "onboarding.approve_check": NOTHING_SAVED,
    "onboarding.bulk": STAFF_WORK,
    "onboarding.check": NOTHING_SAVED,
    "onboarding.contact": STAFF_WORK,
    "onboarding.import_tenants": STAFF_WORK,
    "onboarding.mark_sent": STAFF_WORK,
    "onboarding.partner_add": STAFF_WORK,
    "onboarding.partner_cancel": NOTHING_SAVED,
    "onboarding.partner_check": NOTHING_SAVED,
    "onboarding.partner_start": NOTHING_SAVED,
    "projects.set_status": STAFF_WORK,
    # What counts and what was agreed. A month already recorded keeps every version of itself.
    "bills.columns": STAFF_WORK,
    "bills.delete": STAFF_WORK,
    "bills.elsewhere": STAFF_WORK,
    "bills.keep": STAFF_WORK,
    "bills.names": STAFF_WORK,
    "bills.upload": STAFF_WORK,
    "renewals.clear": STAFF_WORK,
    "renewals.save": STAFF_WORK,
    "year_plan.add": STAFF_WORK,
    "year_plan.choose": STAFF_WORK,
    "year_plan.clear": STAFF_WORK,
    "year_plan.save": STAFF_WORK,
    "seats.agreed": STAFF_WORK,
    "seats.client_rules": STAFF_WORK,
    "seats.item": STAFF_WORK,
    "seats.record": STAFF_WORK,
    "seats.record_ticked": STAFF_WORK,
    "seats.settings": STAFF_WORK,
    "stationery.client": STAFF_WORK,
    "stationery.settings": STAFF_WORK,
    "prospects.again": STAFF_WORK,
    "prospects.delete": STAFF_WORK,
    "prospects.start": STAFF_WORK,
    "reporting.add_action": STAFF_WORK,
    "reports.laptop_price": STAFF_WORK,
    "reporting.add_note": STAFF_WORK,
    "reporting.approve": SENT_TO_KNOWN,
    "reporting.approve_many": SENT_TO_KNOWN,
    "reporting.arrived": STAFF_WORK,
    "reporting.assign": STAFF_WORK,
    "reporting.decide": STAFF_WORK,
    "reporting.delete_note": STAFF_WORK,
    "reporting.delete_plan": STAFF_WORK,
    "reporting.edit_plan": SENT_TO_KNOWN,
    "reporting.emergency_account": STAFF_WORK,
    "reporting.leave_out": STAFF_WORK,
    "reporting.new_plan": SENT_TO_KNOWN,
    "reporting.plan_first_steps": STAFF_WORK,
    "reporting.save_commentary": STAFF_WORK,
    "reporting.send_again": SENT_TO_KNOWN,
    "reporting.set_state": STAFF_WORK,
    "reporting.update_action": STAFF_WORK,
    "reports.allow_ai_tool": STAFF_WORK,
    "reports.accept_finding": STAFF_WORK,
    "reports.evidence_answer": STAFF_WORK,
    "reports.import_prices": STAFF_WORK,
    "reports.prices": STAFF_WORK,
    "reports.unaccept_finding": STAFF_WORK,
    # Asks the worker what a restore would do: the restore itself is confirmed.
    "restore.look": NOTHING_SAVED,
    "roles.delete": STOPS_ACCESS,
    # Words on clients' forms, with who wrote them. Nobody gets in, or sees more, through one.
    "standard_answers.confirm": STAFF_WORK,
    "standard_answers.delete": STAFF_WORK,
    "standard_answers.edit": STAFF_WORK,
    "standard_answers.use": STAFF_WORK,
    # How Office Sentry is used: which pages the menu offers. Nobody gains access, and it changes back.
    "setup_guide.use": STAFF_WORK,
    "setup_guide.open_it": OWN_SCREEN,
    "setup_guide.later": OWN_SCREEN,
    "specific.pin": OWN_SCREEN,
    "specific.schedule": OWN_SCREEN,  # keeps a view of their own, and opens the schedule form, which asks
    "sso.cancel_certificate": NOTHING_SAVED,
    "sso.cancel_setup": NOTHING_SAVED,
    "sso.cancel_update": NOTHING_SAVED,
    "sso.check_setup": NOTHING_SAVED,
    "sso.check_update": NOTHING_SAVED,
    "sso.confirm": OWN_CHECK,
    # Diagnostics with every secret and client name taken out (support.py).
    "support.package": STAFF_WORK,
    # The monitoring token only reads whether Office Sentry is healthy.
    "system.create_token": STAFF_WORK,
    # What the team holds its clients to. A client's review only ever says how that client stands.
    # A check of our own is only ever a look at what was collected. Sharing one shows clients their own rows of a report
    # their portal already has.
    "own_checks.accept": STAFF_WORK,
    "own_checks.delete": STAFF_WORK,
    "own_checks.edit": STAFF_WORK,
    "own_checks.new": STAFF_WORK,
    "own_checks.unaccept": STAFF_WORK,
    "standards.delete": STAFF_WORK,
    "standards.edit": STAFF_WORK,
    "standards.in_review": STAFF_WORK,
    "standards.new": STAFF_WORK,
    "system.remove_token": STOPS_ACCESS,
    "tenant_admin.archive": STAFF_WORK,
    "tenant_admin.check_connection": NOTHING_SAVED,
    "tenant_admin.cut_off": STOPS_ACCESS,
    "tenant_admin.edit": STAFF_WORK,
    "tenant_admin.pause": STAFF_WORK,
    "tenant_admin.restore": STAFF_WORK,
    "tenant_admin.resume": STAFF_WORK,
    "tenants.collect": STAFF_WORK,
    "reports.refresh_report": STAFF_WORK,  # what Collect now does, for one report
    "tenants.new_tenant": STAFF_WORK,
    "tenants.set_connection": STAFF_WORK,
    "tenants.test_connection": NOTHING_SAVED,
    # App IDs and client contacts to keep on paper: no key or password (recovery.py).
    "trouble.sheet": STAFF_WORK,
    "updates.check_now": NOTHING_SAVED,
    "updates.follow": STAFF_WORK,
    "updates.settings": STAFF_WORK,
    "views.delete": OWN_SCREEN,
    "views.remove_default": STAFF_WORK,
    "views.rename": OWN_SCREEN,
    "views.save": OWN_SCREEN,
    "views.set_default": STAFF_WORK,
}


def _app(cfg, **two_step):
    """The portal as it's installed: the other tests' ``disable_confirm`` is off."""
    return create_app(
        load_config(
            data_dir=cfg.data_dir,
            testing=True,
            secure_cookies=False,
            backup_cron="",
            extra={"disable_csrf": True},
            **two_step,
        )
    )


@pytest.fixture
def asking(cfg, db):
    return _app(cfg, require_mfa="off")


@pytest.fixture
def boss(asking, db):
    make_user(db, "boss")
    browser = asking.test_client()
    login(browser, "boss")
    return browser


def _asked(resp) -> bool:
    return resp.status_code == 200 and "<h1>Confirm it's you</h1>" in html.unescape(resp.get_data(as_text=True))


def _hidden(resp) -> list[tuple[str, str]]:
    found = re.findall(r'<input type="hidden" name="([^"]*)" value="([^"]*)">', resp.get_data(as_text=True))
    return [(k, html.unescape(v)) for k, v in found if k != "csrf_token"]


def _users(db) -> list[str]:
    return [r["username"] for r in db.execute("SELECT username FROM users ORDER BY id")]


def test_every_post_route_asks_first_or_says_why_not(app):
    asks, silent = set(), set()
    for rule in app.url_map.iter_rules():
        if "POST" in rule.methods and rule.endpoint != "static":
            view = app.view_functions[rule.endpoint]
            (asks if getattr(view, "confirms", None) else silent).add(rule.endpoint)
    assert silent == set(NOT_CONFIRMED)
    assert len(asks) > 40


def test_a_form_with_a_secret_in_it_names_it(app):
    """While somebody with no password confirms with Microsoft in another tab, the page they left holds what they typed.
    So a field that hides what's typed in it has to be in the view's ``secrets`` or ``again``."""
    no_action = {"user_edit.html": ["admin.edit_user"], "email_settings.html": ["email.settings"]}
    # Nobody without a password is shown this one.
    skipped = {"auth.change_password"}
    folder, looked_at, missing = Path(app.root_path, app.template_folder), set(), set()
    for template in folder.glob("*.html"):
        for form in re.findall(r"<form.*?</form>", template.read_text(encoding="utf-8"), re.S):
            fields = set(re.findall(r'type="password" name="(\w+|{{ c.field }})"', form)) - {"confirm_password"}
            named = re.findall(r"action=\"{{ url_for\((?:'([\w.]+)'|desk.key ~ '([\w.]+)')", form)[:1]
            views = no_action.get(template.name, []) if not named else [named[0][0]]
            if named and named[0][1]:
                views = [desk.key + named[0][1] for desk in DESKS]
            for name in set(views) - skipped if fields else ():
                view = app.view_functions[name]
                if not getattr(view, "confirms", None):
                    continue
                looked_at.add(name)
                desk = next((d for d in DESKS if name.startswith(d.key + ".")), None)
                secret = {c.field for c in desk.credentials if c.secret} if desk else fields
                missing |= {(name, field) for field in secret - view.typed_again}
    assert not missing
    assert looked_at >= {"admin.create_user", "admin.edit_user", "alerts.save", "backups.save_cloud"}
    assert looked_at >= {"documentation.save", "email.settings", *(f"{d.key}.save" for d in DESKS)}


def test_only_a_post_is_ever_taken_as_a_form(app):
    """A view that shows a page and takes its form asks whether this is a POST, as confirm_first does. Flask answers
    HEAD with the same view, so "not a GET" isn't the same question."""
    both, wrong = 0, set()
    for rule in app.url_map.iter_rules():
        if {"GET", "POST"} <= rule.methods:
            both += 1
            source = inspect.getsource(inspect.unwrap(app.view_functions[rule.endpoint]))
            if not re.search(r'request\.method [!=]= "POST"', source) or 'request.method == "GET"' in source:
                wrong.add(rule.endpoint)
    assert not wrong and both > 15


NEW = {"username": "intruder", "role": "admin", "password": "Kettle-Drum-Orchard-42"}


def test_a_signed_in_browser_alone_cant_make_an_administrator(boss, db):
    resp = boss.post("/admin/users", data=NEW)
    assert _asked(resp) and "To make an account." in resp.get_data(as_text=True)
    assert _users(db) == ["boss"]
    assert dict(_hidden(resp)) == NEW  # sent again with the answer, so nothing typed is lost
    resp = boss.post("/admin/users", data={**NEW, "confirm_password": "a guess"})
    assert _asked(resp) and "That password isn&#39;t right." in resp.get_data(as_text=True)
    assert _users(db) == ["boss"]
    assert boss.post("/admin/users", data={**dict(_hidden(resp)), "confirm_password": PASSWORD}).status_code == 302
    assert _users(db) == ["boss", "intruder"]


def test_one_answer_counts_for_ten_minutes_on_that_browser_only(asking, boss, db):
    boss.post("/admin/users", data={**NEW, "confirm_password": PASSWORD})
    assert boss.post("/admin/users", data={**NEW, "username": "second"}).status_code == 302
    other = asking.test_client()
    login(other, "boss")
    assert _asked(other.post("/admin/users", data={**NEW, "username": "third"}))
    db.execute("UPDATE sessions SET confirmed_at = '2020-01-01T00:00:00Z'")
    assert _asked(boss.post("/admin/users", data={**NEW, "username": "third"}))
    assert _users(db) == ["boss", "intruder", "second"]


def test_a_password_without_the_code_isnt_enough(cfg, db, vault):
    make_user(db, "boss")
    boss = _app(cfg).test_client()
    secret, _ = enrol(boss, db, vault, "boss")
    page = boss.post("/admin/users", data=NEW).get_data(as_text=True)
    assert 'name="confirm_code"' in page
    for answer in ({}, {"confirm_code": ""}, {"confirm_code": "000000"}):
        assert _asked(boss.post("/admin/users", data={**NEW, "confirm_password": PASSWORD, **answer}))
    assert _users(db) == ["boss"]
    code = next_code(secret)
    # The code alone isn't enough either, and a wrong password doesn't use it up.
    assert _asked(boss.post("/admin/users", data={**NEW, "confirm_password": "wrong", "confirm_code": code}))
    assert (
        boss.post("/admin/users", data={**NEW, "confirm_password": PASSWORD, "confirm_code": code}).status_code == 302
    )
    assert _users(db) == ["boss", "intruder"]


def test_guessing_signs_the_browser_out_and_never_locks_the_account(asking, boss, db):
    for _ in range(MAX_FAILURES):
        resp = boss.post("/admin/users", data={**NEW, "confirm_password": "a guess"})
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    resp = boss.post("/admin/users", data={**NEW, "confirm_password": PASSWORD})
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    assert _users(db) == ["boss"]
    owner = asking.test_client()
    login(owner, "boss")
    assert owner.get("/account").status_code == 200


def test_someone_not_allowed_is_refused_before_being_asked(asking, db):
    make_user(db, "sam", role="analyst", all_tenants=True)
    sam = asking.test_client()
    login(sam, "sam")
    assert sam.post("/admin/users", data=NEW).status_code == 403


def test_a_schedule_asks_only_when_someone_new_would_get_it(boss, two_tenants):
    url = f"/tenants/{two_tenants[0]}/schedules/new"
    assert not _asked(boss.post(url, data={"contacts": "1"}))
    assert _asked(boss.post(url, data={"new_email": "someone@example.com"}))
    assert not _asked(boss.post("/admin/email", data={"action": "test", "test_to": "x"}))
    assert _asked(boss.post("/admin/email", data={"mail_transport": "smtp"}))


def test_what_they_sent_comes_back_as_text(boss):
    """A form posted from elsewhere can't put markup on the page, and every value of a repeated field is kept."""
    resp = boss.post("/admin/users", data={"username": '"><script>alert(1)</script>', "tenants": ["1", "2"]})
    assert "<script>alert" not in resp.get_data(as_text=True)
    assert [v for k, v in _hidden(resp) if k == "tenants"] == ["1", "2"]
    assert resp.headers["Cache-Control"] == "no-store"
    outside = boss.post("/admin/users", data=NEW, headers={"Referer": "https://evil.example/x"})
    assert "evil.example" not in outside.get_data(as_text=True)


def test_the_answer_isnt_carried_to_a_page_that_asks_something_else(boss, db, two_tenants):
    """Shorter retention asks who it is, then shows what goes. The second page sends the form again too, so it
    leaves out the password."""
    url = f"/tenants/{two_tenants[0]}/overrides"
    finding(db, two_tenants[0], "first", iso(1000))  # its first scan, whose findings are always kept
    finding(db, two_tenants[0], "k", iso(900), resolved_at=iso(300))
    asked = boss.post(url, data={"key": "retention.findings_days", "action": "save", "findings_days": "30"})
    assert _asked(asked)
    resp = boss.post(url, data={**dict(_hidden(asked)), "confirm_password": PASSWORD, "confirm_code": "123456"})
    page = resp.get_data(as_text=True)
    assert "Nothing has been saved yet" in page
    assert PASSWORD not in page and "confirm_password" not in page and "confirm_code" not in page
    again = boss.post(url, data=dict(_hidden(resp)))
    assert again.status_code == 302
    row = db.execute("SELECT detail FROM audit_log WHERE action = 'retention_shortened'").fetchone()
    assert row["detail"].startswith("Alpha Ltd, ")


def test_a_clients_own_alerts_and_retention_ask_and_its_contact_doesnt(boss, two_tenants):
    url = f"/tenants/{two_tenants[0]}/overrides"
    for key in ("alerts.min_severity", "alerts.activity", "retention.keep_daily"):
        assert _asked(boss.post(url, data={"key": key, "action": "clear"})), key
    assert not _asked(boss.post(url, data={"key": "price_margin", "action": "clear"}))


def test_changing_when_backups_are_made_asks(boss):
    assert _asked(boss.post("/admin/backups/schedule", data={"times": "1", "first": "02:00", "keep": "7"}))


def test_the_first_admins_first_step_doesnt_ask_for_what_they_just_typed(cfg, db, vault):
    """Creating the first admin takes a password and a code. The code works once, so asking again straight away would
    mean waiting for the app's next one. It counts for a few minutes, on that browser, for that account only."""
    portal = _app(cfg)
    browser = portal.test_client()
    browser.get("/setup", query_string={"token": setup_token(cfg.data_dir)})
    data = {"username": "owner", "password": PASSWORD, "confirm": PASSWORD}
    assert browser.post("/setup", data=data).headers["Location"].endswith("/two-step/setup")
    browser.get("/two-step/setup")
    secret = vault.decrypt(db.execute("SELECT totp_pending_enc FROM users").fetchone()[0])
    assert not _asked(browser.post("/two-step/setup", data={"code": totp.code(secret)}))
    new = {"username": "sam", "password": PASSWORD, "role": "analyst"}
    assert not _asked(browser.post("/admin/users", data=new, follow_redirects=True))
    assert _users(db) == ["owner", "sam"]

    db.execute("UPDATE sessions SET confirmed_at = '2026-01-01T00:00:00Z'")
    assert _asked(browser.post("/admin/users", data={**new, "username": "alex"}))

    again = portal.test_client()
    login(again, "owner")
    db.execute("UPDATE users SET totp_last_step = 0")
    assert again.post("/login/code", data={"code": totp.code(secret)}).status_code == 302
    assert _asked(again.post("/admin/users", data={**new, "username": "alex"}))

    make_user(db, "second")
    second = portal.test_client()
    enrol(second, db, vault, "second")
    assert _asked(second.post("/admin/users", data={**new, "username": "alex"}))
