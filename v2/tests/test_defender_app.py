"""The Defender app (defender_app.py, web/defender_app.py): an app of its own for Defender for Endpoint, from the wizard
that makes it to a client's approval, and what the rest of Office Sentry sees of it. Microsoft is simulated at the HTTP
level: its sign-in service (with the permissions a tenant granted in the token), Graph for the wizard, and Defender."""

import html
import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
import responses

from officesentry import clouds, defender_app, permission_batch, recovery, store, tasks, worker
from officesentry.certs import generate_certificate
from officesentry.collectors import REGISTRY
from officesentry.collectors.connection import awaiting
from officesentry.db import connect, utcnow
from officesentry.defender_api import DefenderAccessDenied, DefenderError
from officesentry.entra import DEFENDER_APP_ID, DEFENDER_PERMISSIONS
from officesentry.graph import GraphClient
from tests import test_setup_wizard as wizard
from tests.conftest import login, make_user
from tests.test_bulk_onboarding import _sign_in_works

APP_ID = "dddddddd-1111-2222-3333-444444444444"
TOKEN = re.compile(r"https://login\.microsoftonline\.com/[^/]+/oauth2/v2\.0/token")
ALL = tuple(DEFENDER_PERMISSIONS)
LABELS = tuple(defender_app.PERMISSIONS)


def make_app(db, vault, cloud="commercial") -> int:
    cert = generate_certificate("defender")
    return store.create_connection(
        db, vault, defender_app.NAME, cert, client_id=APP_ID, cloud=cloud, kind=store.DEFENDER
    )


def approved(db, vault, tenant_id, roles=ALL) -> int:
    conn_id = make_app(db, vault)
    now = utcnow()
    db.execute(
        "INSERT INTO defender_approvals (tenant_id, connection_id, sent_at, consented_at, granted, checked_at,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, conn_id, now, now, json.dumps(roles), now, now),
    )
    return conn_id


def answer(rsps, roles=None, error=None):
    """Microsoft's answer to signing in as the app: a token naming the permissions granted, or a refusal."""
    _sign_in_works(rsps)
    rsps.remove(
        responses.POST, re.compile(re.escape("https://login.microsoftonline.com") + r"/[^/]+/oauth2/v2\.0/token")
    )
    if error:
        rsps.post(TOKEN, status=400, json={"error": "invalid_client", "error_description": f"{error}: Refused."})
    else:
        claims = {"aud": "https://api.securitycenter.microsoft.com"} | ({"roles": list(roles)} if roles else {})
        rsps.post(
            TOKEN,
            json={
                "access_token": jwt.encode(claims, "microsofts-own-key-which-we-never-have", algorithm="HS256"),
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )


def confirm(db, vault, tenant_id, **kwargs):
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        answer(rsps, **kwargs)
        outcome = defender_app.confirm(db, vault, store.get_tenant(db, tenant_id))
        return outcome, [c.request for c in rsps.calls]


def state(db, tenant_id) -> str:
    return defender_app.state(defender_app.row_for(db, tenant_id)).key


def ctx(db, tenant_id, factory=lambda: None):
    return SimpleNamespace(conn=db, tenant=store.get_tenant(db, tenant_id), defender_factory=factory)


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


# -- Making the app ----------------------------------------------------------------------------------------


@responses.activate
def test_the_wizard_creates_an_app_with_defenders_four_permissions_and_nothing_else(admin, db):
    assert "Sign in to Microsoft" in admin.get("/admin/defender").get_data(as_text=True)
    wizard._device_code()
    assert admin.post("/admin/defender/setup", data={}).status_code == 302
    wizard._token(wizard.SIGNED_IN)
    offered = wizard._roles(
        DEFENDER_PERMISSIONS, ["Machine.ReadWrite.All", "Machine.Isolate", "AdvancedQuery.Read.All"]
    )
    responses.get(
        f"{wizard.GRAPH}/servicePrincipals",
        json={"value": [{"id": "sp-mde", "appId": DEFENDER_APP_ID, "appRoles": offered}]},
    )
    created = responses.post(f"{wizard.GRAPH}/applications", status=201, json={"id": "o", "appId": wizard.APP_ID})
    assert admin.post("/admin/defender/setup/check", headers=wizard.JSON).get_json()["status"] == "done"

    body = json.loads(created.calls[0].request.body)
    assert body["displayName"] == defender_app.NAME and body["signInAudience"] == "AzureADMultipleOrgs"
    (asked,) = body["requiredResourceAccess"]
    assert asked["resourceAppId"] == DEFENDER_APP_ID
    assert {a["id"] for a in asked["resourceAccess"]} == {f"role-{name}" for name in DEFENDER_PERMISSIONS}
    assert not store.list_connections(db) and not store.list_connections(db, store.AUDIT)
    (app,) = store.list_connections(db, store.DEFENDER)
    assert (app["client_id"], app["home_tenant"]) == (wizard.APP_ID.lower(), wizard.HOME)
    page = admin.get("/admin/defender", follow_redirects=True).get_data(as_text=True)
    assert "Set up. Next: send the link to the clients" in page
    assert wizard.APP_ID.lower() in admin.get("/admin/defender").get_data(as_text=True)


@responses.activate
def test_an_msp_whose_tenant_has_no_defender_is_told_why(admin, db):
    wizard._device_code()
    admin.post("/admin/defender/setup", data={})
    wizard._token(wizard.SIGNED_IN)
    responses.get(f"{wizard.GRAPH}/servicePrincipals", json={"value": []})
    admin.post("/admin/defender/setup/check", headers=wizard.JSON)
    assert store.list_connections(db, None) == []
    assert "Your own tenant may not have Defender for Endpoint yet." in html.unescape(
        admin.get("/admin/defender").get_data(as_text=True)
    )


def test_by_hand(admin, db):
    admin.post("/admin/defender/certificate", data={"cloud": "commercial"})
    (app,) = store.list_connections(db, store.DEFENDER)
    assert app["client_id"] is None and not defender_app.enabled(db)
    admin.post(f"/admin/connections/{app['id']}/client-id", data={"client_id": APP_ID})
    app = store.get_connection(db, app["id"])
    assert app["client_id"] == APP_ID and defender_app.enabled(db)
    assert app["permissions_release"] is None  # in no batch: never offered the shared app's update
    assert admin.post(f"/admin/connections/{app['id']}/update", data={}).status_code == 404
    page = admin.get("/admin/connections").get_data(as_text=True)
    assert f'id="conn-{app["id"]}"' in page and defender_app.NAME in page
    # China has no such API, so there's no app to make there.
    assert admin.post("/admin/defender/certificate", data={"cloud": "china"}).status_code == 400


def test_it_is_never_a_clients_main_app(admin, db, vault, two_tenants):
    conn_id = make_app(db, vault)
    before = store.get_tenant(db, two_tenants[0])["connection_id"]
    admin.post(f"/tenants/{two_tenants[0]}/connection", data={"connection_id": conn_id})
    assert store.get_tenant(db, two_tenants[0])["connection_id"] == before
    assert defender_app.NAME in {a.name for a in recovery.apps(db)}


# -- A client's approval -----------------------------------------------------------------------------------


def test_from_the_link_to_approved(app, admin, db, vault, cfg, two_tenants):
    alpha, bravo = two_tenants
    assert admin.get(f"/tenants/{alpha}/defender").status_code == 404  # nothing shows until there's an app
    make_app(db, vault)
    page = html.unescape(admin.get(f"/tenants/{alpha}/defender").get_data(as_text=True))
    link = re.search(r"https://login\.microsoftonline\.com/\S+adminconsent\?[^\s\"<]+", page).group(0)
    query = parse_qs(urlsplit(link).query)
    assert query["client_id"] == [APP_ID] and state(db, alpha) == "not_asked"
    admin.post(f"/tenants/{alpha}/defender/sent", data={"sent": "1"})
    assert state(db, alpha) == "sent"

    # The client's administrator comes back, signed in to nothing. That's noted, never believed.
    public = app.test_client()
    back = public.get(
        "/consent/callback", query_string={"admin_consent": "True", "state": query["state"][0], "tenant": "x"}
    )
    assert "Thank you" in back.get_data(as_text=True) and "Alpha" not in back.get_data(as_text=True)
    assert state(db, alpha) == "confirming" and defender_app.granted(defender_app.row_for(db, alpha)) == []
    assert awaiting(ctx(db, alpha), *LABELS) == list(LABELS)

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        answer(rsps, roles=ALL)
        assert tasks.drain(app, db, vault, cfg) == 1
        asked = [c.request for c in rsps.calls if c.request.method == "POST"]
    # One sign-in, for Defender and nothing else, and no call to Defender itself.
    assert [parse_qs(r.body)["scope"] for r in asked] == [["https://api.securitycenter.microsoft.com/.default"]]
    assert state(db, alpha) == "approved" and awaiting(ctx(db, alpha), *LABELS) == []
    assert state(db, bravo) == "not_asked" and awaiting(ctx(db, bravo), *LABELS) == list(LABELS)
    actions = [r["action"] for r in db.execute("SELECT action FROM audit_log WHERE tenant_id = ?", (alpha,))]
    assert {"defender_link_sent", "defender_app_approved"} <= set(actions)


def test_a_client_that_never_approves_keeps_everything_else(db, vault, two_tenants):
    """Its own approvals and the shared app's say nothing about each other."""
    alpha, _ = two_tenants
    make_app(db, vault)
    before = dict(store.get_tenant(db, alpha))
    outcome, _ = confirm(db, vault, alpha, error="AADSTS700016")
    assert not outcome.ok
    defender_app.mark_sent(db, store.get_tenant(db, alpha), "admin")
    outcome, _ = confirm(db, vault, alpha, error="AADSTS700016")
    assert (outcome.ok, outcome.message) == (False, defender_app.NOT_APPROVED)
    assert dict(store.get_tenant(db, alpha)) == before
    assert not any(p in permission_batch.BATCH_OF for p in LABELS)


@pytest.mark.parametrize(
    ("error", "says", "still"),
    [
        ("AADSTS700016", defender_app.REMOVED, False),
        ("AADSTS7000112", defender_app.REMOVED, False),
        ("AADSTS650052", defender_app.NO_DEFENDER, False),
        ("AADSTS500011", defender_app.NO_DEFENDER, False),
        ("AADSTS700027", "The app doesn't have Office Sentry's certificate.", True),  # the MSP's to fix
    ],
)
def test_a_refusal_later_says_whose_it_is(db, vault, two_tenants, error, says, still):
    alpha, _ = two_tenants
    approved(db, vault, alpha)
    outcome, _ = confirm(db, vault, alpha, error=error)
    assert not outcome.ok and outcome.message.startswith(says)
    assert (awaiting(ctx(db, alpha), *LABELS) == []) == still
    assert state(db, alpha) == ("approved" if still else "removed")


def test_a_token_with_no_permissions_is_not_an_approval(db, vault, two_tenants):
    """Microsoft gives a token to an app a tenant knows but granted nothing."""
    alpha, _ = two_tenants
    make_app(db, vault)
    defender_app.mark_sent(db, store.get_tenant(db, alpha), "admin")
    assert not confirm(db, vault, alpha)[0].ok
    assert state(db, alpha) == "sent"


def test_part_of_it_approved(db, vault, two_tenants):
    alpha, _ = two_tenants
    make_app(db, vault)
    defender_app.mark_sent(db, store.get_tenant(db, alpha), "admin")
    assert confirm(db, vault, alpha, roles=["Machine.Read.All", "Something.Else"])[0].ok
    assert state(db, alpha) == "partly"
    assert awaiting(ctx(db, alpha), *LABELS) == list(LABELS[1:])


def test_a_new_approval_starts_a_collection_once(db, vault, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setitem(REGISTRY, defender_app.COLLECTOR, object)
    make_app(db, vault)
    defender_app.mark_sent(db, store.get_tenant(db, alpha), "admin")
    assert confirm(db, vault, alpha, roles=ALL)[0].ok
    queued = "SELECT id FROM runs WHERE tenant_id = ? AND collector = ?"
    assert len(db.execute(queued, (alpha, defender_app.COLLECTOR)).fetchall()) == 1
    db.execute("UPDATE runs SET status = 'succeeded'")
    assert confirm(db, vault, alpha, roles=ALL)[0].ok  # the weekly look finds nothing new
    assert len(db.execute(queued, (alpha, defender_app.COLLECTOR)).fetchall()) == 1


def test_when_its_checked(db, vault, two_tenants):
    alpha, bravo = two_tenants
    approved(db, vault, alpha)
    now = datetime.now(UTC)
    assert defender_app.due(db, now) == []
    assert defender_app.due(db, now + timedelta(days=8)) == [alpha]  # still approved?
    defender_app.mark_sent(db, store.get_tenant(db, bravo), "admin")
    assert defender_app.due(db, now) == [bravo]
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (bravo,))
    assert defender_app.due(db, now) == []


def test_another_link_cant_stand_in_for_it(app, client, cfg, db, vault, two_tenants):
    from officesentry.web import audit_addon, onboarding
    from officesentry.web import defender_app as pages

    alpha, _ = two_tenants
    make_app(db, vault)
    with app.test_request_context():
        ours = pages._serializer().dumps({"t": alpha, "c": store.get_tenant(db, alpha)["created_at"]})
        addons = audit_addon._serializer().dumps({"t": alpha, "c": store.get_tenant(db, alpha)["created_at"]})
        from flask import g

        g.db = connect(cfg.db_path)
        assert pages.client_link_tenant(ours)["id"] == alpha
        assert pages.client_link_tenant(addons) is None
        assert audit_addon.client_link_tenant(ours) is None and onboarding.client_link_tenant(ours) is None
    client.get("/consent/callback", query_string={"admin_consent": "True", "state": ours + "x"})
    assert defender_app.row_for(db, alpha) is None


def test_one_app_is_never_both(admin, db, vault, two_tenants):
    """It would ask every client for both apps' permissions, and each would take the other's certificate for an
    intruder's."""
    alpha, _ = two_tenants
    conn_id = approved(db, vault, alpha)
    main = store.get_connection(db, store.get_tenant(db, alpha)["connection_id"])

    def save(connection, client_id):
        url = f"/admin/connections/{connection}/client-id"
        page = admin.post(url, data={"client_id": client_id}, follow_redirects=True).get_data(as_text=True)
        return page, store.get_connection(db, connection)["client_id"]

    page, now = save(conn_id, main["client_id"].upper())
    assert "client ID of the main app" in page and "The Defender app has to be an app registration of its own" in page
    assert now == APP_ID and state(db, alpha) == "approved"
    page, now = save(main["id"], APP_ID)
    assert "client ID of the Defender app" in page and now == main["client_id"]


def test_a_new_client_id_asks_every_client_again(admin, db, vault, two_tenants):
    alpha, _ = two_tenants
    conn_id = approved(db, vault, alpha)
    page = admin.post(
        f"/admin/connections/{conn_id}/client-id", data={"client_id": APP_ID.replace("1", "9")}, follow_redirects=True
    ).get_data(as_text=True)
    assert "must approve the Defender app again" in page
    assert state(db, alpha) == "not_asked" and store.get_tenant(db, alpha)["consented_at"]


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("get", "/admin/defender"),
        ("post", "/admin/defender/setup"),
        ("post", "/admin/defender/certificate"),
        ("get", "/tenants/{t}/defender"),
        ("post", "/tenants/{t}/defender/sent"),
        ("post", "/tenants/{t}/defender/check"),
    ],
)
def test_an_analyst_cannot_open_or_change_it(app, db, vault, two_tenants, method, url):
    alpha, _ = two_tenants
    make_app(db, vault)
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    c = app.test_client()
    login(c, "analyst")
    assert getattr(c, method)(url.format(t=alpha)).status_code == 403
    assert defender_app.row_for(db, alpha) is None


# -- Reading ----------------------------------------------------------------------------------------------


def test_a_client_that_hasnt_approved_is_refused_before_microsoft_is_asked(db, vault, two_tenants):
    factory = worker.default_defender_factory(vault)
    with responses.RequestsMock() as rsps:
        with pytest.raises(DefenderAccessDenied):  # no app at all
            factory(db, dict(store.get_tenant(db, two_tenants[0])))
        approved(db, vault, two_tenants[0])
        with pytest.raises(DefenderAccessDenied):  # an app, but another client's approval
            factory(db, dict(store.get_tenant(db, two_tenants[1])))
        assert len(rsps.calls) == 0


def test_it_signs_in_as_its_own_app_and_the_token_only_goes_to_defender(db, vault, two_tenants):
    alpha, _ = two_tenants
    approved(db, vault, alpha)
    root = clouds.get("commercial").defender
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        answer(rsps, roles=ALL)
        rsps.get(f"{root}/api/machines", json={"value": [{"id": "1"}], "@odata.nextLink": "https://evil.example/api/x"})
        client = worker.default_defender_factory(vault)(db, dict(store.get_tenant(db, alpha)))
        client._sleep = lambda seconds: None  # between tries: a minute in all
        with pytest.raises(DefenderError):
            client.get_all("/machines")
        sign_in = next(c.request for c in rsps.calls if c.request.method == "POST")
        rest = [c.request for c in rsps.calls if c.request.headers.get("Authorization")]
    assert parse_qs(sign_in.body)["client_id"] == [APP_ID]
    assert {urlsplit(r.url).hostname for r in rest} == {"api.security.microsoft.com"}
    assert {r.method for r in rest} == {"GET"}


def test_licences():
    def sku(plan, state="Enabled"):
        return [
            {"capabilityStatus": state, "prepaidUnits": {"enabled": 5}, "servicePlans": [{"servicePlanName": plan}]}
        ]

    assert defender_app.licensed(None) is None
    assert defender_app.licensed([]) is False
    assert defender_app.licensed(sku("MDE_SMB")) and defender_app.licensed(sku("WINDEFATP"))
    assert not defender_app.licensed(sku("MDE_LITE"))


@pytest.mark.parametrize("only_defender", [True, False])
def test_reading_defender_says_nothing_of_the_shared_apps_consent(db, two_tenants, monkeypatch, only_defender):
    from officesentry.collectors import REGISTRY
    from officesentry.collectors.base import Collector

    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (alpha,))
    permissions = LABELS if only_defender else (*LABELS, "User.Read.All")
    trial = {"key": "connection", "title": "Trial", "permissions": permissions, "collect": lambda self, ctx: None}
    monkeypatch.setitem(REGISTRY, "connection", type("Trial", (Collector,), trial))
    store.enqueue_run(db, alpha, "connection")
    assert worker.execute_run(db, store.claim_next_run(db), graph) == "succeeded"
    assert (store.get_tenant(db, alpha)["consented_at"] is None) == only_defender


def graph(tenant, connection):
    return GraphClient(lambda: "t", sleep=lambda s: None)
