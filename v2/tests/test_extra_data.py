"""The extra detail (extra_data.py): kept for every client unless somebody switched it off."""

import dataclasses
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

from officesentry import day_pictures, events, extra_data, extra_data_delete, retention, store
from officesentry.auditlog import addon
from officesentry.collectors.base import RunContext
from officesentry.db import connect
from officesentry.reports import precomputed
from officesentry.snapshot import TenantSnapshot
from tests import extradata
from tests.conftest import login, make_user
from tests.test_restoring import install  # noqa: F401 (a fixture)

FIRST, SECOND, ADDON = "alert_details", "computer_apps", "admin_records"
DOCS = Path(__file__).parents[1] / "docs" / "what-office-sentry-reads.md"


def build(monkeypatch, *keys):
    """A release that reads ``keys`` and nothing else."""
    monkeypatch.setattr(
        extra_data, "ITEMS", tuple(dataclasses.replace(i, built=i.key in keys) for i in extra_data.ITEMS)
    )


@pytest.fixture
def clients(db, monkeypatch):
    build(monkeypatch, FIRST)
    return [store.create_tenant(db, name, f"{name}.example", None) for name in ("alpha", "bravo")]


def ctx(db, tenant_id):
    return RunContext(conn=db, run_id=0, tenant=store.get_tenant(db, tenant_id), graph=None)


def test_it_is_kept_for_every_client_and_noted_from_the_first_reading(db, clients):
    alpha, bravo = clients
    assert [ctx(db, t).keeps_extra(FIRST) for t in clients] == [True, True]
    assert extra_data.since(db, alpha, FIRST) is None  # nothing has been read yet
    extra_data.ensure(db, alpha, "2026-12-01T01:00:00Z")
    extra_data.ensure(db, alpha, "2026-12-02T01:00:00Z")
    assert extra_data.since(db, alpha, FIRST) == "2026-12-01T01:00:00Z" and extra_data.row_for(db, bravo) is None
    said = db.execute("SELECT username, tenant_id, detail FROM audit_log WHERE action = 'extra_data_on'").fetchall()
    assert [(r["username"], r["tenant_id"]) for r in said] == [("Office Sentry", alpha)] and FIRST in said[0]["detail"]


def test_something_a_later_release_adds_is_kept_from_then(db, clients, monkeypatch):
    alpha = clients[0]
    extra_data.ensure(db, alpha, ago(80))
    build(monkeypatch, FIRST, SECOND)
    assert extra_data.kept(db, alpha) == {FIRST, SECOND} and extra_data.since(db, alpha, SECOND) is None
    extra_data.ensure(db, alpha, ago(20))
    assert extra_data.since(db, alpha, FIRST) < extra_data.since(db, alpha, SECOND)


def test_what_this_release_does_not_read_is_never_kept(db, clients, monkeypatch):
    extra_data.ensure(db, clients[0])
    build(monkeypatch, SECOND)
    assert extra_data.kept(db, clients[0]) == {SECOND}


def test_changes_from_the_audit_log_come_with_it(db, clients, monkeypatch):
    alpha = clients[0]
    build(monkeypatch, FIRST, ADDON)
    assert extra_data.kept(db, alpha) == {FIRST}
    monkeypatch.setattr(addon, "shown", lambda conn, tenant_id: True)
    assert ctx(db, alpha).keeps_extra(ADDON)


@pytest.mark.parametrize("read_before", [True, False])
def test_switched_off_it_stays_off_until_somebody_switches_it_on(db, clients, monkeypatch, read_before):
    alpha, bravo = clients
    if read_before:
        extra_data.ensure(db, alpha)
    assert extra_data.stop(db, alpha, "sam") and not extra_data.stop(db, alpha, "sam")
    build(monkeypatch, FIRST, SECOND)  # not even when a release adds something
    extra_data.ensure(db, alpha)
    assert [ctx(db, t).keeps_extra(FIRST) for t in clients] == [False, True]
    assert extra_data.last_for(db, alpha)["stopped_by"] == "sam"
    extra_data.start(db, alpha, "priya")
    assert ctx(db, alpha).keeps_extra(FIRST) and extra_data.row_for(db, alpha)["told_by"] == "priya"


def test_an_upgrade_leaves_a_client_that_was_switched_off_alone(db, clients):
    """Rows as 2.30 left them: ticked then stopped, ticked, and never ticked."""
    alpha, bravo = clients
    db.execute(
        "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by, stopped_at, stopped_by)"
        " VALUES (?, ?, ?, 'priya', ?, 'priya')",
        (alpha, f'["{FIRST}"]', ago(80), ago(40)),
    )
    for t in clients:
        extra_data.ensure(db, t)
    assert [bool(extra_data.kept(db, t)) for t in clients] == [False, True]


def test_a_key_that_is_not_on_the_list_is_a_mistake(db, clients):
    with pytest.raises(StopIteration):
        ctx(db, clients[0]).keeps_extra("alert_detials")


def ago(hours):
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(db, tenant_id, hours):
    db.execute(
        "INSERT INTO runs (tenant_id, collector, trigger, status, created_at, started_at, finished_at)"
        " VALUES (?, 'security_alerts', 'schedule', 'succeeded', ?, ?, ?)",
        (tenant_id, ago(hours), ago(hours), ago(hours)),
    )


def test_a_report_says_why_it_has_none(db, clients):
    alpha = clients[0]

    def why(as_of=None):
        return extra_data.why_not(
            TenantSnapshot(db, store.get_tenant(db, alpha), as_of=as_of), FIRST, "security_alerts"
        )

    assert why() is None  # never read at all: the report says that itself
    _run(db, alpha, 90)
    assert why() == extra_data.NEXT
    db.execute(
        "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by, stopped_at, stopped_by)"
        " VALUES (?, ?, ?, 'priya', ?, 'priya')",
        (alpha, f'["{FIRST}"]', ago(80), ago(40)),
    )
    _run(db, alpha, 60)
    assert why() is None  # read while it was on, and shown until the next reading
    _run(db, alpha, 20)
    assert why() == extra_data.OFF
    extra_data.start(db, alpha, "priya")
    assert why() == extra_data.NEXT
    assert why(datetime.now(UTC) - timedelta(hours=50)) is None
    assert why(datetime.now(UTC) - timedelta(hours=10)) == extra_data.THEN


def test_rows_worked_out_ahead_are_worked_out_again(db, clients):
    tenant = store.get_tenant(db, clients[0])

    def seen():
        return precomputed.Rows(db, "checks", [tenant], datetime(2026, 12, 1, tzinfo=UTC)).fingerprint(tenant)

    before = seen()
    extradata.told(db, tenant["id"])
    on = seen()
    extra_data.stop(db, tenant["id"], "priya")
    assert len({before, on, seen()}) == 3


def test_what_clients_are_told_is_what_the_page_for_them_says():
    text = re.sub(r"\s+", " ", DOCS.read_text(encoding="utf-8"))
    missing = [i.key for i in extra_data.ITEMS if i.words not in text]
    assert not missing, "docs/what-office-sentry-reads.md has to say the same as extra_data.ITEMS"


def test_a_restore_keeps_who_is_switched_off_as_it_is_today(install, db, clients):  # noqa: F811
    """The copy has alpha on and bravo off. Charlie was off in it, and has been deleted since."""
    alpha, bravo = clients
    charlie = store.create_tenant(db, "charlie", "charlie.example", None)
    extradata.told(db, alpha)
    for t in (bravo, charlie):
        extra_data.stop(db, t, "priya")
        db.execute(
            "INSERT INTO audit_feeds (tenant_id, created_at, stopped_at, stopped_by) VALUES (?, ?, ?, 'priya')",
            (t, ago(9), ago(9)),
        )
    name = install.backup()
    extra_data.stop(db, alpha, "sam")
    extra_data.start(db, bravo, "sam")
    db.execute("DELETE FROM audit_feeds WHERE tenant_id = ?", (bravo,))
    db.execute("DELETE FROM tenants WHERE id = ?", (charlie,))
    assert install.restore(name)["state"] == "done"
    with closing(connect(install.cfg.db_path)) as after:
        assert [bool(extra_data.kept(after, t)) for t in clients] == [False, True]
        if store.get_tenant(after, charlie) is not None:
            assert not extra_data.kept(after, charlie) and addon.left_off(addon.row_for(after, charlie))
        assert addon.row_for(after, bravo) is None


# -- The pages ----------------------------------------------------------------------------------------------------


@pytest.fixture
def staff(client, db, clients):
    make_user(db, "admin")
    login(client, "admin")
    return client


def test_the_page_says_what_is_kept_and_switches_it_off(staff, db, clients):
    url = f"/tenants/{clients[0]}/extra-data"
    page = unescape(staff.get(url).get_data(as_text=True))
    assert extra_data.item(FIRST).words in page and extra_data.item(SECOND).words not in page
    staff.post(f"{url}/stop")
    assert not extra_data.kept(db, clients[0]) and "Switched off by admin" in staff.get(url).get_data(as_text=True)
    staff.post(url)
    assert extra_data.kept(db, clients[0]) == {FIRST}


def test_many_clients_at_once_and_only_those_chosen(staff, db, clients):
    third = store.create_tenant(db, "charlie", "charlie.example", None)
    every = (*clients, third)
    staff.post("/admin/extra-data", data={"client": [clients[0], third], "on": "0"})
    assert [bool(extra_data.kept(db, t)) for t in every] == [False, True, False]
    staff.post("/admin/extra-data", data={"client": [third], "on": "1"})
    assert [bool(extra_data.kept(db, t)) for t in every] == [False, True, True]


def test_an_upgraded_install_is_told_once(staff, db, clients):
    said = "Every report is now on for every client"
    assert said not in staff.get("/").get_data(as_text=True)  # a new install
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (extra_data.NOTICE,))
    assert said in staff.get("/").get_data(as_text=True)
    staff.post("/admin/extra-data/seen")
    assert said not in staff.get("/").get_data(as_text=True)


# -- Deleting what was kept ---------------------------------------------------------------------------------------

LATER = "a_list"


@pytest.fixture
def listed(monkeypatch, clients):
    """An item kept in a list of its own and a log of its own."""
    monkeypatch.setattr(
        extra_data,
        "ITEMS",
        (dataclasses.replace(extra_data.item(FIRST), built=True, kinds=(LATER,), logs=("audits",)),),
    )
    return clients


def _collected(db, tenant_id, day=0):
    """One night's collection of the client: its extra list, another list, and two logs."""
    at = (datetime.now(UTC) - timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%SZ")
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, trigger, status, created_at, started_at, finished_at)"
        " VALUES (?, 'security_alerts', 'schedule', 'succeeded', ?, ?, ?)",
        (tenant_id, at, at, at),
    ).lastrowid
    c = RunContext(conn=db, run_id=run, tenant=store.get_tenant(db, tenant_id), graph=None)
    c.objects(LATER, [("1", {"what": "extra"})])
    c.objects("alert", [("1", {"what": "always kept"})])
    key = events.tenant_key(db, tenant_id, create=True)
    events.add_audits(events.root(db), key, [{"id": f"a{day}", "activityDateTime": at}])
    events.add_signins(events.root(db), key, [{"id": f"s{day}", "createdDateTime": at}])
    events.save_coverage(db, tenant_id, events.Coverage("audits", since=1, read_to=2))
    return run


def _left(db, tenant_id):
    lists = db.execute(
        "SELECT kind, COUNT(*) FROM objects JOIN runs ON runs.id = run_id WHERE tenant_id = ? GROUP BY kind",
        (tenant_id,),
    ).fetchall()
    logs = events.counts(db, tenant_id, ("signins", "audits"))
    return {**dict(map(tuple, lists)), **logs}


ALL = {LATER: 2, "alert": 2, "signins": 2, "audits": 2}


def test_switching_off_can_delete_every_night_of_it_and_nothing_else(db, listed):
    for t in listed:
        extradata.told(db, t)
        for day in (1, 0):
            _collected(db, t, day)
    assert [_left(db, t) for t in listed] == [ALL, ALL]
    assert extra_data.stop(db, listed[0], "sam", delete=True) and extra_data_delete.waiting(db) == [listed[0]]
    extra_data_delete.forget(db, listed[0])
    assert _left(db, listed[0]) == {"alert": 2, "signins": 2, "audits": 0}
    assert events.coverage(db, listed[0], "audits").read_to is None
    assert _left(db, listed[1]) == ALL and not extra_data_delete.waiting(db)


def test_without_asking_what_was_kept_stays_and_can_still_be_deleted(db, listed):
    alpha = listed[0]
    extradata.told(db, alpha)
    _collected(db, alpha)
    extra_data.stop(db, alpha, "sam")
    assert not extra_data_delete.waiting(db) and extra_data_delete.forget(db, alpha) == 0
    assert _left(db, alpha)[LATER] == 1 and extra_data.held(db, alpha)
    assert extra_data.stop(db, alpha, "sam", delete=True)
    extra_data_delete.forget(db, alpha)
    assert LATER not in _left(db, alpha) and not extra_data.stop(db, alpha, "sam", delete=True)


def test_a_collection_going_on_then_cannot_put_it_back(db, listed):
    extradata.told(db, listed[0])
    run = _collected(db, listed[0])
    c = RunContext(conn=db, run_id=run, tenant=store.get_tenant(db, listed[0]), graph=None)
    assert c.keeps_extra(FIRST)
    extra_data.stop(db, listed[0], "sam", delete=True)
    extra_data_delete.forget(db, listed[0])
    c.objects(LATER, [("2", {})])
    c.objects("alert", [("2", {})])
    assert LATER not in _left(db, listed[0])
    assert [o["_kind"] for o in store.run_objects(db, run)] == ["alert", "alert"]


def test_told_again_before_it_was_deleted_only_the_old_goes(db, listed):
    alpha = listed[0]
    extradata.told(db, alpha)
    _collected(db, alpha, 3)
    extra_data.stop(db, alpha, "sam", delete=True)
    db.execute("UPDATE extra_data_told SET forget_at = ?", (ago(24),))
    extradata.told(db, alpha)
    _collected(db, alpha)
    extra_data_delete.forget(db, alpha)
    assert _left(db, alpha)[LATER] == 1 and extra_data.kept(db, alpha) == {FIRST}


def test_reports_stop_showing_it_as_soon_as_it_is_asked_for(db, listed):
    alpha = listed[0]
    db.execute(
        "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by) VALUES (?, ?, ?, 'priya')",
        (alpha, f'["{FIRST}"]', ago(80)),
    )
    _collected(db, alpha, 1)

    def why(as_of=None):
        return extra_data.why_not(TenantSnapshot(db, store.get_tenant(db, alpha), as_of), FIRST, "security_alerts")

    assert why() is None
    extra_data.stop(db, alpha, "sam", delete=True)
    assert why() == extra_data.OFF and why(datetime.now(UTC) - timedelta(hours=2)) == extra_data.GONE


def test_a_restore_that_brings_it_back_deletes_it_again(install, db, listed):  # noqa: F811
    extradata.told(db, listed[0])
    _collected(db, listed[0])
    name = install.backup()
    extra_data.stop(db, listed[0], "sam", delete=True)
    extra_data_delete.forget(db, listed[0])
    assert not extra_data_delete.waiting(db)
    assert install.restore(name)["state"] == "done"
    with closing(connect(install.cfg.db_path)) as after:
        assert _left(after, listed[0])[LATER] == 1 and extra_data_delete.waiting(after) == [listed[0]]
        extra_data_delete.forget(after, listed[0])
        assert _left(after, listed[0]) == {"alert": 1, "signins": 1, "audits": 0}


def test_a_restore_leaves_what_was_kept_since_they_were_told_again(install, db, listed):  # noqa: F811
    alpha = listed[0]
    extradata.told(db, alpha)
    extra_data.stop(db, alpha, "sam", delete=True)
    db.execute("UPDATE extra_data_told SET forget_at = ?, forgotten_at = ?", (ago(100), ago(100)))
    extradata.told(db, alpha)
    _collected(db, alpha, 1)
    name = install.backup()
    assert install.restore(name)["state"] == "done"
    with closing(connect(install.cfg.db_path)) as after:
        assert extra_data_delete.waiting(after) == [alpha]
        extra_data_delete.forget(after, alpha)
        assert _left(after, alpha) == {LATER: 1, "alert": 1, "signins": 1, "audits": 1}
        assert not extra_data_delete.waiting(after)


def test_a_read_by_day_is_deleted_from_as_well(db, listed):
    """The night before it had none: the client was told since."""
    alpha = listed[0]
    run = _collected(db, alpha)
    extradata.told(db, alpha)
    found = {LATER: {"1": {"what": "extra"}}, "alert": {"2": {"what": "always kept"}}}
    day_pictures.save(db, alpha, "security_alerts", run, datetime.now(UTC), found, {})
    extra_data.stop(db, alpha, "sam", delete=True)
    extra_data_delete.forget(db, alpha)
    picture = day_pictures.of(db, alpha, {"security_alerts": {"id": run}})["security_alerts"]
    assert list(picture.objects) == ["alert"] and picture.objects["alert"][0]["_id"] == "2"


def test_everything_this_release_keeps_says_where_it_is():
    """Or switching it off couldn't delete it."""
    known = retention.LATEST_ONLY | retention.SNAPSHOT_ONLY
    for i in extra_data.ITEMS:
        assert not i.built or i.kinds or i.logs, f"{i.key}: which lists or logs is it kept in?"
        assert set(i.kinds) <= known, f"{i.key}: put its lists in retention.LATEST_ONLY or SNAPSHOT_ONLY"
        assert set(i.logs) <= set(events.STORES), i.key
        assert not i.built or i.said in re.sub(r"\s+", " ", DOCS.read_text(encoding="utf-8")), (
            f"{i.key}: say how long it's kept"
        )


def test_the_page_offers_to_delete_it(staff, db, listed):
    url = f"/tenants/{listed[0]}/extra-data"
    extradata.told(db, listed[0])
    page = staff.get(url).get_data(as_text=True)
    assert '<input type="checkbox" name="delete" value="1" checked>' in page
    staff.post(f"{url}/stop")
    assert not extra_data_delete.waiting(db) and "Delete what was kept" in staff.get(url).get_data(as_text=True)
    staff.post(f"{url}/stop", data={"delete": "1"})
    assert extra_data_delete.waiting(db) == [listed[0]]
    assert "is being deleted" in staff.get(url).get_data(as_text=True)
    extra_data_delete.forget(db, listed[0])
    db.execute("DELETE FROM tasks")
    assert "has been deleted" in staff.get(url).get_data(as_text=True)
