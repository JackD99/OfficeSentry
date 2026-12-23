"""What someone with the storage key, the storage itself or the portal's database could try against the cloud copies."""

import json
from datetime import timedelta

import pytest
import requests

from officesentry import backup_copies, backup_signing, cloud_backups, cloud_restore, s3
from officesentry.db import transaction
from tests.fake_s3 import _error, _reply
from tests.test_backup_copies import Clock, worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import DAY, cloud  # noqa: F401 (a fixture)

# -- The row read twice -----------------------------------------------------------------------------------


@pytest.mark.parametrize("which", ["send", "check"])
def test_the_storage_that_was_noticed_is_the_one_used(cloud, monkeypatch, which):  # noqa: F811
    """The row is changed for one read, and put back before the worker looks whether it changed."""
    cloud.night()
    cloud.night(1)
    cloud.night(2)
    before = cloud.state["since"]
    theirs, public = cloud_backups.new_identity()
    real, reads = cloud_backups.destination, []

    def flipped(conn):
        reads.append(1)
        row = real(conn)
        return {**dict(row), "recovery_public": public, "folder": "officesentry-0000dead"} if len(reads) == 1 else row

    # Another good backup on this server, not sent yet.
    monkeypatch.setattr(cloud_backups, "due", lambda *a: None)
    cloud.night(3)
    monkeypatch.setattr(cloud_backups, "destination", flipped)
    if which == "send":
        cloud_backups.send(cloud.db, cloud.own, cloud.vault)
    else:
        cloud_backups.check(cloud.db, cloud.own, cloud.vault)
    used = cloud.storage.names("officesentry-0000dead")
    assert not used or cloud.state["since"] != before, f"sent without notice: {used}"


# -- A list somebody made long, or endless ------------------------------------------------------------------


def test_a_full_bucket_doesnt_hide_the_copies(cloud, monkeypatch):  # noqa: F811
    """Someone with the storage key fills the folder with names that sort first."""
    cloud.night()
    folder = cloud_backups.destination(cloud.db)["folder"]
    monkeypatch.setattr(cloud_backups, "LOOKED_AT", 200)
    Clock.at += timedelta(minutes=1)
    for n in range(450):  # names that could be a copy's too, all before the real one's
        cloud.storage.put(f"{folder}/copies/0{n:04}", b"x")
        cloud.storage.put(f"{folder}/copies/officesentry-20200101-{n:06}.json", b"x")
    said = []
    (found,), others = cloud_restore.find(cloud.store, backup_signing.signer(cloud.own), said.append)
    assert found["name"] == cloud.state["copies"][0]["name"] and others == 399 and "more than 400 files" in said[0]


def test_a_file_that_cant_be_read_doesnt_hide_the_others(cloud, monkeypatch):  # noqa: F811
    """One stored under the intruder's own encryption key, say: the storage refuses to give it out."""
    cloud.night()
    cloud.storage.put(f"{cloud_backups.destination(cloud.db)['folder']}/copies/officesentry-20200101-000000.json", b"x")
    real = cloud.storage._answer

    def answer(method, key, *rest):
        return _error(400, "InvalidRequest") if method == "GET" and "2020" in key else real(method, key, *rest)

    monkeypatch.setattr(cloud.storage, "_answer", answer)
    assert len(cloud_restore.find(cloud.store, backup_signing.signer(cloud.own), print)[0]) == 1


def test_a_list_that_never_ends_is_given_up(cloud, monkeypatch):  # noqa: F811
    asked = []

    def endless(query):
        asked.append(1)
        if len(asked) > 500:
            raise RuntimeError("still asking after 500 pages")
        return _reply(200, "<L><IsTruncated>true</IsTruncated><NextKeyMarker>a</NextKeyMarker></L>")

    monkeypatch.setattr(cloud.storage, "_list", endless)
    with pytest.raises((cloud_backups.CloudError, s3.StorageError)):
        list(cloud.store.versions("x/"))


class _Big:
    """A reply of 300 MB, and how much of it was read."""

    def __init__(self):
        self.left, self.given = 300 * 1024 * 1024, 0

    def read(self, n=-1, *a, **k):
        n = self.left if n is None or n < 0 else min(n, self.left)
        self.left -= n
        self.given += n
        return b"x" * n

    def close(self):
        pass


@pytest.mark.parametrize("status", [200, 403])
def test_an_answer_isnt_read_past_a_limit(cloud, monkeypatch, status):  # noqa: F811
    big = _Big()

    def reply(*a, **k):
        answer = requests.Response()
        answer.status_code, answer.raw = status, big
        return answer

    monkeypatch.setattr(cloud.storage, "request", reply)
    with pytest.raises((cloud_backups.CloudError, s3.StorageError)):
        list(cloud.store.versions("x/"))
    assert big.given <= 32 * 1024 * 1024, f"read {big.given // 1024 // 1024} MB into memory"


# -- Locks that stop working ----------------------------------------------------------------------------------


def test_storage_that_stops_locking_doesnt_get_a_new_copy_every_hour(cloud, monkeypatch):  # noqa: F811
    cloud.night()
    real = cloud.storage.put
    monkeypatch.setattr(cloud.storage, "put", lambda key, data, locked=None: real(key, data))
    monkeypatch.setattr(s3.Bucket, "extend", lambda *a: None)
    cloud.night(1)
    for _ in range(5):
        Clock.at += timedelta(hours=2)
        cloud.minute()
    name = backup_copies.good(backup_copies.record(cloud.own))[0]["name"].split(".")[0]
    versions = [v for k, vs in cloud.storage.objects.items() if name in k and k.endswith(".db.gz.age") for v in vs]
    assert len(versions) == 1
    assert not cloud.state["check"]["protected"] and "stopped locking" in cloud.state["check"]["why"]
    assert cloud.state["last"]["ok"] and cloud.state["copies"][-1]["file"]["until"] is None


# -- What has to hold, and does ------------------------------------------------------------------------------------


def test_a_changed_key_or_storage_restarts_the_day(cloud):  # noqa: F811
    cloud.night()
    cloud.night(1)
    assert cloud.state["copies"][-1]["keys"]
    cloud.connect(secret=None, recovery_public=cloud_backups.new_identity()[1])
    cloud.minute()
    cloud.night(2)
    assert cloud.state["since"] > cloud.state["copies"][0]["made_at"]


def test_turned_off_and_on_again_starts_the_day_again(cloud):  # noqa: F811
    cloud.night()
    cloud.night(1)
    with transaction(cloud.db):
        cloud_backups.disconnect(cloud.db)
    cloud.minute()
    Clock.at += DAY * 3
    cloud.connect()
    cloud.minute()
    assert Clock.at - timedelta(minutes=5) < cloud_backups.datetime.fromisoformat(cloud.state["since"])


def test_a_manifest_from_another_kind_of_signature_is_refused(cloud):  # noqa: F811
    """The worker signs backups with the same key. A signature for one kind never passes as the other."""
    cloud.night()
    keys = backup_signing.signer(cloud.own)
    facts = {k: v for k, v in cloud.state["copies"][0].items() if k not in ("manifest", "clients")}
    folder = facts["folder"]
    kinds = [v for k, v in vars(backup_signing).items() if k.isupper() and isinstance(v, (bytes, str))]
    others = [k for k in kinds if k != backup_signing.CLOUD]
    assert others
    for n, kind in enumerate(others):
        try:
            text = keys.sign({**facts, "name": facts["name"]}, kind)
        except Exception:  # noqa: S112 (not a kind of signature)
            continue
        assert keys.read(text, backup_signing.CLOUD) is None, n
    cloud.storage.put(f"{folder}/copies/zz.json", json.dumps(facts).encode())
    assert len(cloud_backups.catalogue(cloud.store, folder, keys)) == 1
