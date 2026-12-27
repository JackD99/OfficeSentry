"""Extra data (extra_data.py): kept only for a client who has been told, and only what was on the list then."""

import dataclasses
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

from officesentry import extra_data, store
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
    monkeypatch.setattr(extra_data.addon, "shown", lambda conn, tenant_id: True)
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
    text = re.sub(r"\s+", " ", DOCS.read_text())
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
