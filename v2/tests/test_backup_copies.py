"""The worker's signed backups and its own record of them (backup_copies.py, backup_signing.py): what someone who
got into the portal could leave in the shared data folder or the database must never count as a backup, push one
out, or point the worker at another file."""

import copy as copying
import gzip
import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import __main__ as cli
from officesentry import (
    backup_copies,
    backup_signing,
    backups,
    nightly_backup,
    schedule,
    system_health,
    tasks,
    tenant_keys,
)
from officesentry.__main__ import main
from tests.conftest import make_user

NIGHT = datetime(2026, 12, 23, 3, 31, tzinfo=UTC)


class Clock(datetime):
    """The time backups are made at: ``Clock.at``, a minute later each time it's asked."""

    at = NIGHT

    @classmethod
    def now(cls, tz=None):
        cls.at += timedelta(seconds=1)
        return cls.at


@pytest.fixture
def worker(cfg, db, two_tenants, monkeypatch, tmp_path):
    """The worker's configuration, with a key file of its own that the portal's (``cfg``) doesn't have."""
    own = copying.copy(cfg)
    own.tenant_keys_file = tmp_path / "tenant-keys" / tenant_keys.FILE_NAME
    tenant_keys.write_file(own.tenant_keys_file, [tenant_keys.new_key()])
    own.backup_cron, own.backup_keep = "30 3 * * *", 3
    Clock.at = NIGHT
    monkeypatch.setattr(backup_copies, "datetime", Clock)
    monkeypatch.setattr(backups, "datetime", Clock)
    return own


def night(cfg, db, days=0, run=True):
    """The worker's minute at 03:31, ``days`` later, and the tasks it queued. Returns their keys."""
    Clock.at = NIGHT + timedelta(days=days)
    nightly_backup._queue(schedule.TickContext(app=None, conn=db, vault=None, cfg=cfg, now=Clock.at))
    queued = [t["key"] for t in db.execute("SELECT key FROM tasks WHERE kind = 'backup' AND status = 'queued'")]
    if run:
        tasks.drain(None, db, None, cfg)
    return queued


def folder(cfg):
    return cfg.data_dir / "backups"


def names(cfg):
    return sorted(p.name for p in folder(cfg).glob("officesentry-*.db.gz"))


def plant(cfg, name, content=b"not a backup", when=None):
    path = folder(cfg) / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(gzip.compress(content))
    if when:
        os.utime(path, (0, when.timestamp()))
    return path


def status(cfg, db, now=None):
    return system_health.check_backup(db, cfg, now or Clock.at + timedelta(minutes=5))


def test_a_copy_is_signed_and_only_the_worker_has_the_key(worker, cfg, db):
    assert night(worker, db) == ["backup:2026-12-23T03:30:00Z"]
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    keys = backup_signing.signer(worker)
    facts = backup_signing.claims(made, keys)
    assert facts["name"] == made.name and facts["clients"] == 2 and backup_signing.matches(made, facts)
    assert backup_copies.verdict(made, worker)[0] is True
    assert backup_signing.signer(cfg) is None and backup_copies.verdict(made, cfg)[0] is None  # the portal
    # The record is beside the worker's key, not in the folder the portal writes; the portal is told what's in it.
    assert (worker.tenant_keys_file.parent / backup_copies.RECORD).exists()
    assert not (cfg.data_dir / backup_copies.RECORD).exists()
    text = (worker.tenant_keys_file.parent / backup_copies.RECORD).read_text(encoding="utf-8")
    assert keys.read(text, backup_signing.RECORD) and keys.read(text) is None  # it can't be used as a copy's
    told = backup_copies.published(db)
    assert [c["name"] for c in told["copies"]] == [made.name] and told["signed"]
    private = json.loads(worker.tenant_keys_file.read_text(encoding="utf-8"))[backup_signing.ENTRY]["keys"][0]
    assert private not in json.dumps(told) and private not in backup_signing.beside(made).read_text(encoding="utf-8")
    assert status(worker, db).status == status(cfg, db).status == "ok"


def test_a_planted_copy_never_stands_in_for_the_nights_backup(worker, cfg, db):
    night(worker, db)
    fake = plant(cfg, "officesentry-20991231-000000.db.gz", when=NIGHT + timedelta(days=1))
    backups.record_status(cfg.data_dir, "local", True, file=fake, now=NIGHT + timedelta(days=1))
    assert night(worker, db, 1) == ["backup:2026-12-24T03:30:00Z"]
    assert len(names(cfg)) == 3  # two real, and the planted one, which isn't among the worker's
    told = backup_copies.published(db)
    assert fake.name not in [c["name"] for c in told["copies"]]
    assert [f["name"] for f in told["others"]] == [fake.name]
    # When the worker's own stop, the planted one, and a status file that says all is well, don't hide it.
    late = NIGHT + timedelta(days=3)
    os.utime(fake, (0, late.timestamp()))
    backups.record_status(cfg.data_dir, "local", True, file=fake, now=late)
    check = status(worker, db, late)
    assert check.status == "warn" and check.summary.startswith("No backup for 47 hours")


def test_a_backup_taken_out_of_the_queue_is_asked_for_again(worker, db):
    assert night(worker, db, run=False) == ["backup:2026-12-23T03:30:00Z"]
    db.execute("UPDATE tasks SET status = 'succeeded'")  # the portal can write the queue, and these too
    db.execute("INSERT INTO settings (key, value) VALUES ('backup.last_slot', '2099-01-01T00:00:00Z')")
    assert night(worker, db) == ["backup:2026-12-23T03:30:00Z"]
    assert night(worker, db) == []


@pytest.mark.parametrize("how", ["renamed", "changed", "swapped signature"])
def test_a_real_copy_cannot_be_passed_off_as_another(worker, cfg, db, how):
    night(worker, db)
    night(worker, db, 1)
    assert backup_signing.signer(worker).read(
        (worker.tenant_keys_file.parent / backup_copies.RECORD).read_text(encoding="utf-8"), backup_signing.RECORD
    )
    old, new = (folder(cfg) / n for n in names(cfg))
    fake = folder(cfg) / "officesentry-20991231-000000.db.gz"
    if how == "renamed":
        shutil.copy(old, fake)
        shutil.copy(backup_signing.beside(old), backup_signing.beside(fake))
    elif how == "changed":
        fake = new
        new.write_bytes(new.read_bytes()[:-1] + b"\7")
    else:
        fake = new
        shutil.copy(old, new)
        shutil.copy(backup_signing.beside(old), backup_signing.beside(new))
    assert backup_copies.verdict(fake, worker)[0] is False
    backup_copies.look(db, worker)
    assert old.name in [c["name"] for c in backup_copies.good(backup_copies.record(worker))]
    assert fake.name not in [c["name"] for c in backup_copies.good(backup_copies.record(worker))]
    assert backup_copies.newest_signed(folder(cfg), worker) == (new if how != "swapped signature" else old)
    if how != "renamed":
        check = status(worker, db)
        assert check.status == "warn" and check.summary == "The newest backup was changed after it was made"


def test_the_newest_copy_going_missing_is_told(worker, cfg, db):
    night(worker, db)
    night(worker, db, 1)
    newest = folder(cfg) / names(cfg)[-1]
    kept = newest.read_bytes()
    newest.unlink()
    backup_copies.look(db, worker)
    for who in (worker, cfg):
        assert status(who, db).summary == "The newest backup is gone from the server"
    newest.write_bytes(kept)  # put back as it was
    backup_copies.look(db, worker)
    assert status(worker, db).status == "ok"


def test_only_the_workers_own_copies_are_ever_deleted(worker, cfg, db):
    """The worker used to take the names of the copies to delete from a setting."""
    outside = cfg.data_dir.parent / "precious.txt"
    outside.write_text("keep me", encoding="utf-8")
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('backup.mine', ?), ('backup.made', '../x')",
        (json.dumps([str(outside), "../../precious.txt", tenant_keys.FILE_NAME, str(worker.tenant_keys_file), 5]),),
    )
    servers = [plant(cfg, f"officesentry-202612{d:02}-034500.db.gz").name for d in range(1, 6)]
    for n in range(6):
        night(worker, db, n)
    assert outside.exists() and worker.tenant_keys_file.exists()
    assert names(cfg)[:5] == servers  # another job's copies keep that job's number
    assert len(names(cfg)) == 5 + worker.backup_keep
    signatures = {p.name for p in folder(cfg).glob("*.sig")}
    assert signatures == {f"{n}.sig" for n in names(cfg)[5:]}


def test_the_copies_from_before_they_were_signed_rotate_out(worker, cfg, db):
    old = [plant(cfg, f"officesentry-202612{d:02}-033000.db.gz").name for d in (20, 21, 22)]
    db.execute("INSERT INTO settings (key, value) VALUES ('backup.mine', ?)", (json.dumps(old),))
    night(worker, db)
    assert names(cfg)[:-1] == old[1:]
    night(worker, db, 1)
    night(worker, db, 2)
    assert not set(old) & set(names(cfg)) and len(names(cfg)) == 3


def test_a_changed_setting_cannot_empty_the_folder(worker, cfg, db):
    worker.backup_keep = 9
    for n in range(9):
        night(worker, db, n)
    backup_copies.store_setting(db, backup_copies.KEEP, "0")
    backup_copies.store_setting(db, backup_copies.CRON, "0 0 1 1 *")  # once a year
    assert backup_copies.cron(db, worker) == "30 3 * * *" and backup_copies.keep(db, worker) == 3
    night(worker, db, 9)
    assert len(names(cfg)) == 8  # one in, two out, a night
    assert status(worker, db, Clock.at + timedelta(hours=27)).status == "warn"


def test_an_unusually_small_copy_is_told_and_keeps_the_ones_before_it(worker, cfg, db):
    db.execute("CREATE TABLE filler (x)")
    db.execute("INSERT INTO filler VALUES (zeroblob(20000000))")
    for n in range(3):
        night(worker, db, n)
    db.execute("DROP TABLE filler")
    db.execute("VACUUM")
    night(worker, db, 3)
    assert len(names(cfg)) == 4
    assert status(worker, db).summary == status(cfg, db).summary == "The last backup is unusually small"
    night(worker, db, 4)
    assert status(worker, db).status == "ok" and len(names(cfg)) == 3


def test_a_failed_backup_is_told_once_and_not_tried_every_minute(worker, db, monkeypatch):
    night(worker, db)

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backups, "backup", full)
    assert len(night(worker, db, 1)) == 1 and night(worker, db, 1) == []
    assert status(worker, db).summary == "The last backup failed"
    assert "No space left" in status(worker, db).fix


def test_a_lost_record_takes_its_signed_copies_back(worker, cfg, db):
    night(worker, db)
    night(worker, db, 1)
    plant(cfg, "officesentry-20991231-000000.db.gz")
    (worker.tenant_keys_file.parent / backup_copies.RECORD).unlink()
    backup_copies.look(db, worker)
    assert [c["name"] for c in backup_copies.record(worker)["copies"]] == names(cfg)[:2]


def test_without_a_folder_of_its_own_the_record_is_signed(worker, cfg, db):
    """Kubernetes and container managers: the keys come from the environment."""
    worker.tenant_keys, worker.tenant_keys_file = [tenant_keys.new_key()], None
    worker.backup_signing_keys = [backup_signing.new_key()]
    night(worker, db)
    path = cfg.data_dir / backup_copies.RECORD
    good = path.read_text(encoding="utf-8")
    assert len(backup_copies.record(worker)["copies"]) == 1
    path.write_text(good.replace('"clients": 2', '"clients": 9'), encoding="utf-8")
    assert backup_copies.record(worker) is None
    # A worker with no key at all (Windows without Docker) still backs up and rotates, unsigned.
    worker.tenant_keys, worker.backup_signing_keys = [], []
    path.unlink()
    for n in range(1, 6):
        night(worker, db, n)
    assert len(backup_copies.record(worker)["copies"]) == 3 and not backup_copies.published(db)["signed"]
    assert status(worker, db).status == "ok"


def test_changing_the_worker_key_keeps_the_signing_key_and_old_copies_checkable(worker, cfg, db):
    from officesentry.crypto import Vault

    night(worker, db)
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    before = backup_signing.signer(worker).id
    tenant_keys.rotate(db, Vault(cfg.encryption_keys, tenant_keys.read(worker)), worker)
    assert backup_signing.signer(worker).id == before  # writing the file keeps what else is in it
    assert backup_signing.rotate(worker)
    assert backup_signing.signer(worker).id != before and backup_copies.verdict(made, worker)[0] is True
    stored = json.loads(worker.tenant_keys_file.read_text(encoding="utf-8"))[backup_signing.ENTRY]
    assert len(stored["keys"]) == 1 and len(stored["old"]) == 1
    (listed,) = backup_copies.look(db, worker)["copies"]
    assert listed["state"] == backup_copies.OK
    assert backup_signing.rotate(worker, distrust_old=True)  # the old key was stolen
    backup_copies.distrust(db, worker)
    assert backup_copies.look(db, worker)["copies"] == []  # one it signed may have been somebody else's
    told = backup_copies.published(db)
    assert told["copies"] == [] and [o["name"] for o in told["others"]] == [made.name]
    assert backup_copies.verdict(made, worker)[0] is False
    assert backup_copies.newest_signed(folder(cfg), worker) is None


def test_the_activity_history_copies_are_checked_against_the_workers_list(worker, cfg, db):
    from contextlib import closing

    month = cfg.data_dir / "events" / "signins" / "2026-11.db"
    month.parent.mkdir(parents=True)
    with closing(sqlite3.connect(month)) as conn:
        conn.execute("CREATE TABLE signin (id TEXT)")
        conn.commit()
    night(worker, db)
    copy = folder(cfg) / "events" / "signins" / "2026-11.db.gz"
    signed = backup_signing.signer(worker).read(
        (folder(cfg) / "events" / backup_copies.EVENTS_SIGNED).read_text(encoding="utf-8"), backup_signing.HISTORY
    )
    assert signed["files"] == {"signins/2026-11.db": backups.digest(copy)}
    real = copy.read_bytes()
    copy.write_bytes(gzip.compress(b"planted"))  # the manifest still says it's up to date
    night(worker, db, 1)
    assert gzip.decompress(copy.read_bytes()) == gzip.decompress(real)


def test_the_backup_command_in_the_workers_container(worker, cfg, db, monkeypatch, capsys):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    night(worker, db)
    plant(cfg, "officesentry-20991231-000000.db.gz", when=Clock.at)
    # The portal's container has no key: its copy isn't signed, and it leaves the worker's alone.
    main(["backup", "--keep", "1"])
    assert backup_copies.good(backup_copies.record(worker)) and not (folder(cfg) / names(cfg)[-1]).name.endswith("sig")
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    before = names(cfg)
    main(["backup", "--unless-recent", "60"])
    assert names(cfg) == before and "no need" in capsys.readouterr().out
    Clock.at = NIGHT + timedelta(hours=5)
    main(["backup", "--unless-recent", "60"])
    assert len(names(cfg)) == len(before) + 1
    # Given a number, it tidies the whole folder, and what isn't signed goes first.
    main(["backup", "--keep", "2"])
    left = backup_copies.good(backup_copies.record(worker))
    assert names(cfg) == sorted(c["name"] for c in left) and len(left) == 2


def test_check_and_restore_say_who_made_a_copy(worker, cfg, db, monkeypatch, capsys):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    night(worker, db)
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    main(["check-backup", str(made), "--record"])
    assert "Signed by this worker" in capsys.readouterr().out
    unsigned = folder(cfg) / "officesentry-20270101-000000.db.gz"
    shutil.copy(made, unsigned)
    main(["check-backup", str(unsigned)])
    assert "isn't signed" in capsys.readouterr().out
    with pytest.raises(SystemExit):  # the drill, though, only passes a signed one
        main(["check-backup", str(unsigned), "--record"])
    main(["newest-backup", str(folder(cfg))])
    assert capsys.readouterr().out.strip() == made.name
    shutil.copy(backup_signing.beside(made), backup_signing.beside(unsigned))
    with pytest.raises(SystemExit, match="Not restored"):
        main(["restore", str(unsigned)])
    main(["restore", str(unsigned), "--unsigned"])


# -- What someone who controls the portal could do, by writing the data folder and the database ---------------------


def _keys_from_the_environment(worker):
    worker.tenant_keys, worker.tenant_keys_file = [tenant_keys.new_key()], None
    worker.backup_signing_keys = [backup_signing.new_key()]


def _database(path, table):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE {table} (a)")
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("slot", ["9999-12-31T00:00:00Z", 5, ["x"], {"a": 1}])
def test_a_tasks_slot_never_stops_later_nights(worker, cfg, db, slot):
    night(worker, db)
    tasks.enqueue(db, "backup", key="x", payload={"slot": slot})
    tasks.drain(None, db, None, worker)
    assert all([night(worker, db, days) for days in (1, 2, 3)])


def test_a_file_swapped_before_signing_isnt_signed(worker, cfg, db, monkeypatch):
    real = backups.mirror_events

    def swap(*args, **kwargs):
        for path in folder(cfg).glob("officesentry-*.db.gz"):
            path.unlink()
            path.write_bytes(gzip.compress(b"someone else's file"))
        return real(*args, **kwargs)

    monkeypatch.setattr(backups, "mirror_events", swap)
    night(worker, db)
    for path in folder(cfg).glob("officesentry-*.db.gz"):
        assert backup_copies.verdict(path, worker)[0] is not True


@pytest.mark.parametrize("keys", ["file", "environment"])
def test_the_workers_alert_never_believes_the_portal(worker, cfg, db, keys):
    if keys == "environment":
        _keys_from_the_environment(worker)
    night(worker, db)
    for path in folder(cfg).glob("officesentry-*"):
        path.unlink()
    (cfg.data_dir / backup_copies.RECORD).unlink(missing_ok=True)
    night(worker, db, run=False)
    copy = {"name": "officesentry-20261226-033000.db.gz", "made_at": "2026-12-26T03:30:00Z", "bytes": 1, "state": "ok"}
    last = {"ok": True, "at": copy["made_at"], "error": ""}
    backup_copies.store_setting(
        db, backup_copies.PUBLISHED, json.dumps({"signed": True, "last": last, "others": [], "copies": [copy]})
    )
    assert status(worker, db, NIGHT + timedelta(days=3, minutes=5)).status != "ok"


def test_taking_the_signature_off_isnt_a_way_round_it(worker, cfg, db):
    night(worker, db)
    (path,) = folder(cfg).glob("officesentry-*.db.gz")
    path.write_bytes(gzip.compress(b"someone else's file"))
    backup_signing.beside(path).unlink()
    assert backup_copies.verdict(path, worker)[0] is False


def test_an_unsigned_copy_is_only_restored_when_someone_insists(worker, cfg, db, monkeypatch, capsys):
    night(worker, db)
    db.close()
    planted = folder(cfg) / "officesentry-20991231-000000.db.gz"
    shutil.copy(folder(cfg) / names(cfg)[0], planted)
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    for args in ([], ["--force"]):
        with pytest.raises(SystemExit, match="isn't signed.*--unsigned"):
            main(["restore", str(planted), *args])
    main(["restore", str(planted), "--unsigned"])
    assert "Restored" in capsys.readouterr().out
    # The copy an update makes first isn't signed, and going back to it needs no such word, nor does a signature
    # left beside it get in the way.
    before = folder(cfg) / "pre-upgrade-v1-to-v2-20260101-000000.db.gz"
    shutil.copy(planted, before)
    backup_signing.beside(before).write_text("{}", encoding="utf-8")
    main(["restore", str(before)])
    assert "Restored" in capsys.readouterr().out


def test_a_signed_copy_isnt_restored_unchecked_because_the_key_is_missing(worker, cfg, db, monkeypatch, capsys):
    night(worker, db)
    db.close()
    copy = folder(cfg) / names(cfg)[0]
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    for args in ([], ["--force"]):  # in the portal's container, or a new server without tenant-keys.json
        with pytest.raises(SystemExit, match="signed, and there's no key here.*tenant-keys.json.*not the portal's"):
            main(["restore", str(copy), *args])
    main(["restore", str(copy), "--unsigned"])
    assert "Restored" in capsys.readouterr().out
    # An install that never had a key has no signatures, and restores as it always did.
    backup_signing.beside(copy).unlink()
    main(["restore", str(copy)])
    assert "Restored" in capsys.readouterr().out


def test_a_copy_on_the_workers_list_is_known_without_its_signature(worker, cfg, db):
    night(worker, db)
    copy = folder(cfg) / names(cfg)[0]
    backup_signing.beside(copy).unlink()
    genuine, why = backup_copies.verdict(copy, worker)
    assert genuine is True and why.startswith("In this worker's own list of the copies it made, at 2026-12-23T03:31")


def test_two_backups_in_one_second_are_one_copy(worker, cfg, db, monkeypatch):
    monkeypatch.setattr(backups, "_stamp", lambda: "20261223-033100")
    for _ in range(2):
        backup_copies.make(db, worker, "asked")
    (copy,) = backup_copies.record(worker)["copies"]
    assert names(cfg) == [copy["name"]] and copy["state"] == "ok"


def test_losing_the_workers_list_is_told_for_a_day(worker, cfg, db):
    night(worker, db)
    (worker.tenant_keys_file.parent / backup_copies.RECORD).unlink()
    backup_copies.look(db, worker)
    for who in (worker, cfg):
        assert status(who, db).summary == "The worker's list of its backups was removed or changed"
    assert len(backup_copies.good(backup_copies.record(worker))) == 1  # taken back in by its signature
    night(worker, db, 1)
    assert status(worker, db, NIGHT + timedelta(days=1, minutes=5)).status == "ok"


def test_copies_made_by_hand_leave_the_nightly_ones(worker, cfg, db):
    for days in range(3):
        night(worker, db, days)
    before = names(cfg)
    for _ in range(3):
        nightly_backup.back_up_now(db, "someone")
        tasks.drain(None, db, None, worker)
    assert set(before) <= set(names(cfg))
    for _ in range(3):
        nightly_backup.back_up_now(db, "someone")
        tasks.drain(None, db, None, worker)
    assert set(before) <= set(names(cfg)) and len(names(cfg)) == 3 + backup_copies.KEEP_ASKED


@pytest.mark.parametrize("which", ["backups", "backups/events"])
def test_a_folder_that_is_a_link_isnt_followed(worker, cfg, db, which):
    _database(cfg.data_dir / "events" / "signins" / "2026-01.db", "t")
    own, link = worker.tenant_keys_file.parent, cfg.data_dir / which
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(own)
    night(worker, db)
    written = {str(p.relative_to(own)) for p in own.rglob("*") if p.is_file()}
    assert written <= {tenant_keys.FILE_NAME, backup_copies.RECORD}


def test_a_change_in_place_is_noticed_within_a_minute(worker, cfg, db):
    night(worker, db)
    (path,) = folder(cfg).glob("officesentry-*.db.gz")
    was = path.stat()
    with open(path, "r+b") as f:
        f.seek(200)
        f.write(b"\0" * 64)
    os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
    backup_copies.look(db, worker)
    assert backup_copies.record(worker)["copies"][0]["state"] == backup_copies.CHANGED


def test_a_planted_history_file_isnt_put_back(worker, cfg, db):
    _database(cfg.data_dir / "events" / "signins" / "2026-01.db", "t")
    night(worker, db)
    planted = _database(cfg.data_dir / "x.db", "planted")
    (folder(cfg) / "events" / "signins" / "2026-01.db.gz").write_bytes(gzip.compress(planted.read_bytes()))
    shutil.rmtree(cfg.data_dir / "events")
    hashes = backup_copies.signed_events(folder(cfg) / names(cfg)[0], worker)
    assert backups.restore_events(folder(cfg) / "events", cfg.data_dir / "events", hashes) == 0
    assert not (cfg.data_dir / "events" / "signins" / "2026-01.db").exists()
    (folder(cfg) / "events" / "signins" / "2026-01.db.gz").unlink()
    night(worker, db, 1)  # the month is gone from the history too, so there's nothing for the list to vouch for
    assert backup_copies.signed_events(folder(cfg) / names(cfg)[0], worker) == {}
    assert backup_copies.signed_events(folder(cfg) / names(cfg)[0], cfg) is None  # the portal's container can't say


def test_a_signing_key_that_cant_be_read_is_told(worker, cfg, db):
    worker.backup_signing_keys, worker.tenant_keys_file = ["nonsense"], None
    night(worker, db)
    for who in (worker, cfg):
        assert status(who, db).status == "warn" and "backup signing key isn't a valid key" in status(who, db).fix
    nightly_backup.back_up_now(db, "someone")
    tasks.drain(None, db, None, worker)
    assert "signing key" in db.execute("SELECT error FROM tasks WHERE key = 'backup:now'").fetchone()[0]


def test_a_key_made_with_openssl_works(worker, cfg, db):
    worker.backup_signing_keys, worker.tenant_keys_file = ["+/" + "A" * 41 + "="], None
    night(worker, db)
    assert backup_copies.published(db)["signed"]


def test_a_log_left_where_a_copy_is_unpacked_isnt_read(worker, cfg, db, tmp_path):
    """SQLite applies a log that lies beside the file it opens. Left ready for whatever second a restore starts, one
    would have put its own data in the place of a signed copy's."""
    make_user(db, "boss")
    night(worker, db)
    copy, clone = folder(cfg) / names(cfg)[0], tmp_path / "clone.db"
    with backups._unpacked(copy, tmp_path) as plain:
        shutil.copy(plain, clone)
    conn = sqlite3.connect(clone, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("UPDATE users SET username = 'intruder'")
    log = cfg.data_dir / "log"
    shutil.copy(f"{clone}-wal", log)
    conn.close()
    for second in range(-60, 120):
        os.link(log, cfg.data_dir / f"restore-{Clock.at + timedelta(seconds=second):%Y%m%d-%H%M%S}.db.part-wal")
    db.close()
    assert backup_copies.verdict(copy, worker)[0] is True
    cli.cmd_restore(type("Args", (), {"file": str(copy), "force": True, "unsigned": False}), worker)
    with closing(sqlite3.connect(cfg.db_path)) as conn:
        assert [r[0] for r in conn.execute("SELECT username FROM users")] == ["boss"]


@pytest.mark.parametrize("name", ["pre-upgrade-v41-to-v42-20261223-033100.db", "any-name.db"])
def test_a_log_beside_a_copy_that_isnt_packed_isnt_read_either(cfg, db, tmp_path, name):
    """The copy an update makes, which the updater restores when it goes back, and any other file by hand."""
    make_user(db, "boss")
    copy = backups.copy_database(db, tmp_path / name)
    clone = tmp_path / "clone.db"
    shutil.copy(copy, clone)
    conn = sqlite3.connect(clone, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("UPDATE users SET username = 'intruder'")
    shutil.copy(f"{clone}-wal", f"{copy}-wal")
    conn.close()
    db.close()
    assert backups.inspect(copy)["tenants"] == 0
    backups.restore(cfg.db_path, copy, worker_running=False, force=True)
    with closing(sqlite3.connect(cfg.db_path)) as conn:
        assert [r[0] for r in conn.execute("SELECT username FROM users")] == ["boss"]
