"""Undoing a restore (carry_over.UNDO) must not bring back a sign-in that was ended meanwhile."""

import itertools

import pytest

from officesentry import backups, carry_over, reset_access, restoring, roles, tasks
from officesentry.db import utcnow
from officesentry.sso import NO_PASSWORD
from officesentry.web.access import tenant_ids
from tests.conftest import make_user
from tests.test_restoring import LATER, install  # noqa: F401 (a fixture)


@pytest.fixture(autouse=True)
def stamps(install, monkeypatch):  # noqa: F811
    """Several restores in one second would give their safety copies one name."""
    number, safety_copy = itertools.count(10), restoring._safety_copy

    def named(*args):
        with monkeypatch.context() as patch:
            patch.setattr(backups, "_stamp", lambda: f"20261224-0101{next(number)}")
            return safety_copy(*args)

    monkeypatch.setattr(restoring, "_safety_copy", named)


def _reset_later(install, db):  # noqa: F811
    reset_access.reset_every_sign_in(db, "boss", way_in=install.user("boss")["id"])
    db.execute("UPDATE audit_log SET ts = '2098-01-01T00:00:00Z' WHERE action = 'every_sign_in_reset'")


def test_a_password_changed_since_stays_changed(install, db):  # noqa: F811
    make_user(db, "colleague")
    safety = install.restore(install.backup())["safety"]
    db.execute("UPDATE users SET password_hash = 'changed since' WHERE username = 'colleague'")
    outcome = install.restore(safety, carry_over.UNDO)
    assert install.user("colleague")["password_hash"] == "changed since" and outcome["reset"] is False


def test_passwords_reset_since_stay_reset(install, db):  # noqa: F811
    make_user(db, "colleague")
    safety = install.restore(install.backup())["safety"]
    _reset_later(install, db)
    install.restore(safety, carry_over.UNDO)
    assert install.user("colleague")["password_hash"] == NO_PASSWORD


def test_a_reset_reaches_an_account_the_restore_had_taken_away(install, db):  # noqa: F811
    name = install.backup()
    intruder = make_user(db, "intruder")
    db.execute(
        "INSERT INTO api_tokens (user_id, name, token_hash, hint, scopes, created_at, expires_at)"
        " VALUES (?, 'theirs', 'theirs', 'x', '[]', ?, ?)",
        (intruder, utcnow(), LATER),
    )
    safety = install.restore(name)["safety"]
    _reset_later(install, db)
    restoring.look_into(db, safety, carry_over.UNDO, "boss")
    tasks.drain(None, db, install.vault, install.own)
    assert '"resets": true' in tasks.latest(db, restoring.look_key(safety))["result"]  # the page warns of it
    outcome = install.restore(safety, carry_over.UNDO)
    assert outcome["state"] == "done" and outcome["reset"] is True
    assert install.user("intruder")["disabled"] == 1
    assert install.names("SELECT name FROM api_tokens WHERE revoked_at IS NULL") == []


def test_back_and_forth_never_brings_an_intruder_in(install, db):  # noqa: F811
    make_user(db, "colleague")
    copy, why = install.backup(), carry_over.BROKE_IN
    make_user(db, "intruder")
    db.execute("UPDATE users SET password_hash = 'theirs', entra_oid = 'theirs' WHERE username = 'colleague'")
    for _ in range(5):
        outcome = install.restore(copy, why)
        assert outcome["state"] == "done", outcome
        intruder, colleague = install.user("intruder"), install.user("colleague")
        assert intruder is None or intruder["disabled"]
        assert colleague["password_hash"] != "theirs" and colleague["entra_oid"] != "theirs"
        copy, why = outcome["safety"], carry_over.UNDO


def test_a_client_an_intruder_put_in_a_group_isnt_in_it_again(install, db, two_tenants):  # noqa: F811
    first, second = two_tenants
    group = db.execute(
        "INSERT INTO tenant_groups (name, category, description, created_by, created_at) VALUES ('G', '', '', 'x', ?)",
        (utcnow(),),
    ).lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, first))
    db.execute(
        "INSERT INTO user_tenant_groups (user_id, group_id) VALUES (?, ?)",
        (make_user(db, "analyst", role="analyst"), group),
    )
    name = install.backup()
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, second))
    outcome = install.restore(install.restore(name, carry_over.BROKE_IN)["safety"], carry_over.UNDO)
    assert outcome["state"] == "done" and outcome["said"]["regained"] == []
    assert tenant_ids(db, install.user("analyst")) == {first}


def test_a_role_deleted_since_the_copy_stays_deleted(install, db):  # noqa: F811
    role = roles.create(db, "boss", "Big", "", "staff", "all", ["clients.manage", "export"])
    for name in ("stays", "goes"):
        roles.assign(db, make_user(db, name), roles.get(db, role))
    copy = install.backup()
    db.execute("DELETE FROM users WHERE username = 'goes'")
    db.execute("UPDATE users SET role_id = NULL, role = 'client' WHERE username = 'stays'")
    roles.remove(db, "boss", roles.get(db, role))
    assert install.restore(copy)["state"] == "done"
    assert install.user("goes")["disabled"] == 1 and install.user("stays")["role"] == "client"
    assert install.value("SELECT COUNT(*) FROM roles WHERE name = 'Big'") == 0
