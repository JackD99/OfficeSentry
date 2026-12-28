"""The permission batches (2.2, 2.4, 2.6, 2.8 and 2.10): new read-only permissions released together, what waits for
them, the What's new page and its PDF, and updating the MSP's app registration.

Microsoft is simulated at the HTTP level: Graph for the connection collector (``tests.seed``) and for the app
registration in the MSP's own tenant, and the sign-in service for the update wizard.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
import responses
from responses import matchers

from officesentry import __version__, defender_app, entra, onboarding, permission_batch, store, tenant_health
from officesentry.entra import (
    DEFENDER_APP_ID,
    DEFENDER_PERMISSIONS,
    DEFENDER_RESOURCE,
    GRAPH_APP_ID,
    GRAPH_PERMISSIONS,
    PERMISSIONS,
    PURVIEW_APP_ID,
    RESOURCES,
    SHAREPOINT_APP_ID,
    label,
    merged_resource_access,
    required_resource_access,
    update_app_permissions,
    without_defenders,
)
from officesentry.graph import GraphClient
from officesentry.worker import execute_run
from tests.conftest import login, make_user
from tests.seed import exchange_factory, mock_tenant

BATCH = permission_batch.CURRENT
FIRST, SECOND, THIRD, FOURTH = permission_batch.BATCHES[:4]
GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
CLIENT_ID = "11111111-2222-3333-4444-555555555555"  # conftest's app connection
TOKEN = jwt.encode({"tid": "c0ffee00-1111-2222-3333-444455556666"}, "not-checked", algorithm="HS256")


def _graph(tenant, connection):
    return GraphClient(lambda: "t", sleep=lambda s: None)


def _check(db, tenant_id, **our_app):
    """Run only the connection collector against the seeded responses."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, our_app=our_app)
        store.enqueue_run(db, tenant_id, "connection")
        status = execute_run(db, store.claim_next_run(db), _graph, exchange_factory)
    return status, tenant_health.connection_result(db, tenant_id)


def _queued(db, tenant_id) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND collector = 'connection' AND status = 'queued'", (tenant_id,)
        ).fetchone()
    )


def _admin(client, db):
    make_user(db, "admin")
    login(client, "admin")


# -- The batch itself ---------------------------------------------------------------------------------


def test_the_batches_hold_the_permissions_other_work_asked_for():
    assert [b.release for b in permission_batch.BATCHES] == ["2.2", "2.4", "2.6", "2.8", "2.10"]
    assert BATCH.release == "2.10"
    assert set(FIRST.permissions) == {
        "Channel.ReadBasic.All",
        "ChannelMember.Read.All",
        "TeamsAppInstallation.ReadForTeam.All",
        "ReportSettings.Read.All",
        "PrivilegedEligibilitySchedule.Read.AzureADGroup",
        "BitlockerKey.ReadBasic.All",
        "DeviceManagementConfiguration.Read.All",
        "DeviceManagementApps.Read.All",
        "SharePoint Sites.Read.All",
    }
    assert set(THIRD.permissions) == {"AgentIdentity.Read.All"}
    assert set(BATCH.permissions) == {
        "Purview Exchange.ManageAsApp",
        "TeamsTelephoneNumber.Read.All",
        "CallRecord-PstnCalls.Read.All",
    }
    # The one that reads every call and meeting record, which Microsoft's page names for the call logs: never.
    assert not any(name == "CallRecords.Read.All" for _, name, _ in PERMISSIONS.values())
    assert set(FOURTH.permissions) == {
        "IdentityRiskEvent.Read.All",
        "AccessReview.Read.All",
        "PrivilegedAssignmentSchedule.Read.AzureADGroup",
        "DeviceManagementRBAC.Read.All",
        "AttackSimulation.Read.All",
        "DeviceManagementServiceConfig.Read.All",
        "CloudPC.Read.All",
    }
    assert set(SECOND.permissions) == {
        "DeviceLocalCredential.ReadBasic.All",
        "SecurityAlert.Read.All",
        "SecurityIncident.Read.All",
        "ServiceHealth.Read.All",
        "ServiceMessage.Read.All",
    }
    for p in permission_batch.BATCH_OF:  # each is asked for, explained to the client and says what it adds
        assert p in PERMISSIONS and onboarding.CLIENT_WORDS[p] and permission_batch.ADDS[p]
    assert set(permission_batch.ADDS) == set(permission_batch.BATCH_OF)
    # Nothing that writes: every name is a read permission.
    assert all(".Read" in name for _, name, _ in PERMISSIONS.values() if name != "Exchange.ManageAsApp")


def test_sharepoints_permission_is_not_mistaken_for_graphs_of_the_same_name():
    graph, spo = PERMISSIONS["Sites.Read.All"], PERMISSIONS["SharePoint Sites.Read.All"]
    assert graph[0].app_id == GRAPH_APP_ID and spo[0].app_id == SHAREPOINT_APP_ID
    assert graph[1] == spo[1] == "Sites.Read.All"
    assert permission_batch.release_of("Sites.Read.All") is None
    assert permission_batch.release_of("SharePoint Sites.Read.All") == "2.2"


def test_purviews_permission_is_not_mistaken_for_exchanges_of_the_same_name(db, two_tenants):
    exo, purview = PERMISSIONS["Exchange.ManageAsApp"], PERMISSIONS["Purview Exchange.ManageAsApp"]
    assert exo[1] == purview[1] == "Exchange.ManageAsApp" and exo[0].app_id != purview[0].app_id == PURVIEW_APP_ID
    assert permission_batch.release_of("Exchange.ManageAsApp") is None
    # Each is found missing on its own.
    alpha, bravo = two_tenants
    _, result = _check(db, alpha, missing=("Purview Exchange.ManageAsApp",))
    assert permission_batch.waiting(result) == ["Purview Exchange.ManageAsApp"]
    assert permission_batch.missing_original(result) == []
    _, result = _check(db, bravo, missing=("Exchange.ManageAsApp",))
    assert permission_batch.waiting(result) == []
    assert permission_batch.missing_original(result) == ["Exchange.ManageAsApp"]


# Every permission a version up to 2.10 asks a client for. Add to it; never take one out.
EVER_ASKED = """
AccessReview.Read.All
ActivityFeed.Read
AgentIdentity.Read.All
Application.Read.All
AttackSimulation.Read.All
AuditLog.Read.All
BitlockerKey.ReadBasic.All
CallRecord-PstnCalls.Read.All
Channel.ReadBasic.All
ChannelMember.Read.All
CloudPC.Read.All
Defender Machine.Read.All
Defender SecurityRecommendation.Read.All
Defender Software.Read.All
Defender Vulnerability.Read.All
DeviceLocalCredential.ReadBasic.All
DeviceManagementApps.Read.All
DeviceManagementConfiguration.Read.All
DeviceManagementManagedDevices.Read.All
DeviceManagementRBAC.Read.All
DeviceManagementServiceConfig.Read.All
Directory.Read.All
Exchange.ManageAsApp
IdentityRiskEvent.Read.All
IdentityRiskyUser.Read.All
MailboxSettings.Read
Organization.Read.All
Policy.Read.All
PrivilegedAssignmentSchedule.Read.AzureADGroup
PrivilegedEligibilitySchedule.Read.AzureADGroup
Purview Exchange.ManageAsApp
ReportSettings.Read.All
Reports.Read.All
RoleManagement.Read.Directory
SecurityAlert.Read.All
SecurityEvents.Read.All
SecurityIncident.Read.All
ServiceHealth.Read.All
ServiceMessage.Read.All
SharePoint Sites.Read.All
SharePointTenantSettings.Read.All
Sites.Read.All
TeamsAppInstallation.ReadForTeam.All
TeamsTelephoneNumber.Read.All
User.Read.All
UserAuthenticationMethod.Read.All
"""


def test_a_permission_dropped_later_is_remembered():
    """Clients that approved it still have it, and ``own_app`` would take it for something an intruder added."""
    defenders = {label(DEFENDER_APP_ID, p) for p in entra.DEFENDER_PERMISSIONS}
    asked = {*PERMISSIONS, *entra.AUDIT_PERMISSIONS, *defenders}
    ever = set(EVER_ASKED.split("\n")) - {""}
    assert ever - asked == entra.NO_LONGER_ASKED
    assert asked <= ever, "add the new one to EVER_ASKED"


def test_nothing_unproven_is_in_a_release():
    """2.10.0 can't go out while a permission in it has never been seen to work in a real tenant. A development
    version can: that's how it's tried."""
    if "dev" not in __version__ and tuple(int(n) for n in __version__.split(".")[:2]) >= (2, 10):
        assert not permission_batch.PROVISIONAL, "still to be tried on a real tenant"
    defenders = {label(DEFENDER_APP_ID, name) for name in DEFENDER_RESOURCE.permissions}
    assert set(permission_batch.PROVISIONAL) <= set(permission_batch.BATCH_OF) | defenders


def test_defenders_permissions_are_named_but_never_asked_for_with_the_rest():
    """They're in an app of their own: in this one, a client without Defender for Endpoint couldn't approve anything."""
    assert label(DEFENDER_APP_ID, "Machine.Read.All") == "Defender Machine.Read.All"
    assert not any(p.startswith("Defender ") for p in PERMISSIONS)
    assert DEFENDER_APP_ID not in {r.app_id for r in RESOURCES}
    assert all(name.endswith(".Read.All") for name in DEFENDER_RESOURCE.permissions)


# -- Waiting for approval is a step to do, not a problem ---------------------------------------------------


def test_a_client_that_hasnt_approved_the_batch_stays_healthy_and_says_what_waits(db, two_tenants):
    alpha, _ = two_tenants
    status, result = _check(db, alpha, missing=BATCH.permissions)
    assert status == "succeeded"  # not partial: nothing failed
    assert permission_batch.waiting(result) == list(BATCH.permissions)
    assert permission_batch.missing_original(result) == []
    run = store.latest_run(db, alpha, "connection")
    assert not run["error"]
    logged = " ".join(r["message"] for r in db.execute("SELECT message FROM run_events WHERE run_id = ?", (run["id"],)))
    assert "Waiting for the client to approve 3 new permissions: TeamsTelephoneNumber.Read.All, " in logged

    health = tenant_health.assess(db, store.get_tenant(db, alpha))
    perms = health.check("permissions")
    assert perms.state == "todo" and perms.action == "whats_new" and not perms.problem
    assert "3 new permissions from Office Sentry 2.10" in perms.summary
    assert health.waiting == list(BATCH.permissions) and health.missing == []
    assert next(s for s in health.steps if s.key == "permissions").done  # still onboarded


def test_a_missing_original_permission_is_still_a_problem(db, two_tenants):
    alpha, _ = two_tenants
    status, result = _check(db, alpha, missing=("Sites.Read.All", "SharePoint Sites.Read.All"))
    assert status == "partial"
    assert permission_batch.missing_original(result) == ["Sites.Read.All"]
    assert (
        "1 permission not granted in this tenant: Sites.Read.All." in store.latest_run(db, alpha, "connection")["error"]
    )
    perms = tenant_health.assess(db, store.get_tenant(db, alpha)).check("permissions")
    assert perms.state == "bad" and "SharePoint" not in perms.summary


def test_reports_and_collectors_say_they_wait_rather_than_fail(db, two_tenants):
    from officesentry.collectors.connection import awaiting
    from officesentry.snapshot import TenantSnapshot

    alpha, bravo = two_tenants
    _check(db, alpha, missing=("Channel.ReadBasic.All",))
    _check(db, bravo)
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    text = permission_batch.notice(snap, "Channel.ReadBasic.All", "ChannelMember.Read.All")
    assert text.startswith("Waiting for Alpha Ltd to approve the new read-only permission this needs")
    assert "(Channel.ReadBasic.All)" in text and "2.2" in text
    assert permission_batch.notice(TenantSnapshot(db, store.get_tenant(db, bravo)), "Channel.ReadBasic.All") is None
    ctx = SimpleNamespace(conn=db, tenant=store.get_tenant(db, alpha))
    assert awaiting(ctx, "ChannelMember.Read.All", "Channel.ReadBasic.All") == ["Channel.ReadBasic.All"]
    # Never checked: try rather than wait for nothing.
    db.execute("DELETE FROM runs WHERE collector = 'connection' AND tenant_id = ?", (alpha,))
    assert awaiting(ctx, "Channel.ReadBasic.All") == []


# -- The tracker and What's new ------------------------------------------------------------------------


def test_tracker_follows_the_batch_from_ask_to_approved(app, client, db, two_tenants):
    alpha, bravo = two_tenants
    _check(db, alpha, missing=BATCH.permissions)
    _check(db, bravo)

    def state(tenant_id):
        t = store.get_tenant(db, tenant_id)
        return onboarding.state(
            t,
            onboarding.row_for(db, tenant_id),
            tenant_health.connection_result(db, tenant_id),
            permission_batch.request_for(db, tenant_id),
        )

    assert state(alpha).key == "new_permissions" and state(bravo).key == "connected"
    onboarding.mark_sent(db, [alpha], "admin")
    assert state(alpha).key == "new_sent" and onboarding.row_for(db, alpha) is None  # the batch, not onboarding
    onboarding.client_approved(db, store.get_tenant(db, alpha))
    assert state(alpha).key == "new_approved"
    assert _queued(db, alpha)  # re-reads its permissions

    _admin(client, db)
    page = client.get("/admin/onboarding").get_data(as_text=True)
    assert "New permissions" in page and "Alpha Ltd" in page and "Approved, re-checking" in page
    # Bravo granted the whole batch, which proves the app asks for it: no "update the app first".
    assert "before you send the new links" not in page
    csv = client.get("/admin/onboarding/export.csv").get_data(as_text=True)
    assert "Alpha Ltd" in csv and "Bravo Inc" not in csv


def test_whats_new_page_and_pdf(client, db, two_tenants):
    alpha, _ = two_tenants
    # One of this batch's, and one each from 2.8, 2.6, 2.4 and 2.2: a client behind on earlier batches is asked
    # for them with this one.
    _check(
        db,
        alpha,
        missing=(
            "Purview Exchange.ManageAsApp",
            "AccessReview.Read.All",
            "AgentIdentity.Read.All",
            "ServiceHealth.Read.All",
            "SharePoint Sites.Read.All",
        ),
    )
    _admin(client, db)
    page = client.get(f"/admin/onboarding/{alpha}").get_data(as_text=True)
    assert "What's new for Alpha Ltd" in page and "New permissions to approve" in page
    assert "Office Sentry 2.10 asks for 5 new read-only permissions" in page
    assert "AccessReview.Read.All" in page and "AgentIdentity.Read.All" in page and "ServiceHealth.Read.All" in page
    assert "Office 365 SharePoint Online" in page and "Microsoft Exchange Online Protection" in page
    assert "can&#39;t change anything" in page  # Microsoft calls it "manage": say what it really does
    assert "First, update your app." in page and "Copy message" not in page  # nothing to send yet

    db.execute("UPDATE app_connections SET permissions_release = '2.10'")
    page = client.get(f"/admin/onboarding/{alpha}").get_data(as_text=True)
    assert "First, update your app." not in page and "Copy message" in page
    assert "New read-only reports for Alpha Ltd: one approval needed" in page
    assert "adminconsent?client_id=" in page

    client.post(f"/admin/onboarding/{alpha}/sent", data={"sent": "1"})
    assert permission_batch.request_for(db, alpha)["sent_by"] == "admin"
    resp = client.post(f"/admin/onboarding/{alpha}/check", follow_redirects=True)
    assert "Checking which permissions the client has approved" in resp.get_data(as_text=True)
    assert _queued(db, alpha)

    pdf = client.get(f"/admin/onboarding/{alpha}/whats-new.pdf")
    assert pdf.status_code == 200
    from officesentry.reports import export

    if not export.pdf_available():
        text = pdf.get_data(as_text=True)
        assert "New read-only permissions to approve" in text and "ServiceHealth.Read.All" in text


def test_a_client_behind_on_two_batches_is_asked_for_both(client, db, two_tenants):
    alpha, _ = two_tenants
    _check(db, alpha, missing=("BitlockerKey.ReadBasic.All", "SecurityAlert.Read.All", "ServiceHealth.Read.All"))
    health = tenant_health.assess(db, store.get_tenant(db, alpha))
    assert "3 new permissions from Office Sentry 2.2 and 2.4" in health.check("permissions").summary
    assert permission_batch.releases(["ServiceHealth.Read.All"]) == "2.4"
    items = permission_batch.items(onboarding.CLIENT_WORDS, only=health.waiting)
    assert [i.permission for i in items] == [
        "BitlockerKey.ReadBasic.All",
        "SecurityAlert.Read.All",
        "ServiceHealth.Read.All",
    ]
    assert all(i.reads and i.adds for i in items)
    _admin(client, db)
    page = client.get(f"/admin/onboarding/{alpha}").get_data(as_text=True)
    assert "Office Sentry 2.10 asks for 3 new read-only permissions" in page
    assert "BitlockerKey.ReadBasic.All" in page and "ServiceHealth.Read.All" in page
    assert "DeviceLocalCredential.ReadBasic.All" not in page  # approved already
    text = permission_batch.waiting_text("Alpha Ltd", ["BitlockerKey.ReadBasic.All", "SecurityAlert.Read.All"])
    assert "added in Office Sentry 2.2 and 2.4" in text


def test_a_cloud_without_defender_isnt_asked_for_it(db, two_tenants):
    """Microsoft 365 operated by 21Vianet has no Defender alerts or incidents in Graph: the app there doesn't
    ask for them, so the connection check doesn't count them as waiting."""

    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET cloud = 'china' WHERE id = ?", (alpha,))
    _, result = _check(db, alpha, missing=("SecurityAlert.Read.All", "SecurityIncident.Read.All"))
    assert permission_batch.waiting(result) == [] and permission_batch.missing_original(result) == []
    assert tenant_health.assess(db, store.get_tenant(db, alpha)).check("permissions").state == "ok"
    offered = [n for n in GRAPH_PERMISSIONS if n not in ("SecurityAlert.Read.All", "SecurityIncident.Read.All")]
    sp = {"appRoles": [{"id": f"id-{n}", "value": n, "allowedMemberTypes": ["Application"]} for n in offered]}
    asked = {a["id"] for a in required_resource_access(sp)[0]["resourceAccess"]}
    assert asked == {f"id-{n}" for n in offered}
    with pytest.raises(ValueError, match="BitlockerKey"):  # anything else missing is still an error
        required_resource_access({"appRoles": [r for r in sp["appRoles"] if "Bitlocker" not in r["value"]]})


def test_the_app_is_ready_once_a_client_has_granted_the_whole_batch(db, two_tenants, connection_id):
    alpha, bravo = two_tenants
    connection = store.get_connection(db, connection_id)
    _check(db, alpha, missing=BATCH.permissions)
    assert not permission_batch.app_ready(db, connection)
    _check(db, bravo)  # granted everything: the app must be asking for it
    assert permission_batch.app_ready(db, connection)


@pytest.mark.parametrize("url", ["/admin/onboarding/{t}", "/admin/onboarding/{t}/whats-new.pdf"])
def test_analysts_cannot_open_whats_new(app, db, two_tenants, url):
    alpha, _ = two_tenants
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    c = app.test_client()
    login(c, "analyst")
    assert c.get(url.format(t=alpha)).status_code == 403


# -- Updating the MSP's app registration ------------------------------------------------------------------


def _resources(purview=True):
    for app_id, roles in (
        (GRAPH_APP_ID, list(GRAPH_PERMISSIONS)),
        ("00000002-0000-0ff1-ce00-000000000000", ["Exchange.ManageAsApp"]),
        (SHAREPOINT_APP_ID, ["Sites.Read.All"]),
        (PURVIEW_APP_ID, ["Exchange.ManageAsApp"] if purview else None),
    ):
        prefix = {GRAPH_APP_ID: "graph", SHAREPOINT_APP_ID: "spo", PURVIEW_APP_ID: "purview"}.get(app_id, "exo")
        responses.get(
            f"{GRAPH}/servicePrincipals",
            json={
                "value": [
                    {
                        "id": f"sp-{prefix}",
                        "appRoles": [
                            {"id": f"{prefix}-{n}", "value": n, "allowedMemberTypes": ["Application"]}
                            for n in sorted(set(roles))
                        ],
                    }
                ]
                if roles
                else []
            },
            match=[matchers.query_param_matcher({"$filter": f"appId eq '{app_id}'", "$select": "id,appRoles"})],
        )


def _app(access):
    return responses.get(
        f"{GRAPH}/applications",
        json={
            "value": [{"id": "obj-1", "appId": CLIENT_ID, "displayName": "Test app", "requiredResourceAccess": access}]
        },
    )


ORIGINAL = [
    {"resourceAppId": GRAPH_APP_ID, "resourceAccess": [{"id": "graph-User.Read.All", "type": "Role"}]},
    {"resourceAppId": "custom-api", "resourceAccess": [{"id": "x", "type": "Scope"}]},  # added by hand: kept
]


def _recorded_graph_roles() -> list[dict]:
    """Microsoft Graph's own application roles, as the test tenant answered (the live recording)."""
    recording = json.loads((Path(__file__).parent / "fixtures" / "live_tenant.json").read_text(encoding="utf-8"))
    for entry in recording["entries"]:
        body = json.loads(entry["body"]) if isinstance(entry["body"], str) else entry["body"]
        if isinstance(body, dict) and body.get("appId") == GRAPH_APP_ID and body.get("appRoles"):
            return body["appRoles"]
    raise AssertionError("the recording has no Microsoft Graph service principal")


def test_every_permission_is_spelled_as_microsoft_graph_offers_it():
    """Issue #238: the app asked for BitLockerKey.ReadBasic.All, which Graph spells BitlockerKey.ReadBasic.All, so
    creating the app stopped. Checked against Graph's real roles, not ones made from Office Sentry's own names."""
    roles = _recorded_graph_roles()
    offered = {r["value"] for r in roles if "Application" in r.get("allowedMemberTypes", [])}
    assert [p for p in GRAPH_PERMISSIONS if p not in offered] == []
    asked = {a["id"] for a in required_resource_access({"appRoles": roles})[0]["resourceAccess"]}
    assert next(r["id"] for r in roles if r["value"] == "BitlockerKey.ReadBasic.All") in asked
    assert len(asked) == len(GRAPH_PERMISSIONS)


def test_a_permission_spelled_in_another_case_is_the_same_permission(db, two_tenants, monkeypatch):
    """Microsoft matches permission names without regard to case: one spelled differently is still asked for,
    and once granted it is neither waiting nor extra."""
    from tests import graphdata

    roles = [
        dict(r, value="BITLOCKERKEY.READBASIC.ALL") if r["value"] == "BitlockerKey.ReadBasic.All" else r
        for r in graphdata.RESOURCE_APP_ROLES["sp-graph"]["appRoles"]
    ]
    monkeypatch.setitem(graphdata.RESOURCE_APP_ROLES, "sp-graph", dict(graphdata.RESOURCE_APP_ROLES["sp-graph"]))
    monkeypatch.setitem(graphdata.RESOURCE_APP_ROLES["sp-graph"], "appRoles", roles)
    alpha, _ = two_tenants
    _, result = _check(db, alpha)
    assert "BitlockerKey.ReadBasic.All" in result["granted"]
    assert not any("bitlocker" in p.lower() for p in result["other"] + result["missing"])
    health = tenant_health.assess(db, store.get_tenant(db, alpha))
    assert health.waiting == [] and tenant_health.extra_permissions(result) == []
    sp = {"appRoles": [dict(r, allowedMemberTypes=["Application"]) for r in roles]}
    assert len(required_resource_access(sp)[0]["resourceAccess"]) == len(GRAPH_PERMISSIONS)


def test_a_check_stored_with_the_old_spelling_reads_as_granted():
    """A connection check stored before the fix kept the client's grant under Microsoft's spelling as extra and
    Office Sentry's as waiting; read now, it's granted and nothing else."""
    stored = {
        "permissions_checked": True,
        "granted": ["User.Read.All"],
        "missing": ["BitLockerKey.ReadBasic.All", "SecurityAlert.Read.All"],
        "other": ["BitlockerKey.ReadBasic.All", "Exchange.ManageAsAppV2", "Mail.Read"],
    }
    assert permission_batch.waiting(stored) == ["SecurityAlert.Read.All"]
    assert permission_batch.missing_original(stored) == []
    assert tenant_health.extra_permissions(stored) == ["Mail.Read"]
    assert permission_batch.normalised(stored)["granted"] == ["BitlockerKey.ReadBasic.All", "User.Read.All"]
    assert permission_batch.normalised({"permissions_checked": False}) == {"permissions_checked": False}


def test_merge_adds_what_is_missing_and_keeps_the_rest():
    wanted = [
        {
            "resourceAppId": GRAPH_APP_ID,
            "resourceAccess": [{"id": "graph-User.Read.All", "type": "Role"}, {"id": "n", "type": "Role"}],
        },
        {"resourceAppId": SHAREPOINT_APP_ID, "resourceAccess": [{"id": "s", "type": "Role"}]},
    ]
    merged, added = merged_resource_access(ORIGINAL, wanted)
    assert added == 2
    by_app = {m["resourceAppId"]: [a["id"] for a in m["resourceAccess"]] for m in merged}
    assert by_app == {GRAPH_APP_ID: ["graph-User.Read.All", "n"], "custom-api": ["x"], SHAREPOINT_APP_ID: ["s"]}
    assert merged_resource_access(merged, wanted)[1] == 0


@responses.activate
def test_update_adds_the_batch_to_the_app_and_only_patches_the_app():
    _resources()
    _app(ORIGINAL)
    patch = responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    updated = update_app_permissions(TOKEN, CLIENT_ID)
    assert updated.added == len(PERMISSIONS) - 1  # User.Read.All was there
    body = json.loads(patch.calls[0].request.body)
    ids = {a["id"] for r in body["requiredResourceAccess"] for a in r["resourceAccess"]}
    assert {"spo-Sites.Read.All", "purview-Exchange.ManageAsApp", "graph-Channel.ReadBasic.All", "x"} <= ids
    assert [c.request.method for c in responses.calls].count("PATCH") == 1


DEFENDERS = {
    "resourceAppId": DEFENDER_APP_ID,
    "resourceAccess": [{"id": f"mde-{n}", "type": "Role"} for n in (*DEFENDER_PERMISSIONS, "File.Read.All")],
}


def _defender_resource(names=(*DEFENDER_PERMISSIONS, "File.Read.All")):
    roles = [{"id": f"mde-{n}", "value": n, "allowedMemberTypes": ["Application"]} for n in names]
    responses.get(
        f"{GRAPH}/servicePrincipals",
        json={"value": [{"id": "sp-mde", "appRoles": roles}] if roles else []},
        match=[matchers.query_param_matcher({"$filter": f"appId eq '{DEFENDER_APP_ID}'"}, strict_match=False)],
    )


@responses.activate
def test_defenders_four_come_off_the_main_app_and_nothing_else_does():
    _defender_resource()
    _resources()
    _app([*ORIGINAL, DEFENDERS])
    patch = responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    assert update_app_permissions(TOKEN, CLIENT_ID, drop_defender=True).removed == 4
    asked = {
        r["resourceAppId"]: [a["id"] for a in r["resourceAccess"]]
        for r in json.loads(patch.calls[0].request.body)["requiredResourceAccess"]
    }
    assert asked[DEFENDER_APP_ID] == ["mde-File.Read.All"] and asked["custom-api"] == ["x"]
    four = {**DEFENDERS, "resourceAccess": DEFENDERS["resourceAccess"][:4]}
    assert without_defenders([*ORIGINAL, four], {a["id"] for a in four["resourceAccess"]}) == (ORIGINAL, 4)


@responses.activate
def test_defenders_permissions_nobody_can_name_are_left_and_still_offered():
    _defender_resource(names=())
    _resources()
    _app([*ORIGINAL, DEFENDERS])
    patch = responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    assert update_app_permissions(TOKEN, CLIENT_ID, drop_defender=True).removed is None
    assert DEFENDERS in json.loads(patch.calls[0].request.body)["requiredResourceAccess"]


@responses.activate
def test_one_sign_in_takes_defender_off_an_app_that_is_up_to_date(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    main = store.get_connection(db, store.get_tenant(db, alpha)["connection_id"])
    db.execute("UPDATE app_connections SET permissions_release = ?", (permission_batch.CURRENT.release,))
    _check(db, alpha)
    real = store.run_objects
    monkeypatch.setattr(
        store,
        "run_objects",
        lambda *a, **k: [dict(r, other=list(defender_app.PERMISSIONS)) for r in real(*a, **k)],
    )
    make_user(db, "admin")
    login(client, "admin")
    said = "This app also asks for Defender for Endpoint"
    page = client.get("/admin/connections").get_data(as_text=True)
    assert said in page and "Take it off" in page and "Update this app for" not in page

    _defender_resource()
    _resources()
    responses.get(
        f"{GRAPH}/applications",
        json={"value": [{"id": "obj-1", "appId": main["client_id"], "requiredResourceAccess": [DEFENDERS]}]},
    )
    responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    responses.post(
        f"{LOGIN}/organizations/oauth2/v2.0/devicecode",
        json={"device_code": "dc", "user_code": "ABCD-EFGH", "verification_uri": "https://x", "expires_in": 900},
    )
    responses.post(f"{LOGIN}/organizations/oauth2/v2.0/token", json={"access_token": TOKEN})
    client.post(f"/admin/connections/{main['id']}/update", data={})
    assert "ABCD-EFGH" in client.get("/admin/connections").get_data(as_text=True)
    client.post("/admin/connections/setup/check", headers={"Accept": "application/json"})
    page = client.get("/admin/connections").get_data(as_text=True)
    assert said not in page and "now asks for every permission it needs." in page  # nothing for a client to approve
    (detail,) = db.execute("SELECT detail FROM audit_log WHERE action = 'app_updated'").fetchone()
    assert detail.endswith("4 Defender permissions taken off")
    named = [r["key"] for r in db.execute("SELECT key FROM settings WHERE key LIKE 'defender_off_main%'")]
    assert named and main["client_id"] not in named[0]  # a support package has the names of settings
    db.execute("UPDATE app_connections SET client_id = 'another-app' WHERE id = ?", (main["id"],))
    assert not defender_app.on_main(db, store.get_connection(db, main["id"]))  # nobody has granted it anything yet


@responses.activate
def test_an_msp_without_purview_in_its_own_tenant_still_asks_its_clients_for_it():
    _resources(purview=False)
    _app(ORIGINAL)
    patch = responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    update_app_permissions(TOKEN, CLIENT_ID)
    asked = {
        r["resourceAppId"]: r["resourceAccess"]
        for r in json.loads(patch.calls[0].request.body)["requiredResourceAccess"]
    }
    # Microsoft's documented ID for it, the same in every tenant.
    assert asked[PURVIEW_APP_ID] == [{"id": "455e5cd2-84e8-4751-8344-5672145dfa17", "type": "Role"}]


@responses.activate
def test_update_wizard_signs_in_updates_and_marks_the_connection(client, db, connection_id):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/connections").get_data(as_text=True)
    assert "Update this app for Office Sentry 2.10" in page and "New in 2.10" in page

    responses.post(
        f"{LOGIN}/organizations/oauth2/v2.0/devicecode",
        json={
            "device_code": "dc",
            "user_code": "ABCD-EFGH",
            "verification_uri": "https://microsoft.com/devicelogin",
            "expires_in": 900,
            "interval": 5,
        },
    )
    client.post(f"/admin/connections/{connection_id}/update", data={})
    page = client.get("/admin/connections").get_data(as_text=True)
    assert "ABCD-EFGH" in page and "Connect Office Sentry to Microsoft 365" not in page  # not the create wizard
    row = db.execute("SELECT purpose, connection_id FROM setup_sign_ins").fetchone()
    assert (row["purpose"], row["connection_id"]) == ("update", connection_id)

    responses.post(f"{LOGIN}/organizations/oauth2/v2.0/token", json={"access_token": TOKEN})
    _resources()
    _app(ORIGINAL)
    responses.patch(f"{GRAPH}/applications/obj-1", status=204)
    assert (
        client.post("/admin/connections/setup/check", headers={"Accept": "application/json"}).get_json()["status"]
        == "done"
    )
    assert store.get_connection(db, connection_id)["permissions_release"] == "2.10"
    assert not any(c.request.method == "POST" and c.request.url.startswith(GRAPH) for c in responses.calls)
    page = client.get("/admin/connections").get_data(as_text=True)
    assert "now asks for every permission" in page and "Update this app for Office Sentry 2.10" not in page
    actions = [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]
    assert "connection_permissions_updated" in actions and "app_updated" in actions


@responses.activate
def test_update_wizard_says_why_when_the_account_cant_change_the_app(client, db, connection_id):
    from officesentry import app_setup

    make_user(db, "admin")
    login(client, "admin")
    responses.post(
        f"{LOGIN}/organizations/oauth2/v2.0/devicecode",
        json={
            "device_code": "dc",
            "user_code": "ABCD-EFGH",
            "verification_uri": "https://x",
            "expires_in": 900,
            "interval": 5,
        },
    )
    client.post(f"/admin/connections/{connection_id}/update", data={})
    responses.post(f"{LOGIN}/organizations/oauth2/v2.0/token", json={"access_token": TOKEN})
    responses.get(f"{GRAPH}/applications", json={"value": []})
    client.post("/admin/connections/setup/check", headers={"Accept": "application/json"})
    row = app_setup.current(db, db.execute("SELECT id FROM users").fetchone()["id"], "update")
    assert row["status"] == "failed" and "no app registration with client ID" in row["error"]
    assert store.get_connection(db, connection_id)["permissions_release"] is None


def test_added_by_hand(client, db, connection_id):
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"/admin/connections/{connection_id}/updated-by-hand")
    assert store.get_connection(db, connection_id)["permissions_release"] == "2.10"


def test_an_app_made_by_hand_from_the_steps_is_not_asked_to_update(client, db, vault):
    """The page's steps for making the app by hand list every permission, the batch's included."""
    from officesentry.certs import generate_certificate

    conn_id = store.create_connection(db, vault, "By hand", generate_certificate("h"))
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"/admin/connections/{conn_id}/client-id", data={"client_id": CLIENT_ID})
    assert store.get_connection(db, conn_id)["permissions_release"] == BATCH.release
    assert "Update this app for Office Sentry" not in client.get("/admin/connections").get_data(as_text=True)

    # A connection that already had an app keeps what it knew: the new ID may be an older app.
    db.execute("UPDATE app_connections SET permissions_release = NULL WHERE id = ?", (conn_id,))
    db.commit()
    client.post(f"/admin/connections/{conn_id}/client-id", data={"client_id": CLIENT_ID.replace("1", "9")})
    assert store.get_connection(db, conn_id)["permissions_release"] is None


def test_a_new_app_asks_for_the_latest_batch(db, vault):
    from officesentry import app_setup
    from officesentry.certs import generate_certificate

    conn_id = store.create_connection(db, vault, "Pending", generate_certificate("p"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("officesentry.entra.create_app_registration", lambda *a, **k: {"appId": CLIENT_ID})
        made, _ = app_setup.register_app(db, vault, TOKEN, "https://x/consent/callback")
    assert made == conn_id and store.get_connection(db, conn_id)["permissions_release"] == "2.10"
