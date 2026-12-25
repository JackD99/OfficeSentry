"""What somebody left in the database doesn't outlive "Reset every sign-in" or a restore (own_schema.py)."""

import sqlite3
from contextlib import closing

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from officesentry import carry_over, gate, own_schema, reset_access
from officesentry import db as db_module
from officesentry.__main__ import main
from officesentry.api import tokens
from officesentry.db import audit, connect, transaction
from tests.conftest import login, make_user
from tests.test_backup_copies import worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import cloud  # noqa: F401 (a fixture)
from tests.test_restoring import install  # noqa: F401 (a fixture)

KNOWN = "a password they know"
KEPT = generate_password_hash(KNOWN)
BACK = f"UPDATE users SET password_hash = '{KEPT}', disabled = 0, role = 'admin' WHERE username = 'mallory'"
ON_USERS = (
    'CREATE TRIGGER "put ""it"" back" AFTER UPDATE OF password_hash ON users WHEN NEW.username = \'mallory\''
    f" AND NEW.password_hash != '{KEPT}' BEGIN {BACK}; END"
)
ON_THE_LOG = f"CREATE TRIGGER later AFTER INSERT ON audit_log BEGIN {BACK}; END"
IGNORED = "CREATE TRIGGER ignored BEFORE UPDATE ON users WHEN OLD.username = 'mallory' BEGIN SELECT RAISE(IGNORE); END"


def by_hand(conn, *statements):
    conn.execute("PRAGMA writable_schema = ON")
    for statement in statements:
        conn.execute(statement)
    conn.execute("PRAGMA writable_schema = OFF")


def behind_a_view(conn):
    conn.execute("CREATE VIEW extra AS SELECT * FROM users")
    conn.execute(f"CREATE TRIGGER through INSTEAD OF UPDATE ON extra BEGIN {BACK}; END")
    conn.execute("CREATE TRIGGER calls AFTER INSERT ON audit_log BEGIN UPDATE extra SET id = 1; END")


def as_type(kind):
    def plant(conn):
        conn.execute(ON_THE_LOG)
        by_hand(conn, f"UPDATE sqlite_master SET type = {kind} WHERE name = 'later'")

    return plant


def named_as_ours(conn):
    conn.execute(ON_THE_LOG)
    by_hand(conn, "UPDATE sqlite_master SET type = 'index', name = 'idx_audit_ts' WHERE name = 'later'")


def without_a_name(conn):
    conn.execute(ON_THE_LOG)
    by_hand(conn, "UPDATE sqlite_master SET name = NULL WHERE name = 'later'")


def extra_tables(conn):
    conn.execute(ON_THE_LOG)
    conn.execute("CREATE TABLE added (id INTEGER PRIMARY KEY, who INTEGER UNIQUE REFERENCES users(id))")
    conn.execute("INSERT INTO added (who) SELECT id FROM users")
    conn.execute("CREATE INDEX added_who ON added(who)")
    conn.execute("CREATE INDEX on_ours ON users(password_hash)")
    conn.execute("CREATE VIRTUAL TABLE words USING fts5(a)")


PLANTS = {
    "on users": lambda conn: conn.execute(ON_USERS),
    "on the audit log": lambda conn: conn.execute(ON_THE_LOG),
    "ignoring the change": lambda conn: conn.execute(IGNORED),
    "behind a view": behind_a_view,
    "type TRIGGER": as_type("'TRIGGER'"),
    "type index": as_type("'index'"),
    "type table": as_type("'table'"),
    "type other": as_type("'other'"),
    "no type": as_type("NULL"),
    "a name of ours": named_as_ours,
    "no name": without_a_name,
    "tables and indexes": extra_tables,
}


def altered_table(conn):
    by_hand(
        conn, "UPDATE sqlite_master SET sql = replace(sql, 'UNIQUE', 'UNIQUE ON CONFLICT IGNORE') WHERE name = 'users'"
    )
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'users' AND sql LIKE '%IGNORE%'").fetchone()


@pytest.fixture
def mallory(db):
    user = make_user(db, "mallory")
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (KEPT, user))
    return user


def opens(path) -> bool:
    """Whether the old password works, now or once something more is written to the audit log."""
    with closing(connect(path)) as conn:
        first = conn.execute("SELECT password_hash FROM users WHERE username = 'mallory'").fetchone()[0]
        audit(conn, "x", "login")
        later = conn.execute("SELECT password_hash FROM users WHERE username = 'mallory'").fetchone()[0]
    return any(h.startswith(("scrypt", "pbkdf2")) and check_password_hash(h, KNOWN) for h in (first, later))


def schema(conn) -> list:
    return sorted(
        tuple(r)
        for r in conn.execute("SELECT type, name, tbl_name, COALESCE(sql, '') FROM sqlite_master")
        if not r[1].startswith("sqlite_stat")
    )


def path_of(conn):
    return conn.execute("PRAGMA database_list").fetchone()[2]


@pytest.mark.parametrize("plant", PLANTS.values(), ids=PLANTS)
def test_a_reset_isnt_undone(db, mallory, plant):
    before = schema(db)
    with closing(connect(path_of(db))) as other:  # they write to it from outside, and we have it open
        plant(other)
    try:
        reset_access.reset_every_sign_in(db, "boss")
    except sqlite3.DatabaseError as exc:  # no version of SQLite opens some of these at all
        assert "malformed" in str(exc)
        return
    assert not opens(path_of(db))
    assert schema(db) == before
    said = db.execute("SELECT detail FROM audit_log WHERE action = 'every_sign_in_reset'").fetchone()[0]
    assert "Office Sentry didn't put them there" in said
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("name", ["on users", "behind a view", "type TRIGGER", "tables and indexes"])
def test_a_restore_isnt_undone(install, db, mallory, name):  # noqa: F811
    before = schema(db)
    with closing(connect(path_of(db))) as other:
        PLANTS[name](other)
    assert install.restore(install.backup(), carry_over.BROKE_IN)["state"] == "done"
    assert not opens(install.cfg.db_path)
    with closing(connect(install.cfg.db_path)) as conn:
        assert schema(conn) == before


def test_other_connections_see_it_gone(db, mallory):
    with closing(connect(path_of(db))) as other:
        other.execute(ON_THE_LOG)
        other.execute("SELECT * FROM users").fetchall()
        reset_access.reset_every_sign_in(db, "boss")
        audit(other, "x", "login")
        assert other.execute("SELECT password_hash FROM users WHERE username = 'mallory'").fetchone()[0] != KEPT


def test_a_changed_table_is_refused_and_nothing_is_reset(db, mallory):
    altered_table(db)
    with pytest.raises(own_schema.Altered, match="users"):
        reset_access.reset_every_sign_in(db, "boss")
    assert opens(path_of(db))
    assert not db.in_transaction
    assert db.execute("PRAGMA writable_schema").fetchone()[0] == 0


def test_a_copy_with_a_changed_table_is_refused(install, db, mallory):  # noqa: F811
    altered_table(db)
    found = install.restore(install.backup(), carry_over.BROKE_IN)
    assert found["state"] == "failed" and "Choose another copy" in found["error"]


def test_an_index_that_leaves_rows_out_hides_nothing(db, mallory):
    """The text says it's ours, but it was filled by an index over no rows."""
    user = db.execute("SELECT * FROM users WHERE id = ?", (mallory,)).fetchone()
    tokens.create(db, user, "theirs", 30)
    sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'api_tokens_user'").fetchone()[0]
    db.execute("DROP INDEX api_tokens_user")
    db.execute(f"{sql} WHERE id < 0" if " WHERE " not in sql else sql.split(" WHERE ")[0] + " WHERE id < 0")
    by_hand(db, "UPDATE sqlite_master SET sql = '{}' WHERE name = 'api_tokens_user'".format(sql.replace("'", "''")))
    with closing(connect(path_of(db))) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        reset_access.reset_every_sign_in(conn, "boss")
        assert conn.execute("SELECT COUNT(*) FROM api_tokens NOT INDEXED WHERE revoked_at IS NULL").fetchone()[0] == 0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_a_missing_or_changed_index_is_made_again(db):
    before = schema(db)
    db.execute("DROP INDEX idx_audit_ts")
    db.execute("DROP INDEX idx_sessions_user")
    db.execute("CREATE INDEX idx_sessions_user ON sessions(id)")
    with transaction(db):
        assert own_schema.keep_only_ours(db) == ["idx_sessions_user"]
    assert schema(db) == before


def test_what_every_version_made_is_kept(tmp_path, monkeypatch):
    """A copy is checked before it's upgraded, so against the version that made it."""
    every = db_module.migration_files()
    with closing(connect(tmp_path / "t.db")) as conn:
        for n in range(1, len(every) + 1):
            monkeypatch.setattr(db_module, "migration_files", lambda n=n: every[:n])
            db_module.migrate(conn, backup=False)
            before = schema(conn)
            with transaction(conn):
                assert own_schema.keep_only_ours(conn) == []
            assert schema(conn) == before


def test_only_comments_and_spacing_may_differ(db):
    """A server that was set up long ago may have other words in a comment."""
    sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()[0]
    older = sql.replace(",", ' -- it\'s "other" words\n ,').replace("(", "\t( ")
    db.execute("PRAGMA writable_schema = ON")
    db.execute("UPDATE sqlite_master SET sql = ? WHERE name = 'users'", (older,))
    with closing(connect(path_of(db))) as conn, transaction(conn):
        assert own_schema.keep_only_ours(conn) == []
        assert conn.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()[0] == older != sql


@pytest.mark.parametrize(
    "changed",
    [
        "CREATE TABLE t (a TEXT DEFAULT 'x -- y', b)",  # in quotes, it isn't a comment
        "CREATE TABLE t (a TEXT DEFAULT 'x  y', b)",
        "CREATE TABLE t (a TEXT DEFAULT 'x y' /* */ UNIQUE, b)",
        "CREATE TABLE t (a TEXT DEFAULT 'x y' /* -- */ ON b)",
        "CREATE TABLE t (a TEXT DEFAULT 'x y' /* /* */ , b, c)",
        "CREATE TABLE t (a TEXT DEFAULT 'x y', [b -- ])",
        "CREATE TABLE t (a TEXT DEFAULT 'x y', b) STRICT",
        "CREATE TABLE t (a TE XT DEFAULT 'x y', b)",
        "CREATE TABLE t (a TEXT DEFAULT 'x y', b -- \0\n)",
    ],
)
def test_anything_else_may_not(changed):
    ours = own_schema._words(b"CREATE TABLE t (a TEXT DEFAULT 'x y', b)")
    assert own_schema._words(changed.encode()) != ours
    assert own_schema._words(b"CREATE  TABLE t(a TEXT -- '\n DEFAULT/* \" */'x y',b ) -- end") == ours


def test_sqlites_own_statistics_are_kept(db, mallory):
    db.execute("ANALYZE")
    count = db.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0]
    with transaction(db):
        assert own_schema.keep_only_ours(db) == []
    assert db.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0] == count > 0


def false_version(conn):
    conn.execute("PRAGMA user_version = 9999")


def test_the_statistics_on_the_accounts_page_are_refused(db, mallory):
    """The next ``PRAGMA optimize`` would write over the accounts."""
    db.execute("ANALYZE")
    by_hand(
        db,
        "UPDATE sqlite_master SET rootpage = (SELECT rootpage FROM sqlite_master WHERE name = 'users')"
        " WHERE name = 'sqlite_stat1'",
    )
    with closing(connect(path_of(db))) as conn, pytest.raises(own_schema.Altered), transaction(conn):
        own_schema.keep_only_ours(conn)


@pytest.fixture
def boss(app, db):
    make_user(db, "boss")
    browser = app.test_client()
    login(browser, "boss")
    return browser


@pytest.mark.parametrize("change", [altered_table, false_version])
def test_the_page_says_when_nothing_was_reset(boss, db, mallory, change):
    change(db)
    page = boss.post("/admin/trouble/reset-sign-ins", follow_redirects=True)
    said = page.get_data(as_text=True).split("Nothing was reset", 1)[1].split("</", 1)[0]
    assert page.status_code == 200
    assert "firewall first" in said and "from the top" in said and "Lock" not in said and "lock" not in said
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'every_sign_in_reset'").fetchone()[0] == 0


@pytest.mark.parametrize("change", [altered_table, false_version])
def test_a_lockdown_says_when_it_may_not_hold(boss, db, cfg, change):
    change(db)
    page = boss.post("/admin/trouble/lock", follow_redirects=True).get_data(as_text=True)
    assert "a lockdown may not hold" in page and "firewall first" in page
    assert gate.LOCKDOWN in gate.closed(cfg.data_dir)


def test_a_lockdown_isnt_answered_by_what_was_left(boss, db, cfg):
    """It would shut out whoever pressed it, which opens the lockdown to every Administrator."""
    make_user(db, "mallory")
    out = "UPDATE users SET disabled = 1 WHERE username = 'boss'"
    db.execute(f"CREATE TRIGGER a AFTER INSERT ON audit_log WHEN NEW.action = 'locked_down' BEGIN {out}; END")
    db.execute(f"CREATE TRIGGER b AFTER DELETE ON sessions BEGIN {out}; END")
    page = boss.post("/admin/trouble/lock", data={"only": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "took 2 things out of the database" in page and "firewall first" in page
    assert db.execute("SELECT disabled FROM users WHERE username = 'boss'").fetchone()[0] == 0
    assert gate.closed(cfg.data_dir)[gate.LOCKDOWN]["only"]


def test_a_lockdown_of_a_sound_database_says_nothing_more(boss):
    page = boss.post("/admin/trouble/lock", follow_redirects=True).get_data(as_text=True)
    assert "is locked down" in page and "firewall first" not in page


def test_a_lockdown_from_the_server_when_the_database_cant_be_used(db, cfg, monkeypatch, capsys):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    altered_table(db)
    main(["lockdown", "--on"])
    assert "may not hold" in capsys.readouterr().out
    false_version(db)
    main(["lockdown", "--on"])
    said = capsys.readouterr().out
    assert "isn't in the activity log" in said and "firewall first" in said and "is locked down" in said
    by_hand(db, "UPDATE sqlite_master SET type = 'table', sql = 'x' WHERE name = 'idx_audit_ts'")
    main(["lockdown", "--off"])
    said = capsys.readouterr().out
    assert "isn't in the activity log" in said and "isn't locked down" in said
    assert gate.closed(cfg.data_dir) == {}
