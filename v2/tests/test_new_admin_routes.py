"""The check on new routes to admin (2.13): it starts from what's there when a client is first read, alerts on what
comes after, and says nothing about a route to anyone who can't open Routes to admin.

Microsoft is simulated at the HTTP level (``tests.seed``), and the findings are brought up to date by the collection
itself, as the worker does."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import alerts, autotask, findings, roles, store
from officesentry.admin_routes import UNIT_ROLE
from officesentry.checks import RULES
from officesentry.graph import GraphClient
from officesentry.reports import behind
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import graphdata as gd
from tests import groupdata as grp
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_alerts import HOOK, alerting, configure, public_dns  # noqa: F401
from tests.test_api import issue as issue_token
from tests.test_autotask import accepts_tickets, companies, connect, names_company
from tests.test_collectors import SKUS
from tests.test_identity_collectors import eligible
from tests.test_roles import role_user, store_user
from tests.test_routes_to_admin import (  # noqa: F401
    APP_ADMIN,
    DINA,
    MO,
    OLLIE,
    REFUSED,
    build,
    found,
    group,
    owns,
    role,
    world,
)

KEY = "admin_routes"
# What the finding, an alert and a ticket may not say: who, through what, or which of the two it's through.
SECRET = ("Mo Ali", "mo@x.com", "Tenant admins", "Mail Sync Pro", "rg1", "sp-evil", MO["id"], "group", "owner", "Owns")


@pytest.fixture
def synced(monkeypatch):
    """What each findings sync did, as the worker is told it."""
    seen, sync = [], findings.sync
    monkeypatch.setattr(findings, "sync", lambda *a, **kw: seen.append(sync(*a, **kw)) or seen[-1])
    return seen


@pytest.fixture
def alpha(db, two_tenants, world, synced):  # noqa: F811
    """A client whose starting point has been set, with the routes of ``world`` in it."""
    seed_tenant(db, two_tenants[0], **world)
    return two_tenants[0]


def routes(db, tenant_id) -> dict:
    """The routes it has open, by reference."""
    sql = "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL"
    return {f["subject"].removeprefix("Route "): f for f in db.execute(sql, (tenant_id, KEY))}


def news(db, stats) -> list:
    """The routes somebody would be alerted to."""
    rows = [db.execute("SELECT * FROM findings WHERE id = ?", (i,)).fetchone() for i in stats["opened"]]
    return [f for f in rows if f["rule_key"] == KEY]


def judged(db, tenant_id) -> str:
    """The version the client's starting point was set with, with the day it began while it waits. "" before that."""
    sql = "SELECT revised FROM check_revisions WHERE tenant_id = ? AND rule_key = ?"
    return (db.execute(sql, (tenant_id, KEY)).fetchone() or [""])[0]


def said(db, tenant_id) -> tuple[str, str]:
    """What the check says of the client now, as the Findings page has it."""
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    (result,) = [r for r in findings.standing(snap) if r.key == KEY]
    return result.status, result.summary


def give(monkeypatch, *people, gid="rg1"):
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, gid: [*grp.OWNERS[gid], *(owns(p) for p in people)]})


def apps(world, **changed) -> dict:  # noqa: F811
    return {**world, "admin_apps_kw": {**world["admin_apps_kw"], **changed}}


def refuse(db, tenant_id, collector):
    """A collection of one source where Microsoft refuses every call."""
    store.enqueue_run(db, tenant_id, collector)
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.get(re.compile(r"https://graph\.microsoft\.com/.*"), status=403, json=REFUSED[1])
        run = store.claim_next_run(db)
        client = GraphClient(lambda: "t", sleep=lambda s: None)
        assert execute_run(db, run, lambda *a: client) in ("failed", "partial")


# -- Where a client starts ---------------------------------------------------------------------------------------


def test_the_first_collection_is_the_starting_point(db, alpha, synced):
    # Ollie and the guest own a role group each, Dina and a bot own the app, and a blocked owner is no route.
    assert sorted(f["severity"] for f in routes(db, alpha).values()) == ["high", "high", "high", "medium"]
    assert not any(news(db, s) for s in synced) and judged(db, alpha)
    assert not db.execute("SELECT 1 FROM findings WHERE check_update IS NOT NULL").fetchone()  # nor an update's doing


def test_which_checks_start_quiet_and_which_lapse():
    """The two settings sit side by side on a check. Swapped, a new client's first collection would alert everyone."""
    # Read only once somebody has switched them on or approved them, often long after the client was added.
    later = {"software_attacks", "software_supported", "azure_server_backup", "azure_open_to_internet"}
    assert {r.key for r in RULES if r.starts_quiet} == {"admin_routes", *later}
    daily = {"antivirus_on", "dlp_test_mode", *later}  # what was fine two nights ago may not be now
    assert {r.key for r in RULES if r.lapses} == {"directory_sync_running", "password_hash_sync", *daily}


def test_a_client_from_before_the_upgrade_starts_the_same_way(client, db, alpha, synced, world):  # noqa: F811
    db.execute("DELETE FROM findings WHERE rule_key = ?", (KEY,))
    db.execute("DELETE FROM check_revisions WHERE rule_key = ?", (KEY,))
    seed_tenant(db, alpha, **world)
    assert len(routes(db, alpha)) == 4 and not news(db, synced[-1])
    make_user(db, "lead")
    login(client, "lead")
    fid = next(iter(routes(db, alpha).values()))["id"]
    assert "when this check first ran for the client" in client.get(f"/tenants/{alpha}/findings/{fid}").text


def test_the_starting_point_waits_for_a_complete_read(db, two_tenants, monkeypatch, synced, world):  # noqa: F811
    """What can be read is there to see, and nothing is news until everything was, once."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **apps(world, status={"appRoleAssignedTo": REFUSED}))
    assert not routes(db, alpha) and not judged(db, alpha)  # a whole source is missing
    seed_tenant(db, alpha, **apps(world, status={"owners": REFUSED}))
    assert len(routes(db, alpha)) == 2 and " since " in judged(db, alpha)
    seed_tenant(db, alpha, **world)
    assert len(routes(db, alpha)) == 4 and not any(news(db, s) for s in synced)
    assert judged(db, alpha) == "2.13"
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **world)
    assert len(news(db, synced[-1])) == 1


@pytest.mark.parametrize("bare", [False, True])
def test_a_client_that_can_never_be_read_in_full_starts_with_what_can(
    db,
    two_tenants,
    monkeypatch,
    synced,
    world,  # noqa: F811
    bare,
):
    """After two weeks, also for one with no route in what can be read."""
    alpha, _ = two_tenants
    if bare:
        monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg1": [], "rg2": []})
    never = apps(world, status={"owners": REFUSED})
    seed_tenant(db, alpha, **never)
    assert len(routes(db, alpha)) == (0 if bare else 2)
    long_ago = (datetime.now(UTC) - timedelta(days=findings.SETTLE_DAYS + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE check_revisions SET revised = ? WHERE rule_key = ?", (f"2.13 since {long_ago}", KEY))
    seed_tenant(db, alpha, **never)
    assert judged(db, alpha) == "2.13" and not any(news(db, s) for s in synced)
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **never)
    assert len(news(db, synced[-1])) == 1


def test_a_client_with_no_routes_hears_of_its_first(db, two_tenants, monkeypatch, synced, world):  # noqa: F811
    alpha, _ = two_tenants
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg1": [], "rg2": []})
    bare = apps(world, owners={})
    seed_tenant(db, alpha, **bare)
    assert not routes(db, alpha) and judged(db, alpha)
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **bare)
    assert len(news(db, synced[-1])) == 1


# -- What comes and goes -----------------------------------------------------------------------------------------


def test_a_new_route_is_news_once(db, alpha, monkeypatch, synced, world):  # noqa: F811
    before = set(routes(db, alpha))
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **world)
    (new,) = news(db, synced[-1])
    assert new["severity"] == "high" and set(routes(db, alpha)) - before == {new["subject"].removeprefix("Route ")}
    seed_tenant(db, alpha, **world)
    assert not news(db, synced[-1])


def test_a_closed_route_that_returns_is_news_again(db, alpha, monkeypatch, synced, world):  # noqa: F811
    had, as_owned = routes(db, alpha), grp.OWNERS
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg1": []})
    seed_tenant(db, alpha, **world)
    (closed,) = set(had) - set(routes(db, alpha))
    monkeypatch.setattr(grp, "OWNERS", as_owned)
    seed_tenant(db, alpha, **world)
    (back,) = news(db, synced[-1])
    assert back["id"] == had[closed]["id"] and back["reopened_at"]


def test_a_route_that_reaches_further_is_a_new_one(db, alpha, monkeypatch, synced, world):  # noqa: F811
    """The guest's group is given a role that can hand out the others."""
    team = {"@odata.type": "#microsoft.graph.group", "id": "rg2", "displayName": "Mail team"}
    given = {**role("r7", "role-pra", OLLIE), "principalId": "rg2", "principal": team}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, given])
    seed_tenant(db, alpha, **world)
    assert [f["severity"] for f in news(db, synced[-1])] == ["high"] and len(routes(db, alpha)) == 4


def test_an_app_somebody_new_controls(db, alpha, monkeypatch, synced, world):  # noqa: F811
    given = role("r9", APP_ADMIN, MO, scope="/sp-evil")
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, given])
    seed_tenant(db, alpha, **world)
    assert len(news(db, synced[-1])) == 1


def test_switching_on_what_you_could_already_is_not_news(db, alpha, monkeypatch, synced, world):  # noqa: F811
    monkeypatch.setattr(
        gd, "GROUP_ELIGIBILITY", {"rg1": [eligible("s1", "rg1", MO["id"], "Mo Ali", "mo@x.com", access="owner")]}
    )
    seed_tenant(db, alpha, **world)
    assert [f["severity"] for f in news(db, synced[-1])] == ["medium"]
    had = set(routes(db, alpha))
    as_owned = grp.OWNERS
    give(monkeypatch, MO)  # switched on for the afternoon
    seed_tenant(db, alpha, **world)
    assert not news(db, synced[-1]) and set(routes(db, alpha)) == had
    monkeypatch.setattr(grp, "OWNERS", as_owned)
    seed_tenant(db, alpha, **world)
    assert not news(db, synced[-1]) and set(routes(db, alpha)) == had


# -- A read that failed, or only got part of the way --------------------------------------------------------------


def test_without_the_list_of_permissions_nothing_opens_or_closes(db, alpha, monkeypatch, synced, world):  # noqa: F811
    had = set(routes(db, alpha))
    give(monkeypatch, MO)
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg2": []})
    seed_tenant(db, alpha, **apps(world, status={"appRoleAssignedTo": REFUSED}))
    assert set(routes(db, alpha)) == had and not news(db, synced[-1])
    assert said(db, alpha) == (
        "unavailable",
        "Couldn't read what apps are allowed to do, so no route counts as new or closed",
    )
    seed_tenant(db, alpha, **world)  # read again: now both are said
    assert len(news(db, synced[-1])) == 1 and len(set(routes(db, alpha)) & had) == 3


def test_an_app_whose_owners_cannot_be_read_closes_nothing(db, alpha, monkeypatch, synced, world):  # noqa: F811
    """Every night, if need be: a new route is still news, once."""
    had = set(routes(db, alpha))
    give(monkeypatch, MO)
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg2": []})
    never = apps(world, status={"owners": REFUSED})
    seed_tenant(db, alpha, **never)
    (new,) = news(db, synced[-1])
    assert set(routes(db, alpha)) == had | {new["subject"].removeprefix("Route ")}
    status, summary = said(db, alpha)
    assert status == "fail" and re.search(r"Couldn't read who owns \d apps?, so no route counts as closed", summary)
    assert not [s for s in SECRET if s in summary.replace("who owns", "")]
    seed_tenant(db, alpha, **never)
    assert not news(db, synced[-1]) and len(routes(db, alpha)) == 5
    seed_tenant(db, alpha, **world)  # read again: the one that was closed is said to be
    assert not news(db, synced[-1]) and len(set(routes(db, alpha)) & had) == 3


def test_nothing_found_in_part_is_not_a_pass(db, two_tenants, monkeypatch, world):  # noqa: F811
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg1": [], "rg2": []})
    seed_tenant(db, two_tenants[0], **apps(world, status={"owners": REFUSED}))
    status, summary = said(db, two_tenants[0])
    assert status == "unavailable" and summary.startswith("No routes to admin rights in what could be read. Couldn't")


@pytest.mark.parametrize("collector", ["admin_roles", "admin_apps", "groups"])
def test_a_failed_collection_opens_and_closes_nothing(db, alpha, synced, collector):
    had = set(routes(db, alpha))
    refuse(db, alpha, collector)
    assert len(synced) > 1 and set(routes(db, alpha)) == had and not news(db, synced[-1])


def test_a_unit_that_was_not_read_closes_nothing(db, alpha, monkeypatch, synced, world):  # noqa: F811
    """How far a role for one unit reaches depends on who is in it, so a route could seem to be another, lesser one."""
    unit_role = {"id": "role-paa", "displayName": UNIT_ROLE, "isBuiltIn": True, "templateId": "role-paa"}
    monkeypatch.setattr(gd, "ROLE_DEFINITIONS", [*gd.ROLE_DEFINITIONS, unit_role])
    team = {"@odata.type": "#microsoft.graph.group", "id": "rg2", "displayName": "Mail team"}
    given = {**role("r7", "role-paa", OLLIE, "/administrativeUnits/au-sales"), "principalId": "rg2", "principal": team}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, given])
    seed_tenant(db, alpha, **world)
    had = set(routes(db, alpha))
    assert [f["severity"] for f in news(db, synced[-1])] == ["high"]  # the guest now reaches everything
    db.execute("DELETE FROM runs WHERE collector = 'admin_units'")
    findings.sync(db, store.get_tenant(db, alpha))
    assert set(routes(db, alpha)) == had and not news(db, synced[-1])
    # Nor is the lesser one on the pages, which show what's stored.
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    (result,) = [r for r in findings.standing(snap) if r.key == KEY]
    assert {f.subject.removeprefix("Route ") for f in result.findings} == had


def test_a_holder_with_no_details_closes_nothing(db, alpha, monkeypatch, synced, world):  # noqa: F811
    """Microsoft left out what holds the role this time: it was a group, whose owner still has a route."""
    had = set(routes(db, alpha))
    bare = [{k: v for k, v in a.items() if a["id"] != "r1" or k != "principal"} for a in gd.ROLE_ASSIGNMENTS]
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", bare)
    seed_tenant(db, alpha, **world)
    assert set(routes(db, alpha)) == had and not news(db, synced[-1])


def test_a_new_route_beside_a_holder_with_no_details_is_news(db, alpha, monkeypatch, synced, world):  # noqa: F811
    given = {**role("r8", gd.EXCH, MO), "principalId": "partner"}
    del given["principal"]
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, given])
    seed_tenant(db, alpha, **world)
    assert not news(db, synced[-1]) and "who holds 1 admin role" in said(db, alpha)[1]
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **world)
    assert len(news(db, synced[-1])) == 1


def test_a_route_that_reaches_further_is_news_on_a_night_with_gaps_too(
    db,
    alpha,
    monkeypatch,
    synced,
    world,  # noqa: F811
):
    """Only the other way round can a gap make one route look like another."""
    team = {"@odata.type": "#microsoft.graph.group", "id": "rg2", "displayName": "Mail team"}
    given = {**role("r7", "role-pra", OLLIE), "principalId": "rg2", "principal": team}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, given])
    seed_tenant(db, alpha, **apps(world, status={"owners": REFUSED}))
    assert [f["severity"] for f in news(db, synced[-1])] == ["high"]


@pytest.fixture
def admins(monkeypatch, world):  # noqa: F811
    """Mo is a Global Administrator through a group, and owns the strong app: no route, since Mo has everything."""
    locked = {"unified": False, "mail": False, "security": True, "isAssignableToRole": True}
    for gid, name in (("rg3", "Break glass"), ("rg4", "Partners")):
        world["groups"].append(grp._group(gid, name, **locked))
    given = [role("r10", gd.GA, group("rg3", "Break glass")), role("r11", gd.EXCH, group("rg4", "Partners"))]
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, *given])
    mo = {"@odata.type": "#microsoft.graph.user", **MO}
    monkeypatch.setattr(grp, "MEMBERS", {**grp.MEMBERS, "rg3": [mo], "rg4": []})
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg3": [], "rg4": []})
    owners = {**world["admin_apps_kw"]["owners"]}
    owners["sp-evil"] = [*owners["sp-evil"], owns(MO)]
    return apps(world, owners=owners)


def unread(monkeypatch, *gids):
    monkeypatch.setattr(grp, "MEMBERS", {**grp.MEMBERS, **dict.fromkeys(gids, 403)})


def test_an_admin_through_a_group_that_was_not_read_may_be_one_already(db, two_tenants, monkeypatch, synced, admins):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **admins)
    had = routes(db, alpha)
    assert len(had) == 4 and not any("already an admin" in f["detail"] for f in had.values())
    as_read = grp.MEMBERS
    unread(monkeypatch, "rg3", "rg4")
    seed_tenant(db, alpha, **admins)
    (new,) = news(db, synced[-1])
    assert new["detail"].endswith(". This may be somebody who's already an admin through a group that couldn't be read")
    assert not [s for s in SECRET if s in new["detail"].replace("through a group that couldn't", "")]

    # Mo's group is read again, and the other never is: that nothing closes doesn't hold for this one.
    monkeypatch.setattr(grp, "MEMBERS", as_read)
    unread(monkeypatch, "rg4")
    seed_tenant(db, alpha, **admins)
    assert set(routes(db, alpha)) == set(had) and not news(db, synced[-1])
    assert "the members of 1 group" in said(db, alpha)[1]


def test_only_a_route_the_unread_group_could_explain_says_so(db, two_tenants, monkeypatch, admins):
    """The unread group holds Exchange Administrator, which is what the guest's group leads to and nobody else's."""
    unread(monkeypatch, "rg4")
    seed_tenant(db, two_tenants[0], **admins)
    maybe = [f for f in routes(db, two_tenants[0]).values() if "already an admin" in f["detail"]]
    assert [f["severity"] for f in maybe] == ["medium"]


def test_a_check_that_cannot_say_whether_it_settled_stops_nothing(db, alpha, monkeypatch):
    def broken(self):
        raise ValueError("a damaged row")

    monkeypatch.setattr("officesentry.route_finder.Finder.missing", broken)
    had = set(routes(db, alpha))
    findings.sync(db, store.get_tenant(db, alpha))
    assert set(routes(db, alpha)) == had


def test_the_owner_of_an_app_that_owns_a_strong_one_is_news(db, alpha, monkeypatch, synced, world):  # noqa: F811
    owners = {**world["admin_apps_kw"]["owners"], "sp-bot": [owns(MO)]}
    seed_tenant(db, alpha, **apps(world, owners=owners))
    assert [f["severity"] for f in news(db, synced[-1])] == ["high"]


def test_a_role_group_whose_owners_are_missing_closes_nothing(db, alpha, synced):
    had = set(routes(db, alpha))
    db.execute("DELETE FROM objects WHERE kind = 'group' AND object_id = 'rg1'")
    findings.sync(db, store.get_tenant(db, alpha))
    assert set(routes(db, alpha)) == had and not news(db, synced[-1])


def test_a_lapsed_licence_does_not_close_what_could_be_switched_on(db, alpha, monkeypatch, synced, world):  # noqa: F811
    later = {"rg1": [eligible("s1", "rg1", MO["id"], "Mo Ali", "mo@x.com", access="owner")]}
    monkeypatch.setattr(gd, "GROUP_ELIGIBILITY", later)
    seed_tenant(db, alpha, **world)
    had = set(routes(db, alpha))
    monkeypatch.setattr(gd, "ROLE_ELIGIBILITY", [])
    seed_tenant(db, alpha, **{**world, "skus": SKUS})
    assert set(routes(db, alpha)) == had


# -- Who learns what ---------------------------------------------------------------------------------------------


@responses.activate
@pytest.mark.parametrize("fmt", ["teams", "slack", "generic"])
def test_alerts_and_tickets_give_nothing_away(
    db,
    vault,
    alerting,  # noqa: F811
    alpha,
    monkeypatch,
    synced,
    world,  # noqa: F811
    fmt,
):
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **world)
    (new,) = news(db, synced[-1])
    configure(db, vault, fmt=fmt)
    connect(db, vault)
    companies(db, (174, "Alpha Ltd"))
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    responses.post(HOOK, status=202)
    names_company()
    accepts_tickets()
    names_company()
    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [new["id"]]}) is True
    sent = [json.dumps(json.loads(c.request.body)) for c in responses.calls if c.request.method == "POST"]
    assert len(sent) == 2
    for text in sent:
        assert new["subject"] in text and "Routes to admin" in text
        assert not [s for s in SECRET if s in text]


def test_only_the_report_says_whose_route_it_is(client, db, alpha, monkeypatch, synced, world):  # noqa: F811
    give(monkeypatch, MO)
    seed_tenant(db, alpha, **world)
    (new,) = news(db, synced[-1])
    reference = new["subject"].removeprefix("Route ")
    assert f"Reference {reference}." in found(build(db, alpha))["mo@x.com"]["How"]

    uid = role_user(db, "narrow", "team_leader", tenants=[alpha])
    area = "reports.identity"
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override(area, alpha, False)])
    login(client, "narrow")
    assert client.get(f"/tenants/{alpha}/data/routes-to-admin").status_code in (403, 404)
    page = client.get(f"/tenants/{alpha}/findings/{new['id']}")
    assert page.status_code == 200
    sheet = re.search(r'<aside class="sheet.*?</aside>', page.text, re.S)[0]
    assert reference in sheet and not [s for s in ("Mo Ali", "mo@x.com", "Tenant admins", "rg1") if s in sheet]
    listed = client.get(f"/tenants/{alpha}/findings").text
    assert new["subject"] in listed and "Tenant admins" not in listed
    client.post("/logout")
    _, header = issue_token(db, uid)
    body = client.get(f"/api/v1/clients/{alpha}/findings", headers=header).get_json()
    (row,) = [f for f in body["findings" if "findings" in body else "data"] if new["subject"] in json.dumps(f)]
    assert not [s for s in SECRET if s in json.dumps(row)]


def test_the_stored_finding_names_nobody(db, alpha):
    for reference, f in routes(db, alpha).items():
        assert re.fullmatch("[A-Z2-7]{8}", reference) and f["object_id"] == f"now|{reference}"
        assert (
            f["detail"]
            == "An account could give itself admin rights. Routes to admin has the details under this reference"
        )
    assert behind.REPORT[KEY] == "routes-to-admin"


def test_references_differ_between_clients_and_installs(db, two_tenants, world):  # noqa: F811
    for tenant_id in two_tenants:
        seed_tenant(db, tenant_id, **world)
    here, there = (set(routes(db, t)) for t in two_tenants)
    assert len(here) == len(there) == 4 and not here & there
    db.execute("UPDATE settings SET value = 'another install' WHERE key = 'routes.key'")
    report = str([s.rows for s in build(db, two_tenants[0]).sections])
    assert not [r for r in here if r in report]
