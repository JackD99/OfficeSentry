"""The certificate keys that sign in to clients open in the worker and nowhere else (tenant_keys.py): sealing,
the upgrade, tampering with the database, rotating, restoring, and starting again after losing the key file."""

import json
import re
import sqlite3
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import responses
import yaml
from cryptography.fernet import Fernet, InvalidToken

from officesentry import __main__ as cli
from officesentry import (
    backup_copies,
    backup_signing,
    backups,
    cert_lifecycle,
    store,
    system_health,
    tasks,
    tenant_keys,
)
from officesentry.certs import generate_certificate
from officesentry.config import load_config
from officesentry.crypto import Vault
from officesentry.db import connect, transaction
from officesentry.graph import GRAPH_ROOT
from officesentry.tenant_keys import TenantKeyError, TenantKeys
from officesentry.web import create_app
from officesentry.worker import default_graph_factory, housekeeping, run_worker
from tests.conftest import login, make_user
from tests.test_certificates import mock_sign_in

V2 = Path(__file__).resolve().parents[1]
CLIENT_ID = "11111111-2222-3333-4444-555555555555"
NEW_KEYS = SimpleNamespace(new=True, distrust_old_backups=False)  # rotate-keys --new


@pytest.fixture
def worker_cfg(cfg, tmp_path):
    """The worker's configuration: the portal's, and a key file of its own (not made yet)."""
    return replace(cfg, tenant_keys_file=tmp_path / "tenant-keys" / "tenant-keys.json")


def _start(conn, cfg) -> Vault:
    """What ``run_worker`` does with the keys on start."""
    vault = Vault(cfg.encryption_keys, tenant_keys.open_for_worker(conn, cfg))
    tenant_keys.seal_everything(conn, vault)
    return vault


def _pem(vault, db, connection_id, **kw) -> str:
    return tenant_keys.private_key(vault, store.get_connection(db, connection_id), **kw)


# -- Sealing ---------------------------------------------------------------------------------------


def test_only_the_private_key_opens_a_sealed_value():
    keys, other = TenantKeys([tenant_keys.new_key()]), TenantKeys([tenant_keys.new_key()])
    one, two = (tenant_keys.seal(keys.public, "a certificate key", "row 1") for _ in range(2))
    assert one != two and "certificate" not in one  # a new one-time key and nonce each time
    assert keys.open(one, "row 1") == keys.open(two, "row 1") == "a certificate key"
    with pytest.raises(TenantKeyError, match="isn't in the key file"):
        other.open(one, "row 1")
    with pytest.raises(TenantKeyError):  # says it's the other key's, but was sealed to this one
        other.open(one.replace(keys.ids[0], other.ids[0]), "row 1")


def test_a_sealed_value_only_opens_where_it_belongs_and_unchanged():
    keys = TenantKeys([tenant_keys.new_key()])
    sealed = keys.seal("a certificate key", "app_connections:1:AA")
    with pytest.raises(TenantKeyError, match="doesn't belong"):
        keys.open(sealed, "app_connections:2:AA")
    head, blob = sealed.rsplit(":", 1)
    for damaged in (f"{head}:{blob[:-8]}AAAAAAA=", f"{head}:{blob[:20]}", f"{head}:", f"{head}:not base64!"):
        with pytest.raises(TenantKeyError):
            keys.open(damaged, "app_connections:1:AA")


def test_keys_made_with_openssl_work():
    """The Kubernetes guide makes one with ``openssl rand -base64 32``: standard Base64, with + and /."""
    key = "+/" + "A" * 41 + "="
    keys = TenantKeys([key])
    assert keys.open(keys.seal("x", "y"), "y") == "x"


@pytest.mark.parametrize("bad", ["not json", "[]", "{}", '{"tenant_keys": []}', '{"tenant_keys": ["short"]}'])
def test_a_damaged_key_file_is_named_and_never_replaced(db, worker_cfg, bad):
    path = worker_cfg.tenant_keys_file
    path.parent.mkdir()
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(TenantKeyError, match="tenant-keys.json"):
        tenant_keys.open_for_worker(db, worker_cfg)
    assert path.read_text(encoding="utf-8") == bad


# -- Upgrading, and the portal afterwards ----------------------------------------------------------


def test_the_first_start_seals_what_the_portal_could_open(db, vault, worker_cfg, connection_id):
    before = _pem(vault, db, connection_id)
    waiting = cert_lifecycle.start(db, vault, connection_id, "admin").key_pem
    worker = _start(db, worker_cfg)
    path = worker_cfg.tenant_keys_file
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    c = store.get_connection(db, connection_id)
    assert tenant_keys.is_sealed(c["key_enc"]) and tenant_keys.is_sealed(c["next_key_enc"])
    assert _pem(worker, db, connection_id) == before and _pem(worker, db, connection_id, replacement=True) == waiting
    # The portal has the same encryption key as before, and it opens neither.
    for value in (c["key_enc"], c["next_key_enc"]):
        with pytest.raises((InvalidToken, ValueError)):
            vault.decrypt(value)
    with pytest.raises(TenantKeyError, match="Only the background worker"):
        _pem(vault, db, connection_id)
    # Starting again changes nothing.
    stored = tuple(store.get_connection(db, connection_id))
    _start(db, worker_cfg)
    assert tuple(store.get_connection(db, connection_id)) == stored


def test_no_readable_copy_is_left_in_the_database_file(db, cfg, vault, worker_cfg, connection_id):
    old = store.get_connection(db, connection_id)["key_enc"]
    files = [cfg.db_path, cfg.db_path.with_name(cfg.db_path.name + "-wal")]
    assert any(old[-60:].encode() in f.read_bytes() for f in files if f.exists())
    _start(db, worker_cfg)
    assert not any(old[-60:].encode() in f.read_bytes() for f in files if f.exists())


def test_the_write_ahead_log_is_emptied_once_nothing_is_reading(db, cfg, vault, worker_cfg, connection_id):
    old = store.get_connection(db, connection_id)["key_enc"][-60:].encode()
    wal = cfg.db_path.with_name(cfg.db_path.name + "-wal")
    reader = connect(cfg.db_path)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM settings").fetchone()
        worker = _start(db, worker_cfg)
        assert old in wal.read_bytes()  # SQLite can't, while someone reads the database as it was
        reader.execute("COMMIT")
    finally:
        reader.close()
    assert tenant_keys.seal_everything(db, worker) == 0  # the next minute's pass has nothing to seal
    assert old not in wal.read_bytes() and old not in cfg.db_path.read_bytes()
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] > 1000
    assert db.execute("SELECT 1 FROM settings WHERE key = ?", (tenant_keys.WIPE_SETTING,)).fetchone() is None


def test_one_value_nothing_opens_doesnt_stop_the_worker(db, vault, worker_cfg, connection_id, caplog):
    bad = store.create_connection(db, vault, "Damaged", generate_certificate("d"), client_id=CLIENT_ID)
    elsewhere = Vault([Fernet.generate_key().decode()]).encrypt("another install's")
    db.execute("UPDATE app_connections SET key_enc = ? WHERE id = ?", (elsewhere, bad))
    db.execute("UPDATE app_connections SET next_key_enc = 'not even that', next_thumbprint = 'AA' WHERE id = ?", (bad,))
    last = store.create_connection(db, vault, "Last", generate_certificate("l"), client_id=CLIENT_ID)
    worker = _start(db, worker_cfg)
    assert "PRIVATE KEY" in _pem(worker, db, connection_id) and "PRIVATE KEY" in _pem(worker, db, last)
    assert tenant_keys.counts(db)["with_portal"] == 2 and f"App connection {bad}" in caplog.text


def test_a_key_nothing_opens_is_reported_once(db, vault, worker_cfg, connection_id, caplog):
    db.execute("UPDATE app_connections SET key_enc = 'damaged' WHERE id = ?", (connection_id,))
    worker = _start(db, worker_cfg)
    tenant_keys.seal_everything(db, worker)
    assert caplog.text.count(f"App connection {connection_id}: Its certificate key can't be opened") == 1
    db.execute("UPDATE app_connections SET key_enc = 'damaged again' WHERE id = ?", (connection_id,))
    tenant_keys.seal_everything(db, worker)
    assert caplog.text.count(f"App connection {connection_id}: Its certificate key can't be opened") == 2


@pytest.mark.parametrize("problem", ["gone", "damaged", "locked"])
def test_a_problem_with_the_key_file_never_stops_scheduled_work(
    app, db, worker_cfg, connection_id, monkeypatch, caplog, problem
):
    worker = _start(db, worker_cfg)
    pem = _pem(worker, db, connection_id)
    if problem == "gone":
        worker_cfg.tenant_keys_file.unlink()
    elif problem == "damaged":
        worker_cfg.tenant_keys_file.write_text("{", encoding="utf-8")
    else:

        def locked(*_):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(tenant_keys, "reseal", locked)
    ran = []
    monkeypatch.setattr("officesentry.worker.schedule_tick", lambda *a: ran.append("collections") or 0)
    monkeypatch.setattr("officesentry.schedule.run_periodic", lambda *a: ran.append("emails"))
    housekeeping(app, db, worker, worker_cfg)
    assert ran == ["collections", "emails"] and "Couldn't check the certificate keys" in caplog.text
    assert _pem(worker, db, connection_id) == pem and not db.in_transaction  # and it can still sign in


def test_the_portal_makes_certificates_it_cant_open(client, db, vault, worker_cfg, connection_id):
    worker = _start(db, worker_cfg)
    make_user(db, "admin")
    login(client, "admin")
    client.post("/admin/connections", data={"name": "Another app"})
    client.post(f"/admin/connections/{connection_id}/replace")
    new = db.execute("SELECT * FROM app_connections WHERE name = 'Another app'").fetchone()
    assert tenant_keys.is_sealed(new["key_enc"]) and "PRIVATE KEY" in _pem(worker, db, new["id"])
    assert "PRIVATE KEY" in _pem(worker, db, connection_id, replacement=True)
    assert tenant_keys.counts(db)["with_portal"] == 0
    with pytest.raises(TenantKeyError):
        _pem(vault, db, new["id"])


def test_a_key_stored_before_the_worker_published_is_sealed_within_a_minute(app, db, vault, worker_cfg):
    worker = _start(db, worker_cfg)
    db.execute("DELETE FROM settings WHERE key = ?", (tenant_keys.PUBLIC_SETTING,))
    conn_id = store.create_connection(db, vault, "Early", generate_certificate("early"), client_id=CLIENT_ID)
    assert not tenant_keys.is_sealed(store.get_connection(db, conn_id)["key_enc"])
    housekeeping(app, db, worker, worker_cfg)
    assert tenant_keys.is_sealed(store.get_connection(db, conn_id)["key_enc"])


def test_replacing_a_certificate_end_to_end_with_sealed_keys(
    client, app, db, vault, worker_cfg, connection_id, two_tenants
):
    alpha, _ = two_tenants
    worker = _start(db, worker_cfg)
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"/admin/connections/{connection_id}/replace")
    new = store.get_connection(db, connection_id)["next_thumbprint"]
    client.post(f"/admin/connections/{connection_id}/replace/test", data={"tenant_ref": "alpha.onmicrosoft.com"})
    signed_in = []
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_sign_in(rsps, signed_in)
        rsps.get(f"{GRAPH_ROOT}/v1.0/organization", json={"value": [{"displayName": "Alpha Ltd"}]})
        tasks.drain(app, db, worker, worker_cfg)
        client.post(f"/admin/connections/{connection_id}/replace/switch")  # the portal moves the key, still sealed
        c = store.get_connection(db, connection_id)
        default_graph_factory(worker)(store.get_tenant(db, alpha), c).get("/organization")
    assert signed_in == [new, new] and c["thumbprint"] == new


# -- A portal someone else controls ----------------------------------------------------------------


def test_the_worker_never_seals_to_the_key_in_the_database(db, vault, worker_cfg, connection_id):
    """The portal can write ``settings``. A public key swapped there must not get the worker to seal to it."""
    theirs = TenantKeys([tenant_keys.new_key()])
    tenant_keys._set(db, tenant_keys.PUBLIC_SETTING, tenant_keys.base64.urlsafe_b64encode(theirs.public).decode())
    worker = _start(db, worker_cfg)
    assert tenant_keys.published(db) == worker.tenant_keys.public != theirs.public
    # Swapped while it runs: the next pass puts it right, and re-seals only with its own.
    before = store.get_connection(db, connection_id)["key_enc"]
    tenant_keys._set(db, tenant_keys.PUBLIC_SETTING, tenant_keys.base64.urlsafe_b64encode(theirs.public).decode())
    tenant_keys.seal_everything(db, worker)
    assert tenant_keys.published(db) == worker.tenant_keys.public
    assert store.get_connection(db, connection_id)["key_enc"] == before


def test_a_key_moved_to_another_connection_or_certificate_doesnt_open(db, vault, worker_cfg, connection_id):
    other = store.create_connection(db, vault, "Other", generate_certificate("other"), client_id=CLIENT_ID)
    worker = _start(db, worker_cfg)
    db.execute(
        "UPDATE app_connections SET key_enc = (SELECT key_enc FROM app_connections WHERE id = ?) WHERE id = ?",
        (connection_id, other),
    )
    with pytest.raises(TenantKeyError, match="doesn't belong"):
        _pem(worker, db, other)
    db.execute("UPDATE app_connections SET thumbprint = 'AB' WHERE id = ?", (connection_id,))
    with pytest.raises(TenantKeyError, match="doesn't belong"):
        _pem(worker, db, connection_id)


def test_a_key_changed_while_it_was_being_sealed_is_left_alone(db, vault, worker_cfg, connection_id, monkeypatch):
    cert_lifecycle.start(db, vault, connection_id, "admin")
    db.execute("UPDATE app_connections SET next_checked_at = 'x'")
    vault = Vault(worker_cfg.encryption_keys, tenant_keys.open_for_worker(db, worker_cfg))
    real = TenantKeys.seal

    def switched_meanwhile(self, plaintext, bound_to):
        if store.get_connection(db, connection_id)["next_thumbprint"]:
            cert_lifecycle.switch(db, connection_id, "admin")
        return real(self, plaintext, bound_to)

    monkeypatch.setattr(TenantKeys, "seal", switched_meanwhile)
    # Without the write lock ``reseal`` takes, which keeps this from happening at all.
    tenant_keys._reseal(db, vault, vault.tenant_keys)
    c = store.get_connection(db, connection_id)
    assert c["next_key_enc"] is None and "PRIVATE KEY" in _pem(vault, db, connection_id)
    # Without the write lock ``reseal`` takes, which keeps this from happening at all.
    tenant_keys._reseal(db, vault, vault.tenant_keys)  # the next pass seals the one that moved
    assert tenant_keys.is_sealed(store.get_connection(db, connection_id)["key_enc"])


# -- Without a key file, or with the wrong one -----------------------------------------------------


def test_without_a_key_file_nothing_is_sealed(db, cfg, vault, connection_id):
    assert _start(db, cfg).tenant_keys is None
    assert tenant_keys.published(db) is None
    new = store.create_connection(db, vault, "New", generate_certificate("new"), client_id=CLIENT_ID)
    for conn_id in (connection_id, new):
        assert "PRIVATE KEY" in _pem(vault, db, conn_id)


def test_a_worker_that_never_sealed_stops_the_portal_sealing(db, cfg, vault, worker_cfg):
    """The key file set up, then taken away before anything was sealed: the portal mustn't seal to it."""
    _start(db, worker_cfg)
    _start(db, cfg)
    assert tenant_keys.published(db) is None


@pytest.mark.parametrize("gone", ["the file", "the setting", "the right key"])
def test_the_worker_wont_start_without_the_key_it_needs(
    db, cfg, vault, worker_cfg, connection_id, monkeypatch, caplog, gone
):
    named = _start(db, worker_cfg).tenant_keys.ids[0]
    path = worker_cfg.tenant_keys_file
    path.unlink()
    if gone == "the right key":
        tenant_keys.write_file(path, [tenant_keys.new_key()])
    monkeypatch.setattr(cli.logs, "setup", lambda *a: None)
    with pytest.raises(SystemExit) as stopped:
        cli.cmd_worker(SimpleNamespace(once=True), cfg if gone == "the setting" else worker_cfg)
    assert stopped.value.code == 1
    assert named in caplog.text and "Put back the tenant-keys.json" in caplog.text
    if gone == "the file":
        assert not path.exists()  # not hidden behind a new one
    assert "PRIVATE KEY" not in caplog.text


def test_the_worker_runs_with_its_key_file(db, vault, worker_cfg, connection_id):
    run_worker(worker_cfg, once=True)
    assert tenant_keys.is_sealed(store.get_connection(db, connection_id)["key_enc"])


# -- rotate-keys -----------------------------------------------------------------------------------


def _with_secrets_file(cfg):
    from officesentry.config import write_private

    write_private(
        cfg.secrets_path, json.dumps({"secret_key": cfg.secret_key, "encryption_keys": list(cfg.encryption_keys)})
    )


def test_new_worker_keys_can_leave_the_backups_the_old_one_signed_off_the_list(
    db, vault, connection_id, worker_cfg, capsys
):
    _with_secrets_file(worker_cfg)
    _start(db, worker_cfg)
    made, _ = backup_copies.make(db, worker_cfg, "asked")
    cli.cmd_rotate_keys(NEW_KEYS, worker_cfg)  # they stay unless they're said to go
    assert "Make a new one now" not in capsys.readouterr().out
    assert [c["name"] for c in backup_copies.look(db, worker_cfg)["copies"]] == [made.name]
    cli.cmd_rotate_keys(SimpleNamespace(new=True, distrust_old_backups=True), worker_cfg)
    assert "Make a new one now" in capsys.readouterr().out
    assert backup_copies.look(db, worker_cfg)["copies"] == [] and made.exists()


@pytest.mark.parametrize(
    "where", ["no key in the file", "key from the environment", "all from the environment", "portal"]
)
def test_backups_are_distrusted_whatever_the_signing_key_is_and_it_says_when_they_arent(
    db, vault, connection_id, worker_cfg, cfg, monkeypatch, capsys, where
):
    _with_secrets_file(worker_cfg)
    _start(db, worker_cfg)
    backup_copies.make(db, worker_cfg, "asked")
    args = SimpleNamespace(new=True, distrust_old_backups=True)
    if where == "no key in the file":  # put back from before the first signed backup
        stored = json.loads(worker_cfg.tenant_keys_file.read_text(encoding="utf-8"))
        del stored[backup_signing.ENTRY]
        worker_cfg.tenant_keys_file.write_text(json.dumps(stored), encoding="utf-8")
    elif where != "portal":
        worker_cfg = replace(worker_cfg, backup_signing_keys=[backup_signing.new_key()])  # the stolen one is gone
    if where == "all from the environment":
        monkeypatch.setenv("OFFICESENTRY_ENCRYPTION_KEYS", ",".join(cfg.encryption_keys))
        with pytest.raises(SystemExit, match="environment variables"):
            cli.cmd_rotate_keys(args, worker_cfg)
    else:
        cli.cmd_rotate_keys(args, cfg if where == "portal" else worker_cfg)
    said = capsys.readouterr().out
    listed = backup_copies.look(db, worker_cfg)["copies"]
    if where == "portal":
        assert "The old backups still count" in said and len(listed) == 1
    else:
        assert "Make a new one now" in said and listed == []
        assert ("OFFICESENTRY_BACKUP_SIGNING_KEY" in said) is (where != "no key in the file")


def test_rotating_in_the_worker_changes_both_keys_and_a_running_worker_follows(
    db, vault, worker_cfg, connection_id, capsys
):
    _with_secrets_file(worker_cfg)
    running = _start(db, worker_cfg)
    pem, old = _pem(running, db, connection_id), running.tenant_keys.ids[0]
    db.execute("INSERT INTO settings (key, value) VALUES ('smtp_password_enc', ?)", (vault.encrypt("pw"),))
    cli.cmd_rotate_keys(NEW_KEYS, worker_cfg)
    said = capsys.readouterr().out
    [key] = json.loads(worker_cfg.tenant_keys_file.read_text(encoding="utf-8"))["tenant_keys"]
    now = TenantKeys([key])
    assert now.ids[0] != old and tenant_keys.counts(db)["sealed"] == {now.ids[0]: 1}
    assert tenant_keys.published(db) == now.public and now.ids[0] in said and key not in said
    assert _pem(running, db, connection_id) == pem  # it read the file again by itself
    new_vault = Vault(json.loads(worker_cfg.secrets_path.read_text(encoding="utf-8"))["encryption_keys"])
    stored = db.execute("SELECT value FROM settings WHERE key = 'smtp_password_enc'").fetchone()[0]
    assert new_vault.decrypt(stored) == "pw"


def test_a_rotation_whose_worker_step_fails_still_records_the_rest(db, worker_cfg, connection_id, capsys):
    _with_secrets_file(worker_cfg)
    _start(db, worker_cfg)
    worker_cfg.tenant_keys_file.write_text("{", encoding="utf-8")
    with pytest.raises(SystemExit, match="certificate key file"):
        cli.cmd_rotate_keys(NEW_KEYS, worker_cfg)
    assert "New keys written to" in capsys.readouterr().out
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'keys_rotated'").fetchone()[0] == 1


def test_rotating_never_seals_to_the_published_key(db, worker_cfg, connection_id):
    _with_secrets_file(worker_cfg)
    _start(db, worker_cfg)
    theirs = TenantKeys([tenant_keys.new_key()])
    tenant_keys._set(db, tenant_keys.PUBLIC_SETTING, tenant_keys.base64.urlsafe_b64encode(theirs.public).decode())
    cli.cmd_rotate_keys(NEW_KEYS, worker_cfg)
    mine = tenant_keys.read(worker_cfg)
    assert tenant_keys.counts(db)["sealed"] == {mine.ids[0]: 1} and tenant_keys.published(db) == mine.public


def test_rotating_in_the_portals_container_leaves_the_workers_key_and_says_so(
    db, cfg, worker_cfg, connection_id, capsys
):
    _with_secrets_file(cfg)
    running = _start(db, worker_cfg)
    before = store.get_connection(db, connection_id)["key_enc"]
    cli.cmd_rotate_keys(NEW_KEYS, cfg)
    assert store.get_connection(db, connection_id)["key_enc"] == before
    assert "docker compose exec worker" in capsys.readouterr().out
    assert "PRIVATE KEY" in _pem(running, db, connection_id)


@pytest.mark.parametrize("cut", ["while sealing", "before the old key goes"])
def test_a_rotation_cut_short_leaves_every_key_openable(db, worker_cfg, connection_id, monkeypatch, cut):
    _with_secrets_file(worker_cfg)
    pem = _pem(_start(db, worker_cfg), db, connection_id)
    calls = []

    def crash(*args):
        calls.append(args)
        if cut == "before the old key goes" and len(calls) == 1:
            return []  # rotate-keys' own look before it starts
        raise KeyboardInterrupt

    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(tenant_keys, "_reseal" if cut == "while sealing" else "missing", crash)
        cli.cmd_rotate_keys(NEW_KEYS, worker_cfg)
    again = Vault([Fernet.generate_key().decode()], tenant_keys.read(worker_cfg))
    assert len(again.tenant_keys.ids) == 2 and _pem(again, db, connection_id) == pem


def test_a_certificate_is_never_stored_under_a_key_being_dropped(db, cfg, vault, worker_cfg, connection_id):
    """The portal reads the published key and stores what it sealed in one write transaction, and so do the
    worker's pass and rotate-keys: each sees all of the others' work or none."""
    _with_secrets_file(worker_cfg)
    running = _start(db, worker_cfg)
    seen = []
    real = tenant_keys.published

    def published(conn):
        seen.append(conn.in_transaction)
        return real(conn)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(tenant_keys, "published", published)
        cert_lifecycle.start(db, vault, connection_id, "admin")
        store.create_connection(db, vault, "Another", generate_certificate("a"), client_id=CLIENT_ID)
    assert seen == [True, True]

    # rotate-keys has the write lock: the running worker's pass waits, then uses the new file.
    other = connect(cfg.db_path)
    try:
        with transaction(db):
            fresh = tenant_keys.new_key()
            tenant_keys.write_file(worker_cfg.tenant_keys_file, [fresh, *running.tenant_keys.stored()])
            other.execute("PRAGMA busy_timeout = 50")
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                tenant_keys.seal_everything(other, running)
        tenant_keys.seal_everything(other, running)
        assert tenant_keys.published(db) == TenantKeys([fresh]).public
        assert tenant_keys.missing(db, TenantKeys([fresh])) == []
    finally:
        other.close()


def test_keys_from_the_environment(db, worker_cfg, connection_id, monkeypatch, tmp_path):
    """Kubernetes: the worker's keys in a Secret, a new one put first to rotate."""
    first, second = tenant_keys.new_key(), tenant_keys.new_key()
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS", first)
    env = load_config(data_dir=tmp_path / "other")
    assert env.tenant_keys == [first] and first not in repr(env)
    worker_cfg.tenant_keys_file, worker_cfg.tenant_keys = None, [first]
    pem = _pem(_start(db, worker_cfg), db, connection_id)
    worker_cfg.tenant_keys = [second, first]
    assert _pem(_start(db, worker_cfg), db, connection_id) == pem
    assert tenant_keys.counts(db)["sealed"] == {TenantKeys([second]).ids[0]: 1}


# -- Backups, and a key file that's gone -----------------------------------------------------------


def test_a_backup_says_which_key_it_needs(db, cfg, worker_cfg, connection_id, tmp_path, capsys, monkeypatch):
    named = _start(db, worker_cfg).tenant_keys.ids[0]
    saved = tmp_path / "copy.db"
    db.execute("VACUUM INTO ?", (str(saved),))
    assert "open with this worker's key" in backups.inspect(saved, worker_cfg)["keys_note"]
    elsewhere = backups.inspect(saved, cfg)["keys_note"]
    assert named in elsewhere and "tenant-keys.json" in elsewhere
    tenant_keys.write_file(worker_cfg.tenant_keys_file, [tenant_keys.new_key()])
    assert "isn't the one here" in backups.inspect(saved, worker_cfg)["keys_note"]
    cli.cmd_check_backup(SimpleNamespace(file=str(saved), record=False, history=None), worker_cfg)
    assert named in capsys.readouterr().out


def test_starting_again_after_losing_the_key_file(db, vault, worker_cfg, connection_id, capsys):
    cert_lifecycle.start(db, vault, connection_id, "admin")
    _start(db, worker_cfg)
    old = store.get_connection(db, connection_id)
    run = SimpleNamespace(lost=True, yes=True)
    with pytest.raises(SystemExit, match="Nothing is lost"):
        cli.cmd_tenant_keys(run, worker_cfg)
    worker_cfg.tenant_keys_file.unlink()
    with pytest.raises(SystemExit, match="Nothing was changed"):  # says what it would do first
        cli.cmd_tenant_keys(SimpleNamespace(lost=True, yes=False), worker_cfg)
    assert tuple(store.get_connection(db, connection_id)) == tuple(old)

    cli.cmd_tenant_keys(run, worker_cfg)
    assert "Test app" in capsys.readouterr().out
    c = store.get_connection(db, connection_id)
    assert c["client_id"] == old["client_id"] and c["thumbprint"] not in (old["thumbprint"], old["next_thumbprint"])
    assert c["old_thumbprint"] == old["thumbprint"] and c["next_thumbprint"] is None and c["next_key_enc"] is None
    assert "PRIVATE KEY" in _pem(_start(db, worker_cfg), db, connection_id)  # and the worker starts


# -- What the portal says about it, and the files it's deployed with -------------------------------


def test_system_status_warns_until_the_worker_has_its_own_key(db, cfg, vault, worker_cfg, connection_id, tmp_path):
    def check():
        return system_health.assess(db, cfg, only=("certificates",)).check("certificates")

    assert check().status == "ok"  # no volume of its own for the keys: nothing to keep apart (Windows, development)
    cfg.secrets_file = tmp_path / "keys" / "secrets.json"
    assert check().status == "warn" and "docker-compose.yml" in check().fix
    _start(db, worker_cfg)
    assert check().status == "ok" and check().data["worker_only_keys"] is True


@pytest.mark.parametrize("how", ["keys", "file"])
def test_system_status_warns_when_the_portal_was_given_the_workers_keys(db, cfg, worker_cfg, connection_id, how):
    """.env goes to both containers, so a key put there reaches the portal."""

    def check():
        return system_health.assess(db, cfg, only=("certificates",)).check("certificates")

    _start(db, worker_cfg)
    given = replace(cfg, tenant_keys=[tenant_keys.new_key()]) if how == "keys" else worker_cfg
    create_app(given, portal=False)  # the worker draws emails with the same app, and should have them
    assert check().status == "ok"
    create_app(given)
    assert check().status == "warn" and "portal can see" in check().summary
    create_app(cfg)
    assert check().status == "ok"


def test_only_the_worker_is_given_its_keys():
    server = yaml.safe_load((V2 / "docker-compose.yml").read_text(encoding="utf-8"))
    stack = yaml.safe_load((V2 / "deploy" / "stack" / "compose.yaml").read_text(encoding="utf-8"))
    for file in (server, stack):
        assert "officesentry-tenant-keys" in file["volumes"]
        for name, service in file["services"].items():
            mounts = [v.rsplit(":", 1)[1] for v in service.get("volumes", []) if "tenant-keys" in v]
            settings = [k for k in service.get("environment", {}) if "TENANT_KEYS" in k]
            if name == "worker":
                assert mounts == ["/tenant-keys"] and "OFFICESENTRY_TENANT_KEYS_FILE" in settings
                assert service["environment"]["OFFICESENTRY_TENANT_KEYS_FILE"] == "/tenant-keys/tenant-keys.json"
            else:
                assert not mounts and not settings, name
        # The worker keeps everything else the portal is given.
        web, worker = file["services"]["web"], file["services"]["worker"]
        assert set(web["volumes"]) < set(worker["volumes"])
        assert web["environment"].items() < worker["environment"].items()
    # Neither file's shared .env may name it, since the portal reads that too.
    assert "TENANT_KEYS" not in (V2 / ".env.example").read_text(encoding="utf-8")

    pod = yaml.safe_load((V2 / "deploy" / "kubernetes" / "deployment.yaml").read_text(encoding="utf-8"))
    pod = pod["spec"]["template"]["spec"]
    given = {c["name"]: "officesentry-tenant-keys" in str(c) for c in pod["containers"]}
    assert given == {"web": False, "worker": True}
    # One container can't read another's environment or memory.
    assert pod["shareProcessNamespace"] is False
    # Nor its temporary files: the data folder is all they share.
    mounted = [{m["name"] for m in c["volumeMounts"]} for c in pod["containers"]]
    assert set.intersection(*mounted) == {"data"}


def test_nothing_the_portal_can_write_runs_in_the_worker():
    """Python runs ~/.local's start-up files, and other libraries read ~ for settings (.netrc, fonts.conf)."""
    dockerfile = (V2 / "Dockerfile").read_text(encoding="utf-8")
    env = dict(re.findall(r"\b([A-Z_]+)=(\S+)", " ".join(re.findall(r"^ENV (.*)$", dockerfile, re.MULTILINE))))
    assert env["HOME"] == "/nonexistent" and env["PYTHONNOUSERSITE"] == "1"
    assert "--home-dir /nonexistent" in dockerfile


def test_sealing_survives_the_callers_transaction(db, cfg, vault, worker_cfg):
    """The wizard stores a connection inside its own transaction."""
    worker = _start(db, worker_cfg)
    with transaction(db, immediate=True):
        conn_id = store.create_connection(db, vault, "Wizard", generate_certificate("w"), client_id=CLIENT_ID)
    other = connect(cfg.db_path)
    try:
        assert "PRIVATE KEY" in _pem(worker, other, conn_id)
    finally:
        other.close()
