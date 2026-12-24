"""Writing each client's record in Hudu and IT Glue (documentation/work.py): only ever Office Sentry's own, never over
somebody's edit, once and not twice, and emptied where it shouldn't be. The stand-ins are in documentationdata.py."""

# ruff: noqa: F811 - fixtures from other test files

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
import requests

from officesentry import carry_over, gate, lifecycle, outside_services, schedule, store, tasks
from officesentry.db import iso, transaction
from officesentry.documentation import content, settings, sync, tools, work
from tests.conftest import login, make_user
from tests.documentationdata import HUDU, KEY
from tests.seed import seed_tenant
from tests.test_alerts import audit_rows, public_dns  # noqa: F401
from tests.test_documentation import connect, service, text  # noqa: F401
from tests.test_restoring import install  # noqa: F401


class Worker:
    """The worker's minutes, with the clock moved on by hand."""

    def __init__(self, app, db, vault, cfg):
        self.app, self.db, self.vault, self.cfg = app, db, vault, cfg

    def minute(self, now: datetime | None = None) -> int:
        outside_services.notice(self.db, self.cfg)
        work.queue(schedule.TickContext(self.app, self.db, self.vault, self.cfg, now or datetime.now(UTC)))
        return tasks.drain(self.app, self.db, self.vault, self.cfg)

    def again(self) -> int:
        """Once whatever it was waiting for is over."""
        self.db.execute("UPDATE documentation_clients SET retry_at = '2020-01-01T00:00:00Z' WHERE retry_at IS NOT NULL")
        self.db.execute("UPDATE documentation_leftovers SET retry_at = '2020-01-01T00:00:00Z' WHERE retry_at NOT NULL")
        settings.save(self.db, {"documentation.wait_until": ""})
        return self.minute()


@pytest.fixture
def worker(app, db, vault, cfg):
    return Worker(app, db, vault, cfg)


@pytest.fixture
def alpha(db, vault, service, two_tenants):
    """Alpha, collected, matched to Alpha Ltd and switched on. Nothing written yet."""
    seed_tenant(db, two_tenants[0])
    db.execute("UPDATE runs SET finished_at = ?", (iso(datetime.now(UTC) - timedelta(hours=1)),))
    connect(db, vault, service)
    settings.match(db, two_tenants[0], settings.companies(db)[0], "admin")
    sync.switch_on(db, store.get_tenant(db, two_tenants[0]), "admin")
    return two_tenants[0]


def tenant(db, tenant_id):
    return store.get_tenant(db, tenant_id)


def said(service) -> list[dict]:
    """Every record there: its company, its name, and its fields by our names."""
    out = []
    for r in service.records.values():
        if service.key == "hudu":
            fields, name, company = r["values"], r["name"], r["company_id"]
        else:
            by_key = {f["key"]: f["name"] for f in service.types[0]["fields"]}
            fields = {by_key[k]: v for k, v in r["traits"].items()}
            name, company = fields.pop("Name"), r["organization-id"]
        out.append({"id": r["id"], "company": company, "name": name, **{k: v for k, v in fields.items() if v}})
    return out


def edit(service, record_id: int, name: str, value: str) -> None:
    """Somebody changes one field there."""
    r = service.records[record_id]
    if service.key == "hudu":
        r["values"][name] = value
    else:
        r["traits"][next(f["key"] for f in service.types[0]["fields"] if f["name"] == name)] = value


def change(db, tenant_id, name="Alpha Group") -> None:
    """Something the record says is different, and the client has been collected since."""
    db.execute("UPDATE tenants SET name = ? WHERE id = ?", (name, tenant_id))
    db.execute("UPDATE documentation_clients SET checked_at = NULL WHERE tenant_id = ?", (tenant_id,))


def written(db, worker, service, alpha) -> int:
    """Alpha's record, made. Returns its ID."""
    assert worker.minute() == 1
    row = settings.client(db, alpha)
    assert row["sent_at"] and row["problem"] is None, row["problem"]
    service.asked.clear()
    service.sent.clear()
    return int(row["record_id"])


# -- Making and keeping it -----------------------------------------------------------------------------------------


def test_a_record_is_made_once_and_kept(db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    (r,) = said(service)
    assert r["id"] == record_id and r["company"] == 11 and r["name"] == "Microsoft 365: Alpha Ltd"
    assert r["State"] == content.KEPT and "Please don't edit this record" in r["Kept by"]
    assert r["Office Sentry link"].endswith(f"/tenants/{alpha}")
    assert "<th>Domain</th>" in r["Domains"] and "Global Administrator" in r["Admins"]
    # Nothing new: it isn't even asked about.
    assert worker.minute() == 0
    db.execute("UPDATE documentation_clients SET checked_at = '2020-01-01T00:00:00Z'")
    assert worker.minute() == 1 and service.asked == []
    change(db, alpha)
    worker.minute()
    (r,) = said(service)
    assert r["id"] == record_id and r["name"] == "Microsoft 365: Alpha Group"
    assert [m for m, _ in service.writes] == ["PUT" if service.key == "hudu" else "PATCH"]


def test_every_field_is_one_of_ours(db, worker, service, alpha):
    worker.minute()
    (body,) = service.sent
    if service.key == "hudu":
        assert set(body) == {"asset"} and set(body["asset"]) == {"asset_layout_id", "name", "custom_fields"}
        names = {k for f in body["asset"]["custom_fields"] for k in f}
        assert names == {f.name.lower().replace(" ", "_") for f in content.FIELDS}
    else:
        about = body["data"]["attributes"]
        assert set(about) == {"organization-id", "flexible-asset-type-id", "traits"}
        assert set(about["traits"]) <= {f["key"] for f in service.types[0]["fields"]}
    assert KEY not in json.dumps(service.sent)


def test_the_date_is_renewed_once_a_week_if_it_was_collected(db, worker, service, alpha, monkeypatch):
    written(db, worker, service, alpha)
    old = "2026-12-01T02:00:00Z"
    db.execute("UPDATE documentation_clients SET sent_at = ?, checked_at = ?", (old, old))
    worker.minute()
    assert len(service.writes) == 1
    # Collections have stopped: the record keeps the day it was last true.
    service.asked.clear()
    db.execute("UPDATE runs SET finished_at = '2026-11-20T02:00:00Z'")
    db.execute("UPDATE documentation_clients SET sent_at = ?, checked_at = NULL", (old,))
    worker.minute()
    assert service.asked == []
    change(db, alpha)
    worker.minute()
    assert said(service)[0]["Last confirmed"] == "20 November 2026"


def test_not_while_it_is_being_collected(db, worker, service, alpha):
    store.enqueue_run(db, alpha, "users")
    assert worker.minute() == 0


@pytest.mark.parametrize("state", ["enabled = 0", "archived_at = '2026-12-01T00:00:00Z'"])
def test_a_client_that_is_paused_or_archived_is_left_as_it_was(db, worker, service, alpha, state):
    db.execute(f"UPDATE tenants SET {state} WHERE id = ?", (alpha,))
    assert worker.minute() == 0 and service.asked == []


def test_nothing_goes_out_during_a_lockdown_or_a_hold(db, cfg, service, alpha):
    assert sync.TASK in gate.HELD_TASKS and "documentation" in gate.HELD_JOBS
    assert sync.TASK not in gate.OPEN_TASKS and "documentation" not in gate.OPEN_JOBS
    assert "documentation" in schedule.PERIODIC and sync.TASK in tasks.HANDLERS


# -- Somebody else's changes ---------------------------------------------------------------------------------------


def _admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def _decide(client, tenant_id, do):
    return text(client.post(f"/tenants/{tenant_id}/documentation/decide", data={"do": do}, follow_redirects=True))


def test_an_edit_stops_it_until_a_person_decides(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    edit(service, record_id, "Domains", "<p>Ask Pat before changing DNS</p>")
    change(db, alpha)
    worker.minute()
    row = settings.client(db, alpha)
    assert row["stopped"] == sync.EDITED and service.writes == []
    assert worker.minute() == 0  # and it isn't asked about again
    _admin(client, db)
    page = text(client.get(f"/tenants/{alpha}/documentation"))
    assert "Somebody edited its record" in page and "Office Sentry has stopped updating this record." in page
    assert "Alpha Group" in text(client.get("/admin/documentation"))
    _decide(client, alpha, sync.AGAIN)
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == sync.EDITED and service.writes == []
    _decide(client, alpha, sync.REPLACE)
    worker.minute()
    assert "Ask Pat" not in said(service)[0]["Domains"] and settings.client(db, alpha)["stopped"] is None


def test_replacing_covers_only_the_version_it_stopped_at(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    edit(service, record_id, "Domains", "First")
    change(db, alpha)
    worker.minute()
    _decide(_admin(client, db), alpha, sync.REPLACE)
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    worker.minute()
    edit(service, record_id, "Domains", "Three weeks of work")
    db.execute("UPDATE tenants SET enabled = 1 WHERE id = ?", (alpha,))
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == sync.EDITED and service.writes == []
    assert said(service)[0]["Domains"] == "Three weeks of work"
    _decide(client, alpha, sync.REPLACE)  # asked again, about what it says now
    worker.minute()
    assert settings.client(db, alpha)["stopped"] is None and "Three weeks" not in said(service)[0]["Domains"]


def test_replacing_a_record_with_a_field_of_their_own(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    service.types[0]["fields"].append(
        {"id": 9, "label": "Our notes", "field_type": "Text", "name": "Our notes", "kind": "Text", "key": "our-notes"}
    )
    edit(service, record_id, "Our notes", "First")
    change(db, alpha)
    worker.minute()
    _decide(_admin(client, db), alpha, sync.REPLACE)
    edit(service, record_id, "Our notes", "Second")
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == sync.OTHERS and service.writes == []
    _decide(client, alpha, sync.REPLACE)
    worker.minute()
    assert settings.client(db, alpha)["stopped"] is None and len(service.writes) == 1


def test_a_replacement_that_was_cut_off_covers_nothing_newer(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    edit(service, record_id, "Domains", "First")
    change(db, alpha)
    worker.minute()
    _decide(_admin(client, db), alpha, sync.REPLACE)

    def broken(method, path, query, body):
        if method != "GET":
            raise requests.ReadTimeout("no answer")
        return handle(method, path, query, body)

    handle, service.handle = service.handle, broken  # the write doesn't get there
    worker.minute()
    service.handle = handle
    edit(service, record_id, "Domains", "Second")
    worker.again()
    assert settings.client(db, alpha)["stopped"] == sync.EDITED and said(service)[0]["Domains"] == "Second"


def test_an_edited_record_can_be_left_to_whoever_edited_it(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    edit(service, record_id, "Mail routing", "Ours now")
    change(db, alpha)
    worker.minute()
    _decide(_admin(client, db), alpha, sync.NEW)
    worker.minute()
    old, new = said(service)
    assert old["id"] == record_id and old["Mail routing"] == "Ours now" and new["name"] == "Microsoft 365: Alpha Group"
    assert settings.client(db, alpha)["record_id"] == str(new["id"]) != str(record_id)
    # The new one is kept up to date, and the old one stays theirs.
    change(db, alpha, "Alpha Three")
    worker.minute()
    assert [r["name"] for r in said(service)] == ["Microsoft 365: Alpha Ltd", "Microsoft 365: Alpha Three"]


def test_a_field_of_their_own_is_never_lost(db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    service.types[0]["fields"].append(
        {"id": 9, "label": "Our notes", "field_type": "Text", "name": "Our notes", "kind": "Text", "key": "our-notes"}
    )
    edit(service, record_id, "Our notes", "Renewal is in March")
    change(db, alpha)
    worker.minute()
    row = settings.client(db, alpha)
    assert row["stopped"] == sync.OTHERS and service.writes == [] and "notes" in row["problem"].lower()


@pytest.mark.parametrize(
    ("what", "why", "choices"),
    [
        ("reference", sync.UNMARKED, {sync.NEW, sync.AGAIN}),
        ("moved", sync.MOVED, {sync.NEW, sync.AGAIN}),
        ("archived", sync.ARCHIVED, {sync.NEW, sync.AGAIN}),
        ("deleted", sync.DELETED, {sync.NEW}),
        ("type", sync.UNMARKED, {sync.NEW, sync.AGAIN}),
    ],
)
def test_one_that_is_not_surely_ours_is_never_written(
    client,
    db,
    worker,
    service,
    alpha,
    what,
    why,
    choices,
):
    record_id = written(db, worker, service, alpha)
    r = service.records[record_id]
    if what == "reference":
        edit(service, record_id, "Office Sentry reference", "")
    elif what == "moved":
        r["company_id" if service.key == "hudu" else "organization-id"] = 13
    elif what == "archived":
        r["archived"] = True
    elif what == "deleted":
        del service.records[record_id]
    elif service.key == "itglue":
        r["flexible-asset-type-id"] = 999
    else:
        pytest.skip("Hudu lists assets by their type, so one of another type isn't found")
    change(db, alpha)
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == why and service.writes == []
    _admin(client, db)
    assert "settled already" in _decide(client, alpha, sync.REPLACE)  # not a choice there is
    assert set(sync.CHOICES[why]) == choices


def test_a_company_that_is_renamed_or_gone_holds_it(client, db, worker, service, alpha):
    written(db, worker, service, alpha)
    service.companies[11] = "Zeta Partners"
    change(db, alpha)
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == sync.RENAMED and service.writes == []
    _admin(client, db)
    assert "is called Zeta Partners" in text(client.get(f"/tenants/{alpha}/documentation"))
    client.post(f"/tenants/{alpha}/documentation/same-company", data={"name": "Zeta Partners"})
    worker.minute()
    assert len(service.writes) == 1 and settings.client(db, alpha)["stopped"] is None
    del service.companies[11]
    change(db, alpha, "Alpha Four")
    worker.minute()
    assert settings.client(db, alpha)["stopped"] == sync.NO_COMPANY and len(service.writes) == 1


def test_a_first_record_goes_nowhere_if_the_company_changed_its_name(db, worker, service, alpha):
    service.companies[11] = "Somebody Else"
    worker.minute()
    assert service.writes == [] and settings.client(db, alpha)["stopped"] == sync.RENAMED


# -- Tries that were cut off ----------------------------------------------------------------------------------------


def _cut_off(service):
    """The next write goes through, and the answer to it is lost."""
    handle = service.handle

    def once(method, path, query, body):
        answer = handle(method, path, query, body)
        if method != "GET":
            service.handle = handle
            raise requests.ReadTimeout("no answer")
        return answer

    service.handle = once


def test_making_it_that_was_cut_off_makes_no_second_one(db, worker, service, alpha):
    _cut_off(service)
    worker.minute()
    row = settings.client(db, alpha)
    assert len(service.records) == 1 and row["record_id"] is None and row["creating_at"]
    assert settings.load(db)["documentation.wait_until"] and worker.minute() == 0
    worker.again()
    row = settings.client(db, alpha)
    assert len(service.records) == 1 and row["record_id"] == str(next(iter(service.records)))
    assert row["creating_at"] is None and row["problem"] is None and row["sending"] is None


def test_a_write_that_was_cut_off_is_not_taken_for_an_edit(db, worker, service, alpha):
    written(db, worker, service, alpha)
    change(db, alpha)
    _cut_off(service)
    worker.minute()
    change(db, alpha, "Alpha Three")
    worker.again()
    assert settings.client(db, alpha)["stopped"] is None and said(service)[0]["name"] == "Microsoft 365: Alpha Three"


def test_an_edit_after_a_write_that_was_cut_off_is_still_seen(db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    change(db, alpha)
    _cut_off(service)
    worker.minute()
    edit(service, record_id, "Mail routing", "Mine")
    worker.again()
    assert settings.client(db, alpha)["stopped"] == sync.EDITED


def test_a_record_that_says_it_is_theirs_already_is_asked_about(client, db, worker, service, alpha):
    """A database from before the record was made, for one."""
    record_id = written(db, worker, service, alpha)
    sync.update(db, alpha, **sync.NO_RECORD)
    worker.minute()
    row = settings.client(db, alpha)
    assert row["stopped"] == sync.FOUND and service.writes == [] and len(service.records) == 1
    _decide(_admin(client, db), alpha, sync.REPLACE)
    worker.minute()
    row = settings.client(db, alpha)
    assert row["record_id"] == str(record_id) and row["stopped"] is None and len(service.records) == 1


def test_a_refused_key_stops_everything_and_says_so(client, db, worker, service, alpha):
    service.answers = [(401, {}, {})]
    worker.minute()
    assert "refused the API key" in settings.load(db)["documentation.problem"]
    assert worker.again() == 0 and len(service.asked) == 1
    assert "Nothing is being sent." in text(_admin(client, db).get("/admin/documentation"))


def test_a_pause_it_asks_for_is_kept(client, db, worker, service, alpha):
    service.answers = [(429, {}, {"Retry-After": "600"})]
    worker.minute()
    assert worker.minute() == 0 and worker.minute(datetime.now(UTC) + timedelta(minutes=11)) == 1
    assert "Waiting until" in text(_admin(client, db).get("/admin/documentation"))


def test_a_refused_record_is_tried_again_later_and_the_rest_go_on(db, worker, service, alpha):
    service.answers = [None] * 3 + [(422, {"error": "Something about it"}, {})]
    if service.key == "itglue":
        service.answers.insert(0, None)  # reading its record type takes two requests
    worker.minute()
    row = settings.client(db, alpha)
    # Its reason can repeat what was sent, so that's only on the page: the log is in the support package.
    assert "HTTP 422: Something about it" in row["problem"]
    logged = [r["error"] for r in db.execute("SELECT error FROM tasks WHERE status = 'failed'")]
    assert logged == [f"{tools.TOOLS[service.key].label} answered HTTP 422."]
    assert row["retry_at"] and settings.ready(settings.load(db))
    assert worker.minute() == 0
    worker.again()
    assert settings.client(db, alpha)["problem"] is None and len(service.records) == 1


def test_fields_that_did_not_take_are_said(db, worker, service, alpha, monkeypatch):
    """Hudu's documents don't agree on how a field is named, and it's silent about one it doesn't know."""
    handle = service.handle

    def forgets(method, path, query, body):
        answer = handle(method, path, query, body)
        if method != "GET":
            edit(service, next(iter(service.records)), "Domains", "")
        return answer

    service.handle = forgets
    worker.minute()
    assert "Domains didn't read back as sent" in settings.load(db)["documentation.problem"]


# -- Records left behind --------------------------------------------------------------------------------------------


def test_switching_off_marks_it_and_on_goes_on_with_it(db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    before = said(service)[0]
    sync.switch_off(db, tenant(db, alpha), "admin")
    worker.minute()
    (r,) = said(service)
    assert r["State"].startswith("No longer updated by Office Sentry since ") and r | {"State": ""} == before | {
        "State": ""
    }
    assert sync.leftovers(db) == [] and worker.minute() == 0
    sync.switch_on(db, tenant(db, alpha), "admin")
    worker.minute()
    (r,) = said(service)
    assert r["id"] == record_id and r["State"] == content.KEPT


def test_a_wrong_company_is_emptied_before_the_right_one_gets_it(db, worker, service, alpha):
    written(db, worker, service, alpha)
    right = next(c for c in settings.companies(db) if c["company_id"] == "13")
    sync.set_company(db, tenant(db, alpha), right, "admin")
    worker.minute()
    (old,) = said(service)  # nothing made in the right one yet
    assert old["company"] == 11 and old["name"] == content.CLEARED_NAME
    assert {k for k in old if k not in ("id", "company", "name")} == {"State", "Kept by", "Office Sentry reference"}
    everything = json.dumps(service.records)
    assert "Alpha" not in everything.replace("Alpha Ltd", "", 0) and f"tenants/{alpha}" not in everything
    assert not re.search(rf"office-sentry:\w+:{alpha}\b", everything)
    worker.minute()
    _, new = said(service)
    assert new["company"] == 13 and new["name"] == "Microsoft 365: Alpha Ltd"


def _move(db, worker, tenant_id, company_id: str) -> None:
    """Match a client to another company, and let the old record be emptied and the new one be made."""
    company = next(c for c in settings.companies(db) if c["company_id"] == company_id)
    sync.set_company(db, tenant(db, tenant_id), company, "admin")
    worker.minute()
    worker.minute()


@pytest.mark.parametrize("cut_off", [False, True])
def test_matched_back_it_gets_the_record_it_had(db, worker, service, alpha, cut_off):
    record_id = written(db, worker, service, alpha)
    _move(db, worker, alpha, "13")
    if cut_off:
        sync.set_company(db, tenant(db, alpha), {"company_id": "11", "name": "Alpha Ltd"}, "admin")
        worker.minute()
        _cut_off(service)
        worker.minute()
        worker.again()
    else:
        _move(db, worker, alpha, "11")
    first, second = said(service)
    assert first["id"] == record_id and first["name"] == "Microsoft 365: Alpha Ltd"
    assert first["Office Sentry reference"].endswith(f":{alpha}") and second["name"] == content.CLEARED_NAME
    row = settings.client(db, alpha)
    assert (row["record_id"], row["problem"], row["creating_at"]) == (str(record_id), None, None)
    # And there again, as often as it's moved.
    _move(db, worker, alpha, "13")
    assert [r["company"] for r in said(service)] == [11, 13] and said(service)[0]["name"] == content.CLEARED_NAME
    assert said(service)[1]["name"] == "Microsoft 365: Alpha Ltd"


@pytest.mark.parametrize("off_by", ["switched off", "unmatched"])
def test_emptied_when_it_went_off_it_goes_on_with_the_same_record(db, worker, service, alpha, off_by):
    record_id = written(db, worker, service, alpha)
    if off_by == "unmatched":
        sync.set_company(db, tenant(db, alpha), None, "admin", empty=True)
    else:
        sync.switch_off(db, tenant(db, alpha), "admin", empty=True)
    worker.minute()
    assert said(service)[0]["name"] == content.CLEARED_NAME
    if off_by == "unmatched":
        settings.match(db, alpha, settings.companies(db)[0], "admin")
    sync.switch_on(db, tenant(db, alpha), "admin")
    worker.minute()
    (r,) = said(service)
    assert (r["id"], r["name"]) == (record_id, "Microsoft 365: Alpha Ltd")


def test_another_clients_emptied_record_is_never_used(db, worker, service, alpha, two_tenants):
    """The tool still has what it said before."""
    record_id = written(db, worker, service, alpha)
    _move(db, worker, alpha, "13")
    bravo = two_tenants[1]
    seed_tenant(db, bravo)
    db.execute("UPDATE runs SET finished_at = ?", (iso(datetime.now(UTC) - timedelta(hours=1)),))
    settings.match(db, bravo, settings.companies(db)[0], "admin")
    sync.switch_on(db, tenant(db, bravo), "admin")
    worker.minute()
    there = [r for r in said(service) if r["company"] == 11]
    assert [r["name"] for r in there] == [content.CLEARED_NAME, "Microsoft 365: Bravo Inc"]
    assert there[0]["id"] == record_id


def test_a_removed_clients_emptied_record_is_nobodys(db, worker, service, alpha):
    written(db, worker, service, alpha)
    with transaction(db):
        sync.on_delete(db, tenant(db, alpha), "admin", empty=True)
        db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    worker.minute()
    assert said(service)[0]["name"] == content.CLEARED_NAME
    assert db.execute("SELECT COUNT(*) FROM documentation_emptied").fetchone()[0] == 0


@pytest.mark.parametrize("touched", ["edited", "a picture", "archived", "deleted", "moved", "a field of their own"])
def test_an_emptied_record_somebody_touched_is_theirs(db, worker, service, alpha, touched):
    record_id = written(db, worker, service, alpha)
    _move(db, worker, alpha, "13")
    r = service.records[record_id]
    if touched == "edited":
        edit(service, record_id, "Domains", "Mine")
    elif touched == "a picture":
        edit(service, record_id, "Domains", '<img src="x">')
    elif touched == "archived":
        r["archived"] = True
    elif touched == "deleted":
        del service.records[record_id]
    elif touched == "moved":
        r["company_id" if service.key == "hudu" else "organization-id"] = 12
    else:
        theirs = {"id": 9, "label": "Our notes", "field_type": "Text", "name": "Our notes", "kind": "Text"}
        service.types[0]["fields"].append(theirs | {"key": "our-notes"})
        edit(service, record_id, "Our notes", "Renewal is in March")
    was = json.dumps(service.records.get(record_id))
    _move(db, worker, alpha, "11")
    assert json.dumps(service.records.get(record_id)) == was
    row = settings.client(db, alpha)
    assert row["problem"] is None and row["record_id"] != str(record_id)
    assert service.records[int(row["record_id"])]


def test_a_wrong_company_somebody_edited_stays_and_is_said(client, db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    edit(service, record_id, "Domains", "Edited")
    right = next(c for c in settings.companies(db) if c["company_id"] == "13")
    sync.set_company(db, tenant(db, alpha), right, "admin")
    worker.minute()
    assert service.writes == [] and worker.minute() == 0 and len(service.records) == 1
    _admin(client, db)
    page = text(client.get("/admin/documentation"))
    assert "A client's details may still be there." in page and "Somebody edited its record" in page
    (left,) = sync.leftovers(db)
    client.post(f"/admin/documentation/leftovers/{left['id']}", data={"do": "dismiss"})
    worker.minute()
    assert [r["company"] for r in said(service)] == [11, 13]


@pytest.mark.parametrize("cut_off", [False, True])
def test_a_wrong_company_the_key_cannot_see_is_never_forgotten(client, db, worker, service, alpha, cut_off):
    """It gets the same answer as a record that was deleted, but the client's details are still there."""
    if cut_off:  # its ID isn't known either
        _cut_off(service)
        worker.minute()
    else:
        written(db, worker, service, alpha)
    right = next(c for c in settings.companies(db) if c["company_id"] == "13")
    sync.set_company(db, tenant(db, alpha), right, "admin")
    hidden = service.lose_sight_of(11)
    worker.again()
    (left,) = sync.leftovers(db)
    assert left["retry_at"] is None and "or this key can't see it" in left["problem"]
    assert worker.minute() == 0 and service.records == {}  # no new one as if all were well
    page = text(_admin(client, db).get("/admin/documentation"))
    assert "1 old record may still hold a client's details in the wrong place." in page
    assert [r["detail"] for r in audit_rows(db, "documentation_record_not_emptied")]
    # The key sees it again: tried again, it's emptied.
    service.companies[11] = "Alpha Ltd"
    service.records |= hidden
    client.post(f"/admin/documentation/leftovers/{left['id']}", data={"do": "retry"})
    worker.minute()
    assert said(service)[0]["name"] == content.CLEARED_NAME and sync.leftovers(db) == []


def test_one_that_was_never_made_is_done_if_its_company_can_be_read(db, worker, service, alpha):
    _cut_off(service)
    worker.minute()
    service.records.clear()
    sync.switch_off(db, tenant(db, alpha), "admin", empty=True)
    worker.again()
    assert sync.leftovers(db) == [] and service.records == {}


@pytest.mark.parametrize("marked_first", [False, True])
def test_a_cut_off_record_switched_off_then_matched_again_is_emptied(db, worker, service, alpha, marked_first):
    _cut_off(service)
    worker.minute()
    sync.switch_off(db, tenant(db, alpha), "admin")
    if marked_first:
        worker.again()
        assert said(service)[0]["State"].startswith(content.STOPPED)
    right = next(c for c in settings.companies(db) if c["company_id"] == "13")
    sync.set_company(db, tenant(db, alpha), right, "admin")
    assert len(sync.leftovers(db)) == 1
    worker.again()
    assert said(service)[0]["name"] == content.CLEARED_NAME and sync.leftovers(db) == []


def test_deleting_a_client(client, db, worker, service, alpha):
    written(db, worker, service, alpha)
    _admin(client, db)
    assert "Empty the record instead" in text(client.get(f"/tenants/{alpha}/offboard"))
    client.post(f"/tenants/{alpha}/delete", data={"confirm_name": "Alpha Ltd", "empty_record": "1"})
    assert store.get_tenant(db, alpha) is None
    worker.minute()
    assert said(service)[0]["name"] == content.CLEARED_NAME and sync.leftovers(db) == []


def test_deleting_a_client_leaves_the_last_copy_marked(db, worker, service, alpha):
    written(db, worker, service, alpha)
    lifecycle.delete_tenant(db, tenant(db, alpha), "admin")
    worker.minute()
    (r,) = said(service)
    assert r["State"].startswith(content.STOPPED) and "Domains" in r


def test_deleting_a_client_whose_record_was_cut_off(db, worker, service, alpha):
    _cut_off(service)
    worker.minute()
    lifecycle.delete_tenant(db, tenant(db, alpha), "admin", empty_record=True)
    worker.again()
    assert said(service)[0]["name"] == content.CLEARED_NAME and sync.leftovers(db) == []


def test_a_last_write_that_was_cut_off(db, worker, service, alpha):
    written(db, worker, service, alpha)
    sync.switch_off(db, tenant(db, alpha), "admin", empty=True)
    _cut_off(service)
    worker.minute()
    assert len(sync.leftovers(db)) == 1
    worker.again()
    assert sync.leftovers(db) == [] and len(service.writes) == 1


def test_one_deleted_there_is_done(db, worker, service, alpha):
    record_id = written(db, worker, service, alpha)
    del service.records[record_id]
    sync.switch_off(db, tenant(db, alpha), "admin")
    worker.minute()
    assert sync.leftovers(db) == [] and service.writes == []


def test_a_client_deleted_while_its_record_is_made(db, worker, service, alpha, monkeypatch):
    create = tools.TOOLS[service.key].create

    def deletes(tool, *args):
        lifecycle.delete_tenant(db, tenant(db, alpha), "admin", empty_record=True)
        return create(tool, *args)

    monkeypatch.setattr(tools.TOOLS[service.key], "create", deletes)
    worker.minute()
    worker.again()
    assert said(service)[0]["name"] == content.CLEARED_NAME and sync.leftovers(db) == []


def test_nothing_goes_there_before_the_administrators_are_told(db, vault, cfg, worker, service, alpha):
    db.execute("DELETE FROM settings WHERE key = ?", (outside_services.TOLD,))
    s = settings.load(db)
    with pytest.raises(tools.ToolError) as why:
        settings.open_tool(db, vault, s)
    assert why.value.retry and why.value.wait == 60
    tasks.enqueue(db, sync.TASK, key=sync.key_of(alpha), tenant_id=alpha)
    tasks.drain(worker.app, db, vault, cfg)
    failed = db.execute("SELECT error FROM tasks WHERE kind = ?", (sync.TASK,)).fetchone()[0]
    assert "is told" in failed and urlsplit(service.base).hostname not in failed
    assert service.asked == [] and "is told" in settings.load(db)["documentation.wait_why"]
    assert settings.load(db)["documentation.problem"] == ""
    worker.again()  # they are, in the next minute
    assert len(service.records) == 1


# -- The record type, and what may be sent at all --------------------------------------------------------------------


def test_the_record_type_is_made_when_an_admin_asks(client, app, db, vault, cfg, service, two_tenants):
    made_before = copy.deepcopy(service.types[0])
    connect(db, vault, service, **{"documentation.type_id": ""})
    service.types.clear()
    _admin(client, db)
    assert "Make the record type" in text(client.get("/admin/documentation"))
    client.post("/admin/documentation/type")
    tasks.drain(app, db, vault, cfg)
    (made,) = service.types
    shape = [(f.get("label") or f["name"], f.get("field_type") or f["kind"]) for f in made["fields"]]
    assert shape == [(f.get("label") or f["name"], f.get("field_type") or f["kind"]) for f in made_before["fields"]]
    assert settings.load(db)["documentation.type_id"] == str(made["id"]) and settings.ready(settings.load(db))
    assert "Make the record type" not in text(client.get("/admin/documentation"))
    assert [r["detail"] for r in audit_rows(db, "documentation_type_made")] == [content.TYPE_NAME]


def test_nothing_else_can_be_called_or_sent(service):
    kind = tools.TOOLS[service.key]
    tool = kind(outside_services.Connection(kind.label, service.base, kind.CALLS, tools.ToolError), KEY)
    assert {c.method for c in tool.CALLS} <= {"GET", "POST", "PUT", "PATCH"}
    paths = " ".join(c.path for c in tool.CALLS)
    assert "password" not in paths and "user" not in paths and "export" not in paths
    hudu, itglue = "api/v1/companies/11/assets/5", "flexible_assets/5"
    record = hudu if service.key == "hudu" else itglue
    for method, path, body in (
        ("DELETE", record, None),
        ("GET", "api/v1/asset_passwords", None),
        ("GET", "passwords", None),
        ("GET", f"{record}/../../passwords", None),
        ("PUT", hudu, {"asset": {"name": "x", "archived": True}}),
        ("PUT", hudu, {"asset": {"custom_fields": [{"notes": "x"}]}}),
        ("PUT", hudu, {"asset": {"name": {"nested": "x"}}}),
        ("PATCH", itglue, {"data": {"attributes": {"archived": True}}}),
        ("PATCH", itglue, {"data": {"attributes": {"traits": {"notes": "x"}}}}),
    ):
        with pytest.raises(tools.ToolError, match="doesn't send that"):
            tool._call(method, path, body=body)
    with pytest.raises(tools.ToolError):
        tool.record(tools.RecordType("1", {}), "11", "5/../6")
    assert service.asked == []


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        (f"{HUDU}/a/1", True),
        ("/a/1", True),
        ("//evil.example/a", False),
        ("https://evil.example/a", False),
        ("https://docs.msp.example.evil.example/", False),
        ("http://docs.msp.example/a/1", False),
        ("javascript:alert(1)", False),
        (None, False),
    ],
)
def test_a_link_to_a_record_is_on_the_tools_own_site(url, kept):
    assert bool(tools._link(url, HUDU, "docs.msp.example")) is kept


# -- After a restore ----------------------------------------------------------------------------------------------


def _kept_since_the_copy(install, db, tenant_id, record_id) -> None:
    """Hudu, with a record made for the client."""
    settings.save(db, {"documentation.tool": "hudu", "documentation.address": HUDU, "documentation.type_id": "7"})
    settings.save(db, {"documentation.checked_at": iso(datetime.now(UTC))})
    outside_services.save_key(db, install.vault, "hudu", settings.API_KEY, HUDU, KEY)
    outside_services.notice(db, install.own)
    settings.match(db, tenant_id, {"company_id": "11", "name": "Alpha Ltd"}, "admin")
    sync.switch_on(db, tenant(db, tenant_id), "admin")
    sync.update(db, tenant_id, record_id=record_id)


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_a_restore_keeps_which_record_is_whose(install, db, two_tenants, why):
    """A record made since the copy isn't made a second time. After a break-in it's the copy's word for all of it."""
    one, two = two_tenants
    _kept_since_the_copy(install, db, one, "501")
    copy = install.backup()
    sync.update(db, one, record_id="502")
    db.execute("INSERT INTO documentation_emptied (record_id, tenant_id, company_id) VALUES ('501', ?, '13')", (one,))
    settings.match(db, two, {"company_id": "12", "name": "Bravo Limited"}, "admin")
    assert install.restore(copy, why)["state"] == "done"
    now = settings.clients(db)
    if why == carry_over.BROKE_IN:
        assert list(now) == [one] and now[one]["record_id"] == "501"
    else:
        assert list(now) == [one, two] and now[one]["record_id"] == "502"
    emptied = db.execute("SELECT record_id FROM documentation_emptied").fetchall()
    assert len(emptied) == (why != carry_over.BROKE_IN)
    assert settings.ready(settings.load(db))


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_a_restore_never_connects_it_again(install, db, two_tenants, why):
    _kept_since_the_copy(install, db, two_tenants[0], "501")
    copy = install.backup()
    with transaction(db):
        sync.disconnect(db)
    assert install.restore(copy, why)["state"] == "done"
    assert not settings.saved(settings.load(db))


@pytest.mark.parametrize("since", ["corrected", "unmatched", "switched off", "the same"])
def test_after_a_break_in_a_match_that_changed_since_is_off(app, install, db, two_tenants, since):
    one, _ = two_tenants
    _kept_since_the_copy(install, db, one, "501")
    copy = install.backup()
    if since == "corrected":
        sync.set_company(db, tenant(db, one), {"company_id": "13", "name": "Charlie"}, "admin")
    elif since == "unmatched":
        sync.set_company(db, tenant(db, one), None, "admin")
    elif since == "switched off":
        sync.switch_off(db, tenant(db, one), "admin")
    assert install.restore(copy, carry_over.BROKE_IN)["state"] == "done"
    row = settings.client(db, one)
    assert row["company_id"] == "11" and bool(row["on_at"]) == (since == "the same")
    if since == "the same":
        assert row["problem"] is None
        return
    assert "The backup says Alpha Ltd." in row["problem"] and ("Charlie" in row["problem"]) == (since == "corrected")
    client = app.test_client()
    make_user(db, "looks")
    login(client, "looks")
    assert "Look at this match before you switch it on." in text(client.get(f"/tenants/{one}/documentation"))
    assert "Look at 1 match from the backup" in text(client.get("/admin/documentation"))
    assert "Check which company each client goes to" in text(client.get("/admin/backups/restored"))
    sync.switch_on(db, tenant(db, one), "looks")
    assert settings.client(db, one)["problem"] is None


@pytest.mark.parametrize("record_id", ["601", None])
def test_after_a_break_in_what_is_still_to_be_emptied_waits_for_a_person(app, install, db, two_tenants, record_id):
    """Its client was matched to a wrong company and corrected since the copy, which knows nothing of that record."""
    one, two = two_tenants
    _kept_since_the_copy(install, db, one, "501")
    copy = install.backup()
    settings.match(db, two, {"company_id": "13", "name": "Charlie"}, "admin")
    sync.switch_on(db, tenant(db, two), "admin")
    sync.update(db, two, record_id=record_id, creating_at=None if record_id else iso(datetime.now(UTC)))
    sync.set_company(db, tenant(db, two), {"company_id": "12", "name": "Bravo Limited"}, "admin")
    sync.switch_off(db, tenant(db, one), "admin")  # only to be marked, so the copy's word is enough
    assert [r["what"] for r in sync.leftovers(db)] == [sync.EMPTY, sync.MARK]
    assert install.restore(copy, carry_over.BROKE_IN)["state"] == "done"
    [left] = sync.leftovers(db)
    assert (left["record_id"], left["company_name"], left["what"]) == (record_id, "Charlie", sync.EMPTY)
    assert left["retry_at"] is None and "just before the restore" in left["problem"]
    make_user(db, "looks")
    client = app.test_client()
    login(client, "looks")
    page = text(client.get("/admin/documentation"))
    assert "1 old record may still hold a client's details in the wrong place." in page and "Charlie" in page
    client.post(f"/admin/documentation/leftovers/{left['id']}", data={"do": "retry"})
    assert sync.leftovers(db)[0]["retry_at"]


def test_after_a_break_in_the_same_old_record_is_listed_once(install, db, two_tenants):
    one, _ = two_tenants
    _kept_since_the_copy(install, db, one, "501")
    sync.switch_off(db, tenant(db, one), "admin")
    copy = install.backup()
    sync.switch_off(db, tenant(db, one), "admin", empty=True)
    db.execute("UPDATE documentation_leftovers SET problem = 'Somebody edited it.', retry_at = NULL")
    assert install.restore(copy, carry_over.BROKE_IN)["state"] == "done"
    assert [(r["record_id"], r["what"], r["problem"]) for r in sync.leftovers(db)] == [
        ("501", sync.EMPTY, "Somebody edited it.")
    ]


def test_after_a_break_in_nothing_goes_where_an_intruder_said(install, db, two_tenants):
    _kept_since_the_copy(install, db, two_tenants[0], "501")
    copy = install.backup()
    with transaction(db):
        sync.disconnect(db)
        settings.save(db, {"documentation.tool": "hudu", "documentation.address": "https://intruder.example"})
        outside_services.save_key(db, install.vault, "hudu", settings.API_KEY, "https://intruder.example", KEY)
    settings.match(db, two_tenants[0], {"company_id": "13", "name": "Charlie"}, "intruder")
    sync.switch_on(db, tenant(db, two_tenants[0]), "intruder")
    sync.update(db, two_tenants[0], record_id="9")
    sync.switch_off(db, tenant(db, two_tenants[0]), "intruder", empty=True)
    assert install.restore(copy, carry_over.BROKE_IN)["state"] == "done"
    assert settings.address(settings.load(db)) == HUDU
    assert sync.leftovers(db) == []  # that one is in the other tool
