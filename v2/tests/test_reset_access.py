"""After "Reset every sign-in" nothing that was in the database lets anybody in, whatever its row says of itself."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import reset_access, secret_tokens, share_links, sso, system_health
from officesentry.api import tokens
from officesentry.db import connect
from tests.conftest import login, make_user
from tests.test_own_schema import path_of

FAR = "2099-01-01T00:00:00Z"
NEW = "Kettle-Drum-Orchard-42"


def soon() -> str:
    """Still to come, but earlier than now when it's compared as text."""
    return (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S-23:59")


@pytest.fixture
def planted(db, two_tenants):
    """Rows as somebody who can write to the database would add them."""
    conn = connect(path_of(db))
    conn.execute("PRAGMA foreign_keys = OFF")
    yield conn
    conn.close()


ROWS = {
    "plain": (FAR, None),
    "ended at nothing": (FAR, ""),
    "ended at 0": (FAR, 0),
    "ended at no bytes": (FAR, b""),
    "another time zone": (None, None),
}


@pytest.mark.parametrize("expires, revoked", ROWS.values(), ids=ROWS)
def test_no_token_or_link_outlives_it(db, planted, two_tenants, expires, revoked):
    boss, expires = make_user(db, "boss"), expires or soon()
    nobody = db.execute("SELECT MAX(id) + 1 FROM users").fetchone()[0]
    found = []
    for user_id in (boss, nobody):
        found.append(secret_tokens.issue(tokens.KIND_OF[tokens.API]))
        planted.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, created_at, expires_at, revoked_at)"
            " VALUES (?, 'x', ?, '2026-12-01T00:00:00Z', ?, ?)",
            (user_id, found[-1].digest, expires, revoked),
        )
    link = secret_tokens.issue(share_links.KIND)
    planted.execute(
        "INSERT INTO share_links (tenant_id, scheme, title, name, token_hash, page, created_by, created_at, expires_at,"
        " revoked_at) VALUES (?, 'cyber-essentials', 'CE', 'x', ?, '', 'x', '2026-12-01T00:00:00Z', ?, ?)",
        (two_tenants[0], link.digest, expires, revoked),
    )
    works = revoked is None  # a row that says it has ended has, whatever it says
    assert bool(tokens.verify(db, found[0].secret, tokens.AT_API)) is works
    assert bool(share_links.find(db, link.secret)) is works

    reset_access.reset_every_sign_in(db, "boss")
    assert make_user(db, "next") == nobody
    assert not any(tokens.verify(db, t.secret, tokens.AT_API) for t in found)
    assert share_links.find(db, link.secret) is None


def test_microsoft_sign_in_waits_until_its_settings_are_checked(app, db):
    make_user(db, "boss")
    boss = app.test_client()
    login(boss, "boss")
    set_up = {"sso_enabled": "1", "sso_clients": "1", "sso_multi_tenant": "1", "sso_passwords": "off"}
    set_up |= {"sso_tenant": "t", "sso_client_id": "c", "sso_key_enc": "k", "sso_thumbprint": "x"}
    sso.save(db, set_up)
    assert sso.shown(sso.settings(db))
    page = boss.post("/admin/trouble/reset-sign-ins", follow_redirects=True).get_data(as_text=True)
    assert "Microsoft sign-in is off" in page
    now = sso.settings(db)
    assert not sso.shown(now) and sso.is_configured(now)  # what it was set to is there to check
    assert app.test_client().get("/login/microsoft").status_code != 200
    # Passwords were off for staff. Whoever did it still gets in.
    boss.post("/login/new-password", data={"password": NEW, "confirm": NEW})
    assert boss.get("/admin/users").status_code == 200


def test_somebody_without_a_password_can_do_it_and_chooses_one(app, db):
    make_user(db, "boss")
    boss = app.test_client()
    login(boss, "boss")
    db.execute("UPDATE users SET password_hash = '!', entra_oid = 'x'")
    db.execute("UPDATE sessions SET method = 'microsoft', confirmed_at = ?", (datetime.now(UTC).isoformat(),))
    assert boss.post("/admin/trouble/reset-sign-ins").headers["Location"].endswith("/login/new-password")
    boss.post("/login/new-password", data={"password": NEW, "confirm": NEW})
    assert boss.get("/admin/users").status_code == 200


def test_a_half_finished_sign_in_doesnt_become_the_administrators(app, db):
    """Its cookie carries the account's number for sign-ins, which could have been set to be one short."""
    boss = make_user(db, "boss")
    db.execute("UPDATE users SET must_change_password = 1, session_version = 7 WHERE id = ?", (boss,))
    theirs = app.test_client()
    login(theirs, "boss")
    assert theirs.get("/login/new-password").status_code == 200
    db.execute("UPDATE users SET session_version = 6 WHERE id = ?", (boss,))
    reset_access.reset_every_sign_in(db, "boss", way_in=boss)
    theirs.post("/login/new-password", data={"password": NEW, "confirm": NEW})
    assert not sso.has_password(db.execute("SELECT * FROM users WHERE id = ?", (boss,)).fetchone())


def test_nothing_waits_for_the_next_account_and_nothing_unfinished_goes_on(db, planted, two_tenants):
    boss = make_user(db, "boss")
    planted.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (boss + 1, two_tenants[0]))
    planted.execute(
        "INSERT INTO consent_requests (nonce_hash, tenant_id, user_id, session_hash, created_at, expires_at)"
        " VALUES ('n', ?, ?, 's', 'x', ?)",
        (two_tenants[0], boss, FAR),
    )
    planted.execute(
        "INSERT INTO setup_sign_ins (user_id, cloud, tenant, name, user_code, verification_uri, poll_seconds,"
        " expires_at, status, created_at, updated_at, purpose)"
        " VALUES (?, 'global', 'x', 'x', 'x', 'x', 5, ?, 'waiting', 'x', 'x', 'sign_in')",
        (boss, FAR),
    )
    planted.execute("INSERT INTO settings (key, value) VALUES (?, 'x')", (system_health.TOKEN_KEY,))
    reset_access.reset_every_sign_in(db, "boss")
    for table in ("user_tenants", "consent_requests", "setup_sign_ins", "sessions", "user_recovery_codes"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert not system_health.has_token(db)


# What each table has to do with who gets in. A new one needs a decision here, and in reset_access.py when it can.
ENDS = {"api_tokens", "consent_requests", "sessions", "setup_sign_ins", "share_links", "user_recovery_codes", "users"}


def test_every_table_with_a_secret_or_an_account_was_thought_of(db):
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    kept = {
        "api_token_tenants": "which clients a token may read, and none works",
        "backup_destinations": "where backups go: nobody gets in with it, and the guide says to look at it",
        "bill_lines": "a distributor's bill: the code is a product's, and prices and licence costs stay too",
        "bills": "a distributor's bill: the hashes tell the same file sent twice",
        "state_versions": "what a report said, to compare",
        "view_check_rows": "what was on an emailed list, to tell what's new",
    }
    marks = ("token", "hash", "secret", "password", "session", "nonce", "code")
    found = {
        t
        for t in names
        for c in db.execute(f"PRAGMA table_info({t})")
        if any(m in c["name"] for m in marks) and not c["name"].endswith("_id")
    }
    assert found - ENDS - set(kept) == set()
