"""The Helpdesk page (web/home.helpdesk): who starts on it, and that the outages, the search and the people and devices
looked up lately (web/recent.py) hold nothing the person can't open."""

from __future__ import annotations

import re

import pytest

from officesentry import lifecycle, store
from officesentry.db import connect
from officesentry.snapshot import TenantSnapshot
from officesentry.web import create_app, public_demo, recent
from tests.conftest import PASSWORD, login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_roles import role_user


def _html(client, url="/helpdesk") -> str:
    resp = client.get(url)
    assert resp.status_code == 200, (url, resp.status_code)
    return resp.get_data(as_text=True)


def _listed(client) -> list[str]:
    """The links under Looked up recently, in order."""
    page = _html(client)
    start = page.find('<ul class="list looked-up">')
    return re.findall(r'href="([^"]+)"', page[start : page.index("</ul>", start)]) if start >= 0 else []


def _objects(db, tenant_id, collector, kind) -> list[dict]:
    return TenantSnapshot(db, store.get_tenant(db, tenant_id)).objects(collector, kind)


@pytest.fixture
def seeded(db, two_tenants):
    for tenant_id in two_tenants:
        seed_tenant(db, tenant_id)
    return two_tenants


@pytest.fixture
def paths(db, seeded):
    """A person's and a device's page at each client."""
    return {
        t: (
            f"/tenants/{t}/users/{_objects(db, t, 'users', 'user')[0]['_id']}",
            f"/tenants/{t}/devices/{_objects(db, t, 'devices', 'managed_device')[0]['_id']}",
        )
        for t in seeded
    }


def test_first_line_starts_there_and_reaches_a_caller_without_the_menu(client, db, seeded):
    alpha, _ = seeded
    role_user(db, "fl", "first_line", tenants=[alpha])
    assert login(client, "fl").headers["Location"] == "/helpdesk"
    assert client.get("/home").headers["Location"] == "/helpdesk"
    assert client.get("/today").headers["Location"] == "/helpdesk"  # an old bookmark: Today has nothing for them
    page = _html(client)
    menu = page[page.index('<nav class="nav bar-nav"') : page.index("</nav>")]
    assert re.findall(r'<a href="([^"]+)"', menu)[0] == "/helpdesk" and 'data-go="h"' in menu
    assert 'href="/today"' not in page and "Nothing to show" not in page
    form = page[page.index("data-finder") : page.index("</form>", page.index("data-finder"))]
    assert 'action="/search"' in page and 'name="q"' in form and "autofocus" in form
    # What the box asks as they type, and where its button goes without script.
    person = _objects(db, alpha, "users", "user")[0]
    name = person["displayName"]
    rows = client.get("/jump", query_string={"q": f"{name} alpha"}).get_json()["rows"]
    href = f"/tenants/{alpha}/users/{person['_id']}"
    assert href in [r["href"] for r in rows]
    assert href in _html(client, f"/search?q={name}+alpha")
    assert client.get(href).status_code == 200


def test_my_work_is_linked_for_whoever_can_be_handed_some(client, db, two_tenants):
    """First line can look after somebody leaving, so they have the link. Someone who can't see people either could be
    handed nothing, so a link would only open a page saying so."""
    for key, role, linked in (
        ("no_people", "first_line", False),
        ("first", "first_line", True),
        ("second", "second_line", True),
    ):
        uid = role_user(db, key, role, tenants=[two_tenants[0]])
        if key == "no_people":
            db.execute(
                "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at)"
                " VALUES (?, 'reports.people', NULL, 0, '')",
                (uid,),
            )
        login(client, key)
        page = _html(client)
        assert "<h1>Helpdesk" in page
        assert ('href="/my-work"' in page) is linked, key  # nowhere on the page, the menu's links included
        client.post("/logout")


def test_everyone_else_starts_where_they_did(client, db, two_tenants):
    alpha, _ = two_tenants
    for key, home in (("second_line", "/today"), ("auditor", "/today"), ("account_manager", "/today")):
        role_user(db, key, key, tenants=[alpha])
        assert login(client, key).headers["Location"] == home, key
        assert 'href="/helpdesk"' not in _html(client, "/today"), key
        client.post("/logout")
    make_user(db, "them", role="client", tenants=[alpha])
    assert login(client, "them").headers["Location"] == "/"
    assert client.get("/helpdesk").status_code == 403
    client.post("/logout")
    # Someone who may not search across clients has no use for it: they start on Clients.
    uid = role_user(db, "narrow", "first_line", tenants=[alpha])
    db.execute(
        "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at)"
        " VALUES (?, 'clients.compare', NULL, 0, '')",
        (uid,),
    )
    assert login(client, "narrow").headers["Location"] == "/"
    assert client.get("/helpdesk").status_code == 403


def test_it_is_never_a_choice(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert client.post("/account/home", data={"home": "helpdesk"}).status_code == 400
    assert 'value="helpdesk"' not in _html(client, "/account")


def test_people_and_devices_opened_are_listed_newest_first_with_todays_name(client, db, seeded, paths):
    alpha, bravo = seeded
    role_user(db, "fl", "first_line", tenants=[alpha, bravo])
    login(client, "fl")
    assert _listed(client) == [] and "show here" in _html(client)
    person, device = paths[alpha]
    for url in (person, device, paths[bravo][0], person):
        _html(client, url)
    assert _listed(client) == [person, paths[bravo][0], device]
    # A download or a page that isn't there is no lookup.
    assert client.get(f"{paths[bravo][1]}.xlsx").status_code == 200
    assert client.get(f"/tenants/{alpha}/users/nobody").status_code == 404
    assert len(_listed(client)) == 3
    page = _html(client)
    name = _objects(db, alpha, "users", "user")[0]["displayName"]
    assert f'{name}<span class="jump-where"> · Alpha Ltd</span>' in page
    # Nothing about whom is stored but the ID.
    keys = [r[0] for r in db.execute("SELECT report_key FROM recent_reports")]
    assert sorted(k.partition(":")[0] for k in keys) == ["device", "person", "person"] and name not in "".join(keys)
    unpack(db)
    user_id = person.rsplit("/", 1)[1]
    db.execute(
        "UPDATE objects SET data = json_set(data, '$.displayName', 'New <b>Name</b>') WHERE kind = 'user'"
        " AND object_id = ? AND run_id IN (SELECT id FROM runs WHERE tenant_id = ?)",
        (user_id, alpha),
    )
    assert "New &lt;b&gt;Name&lt;/b&gt;" in _html(client)
    # Gone from the client's latest data: gone from the list.
    db.execute(
        "DELETE FROM objects WHERE kind = 'user' AND object_id = ?"
        " AND run_id IN (SELECT id FROM runs WHERE tenant_id = ?)",
        (user_id, alpha),
    )
    assert _listed(client) == [paths[bravo][0], device]


def test_a_device_is_listed_once_whichever_of_its_ids_opened_it(client, db, seeded, paths):
    alpha, _ = seeded
    joined = next(d for d in _objects(db, alpha, "devices", "managed_device") if d.get("azureADDeviceId"))
    role_user(db, "fl", "first_line", tenants=[alpha])
    login(client, "fl")
    for one in (joined["azureADDeviceId"], joined["_id"], joined["_id"].upper()):
        _html(client, f"/tenants/{alpha}/devices/{one}")
    assert _listed(client) == [f"/tenants/{alpha}/devices/{joined['_id']}"]


def test_nothing_they_can_no_longer_open_is_listed(client, db, seeded, paths):
    alpha, bravo = seeded
    uid = role_user(db, "fl", "first_line", tenants=[alpha, bravo])
    login(client, "fl")
    for url in (*paths[alpha], *paths[bravo]):
        _html(client, url)
    assert len(_listed(client)) == 4

    def deny(capability, tenant_id):
        db.execute(
            "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at) VALUES (?, ?, ?, 0, '')",
            (uid, capability, tenant_id),
        )

    deny("reports.people", alpha)
    deny("reports.devices", bravo)
    assert _listed(client) == [paths[bravo][0], paths[alpha][1]]
    db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id = ?", (uid, bravo))
    assert _listed(client) == [paths[alpha][1]]
    assert "Bravo" not in _html(client) and f"/tenants/{bravo}/" not in _html(client)
    db.execute("UPDATE tenants SET archived_at = '2026-01-01T00:00:00Z' WHERE id = ?", (alpha,))
    assert "No clients to look after yet" in _html(client) and _listed(client) == []
    db.execute("UPDATE tenants SET archived_at = NULL WHERE id = ?", (alpha,))
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert not db.execute("SELECT 1 FROM recent_reports WHERE tenant_id = ?", (alpha,)).fetchone()


def test_the_list_is_each_persons_own_and_can_be_cleared(client, db, seeded, paths):
    alpha, _ = seeded
    for name in ("one", "two"):
        role_user(db, name, "first_line", tenants=[alpha])
    login(client, "one")
    _html(client, paths[alpha][0])
    client.post("/logout")
    login(client, "two")
    assert _listed(client) == []
    _html(client, paths[alpha][1])
    resp = client.post("/reports/recent/clear", data={"next": "/helpdesk"})
    assert resp.headers["Location"] == "/helpdesk" and _listed(client) == []
    client.post("/logout")
    login(client, "one")
    assert _listed(client) == [paths[alpha][0]]


def test_lookups_and_reports_dont_push_each_other_out_or_mix(client, db, seeded, paths, monkeypatch):
    alpha, _ = seeded
    monkeypatch.setattr(recent, "KEPT", 2)
    make_user(db, "admin")
    login(client, "admin")
    people = [u["_id"] for u in _objects(db, alpha, "users", "user")][:3]
    for url in ("data/mfa", "data/licences", *(f"users/{p}" for p in people)):
        _html(client, f"/tenants/{alpha}/{url}")
    assert _listed(client) == [f"/tenants/{alpha}/users/{p}" for p in reversed(people[1:])]
    rows = client.get("/jump/recent").get_json()["rows"]
    assert [r["href"] for r in rows] == [f"/tenants/{alpha}/data/licences", f"/tenants/{alpha}/data/mfa"]
    shown = _html(client, f"/tenants/{alpha}/data")
    assert "person:" not in shown


def test_nothing_is_kept_from_a_clients_portal_or_the_public_demo(client, cfg, db, seeded, paths, full_client_portal):
    alpha, _ = seeded
    make_user(db, "them", role="client", tenants=[alpha])
    login(client, "them")
    _html(client, paths[alpha][0])
    client.post("/logout")
    role_user(db, "tech", "second_line", tenants=[alpha])
    login(client, "tech")
    assert client.post(f"/tenants/{alpha}/client-portal/preview").status_code == 302
    _html(client, paths[alpha][0])
    assert client.get("/helpdesk").status_code == 404
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
    cfg.public_demo = True
    make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    visitor = create_app(cfg).test_client()
    _html(visitor, paths[alpha][0])
    assert "Looked up recently" not in _html(visitor)
    assert not db.execute("SELECT 1 FROM recent_reports").fetchone()


def test_a_person_shows_while_the_database_is_busy(client, cfg, db, seeded, paths):
    alpha, _ = seeded
    role_user(db, "fl", "first_line", tenants=[alpha])
    login(client, "fl")
    other = connect(cfg.db_path)
    try:
        other.execute("BEGIN IMMEDIATE")
        _html(client, paths[alpha][0])
        other.execute("ROLLBACK")
    finally:
        other.close()
    assert _listed(client) == []


def test_it_says_what_is_known_of_microsofts_outages(client, db, two_tenants):
    alpha, bravo = two_tenants
    role_user(db, "fl", "first_line", tenants=[alpha, bravo])
    login(client, "fl")
    assert "We couldn't check whether Microsoft has an outage" in _html(client)
    seed_tenant(db, alpha)
    page = _html(client)
    if "Microsoft is having trouble" in page:  # the seeded client's own incident
        assert "1 client couldn't be checked" in page
    else:
        assert "at the clients we could check. 1 client couldn't be checked." in re.sub(r"\s+", " ", page)
    db.execute("UPDATE tenants SET enabled = 0")  # paused: nothing to say about it
    page = _html(client)
    assert "couldn't be checked" not in page and "We couldn't check" not in page


def test_the_jump_box_offers_today_only_to_someone_who_has_it(client, db, two_tenants):
    alpha, _ = two_tenants
    role_user(db, "fl", "first_line", tenants=[alpha])
    role_user(db, "sl", "second_line", tenants=[alpha])
    for who, has in (("fl", False), ("sl", True)):
        client.post("/login", data={"username": who, "password": PASSWORD})
        hrefs = [r["href"] for r in client.get("/jump?q=today").get_json()["rows"]]
        assert ("/today" in hrefs) is has, who
        assert "/helpdesk" in [r["href"] for r in client.get("/jump?q=helpdesk").get_json()["rows"]]
        client.post("/logout")


def test_a_role_without_people_gets_the_page_for_its_clients(client, db, seeded, paths):
    alpha, _ = seeded
    uid = role_user(db, "fl", "first_line", tenants=[alpha])
    for capability in ("reports.people", "reports.devices"):
        db.execute(
            "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at) VALUES (?, ?, NULL, 0, '')",
            (uid, capability),
        )
    login(client, "fl")
    page = _html(client)
    assert "Part of the client's name is enough" in page and "computer's name" not in page
