"""Extra data (extra_data.py): kept only for a client who has been told, and only what was on the list then."""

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


def test_nothing_is_kept_until_somebody_says_that_client_was_told(db, clients):
    alpha, bravo = clients
    assert not ctx(db, alpha).keeps_extra(FIRST)
    extra_data.told(db, alpha, [FIRST], "priya")
    assert ctx(db, alpha).keeps_extra(FIRST)
    assert not ctx(db, bravo).keeps_extra(FIRST)
    row = extra_data.row_for(db, alpha)
    assert row["told_by"] == "priya" and row["told_at"]
    said = db.execute("SELECT username, tenant_id, detail FROM audit_log WHERE action = 'extra_data_on'").fetchone()
    assert (said["username"], said["tenant_id"]) == ("priya", alpha) and FIRST in said["detail"]


def test_something_added_later_waits_until_they_are_told_again(db, clients, monkeypatch):
    alpha = clients[0]
    extra_data.told(db, alpha, [FIRST], "priya")
    build(monkeypatch, FIRST, SECOND)
    assert extra_data.kept(db, alpha) == {FIRST}
    assert [i.key for i in extra_data.not_told(db, alpha)] == [SECOND]
    with pytest.raises(extra_data.ExtraDataError):  # a page opened before the update
        extra_data.told(db, alpha, [FIRST], "priya")
    assert extra_data.kept(db, alpha) == {FIRST}
    extra_data.told(db, alpha, [FIRST, SECOND], "sam")
    assert extra_data.kept(db, alpha) == {FIRST, SECOND}


def test_what_this_release_does_not_read_is_never_kept(db, clients, monkeypatch):
    extra_data.told(db, clients[0], [FIRST, SECOND], "priya")
    build(monkeypatch, SECOND)
    assert extra_data.kept(db, clients[0]) == frozenset()


def test_changes_from_the_add_on_are_only_offered_with_the_add_on(db, clients, monkeypatch):
    alpha = clients[0]
    build(monkeypatch, FIRST, ADDON)
    extra_data.told(db, alpha, [FIRST, ADDON], "priya")
    monkeypatch.setattr(addon, "shown", lambda conn, tenant_id: True)
    assert extra_data.kept(db, alpha) == {FIRST}  # approving the add-on later isn't being told about this
    extra_data.told(db, alpha, [FIRST, ADDON], "priya")
    assert ctx(db, alpha).keeps_extra(ADDON)


def test_switching_off_stops_it_at_once_for_that_client(db, clients):
    for tenant_id in clients:
        extra_data.told(db, tenant_id, [FIRST], "priya")
    assert extra_data.stop(db, clients[0], "sam") and not extra_data.stop(db, clients[0], "sam")
    assert [ctx(db, t).keeps_extra(FIRST) for t in clients] == [False, True]
    assert extra_data.last_for(db, clients[0])["stopped_by"] == "sam"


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
    assert why() == extra_data.OFF
    db.execute(
        "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by, stopped_at, stopped_by)"
        " VALUES (?, ?, ?, 'priya', ?, 'priya')",
        (alpha, f'["{FIRST}"]', ago(80), ago(40)),
    )
    _run(db, alpha, 60)
    assert why() is None  # read while it was on, and shown until the next reading
    _run(db, alpha, 20)
    assert why() == extra_data.OFF
    extra_data.told(db, alpha, [FIRST], "priya")
    assert why() == extra_data.NEXT
    assert why(datetime.now(UTC) - timedelta(hours=50)) is None
    assert why(datetime.now(UTC) - timedelta(hours=10)) == extra_data.THEN


def test_rows_worked_out_ahead_are_worked_out_again(db, clients):
    tenant = store.get_tenant(db, clients[0])

    def seen():
        return precomputed.Rows(db, "checks", [tenant], datetime(2026, 12, 1, tzinfo=UTC)).fingerprint(tenant)

    before = seen()
    extra_data.told(db, tenant["id"], [FIRST], "priya")
    on = seen()
    extra_data.stop(db, tenant["id"], "priya")
    assert len({before, on, seen()}) == 3


def test_what_clients_are_told_is_what_the_page_for_them_says():
    text = re.sub(r"\s+", " ", DOCS.read_text(encoding="utf-8"))
    missing = [i.key for i in extra_data.ITEMS if i.words not in text]
    assert not missing, "docs/what-office-sentry-reads.md has to say the same as extra_data.ITEMS"


def test_a_restore_keeps_what_a_client_was_told_as_it_is_today(install, db, clients):  # noqa: F811
    """The copy has it on: the client asked for it to stop since."""
    extra_data.told(db, clients[0], [FIRST], "priya")
    name = install.backup()
    extra_data.stop(db, clients[0], "sam")
    extra_data.told(db, clients[1], [FIRST], "sam")
    assert install.restore(name)["state"] == "done"
    with closing(connect(install.cfg.db_path)) as after:
        assert [bool(extra_data.kept(after, t)) for t in clients] == [False, True]


# -- The pages ----------------------------------------------------------------------------------------------------


@pytest.fixture
def staff(client, db, clients):
    make_user(db, "admin")
    login(client, "admin")
    return client


def test_the_page_needs_the_tick(staff, db, clients):
    url = f"/tenants/{clients[0]}/extra-data"
    page = unescape(staff.get(url).get_data(as_text=True))
    assert extra_data.item(FIRST).words in page and extra_data.item(SECOND).words not in page
    staff.post(url, data={"item": FIRST})
    assert not extra_data.kept(db, clients[0])
    staff.post(url, data={"item": FIRST, "told": "1"})
    assert extra_data.kept(db, clients[0]) == {FIRST}
    assert "admin ticked that the client has been told" in staff.get(url).get_data(as_text=True)
    staff.post(f"{url}/stop")
    assert not extra_data.kept(db, clients[0])


def test_many_clients_at_once_and_only_those_chosen(staff, db, clients):
    third = store.create_tenant(db, "charlie", "charlie.example", None)
    staff.post("/admin/extra-data", data={"item": FIRST, "client": [clients[0], third]})
    assert not any(extra_data.kept(db, t) for t in (*clients, third))
    staff.post("/admin/extra-data", data={"item": FIRST, "told": "1", "client": [clients[0], third]})
    assert [bool(extra_data.kept(db, t)) for t in (*clients, third)] == [True, False, True]


def test_the_page_says_when_there_is_nothing_to_keep(staff, clients, monkeypatch):
    build(monkeypatch)
    for url in ("/admin/extra-data", f"/tenants/{clients[0]}/extra-data"):
        page = staff.get(url).get_data(as_text=True)
        assert "Nothing extra to keep" in page and 'name="told"' not in page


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
        extra_data.told(db, t, [FIRST], "priya")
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
    extra_data.told(db, alpha, [FIRST], "priya")
    _collected(db, alpha)
    extra_data.stop(db, alpha, "sam")
    assert not extra_data_delete.waiting(db) and extra_data_delete.forget(db, alpha) == 0
    assert _left(db, alpha)[LATER] == 1 and extra_data.held(db, alpha)
    assert extra_data.stop(db, alpha, "sam", delete=True)
    extra_data_delete.forget(db, alpha)
    assert LATER not in _left(db, alpha) and not extra_data.stop(db, alpha, "sam", delete=True)


def test_a_collection_going_on_then_cannot_put_it_back(db, listed):
    extra_data.told(db, listed[0], [FIRST], "priya")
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
    extra_data.told(db, alpha, [FIRST], "priya")
    _collected(db, alpha, 3)
    extra_data.stop(db, alpha, "sam", delete=True)
    db.execute("UPDATE extra_data_told SET forget_at = ?", (ago(24),))
    extra_data.told(db, alpha, [FIRST], "priya")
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
    extra_data.told(db, listed[0], [FIRST], "priya")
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
    extra_data.told(db, alpha, [FIRST], "priya")
    extra_data.stop(db, alpha, "sam", delete=True)
    db.execute("UPDATE extra_data_told SET forget_at = ?, forgotten_at = ?", (ago(100), ago(100)))
    extra_data.told(db, alpha, [FIRST], "priya")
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
    extra_data.told(db, alpha, [FIRST], "priya")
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
    staff.post(url, data={"item": FIRST, "told": "1"})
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


def test_one_client_refused_does_not_stop_the_others(staff, db, clients, monkeypatch):
    real = extra_data.told

    def told(conn, tenant_id, keys, user):
        if tenant_id == clients[0]:
            raise extra_data.ExtraDataError("Not this one.")
        real(conn, tenant_id, keys, user)

    monkeypatch.setattr(extra_data, "told", told)
    said = staff.post(
        "/admin/extra-data", data={"item": FIRST, "told": "1", "client": clients}, follow_redirects=True
    ).get_data(as_text=True)
    assert "alpha: Not this one." in said and "Saved for 1 client" in said
    assert extra_data.kept(db, clients[1]) == {FIRST}
