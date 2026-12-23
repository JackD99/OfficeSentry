"""Restoring a backup never gives a client a number, or an activity history key, that another one had."""

from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import pytest

from officesentry import __main__ as cli
from officesentry import backups, cloud_log, download_limits, events, own_app, store
from officesentry import db as db_module
from officesentry.db import connect
from tests import graphdata as gd
from tests.test_events import NOW, _iso


@pytest.fixture(autouse=True)
def _setup(cfg, monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    monkeypatch.setattr(events, "clock", lambda: NOW)


@pytest.fixture
def opened():
    """The restored database, closed after the test."""
    conns = []

    def open_(cfg):
        conns.append(connect(cfg.db_path))
        return conns[-1]

    yield open_
    for conn in conns:
        conn.close()


def _back_up(cfg, name="copies"):
    return backups.backup(cfg.db_path, cfg.data_dir / name, 7)[0]


def _restore(cfg, copy, *more):
    cli.main(["restore", str(copy), *more])


def _signed_in(conn, tenant_id, who, days_ago=3):
    key = events.tenant_key(conn, tenant_id, create=True)
    row = gd._signin(1, _iso(NOW - timedelta(days=days_ago)), f"{who}@example.com", who, 0)
    events.add_signins(events.root(conn), key, [{**row, "id": f"si-{who}-{days_ago}"}])
    return key


def _people(conn, tenant_id):
    start, end = NOW - timedelta(days=30), NOW + timedelta(days=1)
    return {s["userPrincipalName"] for s in events.signins_between(conn, tenant_id, start, end)}


def _client(conn, name):
    return store.create_tenant(conn, name, f"{name.lower()}.example", None)


def test_a_client_added_after_a_restore_starts_with_no_history(cfg, db, opened):
    kept = _client(db, "Kept")
    _signed_in(db, kept, "kim")
    copy = _back_up(cfg)
    old = _client(db, "Old")
    was = _signed_in(db, old, "olga")
    _restore(cfg, copy)
    conn = opened(cfg)
    new = _client(conn, "New")
    assert new > old
    assert _signed_in(conn, new, "nina") > was
    assert _people(conn, new) == {"nina@example.com"} and _people(conn, kept) == {"kim@example.com"}


def test_clients_waiting_for_their_first_collection_keep_their_own_history(cfg, db, opened):
    """Nobody adds a client here: both are in the backup, and are collected in another order after it."""
    a, b = _client(db, "A"), _client(db, "B")
    copy = _back_up(cfg)
    _signed_in(db, a, "ann")
    _signed_in(db, b, "bob")
    _restore(cfg, copy)
    conn = opened(cfg)
    events.tenant_key(conn, b, create=True)
    events.tenant_key(conn, a, create=True)
    assert _people(conn, a) == _people(conn, b) == set()


def test_going_back_to_the_database_from_before_the_restore(cfg, db, opened):
    copy = _back_up(cfg)
    old = _client(db, "Old")
    _signed_in(db, old, "olga")
    _restore(cfg, copy)
    conn = opened(cfg)
    events.sweep(conn)  # the daily pass: nothing on disk says which keys were used any more
    _signed_in(conn, _client(conn, "New"), "nina")
    conn.close()
    before = next((cfg.data_dir / "backups").glob("pre-restore-*"))
    _restore(cfg, before)
    conn = opened(cfg)
    assert conn.execute("SELECT name FROM tenants WHERE id = ?", (old,)).fetchone()[0] == "Old"
    assert _people(conn, old) == set()


@pytest.mark.parametrize("how", ["damaged", "gone", "by hand"])
def test_when_the_replaced_database_cant_say(cfg, db, opened, how):
    """A damaged one, a server that lost it, and a file swapped without the command: the history itself says."""
    copy = _back_up(cfg)
    _signed_in(db, _client(db, "Old"), "olga")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if how == "damaged":
        size = cfg.db_path.stat().st_size
        with open(cfg.db_path, "r+b") as f:
            f.seek(4096)
            f.write(b"\xff" * (size - 4096))
        _restore(cfg, copy)
    else:
        db.close()
        for left in cfg.data_dir.glob(cfg.db_path.name + "*"):
            left.unlink()
        if how == "gone":
            _restore(cfg, copy)
        else:
            with backups._unpacked(copy, cfg.data_dir) as plain:
                cfg.db_path.write_bytes(plain.read_bytes())
    conn = opened(cfg)
    new = _client(conn, "New")
    _signed_in(conn, new, "nina")
    assert _people(conn, new) == {"nina@example.com"}


def test_a_damaged_month_doesnt_stop_a_new_clients_history(cfg, db):
    _signed_in(db, _client(db, "Old"), "olga")
    (events.root(db) / "signins" / "2026-01.db").write_bytes(b"not a database" * 500)
    new = _client(db, "New")
    _signed_in(db, new, "nina")
    assert _people(db, new) == {"nina@example.com"}


def test_the_daily_sweep_leaves_a_client_whose_history_starts_meanwhile(cfg, db, monkeypatch):
    old = _client(db, "Old")
    _signed_in(db, old, "olga")
    new, months, done = _client(db, "New"), events.months, SimpleNamespace(yet=False)

    def as_it_looks(base, name):
        if not done.yet:
            done.yet = True
            _signed_in(db, new, "nina")
        return months(base, name)

    monkeypatch.setattr(events, "months", as_it_looks)
    events.sweep(db)
    monkeypatch.undo()
    monkeypatch.setattr(events, "clock", lambda: NOW)
    assert _people(db, new) == {"nina@example.com"}


@pytest.mark.parametrize("before", [10, 30])
def test_a_backup_from_before_the_activity_history(cfg, db, opened, monkeypatch, tmp_path, before):
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] < before])
    copy = tmp_path / "old.db"
    with closing(connect(copy)) as conn:
        db_module.migrate(conn)
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    old = _client(db, "Old")
    was = _signed_in(db, old, "olga")
    _restore(cfg, copy)
    conn = opened(cfg)
    db_module.migrate(conn)
    events.sweep(conn)
    new = _client(conn, "New")
    assert new > old and _signed_in(conn, new, "nina") > was
    assert _people(conn, new) == {"nina@example.com"}


def test_a_restore_on_a_new_server_doesnt_trust_the_old_ones_address(cfg, db, opened):
    """The old one may be broken into and still running (``own_app``)."""
    db.execute("INSERT INTO own_app_addresses VALUES ('203.0.113.10', 'x', 'x', 'x', 'x', 'boss')")
    db.execute("INSERT INTO own_app_tokens VALUES ('token', 'x')")
    copy = _back_up(cfg)
    _restore(cfg, copy)
    conn = opened(cfg)
    for table in ("own_app_addresses", "own_app_tokens"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert own_app.restored_at(conn)  # so each client's sign-ins are read again


def test_the_download_limits_it_brings_back_are_said(cfg, db, capsys):
    download_limits.save(db, download_limits.Limits(ask=0, stop=1200))
    db.commit()
    copy = _back_up(cfg)
    download_limits.save(db, download_limits.Limits(ask=25, stop=300))
    db.commit()
    _restore(cfg, copy)
    assert "never asks, stops at 1200 files" in capsys.readouterr().out


@pytest.mark.parametrize("storage", [True, False])
def test_the_copy_of_the_activity_log_stays_on_if_the_backup_has_storage(cfg, db, opened, storage):
    if storage:
        db.execute(
            "INSERT INTO backup_destinations (provider, endpoint, region, bucket, key_id, secret_enc, folder,"
            " recovery_public, change, created_at, created_by) VALUES"
            " ('other', 'e', 'r', 'b', 'k', '', 'f', 'p', '', 'x', 'x')"
        )
    copy = _back_up(cfg)
    cloud_log.switch(db, True)
    _restore(cfg, copy)
    assert cloud_log.wanted(opened(cfg)) is storage
