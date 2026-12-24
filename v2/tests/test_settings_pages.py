"""What the settings pages say about themselves: who a change reaches, how things stand now, and the way back to the
client someone came from."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime, timedelta

from flask import g

from officesentry import client_portal as portal
from officesentry import tenant_groups
from officesentry.db import utcnow
from officesentry.reports.file_activity import KEY
from officesentry.reports.registry import DECLARED
from officesentry.web import portal_people
from tests.auditdata import addon_on
from tests.conftest import login, make_user


def _page(client, url: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(client.get(url).get_data(as_text=True)))


def _admin(client, db) -> None:
    make_user(db, "admin")
    login(client, "admin")


def _run(db, tenant_id: int, collector: str, status: str, days_ago: int) -> str:
    at = (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, ?, ?, 'schedule', ?, ?)",
        (tenant_id, collector, status, at, at),
    )
    return at


def test_a_group_says_what_it_decides(client, db, two_tenants):
    alpha, _ = two_tenants
    gold = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "test")
    tenant_groups.set_members(db, gold, [alpha])
    assert tenant_groups.decides(db, gold) == []
    _admin(client, db)
    assert "Only how lists are filtered" in _page(client, "/admin/groups")

    ann, bob = (make_user(db, name, role="analyst") for name in ("ann", "bob"))
    tenant_groups.set_user_groups(db, ann, [gold])
    assert tenant_groups.decides(db, gold) == ["1 person on your team sees its clients"]
    tenant_groups.set_user_groups(db, bob, [gold])
    portal.save(db, portal.NOTHING, "admin", group_id=gold)
    db.execute(
        "INSERT INTO email_schedules (kind, reports, frequency, hour, group_id, created_at)"
        " VALUES ('digest', '[]', 'weekly', 8, ?, ?)",
        (gold, utcnow()),
    )
    assert tenant_groups.decides(db, gold) == [
        "2 people on your team see its clients",
        "What its clients' people see in the portal",
        "1 digest covers it",
    ]


def test_the_last_good_read_is_not_the_last_try(client, db, two_tenants):
    alpha, bravo = two_tenants
    _run(db, alpha, "users", "succeeded", 9)
    _run(db, alpha, "users", "failed", 1)
    _run(db, bravo, "users", "succeeded", 2)
    db.commit()
    _admin(client, db)
    page = _page(client, f"/tenants/{alpha}/collection")
    row = page[
        page.index('Refresh<span class="sr-only"> Users') - 1500 : page.index('Refresh<span class="sr-only"> Users')
    ]
    assert "Failed" in row and "9 days ago" in row.split("Last good read")[-1]
    assert "Alpha Ltd only." in page
    # The app connection page takes the newest good read of any client on it.
    assert re.search(r"Last good read</dt>\s*<dd>.{0,200}2 days ago", _page(client, "/admin/connections"))


def test_a_clients_failure_is_told_apart_from_the_servers_checks(client, db, two_tenants):
    alpha, _ = two_tenants
    _run(db, alpha, "users", "failed", 1)
    db.commit()
    _admin(client, db)
    assert "1 client" in _page(client, "/admin/status")


def test_support_lists_only_the_pages_someone_can_open(app, client, db):
    _admin(client, db)
    page = _page(client, "/admin/support")
    for problem in ("A client isn't collecting", "Someone can't sign in", "Somebody may have got in"):
        assert problem in page
    make_user(db, "sys", role="analyst", all_tenants=True)
    uid = db.execute("SELECT id FROM users WHERE username = 'sys'").fetchone()[0]
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at)"
        " VALUES (?, NULL, 'system.manage', 1, ?)",
        (uid, utcnow()),
    )
    theirs = app.test_client()
    login(theirs, "sys")
    page = _page(theirs, "/admin/support")
    assert "Office Sentry is slow or stopped" in page and "I found a security hole" in page
    assert "Someone can't sign in" not in page and "Somebody may have got in" not in page


def test_the_add_ons_setup_leads_back_to_the_client_it_was_opened_from(client, db, vault, two_tenants):
    alpha, bravo = two_tenants
    addon_on(db, vault, [alpha])
    _admin(client, db)
    page = _page(client, f"/tenants/{bravo}/audit-addon")
    assert f'href="/admin/audit-addon?client={bravo}"' in page and "Missing from Bravo" in page
    setup = _page(client, f"/admin/audit-addon?client={bravo}")
    assert re.search(rf'href="/tenants/{bravo}/audit-addon">Back to Bravo', setup)
    kept = client.post(f"/admin/audit-addon/switch?client={bravo}", data={"on": "1"})
    assert kept.headers["Location"].endswith(f"/admin/audit-addon?client={bravo}")
    for other in ("/admin/audit-addon", "/admin/audit-addon?client=99999", "/admin/audit-addon?client=x"):
        assert "Back to " not in _page(client, other)


def test_a_report_whose_add_on_is_off_is_not_blamed_on_a_role(app, client, db, vault, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    portal.save(db, portal.Choice(frozenset(), frozenset({KEY, "mfa"}), frozenset()), "admin", tenant_id=alpha)
    admin = make_user(db, "admin")
    with app.test_request_context("/"):
        g.db, g.user = db, db.execute("SELECT * FROM users WHERE id = ?", (admin,)).fetchone()
        (seen,) = portal_people.seen(alpha)
        assert seen.off == [("report", KEY)] and not seen.kept_back and ("report", "mfa") in seen.shown
        assert portal_people.nobody_opens(alpha, [("report", KEY)]) == []
    login(client, "admin")
    assert "the audit log add-on is off for this client" in _page(client, f"/tenants/{alpha}/client-portal")


def test_the_portal_settings_say_what_a_missing_report_comes_from(client, db, two_tenants):
    """Azure isn't an add-on, so its reports say Azure is off, and the audit log's say the add-on is."""
    alpha, _ = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    portal.save(
        db, portal.Choice(frozenset(), frozenset({KEY, "azure-overview"}), frozenset()), "admin", tenant_id=alpha
    )
    _admin(client, db)
    page = _page(client, f"/tenants/{alpha}/client-portal")
    assert f"but the audit log add-on is off for this client:</strong> {DECLARED[KEY].title}<" in page
    assert "but Azure is off for this client:</strong> Azure on a page<" in page
    assert page.count("Not there for this client until Azure is on.") == 3
    assert page.count("Not there for this client until the audit log add-on is on.") == 1
    assert [k for k, d in DECLARED.items() if d.shown is not None and not d.comes_from] == []


def test_showing_less_never_says_show(client, db, two_tenants):
    """Deleting a group whose clients then see less asks, and says what it does."""
    alpha, _ = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    _admin(client, db)
    portal.save(db, portal.NOTHING, "admin")
    gold = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "test")
    tenant_groups.set_members(db, gold, [alpha])
    portal.save(db, portal.Choice(frozenset({"findings"}), frozenset(), frozenset()), "admin", group_id=gold)
    db.commit()
    asked = html.unescape(client.post(f"/admin/groups/{gold}/delete").get_data(as_text=True))
    assert re.search(r"<button[^>]*>\s*Delete group\s*</button>", asked) and "show it" not in asked
    assert db.execute("SELECT 1 FROM tenant_groups WHERE id = ?", (gold,)).fetchone()  # nothing done yet
