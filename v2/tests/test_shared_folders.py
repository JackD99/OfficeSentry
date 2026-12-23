"""The worker's own keys against a portal someone else controls: whatever is put in the folders both write
(the data folder and /keys), the worker never reads its key file into them, writes over it (plainfile.py) or
deletes it."""

import json
import logging
import os
import sys
from pathlib import Path

import pytest

from officesentry import backup_copies, backups, config, events, logs, plainfile
from officesentry.db import connect
from officesentry.web import create_app

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="making a link on Windows takes an administrator")

PLANTED = "the-workers-own-key-" + "k" * 24


@pytest.fixture
def key(tmp_path):
    """The worker's key file, which must be there and unchanged at the end, with no copy in the data folder."""
    path = tmp_path / "tenant-keys" / "tenant-keys.json"
    path.parent.mkdir()
    text = json.dumps({"tenant_keys": [PLANTED]})
    path.write_text(text, encoding="utf-8")
    yield path
    assert path.read_text(encoding="utf-8") == text


def _link(at: Path, to: Path) -> None:
    at.parent.mkdir(parents=True, exist_ok=True)
    at.unlink(missing_ok=True)
    at.symlink_to(to)


def _nowhere(folder: Path) -> None:
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            assert PLANTED.encode() not in (backups.gzip.decompress(data) if path.suffix == ".gz" else data), path


@pytest.mark.parametrize("swapped", ["before it's checked", "after it's checked"])
@pytest.mark.parametrize("which", [".raw.part", ".part"])
def test_a_backup_never_copies_a_file_put_in_its_place(db, cfg, key, monkeypatch, swapped, which):
    folder = cfg.data_dir / "backups"
    dest = folder / "officesentry-20261223-033000.db.gz"
    real = plainfile.same

    def same(path, made):
        ours = path.name == dest.name + which
        if ours and swapped == "before it's checked":
            _link(path, key)
        real(path, made)
        if ours and which == ".raw.part":
            _link(path, key)

    monkeypatch.setattr(plainfile, "same", same)
    if which == ".part" and swapped == "after it's checked":
        # Between making the compressed file and opening it to write.
        create = plainfile.create

        def made(path):
            found = create(path)
            if path.name == dest.name + which:
                _link(path, key)
            return found

        monkeypatch.setattr(plainfile, "create", made)
    with pytest.raises(OSError):
        backups.copy_database(db, dest)
    assert not list(folder.iterdir())
    monkeypatch.undo()
    backups.copy_database(db, dest)  # and the next one works
    _nowhere(folder)


def test_a_link_with_the_old_files_number_isnt_the_same_file(tmp_path, key):
    path = tmp_path / "copy"
    made = plainfile.create(path)
    plainfile.same(path, made)
    _link(path, key)
    with pytest.raises(OSError):
        plainfile.same(path, plainfile._identity(path.lstat()))


def _names(path: Path, folder: Path) -> list[str]:
    """The ways a list kept in ``folder`` could name a file outside it."""
    return [str(path), os.path.relpath(path, folder)]


def test_tidying_backups_only_removes_the_workers_own_copies(db, cfg, tmp_path):
    """The list of copies from before the worker signed them is a setting, which the portal can write."""
    folder = backup_copies.folder(cfg)
    folder.mkdir(parents=True)
    outside = tmp_path / "officesentry-20261201-033000.db.gz"
    server_job = folder / "officesentry-monthly.db.gz"
    old, made = folder / "officesentry-20261202-033000.db.gz", folder / "officesentry-20261223-033000.db.gz"
    for path in (outside, server_job, old, made):
        path.write_bytes(b"x")
    listed = [*_names(outside, folder), server_job.name, "..", "", old.name + "\n", 7, None, ["x"], old.name]
    backup_copies.store_setting(db, backup_copies.OLD_MINE[0], json.dumps(listed))
    backup_copies.store_setting(db, backup_copies.OLD_MINE[1], made.name)
    found = backup_copies._empty(db)
    assert found["old"] == [old.name, made.name]
    assert backup_copies._tidy(cfg, found, 1, False) == [old]
    assert outside.exists() and server_job.exists() and made.exists() and not old.exists()
    assert found["old"] == [made.name]


@pytest.mark.parametrize("stored", ["not json", "7", '"officesentry"', '{"a": 1}', "null", "[]"])
def test_a_damaged_list_of_copies_removes_nothing(db, cfg, tmp_path, stored):
    folder = backup_copies.folder(cfg)
    folder.mkdir(parents=True)
    outside, made = tmp_path / "keep.db.gz", folder / "officesentry-20261223-033000.db.gz"
    for path in (outside, made):
        path.write_bytes(b"x")
    backup_copies.store_setting(db, backup_copies.OLD_MINE[0], stored)
    for name in _names(outside, folder):
        backup_copies.store_setting(db, backup_copies.OLD_MINE[1], name)
        found = backup_copies._empty(db)
        assert found["old"] == [] and backup_copies._tidy(cfg, found, 1, False) == []
    assert outside.exists() and made.exists()


def test_the_activity_historys_copies_only_remove_its_own_months(tmp_path):
    source, dest = tmp_path / "events", tmp_path / "backups" / "events"
    (source / "signins").mkdir(parents=True)
    (dest / "signins").mkdir(parents=True)
    outside, old = tmp_path / "2026-01.db.gz", dest / "signins" / "2026-01.db.gz"
    for path in (outside, old):
        path.write_bytes(b"x")
    listed = [n.removesuffix(".gz") for n in _names(outside, dest)]
    listed += ["other/2026-01.db", "signins/../../2026-01.db", "signins/2026-01.db"]
    (dest / backups.MANIFEST).write_text(json.dumps(dict.fromkeys(listed, [1])), encoding="utf-8")
    assert backups.mirror_events(source, dest) == (0, 1)
    assert outside.exists() and not old.exists()
    (dest / backups.MANIFEST).write_text("[1]", encoding="utf-8")
    assert backups.mirror_events(source, dest) == (0, 0)


def test_the_workers_log_never_writes_through_a_link(cfg, key):
    log = logs.log_file(cfg.data_dir, "worker")
    _link(log, key)
    handler = logs.SharedRotatingFileHandler(log)
    try:
        for n in range(2):
            handler.emit(logging.makeLogRecord({"msg": f"line {n}", "levelno": logging.INFO}))
            _link(log, key)  # and again while it runs
        handler.emit(logging.makeLogRecord({"msg": "line 2", "levelno": logging.INFO}))
    finally:
        handler.close()
    assert not log.is_symlink() and "line 2" in log.read_text(encoding="utf-8")
    _link(log, key)
    assert PLANTED not in logs.tail(cfg.data_dir, "worker", 10_000)
    assert logs.recent_errors(cfg.data_dir)["worker"] == 0


def test_a_named_pipe_never_holds_the_worker_up(cfg, key):
    log = logs.log_file(cfg.data_dir, "worker")
    log.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(log)
    assert logs.tail(cfg.data_dir, "worker", 100) == ""
    with pytest.raises(OSError):
        open(log, "a", encoding="utf-8", opener=plainfile.plain)


def test_a_secrets_file_that_is_a_link_is_never_moved(tmp_path, key):
    """Moving secrets.json out of the data folder copies it to /keys, which the portal reads."""
    old, new = tmp_path / "data2" / "secrets.json", tmp_path / "keys" / "secrets.json"
    _link(old, key)
    with pytest.raises(ValueError, match="couldn't move"):
        config.move_secrets(old, new)
    assert not new.exists()


def test_the_secrets_file_cant_be_the_workers_key_file(tmp_path, key, monkeypatch):
    shared = tmp_path / "keys" / "secrets.json"
    _link(shared, key)
    monkeypatch.setenv("OFFICESENTRY_SECRETS_FILE", str(shared))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(key))
    with pytest.raises(ValueError, match="can't also be"):
        config.load_config(data_dir=tmp_path / "data2")


def test_small_files_are_replaced_and_never_read_through_a_link(cfg, key):
    data = cfg.data_dir
    _link(data / config.SETUP_TOKEN_FILE, key)
    with pytest.raises(OSError):
        config.setup_token(data)
    create_app(cfg, portal=False)  # the worker has no use for it, so it starts all the same

    for name in (backups.STATUS_FILE, backups.STATUS_FILE + ".part"):
        _link(data / name, key)
    assert backups.read_status(data) == {}
    backups.record_status(data, "local", True, detail="done")
    assert backups.read_status(data)["local"]["ok"] is True and not (data / backups.STATUS_FILE).is_symlink()

    secrets = data / "keys" / "secrets.json"
    _link(secrets.with_name("secrets.json.tmp"), key)
    config.write_private(secrets, "{}")
    assert secrets.read_text(encoding="utf-8") == "{}"
    _nowhere(data)


def test_the_activity_historys_copies_never_follow_a_link(cfg, key):
    source, copies = cfg.data_dir / "events", cfg.data_dir / "backups" / "events"
    month = source / "signins" / "2026-01.db"
    month.parent.mkdir(parents=True)
    conn = connect(month)
    conn.execute("CREATE TABLE t (x)")
    conn.close()
    for name in (backups.MANIFEST, backups.MANIFEST + ".part"):
        _link(copies / name, key)
    assert backups.mirror_events(source, copies) == (1, 0)
    assert "signins/2026-01.db" in json.loads((copies / backups.MANIFEST).read_text(encoding="utf-8"))

    packed = copies / "signins" / "2026-02.db.gz"
    _link(packed, key)
    month.unlink()
    _link(month.with_name(month.name + ".part"), key)
    assert backups.restore_events(copies, source) == 1  # January; February isn't a copy
    assert month.is_file() and not month.is_symlink()
    _link(source / "signins" / "2026-03.db", key.with_name("made-by-the-portal"))
    with pytest.raises(OSError), events._open(source / "signins" / "2026-03.db", "signins", create=True):
        pass
    assert not key.with_name("made-by-the-portal").exists()
    _nowhere(cfg.data_dir)
