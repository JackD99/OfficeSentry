"""Restoring from the app must never let someone in, or show them more, who was stopped since (carry_over.py)."""

import json
import re
from contextlib import closing

import pytest

from officesentry import backup_copies, carry_over, gate, reset_access, restoring, roles, sso, store
from officesentry.api import assistants, tokens
from officesentry.db import connect, utcnow
from tests.conftest import login, make_user
from tests.test_restore_pages import _look, _text, portal  # noqa: F401 (a fixture)
from tests.test_restoring import LATER, install  # noqa: F401 (a fixture)

NEW = {"password": "a wholly new passphrase", "confirm": "a wholly new passphrase"}


def _broke_in(install, portal, name, **more):  # noqa: F811
    _look(install, portal, name)
    portal.post(f"/admin/backups/restore/{name}", data={"why": carry_over.BROKE_IN, "word": "restore", **more})


def _token(db, user_id, name):
    db.execute(
        "INSERT INTO api_tokens (user_id, name, token_hash, hint, scopes, created_at, expires_at)"
        " VALUES (?, ?, ?, 'x', '[]', ?, ?)",
        (user_id, name, name, utcnow(), LATER),
    )


# -- The way back in ---------------------------------------------------------------------------------------------


def test_the_way_in_opens_during_a_lockdown(portal, install, db):  # noqa: F811
    """Locking down first is what the page about a break-in tells people to do."""
    name = install.backup()
    gate.close(install.cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=True)
    _broke_in(install, portal, name)
    install.start()
    install.start()
    assert restoring.read(install.cfg.data_dir)["state"] == "done"
    answer = portal.get("/admin/backups/restoring")
    assert answer.status_code == 302 and answer.headers["Location"] == "/login/new-password"


def test_the_way_in_is_only_for_the_right_cookie_and_an_hour(portal, install, db):  # noqa: F811
    name = install.backup()
    _broke_in(install, portal, name)
    install.start()
    install.start()
    told = restoring.read(install.cfg.data_dir)
    for value in ("", "None", told["way_in"], "é", "x" * 5000):
        other = portal.application.test_client()
        other.set_cookie("restore_way_in", value, path="/admin/backups/restoring")
        assert other.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored", value
    # The marker it hands out is only for choosing a password: it opens nothing else.
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/login/new-password"
    for path in ("/admin/users", "/admin/backups", "/admin/backups/restored", "/"):
        assert "/login" in portal.get(path).headers["Location"]
    portal.get("/login")  # starts over
    restoring._write(install.cfg.data_dir, finished_at="2026-01-01T00:00:00Z")
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"


def test_the_way_in_ends_when_someone_resets_every_sign_in_again(portal, install, db):  # noqa: F811
    """Another Administrator, who signs in with Microsoft, sees a restore they didn't ask for and resets."""
    name = install.backup()
    _broke_in(install, portal, name)
    install.start()
    install.start()
    other = make_user(db, "colleague")
    reset_access.reset_every_sign_in(db, "colleague", way_in=other)
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"


@pytest.mark.parametrize("change", ["disabled = 1", "role = 'analyst'"])
def test_someone_stopped_after_asking_isnt_let_back_in_as_an_administrator(portal, install, db, change):  # noqa: F811
    """A colleague disables the intruder's account in the seconds before the worker takes the request up."""
    make_user(db, "colleague")
    name = install.backup()
    _broke_in(install, portal, name)
    db.execute(f"UPDATE users SET {change} WHERE username = 'boss'")
    install.start()
    install.start()
    boss = install.user("boss")
    assert boss["disabled"] == 1 or boss["role"] != "admin"


# -- Undoing one that was for a break-in -----------------------------------------------------------------------


def test_undoing_a_restore_after_a_break_in_doesnt_let_the_intruder_back(install, db):  # noqa: F811
    make_user(db, "colleague")
    name = install.backup()
    db.execute("UPDATE users SET password_hash = 'theirs' WHERE username = 'colleague'")
    intruder = make_user(db, "intruder")
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (tokens.SETTING,))
    _token(db, intruder, "theirs")
    safety = install.restore(name, carry_over.BROKE_IN)["safety"]
    assert install.user("intruder") is None
    outcome = install.restore(safety, carry_over.UNDO)
    assert outcome["state"] == "done"
    left = {
        "intruder signs in": bool(
            db.execute(
                "SELECT 1 FROM users WHERE username = 'intruder' AND disabled = 0 AND password_hash <> '!'"
            ).fetchone()
        ),
        "their password for a colleague": install.user("colleague")["password_hash"] == "theirs",
        "their token": install.names("SELECT name FROM api_tokens WHERE revoked_at IS NULL"),
    }
    assert not any(left.values()), left


def test_undoing_it_keeps_how_people_get_in_as_it_is_now(install, db):  # noqa: F811
    """A reset ends passwords, not a Microsoft account the intruder linked, the role they gave or their sign-in app."""
    person = make_user(db, "colleague", role="analyst")
    db.execute("INSERT INTO settings (key, value) VALUES ('sso_tenant', 'ours')")
    name = install.backup()
    db.execute("UPDATE users SET entra_oid = 'theirs', role = 'admin' WHERE id = ?", (person,))
    db.execute("UPDATE settings SET value = 'theirs' WHERE key = 'sso_tenant'")
    safety = install.restore(name, carry_over.BROKE_IN)["safety"]
    outcome = install.restore(safety, carry_over.UNDO)
    assert outcome["state"] == "done" and outcome["reset"] is True and outcome["said"]["regained"] == []
    now = install.user("colleague")
    assert (now["entra_oid"], now["role"], now["password_hash"]) == (None, "analyst", sso.NO_PASSWORD)
    assert install.value("SELECT value FROM settings WHERE key = 'sso_tenant'") == "ours"
    assert install.user("boss")["must_change_password"] == 1  # whoever asked has the way in


def test_a_safety_copy_from_before_a_break_in_was_noticed_is_no_better(install, db):  # noqa: F811
    """Something looked lost first, and only then did someone see why."""
    name = install.backup()
    make_user(db, "intruder")
    earlier = install.restore(name)["safety"]
    install.backup()  # so that the next safety copy has a name of its own
    make_user(db, "intruder two")
    install.restore(name, carry_over.BROKE_IN)
    assert [c["why"] for c in backup_copies.record(install.own)["safety"]] == [carry_over.BROKE_IN] * 2
    outcome = install.restore(earlier, carry_over.UNDO)
    assert outcome["said"]["disabled"] == ["intruder"] and install.user("intruder")["disabled"] == 1


def test_the_pages_say_what_undoing_it_does(portal, install, db):  # noqa: F811
    name, mine = install.backup(), install.user("boss")["password_hash"]
    make_user(db, "intruder")
    safety = install.restore(name, carry_over.BROKE_IN)["safety"]
    db.execute("UPDATE users SET password_hash = ?, must_change_password = 0", (mine,))
    login(portal, "boss")
    assert "Undoing this restore resets every sign-in again" in _look(install, portal, safety)
    portal.post(f"/admin/backups/restore/{safety}", data={"word": "restore"})
    install.start()
    install.start()
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/login/new-password"
    portal.post("/login/new-password", data=NEW)
    page = _text(portal.get("/admin/backups/restored"))
    assert "Every password and two-step sign-in was reset" in page
    assert "came back that the restore had removed" in page and "intruder" in page


# -- What was closed since, after something was lost -------------------------------------------------------------


def _limited(db, name, capabilities):
    return roles.create(db, "boss", name, "", "staff", "all", capabilities)


def test_someone_given_a_smaller_role_since_doesnt_get_the_old_one_back(install, db):  # noqa: F811
    """The role is newer than the copy, so the copy hasn't got it."""
    person = make_user(db, "demoted")  # an Administrator in the copy
    name = install.backup()
    role = roles.get(db, _limited(db, "Reads only", ["reports.view"]))
    roles.assign(db, person, role)
    assert not roles.access_for(db, install.user("demoted")).is_admin
    outcome = install.restore(name)
    now = roles.access_for(db, install.user("demoted"))
    assert not now.is_admin, outcome["said"]["regained"]


def test_a_role_cut_down_since_stays_cut_down(install, db):  # noqa: F811
    role = _limited(db, "Helper", ["reports.view", "clients.manage", "export"])
    person = make_user(db, "helper")
    roles.assign(db, person, roles.get(db, role))
    name = install.backup()
    roles.update(db, "boss", roles.get(db, role), "Helper", "", "all", ["reports.view"])
    was = roles.access_for(db, install.user("helper")).anywhere()
    outcome = install.restore(name)
    now = roles.access_for(db, install.user("helper")).anywhere()
    assert now <= was, (sorted(now - was), outcome["said"]["regained"])


def test_a_client_out_of_a_group_since_is_said_before_and_after(portal, install, db, two_tenants):  # noqa: F811
    """Which clients a group has is the copy's: it's data as much as access."""
    second = two_tenants[1]
    group = db.execute(
        "INSERT INTO tenant_groups (name, category, description, created_by, created_at) VALUES ('G', '', '', 'x', ?)",
        (utcnow(),),
    ).lastrowid
    for t in two_tenants:
        db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, t))
    person = make_user(db, "analyst", role="analyst")
    db.execute("INSERT INTO user_tenant_groups (user_id, group_id) VALUES (?, ?)", (person, group))
    name = install.backup()
    db.execute("DELETE FROM tenant_group_members WHERE tenant_id = ?", (second,))
    assert "<strong>analyst</strong> sees Bravo Inc" in " ".join(_look(install, portal, name).split())
    (again,) = install.restore(name)["said"]["regained"]
    assert (again["username"], again["clients"]) == ("analyst", ["Bravo Inc"])


def test_what_a_clients_people_see_isnt_widened_or_is_said(install, db, two_tenants):  # noqa: F811
    first, _ = two_tenants
    make_user(db, "customer", role="client", tenants=[first])
    name = install.backup()
    db.execute(
        "INSERT INTO client_portal (tenant_id, shows, updated_by, updated_at) VALUES (?, ?, 'boss', ?)",
        (first, json.dumps({}), utcnow()),
    )
    outcome = install.restore(name)
    assert install.value("SELECT COUNT(*) FROM client_portal WHERE tenant_id = ?", first) == 1
    assert outcome["said"]["regained"] == []
    # After a break-in it's the copy's choice, so it's said.
    (again,) = install.restore(name, carry_over.BROKE_IN)["said"]["regained"]
    assert (again["username"], again["portal"]) == ("customer", ["Alpha Ltd"])


def test_a_permission_regained_on_one_client_is_said(install, db, two_tenants):  # noqa: F811
    """Undoing brings back what the safety copy says of each person, so the page has to say what they regain."""
    first, second = two_tenants
    make_user(db, "analyst", role="analyst", tenants=two_tenants)
    person = install.user("analyst")["id"]
    name = install.backup()
    safety = install.restore(name)["safety"]
    base = roles.access_for(db, install.user("analyst"))
    capability = sorted(base.capabilities)[0]
    db.execute(
        "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at, created_by)"
        " VALUES (?, ?, ?, 0, ?, 'boss')",
        (person, capability, second, utcnow()),
    )
    assert not roles.access_for(db, install.user("analyst")).can(capability, second)
    outcome = install.restore(safety, carry_over.UNDO)
    can = roles.access_for(db, install.user("analyst")).can(capability, second)
    assert not can or [r["username"] for r in outcome["said"]["regained"]] == ["analyst"]


def test_ways_in_turned_off_since_stay_off_when_undoing(install, db):  # noqa: F811
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (tokens.SETTING,))
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('require_mfa', 'off')")
    safety = install.restore(install.backup())["safety"]
    db.execute("UPDATE settings SET value = '0' WHERE key = ?", (tokens.SETTING,))
    db.execute("UPDATE settings SET value = 'all' WHERE key = 'require_mfa'")
    install.restore(safety, carry_over.UNDO)
    now = dict(db.execute("SELECT key, value FROM settings WHERE key IN (?, 'require_mfa')", (tokens.SETTING,)))
    assert now == {tokens.SETTING: "0", "require_mfa": "all"}


def test_a_client_left_out_of_assistants_stays_out(install, db, two_tenants):  # noqa: F811
    first, second = two_tenants
    for t in two_tenants:
        assistants._save(db, f"{assistants.SETTING}.{t}", assistants.ALLOWED)
    assistants._save(db, assistants.SETTING, assistants.ALLOWED)
    name = install.backup()
    assistants.set_client(db, store.get_tenant(db, second), False, "boss")
    assistants._save(db, assistants.SETTING, assistants.LEFT_OUT)
    for why in (carry_over.LOST, carry_over.BROKE_IN):
        safety = install.restore(name, why)["safety"]
        now = assistants.choice(db)
        assert (now.reads(first), now.reads(second), now.new) == (True, False, assistants.LEFT_OUT), why
    assistants.set_client(db, store.get_tenant(db, first), False, "boss")
    install.restore(safety, carry_over.UNDO)
    assert not assistants.choice(db).reads(first)


def test_a_client_let_in_since_is_left_out_again_after_a_break_in(install, db, two_tenants):  # noqa: F811
    first = two_tenants[0]
    name = install.backup()  # from before anybody chose
    assistants._save(db, f"{assistants.SETTING}.{first}", assistants.ALLOWED)
    assistants._save(db, assistants.SETTING, assistants.ALLOWED)
    install.restore(name, carry_over.BROKE_IN)
    assert not assistants.choice(db).reads(first) and assistants.choice(db).new is None


def test_two_clients_that_swapped_organisations_dont_stop_a_restore(install, db, two_tenants):  # noqa: F811
    first, second = two_tenants
    was = {t: store.get_tenant(db, t)["tenant_ref"] for t in two_tenants}
    name = install.backup()
    db.execute("UPDATE tenants SET tenant_ref = 'x' WHERE id = ?", (first,))
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (was[first], second))
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (was[second], first))
    assert install.restore(name)["state"] == "done"
    assert store.get_tenant(db, first)["tenant_ref"] == was[second]


def test_whoever_gets_emails_again_is_said(portal, install, db, two_tenants):  # noqa: F811
    """Someone taken off a client's reports since the copy, which has them on."""
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (?, 'high', ?)",
        (two_tenants[0], utcnow()),
    ).lastrowid
    for email in ("left@example.com", "stays@example.com"):
        contact = db.execute(
            "INSERT INTO contacts (tenant_id, email, created_at) VALUES (?, ?, ?)", (two_tenants[0], email, utcnow())
        ).lastrowid
        db.execute("INSERT INTO email_alert_recipients (alert_id, contact_id) VALUES (?, ?)", (alert, contact))
    name = install.backup()
    db.execute("DELETE FROM contacts WHERE email = 'left@example.com'")
    outcome = install.restore(name)
    assert outcome["said"]["emailed"] == [{"email": "left@example.com", "client": "Alpha Ltd"}]
    login(portal, "boss")
    page = _text(portal.get("/admin/backups/restored"))
    assert "1 person gets reports or alerts" in page and "left@example.com (Alpha Ltd)" in page


# -- After a break-in ---------------------------------------------------------------------------------------------


def test_a_client_pointed_at_another_organisation_isnt_left_so(install, db, two_tenants):  # noqa: F811
    """The next collection would read one client's data into the other, whose own people can see it."""
    first, second = two_tenants
    mine = {t: store.get_tenant(db, t)["tenant_ref"] for t in two_tenants}
    name = install.backup()
    db.execute("UPDATE tenants SET tenant_ref = '99999999-9999-9999-9999-999999999999' WHERE id = ?", (first,))
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (mine[first], second))
    install.restore(name, carry_over.BROKE_IN)
    assert {t: store.get_tenant(db, t)["tenant_ref"] for t in two_tenants} == mine


def test_nobody_else_gets_in_after_a_break_in(portal, install, db):  # noqa: F811
    """Old sessions, half-finished sign-ins and links, held by browsers from before."""
    make_user(db, "colleague")
    signed_in = portal.application.test_client()
    login(signed_in, "colleague")
    assert signed_in.get("/admin/users").status_code == 200
    name = install.backup()
    _broke_in(install, portal, name)
    install.start()
    install.start()
    assert signed_in.get("/admin/users").status_code == 302
    again = portal.application.test_client()
    login(again, "colleague")
    assert again.get("/admin/users").status_code == 302


# -- The request file ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "../../secrets.json"},
        {"name": None},
        {"name": ["x"]},
        {"why": "undo; drop"},
        {"why": None},
        {"by": "nobody"},
        {"by": None},
        {"bring_back": None},
        {"bring_back": [True, "1", 1.5, None]},
        {"bring_back": 7},
        {"asked_at": "2099-01-01T00:00:00Z"},
        {"asked_at": "2020-01-01"},
        {"asked_at": 5},
    ],
)
def test_a_request_file_that_makes_no_sense_leaves_a_working_worker(install, db, changes):  # noqa: F811
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Before')")
    name = install.backup()
    db.execute("UPDATE settings SET value = 'After' WHERE key = 'brand_name'")
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    path = install.cfg.data_dir / restoring.FILE
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **changes}), encoding="utf-8")
    for _ in range(3):
        install.start()
    assert not gate.closed(install.cfg.data_dir), restoring.read(install.cfg.data_dir)
    assert not restoring.busy(install.cfg.data_dir)


def test_the_closed_page_says_nothing_of_whose_it_is(portal, install, db):  # noqa: F811
    name = install.backup()
    _broke_in(install, portal, name)
    install.start()
    page = _text(portal.application.test_client().get("/anything"))
    assert "boss" not in page and name not in page and "Alpha" not in page
    assert not re.search(r"[0-9a-f]{16}", re.sub(r'nonce="[^"]*"|\?v=\w+', "", page))


def test_the_ticks_for_reports_only_send_what_was_due(portal, install, db):  # noqa: F811
    gate.hold(install.cfg.data_dir, "boss", "x")
    restoring._write(install.cfg.data_dir, id="x", state="done", made_at=utcnow(), finished_at=utcnow(), said={})
    answer = portal.post("/admin/backups/restored/finish", data={"access": "1", "send": ["1", "x", "-1", "999999"]})
    assert answer.status_code == 302


def test_the_copy_is_the_one_checked(install, db):  # noqa: F811
    """A file swapped under its own name after the look."""
    name = install.backup()
    other = install.backup()
    folder = install.cfg.data_dir / "backups"
    (folder / name).write_bytes((folder / other).read_bytes())
    outcome = install.restore(name)
    assert outcome["state"] == "failed" and "was changed" in outcome["error"]
    with closing(connect(install.cfg.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
