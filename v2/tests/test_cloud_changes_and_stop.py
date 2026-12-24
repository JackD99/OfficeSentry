"""Cloud backups against someone in the portal who is quicker than the worker's once-a-minute look, or who has the
storage key: changes made and undone between two looks, files stored before a copy, and the two stop buttons.
"""

import pytest

from officesentry import backup_signing, cloud_backups, cloud_restore, gate, portal_alerts
from tests.test_backup_copies import Clock, worker  # noqa: F401 (a fixture)
from tests.test_cloud_backup_pages import _connect, form  # noqa: F401 (a fixture)
from tests.test_cloud_backups import DAY, cloud, new_cloud  # noqa: F401 (fixtures)


def pending(db, cfg):
    return [i["subject"] for i in (portal_alerts._load(db, cfg) or {}).get("pending", [])]


# -- 1. A change the worker never sees ---------------------------------------------------------------------


def test_reconnected_straight_after_the_stop_button(form, client, db, worker):  # noqa: F811
    _connect(client, form)
    first = cloud_backups.notice(db, worker, cloud_backups.destination(db))
    told = len(pending(db, worker))
    client.application.test_client().post(f"/admin/backups/stop/{cloud_backups.stop_code(worker, first)}")
    assert cloud_backups.destination(db) is None
    _connect(client, form)  # the intruder's script, before the worker looks again
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    assert len(pending(db, worker)) > told, "nobody is told that it was connected again"


def test_reconnected_straight_after_a_stop_keeps_the_old_day(new_cloud):  # noqa: F811
    c = new_cloud
    c.minute()
    start = c.state["wait_from"]
    Clock.at += DAY - cloud_backups.timedelta(minutes=30)
    cloud_backups.disconnect(c.db)
    c.connect()
    c.minute()
    assert c.state["wait_from"] != start


def test_recovery_key_put_back_and_changed_again_between_looks(cloud):  # noqa: F811
    cloud.night()
    cloud.night(1)
    theirs = cloud_backups.new_identity()[1]
    cloud.connect(secret=None, recovery_public=theirs)
    cloud.minute()
    start, told = cloud.state["wait_from"], len(pending(cloud.db, cloud.own))
    Clock.at += DAY / 2
    cloud.connect(secret=None)  # the team puts it back
    cloud.connect(secret=None, recovery_public=theirs)  # and the intruder changes it again
    cloud.minute()
    assert cloud.state["wait_from"] != start and len(pending(cloud.db, cloud.own)) > told


# -- 2. Files stored before a copy ---------------------------------------------------------------------------


def test_files_stored_before_a_copy_dont_hide_it(cloud, monkeypatch):  # noqa: F811
    """Someone with the storage key stores enough look-alikes today, so that every later copy comes after them."""
    monkeypatch.setattr(cloud_backups, "LOOKED_AT", 50)
    folder = cloud_backups.destination(cloud.db)["folder"]
    for n in range(60):
        cloud.storage.put(f"{folder}/copies/officesentry-20200101-{n:06}.json", b"x")
    cloud.night()
    cloud.night(1)
    assert len(cloud.state["copies"]) == 2
    found, _ = cloud_restore.find(cloud.store, backup_signing.signer(cloud.own), print)
    assert len(found) == 2


# -- 3 and 4. The button in the alert ------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["%C3%A9", "x" * 5000, "%00", "%FF"])
def test_odd_codes(form, client, db, worker, code):  # noqa: F811
    _connect(client, form)
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    client.application.config["PROPAGATE_EXCEPTIONS"] = False
    client.application.testing = False
    for how in ("get", "post"):
        assert getattr(client.application.test_client(), how)(f"/admin/backups/stop/{code}").status_code == 404


def test_the_button_in_the_message_only_opens_the_stop_page(db):
    """What's waiting to be sent is kept in the database, which the portal can write."""
    one = portal_alerts.item("backups", "critical", "Cloud backups were turned on", "", "cloud:x")
    one.data["stop"] = ".evil.example/admin/backups/stop/" + "0" * 40
    link = portal_alerts.message("https://portal.example", [one]).link
    assert link.startswith("https://portal.example/"), link


# -- What has to hold, and does ------------------------------------------------------------------------------


def test_the_alerts_button_during_a_lockdown_and_after(form, client, db, worker):  # noqa: F811
    _connect(client, form)
    st = cloud_backups.notice(db, worker, cloud_backups.destination(db))
    path = f"/admin/backups/stop/{cloud_backups.stop_code(worker, st)}"
    anyone = client.application.test_client()
    data = client.application.extensions["officesentry.config"].data_dir
    gate.close(data, gate.LOCKDOWN, "boss")
    assert anyone.post(path).status_code == 503 and cloud_backups.destination(db) is not None
    gate.lift(data, gate.LOCKDOWN)
    r = anyone.get(path)
    assert r.status_code == 200 and r.headers["Referrer-Policy"] in ("same-origin", "no-referrer")
    assert anyone.post(path).status_code == 200


def test_the_button_only_stops_the_change_it_was_sent_for(form, client, db, worker):  # noqa: F811
    _connect(client, form)
    st = cloud_backups.notice(db, worker, cloud_backups.destination(db))
    old = cloud_backups.stop_code(worker, st)
    _connect(client, form, bucket="other-bucket")
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    assert client.application.test_client().post(f"/admin/backups/stop/{old}").status_code == 404
    assert cloud_backups.destination(db) is not None


def test_the_stop_button_wants_a_csrf_token(worker, db, cfg):  # noqa: F811
    from dataclasses import replace

    from officesentry.web import create_app

    app = create_app(replace(cfg, extra={}))
    assert app.test_client().post("/admin/backups/stop/" + "0" * 40).status_code == 400


def test_key_changed_back_on_the_page_with_reasons(form, client, db, worker):  # noqa: F811
    """Whatever reasons are given, the other key never opens a copy."""
    _connect(client, form)
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    cloud_backups.skip_wait(db, worker, cloud_backups.destination(db))
    theirs = cloud_backups.new_identity()[1]
    for a in ("lost", "leaked"):
        for b in ("lost", "leaked"):
            client.post("/admin/backups/recovery-key", data={"recovery_public": theirs, "why": a})
            cloud_backups.notice(db, worker, cloud_backups.destination(db))
            client.post("/admin/backups/recovery-key", data={"recovery_public": form["recovery_public"], "why": b})
            st = cloud_backups.notice(db, worker, cloud_backups.destination(db))
            for later in (0, 2):
                r = cloud_backups.reader(st, cloud_backups.datetime.now(cloud_backups.UTC) + later * DAY)
                assert r in (None, form["recovery_public"]), (a, b, later)


def test_nothing_goes_to_new_storage_on_the_first_day(new_cloud):  # noqa: F811
    c = new_cloud
    c.night()
    assert c.storage.names(".age") == [] and c.state["copies"] is None
    Clock.at += DAY
    c.night(1)
    assert c.state["copies"]
