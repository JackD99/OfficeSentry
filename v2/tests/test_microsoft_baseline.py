"""Microsoft's security baseline: what's collected for it, how each setting is judged, and that nothing unread is ever
shown as met: on a client's page, in every download, in the API and over all the clients."""

import csv
import io
from datetime import UTC, datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, store
from officesentry.reports import baseline_across, baseline_readings, scheme_export, schemes
from officesentry.reports.data_reports import everything
from officesentry.reports.schemes import FAIL, NOTHING_HERE, PARTLY, PASS, UNKNOWN
from officesentry.reports.schemes_microsoft_baseline import BASELINE, KEY
from tests import baselinedata as bsd
from tests import graphdata as gd
from tests.changed import Changed, each
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

NOW = datetime.now(UTC)
C = "microsoft_baseline"
STATUS, CA = (C, "baseline_status"), ("conditional_access", "ca_policy")
DEFAULTS = ("conditional_access", "security_defaults")
DENIED = (403, {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}})
ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
NO_INTUNE = [{**SKUS[0], "servicePlans": [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}]}]


def tenant(db, tid):
    return store.get_tenant(db, tid)


def assess(db, tid, **kw):
    return schemes.assess(db, tenant(db, tid), KEY, **kw)


def judged(db, tid, edits=None) -> dict[str, schemes.ControlResult]:
    snap = Changed(db, tenant(db, tid), edits or {})
    return schemes.settings(snap, NOW, BASELINE)


def reading(db, tid, key, edits=None) -> schemes.Reading:
    return BASELINE.control[key].reads(Changed(db, tenant(db, tid), edits or {}), NOW)


def rows(*found):
    return lambda _rows: [dict(r) for r in found]


def policy(id_="new", **changes) -> dict:
    """A stored policy asking everyone for MFA everywhere, with something changed."""
    out = {**gd.CA_MFA_ALL, "_id": id_, "displayName": "New policy", **changes}
    out["conditions"] = {
        **gd.CA_MFA_ALL["conditions"],
        "users": {"includeUsers": ["All"]},
        **changes.get("conditions", {}),
    }
    return out


def test_every_setting_on_microsofts_list_is_judged_or_listed_as_not_read():
    """Microsoft's page had 47 rows on the day it was read, one of them twice."""
    assert len(BASELINE.controls) == 16 and len(BASELINE.unread) == 30
    titles = [c.title for c in BASELINE.controls] + [s.title for s in BASELINE.unread]
    assert len(set(titles)) == 46
    assert all(s.why and s.where and s.area for s in BASELINE.unread)
    by_area = [sum(s.area == t.title for s in BASELINE.unread) for t in BASELINE.themes]
    assert [len(t.controls) for t in BASELINE.themes] == [12, 1, 3] and by_area == [10, 11, 3]
    assert "25 December 2026" in BASELINE.version


# -- Collecting ------------------------------------------------------------------------------------


def test_collects_what_nothing_else_reads(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert store.latest_run(db, alpha, C)["status"] == "succeeded"
    snap = Changed(db, tenant(db, alpha), {})
    assert set(snap.objects(*STATUS)[0].values()) >= {"read"}
    (default,) = snap.objects(C, "app_management_policy")
    assert default["isEnabled"] and default["applications"]["multiTenant"]["state"] == "enabled"
    assert set(default["servicePrincipals"]["additions"]) == {"passwordAddition", "symmetricKeyAddition"}
    notices = {n["platform"]: (n["assigned"], n["everyone"]) for n in snap.objects(C, "enrolment_notice")}
    assert notices == {"ios": (True, True), "windows": (True, False)}
    assert {p["type"] for p in snap.objects(C, "intune_approval_policy")} == {"app", "script"}


@pytest.mark.parametrize(
    ("answer", "run", "state"), [(DENIED, "succeeded", "unavailable"), (ERROR, "partial", "failed")]
)
def test_a_part_microsoft_doesnt_answer_is_not_read_and_the_rest_still_is(db, two_tenants, answer, run, state):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, baseline_kw={"status": {bsd.DEFAULT_URL: answer}})
    assert store.latest_run(db, alpha, C)["status"] == run
    found = judged(db, alpha)
    status = Changed(db, tenant(db, alpha), {}).objects(*STATUS)[0]
    assert (status["apps"], status["approvals"]) == (state, "read")
    for key in ("app_passwords", "multi_tenant_apps"):
        assert found[key].verdict == UNKNOWN and found[key].reason
    assert found["intune_second_admin"].verdict == PARTLY


def test_without_intune_its_settings_dont_apply(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=NO_INTUNE)
    r = assess(db, alpha)
    absent = {c.control.key for c in r.nothing_here}
    assert {"intune_mfa", "intune_second_admin", "enrolment_notices", "compliance_policy_required"} <= absent
    assert not absent & set(r.by_key) and len(r.controls) + len(absent) == 16


def test_nothing_collected_is_never_met(db, two_tenants):
    alpha, _ = two_tenants
    r = assess(db, alpha)
    assert {c.verdict for c in r.controls} == {UNKNOWN}
    assert r.headline.label == "Not read yet" and r.headline.tone != "ok"


def test_taking_away_any_one_collection_never_makes_a_setting_met(db, two_tenants):
    """The rule the whole page rests on: with less read, no setting looks better."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    before = {k: c.verdict for k, c in judged(db, alpha).items()}
    assert set(before.values()) == {PASS, PARTLY, FAIL, NOTHING_HERE}

    class Without(Changed):
        gone = ""

        def objects(self, collector, kind):
            return None if collector == self.gone else super().objects(collector, kind)

    collectors = {"conditional_access", "admin_roles", "users", "app_consents", "tenant_policies", "mailboxes", C}
    for name in collectors | {"mfa_registration", "devices", "intune_policies", "intune_roles", "legacy_signins"}:
        snap = Without(db, tenant(db, alpha), {})
        snap.gone = name
        after = schemes.settings(snap, NOW, BASELINE)
        better = [k for k, c in after.items() if c.verdict == PASS and before[k] != PASS]
        assert not better, (name, better)
        if name in collectors:
            assert any(c.verdict == UNKNOWN for c in after.values()), name


def test_damaged_data_is_not_read(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    found = judged(db, alpha, {(C, "app_management_policy"): rows({"isEnabled": True, "applications": "odd"})})
    assert found["app_passwords"].verdict == UNKNOWN and "couldn't be understood" in found["app_passwords"].reason


# -- Judging ---------------------------------------------------------------------------------------


def test_admins_need_a_phishing_resistant_sign_in(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    key = "admin_phishing_resistant"
    strong = {
        "operator": "OR",
        "builtInControls": [],
        "authenticationStrength": {"id": "s", "allowedCombinations": ["fido2", "windowsHelloForBusiness"]},
    }
    plain = reading(db, alpha, key)
    assert plain.state == FAIL and "ann@x.com (Authenticator app)" in plain.reach.names
    on = {CA: rows(policy(grantControls=strong))}
    assert reading(db, alpha, key, on).state == PASS
    portals = {"applications": {"includeApplications": ["MicrosoftAdminPortals"]}}
    assert reading(db, alpha, key, {CA: rows(policy(grantControls=strong, conditions=portals))}).state == PASS
    trying = policy(grantControls=strong, state="enabledForReportingButNotEnforced")
    assert reading(db, alpha, key, {CA: rows(trying)}).state == FAIL
    # Another way past it, places it leaves out, and somebody it leaves out: each is Partly at best.
    either = {**strong, "builtInControls": ["compliantDevice"]}
    assert reading(db, alpha, key, {CA: rows(policy(grantControls=either))}).state == FAIL
    away = {"locations": {"includeLocations": ["All"], "excludeLocations": ["AllTrusted"]}}
    loose = reading(db, alpha, key, {CA: rows(policy(grantControls=strong, conditions=away))})
    assert loose.state == PARTLY and "places it leaves out" in loose.gaps[0]
    without = {"users": {"includeUsers": ["All"], "excludeUsers": ["u1"]}}
    some = reading(db, alpha, key, {CA: rows(policy(grantControls=strong, conditions=without))})
    assert some.state == PARTLY and some.missed.names == ("ann@x.com",) and "ann" not in " ".join(some.gaps)
    assert reading(db, alpha, key, {DEFAULTS: rows({"_id": "d", "isEnabled": True})}).state == FAIL


def test_old_sign_ins(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    key, block = "legacy_auth", {**gd.CA_BLOCK_LEGACY, "_id": "ca2"}
    open_ = reading(db, alpha, key)
    assert open_.state == FAIL and open_.reach.names == ("info@x.com (Authenticated SMTP)",)
    assert reading(db, alpha, key, {CA: rows(block)}).state == PASS
    half = {**block, "conditions": {**block["conditions"], "clientAppTypes": ["other"]}}
    assert reading(db, alpha, key, {CA: rows(half)}).state == FAIL
    assert reading(db, alpha, key, {DEFAULTS: rows({"_id": "d", "isEnabled": True})}).state == PASS
    blind = {("legacy_signins", "legacy_signin"): rows(), ("legacy_signins", "legacy_signin_status"): rows()}
    assert "isn't known" in reading(db, alpha, key, blind).reach.said


def test_what_apps_may_add(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, baseline_kw={"policies": []})
    kind = (C, "app_management_policy")
    assert {reading(db, alpha, k).state for k in ("app_passwords", "multi_tenant_apps")} == {PASS}
    assert reading(db, alpha, "app_passwords").reach.names == ("Current connector (runs out 1 Jan 2099)",)
    off = {kind: each("default", isEnabled=False)}
    assert reading(db, alpha, "multi_tenant_apps", off).reach.names == ("Current connector",)
    unsaid = {
        ("app_consents", "application"): lambda had: [{k: v for k, v in a.items() if k != "audience"} for a in had]
    }
    assert "isn't known yet" in reading(db, alpha, "multi_tenant_apps", unsaid).reach.said
    assert {reading(db, alpha, k, off).state for k in ("app_passwords", "multi_tenant_apps")} == {FAIL}
    unsaid = {kind: each("default", isEnabled=None)}
    assert reading(db, alpha, "app_passwords", unsaid).state == UNKNOWN

    def later(found):
        for r in found[0]["applications"]["additions"].values():
            r["since"] = "2026-01-01T00:00:00Z"

    def tried(found):
        for side in ("applications", "servicePrincipals"):
            for r in found[0][side]["additions"].values():
                r["state"] = "audit"

    assert reading(db, alpha, "app_passwords", {kind: later}).state == PARTLY
    assert reading(db, alpha, "app_passwords", {kind: tried}).state == FAIL
    lets = {"_id": "x", "name": "Scanners", "isEnabled": True, "multiTenant": None}
    lets["additions"] = {"passwordAddition": {"state": "disabled", "since": None, "exempt": False}}
    let_past = reading(db, alpha, "app_passwords", {(C, "app_management_exception"): rows(lets)})
    assert let_past.state == PARTLY and '"Scanners" lets' in let_past.gaps[0]


def test_who_can_approve_apps(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    kind = ("tenant_policies", "authorization_policy")

    def may(*policies):
        return {kind: lambda found: [{**found[0], "permissionGrantPolicies": list(policies)}]}

    prefix = "ManagePermissionGrantsForSelf."
    open_ = reading(db, alpha, "user_consent", may(prefix + "microsoft-user-default-legacy"))
    assert open_.state == FAIL and open_.reach.names == ("Mail Sync Pro",)
    assert reading(db, alpha, "user_consent", may()).state == PASS
    for limited in ("microsoft-user-default-low", "microsoft-user-default-recommended", "our-own"):
        some = reading(db, alpha, "user_consent", may(prefix + limited))
        assert some.state == PARTLY and some.gaps, limited


def test_exchange_web_services_and_old_sharepoint_sign_ins(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    kind = ("mailboxes", "mail_settings")

    def ews(**values):
        return {kind: lambda found: [{**found[0], **values}]}

    assert reading(db, alpha, "ews_off", ews(EwsEnabled=False)).state == PASS
    assert reading(db, alpha, "ews_off", ews(EwsEnabled=None)).state == FAIL
    assert reading(db, alpha, "ews_off", ews(EwsEnabled=True, EwsAllowedAppIDs=None)).state == FAIL
    assert reading(db, alpha, "ews_off", ews(EwsEnabled=True, EwsAllowedAppIDs=["a1"])).state == PARTLY
    unasked = {kind: lambda found: [{k: v for k, v in found[0].items() if k != "EwsEnabled"}]}
    assert reading(db, alpha, "ews_off", unasked).state == UNKNOWN
    for value, state in ((True, FAIL), (False, PASS), (None, UNKNOWN)):
        edit = {(C, "sharepoint_sign_in"): each("sharepoint", legacy=value)}
        assert reading(db, alpha, "sharepoint_legacy_auth", edit).state == state


def test_intune_admins(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert reading(db, alpha, "intune_mfa").state == PASS
    # Without knowing who holds Intune's own roles it can't be all of them.
    unread = {("intune_roles", "intune_role_status"): rows({"_id": "status", "state": "waiting"})}
    partly = reading(db, alpha, "intune_mfa", unread)
    assert partly.state == PARTLY and "wasn't read" in partly.gaps[-1]
    device = policy(grantControls={"operator": "OR", "builtInControls": ["compliantDevice"]})
    assert reading(db, alpha, "intune_compliant_device", {CA: rows(device)}).state == PASS
    either = policy(grantControls={"operator": "OR", "builtInControls": ["compliantDevice", "mfa"]})
    assert reading(db, alpha, "intune_compliant_device", {CA: rows(either)}).state == FAIL
    # A group that holds an admin role and couldn't be opened leaves the question open.
    closed = {
        ("admin_roles", "role_assignment"): lambda found: [
            *found,
            {"_id": "g", "roleName": "Global Administrator", "principalType": "group", "principalId": "g9"},
        ]
    }
    assert reading(db, alpha, "intune_mfa", closed).state == UNKNOWN


def test_second_admin_and_notices(db, two_tenants):
    alpha, _ = two_tenants
    kinds = ("app", "script", "role", "deviceAction")
    seed_tenant(
        db,
        alpha,
        baseline_kw={"approvals": [bsd.approval(k, k) for k in kinds]},
        autopilot_kw={"notices": [bsd.notice("n1")], "assignments": {"n1": [bsd.given()]}},
    )
    assert reading(db, alpha, "intune_second_admin").state == PASS
    assert reading(db, alpha, "enrolment_notices").state == PASS
    kind = (C, "intune_approval_policy")
    nobody = {kind: each("role", approvers=0)}
    assert reading(db, alpha, "intune_second_admin", nobody).state == PARTLY
    assert reading(db, alpha, "intune_second_admin", {kind: rows()}).state == FAIL
    some = {(C, "enrolment_notice"): each("n1", everyone=False)}
    assert reading(db, alpha, "enrolment_notices", some).state == PARTLY
    assert reading(db, alpha, "enrolment_notices", {(C, "enrolment_notice"): rows()}).state == FAIL


def test_enrolling_and_power_platform(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    enrol = {"applications": {"includeApplications": [baseline_readings.ENROLMENT_APP]}}
    assert reading(db, alpha, "enrolment_mfa", {CA: rows(policy(conditions=enrol))}).state == PASS
    left_out = {
        "applications": {"includeApplications": ["All"], "excludeApplications": [baseline_readings.ENROLMENT_APP]}
    }
    assert reading(db, alpha, "enrolment_mfa", {CA: rows(policy(conditions=left_out))}).state == FAIL
    assert reading(db, alpha, "power_platform_mfa", {CA: rows(policy(conditions=enrol))}).state == FAIL
    portals = {"applications": {"includeApplications": ["MicrosoftAdminPortals"]}}
    assert reading(db, alpha, "power_platform_mfa", {CA: rows(policy(conditions=portals))}).state == PARTLY


def test_apps_that_reach_every_mailbox(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    key, kind = "exchange_app_access", ("app_consents", "app_permission")
    apps = ("app_consents", "service_principal")
    found = reading(db, alpha, key)
    assert found.state == FAIL and found.reach.names == ("Mail Sync Pro (Mail.Read)",)
    assert reading(db, alpha, key, {kind: rows()}).state == PASS
    unread = {kind: rows(), apps: each("sp-zoom", permissionsUnread=True)}
    assert reading(db, alpha, key, unread).state == PARTLY
    ours = {
        kind: rows({"_id": "p", "clientId": "sp-ours", "permission": "MailboxSettings.Read"}),
        apps: lambda had: [*had, {"_id": "sp-ours", "appId": gd.OUR_APP, "displayName": "Office Sentry"}],
    }
    own = reading(db, alpha, key, ours)
    assert own.state == PARTLY and "Office Sentry's own app" in own.gaps[0]


def test_meeting_rooms(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    key = "rooms_compliant_device"
    assert reading(db, alpha, key).state == NOTHING_HERE
    room = {"_id": "r1", "userPrincipalName": "room@x.com", "accountEnabled": True, "skuIds": ["sku-room"]}
    here = {
        ("users", "user"): lambda had: [*had, room],
        ("tenant_profile", "subscribed_sku"): lambda had: [
            *had,
            {"_id": "s", "skuId": "sku-room", "skuPartNumber": "Microsoft_Teams_Rooms_Pro"},
        ],
    }
    found = reading(db, alpha, key, here)
    assert found.state == FAIL and found.reach.names == ("room@x.com",)
    device = policy(grantControls={"operator": "OR", "builtInControls": ["compliantDevice"]})
    assert reading(db, alpha, key, {**here, CA: rows(device)}).state == PASS


# -- What people see -------------------------------------------------------------------------------


def _page(client, tid, ext=""):
    return client.get(f"/tenants/{tid}/evidence/{KEY}{ext}")


def test_the_page_says_what_wasnt_read_and_who_is_affected(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "sam", all_tenants=True)
    login(client, "sam")
    html = _page(client, alpha).get_data(as_text=True)
    assert "30 more can&#39;t be read by Office Sentry" in html
    assert "Settings not read" in html and "Office macros are locked down" in html
    assert "info@x.com (Authenticated SMTP)" in html and "Who would be affected" in html
    assert ">Not met<" in html and ">Fail<" not in html and "Passes" not in html
    assert f"/tenants/{alpha}/evidence/{KEY}" in client.get(f"/tenants/{alpha}/evidence").get_data(as_text=True)


def test_every_download_lists_all_46_settings(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "sam", all_tenants=True)
    login(client, "sam")
    found = list(csv.reader(io.StringIO(_page(client, alpha, ".csv").get_data(as_text=True).lstrip("\ufeff"))))
    assert found[0] == scheme_export.SETTING_COLUMNS and len(found) == 47
    results = [r[2] for r in found[1:]]
    r = assess(db, alpha)
    assert results.count("Met") == r.counts[PASS] and results.count("Not read") == 30 + r.counts[UNKNOWN]
    assert results.count("Doesn't apply") == len(r.nothing_here)
    sheet = load_workbook(BytesIO(_page(client, alpha, ".xlsx").data))["Settings"]
    assert sum(1 for row in sheet.iter_rows(min_row=2, values_only=True) if row[1]) >= 46
    text = _page(client, alpha, ".txt").get_data(as_text=True)
    for s in BASELINE.unread:
        assert s.title in text
    assert "SETTINGS NOT READ" in text and _page(client, alpha, ".docx").status_code == 200
    pdf = _page(client, alpha, ".pdf")
    assert pdf.status_code == 200


def test_names_only_for_who_opens_the_report_they_come_from(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    r = assess(db, alpha)
    assert not any(c.people for c in r.controls)  # an auditor's link, the API and anything else that doesn't say
    everyone = assess(db, alpha, opens=everything)
    assert everyone.by_key["legacy_auth"].reach.names
    some = assess(db, alpha, opens=lambda key: key == "apps")
    assert some.by_key["legacy_auth"].reach is None and some.by_key["app_passwords"].reach
    # A client's own person, whose portal shows the baseline and only the apps report.
    choice = client_portal.Choice(frozenset(), frozenset({"apps"}), frozenset({KEY}))
    client_portal.save(db, choice, "sam", alpha)
    make_user(db, "carl", role="client", tenants=[alpha])
    login(client, "carl")
    for ext in ("", ".csv"):
        said = _page(client, alpha, ext).get_data(as_text=True)
        assert "Old sign-ins are blocked" in said and "Current connector" in said
        assert "info@x.com (Authenticated SMTP)" not in said and "ann@x.com" not in said
    assert _page(client, beta).status_code == 404


# -- Every client ----------------------------------------------------------------------------------


def test_every_client_compared(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "sam", all_tenants=True)
    login(client, "sam")
    html = client.get("/across/microsoft-baseline").get_data(as_text=True)
    assert "Alpha" in html and "Not collected yet" in html and "Setting by setting" in html
    counts = assess(db, alpha).counts
    row = next(r for r in baseline_across.build(db, db.execute("SELECT * FROM tenants").fetchall()).rows if r.settings)
    assert [row.count(s) for s in (PASS, PARTLY, FAIL, UNKNOWN)] == [counts[s] for s in (PASS, PARTLY, FAIL, UNKNOWN)]
    one = client.get("/across/microsoft-baseline?setting=legacy_auth&show=not-met").get_data(as_text=True)
    assert "#control-legacy_auth" in one and "info@x.com" not in one
    none = client.get("/across/microsoft-baseline?setting=legacy_auth&show=met").get_data(as_text=True)
    assert "No clients here" in none
    assert client.get("/across/microsoft-baseline?setting=nope").status_code == 200
    book = load_workbook(BytesIO(client.get("/across/microsoft-baseline.xlsx").data))
    assert "Not read" in book.sheetnames and "Settings" in book.sheetnames


def test_only_clients_somebody_is_given(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "bea", role="analyst", tenants=[beta])
    login(client, "bea")
    assert _page(client, alpha).status_code == 404
    resp = client.get("/across/microsoft-baseline")
    assert resp.status_code in (200, 403) and "Alpha" not in resp.get_data(as_text=True)


def test_stored_rows_match_the_live_ones(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    clients = [tenant(db, alpha)]
    first = baseline_across.build(db, clients)
    assert db.execute("SELECT 1 FROM summary_cache WHERE kind = 'baseline'").fetchone()
    assert baseline_across.build(db, clients) == first == baseline_across.build(db, clients, datetime.now(UTC))
