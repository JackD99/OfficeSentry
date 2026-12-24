"""What's Azure's own in cloud storage (azure_blob.py): its SAS tokens, and connecting it. Everything else about cloud
backups is tested against both kinds of storage, in test_cloud_backups.py and test_cloud_log.py."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import azure_blob, cloud_backups, s3
from tests.conftest import login, make_user
from tests.fake_azure import ENDPOINT, sas
from tests.test_backup_copies import NIGHT, Clock, worker  # noqa: F401 (a fixture)
from tests.test_cloud_backup_pages import _connect, form  # noqa: F401 (a fixture)
from tests.test_cloud_backups import cloud, new_cloud  # noqa: F401 (fixtures)

NOW = datetime(2026, 12, 23, tzinfo=UTC)
AZURE = {"endpoint": "msptest.blob.core.windows.net", "bucket": "backups", "key_id": "", "region": ""}


@pytest.fixture
def storage_kind():
    return "azure"


@pytest.mark.parametrize(
    "token, says",
    [
        ("Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq==", "own key can't be used"),
        (sas(sr="", ss="b", srt="co"), "isn't for a container"),  # the whole account
        (sas(sr="b"), "isn't for a container"),
        (sas("rl"), "doesn't allow Write, Delete, Delete version, Immutable storage"),
        (sas("rwdl"), "doesn't allow Delete version, Immutable storage"),
        (sas(ends="2026-12-22"), "has ended"),
        (sas(ends="2027-01-10"), "ends too soon"),
        (sas(ends="2026-12-29T10:00:00Z", skoid="x"), "user delegation key"),
        (sas(ends=""), "doesn't say when it ends"),
        (sas() + " and more", "isn't a SAS token"),
    ],
)
def test_a_token_that_reaches_too_far_or_not_far_enough_is_refused(token, says):
    assert says in azure_blob.token_problem(token, NOW)


def test_a_token_that_will_do():
    assert azure_blob.token_problem(sas(), NOW) is None
    assert azure_blob.token_problem(sas("", "", si="backups"), NOW) is None  # a stored access policy says the rest
    # To get copies back with, once, it only has to read, today.
    short = sas("rl", ends="2026-12-23T04:00:00Z", skoid="x")
    assert azure_blob.token_problem(short, NOW, reading=True) is None
    assert "Read" in azure_blob.token_problem(sas("wl"), NOW, reading=True)


def test_what_people_paste():
    assert azure_blob.token(f" ?{sas()}\n") == sas() == azure_blob.token(f"{ENDPOINT}/backups?{sas()}")


def test_what_is_kept_of_a_token_in_the_clear_says_when_it_ends_and_no_more():
    key = azure_blob.key_id(sas())
    assert key.endswith("-ends-2028-12-31") and azure_blob.ends(key) == datetime(2028, 12, 31, tzinfo=UTC)
    assert key != azure_blob.key_id(sas(sig="b3RoZXI%3D")) and "sig" not in key  # the one after it, ending the same day
    assert azure_blob.ends(azure_blob.key_id(sas("", "", si="backups"))) is None
    for other in ("KEYID123", "", "0031234567890ab-ends-2028-12-31", "01234567-ends-2028-99-99"):
        assert azure_blob.ends(other) is None


def test_connecting_it(form, client, db):  # noqa: F811
    assert _connect(client, form, **AZURE, secret=f"{ENDPOINT}/backups?{sas()}").status_code == 302
    d = cloud_backups.destination(db)
    assert (d["provider"], d["endpoint"], d["region"]) == ("azure", ENDPOINT, "msptest")
    assert azure_blob.ends(d["key_id"]) and "sig=" not in "\n".join(db.iterdump())
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Azure Blob Storage" in page and "31 December 2028" in page and "Bucket: backups" in page
    assert "Region:" not in page and "sig=" not in page
    assert "hasn&#39;t been tried with a real Azure account" in page.replace("hasn't", "hasn&#39;t")
    # Saved again without the token, it's kept; for another container it has to be entered again.
    again = AZURE | {"key_id": d["key_id"], "secret": ""}
    assert _connect(client, form, **again).status_code == 302
    assert cloud_backups.destination(db)["secret_enc"] == d["secret_enc"]
    assert _connect(client, form, **again | {"bucket": "other"}).status_code == 400


def test_the_page_says_what_the_check_could_confirm(cloud, client, db):  # noqa: F811
    make_user(db, "admin")
    login(client, "admin")

    def page():
        cloud_backups.check(cloud.db, cloud.own, cloud.vault)
        return client.get("/admin/backups").get_data(as_text=True)

    assert "30 days, checked" in (sure := page()) and "neither replaced nor deleted" in sure
    cloud.storage.can_delete = False
    assert "30 days, not confirmed" in (unsure := page()) and "Lock not confirmed" in unsure
    assert "neither replaced nor deleted" not in unsure and "Nobody can delete" not in unsure


@pytest.mark.parametrize(
    "changes, says",
    [
        ({"bucket": "my.bucket"}, "isn&#39;t a container name"),
        ({"secret": sas("rl")}, "doesn&#39;t allow Write"),
        ({"endpoint": f"{ENDPOINT}/backups?{sas()}"}, "Use only the server"),
    ],
)
def test_a_token_is_never_sent_back(form, client, db, changes, says):  # noqa: F811
    answer = _connect(client, form, **AZURE | {"secret": sas()} | changes)
    page = answer.get_data(as_text=True)
    assert answer.status_code == 400 and says in page and "sig=" not in page
    assert cloud_backups.destination(db) is None


def test_the_team_is_told_a_month_before_the_token_ends(cloud):  # noqa: F811
    cloud.storage.secret = sas(ends=f"{NIGHT + timedelta(days=45):%Y-%m-%d}")
    cloud.connect()
    cloud.dont_wait()
    cloud.night()
    assert "key for the cloud storage" not in cloud.health().summary
    cloud.night(20)
    for who in (cloud.own, cloud.cfg):
        assert cloud.health(who).summary.startswith("The key for the cloud storage ends on ")
        assert "Make a new SAS token" in cloud.health(who).fix
    cloud.storage.secret = sas()
    cloud.connect()
    cloud.minute()
    assert "key for the cloud storage" not in cloud.health().summary


def test_a_token_is_never_in_what_a_refusal_says(cloud):  # noqa: F811
    cloud.storage.renew()  # the old one stops working
    (error,) = cloud.night()
    assert "refused the SAS token" in cloud.state["check"]["error"] and "sig=" not in error + str(cloud.state)
    cloud.storage.down = True
    assert "sig=" not in "".join(cloud.night(1)) + str(cloud.state)


def test_the_newest_version_can_be_deleted_too_and_what_is_gone_is_no_error(cloud):  # noqa: F811
    store = cloud.store
    first, second = store.put("x/a", b"1"), store.put("x/a", b"2")
    store.delete("x/a", second)
    assert [(v.key, v.id) for v in store.versions("x/")] == [("x/a", first)]
    store.delete("x/a", first)
    store.delete("x/a", first)
    assert list(store.versions("x/")) == []


def test_when_a_file_was_stored_is_when_its_version_was_made(cloud):  # noqa: F811
    """The date Azure shows for a file moves when somebody changes what's said about it (fake_azure gives today's)."""
    cloud.store.put("x/a", b"1")
    (v,) = cloud.store.versions("x/")
    assert v.modified == cloud_backups.iso(Clock.at)


def test_a_lock_is_only_ever_one_nobody_can_take_off(cloud):  # noqa: F811
    until = Clock.at + timedelta(days=1)
    version = cloud.store.put("x/a", b"1", until)
    with pytest.raises(s3.StorageError):
        cloud.store.extend("x/a", version, until - timedelta(hours=2))
    assert cloud.storage.objects["x/a"][0]["locked"] >= until.replace(microsecond=0)


def test_only_azures_own_addresses_are_azures():
    for host in (
        "msptest.blob.core.windows.net",
        "msptest.blob.core.usgovcloudapi.net",
        "a1b.z06.blob.storage.azure.net",
    ):
        assert cloud_backups.provider_of(f"https://{host}")[0] == "azure"
    for host in ("msptest.blob.core.windows.net.example", "blob.core.windows.net", "x.y.blob.core.windows.net"):
        assert cloud_backups.provider_of(f"https://{host}")[0] == "other"
    with pytest.raises(s3.StorageError):
        azure_blob.Container("https://storage.example", "backups", sas())
