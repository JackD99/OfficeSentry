"""What each client needs set up in the MSP's own tools (2.14): the second part of its setup checklist, the filter on
Client settings, *Not needed*, and what to stop when a client leaves.

A tool that isn't switched on is never mentioned, and a company's name or an agreed number never shows to somebody who
can't open the page it's on."""

# ruff: noqa: F811 - fixtures from other test files

from __future__ import annotations

import html
import re

import pytest

from officesentry import client_portal, client_settings, client_tools, domain_lookups, roles, seat_records, store
from officesentry import seats as seat_rules
from officesentry.client_tools import DONE, LOOK, SKIPPED, TODO
from officesentry.db import utcnow
from tests import test_autotask as at
from tests import test_documentation as doc
from tests.conftest import login, make_user
from tests.test_alerts import audit_rows, public_dns  # noqa: F401
from tests.test_documentation import service  # noqa: F401
from tests.test_roles import role_user, store_user

MATCHED = "Zebrafish Holdings"  # a company that turns up nowhere by chance
AGREED = 4321


def text(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return html.unescape(resp.get_data(as_text=True))


def items(db, tenant_id: int) -> dict[str, client_tools.Item]:
    tenant = store.get_tenant(db, tenant_id)
    return {i.key: i for i in client_tools.for_clients(db, [tenant])[tenant_id]}


def match(db, tenant_id: int, company: int = 7, name: str = MATCHED) -> None:
    at.companies(db, (company, name))
    at.autotask.set_company(db, tenant_id, {"company_id": company, "name": name}, "admin")


def agree(db, tenant_id: int, n: int = AGREED) -> None:
    month = seat_rules.month_of(at.datetime.now(at.UTC))
    seat_records.agree(db, tenant_id, seat_rules.PEOPLE, month, n, None, "admin")


def collected(db, *tenant_ids: int) -> None:
    """Microsoft's side of the checklist done, without collecting anything."""
    from officesentry.schedule import nightly_collectors

    for tid in tenant_ids:
        db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (utcnow(), tid))
        for key in nightly_collectors():
            run = store.enqueue_run(db, tid, key)
            if key == "connection":
                found = {"client_id": "c", "permissions_checked": True, "roles_checked": True, "global_reader": True}
                store.add_objects(db, run, "connection", [("connection", found)])
            store.finish_run(db, run, "succeeded")


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


# -- Which tools, and how each stands -------------------------------------------------------------------------


def test_a_tool_that_is_off_is_never_mentioned(admin, db, vault, two_tenants):
    alpha, _ = two_tenants
    assert items(db, alpha) == {}
    at.connect(db, vault, **{"autotask.enabled": "0"})
    assert items(db, alpha) == {}
    for page in (f"/tenants/{alpha}/manage", f"/tenants/{alpha}", f"/tenants/{alpha}/offboard"):
        assert "our own tools" not in text(admin.get(page)), page


def test_the_ticket_company(db, vault, two_tenants):
    alpha, bravo = two_tenants
    at.connect(db, vault)
    assert items(db, alpha)["autotask"].state == TODO and "your own company" in items(db, alpha)["autotask"].says
    at.autotask.save_settings(db, {"autotask.unmapped": "skip"})
    assert "it gets no tickets" in items(db, alpha)["autotask"].says
    match(db, alpha)
    done = items(db, alpha)["autotask"]
    assert (done.state, done.left) == (DONE, False) and MATCHED in done.says
    assert items(db, bravo)["autotask"].state == TODO

    db.execute("UPDATE autotask_company_list SET name = 'Somebody else' WHERE company_id = 7")
    assert items(db, alpha)["autotask"].state == LOOK and "Somebody else" in items(db, alpha)["autotask"].says
    db.execute("DELETE FROM autotask_company_list")
    gone = items(db, alpha)["autotask"]
    assert gone.state == LOOK and gone.left and "isn't active" in gone.says and MATCHED not in gone.in_short


def test_the_documentation_record(db, vault, two_tenants, service):
    alpha, _ = two_tenants
    assert "documentation" not in items(db, alpha)
    doc.connect(db, vault, service)
    assert items(db, alpha)["documentation"].state == TODO
    tenant = store.get_tenant(db, alpha)
    doc.sync.set_company(db, tenant, {"company_id": "11", "name": "Alpha Ltd"}, "admin")
    off = items(db, alpha)["documentation"]
    assert off.state == TODO and "isn't switched on" in off.says and off.page == "documentation.client"
    doc.sync.switch_on(db, tenant, "admin")
    assert items(db, alpha)["documentation"].state == DONE
    doc.sync.update(db, alpha, stopped="edited", problem="Somebody edited it")
    assert items(db, alpha)["documentation"].state == LOOK


def test_agreed_seats_once_any_client_has_them(db, two_tenants):
    alpha, bravo = two_tenants
    assert not items(db, alpha)
    agree(db, bravo)
    assert items(db, bravo)["seats"].says == "Agreed for people."
    assert items(db, alpha)["seats"].state == TODO and not items(db, alpha)["seats"].in_short


def test_domain_lookups_have_nothing_to_do(db, two_tenants):
    alpha, _ = two_tenants
    domain_lookups.switch(db, True, "admin")
    assert items(db, alpha)["domain_lookups"].state == DONE
    domain_lookups.leave_out(db, alpha, True, "admin")
    out = items(db, alpha)["domain_lookups"]
    assert (out.state, out.left, out.may_skip) == (SKIPPED, False, False)


# -- Not needed -----------------------------------------------------------------------------------------------


def test_not_needed_and_needed_again(admin, db, vault, two_tenants):
    alpha, bravo = two_tenants
    at.connect(db, vault)
    url = f"/tenants/{alpha}/setup/needed"
    page = text(admin.post(url, data={"item": "autotask", "needed": "0"}, follow_redirects=True))
    assert "Autotask company isn't needed for Alpha" in page and "It is needed" in page
    assert items(db, alpha)["autotask"].state == SKIPPED and items(db, bravo)["autotask"].state == TODO
    assert client_settings.changed(db, alpha)["not_needed.autotask"][0] == "admin"
    match(db, alpha)  # set up anyway: that wins
    assert items(db, alpha)["autotask"].state == DONE
    admin.post(url, data={"item": "autotask", "needed": "1"})
    assert not client_settings.own(db, alpha, client_settings.NOT_NEEDED_KEYS)
    logged = [(r["action"], r["detail"]) for r in audit_rows(db, "client_setup_not_needed", "client_setup_needed")]
    assert logged == [("client_setup_not_needed", "Autotask company"), ("client_setup_needed", "Autotask company")]
    for bad in ({"item": "autotask"}, {"item": "seats", "needed": "0"}, {"item": "x", "needed": "0"}):
        assert admin.post(url, data=bad).status_code == 400, bad


# -- The pages -----------------------------------------------------------------------------------------------


def test_the_checklist_goes_on_past_microsoft(admin, db, vault, two_tenants):
    alpha, _ = two_tenants
    at.connect(db, vault)
    overview = text(admin.get(f"/tenants/{alpha}"))
    assert "Set up Alpha" in overview and "Microsoft 365</h3>" in overview and "Your own tools</h3>" in overview
    collected(db, alpha)
    overview = text(admin.get(f"/tenants/{alpha}"))
    assert "Your own tools</h2>" in overview and "1 thing left to set up" in overview
    assert "Admin consent granted" not in overview
    assert f"/admin/alerts/autotask#client-{alpha}" in overview or f"autotask#client-{alpha}" in overview
    match(db, alpha)
    assert "our own tools" not in text(admin.get(f"/tenants/{alpha}"))  # done: the overview says no more
    manage = text(admin.get(f"/tenants/{alpha}/manage"))
    assert "Nothing left to set up" in manage and MATCHED in manage


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_client_settings_shows_the_clients_that_were_missed(admin, db, vault, two_tenants, layout):
    alpha, bravo = two_tenants
    db.execute("UPDATE users SET layout = ?", (layout,))
    collected(db, alpha, bravo)
    names = lambda page: set(re.findall(r'data-name="(\w+)', page))  # noqa: E731
    assert "left to set up" not in text(admin.get("/admin/tenants"))
    at.connect(db, vault)
    match(db, alpha)
    every = text(admin.get("/admin/tenants"))
    assert names(every) == {"alpha", "bravo"} and "Left to set up: Autotask company" in every
    some = text(admin.get("/admin/tenants?show=left"))
    assert names(some) == {"bravo"} and re.search(r'Something left to set up <span class="count">1<', some)
    match(db, bravo, 8, "Bravo")
    assert "Nothing left to set up" in text(admin.get("/admin/tenants?show=left"))
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (alpha,))
    assert names(text(admin.get("/admin/tenants?show=left"))) == {"alpha"}  # Microsoft's side counts too


def test_what_to_stop_when_a_client_leaves(admin, db, vault, two_tenants):
    alpha, bravo = two_tenants
    at.connect(db, vault, **{"autotask.enabled": "0"})  # off since: its company and tickets are still there
    match(db, alpha)
    db.execute(
        "INSERT INTO autotask_tickets (alert_key, tenant_id, ticket_id, title, event, company_id, payload, created_at)"
        " VALUES ('k', ?, 9, 'x', 'findings.new', 7, '{}', ?)",
        (alpha, utcnow()),
    )
    agree(db, alpha)
    page = text(admin.get(f"/tenants/{alpha}/offboard"))
    assert "Stop it in your own tools" in page and MATCHED in page and "1 ticket may still be open in Autotask" in page
    assert "Agreed for people." in page and "4,321" not in page
    assert "Stop it in your own tools" not in text(admin.get(f"/tenants/{bravo}/offboard"))


# -- Who sees what --------------------------------------------------------------------------------------------


def _everything_on(db, vault, tenant_id: int) -> None:
    at.connect(db, vault)
    match(db, tenant_id)
    agree(db, tenant_id)
    collected(db, tenant_id)


def _pages(client, tenant_id: int) -> str:
    pages = ("/admin/tenants", "/admin/tenants?show=left", f"/tenants/{tenant_id}", f"/tenants/{tenant_id}/manage")
    return "\n".join(text(client.get(p)) for p in pages)


def test_names_and_numbers_only_for_those_who_can_open_them(client, db, vault, two_tenants):
    alpha, bravo = two_tenants
    _everything_on(db, vault, alpha)
    lead = role_user(db, "lead", "team_leader", tenants=[alpha])  # manages clients, not settings
    roles.set_overrides(db, "admin", store_user(db, lead), [roles.Override("billing.view", None, False)])
    login(client, "lead")
    pages = _pages(client, alpha) + text(client.get(f"/tenants/{alpha}/offboard"))
    assert MATCHED not in pages and "4,321" not in pages and "Agreed seats" not in pages
    assert "Tickets in Autotask" in pages  # that there's something to stop is theirs to know

    at.autotask.set_company(db, alpha, None, "admin")
    pages = _pages(client, alpha)
    assert "Ask somebody who manages settings to set it up." in pages and "autotask#client" not in pages
    url = f"/tenants/{alpha}/setup/needed"
    assert client.post(url, data={"item": "autotask", "needed": "0"}).status_code == 302
    assert items(db, alpha)["autotask"].state == SKIPPED
    assert client.post(url, data={"item": "seats", "needed": "0"}).status_code == 400  # not theirs to see

    db.execute("DELETE FROM seat_agreements")
    agree(db, bravo)
    client_tools.set_needed(db, store.get_tenant(db, alpha), items(db, alpha)["seats"], False, "admin")
    assert items(db, alpha)["seats"].state == SKIPPED
    assert "Agreed seats" not in _pages(client, alpha)  # nor once somebody else has set them aside
    assert client.post(url, data={"item": "seats", "needed": "1"}).status_code == 400


def test_staff_who_only_read_are_not_told_what_they_cannot_do(client, db, vault, two_tenants):
    alpha, _ = two_tenants
    _everything_on(db, vault, alpha)
    at.autotask.set_company(db, alpha, None, "admin")
    role_user(db, "first", "first_line", tenants=[alpha])
    login(client, "first")
    pages = _pages(client, alpha)
    assert (
        "Autotask" not in pages and "4,321" not in pages and "own tools" not in pages.replace("in your own tools.", "")
    )
    assert client.post(f"/tenants/{alpha}/setup/needed", data={"item": "autotask", "needed": "0"}).status_code == 403


def test_an_account_manager_sees_the_seats(client, db, vault, two_tenants):
    alpha, bravo = two_tenants
    _everything_on(db, vault, alpha)
    collected(db, bravo)
    role_user(db, "acc", "account_manager", tenants=[bravo])
    login(client, "acc")
    page = text(client.get(f"/tenants/{bravo}/manage"))
    assert "Agreed seats" in page and f"/tenants/{bravo}/seats#agreed" in page and "Autotask" not in page


def test_a_clients_own_people_see_none_of_it(client, db, vault, two_tenants):
    alpha, _ = two_tenants
    _everything_on(db, vault, alpha)
    at.autotask.set_company(db, alpha, None, "admin")
    client_portal.save(db, client_portal.EVERYTHING, "admin")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    page = text(client.get(f"/tenants/{alpha}"))
    assert "own tools" not in page and "Autotask" not in page and "4,321" not in page
    assert client.get("/admin/tenants").status_code in (403, 404)
    denied = client.post(f"/tenants/{alpha}/setup/needed", data={"item": "autotask", "needed": "0"})
    assert denied.status_code in (403, 404)
