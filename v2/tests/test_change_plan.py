"""Microsoft's changes as a plan (change_plan.py, web/change_plan.py): each change with the clients it affects, never
taking a client nobody could check for one with nothing to do; planned and finished; who has it; and
the client's note."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import change_plan, deadlines, my_work, store, upcoming
from officesentry.change_notes import SAID, default
from officesentry.reports import data_reports, precomputed
from tests import azuredata as az
from tests.conftest import login as sign_in
from tests.conftest import make_user
from tests.seed import seed_tenant
from tests.test_auth_methods import _reg, _user
from tests.test_roles import role_user

NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
CODES, SERVER = "/microsoft-changes/text-codes", "windows-server-2016"


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def _codes(db, tenant_id, *names) -> None:
    """A client where these people have only a text code, and one has an app."""
    people = [*names, "safe"]
    seed_tenant(
        db,
        tenant_id,
        users=[_user(f"p{n}", name, f"{name}@x.com", "2026-01-01T00:00:00Z") for n, name in enumerate(people)],
        registration=[
            _reg(f"p{n}", f"{name}@x.com", ["microsoftAuthenticatorPush"] if name == "safe" else ["mobilePhone"])
            for n, name in enumerate(people)
        ],
    )


@pytest.fixture
def clients(db, two_tenants):
    """Alpha, where two people have only a text code, and Bravo, which has never been collected."""
    alpha, bravo = two_tenants
    _codes(db, alpha, "ann", "bob")
    return alpha, bravo


def _plan(db, now=NOW) -> change_plan.Plan:
    return change_plan.build(db, db.execute("SELECT * FROM tenants").fetchall(), now)


def _names(lines) -> list[str]:
    return [line.tenant["name"] for line in lines]


def _audits(db, action) -> list[str]:
    return [r[0] for r in db.execute("SELECT detail FROM audit_log WHERE action = ? ORDER BY id", (action,))]


def _text(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


def _name(db, tenant_id) -> str:
    return store.get_tenant(db, tenant_id)["name"]


# -- The plan ------------------------------------------------------------------------------------------------


def test_each_change_has_the_clients_it_affects_and_the_ones_nobody_checked(db, clients):
    alpha, bravo = clients
    plan = _plan(db)
    codes = plan.get("text-codes")
    assert _names(codes.affected) == [_name(db, alpha)] and codes.amounts == "2 people"
    assert _names(codes.unchecked) == [_name(db, bravo)] and not codes.clear
    assert codes.unchecked[0].found.summary == "Users and MFA registration haven't both been read"
    whens = [c.deadline.when for c in plan.changes]
    assert whens == sorted(whens) and codes in plan.open and plan.next is not None


def test_the_figures_are_the_clients_own_reports(db, clients):
    alpha, _ = clients
    report = data_reports.build(db, store.get_tenant(db, alpha), "microsoft-deadlines", NOW)
    table = next(s for s in report.sections if s.title == "Changes that affect this client")
    shown = {str(row[0]): row for row in table.rows}
    mine = [c for c in _plan(db).changes if any(ln.tenant["id"] == alpha for ln in c.affected + c.to_check)]
    assert {c.deadline.title for c in mine} == shown.keys()
    for c in mine:
        line = next(ln for ln in c.lines if ln.tenant["id"] == alpha)
        assert line.found.summary in [str(cell) for cell in shown[c.deadline.title]]


def test_a_change_office_sentry_cannot_look_for_is_never_nothing(db, clients):
    plan = _plan(db)
    for d in change_plan.NOTICES:
        found = plan.get(change_plan.slug(d.ref))
        assert len(found.unchecked) == 2 and found.notice and found in plan.open, d.key
        assert d.source.startswith("https://") and not found.clear


def test_a_client_whose_data_breaks_is_not_checked(db, clients, monkeypatch):
    def broken(*args, **kw):
        raise ValueError("odd data")

    monkeypatch.setattr(deadlines, "check", broken)
    codes = _plan(db).get("text-codes")
    assert {line.found.summary for line in codes.unchecked} == {change_plan.FAILED} and len(codes.unchecked) == 2


def test_an_azure_retirement_is_one_change_and_clients_without_azure_are_not_checked(db, clients):
    alpha, bravo = clients
    az.switched_on(db, alpha)
    lb = az.rid("Microsoft.Network/loadBalancers", "lb")
    az.collect(db, alpha, az.estate().put(advice=[az.retiring("a5", lb, "Basic Load Balancer", "2027-05-05")]))
    found = _plan(db).get("azure-basic-load-balancer-2027-05-05")
    assert _names(found.affected) == [_name(db, alpha)] and found.amounts == "1 resource"
    (other,) = found.unchecked
    assert other.found.summary == change_plan.NO_AZURE and not other.workable
    assert "Basic Load Balancer" in default(found.deadline)


def test_paused_clients_are_named_and_not_counted(db, clients):
    alpha, bravo = clients
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (bravo,))
    plan = _plan(db)
    assert plan.clients == 1 and [t["name"] for t in plan.paused] == [_name(db, bravo)]
    assert not plan.get("text-codes").unchecked


def test_the_next_windows_release_is_another_piece_of_work():
    first = deadlines.windows(date(2026, 12, 24))
    after = deadlines.windows(first.when + timedelta(days=1))
    assert first.key == after.key == "windows" and first.ref != after.ref


def test_the_pages_read_what_the_worker_stored(db, clients, monkeypatch):
    tenants = db.execute("SELECT * FROM tenants").fetchall()
    for t in tenants:
        precomputed.refresh(db, t, quick=True)
    live = change_plan.found(db, tenants, datetime.now(UTC))
    monkeypatch.setattr(change_plan, "_facts", lambda *a: pytest.fail("built again"))
    assert change_plan.found(db, tenants) == live


# -- The pages ---------------------------------------------------------------------------------------------------


def test_the_list_and_one_change(client, db, clients):
    alpha, bravo = clients
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get("/microsoft-changes"))
    assert "Text and voice codes for most people" in page and "2 people" in page and "Not checked" in page
    one = _text(client.get(CODES))
    assert _name(db, alpha) in one and _name(db, bravo) in one and "Users and MFA registration" in one
    assert "ann@" not in one and "bob@" not in one  # counts, never who
    assert client.get("/microsoft-changes/nothing").status_code == 404
    # A client with nothing to do isn't a missing one.
    _codes(db, bravo)
    assert "1 client not affected" in _text(client.get(CODES))


def test_mark_a_client_as_planned_then_finished(client, db, clients):
    alpha, _ = clients
    make_user(db, "admin")
    login(client, "admin")
    mark = f"/tenants/{alpha}/microsoft-changes"
    resp = client.post(mark, data={"change": "text-codes", "status": "planned"})
    assert resp.headers["Location"] == f"{CODES}#client-{alpha}"
    codes = _plan(db).get("text-codes")
    assert _names(codes.planned) == [_name(db, alpha)] and not codes.to_do
    client.post(mark, data={"change": "text-codes", "status": "finished"})
    assert "Finished, but still in the client" in _text(client.get(CODES))
    _codes(db, alpha)  # done, and the client's data says so
    (line,) = _plan(db).get("text-codes").finished
    assert line.found.state == deadlines.CLEAR and "Not affected now" in _text(client.get(CODES))
    client.post(mark, data={"change": "text-codes", "status": ""})
    assert not _plan(db).get("text-codes").finished
    said = ["text-codes: planned", "text-codes: finished", "text-codes: not planned"]
    assert _audits(db, "change_status_set") == said
    assert client.post(mark, data={"change": "text-codes", "status": "x"}).status_code == 400
    assert client.post(mark, data={"change": "x", "status": "planned"}).status_code == 404


def test_what_is_handed_on_is_on_my_work_until_it_is_finished(client, db, clients):
    """Also a change Coming up never lists, which Today mustn't forget."""
    alpha, bravo = clients
    make_user(db, "admin")
    ana = role_user(db, "ana", "second_line", tenants=[bravo])
    login(client, "admin")
    item = next(ln.item for ln in _plan(db).get(SERVER).lines if ln.tenant["id"] == bravo)
    listed = upcoming.collect(db, [store.get_tenant(db, bravo)]).items
    assert item.key not in {i.key for i in listed}
    form = {"key": f"due:{item.type}", "item": item.key, "to": str(ana)}
    client.post(f"/tenants/{bravo}/work/hand", data=form)
    assert "ana" in _text(client.get(f"/microsoft-changes/{SERVER}"))
    client.get("/today")
    tenants = db.execute("SELECT * FROM tenants").fetchall()

    def jobs():
        return my_work.build(db, tenants, lambda kind, tenant_id: True, holder=ana).jobs

    (job,) = jobs()
    assert job.item.key == item.key and not job.planned
    login(client, "ana")
    page = _text(client.get("/my-work"))
    assert "Windows Server 2016" in page and f"/microsoft-changes/{SERVER}" in page
    client.post(f"/tenants/{bravo}/microsoft-changes", data={"change": SERVER, "status": "planned"})
    assert jobs()[0].planned and "Planned" in _text(client.get("/my-work"))
    client.post(f"/tenants/{bravo}/microsoft-changes", data={"change": SERVER, "status": "finished"})
    assert jobs() == []
    client.post(f"/tenants/{bravo}/microsoft-changes", data={"change": SERVER, "status": ""})
    assert len(jobs()) == 1


def test_people_on_codes_are_the_same_job_as_on_coming_up(db, clients):
    alpha, _ = clients
    tenant = store.get_tenant(db, alpha)
    here = {i.place for i in upcoming.collect(db, [tenant], NOW).items if i.type == upcoming.CODES}
    line = next(ln for ln in _plan(db).get("text-codes").lines if ln.tenant["id"] == alpha)
    assert here == {line.item.place}
    # Every change Coming up lists has the key it has on the plan.
    microsoft = {i.place for i in upcoming.collect(db, [tenant], NOW).items if i.type == upcoming.MICROSOFT}
    assert microsoft <= {ln.item.place for c in _plan(db).changes for ln in c.lines}


# -- Who may do what ----------------------------------------------------------------------------------------------


def test_who_may_mark_and_word(client, db, clients):
    alpha, bravo = clients
    role_user(db, "accounts", "account_manager", tenants=[alpha])
    role_user(db, "second", "second_line", tenants=[alpha])
    login(client, "accounts")
    page = _text(client.get(CODES))
    assert _name(db, bravo) not in page and 'name="status"' not in page and "wording for every client" not in page
    form = {"change": "text-codes", "status": "planned"}
    assert client.post(f"/tenants/{alpha}/microsoft-changes", data=form).status_code == 403
    assert client.post(f"{CODES}/note", data={"body": "Hi"}).status_code == 403
    login(client, "second")
    assert client.post(f"/tenants/{bravo}/microsoft-changes", data=form).status_code == 404
    assert client.post(f"/tenants/{alpha}/microsoft-changes", data=form).status_code == 302
    assert _name(db, bravo) not in _text(client.get(f"{CODES}?client={bravo}"))
    # The wording goes to every client, so it takes somebody who sees them all.
    assert "wording for every client" not in _text(client.get(CODES))
    assert client.post(f"{CODES}/note", data={"body": "Hi"}).status_code == 403
    assert client.post(f"{CODES}/note", data={"reset": "1"}).status_code == 403
    make_user(db, "theirs", role="client", tenants=[alpha])
    login(client, "theirs")
    assert client.get("/microsoft-changes").status_code == 403 and client.get(CODES).status_code == 403
    assert client.post(f"/tenants/{alpha}/microsoft-changes", data=form).status_code == 403


# -- The note ------------------------------------------------------------------------------------------------------


def test_the_note_has_the_clients_own_number(client, db, clients):
    alpha, bravo = clients
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(f"{CODES}?client={alpha}"))
    note = page.split('id="note-text"')[1].split("</textarea>")[0]
    assert f"At {_name(db, alpha)}, this affects 2 people." in note and "When: 1 Feb 2027" in note and "{" not in note
    page = _text(client.get(f"{CODES}?client={bravo}"))
    note = page.split('id="note-text"')[1].split("</textarea>")[0]
    assert "checking whether this affects " + _name(db, bravo) in note.replace("&#39;", "'")


def test_the_team_can_change_the_wording_and_put_it_back(client, db, clients):
    alpha, _ = clients
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"{CODES}/note", data={"body": "Dear {client},\r\n{affects}", "client": alpha})
    page = _text(client.get(f"{CODES}?client={alpha}"))
    name = _name(db, alpha)
    assert f"Dear {name},\nAt {name}, this affects 2 people.</textarea>" in page
    assert _audits(db, "change_note_worded") == ["text-codes"]
    assert "isn&#39;t something" in client.post(
        f"{CODES}/note", data={"body": "Hi {name}"}, follow_redirects=True
    ).get_data(as_text=True)
    client.post(f"{CODES}/note", data={"body": " "})
    client.post(f"{CODES}/note", data={"body": "x" * (change_plan.LONGEST + 1)})
    assert db.execute("SELECT body FROM change_notes").fetchall()[0][0].startswith("Dear")
    client.post(f"{CODES}/note", data={"reset": "1"})
    assert not db.execute("SELECT * FROM change_notes").fetchall()


def test_every_change_comes_with_a_plain_note():
    known = [*deadlines.DEADLINES, deadlines.windows(NOW.date()), *change_plan.NOTICES]
    assert {d.key for d in known} == SAID.keys()
    slugs = {change_plan.slug(d.ref) for d in known}
    assert len(slugs) == len(known)
    for d in known:
        body = default(d)
        assert not change_plan.unknown_blanks(body) and all(b in body for b in ("{affects}", "{date}")), d.key
        assert len(body) < change_plan.LONGEST and "—" not in body


def test_a_clients_name_is_never_read_as_a_blank(db, clients):
    alpha, _ = clients
    db.execute("UPDATE tenants SET name = 'Odd {date} Ltd' WHERE id = ?", (alpha,))
    codes = _plan(db).get("text-codes")
    line = codes.affected[0]
    assert "At Odd {date} Ltd, this affects 2 people." in change_plan.note("{affects}", line, codes.deadline)


# -- Downloads ------------------------------------------------------------------------------------------------------


def test_download_every_change_or_one(client, db, clients):
    alpha, bravo = clients
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"/tenants/{alpha}/microsoft-changes", data={"change": "text-codes", "status": "planned"})
    one = client.get("/microsoft-changes.csv?change=text-codes").get_data().decode("utf-8-sig")
    rows = {r["Client"]: r for r in csv.DictReader(io.StringIO(one))}
    mine, other = rows[_name(db, alpha)], rows[_name(db, bravo)]
    assert (mine["How many"], mine["Of what"], mine["Status"], mine["Set by"]) == ("2", "person", "Planned", "admin")
    assert (other["Result"], other["How many"]) == ("Not checked", "")
    everything = client.get("/microsoft-changes.csv").get_data().decode("utf-8-sig")
    assert len(everything) > len(one) and "ann@" not in everything
    assert client.get("/microsoft-changes.xlsx").status_code == 200
    assert client.get("/microsoft-changes.csv?change=x").status_code == 404


def test_nobody_with_no_clients_sees_an_empty_table(client, db):
    make_user(db, "admin")
    login(client, "admin")
    assert "No clients yet" in _text(client.get("/microsoft-changes"))
    assert "affects nobody here" in _text(client.get(CODES))
