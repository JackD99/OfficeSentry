"""Copies of the backups in cloud storage (cloud_backups.py), against stand-in storage of both kinds: S3-compatible
(s3.py, fake_s3.py) and Azure's (azure_blob.py, fake_azure.py)."""

import contextlib
import json
import os
import re
import shutil
import sqlite3
from datetime import timedelta

import pyrage
import pytest

from officesentry import __main__ as cli
from officesentry import (
    backup_copies,
    backup_signing,
    backups,
    cloud_backups,
    cloud_restore,
    gate,
    nightly_backup,
    portal_alerts,
    restoring,
    s3,
    system_health,
    tasks,
    tenant_keys,
)
from officesentry.crypto import Vault
from officesentry.db import audit
from tests import fake_azure, fake_s3
from tests.test_backup_copies import NIGHT, Clock, folder, names, night, worker  # noqa: F401 (worker is a fixture)

DAY = timedelta(days=1)
STORAGES = {"s3": fake_s3.Storage, "azure": fake_azure.Storage}


class Cloud:
    """An install with cloud storage connected, and what happens to it night by night."""

    def __init__(self, own, cfg, db, storage):
        self.own, self.cfg, self.db, self.storage = own, cfg, db, storage
        self.portal = Vault(cfg.encryption_keys)
        self.vault = Vault(cfg.encryption_keys, tenant_keys.read(own))
        tenant_keys.seal_everything(db, self.vault)
        self.recovery, self.public = cloud_backups.new_identity()
        self.connect()

    def dont_wait(self):
        """As ``cloud-send-now`` on the server."""
        cloud_backups.notice(self.db, self.own, cloud_backups.destination(self.db))
        cloud_backups.skip_wait(self.db, self.own, cloud_backups.destination(self.db))

    def connect(self, secret="", leaked=False, **changes):
        secret = self.storage.secret if secret == "" else secret
        fields = {
            "provider": cloud_backups.provider_of(self.storage.endpoint)[0],
            "endpoint": self.storage.endpoint,
            "region": self.storage.region,
            "bucket": "backups",
            "key_id": self.storage.key_id,
            "recovery_public": self.public,
        }
        cloud_backups.save(self.db, self.portal, fields | changes, secret, "someone", leaked)

    def night(self, day=0):
        """The night's backup, and what the cloud needs after it. Returns the cloud tasks' errors."""
        night(self.own, self.db, day, run=False)
        return self._drain() + self.minute()

    def minute(self):
        Clock.at += timedelta(seconds=30)
        if cloud_backups.due(self.db, self.own, Clock.at):
            tasks.enqueue(self.db, "cloud_backup", key=nightly_backup.CLOUD)
        return self._drain()

    def _drain(self):
        tasks.drain(None, self.db, self.vault, self.own)
        rows = self.db.execute("DELETE FROM tasks WHERE status IN ('failed', 'succeeded') RETURNING error").fetchall()
        return [r[0] for r in rows if r[0]]

    @property
    def state(self):
        return cloud_backups.state(backup_copies.record(self.own))

    @property
    def store(self):
        return cloud_backups.bucket(cloud_backups.destination(self.db), self.vault)

    def health(self, who=None):
        return system_health.check_backup(self.db, who or self.own, Clock.at)

    def moved(self, who=None):
        return (self.health(who).data["cloud_moved"] or {}).get("summary")


@pytest.fixture(params=STORAGES)
def storage_kind(request):
    """Every test here is run against both kinds."""
    return request.param


@pytest.fixture
def new_cloud(worker, cfg, db, monkeypatch, storage_kind):  # noqa: F811
    """Storage connected a moment ago, so nothing goes there for a day."""
    return _connected(worker, cfg, db, monkeypatch, storage_kind)


@pytest.fixture
def cloud(worker, cfg, db, monkeypatch, storage_kind):  # noqa: F811
    """Storage that copies go to from the first night."""
    made = _connected(worker, cfg, db, monkeypatch, storage_kind)
    made.dont_wait()
    return made


def _connected(worker, cfg, db, monkeypatch, storage_kind):  # noqa: F811
    monkeypatch.setattr(cloud_backups, "datetime", Clock)
    monkeypatch.setattr(cloud_backups, "utcnow", lambda: cloud_backups.iso(Clock.at))
    monkeypatch.setattr(nightly_backup, "datetime", Clock)
    month = cfg.data_dir / "events" / "signins" / "2026-11.db"
    month.parent.mkdir(parents=True)
    conn = sqlite3.connect(month)
    conn.execute("CREATE TABLE signin (id TEXT)")
    conn.commit()
    conn.close()
    return Cloud(worker, cfg, db, STORAGES[storage_kind](clock=lambda: Clock.at).use(monkeypatch))


def _identity(text):
    return pyrage.x25519.Identity.from_str(text)


def test_each_nights_copy_goes_to_the_cloud_locked_and_encrypted(cloud, cfg, db, tmp_path):
    assert cloud.night() == []
    (copy,) = cloud.state["copies"]
    assert copy["name"] == names(cfg)[0] and cloud.state["check"]["protected"] and cloud.state["test"]["ok"]
    assert cloud.state["test"]["clients"] == 2
    (sent,) = [v for v in cloud.storage.objects[copy["file"]["key"]]]
    assert sent["locked"] >= NIGHT + 30 * DAY
    everything = cloud.storage.everything()
    assert b"SQLite format" not in everything and b"\x1f\x8b\x08" != sent["data"][:3] and b"Alpha" not in everything
    # The recovery key alone brings it all back, on a computer that has nothing else.
    saved = cloud_backups.fetch(cloud.store, copy, [_identity(cloud.recovery)], tmp_path)
    assert backups.inspect(saved)["tenants"] == 2
    assert (tmp_path / "events" / "signins" / "2026-11.db.gz").exists()
    with pytest.raises(cloud_backups.CloudError, match="doesn't open"):
        cloud_backups.fetch(cloud.store, copy, [_identity(cloud_backups.new_identity()[0])], tmp_path)
    for who in (cloud.own, cfg):  # told for a day: it's a way to take everything, for someone who got in
        assert cloud.health(who).status == "ok" and cloud.moved(who) == "Cloud backups were turned on"
    assert cloud.minute() == [] and len(cloud.state["copies"]) == 1  # nothing more to do


def test_the_file_that_opens_stored_passwords_opens_with_the_recovery_key_alone(cloud, cfg):
    cloud.night()
    copy = cloud.state["copies"][-1]
    opened = cloud_backups.open_keys(cloud.store, copy, _identity(cloud.recovery))
    assert opened == {"secret_key": cfg.secret_key, "encryption_keys": cfg.encryption_keys}
    for key in cloud_backups.openers(cloud.own):  # the worker's own opens the backup, never this
        with pytest.raises(cloud_backups.CloudError, match="doesn't open"):
            cloud_backups.open_keys(cloud.store, copy, key)
    # What it holds, and the worker's own keys, are nowhere in the storage as they are.
    for secret in (cfg.secret_key, *cfg.encryption_keys, *_worker_secrets(cloud.own)):
        assert secret.encode() not in cloud.storage.everything()


def _worker_secrets(own):
    stored = json.loads(own.tenant_keys_file.read_text(encoding="utf-8"))
    return [
        *(k["key"] if isinstance(k, dict) else k for k in stored["tenant_keys"]),
        *stored[backup_signing.ENTRY]["keys"],
        *stored[cloud_backups.ENTRY]["keys"],
    ]


def test_a_year_of_nights_keeps_thirty_and_one_a_month(cloud, cfg):
    for day in range(0, 430, 5):  # every fifth night, to be quick
        assert cloud.night(day) == []
    copies = cloud.state["copies"]
    recent = [c for c in copies if c["made_at"] >= cloud_backups.iso(Clock.at - 31 * DAY)]
    older = [c["made_at"][:7] for c in copies if c not in recent]
    assert len(recent) in (6, 7) and len(older) == len(set(older)) and 10 <= len(older) <= 12
    assert cloud.state["stuck"] == 0
    # Everything kept is still locked, the activity history from the first night included, and the rest is gone.
    parts = {(p["key"], p["version"]) for c in copies for p in cloud_backups._parts(c)}
    there = {(k, v["id"]) for k, versions in cloud.storage.objects.items() for v in versions if "/check/" not in k}
    assert there == parts
    assert len(cloud.storage.names("/history/")) == 1  # one month file that never changed: sent once
    for key, version in parts:
        (found,) = [v for v in cloud.storage.objects[key] if v["id"] == version]
        assert found["locked"] > Clock.at, key
    assert cloud_backups.catalogue(cloud.store, cloud_backups.destination(cloud.db)["folder"], _signer(cloud))


def _signer(cloud):
    return backup_signing.signer(cloud.own)


def test_someone_with_the_storage_key_cant_take_a_copy_away_or_pass_one_off(cloud, cfg, tmp_path):
    cloud.night()
    copy = cloud.state["copies"][0]
    store, where = cloud.store, cloud_backups.destination(cloud.db)["folder"]
    manifest = copy["manifest"]["key"]
    for part in cloud_backups._parts(copy):
        with pytest.raises(s3.StorageError):
            store.delete(part["key"], part["version"])
        with contextlib.suppress(s3.StorageError):  # Azure refuses this too
            store.delete(part["key"], "")  # hides it
        store.put(part["key"], b"theirs")  # and something else in its place
    store.put(f"{where}/copies/officesentry-20991231-000000.json", store.read(manifest, copy["manifest"]["version"]))
    fake = {**copy, "name": "officesentry-20991231-000000.db.gz", "made_at": "2099-12-31T00:00:00Z"}
    fake.pop("manifest")
    signer = backup_signing.Signer([backup_signing.new_key()])
    store.put(f"{where}/copies/officesentry-20991231-000001.json", signer.sign(fake, backup_signing.CLOUD).encode())
    found = cloud_backups.catalogue(store, where, _signer(cloud))
    assert [(c["name"], c["file"]) for c in found] == [(copy["name"], copy["file"])]
    saved = cloud_backups.fetch(store, found[0], [_identity(cloud.recovery)], tmp_path)
    assert backups.inspect(saved)["tenants"] == 2


def test_a_copy_that_isnt_what_was_sent_is_refused_and_the_weekly_test_says_so(cloud, cfg, tmp_path):
    cloud.night()
    copy = cloud.state["copies"][0]
    (version,) = cloud.storage.objects[copy["file"]["key"]]
    version["data"] = pyrage.encrypt(b"theirs", [pyrage.x25519.Recipient.from_str(cloud.public)])
    with pytest.raises(cloud_backups.CloudError, match="isn't the file that was sent"):
        cloud_backups.fetch(cloud.store, copy, [_identity(cloud.recovery)], tmp_path)
    Clock.at = NIGHT + timedelta(days=7, minutes=2)
    assert "isn't the file that was sent" in cloud.minute()[0]
    assert cloud.state["test"]["ok"] is False
    assert not list(folder(cfg).glob(".cloud-*"))


def _opens(cloud, copy, private, tmp_path):
    """What ``private`` opens of ``copy``."""
    opened, into = set(), tmp_path / f"try{len(list(tmp_path.iterdir()))}"
    into.mkdir()
    for part, look in {
        "database": lambda key: cloud_backups.fetch(cloud.store, {**copy, "events": []}, [key], into),
        "keys": lambda key: cloud_backups.open_keys(cloud.store, copy, key),
    }.items():
        try:
            look(_identity(private))
            opened.add(part)
        except cloud_backups.CloudError:
            pass
    return opened


def test_the_weekly_test_can_be_run_now(cloud, monkeypatch):
    cloud.night()
    Clock.at += timedelta(hours=2)
    was = cloud.state["test"]["at"]
    assert cloud.minute() == [] and cloud.state["test"]["at"] == was  # not for a week
    nightly_backup.test_cloud_now(cloud.db, "someone")
    assert cloud._drain() == [] and cloud.state["test"]["at"] > was and cloud.state["test"]["ok"]
    assert backup_copies.published(cloud.db)["cloud"]["testable"] is True
    # Pressed over and over it downloads nothing more: the newest one passed a moment ago.
    was = cloud.state["test"]["at"]
    Clock.at += timedelta(minutes=30)
    nightly_backup.test_cloud_now(cloud.db, "someone")
    assert cloud._drain() == [] and cloud.state["test"]["at"] == was
    Clock.at += timedelta(hours=1)
    # Without a key of its own the worker can't open them, and saying so isn't a failed test.
    monkeypatch.setattr(cloud_backups, "openers", lambda cfg: [])
    was = cloud.state["test"]
    nightly_backup.test_cloud_now(cloud.db, "someone")
    assert cloud._drain() == [] and cloud.state["test"] == was


def _press(cloud, server_only=False):
    """Back up now, an hour after whatever was last. Returns the copy it made and the errors."""
    Clock.at += timedelta(hours=1)
    before = {c["name"] for c in backup_copies.record(cloud.own)["copies"]}
    nightly_backup.back_up_now(cloud.db, "someone", server_only)
    errors = cloud._drain()
    (made,) = [c for c in backup_copies.record(cloud.own)["copies"] if c["name"] not in before]
    return made, errors


def _sent(cloud):
    return [c["name"] for c in cloud.state["copies"]]


def test_a_backup_for_the_server_only_stays_until_somebody_sends_it(cloud):
    cloud.night()
    made, errors = _press(cloud)
    assert errors == [] and _sent(cloud)[-1] == made["name"]  # sent straight after it's made, not a minute later
    made, errors = _press(cloud, server_only=True)
    assert errors == [] and made["server_only"] and cloud.minute() == [] and made["name"] not in _sent(cloud)
    assert backup_copies.published(cloud.db)["copies"][-1]["server_only"] is True
    assert cloud.health().status == "ok"
    nightly_backup.send_newest_now(cloud.db, "someone")
    assert cloud._drain() == [] and _sent(cloud)[-1] == made["name"]
    assert not backup_copies.published(cloud.db)["copies"][-1]["server_only"]
    # The next night's goes, whatever was pressed before it.
    _press(cloud, server_only=True)
    cloud.night(1)
    assert len(_sent(cloud)) == 4


def test_the_portal_cant_keep_a_scheduled_backup_from_the_cloud(cloud, cfg, db):
    night(cloud.own, db, 0, run=False)
    db.execute("DELETE FROM tasks")
    nightly_backup.back_up_now(db, "someone", server_only=True)  # as the night's is due
    assert cloud._drain() == [] and _sent(cloud) == names(cfg)
    assert backup_copies.record(cloud.own)["copies"][0]["why"] == "scheduled"


def test_a_copy_that_failed_to_go_is_sent_again_when_asked(cloud, monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr(cloud_backups, "_upload", lambda *a: (_ for _ in ()).throw(cloud_backups.CloudError("No.")))
        assert cloud.night() == ["No."]
    assert cloud.minute() == [] and not cloud.state["copies"]  # not for an hour
    nightly_backup.send_newest_now(cloud.db, "someone")
    assert cloud._drain() == [] and len(cloud.state["copies"]) == 1


def test_a_button_doesnt_get_round_the_first_day(new_cloud):
    cloud = new_cloud
    cloud.night()
    _press(cloud, server_only=True)
    for ask in (nightly_backup.check_cloud_now, nightly_backup.test_cloud_now, nightly_backup.send_newest_now):
        ask(cloud.db, "someone")
        assert cloud._drain() == [] and not cloud.state["copies"] and not cloud.storage.names("/copies/")


def test_nothing_goes_to_new_storage_for_a_day(new_cloud, cfg):
    """Whoever got into the portal could point it at storage of their own."""
    cloud = new_cloud
    assert cloud.night() == []
    assert cloud.state["check"]["ok"] and not cloud.storage.names("/copies/") + cloud.storage.names("/history/")
    for who in (cloud.own, cfg):  # the copy on the server was made, and nothing is late
        health = cloud.health(who)
        assert health.status == "ok" and cloud.moved(who) == "Cloud backups were turned on"
        assert "Until then nothing goes there" in health.data["cloud_moved"]["fix"]
    cloud.night(1)
    assert len(cloud.state["copies"]) == 1 and cloud.moved() is None
    cloud.connect(bucket="another")
    cloud.storage.bucket = "another"
    Clock.at += timedelta(hours=1)
    cloud.night(2)
    assert "was changed" in cloud.moved() and not cloud.state["copies"] and cloud.state["check"]["ok"]
    cloud.night(3)
    assert len(cloud.state["copies"]) == 1


def test_someone_at_the_server_can_skip_the_wait(new_cloud, monkeypatch, capsys):
    cloud, said = new_cloud, []
    cloud.minute()
    for typed in ("no", "yes"):
        monkeypatch.setattr("builtins.input", lambda prompt="", typed=typed: typed)
        try:
            with monkeypatch.context() as patched:  # the command reads the time itself
                patched.setattr("datetime.datetime", Clock)
                cli.cmd_cloud_send_now(None, cloud.own)
        except SystemExit as exc:
            said.append(str(exc))
        cloud.night()
        assert bool(cloud.state["copies"]) == (typed == "yes")
    assert "Nothing was changed" in said[0] and cloud.public in capsys.readouterr().out
    # The next change waits again.
    cloud.connect(bucket="another")
    cloud.minute()
    assert cloud_backups.reader(cloud.state, Clock.at) is None
    with pytest.raises(SystemExit, match="worker's keys are"):
        cli.cmd_cloud_send_now(None, cloud.cfg)


@pytest.mark.parametrize("leaked", [False, True])
def test_a_new_recovery_key_waits_a_day_and_the_old_one_ends(cloud, cfg, tmp_path, leaked):
    cloud.night()
    cloud.night(1)
    old, (cloud.recovery, cloud.public) = cloud.recovery, cloud_backups.new_identity()
    cloud.connect(secret=None, leaked=leaked)
    Clock.at += timedelta(hours=1)
    cloud.night(2)
    for who in (cloud.own, cfg):
        assert "recovery key for cloud backups was changed" in cloud.moved(who) and cloud.health(who).status == "ok"
    if leaked:  # nothing more that the old one opens
        assert len(cloud.state["copies"]) == 2
    else:  # or there'd be a day with no copy
        assert len(cloud.state["copies"]) == 3
        assert _opens(cloud, cloud.state["copies"][-1], old, tmp_path) == {"database", "keys"}
        assert _opens(cloud, cloud.state["copies"][-1], cloud.recovery, tmp_path) == set()
    cloud.night(3)
    assert cloud.health().status == "ok"
    assert _opens(cloud, cloud.state["copies"][-1], cloud.recovery, tmp_path) == {"database", "keys"}
    assert _opens(cloud, cloud.state["copies"][-1], old, tmp_path) == set()
    # Turning it off is told as well.
    cloud_backups.disconnect(cloud.db)
    cloud.minute()
    assert cloud.moved() == "Cloud backups were turned off"


@pytest.mark.parametrize("leaked", [False, True])
def test_putting_the_recovery_key_back_after_a_break_in(cloud, tmp_path, leaked):
    """Someone changes it to theirs, and the team changes it back within the day: theirs never opens anything, and no
    copy is missed."""
    cloud.night()
    cloud.night(1)
    theirs, public = cloud_backups.new_identity()
    cloud.connect(secret=None, recovery_public=public)
    cloud.minute()
    cloud.connect(secret=None, leaked=leaked)
    cloud.night(2)
    assert len(cloud.state["copies"]) == 3
    for copy in cloud.state["copies"]:
        assert _opens(cloud, copy, theirs, tmp_path) == set()
        assert _opens(cloud, copy, cloud.recovery, tmp_path) == {"database", "keys"}


def test_every_administrator_is_told_of_each_change_whatever_the_settings(new_cloud, monkeypatch):
    """And even when it was made in the database, by nobody in the activity log."""
    cloud, sent = new_cloud, []
    monkeypatch.setattr(portal_alerts, "send", lambda app, conn, vault, url, items, also=(): sent.extend(items) or True)

    def told():
        sent.clear()
        portal_alerts.look(cloud.db, Clock.at, cloud.own)
        portal_alerts.send_pending(None, cloud.db, cloud.vault, cloud.own, Clock.at)
        return [(i.subject, i.detail, bool(i.data.get("stop"))) for i in sent]

    cloud.db.execute("INSERT INTO settings (key, value) VALUES ('alerts.portal', '')")
    cloud.minute()
    ((what, who, stop),) = told()
    assert "turned on, to the bucket backups at" in what and who == "the activity log doesn't say who did it" and stop
    cloud.minute()
    assert told() == []
    cloud.storage.down = True  # failing doesn't hide it
    cloud.connect(recovery_public=cloud_backups.new_identity()[1])
    audit(cloud.db, "boss", "backup_recovery_key_changed")
    cloud.minute()
    ((what, who, stop),) = told()
    assert "recovery key that opens cloud backups was changed" in what and who.startswith("by boss") and stop
    cloud_backups.disconnect(cloud.db)
    cloud.minute()
    assert [(w, s) for w, _, s in told()] == [("Cloud backups were turned off", False)]


def test_the_day_starts_again_after_a_lockdown(new_cloud):
    cloud = new_cloud
    cloud.night()
    gate.close(cloud.own.data_dir, gate.LOCKDOWN, "boss")
    for day in (1, 2):
        cloud.night(day)
    assert cloud.state["copies"] is None
    gate.lift(cloud.own.data_dir, gate.LOCKDOWN)
    cloud.minute()
    assert cloud.state["copies"] is None and "turned on" in cloud.moved() and cloud.health().status == "ok"
    cloud.night(3)
    cloud.night(4)
    assert cloud.state["copies"]


def test_a_new_recovery_key_opens_the_whole_copy_history_included(cloud, tmp_path):
    cloud.night()
    private, public = cloud_backups.new_identity()
    cloud.connect(recovery_public=public)
    cloud.night(1)
    cloud.night(2)
    cloud_backups.fetch(cloud.store, cloud.state["copies"][-1], [_identity(private)], tmp_path)
    assert (tmp_path / "events" / "signins" / "2026-11.db.gz").exists()


def test_turning_it_off_and_on_again_finds_the_copies_already_there(cloud):
    cloud.night()
    was, first = cloud_backups.destination(cloud.db)["folder"], cloud.state["copies"][0]
    cloud_backups.disconnect(cloud.db)
    cloud.night(1)
    assert len(cloud.storage.names(".db.gz.age")) == 2  # the first night's and its history
    cloud.connect()
    cloud.dont_wait()
    cloud.night(2)
    assert cloud_backups.destination(cloud.db)["folder"] == was
    assert cloud.state["copies"][0]["file"] == first["file"] and len(cloud.state["copies"]) == 3
    cloud.connect(bucket="another")
    assert cloud_backups.destination(cloud.db)["folder"] != was


def test_a_copy_known_by_a_stolen_keys_signature_alone_is_never_restored(cloud, cfg):
    cloud.night()
    (real,) = cloud.state["copies"]
    where = cloud_backups.destination(cloud.db)["folder"]
    planted = {k: v for k, v in real.items() if k != "manifest"}
    planted |= {"name": "officesentry-20991231-000000.db.gz", "made_at": cloud_backups.iso(Clock.at)}
    signed = _signer(cloud).sign(planted, backup_signing.CLOUD)
    cloud.storage.put(f"{where}/copies/officesentry-20991231-000000.json", signed.encode())
    cloud_backups.disconnect(cloud.db)
    cloud.minute()
    cloud.connect()
    cloud.dont_wait()
    assert cloud.night(1) == []  # connected again, it goes by the signatures
    *found, own = [c["name"] for c in cloud.state["copies"]]
    assert sorted(found) == sorted([real["name"], planted["name"]])
    assert backup_signing.rotate(cloud.own, distrust_old=True)
    backup_copies.distrust(cloud.db, cloud.own)
    record = backup_copies.record(cloud.own)
    assert [restoring._facts(record, n)[1] is None for n in (planted["name"], real["name"], own)] == [True, True, False]
    assert [c["name"] for c in backup_copies.published(cloud.db)["cloud"]["copies"]] == [own]
    # They're still tidied up in time, and aren't reported as somebody else's files.
    assert cloud.night(2) == [] and not cloud.state["strangers"]
    assert [bool(c.get("distrusted")) for c in cloud.state["copies"]].count(True) == 2 == len(cloud.state["copies"]) - 2
    for day in (400, 401):
        assert cloud.night(day) == []
    assert not {planted["name"], real["name"]} & {c["name"] for c in cloud.state["copies"]}
    assert not cloud.storage.objects.get(planted["file"]["key"])


def test_a_key_distrusted_while_a_copy_is_being_sent(cloud, monkeypatch):
    cloud.night()
    cloud_backups.disconnect(cloud.db)
    cloud.minute()
    cloud.connect()
    cloud.dont_wait()
    upload = cloud_backups._upload

    def slow(*args):
        made = upload(*args)
        backup_signing.rotate(cloud.own, distrust_old=True)
        backup_copies.distrust(cloud.db, cloud.own)
        return made

    monkeypatch.setattr(cloud_backups, "_upload", slow)
    cloud.night(1)
    old, new = cloud.state["copies"]
    assert old["distrusted"] and not new.get("distrusted")  # one it found, and one it stored


def test_a_copy_known_by_a_stolen_keys_signature_isnt_restored_from_where_the_worker_sent_it(cloud, cfg):
    cloud.night()
    real = folder(cfg) / cloud.state["copies"][0]["name"]
    planted = real.with_name("officesentry-20261201-000000.db.gz")
    shutil.copy(real, planted)
    facts = json.loads(backup_signing.beside(real).read_text(encoding="utf-8"))
    facts = {k: v for k, v in facts.items() if k not in ("signature", "key")}
    facts |= {"name": planted.name, "made_at": cloud_backups.iso(Clock.at)}
    backup_signing.beside(planted).write_text(_signer(cloud).sign(facts), encoding="utf-8")
    backup_copies.look(cloud.db, cloud.own)
    cloud.minute()
    assert planted.name in [c["name"] for c in cloud.state["copies"]]  # sent, as the newest there is
    assert backup_signing.rotate(cloud.own, distrust_old=True)
    backup_copies.distrust(cloud.db, cloud.own)
    record = backup_copies.record(cloud.own)
    assert restoring._facts(record, planted.name) == (None, None, False)
    assert restoring._facts(record, real.name)[1] is not None  # made and stored by the worker


def test_distrusted_copies_never_take_the_place_of_others():
    def copy(name, made_at, **also):
        return {"name": name, "made_at": f"{made_at}T00:00:00Z", **also}

    ours = [copy("a", "2026-06-02"), copy("b", "2026-06-20"), copy("c", "2026-12-20")]
    doubted = [copy(n, d, distrusted=True) for n, d in (("a", "2026-06-01"), ("x", "2025-01-01"), ("y", "2099-01-01"))]
    staying, longer = cloud_backups.kept([*ours, *doubted], NIGHT)
    assert [id(c) for c in staying] == [id(c) for c in (ours[0], ours[2], doubted[0])] and longer == {"a", "c"}


@pytest.mark.parametrize(
    "how, says",
    [
        ("wrong secret", "refused the "),
        ("wrong key", "doesn't know that key ID"),
        ("wrong bucket", "no bucket with that name|Check the container's name"),
        ("down", "Couldn't reach the storage"),
        ("not public", "only go to storage on the internet"),
    ],
)
def test_the_check_says_whats_wrong(cloud, monkeypatch, storage_kind, how, says):
    if (storage_kind, how) == ("azure", "wrong key"):
        pytest.skip("a SAS token has no key ID")
    if how == "down":
        cloud.storage.down = True
    elif how == "not public":
        monkeypatch.undo()
        monkeypatch.setattr(s3.outbound, "resolve", lambda host, port: ["10.0.0.5"])
    else:
        cloud.connect(
            **{"wrong secret": {"secret": "x"}, "wrong key": {"key_id": "NO"}, "wrong bucket": {"bucket": "other"}}[how]
        )
    result = cloud_backups.check(cloud.db, cloud.own, cloud.vault)
    assert not result["ok"] and re.search(says, result["error"])


@pytest.mark.parametrize("how", ["no locks", "ignores locks"])
def test_storage_that_cant_lock_works_and_says_it_isnt_protected(cloud, monkeypatch, how):
    if how == "no locks":
        cloud.storage.locks = False
    else:
        put = cloud.storage.put
        monkeypatch.setattr(cloud.storage, "put", lambda key, data, locked=None: put(key, data))
        monkeypatch.setattr(type(cloud.store), "extend", lambda *a: None)
    assert cloud.night() == []
    assert cloud.state["check"]["ok"] and not cloud.state["check"]["protected"]
    assert cloud.state["copies"][0]["file"]["until"] is None


def test_the_check_tries_the_lock(cloud):
    result = cloud_backups.check(cloud.db, cloud.own, cloud.vault)
    assert (result["ok"], result["protected"], result["unsure"]) == (True, True, "")
    ((key, versions),) = cloud.storage.objects.items()  # the one stored over it is gone again
    assert "/check/" in key and len(versions) == 1 and versions[0]["locked"] >= Clock.at + 30 * DAY


@pytest.mark.parametrize("how", ["replaced", "no id"])
def test_a_lock_on_a_file_that_can_be_replaced_is_worth_nothing(cloud, monkeypatch, how):
    put = type(cloud.store).put

    def replacing(self, key, *args):
        if how == "replaced" and "/check/" in key:
            cloud.storage.objects.pop(key, None)
        version = put(self, key, *args)
        return version if how == "replaced" else ""

    monkeypatch.setattr(type(cloud.store), "put", replacing)
    result = cloud_backups.check(cloud.db, cloud.own, cloud.vault)
    assert result["ok"] and not result["protected"] and "doesn't keep versions" in result["why"]


def test_a_lock_that_cant_be_tried_is_used_and_said_to_be_unconfirmed(cloud):
    cloud.storage.can_delete = False  # locked or not: so it says nothing about the lock
    assert cloud.night() == []
    result = cloud.state["check"]
    assert result["ok"] and result["protected"] and "without a lock either" in result["unsure"]
    assert cloud.state["copies"][0]["file"]["until"]
    cloud.storage.can_delete = True
    assert cloud_backups.check(cloud.db, cloud.own, cloud.vault)["unsure"] == ""


def test_storage_that_stops_answering_while_the_lock_is_tried_confirms_nothing(cloud, monkeypatch):
    def busy(*args):
        raise s3.StorageError("The storage is busy.", "ServerBusy", 503)

    monkeypatch.setattr(type(cloud.store), "delete", busy)
    result = cloud_backups.check(cloud.db, cloud.own, cloud.vault)
    assert (result["ok"], result["protected"], result["error"]) == (False, False, "The storage is busy.")


def test_a_key_that_cant_delete_is_said(cloud):
    cloud.night()
    cloud.storage.can_delete = False
    for day in range(10, 60, 10):
        cloud.night(day)
    assert cloud.state["stuck"] > 0 and cloud.state["last"]["ok"]


def test_a_storage_that_stays_down_is_told_after_three_tries(cloud, cfg):
    cloud.night()
    cloud.storage.down = True
    assert "Couldn't reach" in cloud.night(1)[0]
    assert cloud.minute() == [] and cloud.health().status == "ok"  # an hour apart, and once is nobody's problem
    for _ in range(2):
        Clock.at += timedelta(hours=1)
        assert "Couldn't reach" in cloud.minute()[0]
    for who in (cloud.own, cfg):
        assert cloud.health(who).summary == "The last cloud backup failed"
    cloud.storage.down = False
    Clock.at += timedelta(hours=1)
    assert cloud.minute() == [] and cloud.health().status == "ok" and len(cloud.state["copies"]) == 2


def test_a_backup_changed_on_the_server_is_never_sent(cloud, cfg, db):
    cloud.night()
    backup_copies.make(db, cloud.own, "asked")
    path = folder(cfg) / names(cfg)[-1]
    was = path.stat()
    path.write_bytes(b"x" * was.st_size)
    # As if it happened after the worker last looked.
    found = backup_copies.record(cloud.own)
    assert found["copies"][-1]["state"] == "ok"
    assert "was changed on this server" in cloud.minute()[0]
    assert len(cloud.state["copies"]) == 1


def test_only_the_worker_reads_the_storage_key(cloud, cfg, db):
    d = cloud_backups.destination(db)
    assert tenant_keys.is_sealed(d["secret_enc"]) and "storage-secret" not in d["secret_enc"]
    with pytest.raises(cloud_backups.CloudError, match="can't be opened"):
        cloud_backups.bucket(d, cloud.portal)
    # Moved to an address of someone else's, it doesn't open either.
    cloud.connect(secret=None, endpoint="https://s3.evil.example")
    with pytest.raises(cloud_backups.CloudError, match="Enter it again"):
        cloud_backups.bucket(cloud_backups.destination(db), cloud.vault)


def test_changing_the_worker_key_keeps_the_storage_key_and_old_copies_open(cloud, cfg, db):
    cloud.night()
    old = cloud_backups.openers(cloud.own)
    tenant_keys.rotate(db, cloud.vault, cloud.own)
    assert cloud_backups.rotate_opener(cloud.own)
    assert len(cloud_backups.openers(cloud.own)) == 2 and str(cloud_backups.openers(cloud.own)[1]) == str(old[0])
    cloud.vault = Vault(cfg.encryption_keys, tenant_keys.read(cloud.own))
    assert cloud.night(1) == [] and len(cloud.state["copies"]) == 2
    assert cloud_backups.test(db, cloud.own, cloud.vault)["ok"]


def test_big_files_go_up_in_parts(cloud, monkeypatch, tmp_path, storage_kind):
    monkeypatch.setattr(s3, "PART", 1000)
    big = tmp_path / "big"
    big.write_bytes(os.urandom(4500))
    store = cloud.store
    version = store.put("x/big", big, Clock.at + DAY, backups.digest(big))
    assert store.read("x/big", version) == big.read_bytes()
    with pytest.raises(s3.StorageError, match="changed on this server"):
        store.put("x/other", big, None, "0" * 64)
    assert not cloud.storage.names("x/other")
    assert not cloud.storage.uploads or storage_kind == "azure"  # which forgets them by itself, after a week


def test_a_long_list_is_read_whole(cloud):
    for n in range(250):
        cloud.storage.put(f"y/{n:03}", b"x")
    assert len(list(cloud.store.versions("y/"))) == 250


@pytest.mark.parametrize(
    "address",
    ["http://s3.example", "https://user@s3.example", "https://s3.example/x", "https://s3.example:22", "https://[", ""],
)
def test_addresses_that_arent_storage(address):
    assert s3.endpoint_problem(address)


def test_a_recovery_key_with_a_typing_mistake():
    public = cloud_backups.new_identity()[1]
    assert cloud_backups.recipient_problem(public) is None
    wrong = public[:-1] + ("q" if public[-1] != "q" else "p")
    assert "mistake" in cloud_backups.recipient_problem(wrong)
    assert "age1" in cloud_backups.recipient_problem("AGE-SECRET-KEY-1ABC")


# -- Changes the worker would have missed, and files that aren't its own ---------------------------------------------


def test_storage_turned_off_and_connected_again_at_once_starts_the_day_again(new_cloud):
    """The worker looks once a minute. Whoever was stopped connects the same storage again before it does."""
    cloud = new_cloud
    cloud.minute()
    told = cloud.state["since"]
    Clock.at += 2 * timedelta(hours=1)
    cloud_backups.disconnect(cloud.db)
    cloud.connect()  # the same address, bucket, folder and recovery key
    cloud.minute()
    assert cloud.state["since"] != told and not cloud.state["ready"]
    Clock.at += DAY - timedelta(hours=1)  # a day after the first time, not after this one
    cloud.night()
    assert not cloud.storage.names("/copies/")


def test_a_recovery_key_put_back_and_changed_again_between_two_looks_is_a_change(cloud):
    cloud.night()
    _, theirs = cloud_backups.new_identity()
    cloud.connect(secret=None, recovery_public=theirs)
    cloud.minute()
    start = cloud.state["since"]
    Clock.at += timedelta(hours=2)
    cloud.connect(secret=None)  # the team puts theirs back...
    cloud.connect(secret=None, recovery_public=theirs)  # ...and it's changed again before the worker looks
    cloud.minute()
    assert cloud.state["since"] != start and cloud.state["changed"] == "key"
    assert cloud.state["reader"] == cloud.public  # and copies still open with the team's


def test_saving_the_same_storage_again_isnt_a_change(cloud):
    cloud.night()
    was = cloud.state["for"]
    cloud.connect(secret="another-secret", key_id="KEYID456", region="eu-test-2")  # noqa: S106
    cloud.minute()
    assert cloud.state["for"] == was


def test_files_stored_before_a_copy_dont_hide_it(cloud, monkeypatch):
    """Someone with the storage key stores enough look-alikes today that every later copy comes after them."""
    monkeypatch.setattr(cloud_backups, "LOOKED_AT", 50)
    cloud.night()
    folder = cloud_backups.destination(cloud.db)["folder"]
    for n in range(300):
        cloud.storage.put(f"{folder}/copies/officesentry-20200101-{n % 7:06}.json", b"x")
    cloud.night(1)
    cloud.night(2)
    assert len(cloud.state["copies"]) == 3
    said = []
    found, _ = cloud_restore.find(cloud.store, backup_signing.signer(cloud.own), said.append)
    assert len(found) == 3 and "50 stored first and the 50 stored last" in said[0]


def test_the_team_hears_of_files_somebody_else_stored_until_the_key_is_changed(cloud, cfg):
    cloud.night()
    assert cloud.state["strangers"] == 0 and "Somebody else" not in cloud.health().summary
    folder = cloud_backups.destination(cloud.db)["folder"]
    mine = cloud.state["copies"][0]["manifest"]
    (real,) = [v["data"] for v in cloud.storage.objects[mine["key"]]]
    cloud.storage.put(mine["key"], b"{}")  # another version of a real one
    cloud.storage.put(f"{folder}/copies/officesentry-20200101-000000.json", b"x")
    cloud.storage.put(mine["key"], real)  # the worker's own, stored when no answer came back: not a stranger's
    cloud.night(1)
    assert cloud.state["strangers"] == 2
    for who in (cloud.own, cfg):  # the worker, and the portal from what the worker published
        check = cloud.health(who)
        assert check.summary == "Somebody else has put files in your cloud backup storage", check.summary
        assert "2 files there say they are backups" in check.fix and "Make a new key" in check.fix
    # A new key at the provider, entered here: what was put there before is old news.
    cloud.storage.renew()
    cloud.connect()
    cloud.night(2)
    assert cloud.state["strangers"] == 0 and "Somebody else" not in cloud.health().summary
    Clock.at += timedelta(hours=1)
    cloud.storage.put(f"{folder}/copies/officesentry-20200101-000001.json", b"x")
    cloud.night(3)
    assert cloud.state["strangers"] == 1


def test_many_files_that_arent_the_workers_are_counted_without_reading_them(cloud, monkeypatch):
    cloud.night()
    folder = cloud_backups.destination(cloud.db)["folder"]
    for n in range(cloud_backups.STRAYS + 5):
        cloud.storage.put(f"{folder}/copies/officesentry-20200101-{n:06}.json", b"x")
    read = cloud_backups.s3.Bucket.read
    monkeypatch.setattr(
        cloud_backups.s3.Bucket, "read", lambda self, key, *a: 1 / 0 if "2020" in key else read(self, key, *a)
    )
    cloud.night(1)
    assert cloud.state["strangers"] == cloud_backups.STRAYS + 5


@pytest.mark.parametrize("odd", ["\r.evil.example", "\t", " ", "\x00", "\n", "/x", "@evil.example"])
def test_an_address_with_anything_unseen_in_it_isnt_saved(odd):
    assert s3.endpoint_problem("https://s3.good.example" + odd)
    assert s3.endpoint_problem("https://s3.good.example:9000/") is None
    assert s3.endpoint_problem("https://[2001:db8::1]:9000") is None
