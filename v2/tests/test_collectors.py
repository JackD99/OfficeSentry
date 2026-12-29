import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import responses

import officesentry
from officesentry import store
from officesentry.collectors import REGISTRY, core
from officesentry.graph import GRAPH_ROOT, GraphClient
from officesentry.worker import execute_run, schedule_tick
from tests import licencedata as ld
from tests.licencedata import state

V1 = f"{GRAPH_ROOT}/v1.0"

SKUS = [
    {
        "skuId": "sku-bp",
        "skuPartNumber": "SPB",
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": 10},
        "consumedUnits": 7,
        "servicePlans": [
            {"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"},
            {"servicePlanName": "INTUNE_A", "provisioningStatus": "Success"},
            {"servicePlanName": "EXCHANGE_S_STANDARD", "provisioningStatus": "Success"},
            {"servicePlanName": "SHAREPOINTSTANDARD", "provisioningStatus": "Success"},
        ],
    },
    {
        "skuId": "sku-old",
        "skuPartNumber": "OLD",
        "appliesTo": "User",
        "capabilityStatus": "Suspended",
        "prepaidUnits": {"enabled": 0},
        "consumedUnits": 0,
        "servicePlans": [{"servicePlanName": "AAD_PREMIUM_P2", "provisioningStatus": "Success"}],
    },
]

# Recent enough that Ann never counts as inactive, however long after this was written the tests run.
SIGNED_IN = f"{datetime.now(UTC) - timedelta(days=40):%Y-%m-%d}T10:00:00Z"

# Ann has Business Premium directly and from the All Staff group; Bob only from the group, with no usage location.
# Ann's manager is Bob, whose sign-in is blocked.
USERS = [
    {
        "id": "u1",
        "displayName": "Ann",
        "userPrincipalName": "ann@x.com",
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [{"skuId": "sku-bp"}],
        "licenseAssignmentStates": [state("sku-bp"), state("sku-bp", "s1")],
        "usageLocation": "GB",
        "signInActivity": {"lastSignInDateTime": SIGNED_IN},
        "department": "Sales",
        "jobTitle": "Sales lead",
        "manager": {
            "@odata.type": "#microsoft.graph.user",
            "id": "u2",
            "displayName": "Bob",
            "userPrincipalName": "bob@x.com",
            "accountEnabled": False,
        },
    },
    {
        "id": "u2",
        "displayName": "Bob",
        "userPrincipalName": "bob@x.com",
        "userType": "Member",
        "accountEnabled": False,
        "assignedLicenses": [{"skuId": "sku-bp"}],
        "licenseAssignmentStates": [state("sku-bp", "s1")],
        "usageLocation": None,
        "signInActivity": {},
    },
    {
        "id": "u3",
        "displayName": "Guest",
        "userPrincipalName": "g#EXT#@x.com",
        "userType": "Guest",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "usageLocation": None,
    },
]


def _signs_in(uid: str, name: str, address: str) -> dict:
    return {
        "id": uid,
        "displayName": name,
        "userPrincipalName": address,
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "usageLocation": "GB",
        "signInActivity": {"lastSignInDateTime": SIGNED_IN},
    }


# With the two people in graphdata's REGISTRATION_DETAILS who have no MFA. For USERS alone, theirs are rows that belong
# to nobody in the directory (mfa_people.py).
EVERYONE = [*USERS, _signs_in("u4", "Breakglass", "bg@x.com"), _signs_in("u6", "Carl", "carl@x.com")]


@pytest.fixture
def factory():
    return lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)


def _metrics(db, run_id):
    return {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM metrics WHERE run_id = ?", (run_id,))}


def _run(db, tenant_id, collector, factory):
    store.enqueue_run(db, tenant_id, collector)
    run = store.claim_next_run(db)
    return run["id"], execute_run(db, run, factory)


def test_snapshot_reads_name_a_registered_collector_and_a_kind_collectors_write():
    """Every ``.objects("<collector>", "<kind>")`` read in the package names a collector key and a kind some
    collector writes, so a typo can't make a check or report quietly read nothing."""
    package = Path(officesentry.__file__).parent
    written = {
        node.value
        for path in (package / "collectors").glob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    wrong = []
    for path in package.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
                continue
            words = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args]
            if node.func.attr == "objects" and len(words) == 2 and None not in words:
                collector, kind = words
            elif node.func.attr == "has" and len(words) == 1 and words[0] is not None:
                collector, kind = words[0], None
            else:
                continue
            if collector not in REGISTRY or (kind is not None and kind not in written):
                wrong.append(f"{path.relative_to(package)}:{node.lineno} {collector} {kind}")
    assert not wrong


@responses.activate
def test_tenant_profile_detects_capabilities(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(f"{V1}/organization", json={"value": [{"id": "org1", "displayName": "Alpha"}]})
    responses.get(f"{V1}/subscribedSkus", json={"value": SKUS})
    responses.get(f"{V1}/directory/subscriptions", json={"value": ld.SUBSCRIPTIONS})
    run_id, status = _run(db, alpha, "tenant_profile", factory)
    assert status == "succeeded"
    caps = store.tenant_capabilities(store.get_tenant(db, alpha))
    assert caps["entra_p1"] and caps["intune"] and caps["exchange"]
    assert not caps["entra_p2"]  # only on a suspended SKU
    assert _metrics(db, run_id) == {
        "licences.purchased": 10,
        "licences.assigned": 7,
        "licences.unassigned": 3,
        "licences.unassigned_paid": 3,
        "licences.trials": 0,
    }
    subs = {s["_id"]: s for s in store.run_objects(db, run_id, "company_subscription")}
    assert subs["sub-old"]["status"] == "Suspended" and subs["sub-old"]["isTrial"] is True
    assert subs["sub-bp"]["skuPartNumber"] == "SPB" and subs["sub-bp"]["nextLifecycleDateTime"]
    assert "ownerType" not in subs["sub-bp"]  # only what the report uses
    assert store.run_objects(db, run_id, "subscription_status")[0]["available"] is True


@responses.activate
def test_unassigned_paid_licences_leave_out_free_allocations_and_trials(db, two_tenants, factory):
    """What changed tracks unassigned licences as Licence waste counts them: Power Automate Free's 10,000 and a
    Copilot trial's 25 seats aren't licences anyone bought."""
    alpha, _ = two_tenants
    free = {"skuId": "sku-flow", "skuPartNumber": "FLOW_FREE", "appliesTo": "User", "capabilityStatus": "Enabled"}
    trial = {"skuId": "sku-cop", "skuPartNumber": "Microsoft_365_Copilot", "appliesTo": "User", "servicePlans": []}
    skus = SKUS + [
        free | {"prepaidUnits": {"enabled": 10000}, "consumedUnits": 4, "servicePlans": []},
        trial | {"capabilityStatus": "Enabled", "prepaidUnits": {"enabled": 25}, "consumedUnits": 2},
    ]
    subs = ld.SUBSCRIPTIONS + [ld.subscription("sub-cop", "sku-cop", "Microsoft_365_Copilot", trial=True, total=25)]
    responses.get(f"{V1}/organization", json={"value": [{"id": "org1", "displayName": "Alpha"}]})
    responses.get(f"{V1}/subscribedSkus", json={"value": skus})
    responses.get(f"{V1}/directory/subscriptions", json={"value": subs})
    run_id, _ = _run(db, alpha, "tenant_profile", factory)
    metrics = _metrics(db, run_id)
    assert metrics["licences.unassigned"] == 3 + 9996 + 23  # every allocation, as before
    assert metrics["licences.unassigned_paid"] == 3  # Business Premium's only


@pytest.mark.parametrize(
    "plans, exchange, sharepoint",
    [
        (["EXCHANGE_S_STANDARD_GOV", "SHAREPOINTSTANDARD_GOV"], True, True),  # Office 365 G1/G3 (GCC)
        (["EXCHANGE_S_ENTERPRISE", "SHAREPOINTENTERPRISE_EDU"], True, True),  # A3 education
        (["EXCHANGE_S_DESKLESS", "SHAREPOINTDESKLESS"], True, True),  # F3 frontline
        (["EXCHANGE_S_FOUNDATION", "SHAREPOINTWAC", "SHAREPOINTSTORAGE"], False, False),  # Power BI, add-ons
    ],
)
def test_licence_capabilities_recognise_government_education_and_frontline_plans(plans, exchange, sharepoint):
    from officesentry.capabilities import from_skus

    sku = {
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": 5},
        "servicePlans": [{"servicePlanName": p, "provisioningStatus": "Success"} for p in plans],
    }
    caps = from_skus([sku])
    assert (caps["exchange"], caps["sharepoint"]) == (exchange, sharepoint)


def test_a_subscription_in_its_grace_period_keeps_its_features():
    """A lapsing Business Premium (licences moved to warning) still gives Intune and sign-in activity, so the
    reports that need them keep working until it's actually suspended."""
    from officesentry.capabilities import from_skus

    plans = [{"servicePlanName": p, "provisioningStatus": "Success"} for p in ("AAD_PREMIUM", "INTUNE_A")]
    lapsing = {"capabilityStatus": "Warning", "prepaidUnits": {"enabled": 0, "warning": 10}, "servicePlans": plans}
    caps = from_skus([lapsing])
    assert caps["entra_p1"] and caps["intune"]
    suspended = lapsing | {"capabilityStatus": "Suspended", "prepaidUnits": {"enabled": 0, "suspended": 10}}
    assert not from_skus([suspended])["intune"]


@responses.activate
def test_unreadable_subscriptions_leave_the_rest_of_the_profile(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(f"{V1}/organization", json={"value": [{"id": "org1", "displayName": "Alpha"}]})
    responses.get(f"{V1}/subscribedSkus", json={"value": SKUS})
    responses.get(
        f"{V1}/directory/subscriptions",
        status=403,
        json={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}},
    )
    run_id, status = _run(db, alpha, "tenant_profile", factory)
    assert status == "partial"
    assert len(store.run_objects(db, run_id, "subscribed_sku")) == 2
    assert store.run_objects(db, run_id, "subscription_status")[0]["available"] is False
    assert not any(c.request.method != "GET" for c in responses.calls)


@responses.activate
def test_users_with_sign_in_activity(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(f"{V1}/users", json={"value": USERS})
    run_id, status = _run(db, alpha, "users", factory)
    assert status == "succeeded"
    assert "signInActivity" in responses.calls[0].request.url
    users = {u["_id"]: u for u in store.run_objects(db, run_id, "user")}
    assert users["u1"]["lastSignInDateTime"] == SIGNED_IN
    assert (
        "licenseAssignmentStates" in responses.calls[0].request.url
        and "usageLocation" in responses.calls[0].request.url
    )
    assert [(s["skuId"], s["group"], s["state"], s["error"]) for s in users["u1"]["licenceStates"]] == [
        ("sku-bp", None, "Active", None),
        ("sku-bp", "s1", "Active", None),
    ]
    assert users["u1"]["usageLocation"] == "GB" and users["u2"]["usageLocation"] is None
    assert users["u2"]["signInActivityAvailable"] is True and users["u2"]["lastSignInDateTime"] is None
    m = _metrics(db, run_id)
    assert (m["users.total"], m["users.members"], m["users.guests"]) == (3, 2, 1)
    assert m["users.licensed_disabled"] == 1


@responses.activate
def test_users_licence_assignment_errors(db, two_tenants, factory):
    alpha, _ = two_tenants
    old_style = {k: v for k, v in USERS[0].items() if k not in ("licenseAssignmentStates", "usageLocation")}
    responses.get(f"{V1}/users", json={"value": [*ld.USERS, dict(old_style, id="u0")]})
    run_id, status = _run(db, alpha, "users", factory)
    assert status == "succeeded"
    users = {u["_id"]: u for u in store.run_objects(db, run_id, "user")}
    assert users["u8"]["licenceStates"][0] == {
        "skuId": "sku-bp",
        "group": "l1",
        "state": "Error",
        "error": "CountViolation",
        "updated": "2026-09-01T10:00:00Z",
    }
    assert users["u8"]["skuIds"] == ["sku-exo"]  # a failed group licence isn't assigned
    assert users["u0"]["licenceStates"] is None  # not returned: unknown, not "no licences"
    assert _metrics(db, run_id)["licences.assignment_errors"] == 2


@responses.activate
def test_users_fall_back_without_p1(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(
        f"{V1}/users",
        status=403,
        json={"error": {"code": "Authentication_RequestFromNonPremiumTenantOrB2CTenant", "message": "premium license"}},
    )
    plain = [{k: v for k, v in u.items() if k != "signInActivity"} for u in USERS]
    responses.get(f"{V1}/users", json={"value": plain})
    run_id, status = _run(db, alpha, "users", factory)
    assert status == "partial"
    run = db.execute("SELECT error FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert "Entra ID P1" in run["error"]
    users = store.run_objects(db, run_id, "user")
    assert all(u["signInActivityAvailable"] is False for u in users)


@responses.activate
def test_users_fall_back_without_the_audit_log_permission(db, two_tenants, factory):
    """Sign-in activity needs AuditLog.Read.All; a tenant consented before it was asked for (or outside Office
    Sentry) still gets its users, with the run partial and the permission named."""
    alpha, _ = two_tenants
    responses.get(
        f"{V1}/users",
        status=403,
        json={
            "error": {
                "code": "Authorization_RequestDenied",
                "message": "Insufficient privileges to complete the operation.",
            }
        },
    )
    plain = [{k: v for k, v in u.items() if k != "signInActivity"} for u in USERS]
    responses.get(f"{V1}/users", json={"value": plain})
    run_id, status = _run(db, alpha, "users", factory)
    assert status == "partial"
    run = db.execute("SELECT error FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert "AuditLog.Read.All" in run["error"] and "Insufficient privileges" in run["error"]
    users = store.run_objects(db, run_id, "user")
    assert len(users) == len(USERS) and all(u["signInActivityAvailable"] is False for u in users)


@responses.activate
def test_users_skip_activity_when_tenant_known_without_p1(db, two_tenants, factory):
    alpha, _ = two_tenants
    store.set_capabilities(db, alpha, {"entra_p1": False})
    responses.get(f"{V1}/users", json={"value": []})
    _, status = _run(db, alpha, "users", factory)
    assert status == "succeeded"
    assert len(responses.calls) == 1 and "signInActivity" not in responses.calls[0].request.url


@responses.activate
def test_unknown_p1_is_tried_like_a_tenant_with_p1(db, two_tenants, factory):
    """A licence flag the profile couldn't decide is unknown, and every collector treats unknown the same:
    it asks for the P1 data and lets Microsoft's licence error decide, rather than quietly skipping it."""
    alpha, _ = two_tenants
    store.set_capabilities(db, alpha, {"entra_p1": None})
    responses.get(f"{V1}/users", json={"value": []})
    _run(db, alpha, "users", factory)
    assert "signInActivity" in responses.calls[0].request.url
    responses.get(f"{V1}/reports/authenticationMethods/userRegistrationDetails", json={"value": []})
    _run(db, alpha, "mfa_registration", factory)
    assert any("userRegistrationDetails" in c.request.url for c in responses.calls)
    calls = len(responses.calls)
    store.set_capabilities(db, alpha, {"entra_p1": True})
    _, status = _run(db, alpha, "per_user_mfa", factory)
    assert status == "succeeded" and len(responses.calls) == calls  # per-user MFA is only for tenants without P1


@responses.activate
@pytest.mark.parametrize(
    ("collector", "reason"),
    [
        ("per_user_mfa", "licences haven't been read yet"),
        ("inbox_rules", "Neither mailboxes nor users have been collected"),
        ("auto_replies", "Neither mailboxes nor users have been collected"),
    ],
)
def test_a_run_with_nothing_collected_before_it_to_read_fails_and_says_why(db, two_tenants, factory, collector, reason):
    """Sign-in has never worked, so the sources these read never came in: the run asks Microsoft nothing,
    and shows as failed on Data collection rather than as a green run with nothing in it."""
    alpha, _ = two_tenants
    run_id, status = _run(db, alpha, collector, factory)
    run = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert status == "failed" and reason in run["error"] and not responses.calls

    store.set_capabilities(db, alpha, {"entra_p1": True, "exchange": False})  # read now: none of them apply
    _, status = _run(db, alpha, collector, factory)
    assert status == "succeeded" and not responses.calls


@responses.activate
def test_permission_error_fails_run_with_reason(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(
        f"{V1}/organization",
        status=403,
        json={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}},
    )
    run_id, status = _run(db, alpha, "tenant_profile", factory)
    assert status == "failed"
    assert "Insufficient privileges" in db.execute("SELECT error FROM runs WHERE id = ?", (run_id,)).fetchone()[0]


def test_collector_crash_does_not_escape(db, two_tenants):
    alpha, _ = two_tenants

    def broken(tenant, connection):
        raise RuntimeError("boom")

    _, status = _run(db, alpha, "users", broken)
    assert status == "failed"


def test_tenant_without_client_id_fails_cleanly(db, two_tenants, vault):
    from officesentry.worker import default_graph_factory

    alpha, _ = two_tenants
    db.execute("UPDATE app_connections SET client_id = NULL")
    run_id, status = _run(db, alpha, "users", default_graph_factory(vault))
    assert status == "failed"
    assert "client ID" in db.execute("SELECT error FROM runs WHERE id = ?", (run_id,)).fetchone()[0]


def test_enqueue_is_deduplicated_and_claim_is_fifo(db, two_tenants):
    alpha, bravo = two_tenants
    first = store.enqueue_run(db, alpha, "users")
    assert store.enqueue_run(db, alpha, "users") == first
    second = store.enqueue_run(db, bravo, "users")
    assert store.claim_next_run(db)["id"] == first
    assert store.claim_next_run(db)["id"] == second
    assert store.claim_next_run(db) is None


def test_orphaned_runs_are_failed_once_their_lease_runs_out(db, two_tenants):
    alpha, bravo = two_tenants
    store.enqueue_run(db, alpha, "users")
    run = store.claim_next_run(db)
    assert store.expire_run_leases(db) == 0  # still claimed: another worker leaves it alone
    later = datetime.now(UTC) + store.LEASE + timedelta(seconds=1)
    assert store.expire_run_leases(db, later, held=[run["id"]]) == 0  # this process is still running it
    assert store.expire_run_leases(db, later) == 1
    assert db.execute("SELECT status FROM runs").fetchone()[0] == "failed"
    # A run left running from before leases existed has none, so it counts as orphaned at once.
    store.enqueue_run(db, bravo, "users")
    db.execute("UPDATE runs SET status = 'running', lease_until = NULL WHERE tenant_id = ?", (bravo,))
    assert store.expire_run_leases(db) == 1


def test_schedule_queues_each_slot_once(db, cfg, two_tenants):
    now = datetime(2026, 10, 2, 3, 0, tzinfo=UTC)
    assert schedule_tick(db, cfg, now) == 2 * (len(core()) + 1)  # and admin_logs, not the audit log
    assert schedule_tick(db, cfg, now) == 0
    # Even after the runs finish, the same slot is not queued again.
    db.execute("UPDATE runs SET status = 'succeeded'")
    assert schedule_tick(db, cfg, now) == 0
    order = [
        r["collector"]
        for r in db.execute("SELECT collector FROM runs WHERE tenant_id = ? ORDER BY id", (two_tenants[0],))
    ]
    # Capabilities first, then the connection check, then users.
    assert order[:3] == ["tenant_profile", "connection", "users"]


def test_tenants_without_consent_are_not_scheduled(db, cfg, two_tenants):
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (two_tenants[1],))
    schedule_tick(db, cfg, datetime(2026, 10, 2, 3, 0, tzinfo=UTC))
    assert {r["tenant_id"] for r in db.execute("SELECT tenant_id FROM runs")} == {two_tenants[0]}


def test_disabled_tenants_are_not_scheduled(db, cfg, two_tenants):
    db.execute("UPDATE tenants SET enabled = 0")
    assert schedule_tick(db, cfg, datetime(2026, 10, 2, 3, 0, tzinfo=UTC)) == 0


def test_objects_are_stored_compressed(db, two_tenants):
    alpha, _ = two_tenants
    rid = store.enqueue_run(db, alpha, "users")
    store.add_objects(db, rid, "user", [("u1", {"n": 1})])
    row = db.execute("SELECT object_id, data, items FROM objects").fetchone()
    assert (row["object_id"], row["items"]) == ("u1", 1)
    assert [json.loads(line) for line in store.pack_lines(row["data"])] == [["u1", {"n": 1}]]
    assert store.run_objects(db, rid) == [{"n": 1, "_kind": "user", "_id": "u1"}]


@responses.activate
def test_deleted_items_reads_the_recycle_bin(db, two_tenants, factory):
    from tests import graphdata as gd

    alpha, _ = two_tenants
    responses.get(f"{V1}/directory/deletedItems/microsoft.graph.user", json={"value": gd.DELETED_USERS})
    responses.get(f"{V1}/directory/deletedItems/microsoft.graph.group", json={"value": gd.DELETED_GROUPS})
    run_id, status = _run(db, alpha, "deleted_items", factory)
    assert status == "succeeded"
    assert all(c.request.method == "GET" for c in responses.calls)
    assert "deletedDateTime" in responses.calls[0].request.url and "assignedLicenses" in responses.calls[0].request.url
    users = {u["_id"]: u for u in store.run_objects(db, run_id, "deleted_user")}
    assert users["du1"]["licenceSkuIds"] == ["sku-bp"] and users["du2"]["userType"] == "Guest"
    groups = {g["_id"]: g for g in store.run_objects(db, run_id, "deleted_group")}
    assert groups["dg1"]["isTeam"] and groups["dg2"]["microsoft365"] and not groups["dg2"]["isTeam"]
    status_row = store.run_objects(db, run_id, "deleted_status")[0]
    assert status_row["users"] is True and status_row["groups"] is True
    # Dan (deleted 25 days ago), the guest (26) and the team (28) go within a week.
    assert _metrics(db, run_id) == {"deleted.users": 3, "deleted.groups": 2, "deleted.expiring_7d": 3}


@responses.activate
def test_deleted_items_warn_when_unreadable(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(
        f"{V1}/directory/deletedItems/microsoft.graph.user",
        status=403,
        json={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}},
    )
    responses.get(f"{V1}/directory/deletedItems/microsoft.graph.group", json={"value": []})
    run_id, status = _run(db, alpha, "deleted_items", factory)
    assert status == "partial"
    assert store.run_objects(db, run_id, "deleted_user") == []
    assert store.run_objects(db, run_id, "deleted_status")[0]["users"] is False
    assert _metrics(db, run_id) == {"deleted.groups": 0, "deleted.expiring_7d": 0}
