"""Restoring onto a new, empty server from the page that would create its first admin (new_server.py,
web/new_server_pages.py): who gets to use it, what comes back, and what of the old server isn't trusted."""

import copy as copying
import dataclasses
import html
import json
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

from officesentry import (
    backup_copies,
    backup_signing,
    certs,
    cloud_backups,
    domain_lookups,
    download_limits,
    gate,
    new_server,
    own_app,
    portal_alerts,
    restoring,
    sso,
    store,
    tasks,
    tenant_keys,
)
from officesentry import worker as background
from officesentry.api import tokens
from officesentry.config import load_config, setup_token
from officesentry.crypto import Vault
from officesentry.db import connect, migrate, utcnow
from officesentry.web import create_app
from tests.conftest import login, make_user
from tests.fake_s3 import ENDPOINT
from tests.test_backup_copies import night, worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import cloud  # noqa: F401 (a fixture)
from tests.test_own_schema import IGNORED, KEPT, KNOWN, ON_USERS

FORM = {"endpoint": ENDPOINT, "bucket": "backups", "region": "eu-test-1", "key_id": "KEYID123"}


def _text(answer) -> str:
    return html.unescape(answer.get_data(as_text=True))


class Server:
    """A server that was just installed: its portal, its worker, and a browser."""

    def __init__(self, home, cloud, **options):  # noqa: F811
        self.cloud = cloud
        self.cfg = load_config(
            data_dir=home / "data",
            secrets_file=home / "keys" / "secrets.json",
            testing=True,
            secure_cookies=True,
            require_mfa="off",
            backup_cron="",
            base_url="https://localhost",
            extra={"disable_csrf": True, "disable_confirm": True},
            **options,
        )
        self.own = dataclasses.replace(
            self.cfg, is_worker=True, tenant_keys_file=home / "tenant-keys" / tenant_keys.FILE_NAME
        )
        self.app = create_app(self.cfg)
        self.vault = None
        self.start()
        self.browser = self.visitor()

    def visitor(self, address="https://localhost"):
        browser = self.app.test_client()
        browser.get, browser.post = (partial(send, base_url=address) for send in (browser.get, browser.post))
        return browser

    def db(self):
        return closing(connect(self.cfg.db_path))

    def start(self) -> bool:
        """The worker starting (worker._run_worker), as far as a restore goes. Whether it has to start over."""
        with self.db() as conn:
            migrate(conn)
            self.vault = Vault(self.own.encryption_keys, tenant_keys.open_for_worker(conn, self.own))
            tenant_keys.seal_everything(conn, self.vault)
            if restoring.at_start(conn, self.own, self.vault):
                return True
            background.beat(conn)
            return False

    def work(self):
        with self.db() as conn:
            tasks.drain(self.app, conn, self.vault, self.own)

    def code(self, browser=None):
        return (browser or self.browser).get(f"/setup?token={setup_token(self.cfg.data_dir)}")

    def find(self, **changes) -> str:
        """Enter the storage and let the worker look. What the page says then."""
        form = FORM | {"secret": "storage-secret", "check": f"Signature check: {self.cloud.signature}"} | changes
        answer = self.browser.post("/setup/restore/", data=form)
        if answer.status_code != 302:
            return _text(answer)
        assert answer.headers["Location"] == "/setup/restore/copies"
        self.work()
        return _text(self.browser.get("/setup/restore/copies"))

    def ask(self, why="lost", copy="0", **changes):
        form = {"why": why, "copy": copy, "recovery": self.cloud.recovery} | changes
        return self.browser.post("/setup/restore/copies", data=form)

    def restore(self, why="lost", check=None, **changes) -> dict:
        self.code()
        self.find(**({} if check is None else {"check": check}))
        assert self.ask(why, **changes).headers["Location"] == "/setup/restore/now"
        assert self.start() is True
        assert self.start() is False
        return restoring.read(self.cfg.data_dir)

    def value(self, sql, *params):
        with self.db() as conn:
            return conn.execute(sql, params).fetchone()[0]

    @property
    def typed(self):
        return self.cfg.data_dir / new_server.FILE


@pytest.fixture
def old(cloud, two_tenants, monkeypatch):  # noqa: F811
    """The old server, with one of everything it mustn't bring along, after two nights of cloud copies."""
    db = cloud.db
    now = utcnow()
    boss = make_user(db, "boss")
    make_user(db, "other", role="analyst", tenants=[two_tenants[0]])
    db.execute("UPDATE users SET totp_secret_enc = ? WHERE id = ?", (cloud.portal.encrypt("TOTPSECRET"), boss))
    db.execute("INSERT INTO settings (key, value) VALUES ('smtp_password_enc', ?)", (cloud.portal.encrypt("mailpass"),))
    domain_lookups.switch(db, True, "boss")
    tokens.switch(db, True, "boss")
    tokens.create(
        db, db.execute("SELECT * FROM users WHERE id = ?", (boss,)).fetchone(), "scripts", tokens.EXPIRY_DAYS[-1]
    )
    db.execute(
        "INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at, session_version)"
        " VALUES (?, 'theirs', ?, ?, '2099-01-01T00:00:00Z', 0)",
        (boss, now, now),
    )
    db.execute(
        "INSERT INTO own_app_addresses (address, first_seen, last_seen, proven_at) VALUES ('198.51.100.7', ?, ?, ?)",
        (now, now, now),
    )
    download_limits_off = next(iter(download_limits.KEYS))
    db.execute("INSERT INTO settings (key, value) VALUES (?, '0')", (download_limits_off,))
    cert = certs.generate_certificate("Office Sentry - App")
    number = db.execute(
        "INSERT INTO app_connections (name, cert_pem, key_enc, thumbprint, not_after, created_at)"
        " VALUES ('Shared app', ?, ?, ?, '2099-01-01T00:00:00Z', ?)",
        (cert.cert_pem, cloud.portal.encrypt(cert.key_pem), cert.thumbprint, now),
    ).lastrowid
    db.execute("UPDATE tenants SET connection_id = ?", (number,))
    tenant_keys.seal_everything(db, cloud.vault)
    cloud.night()
    cloud.night(1)
    cloud.signature = backup_signing.signer(cloud.own).public
    cloud.thumbprint = cert.thumbprint
    return cloud


@pytest.fixture
def new(old, tmp_path):
    return Server(tmp_path / "new", old)


# -- Who may use it -------------------------------------------------------------------------------------------------


PAGES = ("/setup/restore/", "/setup/restore/copies", "/setup/restore/progress")


def test_only_the_browser_with_the_setup_code_gets_in(new):
    stranger = new.visitor()
    for page in PAGES:
        assert stranger.get(page).headers["Location"] == "/setup"
    form = FORM | {"secret": "storage-secret"}
    for page in PAGES[:2]:
        assert stranger.post(page, data=form).headers["Location"] == "/setup"
    assert not new.typed.exists() and new.value("SELECT COUNT(*) FROM tasks") == 0
    stranger.get("/setup?token=wrong")
    assert stranger.get(PAGES[0]).headers["Location"] == "/setup"
    new.code()
    assert "Restore from a backup instead" in _text(new.browser.get("/setup"))
    assert "Find my backups" in _text(new.browser.get(PAGES[0]))
    # What one browser entered is nothing to one without the code.
    new.find()
    assert stranger.get(PAGES[1]).headers["Location"] == "/setup"
    assert stranger.get("/setup/restore/now").headers["Location"] == "/login"


@pytest.mark.parametrize("who", ["an account", "a client"])
def test_a_server_in_use_never_offers_it_nor_does_it(new, who):
    new.code()
    new.find()
    before = restoring.read(new.cfg.data_dir)
    with new.db() as conn:
        if who == "an account":
            make_user(conn, "first")
        else:
            store.create_tenant(conn, "A client", "33333333-3333-3333-3333-333333333333", None)
    for page in PAGES:
        assert new.browser.get(page).headers["Location"] == "/login"
    assert new.ask().headers["Location"] == "/login"
    assert restoring.read(new.cfg.data_dir) == before
    # The worker looks for itself: whatever the portal asks, a database in use isn't replaced.
    with new.db() as conn:
        assert _asks_behind_the_portal(new, conn)
    assert new.start() is False
    outcome = restoring.read(new.cfg.data_dir)
    assert outcome["state"] == "failed" and "isn't empty" in outcome["error"]
    assert not gate.closed(new.cfg.data_dir) and not gate.holding(new.cfg.data_dir)
    assert new.value("SELECT COUNT(*) FROM users") + new.value("SELECT COUNT(*) FROM tenants") == 1


def _asks_behind_the_portal(new, conn) -> str:
    """As something that took over the portal could: the files it writes, without the pages' own checks."""
    found = new_server.read(new.cfg)
    _, result = new_server.looked(conn, found)
    copy = result["copies"][0]
    found["recovery"] = new_server._seal(conn, new.vault, new.cloud.recovery, found, "recovery")
    new.typed.write_text(json.dumps(found), encoding="utf-8")
    chosen = {k: copy[k] for k in ("key", "version", "stored", "unchecked")}
    return restoring.ask(new.cfg, copy["name"], "lost", "setup", new_server={**chosen, "id": found["id"]})


def test_an_admin_made_after_it_was_asked_stops_it(new):
    new.code()
    new.find()
    assert new.ask().headers["Location"] == "/setup/restore/now"
    with new.db() as conn:
        make_user(conn, "first")
    assert new.start() is False
    assert "isn't empty" in restoring.read(new.cfg.data_dir)["error"]
    assert new.value("SELECT username FROM users") == "first" and "recovery" not in new.typed.read_text(
        encoding="utf-8"
    )


def test_keys_are_only_taken_where_nobody_can_listen(old, tmp_path):
    open_ = Server(tmp_path / "open", old)
    open_.cfg.secure_cookies = False  # somebody turned it off, for a portal without https
    open_.app = create_app(open_.cfg)
    open_.browser = open_.visitor("http://sentry.example")
    open_.code()
    page = _text(open_.browser.get("/setup/restore/"))
    assert "Open this page over https first" in page and "<input" not in page.split("<h1>")[1]
    assert open_.browser.post("/setup/restore/", data=FORM | {"secret": "x" * 9}).headers["Location"] == PAGES[0]
    assert not open_.typed.exists()
    open_.browser = open_.visitor("http://localhost:8000")  # on the server itself
    open_.code()
    assert "Find my backups" in _text(open_.browser.get("/setup/restore/"))


# -- What's typed -----------------------------------------------------------------------------------------------------


def test_the_keys_are_only_ever_kept_sealed_and_go_when_its_done(new, old):
    def everywhere():
        return b"".join(p.read_bytes() for p in new.cfg.data_dir.rglob("*") if p.is_file())

    new.code()
    page = new.find()
    assert "storage-secret" not in page and b"storage-secret" not in everywhere()
    answer = new.ask("broke_in")
    assert old.recovery.encode() not in everywhere() and old.recovery not in _text(answer)
    typed = json.loads(new.typed.read_text(encoding="utf-8"))
    assert tenant_keys.is_sealed(typed["secret"]) and tenant_keys.is_sealed(typed["recovery"])
    with pytest.raises(restoring.Problem):  # the portal can't open them again...
        new_server._open(Vault(new.cfg.encryption_keys), typed, "recovery")
    with pytest.raises(restoring.Problem):  # ...nor is a key sent to storage somebody put in its place
        new_server._open(new.vault, typed | {"endpoint": "https://theirs.example"}, "secret")
    new.start()
    assert not new.typed.exists() and not (new.cfg.data_dir / "setup-token").exists()
    new.start()
    assert old.recovery.encode() not in everywhere() and b"storage-secret" not in everywhere()


def test_what_was_typed_is_forgotten_after_an_hour_or_once_there_is_an_admin(new, monkeypatch):
    new.code()
    ctx = type("Ctx", (), {"cfg": new.own})
    with new.db() as ctx.conn:
        new.find()
        new_server._forget_old(ctx)
        assert new.typed.exists()
        found = json.loads(new.typed.read_text(encoding="utf-8"))
        new.typed.write_text(json.dumps(found | {"at": "2026-01-01T00:00:00Z"}), encoding="utf-8")
        assert new.browser.get("/setup/restore/copies").headers["Location"] == "/setup/restore/"
        new_server._forget_old(ctx)
        assert not new.typed.exists()
        new.find()
        make_user(ctx.conn, "first")
        new_server._forget_old(ctx)
        assert not new.typed.exists()


@pytest.mark.parametrize(
    "changes, says",
    [
        ({"endpoint": "http://storage.example"}, "starts with https"),
        ({"bucket": "Not A Bucket"}, "isn't a bucket name"),
        ({"check": "nope"}, "isn't a signature check"),
        ({"secret": "wrong"}, "refused the secret key"),
        ({"bucket": "another"}, "no bucket with that name"),
    ],
)
def test_wrong_storage_is_said_and_the_secret_never_sent_back(new, changes, says):
    new.code()
    page = new.find(**changes)
    assert says in page and "storage-secret" not in page


@pytest.mark.parametrize(
    "changes, says",
    [
        ({"recovery": "nope"}, "isn't a whole recovery key"),
        ({"recovery": "ANOTHER"}, "doesn't open this copy"),
        ({"copy": "9"}, "Choose a copy"),
        ({"why": "undo"}, "say what happened"),
        ({"why": ""}, "say what happened"),
    ],
)
def test_a_wrong_answer_starts_nothing(new, changes, says):
    new.code()
    new.find()
    changes = {k: cloud_backups.new_identity()[0] if v == "ANOTHER" else v for k, v in changes.items()}
    assert new.ask(**changes).headers["Location"] == "/setup/restore/copies"
    assert says in _text(new.browser.get("/setup/restore/copies"))
    assert not restoring.busy(new.cfg.data_dir) and "recovery" not in json.loads(new.typed.read_text(encoding="utf-8"))


# -- Which copies -----------------------------------------------------------------------------------------------------


def test_copies_somebody_else_put_there_are_left_out_and_unchecked_ones_ask(new, old):
    forged = backup_signing.Signer([backup_signing.new_key()]).public
    new.code()
    page = new.find(check=forged)
    assert "None of the 2 copies there fit your signature check" in page and "Which copy?" not in page
    assert "may be somebody else's" in page and "empty" not in page  # not the way round it
    page = new.find(check="")
    assert "Nothing shows that these copies came from your server" in page and "in the storage since" in page
    assert new.ask().headers["Location"] == "/setup/restore/copies"
    assert "can't be checked" in _text(new.browser.get("/setup/restore/copies"))
    assert new.ask(unchecked="1").headers["Location"] == "/setup/restore/now"
    assert new.start() is True


def test_the_worker_checks_the_copy_again_whatever_the_portal_says_of_it(new, old):
    """The portal only says which file. One that isn't signed as the check says is refused, also when it was changed
    in between, or when the portal says that somebody ticked it."""
    new.code()
    new.find()
    _, result = _looked(new)
    copy = result["copies"][0]
    manifest = next(v for v in old.storage.objects[copy["key"]] if v["id"] == copy["version"])
    manifest["data"] = manifest["data"].replace(b'"db_version"', b'"db_versiom"')
    with new.db() as conn:
        _asks_behind_the_portal(new, conn)
    found = restoring.read(new.cfg.data_dir)
    found["new_server"]["unchecked"] = True
    (new.cfg.data_dir / restoring.FILE).write_text(json.dumps(found), encoding="utf-8")
    assert new.start() is False
    assert "can't be checked" in restoring.read(new.cfg.data_dir)["error"]
    assert new.value("SELECT COUNT(*) FROM users") == 0


def _looked(new):
    with new.db() as conn:
        return new_server.looked(conn, new_server.read(new.cfg))


def test_a_copy_stored_long_after_its_date_is_pointed_out(new, old):
    """Whoever took over the old server can sign a copy with any date, and can't store it in the past."""
    new.code()
    assert "Stored long after" not in new.find()
    for versions in old.storage.objects.values():
        for v in versions:
            v["at"] += timedelta(days=5)
    page = new.find()
    assert page.count("Stored long after it says it was made") == 2 and "in the storage since" in page


# -- What comes back --------------------------------------------------------------------------------------------------


def test_an_alert_held_on_the_old_server_isnt_held_on_the_new_one(new, old, two_tenants):
    old.db.execute("INSERT INTO held_run_alerts VALUES (?, 'mailboxes', 0, ?)", (two_tenants[0], utcnow()))
    old.night(2)
    assert new.restore()["state"] == "done"
    assert new.value("SELECT COUNT(*) FROM held_run_alerts") == 0


def test_after_a_loss_everything_is_back_and_people_sign_in_as_they_did(new, old, cfg):
    own_keys = copying.deepcopy(new.cfg.encryption_keys)
    outcome = new.restore()
    assert outcome["state"] == "done" and not outcome["reset"], outcome
    names = "SELECT group_concat(name) FROM (SELECT name FROM tenants ORDER BY id)"
    assert new.value(names) == old.db.execute(names).fetchone()[0]
    assert (new.cfg.data_dir / "events" / "signins" / "2026-11.db").exists()
    # The browser that asked is told where to go, and signs in like anyone else.
    assert new.browser.get("/setup/restore/now").headers["Location"].startswith("/login?next=")
    assert "Sign in as you did on the old server" in _text(new.browser.get("/login"))
    assert new.browser.get("/setup").headers["Location"] == "/login"
    login(new.browser, "boss")
    page = _text(new.browser.get("/admin/backups/restored"))
    assert "Test app and Shared app have new ones" in page and "Enter the storage key again" in page
    assert "It can't say who has left" in page and "Nobody can see or do more" not in page
    assert gate.holding(new.cfg.data_dir)
    # It can't know who was left out of domain lookups since, so nobody is asked until this page is finished.
    assert "They're on, as in the copy" in page and "Domain registries aren't asked anything until then" in page
    with closing(connect(new.cfg.db_path)) as conn:
        assert domain_lookups.enabled(conn) and not any(
            domain_lookups.asks(conn, t["id"]) for t in conn.execute("SELECT id FROM tenants")
        )
    assert new.value("SELECT detail FROM audit_log WHERE action = 'backup_restored'").endswith("onto a new server")
    # Its own keys, and what the copy had under the old ones opens with them alone.
    vault = Vault(own_keys)
    assert vault.decrypt(new.value("SELECT value FROM settings WHERE key = 'smtp_password_enc'")) == "mailpass"
    assert vault.decrypt(new.value("SELECT totp_secret_enc FROM users WHERE username = 'boss'")) == "TOTPSECRET"
    assert json.loads(new.cfg.secrets_path.read_text(encoding="utf-8"))["encryption_keys"] == own_keys
    assert cfg.encryption_keys[0] not in new.cfg.secrets_path.read_text(encoding="utf-8")


@pytest.mark.parametrize("why", ["lost", "broke_in"])
def test_nothing_of_the_old_servers_is_trusted(new, old, why):
    new.restore(why)
    assert new.value("SELECT COUNT(*) FROM sessions") == 0
    assert new.value("SELECT COUNT(*) FROM api_tokens WHERE revoked_at IS NULL") == 0
    assert new.value("SELECT COUNT(*) FROM own_app_addresses") == 0
    limit = f"SELECT value FROM settings WHERE key = '{next(iter(download_limits.KEYS))}'"
    assert int(new.value(limit)) == next(iter(download_limits.DEFAULTS.values()))  # not "off"
    with new.db() as conn:
        assert own_app.restored_at(conn) is not None
        app = conn.execute("SELECT * FROM app_connections WHERE name = 'Shared app'").fetchone()
        assert app["thumbprint"] != old.thumbprint and app["old_thumbprint"] == old.thumbprint
        assert "PRIVATE KEY" in tenant_keys.private_key(new.vault, app)
        # Its copies go to a folder of their own, once somebody has entered the storage key again.
        d = cloud_backups.destination(conn)
        assert d["folder"] != cloud_backups.destination(old.db)["folder"] and d["bucket"] == "backups"
        assert "Enter it again on Settings" in cloud_backups.check(conn, new.own, new.vault)["error"]
        conn.execute("DELETE FROM tasks")
        assert portal_alerts.look(conn, datetime.now(UTC)) is not None


UNCHECKED = {"why": "lost", "check": "", "unchecked": "1"}  # nobody can say who made the copy


def _mallory(old):
    user = make_user(old.db, "mallory")
    old.db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (KEPT, user))


@pytest.mark.parametrize("why", ["lost", "broke_in"])
@pytest.mark.parametrize("planted", [ON_USERS, IGNORED], ids=["puts_back", "ignored"])
def test_what_somebody_left_in_the_old_database_doesnt_come_along(new, old, planted, why):
    _mallory(old)
    old.db.execute(planted)
    old.night(2)
    assert new.restore(why)["state"] == "done"
    assert new.value("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND sql = ?", planted) == 0
    if why == "lost":
        return
    assert new.value("SELECT password_hash FROM users WHERE username = 'mallory'") == sso.NO_PASSWORD
    assert "Which Administrator are you?" in _text(new.browser.get("/setup/restore/now"))


def test_a_copy_with_a_changed_table_is_refused(new, old):
    old.db.execute("ALTER TABLE users ADD COLUMN theirs TEXT")
    old.night(2)
    new.code()
    new.find()
    new.ask("broke_in")
    assert new.start() is False
    assert "Choose another copy" in restoring.read(new.cfg.data_dir)["error"]
    assert new.value("SELECT COUNT(*) FROM users") == 0


def test_a_copy_nobody_can_check_resets_every_sign_in_whatever_was_said(new, old):
    _mallory(old)  # an Administrator somebody put in a copy of their own
    old.night(2)
    outcome = new.restore(**UNCHECKED)
    assert outcome["why"] == "lost" and outcome["reset"] is True
    stranger = new.visitor()
    login(stranger, "mallory", KNOWN)
    assert stranger.get("/admin/users").status_code == 302
    boss = new.value("SELECT id FROM users WHERE username = 'boss'")
    assert new.browser.post("/setup/restore/now", data={"user": boss}).headers["Location"] == "/login/new-password"
    chosen = {"password": "a wholly new passphrase", "confirm": "a wholly new passphrase"}
    new.browser.post("/login/new-password", data=chosen)
    page = _text(new.browser.get("/admin/backups/restored"))
    assert "Every password and two-step sign-in was reset" in page and "broke in" not in page


@pytest.mark.parametrize("how, on", [({"why": "broke_in"}, False), (UNCHECKED, False), ({"why": "lost"}, True)])
def test_microsoft_sign_in_waits_for_an_administrator_unless_the_copy_is_trusted(new, old, how, on):
    theirs = {"sso_enabled": "1", "sso_clients": "1", "sso_multi_tenant": "1", "sso_tenant": "a-tenant-of-theirs"}
    sso.save(old.db, theirs | {"sso_client_id": "x", "sso_thumbprint": "x", "sso_key_enc": old.portal.encrypt("k")})
    old.night(2)
    outcome = new.restore(**how)
    with new.db() as conn:
        s = sso.settings(conn)
    assert (sso.enabled(s), sso.clients_enabled(s), s["sso_tenant"]) == (on, on, "a-tenant-of-theirs")
    assert bool(outcome["said"].get("microsoft")) is not on
    if not on:
        boss = new.value("SELECT id FROM users WHERE username = 'boss'")
        new.browser.post("/setup/restore/now", data={"user": boss})
        chosen = {"password": "a wholly new passphrase", "confirm": "a wholly new passphrase"}
        new.browser.post("/login/new-password", data=chosen)
        page = _text(new.browser.get("/admin/backups/restored"))
        assert "Check that the tenant and the app are yours" in page


@pytest.mark.parametrize("how", [{"why": "broke_in"}, UNCHECKED, {"why": "lost"}])
def test_copies_only_go_on_to_storage_with_the_recovery_key_that_was_typed(new, old, how):
    theirs = cloud_backups.new_identity()[1]
    old.db.execute("UPDATE backup_destinations SET recovery_public = ?", (theirs,))
    night(old.own, old.db, 2)  # the database says so, and the copy still opens with ours
    old.db.execute("UPDATE backup_destinations SET recovery_public = ?", (old.public,))
    old.minute()
    outcome = new.restore(**how)
    assert outcome["said"]["storage"] == {"bucket": "backups", "dropped": True}
    with new.db() as conn:
        assert cloud_backups.destination(conn) is None
        assert conn.execute("SELECT 1 FROM settings WHERE key = ?", (cloud_backups.WAS,)).fetchone() is None
    if not outcome["reset"]:
        login(new.browser, "boss")
        assert "encrypted to another recovery key" in _text(new.browser.get("/admin/backups/restored"))


def test_after_a_loss_with_the_old_workers_keys_it_goes_on_where_it_stopped(old, tmp_path):
    home = tmp_path / "same-keys"
    (home / "tenant-keys").mkdir(parents=True)
    (home / "tenant-keys" / tenant_keys.FILE_NAME).write_bytes(old.own.tenant_keys_file.read_bytes())
    new = Server(home, old)
    outcome = new.restore()
    assert outcome["said"]["certificates"] == [] and outcome["said"]["storage"]["old_folder"] is None
    with new.db() as conn:
        assert (
            conn.execute("SELECT thumbprint FROM app_connections WHERE name = 'Shared app'").fetchone()[0]
            == old.thumbprint
        )
        assert cloud_backups.destination(conn)["folder"] == cloud_backups.destination(old.db)["folder"]
        assert cloud_backups.check(conn, new.own, new.vault)["ok"]


# -- After a break-in --------------------------------------------------------------------------------------------------


def test_after_a_break_in_only_the_browser_that_asked_says_which_administrator_it_is(new, old):
    outcome = new.restore("broke_in")
    assert outcome["reset"] is True and "every_sign_in_reset" in _actions(new)
    for stranger in (new.visitor(),):
        assert stranger.get("/setup/restore/now").headers["Location"] == "/login"
        assert stranger.post("/setup/restore/now", data={"user": "1"}).headers["Location"] == "/login"
        login(stranger, "boss")  # the old password opens nothing
        assert stranger.get("/admin/users").status_code == 302
        assert stranger.get("/login/new-password").headers["Location"] == "/login"
    page = _text(new.browser.get("/setup/restore/now"))
    assert "Which Administrator are you?" in page and "<strong>boss</strong>" in page and "other" not in page
    boss, other = (new.value("SELECT id FROM users WHERE username = ?", n) for n in ("boss", "other"))
    assert "Which Administrator" in _text(new.browser.post("/setup/restore/now", data={"user": other}))
    answer = new.browser.post("/setup/restore/now", data={"user": boss})
    assert answer.headers["Location"] == "/login/new-password"
    chosen = {"password": "a wholly new passphrase", "confirm": "a wholly new passphrase"}
    assert new.browser.post("/login/new-password", data=chosen).headers["Location"] == "/admin/backups/restored"
    assert "Replace every key" in _text(new.browser.get("/admin/backups/restored"))
    # Once. From then on the password is the only way in.
    new.browser.get("/logout")
    new.browser.post("/logout")
    assert new.browser.get("/setup/restore/now").headers["Location"].startswith("/login")
    new.browser.post("/setup/restore/now", data={"user": boss})
    assert new.value("SELECT must_change_password FROM users WHERE id = ?", boss) == 0


def _actions(new):
    with new.db() as conn:
        return [r[0] for r in conn.execute("SELECT action FROM audit_log ORDER BY id")]


def test_the_browser_that_asked_has_an_hour(new):
    new.restore("broke_in")
    file = new.cfg.data_dir / restoring.FILE
    found = json.loads(file.read_text(encoding="utf-8"))
    file.write_text(json.dumps(found | {"finished_at": "2026-01-01T00:00:00Z"}), encoding="utf-8")
    assert new.browser.get("/setup/restore/now").headers["Location"] == "/login"


def test_with_no_administrator_left_it_says_how_to_make_one(new, old):
    new.restore("broke_in")
    with new.db() as conn:
        conn.execute("UPDATE users SET disabled = 1")
    assert "create-admin" in _text(new.browser.get("/setup/restore/now"))


# -- When it goes wrong ------------------------------------------------------------------------------------------------


def test_everyone_sees_how_far_it_is_and_a_failure_leaves_the_server_empty(new, old):
    new.code()
    new.find()
    new.ask()
    page = _text(new.browser.get("/setup/restore/now"))
    assert "Restoring your backup" in page and "safety copy" not in page
    old.storage.down = True
    assert new.start() is False
    outcome = restoring.read(new.cfg.data_dir)
    assert outcome["state"] == "failed" and "Nothing was changed" in outcome["error"]
    assert not gate.closed(new.cfg.data_dir) and not gate.holding(new.cfg.data_dir)
    assert new.value("SELECT COUNT(*) FROM users") == 0
    assert new.browser.get("/setup/restore/now").headers["Location"] == "/setup/restore/copies"
    page = _text(new.browser.get("/setup/restore/copies"))
    assert "The restore didn't work" in page and "Which copy?" in page  # the storage doesn't have to be typed again
    old.storage.down = False
    new.ask()
    assert new.start() is True
    shut = new.browser.get("/setup/restore/now")
    assert shut.status_code == 503 and re.search(r'class="current"><div class="step-title">Start again', _text(shut))
    assert new.start() is False
    assert not list(backup_copies.folder(new.cfg).glob(".restore-*"))
