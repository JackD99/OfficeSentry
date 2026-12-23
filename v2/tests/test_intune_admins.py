"""Intune admins (2.8): Intune's own roles, the groups and people that hold them, and the report that sets them
beside the Entra ID admins. Graph is simulated at the HTTP level (``tests.identitydata``)."""

import json
import re
from datetime import UTC, datetime

import pytest
import responses

from officesentry import store
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.worker import execute_run
from tests import identitydata as idd
from tests.seed import mock_intune_roles, seed_tenant

V1 = idd.GRAPH
ROLE_LISTS = re.compile(re.escape(idd.INTUNE_ROLES_URL) + r"/[^/?]+/roleAssignments")


def _run(db, tenant_id, intune=True):
    store.set_capabilities(db, tenant_id, {"intune": intune})
    store.enqueue_run(db, tenant_id, "intune_roles")
    run = store.claim_next_run(db)
    return run["id"], execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "intune-admins", datetime.now(UTC))


def _rows(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, r, strict=True)) for r in section.rows]


def _mock_groups(rsps, gone=()):
    def group(request):
        gid, *members = request.path_url.split("?")[0].split("/")[3:]
        if gid in gone:
            return 404, {}, json.dumps({"error": {"code": "Request_ResourceNotFound", "message": "No such group"}})
        body = {"value": idd.GROUP_PEOPLE.get(gid, [])} if members else {"displayName": idd.GROUP_NAMES[gid]}
        return 200, {}, json.dumps(body)

    rsps.add_callback(responses.GET, re.compile(re.escape(V1) + r"/groups/.*"), callback=group)


@responses.activate
def test_collector_joins_roles_groups_and_people(db, two_tenants):
    alpha, _ = two_tenants
    mock_intune_roles(responses)
    _mock_groups(responses)
    run_id, status = _run(db, alpha)
    assert status == "succeeded"
    given = {a["_id"]: a for a in store.run_objects(db, run_id, "intune_role_assignment")}
    assert (given["ia1"]["roleId"], given["ia1"]["groups"]) == ("ir-operator", ["ig-helpdesk"])
    assert given["ia2"]["roleId"] == "ir-custom"
    groups = {g["_id"]: g for g in store.run_objects(db, run_id, "intune_role_group")}
    assert [m["id"] for m in groups["ig-helpdesk"]["members"]] == ["u1", "u5"]
    assert groups["ig-devices"]["name"] == "Branch laptops" and groups["ig-devices"]["members"] is None
    # "All devices" is Intune's own stand-in, not a group to ask Entra ID about.
    assert not any(idd.ALL_DEVICES in c.request.url for c in responses.calls)


@responses.activate
def test_no_assignments_asks_nothing_more(db, two_tenants):
    alpha, _ = two_tenants
    mock_intune_roles(responses, assignments=[])
    _, status = _run(db, alpha)
    assert status == "succeeded" and not any("/roleDefinitions/" in c.request.url for c in responses.calls)
    assert _rows(_report(db, alpha), "Intune roles in use") == []


@responses.activate
def test_a_deleted_group_is_named_as_one(db, two_tenants):
    alpha, _ = two_tenants
    mock_intune_roles(responses)
    _mock_groups(responses, gone=("ig-branch",))
    _, status = _run(db, alpha)
    assert status == "succeeded"  # nothing to fix on our side
    report = _report(db, alpha)
    roles = {r["Role"]: r for r in _rows(report, "Intune roles in use")}
    assert "A deleted group" in roles["Branch device admin"]["Groups that hold it"]
    assert not any("couldn't be read" in n for n in report.notes)


@responses.activate
def test_a_role_that_cant_be_read_makes_the_run_partial(db, two_tenants):
    alpha, _ = two_tenants
    broken = {"error": {"code": "BadRequest", "message": "Broken"}}
    responses.get(idd.INTUNE_ROLES_URL, json={"value": idd.INTUNE_ROLES})
    responses.get(idd.INTUNE_ASSIGNMENTS_URL, json={"value": idd.INTUNE_ASSIGNMENTS})
    responses.get(f"{idd.INTUNE_ROLES_URL}/ir-operator/roleAssignments", status=400, json=broken)
    responses.get(f"{idd.INTUNE_ROLES_URL}/ir-readonly/roleAssignments", json={"value": []})
    responses.get(f"{idd.INTUNE_ROLES_URL}/ir-custom/roleAssignments", json={"value": [{"id": "ia2"}]})
    _mock_groups(responses)
    _, status = _run(db, alpha)
    assert status == "partial"
    report = _report(db, alpha)
    assert {r["Role"] for r in _rows(report, "Intune roles in use")} == {"Unknown role", "Branch device admin"}
    assert any("Some roles couldn't be read" in n for n in report.notes)


def test_report_sets_intune_roles_beside_entra_admins(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert report.unavailable is None
    people = _rows(report, "People who can manage devices")
    eve = next(r for r in people if r["Account"] == "eve@x.com")
    assert (eve["Role"], eve["From"], eve["Through"]) == ("Help Desk Operator", "Intune", "Help desk team")
    assert list(eve["Over"]) == ["All devices"] or str(eve["Over"]) == "All devices"
    guest = next(r for r in people if r["From"] == "Intune" and "#EXT#" in r["Account"])
    assert "Guest account" in guest["What to check"] and str(guest["Over"]) == "Branch laptops"
    assert any(r["From"] == "Entra ID" and r["Role"] == "Global Administrator" for r in people)
    assert next(h for h in report.highlights if h.label == "Through Intune's own roles").value == 3


@pytest.mark.parametrize(("status", "says"), [(403, "DeviceManagementRBAC.Read.All"), (400, "couldn't read")])
def test_refused_or_failed(db, two_tenants, status, says):
    alpha, _ = two_tenants
    with responses.RequestsMock() as rsps:
        rsps.get(idd.INTUNE_ROLES_URL, status=status, json={"error": {"code": "Forbidden", "message": "No"}})
        _run(db, alpha)
    assert says in _report(db, alpha).unavailable


def test_without_intune_nothing_is_asked(db, two_tenants):
    alpha, _ = two_tenants
    with responses.RequestsMock() as rsps:
        _run(db, alpha, intune=False)
        assert len(rsps.calls) == 0
    assert "need an Intune licence" in _report(db, alpha).unavailable
