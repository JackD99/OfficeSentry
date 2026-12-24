"""Setting up an email that goes only when a saved view has something new, its preview and Send now, who may see what, a
restore, and that every table offered for it names its rows (``new_lists``, ``web/email.py``)."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import carry_over, delivery, new_lists, new_rows, store
from officesentry.db import connect, transaction
from officesentry.reports import data_reports
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import SENT, _smtp_ready, fake_smtp, sends  # noqa: F401
from tests.test_only_new import GUESTS, TEAM, email_of, guest, night, row
from tests.test_restoring import install  # noqa: F401 (a fixture)
from tests.test_scheduled_views import FORM, _view

GUEST_LIST = "f=guest-accounts/set-up-as:Guest"


@pytest.fixture
def alpha(db, two_tenants):
    _smtp_ready(db)
    return two_tenants[0]


@pytest.fixture
def boss(client, db):
    me = make_user(db, "boss")
    login(client, "boss")
    client.me = me
    return client


def _html(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


def _save(client, url, view_ids, contacts, **more):
    data = FORM | {
        "views": [f"s{v}" for v in view_ids],
        "contacts": [str(c) for c in contacts],
        "when": "new",
        "frequency": "weekly",
        **{f"view_format_s{v}": "xlsx" for v in view_ids},
    }
    return client.post(url, data=data | more)


# -- The form ----------------------------------------------------------------------------------------------------------


def test_setting_one_up_and_editing_it_keeps_its_starting_point(app, vault, boss, db, alpha):
    at = night(db, alpha, 0, [guest(1)])
    contact = delivery.add_contact(db, None, "", TEAM)
    view_id = _view(db, boss.me, GUESTS, "All guests", GUEST_LIST)
    new = f"/tenants/{alpha}/schedules/new"
    page = _html(boss.get(new))
    assert 'name="when" value="new"' in page and 'value="weekdays"' in page
    assert _save(boss, new, [view_id], [contact], frequency="weekdays").status_code == 302
    s = db.execute("SELECT * FROM email_schedules").fetchone()
    assert (s["only_new"], s["every_weekday"], s["frequency"]) == (1, 1, "weekly")
    listing = _html(boss.get(f"/tenants/{alpha}/schedules"))
    assert (
        "Every weekday" in listing and "only when there&#39;s something new" in listing and "Not checked yet" in listing
    )
    assert "only what is new" in db.execute("SELECT detail FROM audit_log ORDER BY id DESC").fetchone()[0]

    assert delivery.send_schedule(app, db, vault, s, trigger="schedule", now=at) is None
    edit = f"/schedules/{s['id']}/edit"
    page = _html(boss.get(edit))
    assert 'value="new" checked' in page and 'value="weekdays" checked' in page
    _save(boss, edit, [view_id], [contact], frequency="monthly")
    assert (row(db, s["id"])["every_weekday"], row(db, s["id"])["frequency"]) == (0, "monthly")
    assert db.execute("SELECT COUNT(*) FROM view_checks").fetchone()[0] == 1
    _save(boss, edit, [view_id], [contact], when="every")
    assert row(db, s["id"])["only_new"] == 0
    assert db.execute("SELECT COUNT(*) FROM view_checks").fetchone()[0] == 0


@pytest.mark.parametrize(
    "views_, more, why",
    [
        ([(GUESTS, GUEST_LIST)], {"reports": ["review"]}, "is for saved views on their own"),
        ([(GUESTS, "top=guest-accounts:10")], {}, "shows only the first rows"),
        ([(GUESTS, "f=external-access-settings/value:Off")], {}, "a table of settings, totals"),
        ([(GUESTS, GUEST_LIST)], {"when": "every", "frequency": "weekdays"}, "Every weekday is for an email"),
        ([("findings", "")], {"both": True}, "not both"),
    ],
)
def test_what_cannot_be_sent_this_way_is_said_on_the_form(boss, db, alpha, views_, more, why):
    night(db, alpha, 0, [guest(1)])
    contacts = [delivery.add_contact(db, None, "", TEAM)]
    more = dict(more)
    if more.pop("both", False):
        contacts.append(delivery.add_contact(db, alpha, "", "owner@alpha.example"))
    ids = [_view(db, boss.me, key, f"View {i}", query) for i, (key, query) in enumerate(views_)]
    page = _html(_save(boss, f"/tenants/{alpha}/schedules/new", ids, contacts, **more))
    assert why in page and not db.execute("SELECT 1 FROM email_schedules").fetchone()


def test_a_list_too_long_to_compare_is_not_offered(boss, db, alpha, monkeypatch):
    night(db, alpha, 0, [guest(1), guest(2)])
    monkeypatch.setattr(new_rows, "MAX_ROWS", 1)
    contact = delivery.add_contact(db, None, "", TEAM)
    view_id = _view(db, boss.me, GUESTS, "All guests", GUEST_LIST)
    page = _html(_save(boss, f"/tenants/{alpha}/schedules/new", [view_id], [contact]))
    assert "has 2 rows for Alpha Ltd" in page and "filter it first" in page


def test_only_saved_views_have_the_choice(boss, db, alpha):
    _view(db, boss.me, GUESTS, "All guests", GUEST_LIST)
    assert 'name="when"' not in _html(boss.get("/emails/digests/new"))
    assert 'name="when"' in _html(boss.get("/emails/views/new"))


# -- Preview and Send now ----------------------------------------------------------------------------------------------


def _counts(db) -> list:
    tables = ("view_checks", "view_check_rows", "email_deliveries", "once")
    return [[tuple(r) for r in db.execute(f"SELECT * FROM {t}")] for t in tables]


def test_preview_shows_what_would_go_and_changes_nothing(app, vault, boss, db, alpha):
    sid = email_of(db, alpha, (GUESTS, "All guests", GUEST_LIST))
    at = night(db, alpha, 0, [guest(1)])
    page = _html(boss.get(f"/schedules/{sid}/preview"))
    assert "hear what" in page
    assert not sends() and not any(_counts(db))
    assert delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=at) is None
    night(db, alpha, 1, [guest(1), guest(2, "Priya Shah")])
    before = _counts(db)
    assert "1 new on All guests" in _html(boss.get(f"/schedules/{sid}/preview"))
    assert "Priya Shah" in _html(boss.get(f"/schedules/{sid}/preview/body"))
    night(db, alpha, 2, [guest(1)])
    page = _html(boss.get(f"/schedules/{sid}/preview"))
    assert "Nothing would go now" in page and "nothing new since the last check" in page
    assert _html(boss.get(f"/schedules/{sid}/preview/body")) == ""
    assert _counts(db) == before


def test_send_now_says_there_is_nothing_new(boss, db, alpha):
    sid = email_of(db, alpha)
    night(db, alpha, 0, [guest(1)])
    boss.post(f"/schedules/{sid}/send", data={"from": "preview"})
    assert len(sends()) == 1
    night(db, alpha, 1, [guest(1)])
    page = _html(boss.post(f"/schedules/{sid}/send", data={"from": "preview"}, follow_redirects=True))
    assert "nothing new since the last check" in page and len(sends()) == 1
    assert db.execute("SELECT action FROM audit_log ORDER BY id DESC").fetchone()[0] == "email_nothing_new"
    assert "Checked " in page and "nothing new" in page


def test_a_preview_with_names_in_it_is_for_who_may_open_the_report(app, db, alpha, client):
    from officesentry import roles

    sid = email_of(db, alpha)
    night(db, alpha, 0, [guest(1)])
    uid = make_user(db, "ana", role="analyst", tenants=[alpha])
    who = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    login(client, "ana")
    assert client.get(f"/schedules/{sid}/preview").status_code == 200
    roles.set_overrides(db, "boss", who, [roles.Override("reports.identity", alpha, False)])
    login(client, "ana")
    assert client.get(f"/schedules/{sid}/preview").status_code in (302, 403)
    assert client.get(f"/schedules/{sid}/preview/body").status_code == 403


# -- What a restore does with it --------------------------------------------------------------------------------------


def _checks(db):
    return [tuple(r) for r in db.execute("SELECT view_id, tenant_id, checked_at FROM view_checks ORDER BY id")]


def test_a_restore_keeps_todays_starting_points(app, vault, db, alpha, install):  # noqa: F811
    kept, dropped = email_of(db, alpha), email_of(db, alpha, (GUESTS, "Going", GUEST_LIST))
    changed = email_of(db, alpha, (GUESTS, "Changed", GUEST_LIST))
    for sid in (kept, dropped, changed):
        delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=night(db, alpha, sid, [guest(1)]))
    name = install.backup()
    at = night(db, alpha, 10, [guest(1), guest(2)])
    assert delivery.send_schedule(app, db, vault, row(db, kept), trigger="schedule", now=at) is None
    today = _checks(db)[0]
    db.execute("DELETE FROM email_schedules WHERE id = ?", (dropped,))
    db.execute("UPDATE email_schedule_views SET query = 'f=guest-accounts/invitation:Accepted' WHERE name = 'Changed'")
    key = db.execute("SELECT value FROM settings WHERE key = ?", (new_rows.KEY_SETTING,)).fetchone()[0]
    install.restore(name)
    with closing(connect(install.cfg.db_path)) as conn:
        assert _checks(conn) == [today]
        assert conn.execute("SELECT value FROM settings WHERE key = ?", (new_rows.KEY_SETTING,)).fetchone()[0] == key
        assert conn.execute("SELECT COUNT(DISTINCT check_id) FROM view_check_rows").fetchone()[0] == 1
        # The restored data is older than the last check, so nothing is compared until the next collection.
        look = new_lists.take(conn, vault, row(conn, kept), [], at + timedelta(hours=1), "UTC")
        assert "older than when it was last checked" in look.checks[0].problem


def test_a_restore_keeps_the_key_the_codes_were_made_with(app, vault, db, alpha, install):  # noqa: F811
    sid = email_of(db, alpha)
    name = install.backup()  # from before the first check, so it has no key
    at = night(db, alpha, 0, [guest(1)])
    delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=at)
    key = new_rows.row_key(db, vault)
    install.restore(name)
    with closing(connect(install.cfg.db_path)) as conn:
        assert new_rows.row_key(conn, vault) == key and len(_checks(conn)) == 1


def test_after_a_break_in_the_copys_starting_points_come_back(app, vault, db, alpha, install):  # noqa: F811
    sid = email_of(db, alpha)
    delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=night(db, alpha, 0, [guest(1)]))
    then = _checks(db)
    name = install.backup()
    at = night(db, alpha, 1, [guest(1), guest(2)])
    delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=at)
    install.restore(name, why=carry_over.BROKE_IN)
    with closing(connect(install.cfg.db_path)) as conn:
        assert _checks(conn) == then


def test_a_restore_does_not_send_to_a_client_account_deleted_since(app, vault, db, alpha, install):  # noqa: F811
    uid = make_user(db, "left@alpha.com", role="client", tenants=[alpha])
    delivery.add_contact(db, alpha, "", "left@alpha.com")
    name = install.backup()
    db.execute("DELETE FROM contacts")
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    db.execute(
        "INSERT INTO audit_log (ts, action, detail) VALUES ('2099-01-01T00:00:00Z', 'user_deleted', 'left@alpha.com')"
    )
    install.restore(name)
    with closing(connect(install.cfg.db_path)) as conn:
        assert conn.execute("SELECT account_gone_at FROM contacts").fetchone()[0]


# -- Clients, groups and views that go --------------------------------------------------------------------------------


def test_deleting_a_client_or_a_view_takes_its_starting_points(app, vault, db, alpha):
    from officesentry import lifecycle

    sid = email_of(db, alpha, (GUESTS, "A", ""), (GUESTS, "B", GUEST_LIST))
    delivery.send_schedule(app, db, vault, row(db, sid), trigger="schedule", now=night(db, alpha, 0, [guest(1)]))
    assert len(_checks(db)) == 2
    with transaction(db):
        delivery.set_schedule_views(db, sid, delivery.schedule_views(db, sid)[:1])
    assert len(_checks(db)) == 1
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "boss")
    assert not _checks(db) and not db.execute("SELECT 1 FROM view_check_rows").fetchone()


# -- Every table that's offered ---------------------------------------------------------------------------------------


def test_every_table_offered_names_its_rows(db, two_tenants):
    """The columns that name a row exist, and no two rows of a table share them unless they're about the same thing, on
    every report, with every kind of thing Microsoft answers with."""
    alpha, bravo = two_tenants
    for t in two_tenants:
        seed_tenant(db, t)
    tenant = store.get_tenant(db, alpha)
    offered, shared = 0, []
    for key in data_reports.REPORTS:
        report = data_reports.to_send(data_reports.build(db, tenant, key, opens=data_reports.everything))
        for section in report.sections:
            if not section.named_by:
                continue
            assert set(section.named_by) <= set(section.columns), (key, section.title, section.named_by)
            offered += 1
            where = [section.columns.index(c) for c in section.named_by]
            names = [tuple(str(r[i]) for i in where) for r in section.rows]
            assert not any(all(cell in ("", "\u2013") for cell in n) for n in names), (key, section.title)
            if len(set(names)) < len(names):
                shared.append((key, section.title))
    assert offered > 180
    assert shared == [], shared


def test_the_same_data_a_day_later_has_nothing_new_on_any_report(db, vault, alpha):
    """Every report sent this way, for one client and across clients, then again with only the day changed."""
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    keys = [k for k in data_reports.REPORTS if delivery.can_schedule_view(k)]
    chosen = [(k, k, "") for k in keys]
    for kind, tenant_id in (("report", alpha), ("digest", None)):
        sid = email_of(db, tenant_id, *chosen, kind=kind)
        contacts = delivery.who_gets(db, row(db, sid))[0]
        first = new_lists.take(db, vault, row(db, sid), contacts, now, "UTC")
        with transaction(db):
            new_rows.save(db, first.checks, now, said=True)
        db.execute('UPDATE view_checks SET sources = replace(sources, \'"at":"20\', \'"at":"19\')')
        later = new_lists.take(db, vault, row(db, sid), contacts, now + timedelta(days=1), "UTC")
        names = {one.view.id: one.view.report_key for one in later.lists}
        found = {names[c.view_id]: (c.problem, [(t.title, t.rows) for t in c.tables if t.rows]) for c in later.checks}
        assert {k: v for k, v in found.items() if v[1]} == {}
        started = {names[c.view_id]: c.problem for c in first.checks if c.problem}
        assert {k: v[0] for k, v in found.items() if v[0]} == started
