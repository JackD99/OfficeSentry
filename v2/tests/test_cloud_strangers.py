"""The alert about files in the cloud storage that aren't the worker's own (``cloud_backups._strangers``)."""

import pytest

from officesentry import backup_signing, cloud_backups, cloud_restore
from tests.test_backup_copies import worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import cloud  # noqa: F401 (a fixture)


def folder(c):
    return cloud_backups.destination(c.db)["folder"]


@pytest.mark.parametrize("body", [b"", b"\xff\xfe\x00", b"[1]", b'{"kind": 1}', b"x" * (5 * 2**20), b'"a"'])
def test_any_stray_is_counted_and_never_fails_the_copy(cloud, body):  # noqa: F811
    cloud.night()
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000000.json", body)
    assert cloud.night(1) == []
    assert cloud.state["strangers"] == 1 and len(cloud.state["copies"]) == 2
    assert cloud.health().status != "ok"


def test_a_real_manifest_stored_again_under_other_names(cloud):  # noqa: F811
    """Someone with the storage key reads a signed manifest and stores it again. A few pass as the worker's own lost
    answers, which is harmless: they hide nothing. Enough to hide anything are counted."""
    cloud.night()
    real = cloud.state["copies"][0]["manifest"]
    text = cloud.store.read(real["key"], real["version"])
    for n in range(5):
        cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-{n:06}.json", text)
    cloud.night(1)
    assert cloud.state["strangers"] == 0
    for n in range(5, 35):
        cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-{n:06}.json", text)
    cloud.night(2)
    assert cloud.state["strangers"] == 35
    found, _ = cloud_restore.find(cloud.store, backup_signing.signer(cloud.own), print)
    assert len(found) == 3


def test_turned_off_and_on_with_a_new_key_ends_it_too(cloud):  # noqa: F811
    """A team that turns cloud backups off and connects again with the new key, rather than using Change."""
    cloud.night()
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000000.json", b"x")
    cloud.night(1)
    assert cloud.state["strangers"] == 1
    cloud_backups.disconnect(cloud.db)
    cloud.minute()
    cloud.storage.key_id, cloud.storage.secret = "NEWKEY99", "s2"  # noqa: S105
    cloud.connect(secret="s2", key_id="NEWKEY99")  # noqa: S106
    cloud.dont_wait()
    cloud.night(2)
    assert cloud.state["strangers"] == 0
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000001.json", b"x")
    cloud.night(3)
    assert cloud.state["strangers"] == 1  # and it comes back for what's stored after


def test_what_was_seen_in_other_storage_says_nothing_about_this_one(cloud):  # noqa: F811
    cloud.night()
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000000.json", b"x")
    cloud.night(1)
    was = folder(cloud)
    cloud.storage.bucket = "another"
    cloud.connect(bucket="another")
    cloud.dont_wait()
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000000.json", b"x")
    cloud.night(2)
    assert folder(cloud) != was and cloud.state["strangers"] == 1


def test_a_folder_too_full_to_list_is_said_and_the_copy_still_counts(cloud, monkeypatch):  # noqa: F811
    cloud.night()
    monkeypatch.setattr(cloud_backups, "LOOK_PAGES", 1)  # the stand-in storage answers a hundred at a time
    for n in range(150):
        cloud.storage.put(f"{folder(cloud)}/copies/{n:04}", b"x")  # nothing a copy could be called
    assert cloud.night(1) == []
    assert len(cloud.state["copies"]) == 2 and cloud.state["strangers"] == 1000
    assert cloud.health().summary.startswith("Somebody else has put files")


def test_it_stays_while_the_key_is_the_same(cloud):  # noqa: F811
    cloud.night()
    cloud.storage.put(f"{folder(cloud)}/copies/officesentry-20200101-000000.json", b"x")
    cloud.night(1)
    cloud.night(2)
    assert cloud.state["strangers"] == 1
