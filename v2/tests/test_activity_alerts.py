"""Activity alerts: risky changes in a client's tenant, from the directory audit log, posted once each."""

import base64
import json
import socket
import ssl

import pytest
import responses

from officesentry import activity_alerts, adminactivity, alerts, lifecycle, store
from officesentry.certs import generate_certificate
from officesentry.db import utcnow
from officesentry.graph import GraphClient
from tests import adminactivitydata as ad
from tests.conftest import login, make_user
from tests.test_collectors import V1, _run

AUDITS = f"{V1}/auditLogs/directoryAudits"
HOOK = "https://hooks.example.com/workflows/abc/triggers/manual/run?api-version=1&sig=TOPSECRETSIG"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.delenv(alerts.ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("52.1.2.3", port))],
    )


@pytest.fixture
def factory():
    return lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)


@pytest.fixture
def alerting(cfg, vault):
    return alerts.Alerting(cfg.base_url, vault)


def configure(db, vault, fmt="generic", kinds=None, enabled=True):
    alerts.save_settings(
        db,
        {
            "alerts.enabled": "1" if enabled else "0",
            "alerts.format": fmt,
            "alerts.url_enc": vault.encrypt(HOOK),
            **({} if kinds is None else {"alerts.activity": ",".join(kinds)}),
        },
    )


def admin_roles(db, tenant_id, roles):
    """An Admin roles run in which each (sign-in name, role) is held."""
    run_id = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'admin_roles', 'succeeded', 'manual', ?, ?)",
        (tenant_id, utcnow(), utcnow()),
    ).lastrowid
    rows = [
        (f"a{i}", {"principalType": "user", "userPrincipalName": upn, "roleName": role, "privileged": True})
        for i, (upn, role) in enumerate(roles)
    ]
    store.add_objects(db, run_id, "role_assignment", rows)


def grant(eid, upn, role, days, activity="Add member to role"):
    return ad.event(
        eid,
        "RoleManagement",
        activity,
        ad.ago(days),
        ad.by_user(ad.ADMIN),
        [ad.target("User", None, upn, [ad.prop("Role.DisplayName", role)])],
    )


def defaults(eid, days, old, new):
    return ad.event(
        eid,
        "Policy",
        "Update security defaults",
        ad.ago(days),
        ad.by_user("mallory@x.com", "203.0.113.9"),
        [ad.target("Policy", "Security Defaults Policy", props=[ad.prop("IsEnabled", new, old)])],
        service="Conditional Access",
    )


def method_removed(eid, upn, days, activity="Admin deleted security info"):
    return ad.event(
        eid,
        "UserManagement",
        activity,
        ad.ago(days),
        ad.by_user(ad.ADMIN),
        [ad.target("User", None, upn)],
        service="Authentication Methods",
    )


NEW_GLOBAL_ADMIN = grant("new1", "eve@x.com", "Global Administrator", 0.1)
NEW_CA_DELETED = ad.event(
    "new2",
    "Policy",
    "Delete conditional access policy",
    ad.ago(0.2),
    ad.by_user(ad.ADMIN),
    [ad.target("Policy", "Require MFA for admins")],
    service="Conditional Access",
)
NEW_DEFAULTS_OFF = defaults("new3", 0.3, [True], [False])
NEW_METHOD_REMOVED = method_removed("new4", "ann@x.com", 0.4)
NEW_ROUTINE = [
    grant("new5", "carl@x.com", "Message Center Reader", 0.05),  # not an admin role that changes security
    method_removed("new6", "carl@x.com", 0.06),  # not an admin
    ad.event(
        "new7",
        "UserManagement",
        "Reset user password",
        ad.ago(0.07),
        ad.by_user(ad.ADMIN),
        [ad.target("User", None, "x@x.com")],
    ),
    grant("new8", "zed@x.com", "Global Administrator", 8),  # first read now, but more than a week old
    {**grant("new9", "mallory@x.com", "Global Administrator", 0.08), "result": "failure"},
]
NEW = [NEW_GLOBAL_ADMIN, NEW_CA_DELETED, NEW_DEFAULTS_OFF, NEW_METHOD_REMOVED, *NEW_ROUTINE]


def collect(db, tenant_id, factory, items):
    responses.upsert(responses.GET, AUDITS, json={"value": items})
    run_id, status = _run(db, tenant_id, "admin_activity", factory)
    assert status == "succeeded"
    return run_id, status


def hook_calls():
    return [c for c in responses.calls if c.request.url == HOOK]


# -- What alerts ----------------------------------------------------------------------------------


def _normalised(e):
    return adminactivity.normalise(e)


def test_admin_roles_alert_but_activating_one_does_not():
    ga = activity_alerts.match(_normalised(ad.GLOBAL_ADMIN_GRANT), {})
    assert (ga.kind, ga.level, ga.text) == ("admin_role", "high", "bob@x.com made Global Administrator")
    pim = activity_alerts.match(_normalised(ad.PIM_ELIGIBLE), {})
    assert (pim.level, pim.text) == ("medium", "ann@x.com made eligible for Exchange Administrator")
    for event in (
        ad.ROLE_GRANT_FAILED,
        ad.ROLE_REMOVED,
        grant("r1", "a@x.com", "Message Center Reader", 1),
        grant("r2", "a@x.com", "Global Administrator", 1, "Add member to role completed (PIM activation)"),
    ):
        assert activity_alerts.match(_normalised(event), {}) is None, event["activityDisplayName"]


def test_conditional_access_deleted_turned_off_or_report_only():
    assert activity_alerts.match(_normalised(ad.CA_DELETED), {}).text == (
        "Conditional Access policy deleted: Block risky countries"
    )
    assert activity_alerts.match(_normalised(ad.CA_DISABLED), {}).text == (
        "Conditional Access policy turned off: Require MFA for all users"
    )
    report_only = json.loads(json.dumps(ad.CA_DISABLED))
    report_only["targetResources"][0]["modifiedProperties"][0]["newValue"] = json.dumps(
        {**ad.CA_ON, "state": "enabledForReportingButNotEnforced"}
    )
    assert activity_alerts.match(_normalised(report_only), {}).text == (
        "Conditional Access policy set to report-only: Require MFA for all users"
    )
    assert activity_alerts.match(_normalised(ad.CA_ADDED), {}) is None


@pytest.mark.parametrize(
    ("old", "new", "detail", "off", "text"),
    [
        ([True], [False], "On → Off", True, "Security defaults turned off"),
        ("True", "False", "On → Off", True, "Security defaults turned off"),
        (None, False, "Off", True, "Security defaults turned off"),
        ([False], [True], "Off → On", False, None),
        ([False], [False], "Off", False, None),
        (None, None, "", None, "Security defaults changed"),  # the event doesn't say: check rather than miss it
    ],
)
def test_security_defaults_turned_off(old, new, detail, off, text):
    event = defaults("sd", 1, old, new)
    if old is None and new is None:
        event["targetResources"][0]["modifiedProperties"] = []
    e = _normalised(event)
    assert (e["kind"], e["area"], e["detail"], e["defaults_off"]) == ("auth_policy", "Tenant policies", detail, off)
    found = activity_alerts.match(e, {})
    assert (found.text if found else None) == text
    assert (adminactivity.review(e) is not None) == bool(off)


def test_sign_in_method_removed_from_an_admin():
    held = {"ann@x.com": ["Exchange Administrator", "Global Administrator"]}
    found = activity_alerts.match(_normalised(method_removed("m1", "Ann@x.com", 1)), held)
    assert (found.kind, found.text) == (
        "admin_mfa_removed",
        "Sign-in method removed from Ann@x.com (Global Administrator and 1 other role)",
    )
    by_themselves = method_removed("m2", "ann@x.com", 1, "User deleted security info")
    assert adminactivity.kind_of(by_themselves) == "security_info"
    assert activity_alerts.match(_normalised(by_themselves), held).kind == "admin_mfa_removed"
    assert activity_alerts.match(_normalised(method_removed("m3", "carl@x.com", 1)), held) is None
    assert activity_alerts.match(_normalised(ad.ADMIN_SECURITY_INFO), held) is None  # registered, not removed


# -- Once each, after a collection ----------------------------------------------------------------


@responses.activate
def test_new_changes_alert_once_after_the_first_collection(db, vault, alerting, two_tenants, factory):
    alpha, bravo = two_tenants
    configure(db, vault)
    admin_roles(db, alpha, [("ann@x.com", "Exchange Administrator")])
    responses.post(HOOK, status=202)

    # The first read is everything Microsoft still keeps: nothing alerts.
    run_id, status = collect(db, alpha, factory, ad.DIRECTORY_AUDITS)
    assert activity_alerts.after_run(db, alerting, run_id, status) is None

    run_id, status = collect(db, alpha, factory, NEW)
    assert activity_alerts.after_run(db, alerting, run_id, status) is True
    [call] = hook_calls()
    body = json.loads(call.request.body)
    assert body["event"] == "activity.changes"
    assert body["title"] == "Alpha Ltd: 4 changes to check"
    assert body["url"].endswith(f"/tenants/{alpha}/data/admin-activity")
    assert body["tenant"]["id"] == alpha and body["changes_total"] == 4 and "findings" not in body
    # Oldest first.
    assert [(c["type"], c["text"]) for c in body["changes"]] == [
        ("admin_mfa_removed", "Sign-in method removed from ann@x.com (Exchange Administrator)"),
        ("security_defaults_off", "Security defaults turned off"),
        ("ca_off", "Conditional Access policy deleted: Require MFA for admins"),
        ("admin_role", "eve@x.com made Global Administrator"),
    ]
    ga = body["changes"][-1]
    assert (ga["severity"], ga["actor"], ga["targets"], ga["detail"]) == (
        "high",
        ad.ADMIN,
        ["eve@x.com"],
        "Global Administrator",
    )
    sent = db.execute("SELECT detail FROM audit_log WHERE action = 'alert_sent'").fetchone()["detail"]
    assert sent == "activity.changes via generic, 4 changes"

    # The same log again: nothing new, nothing sent.
    run_id, status = collect(db, alpha, factory, NEW)
    assert activity_alerts.after_run(db, alerting, run_id, status) is None
    assert len(hook_calls()) == 1


@responses.activate
def test_only_the_kinds_chosen(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    configure(db, vault, kinds=["ca_off"])
    responses.post(HOOK, status=202)
    collect(db, alpha, factory, ad.DIRECTORY_AUDITS)
    run_id, status = collect(db, alpha, factory, NEW)
    assert activity_alerts.after_run(db, alerting, run_id, status) is True
    body = json.loads(hook_calls()[0].request.body)
    assert body["title"] == "Alpha Ltd: Conditional Access policy deleted: Require MFA for admins"
    assert [c["type"] for c in body["changes"]] == ["ca_off"]


@responses.activate
@pytest.mark.parametrize("why", ["none chosen", "alerts off", "paused", "archived", "another collector", "failed"])
def test_nothing_sent(db, vault, alerting, two_tenants, factory, why):
    alpha, _ = two_tenants
    configure(db, vault, kinds=[] if why == "none chosen" else None, enabled=why != "alerts off")
    responses.post(HOOK, status=202)
    collect(db, alpha, factory, ad.DIRECTORY_AUDITS)
    run_id, status = collect(db, alpha, factory, NEW)
    if why in ("paused", "archived"):
        getattr(lifecycle, why.removesuffix("d"))(db, store.get_tenant(db, alpha), "admin")
    elif why == "another collector":
        db.execute("UPDATE runs SET collector = 'users' WHERE id = ?", (run_id,))
    elif why == "failed":
        status = "failed"
    assert activity_alerts.after_run(db, alerting, run_id, status) is None
    assert hook_calls() == []


@responses.activate
def test_nothing_to_compare_with_while_the_audit_log_was_unreadable(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    configure(db, vault)
    responses.get(AUDITS, status=403, json={"error": {"code": "Authorization_RequestDenied", "message": "No"}})
    _run(db, alpha, "admin_activity", factory)
    run_id, status = collect(db, alpha, factory, NEW)
    assert activity_alerts.after_run(db, alerting, run_id, status) is None


@responses.activate
def test_an_alert_bug_never_breaks_the_worker(db, vault, alerting, two_tenants, factory, monkeypatch):
    alpha, _ = two_tenants
    configure(db, vault)
    collect(db, alpha, factory, ad.DIRECTORY_AUDITS)
    run_id, status = collect(db, alpha, factory, NEW)
    monkeypatch.setattr(activity_alerts, "match", lambda *a: 1 / 0)
    assert activity_alerts.after_run(db, alerting, run_id, status) is False


@responses.activate
def test_teams_and_slack_name_each_change(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    responses.post(HOOK, status=202)
    configure(db, vault, fmt="teams", kinds=["admin_role"])
    collect(db, alpha, factory, ad.DIRECTORY_AUDITS)
    run_id, status = collect(db, alpha, factory, NEW)
    assert activity_alerts.after_run(db, alerting, run_id, status) is True
    card = json.loads(hook_calls()[-1].request.body)["attachments"][0]["content"]
    assert card["body"][0]["text"] == "Alpha Ltd: eve@x.com made Global Administrator"
    [fact] = card["body"][2]["facts"]
    assert fact["title"] == "Admin role"
    assert fact["value"].startswith("eve@x.com made Global Administrator (by admin@x.com, ")
    assert card["actions"][0]["title"] == "Open Admin activity"

    message = activity_alerts.message("https://portal.example", store.get_tenant(db, alpha), [])
    message.items = [
        alerts.Item("high", "Admin role", "eve@x.com made <Global> Administrator", "by x", label="Admin role")
    ]
    slack = alerts.slack_payload(message)
    assert "• *Admin role* eve@x.com made &lt;Global&gt; Administrator (by x)" in slack["blocks"][2]["text"]["text"]
    assert slack["text"].endswith(": 1 change")


# -- Settings -------------------------------------------------------------------------------------


def test_settings_choose_which_changes(client, db, vault):
    make_user(db, "admin")
    login(client, "admin")
    html = client.get("/admin/alerts").get_data(as_text=True)
    assert "Changes in a client" in html and '<select name="sample">' in html
    assert html.count('name="activity"') == len(alerts.ACTIVITY_ALERTS)
    assert html.count('name="activity" value="admin_role" checked') == 1  # every kind is on until changed

    form = {
        "enabled": "1",
        "format": "slack",
        "min_severity": "high",
        "url": HOOK,
        "activity": ["security_defaults_off", "admin_role", "bogus"],
    }
    client.post("/admin/alerts", data=form)
    assert alerts.settings(db)["alerts.activity"] == "admin_role,security_defaults_off"
    assert alerts.activity_kinds(alerts.settings(db)) == {"admin_role", "security_defaults_off"}
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'alert_settings_updated'").fetchone()["detail"]
    assert "activity=admin_role,security_defaults_off" in detail
    html = client.get("/admin/alerts").get_data(as_text=True)
    assert 'value="ca_off" checked' not in html and 'value="security_defaults_off" checked' in html

    client.post("/admin/alerts", data={**form, "url": "", "activity": []})
    assert alerts.settings(db)["alerts.activity"] == "" and alerts.activity_kinds(alerts.settings(db)) == set()


@responses.activate
def test_send_a_sample_change(client, db):
    make_user(db, "admin")
    login(client, "admin")
    client.post("/admin/alerts", data={"enabled": "1", "format": "generic", "min_severity": "high", "url": HOOK})
    responses.post(HOOK, status=200)
    html = client.post("/admin/alerts/test", data={"sample": "activity"}, follow_redirects=True).get_data(as_text=True)
    assert "Sample change sent to https://hooks.example.com/…" in html
    body = json.loads(responses.calls[-1].request.body)
    assert body["event"] == "test"
    assert body["title"] == "Contoso (example): new.starter@contoso.example made Global Administrator"
    assert body["changes"][0]["type"] == "admin_role"
    assert db.execute("SELECT detail FROM audit_log WHERE action = 'alert_test_sent'").fetchone()["detail"] == (
        "generic activity"
    )


@responses.activate
def test_an_update_that_lists_more_kinds_of_change_alerts_on_nothing_old(
    db, vault, alerting, two_tenants, factory, monkeypatch
):
    alpha, _ = two_tenants
    configure(db, vault, kinds=list(alerts.ACTIVITY_ALERTS))
    log = [*ad.DIRECTORY_AUDITS, ad.delegated_grant("Directory.ReadWrite.All"), ad.APP_CREATED_WITH_SECRET]
    kept = ("applicationmanagement", "create application - certificates and secrets management")
    with monkeypatch.context() as before:
        before.delitem(adminactivity.ACTIVITIES, kept)
        collect(db, alpha, factory, log)
    run_id, status = collect(db, alpha, factory, log)
    run = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert not activity_alerts.new_events(db, run)
    assert activity_alerts.after_run(db, alerting, run_id, status) is None and not hook_calls()


# -- Apps -----------------------------------------------------------------------------------------

APPS = ["app_key", "app_access"]
OURS = "11111111-2222-3333-4444-555555555555"  # the test connection's app (conftest.connection_id)
THEIRS = "5f3c1a52-0b1d-4c6e-9a77-1d2e3f405162"


def key(key_id, kind="Password"):
    return f"[KeyIdentifier={key_id},KeyType={kind},KeyUsage=Verify,DisplayName=Office Sentry]"


def key_added(eid, days, *new, old=(), app=THEIRS, name="Zoom", activity="Add service principal credentials"):
    keys = ad.prop("KeyDescription", json.dumps([*old, *new]), json.dumps(list(old)), raw=True)
    e = ad.event(
        eid,
        "ApplicationManagement",
        activity,
        ad.ago(days),
        ad.by_user(ad.ADMIN),
        [ad.target("ServicePrincipal", name, props=[keys], tid=f"id-{name}")],
    )
    return {**e, "additionalDetails": [{"key": "AppId", "value": app}]}


def app_given(eid, permission, days, name="Zoom", tid="id-Zoom"):
    given = [
        ad.prop("AppRole.Value", permission),
        ad.prop("ServicePrincipal.DisplayName", name),
        ad.prop("ServicePrincipal.ObjectID", tid),
        ad.prop("ServicePrincipal.AppId", THEIRS),
    ]
    return ad.event(
        eid,
        "ApplicationManagement",
        "Add app role assignment to service principal",
        ad.ago(days),
        ad.by_user(ad.ADMIN),
        [ad.target("ServicePrincipal", "Microsoft Graph", props=given, tid="sp-graph")],
    )


def app_made(eid, role, days, name="Zoom"):
    return ad.event(
        eid,
        "RoleManagement",
        "Add member to role",
        ad.ago(days),
        ad.by_user(ad.ADMIN),
        [ad.target("ServicePrincipal", name, props=[ad.prop("Role.DisplayName", role)], tid=f"id-{name}")],
    )


def sent(db, alerting, tenant_id, factory, items):
    """The changes the alert after collecting ``items`` lists, or [] when none was sent."""
    before = len(hook_calls())
    run_id, status = collect(db, tenant_id, factory, items)
    activity_alerts.after_run(db, alerting, run_id, status)
    return [c for call in hook_calls()[before:] for c in json.loads(call.request.body)["changes"]]


@responses.activate
def test_a_secret_added_to_an_app_sends_one_alert_and_never_a_second(db, vault, alerting, two_tenants, factory):
    alpha, bravo = two_tenants
    configure(db, vault)  # chosen by default
    responses.post(HOOK, status=202)
    old = key_added("k0", 3, key("old"))
    assert not sent(db, alerting, alpha, factory, [old])  # the first look alerts on nothing

    new = key_added("k1", 0.1, key("new"), old=[key("old")])
    [found] = sent(db, alerting, alpha, factory, [old, new])
    assert (found["type"], found["text"], found["severity"]) == ("app_key", "Secret added to the app Zoom", "medium")
    assert (found["actor"], found["time"], found["app_id"]) == (ad.ADMIN, new["activityDateTime"], THEIRS)
    call = json.loads(hook_calls()[0].request.body)
    assert call["title"] == "Alpha Ltd: Secret added to the app Zoom" and call["tenant"]["id"] == alpha

    assert not sent(db, alerting, alpha, factory, [old, new])
    # Microsoft can log the same key again under another activity, or late: still the same change.
    again = key_added(
        "k2", 0.099, key("new"), old=[key("old")], activity="Update application – Certificates and secrets management "
    )
    assert not sent(db, alerting, alpha, factory, [old, new, again])
    assert not sent(db, alerting, bravo, factory, [old, new, again])  # another client's first look
    # Whoever adds a key can choose its ID, so using one again doesn't hide it.
    reused = [key_added("k3", 0.02, key("new")), key_added("k4", 0.099, key("new"), app=OURS, name="Other")]
    assert len(sent(db, alerting, alpha, factory, [old, new, again, *reused])) == 2


@responses.activate
def test_what_an_app_was_given_is_one_change(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    configure(db, vault, kinds=APPS)
    responses.post(HOOK, status=202)
    sent(db, alerting, alpha, factory, ad.NOISE)
    log = [
        app_given("g1", "User.Read.All", 0.2),  # not a powerful one
        app_given("g2", "Mail.Read", 0.2),
        app_given("g3", "Directory.ReadWrite.All", 0.199),
        app_given("g4", "Mail.Read", 0.1),  # hours later, so another change
        app_made("r1", "Global Administrator", 0.05),
        app_made("r2", "Message Center Reader", 0.04),
        grant("r3", "eve@x.com", "Global Administrator", 0.03),  # a person: a kind that isn't chosen
    ]
    found = sent(db, alerting, alpha, factory, log)
    assert [(c["type"], c["severity"], c["text"]) for c in found] == [
        (
            "app_access",
            "high",
            "The app Zoom given Directory.ReadWrite.All, Mail.Read across the whole organisation",
        ),
        ("app_access", "medium", "The app Zoom given Mail.Read across the whole organisation"),
        ("app_access", "high", "The app Zoom made Global Administrator"),
    ]
    # One more event of a change that was already told, logged late, says nothing; a new permission does.
    late = app_given("g5", "Mail.Read", 0.1)
    assert not sent(db, alerting, alpha, factory, [*log, late])
    more = app_given("g6", "Files.Read.All", 0.1)
    [found] = sent(db, alerting, alpha, factory, [*log, late, more])
    assert found["text"] == "The app Zoom given Files.Read.All across the whole organisation"


def test_an_admin_role_given_to_an_app_is_told_once_whichever_is_chosen():
    change = activity_alerts.match(_normalised(app_made("r1", "Global Administrator", 1)), {})
    kinds = [{"admin_role", "app_access"}, {"app_access"}, {"admin_role"}, {"ca_off"}]
    chosen = [activity_alerts._as_chosen(change, k) for k in kinds]
    assert [c and c.kind for c in chosen] == ["app_access", "app_access", "admin_role", None]
    person = activity_alerts.match(_normalised(grant("r2", "a@x.com", "Global Administrator", 1)), {})
    assert person.kind == "admin_role" and activity_alerts._as_chosen(person, {"app_access"}) is None


@responses.activate
def test_only_our_own_certificate_is_left_out(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    configure(db, vault, kinds=APPS)
    responses.post(HOOK, status=202)
    mine = db.execute("SELECT thumbprint, cert_pem FROM app_connections").fetchone()
    foreign = generate_certificate("test").cert_pem  # somebody else's, called the same

    def held(key_id, pem):
        der = base64.b64encode(ssl.PEM_cert_to_DER_cert(pem)).decode()
        return {"keyId": key_id, "customKeyIdentifier": mine["thumbprint"], "displayName": "Office Sentry", "key": der}

    here = {"id": "o", "appId": OURS}
    responses.get(f"{V1}/applications", json={"value": [here]})
    certificates = [held("ours", mine["cert_pem"]), held("copy", foreign)]
    asked = responses.get(f"{V1}/applications/o", json={**here, "keyCredentials": certificates})
    sent(db, alerting, alpha, factory, ad.NOISE)
    cert = "AsymmetricX509Cert"

    def ours(eid, *new):
        return key_added(eid, 0.1, *new, app=OURS, name="Office Sentry")

    log = [ours("o1", key("ours", cert))]
    assert not sent(db, alerting, alpha, factory, log)
    assert asked.call_count == 1
    stored = store.run_objects(db, store.latest_run(db, alpha, "admin_activity")["id"], "admin_event")
    assert certificates[0]["key"] not in json.dumps(stored)
    # Only the certificate itself counts: another certificate, a secret, both at once, or one that's gone again.
    for n, new in enumerate(
        [[key("copy", cert)], [key("s1")], [key("ours2", cert)], [key("ours", cert), key("s2")]], start=2
    ):
        log.append(ours(f"o{n}", *new))
        [found] = sent(db, alerting, alpha, factory, log)
        assert found["type"] == "app_key" and "the app Office Sentry" in found["text"]
    # The same certificate on somebody else's app isn't ours either.
    log.append(key_added("o9", 0.1, key("ours3", cert), app=THEIRS, name="Office Sentry"))
    assert len(sent(db, alerting, alpha, factory, log)) == 1


@responses.activate
def test_our_own_app_alerts_when_microsoft_wont_say_whose_certificate_it_is(db, vault, alerting, two_tenants, factory):
    alpha, _ = two_tenants
    configure(db, vault, kinds=APPS)
    responses.post(HOOK, status=202)
    responses.get(f"{V1}/applications", status=403, json={"error": {"code": "Forbidden", "message": "no"}})
    sent(db, alerting, alpha, factory, ad.NOISE)
    [found] = sent(db, alerting, alpha, factory, [key_added("o1", 0.1, key("k", "AsymmetricX509Cert"), app=OURS)])
    assert found["text"] == "Certificate added to the app Zoom"


@responses.activate
def test_the_update_sends_nothing_about_what_was_there_before_it(db, vault, alerting, two_tenants, factory):
    """A run from before 2.18 says nothing of what it listed, and left some changes to apps out."""
    alpha, _ = two_tenants
    configure(db, vault)
    responses.post(HOOK, status=202)
    old, missed = key_added("k0", 3, key("a")), app_given("g0", "Mail.Read", 2)
    run_id, _ = collect(db, alpha, factory, [old])
    window = store.run_objects(db, run_id, "audit_window")[0]
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'audit_window'", (run_id,))
    store.add_objects(db, run_id, "audit_window", [("window", {k: v for k, v in window.items() if k != "listed"})])
    db.execute("UPDATE runs SET started_at = ? WHERE id = ?", (ad.ago(1)[:19] + "Z", run_id))
    since = key_added("k1", 0.5, key("b"))
    assert [c["time"] for c in sent(db, alerting, alpha, factory, [old, missed, since])] == [since["activityDateTime"]]
    assert not sent(db, alerting, alpha, factory, [old, missed, since])


def test_one_change_never_hides_another():
    """The same key ID used by somebody else, and permissions given to apps the log doesn't identify, are each told."""

    def told(*events):
        rows = [_normalised(e) for e in events]
        found = [(activity_alerts.match({**r, "_id": e["id"]}, {}), True) for r, e in zip(rows, events, strict=True)]
        return len(activity_alerts.once_each(found))

    mine, again = key_added("k1", 0.1, key("new")), key_added("k2", 0.099, key("new"))
    assert told(mine, again) == 1
    assert told(mine, {**again, "initiatedBy": ad.by_user("eve@x.com")}) == 2
    assert told(mine, key_added("k3", 0.099, key("new", "AsymmetricX509Cert"))) == 2

    def unidentified(eid, name):
        e = app_given(eid, "Mail.Read", 0.1, name=name)
        props = e["targetResources"][0]["modifiedProperties"]
        gone = ("ServicePrincipal.ObjectID", "ServicePrincipal.AppId")
        e["targetResources"][0]["modifiedProperties"] = [p for p in props if p["displayName"] not in gone]
        return e

    assert told(app_given("g1", "Mail.Read", 0.1), app_given("g2", "Mail.Read", 0.1)) == 1
    assert told(unidentified("g1", "Zoom"), unidentified("g2", "Zoom")) == 2
    assert told(unidentified("g1", None), unidentified("g2", None)) == 2
