"""Admin activity: directory audit collector, federation check and the Admin activity report."""

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import pytest
import responses
from openpyxl import load_workbook

from officesentry import adminactivity, changes, events, store
from officesentry.collectors import admin_activity as collector
from officesentry.devices import parse_ts
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from tests import adminactivitydata as ad
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, V1, _metrics, _run

AUDITS = f"{V1}/auditLogs/directoryAudits"


@pytest.fixture
def factory():
    return lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)


def _events(db, run_id):
    return {e["_id"]: e for e in store.run_objects(db, run_id, "admin_event")}


def _window(db, run_id):
    return store.run_objects(db, run_id, "audit_window")[0]


def _report(db, tenant_id):
    report = data_reports.build(db, store.get_tenant(db, tenant_id), "admin-activity", datetime.now(UTC))
    return report, {s.title: s for s in report.sections}


def _rule(db, tenant_id):
    return {r.key: r for r in evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)))}[
        "domain_federation_changed"
    ]


def _profile(db, tenant_id, factory, p1=True):
    skus = (
        SKUS
        if p1
        else [
            {**s, "servicePlans": [p for p in s["servicePlans"] if not p["servicePlanName"].startswith("AAD_PREMIUM")]}
            for s in SKUS
        ]
    )
    responses.get(f"{V1}/organization", json={"value": [{"id": "org1", "displayName": "Alpha"}]})
    responses.get(f"{V1}/subscribedSkus", json={"value": skus})
    responses.get(f"{V1}/directory/subscriptions", json={"value": []})
    assert _run(db, tenant_id, "tenant_profile", factory)[1] == "succeeded"


# -- Collector ---------------------------------------------------------------------------


@responses.activate
def test_keeps_only_allowlisted_activities(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(AUDITS, json={"value": ad.DIRECTORY_AUDITS})
    run_id, status = _run(db, alpha, "admin_activity", factory)
    assert status == "succeeded"
    query = parse_qs(urlparse(responses.calls[0].request.url).query)
    since = datetime.strptime(query["$filter"][0].removeprefix("activityDateTime ge "), "%Y-%m-%dT%H:%M:%SZ")
    assert abs(since.replace(tzinfo=UTC) - (datetime.now(UTC) - timedelta(days=30))) < timedelta(minutes=5)

    events = _events(db, run_id)
    assert set(events) == {e["id"] for e in ad.KEPT}
    assert not any(e["id"] in events for e in ad.NOISE)  # incl. a role name under the wrong category
    m = _metrics(db, run_id)
    assert m["admin_activity.events"] == len(ad.KEPT)
    assert m["admin_activity.role_changes"] == 3  # the failed grant doesn't count
    assert m["admin_activity.ca_changes"] == 3
    assert m["admin_activity.app_credential_changes"] == 3


@responses.activate
def test_a_second_passing_mid_run_leaves_no_gap(db, two_tenants, factory, monkeypatch):
    """The collector and the history read one clock reading: a second ticking over between two readings
    used to leave a one-second "unread" gap at the start of the window and a partial run on a slow machine."""
    alpha, _ = two_tenants
    responses.get(AUDITS, json={"value": ad.DIRECTORY_AUDITS})
    start = datetime(2026, 10, 11, 12, 0, 0, 999000, tzinfo=UTC)
    readings = iter(range(1000))
    monkeypatch.setattr(events, "clock", lambda: start + timedelta(milliseconds=2 * next(readings)))
    assert _run(db, alpha, "admin_activity", factory)[1] == "succeeded"


@responses.activate
def test_events_are_normalised(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(AUDITS, json={"value": ad.DIRECTORY_AUDITS})
    run_id, _ = _run(db, alpha, "admin_activity", factory)
    e = _events(db, run_id)

    grant = e[ad.GLOBAL_ADMIN_GRANT["id"]]
    assert (grant["actor"], grant["actor_type"], grant["ip"]) == ("admin@x.com", "user", "203.0.113.40")
    assert (grant["kind"], grant["area"], grant["detail"], grant["targets"]) == (
        "role_grant",
        "Admin roles",
        "Global Administrator",
        ["bob@x.com"],
    )
    pim = e[ad.PIM_ELIGIBLE["id"]]
    assert (pim["detail"], pim["targets"]) == ("Exchange Administrator", ["ann@x.com"])
    assert e[ad.ROLE_REMOVED["id"]]["detail"] == "Global Administrator"  # from the old value

    secret = e[ad.SECRET_ADDED["id"]]
    assert secret["activity"] == "Update application – Certificates and secrets management"  # trailing space
    assert (secret["detail"], secret["credential_added"]) == ("Added certificate", True)
    assert (e[ad.SECRET_REMOVED["id"]]["detail"], e[ad.SECRET_REMOVED["id"]]["credential_added"]) == (
        "Removed secret",
        False,
    )
    sp = e[ad.SP_CREDENTIAL["id"]]
    assert (sp["actor"], sp["actor_type"], sp["ip"], sp["credential_added"]) == ("Contoso Automation", "app", "", True)

    ca = e[ad.CA_DISABLED["id"]]
    assert (ca["detail"], ca["ca_disabled"]) == ("On → Off", True)
    assert (e[ad.CA_ADDED["id"]]["detail"], e[ad.CA_ADDED["id"]]["ca_disabled"]) == ("On", False)
    assert e[ad.CONSENT["id"]]["detail"] == "Admin consent for everyone: Mail.Read User.Read"
    assert e[ad.CONSENT["id"]]["actor"] == "admin@x.com"  # UPN, not the "Azure ESTS Service" display name
    app_role = e[ad.APP_ROLE["id"]]
    assert (app_role["targets"], app_role["detail"]) == (["Mail Sync Pro"], "Mail.ReadWrite on Microsoft Graph")

    deleted = e[ad.USER_DELETED["id"]]
    assert len(deleted["targets"]) == adminactivity.MAX_TARGETS and deleted["more_targets"] == 2
    failed = e[ad.ROLE_GRANT_FAILED["id"]]
    assert (failed["result"], failed["reason"]) == ("failure", "Insufficient privileges")

    # The ids behind the names, which a rename or a new account with an old name leaves clear.
    assert (grant["actor_id"], grant["target_ids"]) == ("id-admin@x.com", ["t"])  # the role itself isn't a target
    assert len(deleted["target_ids"]) == len(deleted["targets"])
    assert sp["actor_id"] is None  # Microsoft gave none


@responses.activate
def test_follows_pages(db, two_tenants, factory):
    alpha, _ = two_tenants
    first, second = ad.DIRECTORY_AUDITS[:10], ad.DIRECTORY_AUDITS[10:]
    responses.get(AUDITS, json={"value": first, "@odata.nextLink": f"{AUDITS}?$skiptoken=page2"})
    responses.get(f"{AUDITS}?$skiptoken=page2", json={"value": second})
    run_id, status = _run(db, alpha, "admin_activity", factory)
    assert status == "succeeded"
    assert len(responses.calls) == 2
    assert set(_events(db, run_id)) == {e["id"] for e in ad.KEPT}
    window = _window(db, run_id)
    assert (window["read"], window["kept"], window["capped"]) == (len(ad.DIRECTORY_AUDITS), len(ad.KEPT), False)


@responses.activate
def test_page_budget_warns_instead_of_silently_truncating(db, two_tenants, factory, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(collector, "PAGE_BUDGET", 2)
    pages = [ad.DIRECTORY_AUDITS[i : i + 3] for i in range(0, len(ad.DIRECTORY_AUDITS), 3)]
    for i, page in enumerate(pages):
        url = AUDITS if i == 0 else f"{AUDITS}?$skiptoken={i}"
        body = {"value": page}
        if i + 1 < len(pages):
            body["@odata.nextLink"] = f"{AUDITS}?$skiptoken={i + 1}"
        responses.get(url, json=body)
    run_id, status = _run(db, alpha, "admin_activity", factory)
    assert status == "partial"
    assert len(responses.calls) == 2  # stops paging at the budget
    run = db.execute("SELECT error FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert "haven't been read yet" in run["error"] and "the next run carries on from there" in run["error"]
    window = _window(db, run_id)
    assert (window["read"], window["capped"]) == (6, True)
    assert window["oldest"] == ad.DIRECTORY_AUDITS[5]["activityDateTime"]
    _, sections = _report(db, alpha)
    assert "Part of the audit log hasn't been read yet" in sections["All admin changes"].intro


@responses.activate
def test_window_with_entra_p1(db, two_tenants, factory):
    alpha, _ = two_tenants
    _profile(db, alpha, factory, p1=True)
    responses.get(AUDITS, json={"value": ad.DIRECTORY_AUDITS})
    run_id, _ = _run(db, alpha, "admin_activity", factory)
    window = _window(db, run_id)
    assert (window["retention_days"], window["requested_days"]) == (30, 30)
    assert window["oldest"] == ad.DIRECTORY_AUDITS[-1]["activityDateTime"]
    assert window["newest"] == ad.DIRECTORY_AUDITS[0]["activityDateTime"]
    report, _ = _report(db, alpha)
    assert "in the last 30 days" in report.sections[0].intro and "P1" not in report.sections[0].intro


@responses.activate
def test_window_without_entra_p1(db, two_tenants, factory):
    alpha, _ = two_tenants
    _profile(db, alpha, factory, p1=False)
    recent = [e for e in ad.DIRECTORY_AUDITS if parse_ts(e["activityDateTime"]) > datetime.now(UTC) - timedelta(days=7)]
    responses.get(AUDITS, json={"value": recent})
    run_id, _ = _run(db, alpha, "admin_activity", factory)
    assert _window(db, run_id)["retention_days"] == 7
    _, sections = _report(db, alpha)
    assert (
        "the last 7 days (the tenant's audit log keeps only 7 days without Entra ID P1)"
        in sections["Changes to review"].intro
    )
    assert _rule(db, alpha).summary.endswith("in the last 7 days")


@responses.activate
def test_audit_log_forbidden_is_partial(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(
        AUDITS,
        status=403,
        json={
            "error": {
                "code": "Authorization_RequestDenied",
                "message": "Insufficient privileges to complete the operation.",
            }
        },
    )
    run_id, status = _run(db, alpha, "admin_activity", factory)
    assert status == "partial"
    assert _window(db, run_id)["available"] is False
    report, _ = _report(db, alpha)
    assert "couldn't be read" in report.unavailable and not report.sections
    rule = _rule(db, alpha)
    assert rule.status == "unavailable" and "couldn't be read" in rule.summary


# -- Federation check --------------------------------------------------------------------


def test_federation_change_fails_check(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    rule = _rule(db, alpha)
    assert rule.status == "fail" and rule.category == "Identity"
    assert [(f.severity, f.subject) for f in rule.findings] == [("high", "x.com")]
    assert "Set domain authentication by mallory@x.com" in rule.findings[0].detail


def test_failed_federation_change_passes(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    failed = {**ad.FEDERATION, "result": "failure"}
    monkeypatch.setattr(ad, "DIRECTORY_AUDITS", [failed if e is ad.FEDERATION else e for e in ad.DIRECTORY_AUDITS])
    seed_tenant(db, alpha)
    rule = _rule(db, alpha)
    assert rule.status == "pass" and rule.summary == "No domain federation changes in the last 30 days"


def test_federation_check_unavailable_without_data(db, two_tenants):
    _, bravo = two_tenants
    assert _rule(db, bravo).status == "unavailable"


# -- Report ------------------------------------------------------------------------------


def test_admin_activity_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report, sections = _report(db, alpha)
    assert list(sections) == ["Changes to review", "All admin changes", "Who made changes"]

    review = sections["Changes to review"]
    got = [(row[1], flag) for row, flag in zip(review.rows, review.flags, strict=True)]
    assert got[0] == ("Set domain authentication", "high")
    assert sorted(got[1:]) == sorted(
        [
            ("Consent to application", "medium"),
            ("Add app role assignment to service principal", "medium"),
            ("Add service principal credentials", "medium"),
            ("Update application – Certificates and secrets management", "medium"),
            ("Add member to role", "medium"),
            ("Add eligible member to role in PIM completed (permanent)", "medium"),
            ("Update conditional access policy", "medium"),
            ("Delete conditional access policy", "medium"),
        ]
    )
    assert not any("mallory@x.com" == row[3] for row in review.rows)  # the failed grant is left out
    mediums = [row[0] for row, flag in zip(review.rows, review.flags, strict=True) if flag == "medium"]
    assert mediums == sorted(mediums, reverse=True)  # newest first within a severity

    every = sections["All admin changes"]
    assert len(every.rows) == len(ad.KEPT)
    assert [r[0] for r in every.rows] == sorted((r[0] for r in every.rows), reverse=True)
    failed = next(r for r in every.rows if r[3] == "mallory@x.com" and r[2] == "Add member to role")
    assert failed[6] == "Failed: Insufficient privileges"
    row = dict(zip(every.columns, next(r for r in every.rows if r[2] == "Delete user"), strict=True))
    assert row["Target"].endswith("and 2 more") and row["Area"] == "Accounts"

    who = sections["Who made changes"]
    assert who.rows[0][:3] == ["admin@x.com", "User", 14]
    assert ["Contoso Automation", "App"] in [r[:2] for r in who.rows]
    assert report.sources[0][0] == "Admin activity"


def test_admin_activity_report_without_data(db, two_tenants):
    _, bravo = two_tenants
    report, _ = _report(db, bravo)
    assert report.unavailable and not report.sections


def test_admin_activity_page_and_xlsx(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    hostile = ad.event(
        "x1",
        "ApplicationManagement",
        "Consent to application",
        ad.ago(1),
        ad.by_user("ann@x.com"),
        [ad.target("ServicePrincipal", "<script>alert(1)</script>")],
    )
    monkeypatch.setattr(ad, "DIRECTORY_AUDITS", [hostile] + ad.DIRECTORY_AUDITS)
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/admin-activity")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Changes to review" in html and "Set domain authentication" in html
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html  # names from Microsoft are escaped
    resp = client.get(f"/tenants/{alpha}/data/admin-activity.xlsx")
    assert resp.status_code == 200
    wb = load_workbook(BytesIO(resp.data))
    assert wb.sheetnames == ["Summary", "Changes to review", "All admin changes", "Who made changes"]
    assert wb["Changes to review"]["A2"].value == "High"  # the flag column first, as on the page


# -- Powerful permissions approved for an app ----------------------------------------------


def _consent(scopes, everyone="True", app="0f0f0f0f-0000-4000-8000-00000000abcd"):
    return ad.event(
        "consent-x",
        "ApplicationManagement",
        "Consent to application",
        ad.ago(1),
        ad.by_user(ad.ADMIN),
        [
            ad.target(
                "ServicePrincipal",
                "Reporting tool",
                props=[
                    ad.prop("ConsentContext.IsAdminConsent", "True"),
                    ad.prop("ConsentContext.OnBehalfOfAll", everyone),
                    ad.prop(
                        "ConsentAction.Permissions",
                        f"[] => [[Id: x, ClientId: y, Scope: {scopes}, CreatedDateTime: ]]; ",
                    ),
                    ad.prop("TargetId.ServicePrincipalNames", app),
                ],
            )
        ],
    )


@pytest.mark.parametrize(
    ("scopes", "everyone", "severity"),
    [
        ("User.Read openid profile", "True", None),
        ("Mail.ReadWrite User.Read", "True", "medium"),
        ("Directory.ReadWrite.All Mail.Read", "True", "high"),
        ("Mail.ReadWrite", "False", "medium"),  # one person's own mail
        ("Calendars.Read", "False", None),
    ],
)
def test_powerful_permissions_for_the_whole_organisation_are_reviewed(scopes, everyone, severity):
    flag = adminactivity.review(adminactivity.normalise(_consent(scopes, everyone)))
    assert (flag and flag[0]) == severity


def test_an_app_role_is_reviewed_by_what_it_allows():
    assert adminactivity.review(adminactivity.normalise(ad.APP_ROLE))[0] == "medium"  # Mail.ReadWrite
    event = json.loads(json.dumps(ad.APP_ROLE).replace("Mail.ReadWrite", "RoleManagement.ReadWrite.Directory"))
    assert adminactivity.review(adminactivity.normalise(event))[0] == "high"


def test_office_sentrys_own_approval_is_not_a_change_to_review():
    ours = adminactivity.normalise(
        _consent("Sites.Read.All Directory.Read.All", app="AAAA0000-0000-4000-8000-000000000001")
    )
    assert ours["app_ids"] == ["aaaa0000-0000-4000-8000-000000000001"]
    assert adminactivity.review(ours)
    adminactivity.mark_own([ours], {"aaaa0000-0000-4000-8000-000000000001"})
    assert adminactivity.review(ours) is None


def test_a_long_list_of_permissions_names_the_powerful_ones_and_is_never_cut_mid_word():
    plain = [f"DeviceManagementServiceConfig{n}.ReadWrite.Everything" for n in range(9)]
    detail = adminactivity.normalise(_consent(" ".join([*plain, "Sites.ReadWrite.All", "Mail.ReadWrite"])))["detail"]
    assert detail.startswith("Admin consent for everyone: Mail.ReadWrite Sites.ReadWrite.All DeviceManagement")
    assert detail.endswith("Everything and 5 more") and len(detail) <= 300


def test_ids_go_with_the_names_beside_them():
    app = {"user": None, "app": {"displayName": "Sync", "appId": "app-1", "servicePrincipalId": "sp-1"}}
    targets = [ad.target("User", None, None, tid="no-name"), ad.target("User", None, "bob@x.com", tid="u2")]
    e = adminactivity.normalise(ad.event("x", "UserManagement", "Delete user", ad.ago(1), app, targets))
    assert (e["actor_id"], e["targets"], e["target_ids"]) == ("sp-1", ["bob@x.com"], ["u2"])

    props = [ad.prop("ServicePrincipal.DisplayName", "Mail Sync"), ad.prop("ServicePrincipal.ObjectID", "sp-9")]
    given = [ad.target("ServicePrincipal", "Microsoft Graph", props=props, tid="graph")]
    activity = "Add app role assignment to service principal"
    e = adminactivity.normalise(ad.event("y", "ApplicationManagement", activity, ad.ago(1), app, given))
    assert (e["targets"], e["target_ids"]) == (["Mail Sync"], ["sp-9"])  # who was given it, not what it opens

    odd = [{**ad.target("User", None, "cat@x.com"), "id": {"a": 1}}]
    e = adminactivity.normalise(ad.event("z", "UserManagement", "Delete user", ad.ago(1), ad.by_app("X"), odd))
    assert (e["actor_id"], e["target_ids"]) == (None, [None])


@pytest.mark.parametrize(
    ("scopes", "everyone", "severity"),
    [
        ("openid profile User.Read", True, None),
        ("Mail.ReadWrite User.Read", True, "medium"),
        ("User.Read Directory.ReadWrite.All", True, "high"),
        ("Mail.ReadWrite", False, "medium"),  # one person's own mail
        ("Calendars.Read", False, None),
    ],
)
def test_a_permission_given_without_the_consent_page_is_reviewed_like_one_given_on_it(scopes, everyone, severity):
    e = adminactivity.normalise(ad.delegated_grant(scopes, everyone, name="Night Script"))
    assert (e["targets"], e["target_ids"]) == (["Night Script"], ["sp-script"])  # not Microsoft Graph
    flag = adminactivity.review(e)
    assert (flag and flag[0]) == severity
    assert e["detail"].startswith("Admin consent for everyone: " if everyone else "For one person: ")


def _for_one(scopes, principal="", app="0f0f0f0f-0000-4000-8000-00000000abcd", **given):
    """An approval on the consent page that covers one person."""
    e = _consent(scopes, "False", app)
    for p in e["targetResources"][0]["modifiedProperties"]:
        if p["displayName"] == "ConsentAction.Permissions" and principal:
            p["newValue"] = p["newValue"].replace("Scope:", f"PrincipalId: {principal}, Scope:")
    return {**e, **given}


BOSS, ANN = "b0b0b0b0-0000-4000-8000-000000000001", "a0a0a0a0-0000-4000-8000-000000000002"


def _held_roles(db, tenant_id, *rows):
    for source, kind, objects in (
        ("admin_roles", "role_assignment", rows),
        ("users", "user", [(ANN, {"userPrincipalName": "ann@contoso.example"})]),
    ):
        run = db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, ?, 'succeeded', 'manual', ?, ?)",
            (tenant_id, source, ad.ago(0), ad.ago(0)),
        ).lastrowid
        store.add_objects(db, run, kind, list(objects))


@responses.activate
def test_an_approval_for_one_person_says_who_and_is_judged_by_what_they_can_do(db, two_tenants, factory):
    alpha, _ = two_tenants
    boss = {"principalId": BOSS, "userPrincipalName": "boss@contoso.example", "roleName": "Global Administrator"}
    _held_roles(db, alpha, ("r1", {**boss, "privileged": True, "assignment": "eligible"}))
    given = [
        _for_one("Calendars.Read", BOSS, id="a", activityDateTime=ad.ago(1)),
        _for_one("openid profile User.Read", BOSS, id="b", activityDateTime=ad.ago(2)),
        _for_one("Group.ReadWrite.All", BOSS, id="c", activityDateTime=ad.ago(3)),
        _for_one("Calendars.Read", ANN, id="d", activityDateTime=ad.ago(4)),
        _for_one("Mail.Read", ANN, id="e", activityDateTime=ad.ago(5)),
        ad.delegated_grant("Mail.Read", False, when=ad.ago(6)),
    ]
    responses.get(AUDITS, json={"value": given})
    _run(db, alpha, "admin_activity", factory)
    now = datetime.now(UTC)
    found, _ = adminactivity.from_history(db, alpha, now - timedelta(days=30), now)
    told = [(e["detail"], (adminactivity.review(e) or [None])[0]) for e in found]
    assert told == [
        ("Admin consent for boss@contoso.example: Calendars.Read", "medium"),
        ("Admin consent for boss@contoso.example: User.Read openid profile", None),
        ("Admin consent for boss@contoso.example: Group.ReadWrite.All", "high"),
        ("Admin consent for ann@contoso.example: Calendars.Read", None),
        ("Admin consent for ann@contoso.example: Mail.Read", "medium"),
        ("For one person: Mail.Read", "medium"),  # the log doesn't say who, so neither do we
    ]


def test_an_approval_for_whoever_gave_it_names_them():
    e = adminactivity.normalise(_for_one("Mail.Read"))
    assert e["detail"] == f"Admin consent for {ad.ADMIN}: Mail.Read" and e["for_id"]


def test_approvals_for_two_people_stay_apart():
    when = ad.ago(1)
    ones = [_for_one("Mail.Read", who, id=who, activityDateTime=when) for who in (ANN, BOSS)]
    unknown = [ad.delegated_grant(s, False, when=when) for s in ("Mail.Read", "Mail.Send")]
    assert len(adminactivity.actions([adminactivity.normalise(e) for e in ones + unknown])) == 4
    twice = [{**e, "id": e["id"] + n} for n in "xy" for e in ones[:1]]
    assert len(adminactivity.actions([adminactivity.normalise(e) for e in twice])) == 1


def test_office_sentrys_own_app_approved_for_one_person_is_judged_by_what_it_asks_for():
    asked, more = (adminactivity.normalise(_for_one(s, app=OURS)) for s in ("Sites.Read.All", "Mail.ReadWrite"))
    adminactivity.mark_own([asked, more], {OURS})
    assert [bool(adminactivity.review(e)) for e in (asked, more)] == [False, True]


def test_a_secret_added_as_an_app_is_made_is_reviewed():
    e = adminactivity.normalise(ad.APP_CREATED_WITH_SECRET)
    assert (e["kind"], e["targets"], e["detail"]) == ("app_credential", ["Night Script"], "Added secret")
    assert adminactivity.review(e)[0] == "medium"


OURS = "aaaa0000-0000-4000-8000-000000000001"


def _stated(event, app_id):
    return {**event, "additionalDetails": [{"key": "AppId", "value": app_id}]}


@pytest.mark.parametrize(
    "event",
    [
        _consent("Mail.Read", app=f"api://{OURS}"),
        _consent("Mail.Read", app=f"api://{OURS};0f0f0f0f-0000-4000-8000-00000000abcd"),
        _consent("Mail.Read", app=f"https://x.com/{OURS};{OURS}/x.com"),
        _stated(_consent("Mail.Read", app=OURS), "0f0f0f0f-0000-4000-8000-00000000abcd"),
        _consent("Sites.Read.All Mail.ReadWrite", app=OURS),  # ours, and more than it asks for
    ],
)
def test_only_office_sentrys_own_app_asking_for_what_it_needs_is_left_out(event):
    e = adminactivity.normalise(event)
    adminactivity.mark_own([e], {OURS})
    assert adminactivity.review(e)


def _app_role(app_id, given, name=None):
    props = [
        ad.prop("AppRole.Value", "Sites.Read.All"),
        ad.prop("ServicePrincipal.DisplayName", name),
        ad.prop("ServicePrincipal.ObjectID", given),
        ad.prop("ServicePrincipal.AppId", app_id),
    ]
    graph = ad.target("ServicePrincipal", "Microsoft Graph", props=props, tid="sp-graph")
    activity = "Add app role assignment to service principal"
    return ad.event(f"r-{given}", "ApplicationManagement", activity, ad.ago(1), ad.by_user(ad.ADMIN), [graph])


@pytest.mark.parametrize(
    "other",
    [
        _app_role(None, "sp-other"),  # what it opens is what ours opens too
        _app_role(None, None),
        _app_role(None, "sp-other", "Office Sentry"),
        _consent("Sites.Read.All", app=f"{OURS};0f0f0f0f-0000-4000-8000-00000000abcd"),
        {**_consent("Sites.Read.All", app="api://x"), "additionalDetails": 5},
        {
            **_consent("Sites.Read.All", app=OURS),
            "additionalDetails": [
                {"key": "AppId", "value": OURS},
                {"key": "AppId", "value": "0f0f0f0f-0000-4000-8000-00000000abcd"},
            ],
        },
    ],
)
def test_an_app_that_cant_be_told_from_ours_is_reviewed(other):
    ours = adminactivity.normalise(_app_role(OURS, "sp-ours"))
    other = adminactivity.normalise(other)
    adminactivity.mark_own([ours, other], {OURS})
    assert not adminactivity.review(ours) and adminactivity.review(other)
    assert "sp-graph" not in ours["target_ids"] + other["target_ids"]


def test_a_powerful_permission_is_known_however_its_written():
    for e in (ad.delegated_grant("mail.readwrite user.read"), _consent("MAIL.READWRITE", app="x")):
        found = adminactivity.normalise(e)
        assert found["broad"] == ["Mail.ReadWrite"] and adminactivity.review(found)


def test_a_permission_named_like_the_log_hides_nothing():
    """An app names its own permissions, and an arrow is allowed in one."""
    e = _consent("X.One", app="x")
    given = "[] => [[Id: 1, Scope: Mail.ReadWrite, C: ], [Id: 2, Scope: a=>b, C: ]]; "
    prop = next(
        p
        for t in e["targetResources"]
        for p in t["modifiedProperties"]
        if p["displayName"] == "ConsentAction.Permissions"
    )
    prop["newValue"] = f'"{given}"'
    found = adminactivity.normalise(e)
    assert found["detail"] == "Admin consent for everyone: Mail.ReadWrite a=>b" and adminactivity.review(found)


def test_office_sentrys_own_app_is_known_by_its_id():
    consent = adminactivity.normalise(_stated(_consent("Sites.Read.All", app="api://portal"), OURS.upper()))
    grants = [adminactivity.normalise(ad.delegated_grant("Sites.Read.All", to=to)) for to in ("t", "sp-other")]
    adminactivity.mark_own([*grants, consent], {OURS})  # its other events give only the ID it has in the directory
    assert [bool(adminactivity.review(e)) for e in (consent, *grants)] == [False, False, True]


@responses.activate
def test_history_kept_before_an_update_is_flagged_and_names_the_app(db, two_tenants, factory, monkeypatch):
    alpha, _ = two_tenants
    given = [
        ad.delegated_grant("Mail.ReadWrite", when=ad.ago(20)),
        ad.delegated_grant("Files.Read.All", to="sp-gone", when=ad.ago(21)),
        ad.APP_CREATED_WITH_SECRET,
    ]
    responses.get(AUDITS, json={"value": given})
    new = ("applicationmanagement", "create application - certificates and secrets management")
    with monkeypatch.context() as before:  # as an older version read it
        before.delitem(adminactivity.ACTIVITIES, new)
        run_id, status = _run(db, alpha, "admin_activity", factory)
    assert status == "succeeded" and len(_events(db, run_id)) == 2
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'app_consents', 'succeeded', 'manual', ?, ?)",
        (alpha, ad.ago(0), ad.ago(0)),
    ).lastrowid
    store.add_objects(db, run, "service_principal", [("sp-script", {"displayName": "Night Script"})])

    review = _report(db, alpha)[1]["Changes to review"]
    target, detail = review.columns.index("Target"), review.columns.index("Detail")
    assert [(r[target], str(r[detail])) for r in review.rows] == [
        ("Night Script", "Added secret"),
        ("Night Script", "Admin consent for everyone: Mail.ReadWrite"),
        ("Unnamed app", "Admin consent for everyone: Files.Read.All"),
    ]
    found = changes.audit_changes(db, alpha, ad.ago(7))
    assert [c.subject for c in found] == ["Night Script"]  # only what was done in the time asked for


# -- One row for each action -------------------------------------------------------------------------------------------

START = datetime.now(UTC) - timedelta(days=2)


def _at(seconds):
    return (START + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _person(name="sam@x.com", ip="203.0.113.5"):
    by = ad.by_user(name, ip)
    return {**by, "user": {**by["user"], "id": f"id-{name}"}}


def _given(n, permission, seconds, by=None, to="Payroll Sync", tid="sp-1", **more):
    given = [
        ad.prop("AppRole.Value", permission),
        ad.prop("ServicePrincipal.DisplayName", to),
        ad.prop("ServicePrincipal.ObjectID", tid),
    ]
    on = [ad.target("ServicePrincipal", "Microsoft Graph", props=given, tid="sp-graph")]
    activity = "Add app role assignment to service principal"
    return ad.event(f"role{n}", "ApplicationManagement", activity, _at(seconds), by or _person(), on, **more)


def _role(n, role, seconds, by=None, to="bob@x.com"):
    on = [ad.target("User", None, to, [ad.prop("Role.DisplayName", role)], tid=f"id-{to}")]
    return ad.event(f"admin{n}", "RoleManagement", "Add member to role", _at(seconds), by or _person(), on)


def _credential(n, seconds, new, old, by=None, app_id="", tid="app-object"):
    keys = lambda ks: json.dumps([f"[KeyIdentifier={k},KeyType={t},KeyUsage=Verify]" for k, t in ks])  # noqa: E731
    on = [
        ad.target("Application", "Backup", props=[ad.prop("KeyDescription", keys(new), keys(old), raw=True)], tid=tid)
    ]
    activity = "Update application – Certificates and secrets management "
    made = ad.event(f"cred{n}", "ApplicationManagement", activity, _at(seconds), by or _person(), on)
    return {**made, "additionalDetails": [{"key": "AppId", "value": app_id}]}


def _actions(*events):
    return adminactivity.actions([adminactivity.normalise(e) for e in events])


def test_approving_an_app_is_one_action_with_every_permission_the_powerful_ones_first():
    consent = _consent("User.Read openid")
    consent = {**consent, "activityDateTime": _at(3), "initiatedBy": _person()}
    consent["targetResources"][0] |= {"id": "sp-1", "displayName": "Payroll Sync"}
    [a] = _actions(
        _given(1, "User.Read.All", 0),
        _given(2, "RoleManagement.ReadWrite.Directory", 1),
        consent,
        _given(3, "Mail.ReadWrite", 60),
    )
    assert (a.activity, a.actor, a.targets) == ("Consent to application", "sam@x.com", "Payroll Sync")
    assert a.review[0] == "high" and len(a.flagged) == 2
    assert a.parts == [
        "RoleManagement.ReadWrite.Directory on Microsoft Graph",
        "Mail.ReadWrite on Microsoft Graph",
        "User.Read",
        "User.Read.All on Microsoft Graph",
        "openid",
    ]
    # The one that makes it serious is named, not the first by name.
    assert a.detail == "Admin consent for everyone: 5 permissions, including RoleManagement.ReadWrite.Directory"


@pytest.mark.parametrize(
    "other",
    [
        _given(2, "Mail.Send", 61),  # later
        _given(2, "Mail.Send", 1, by=_person("eve@x.com")),  # somebody else
        _given(2, "Mail.Send", 1, by=_person(ip="198.51.100.7")),  # from somewhere else
        _given(2, "Mail.Send", 1, tid="sp-2"),  # another app of the same name
        _given(2, "Mail.Send", 1, result="failure"),
        _role(2, "Global Administrator", 1),
    ],
)
def test_what_differs_stays_a_row_of_its_own(other):
    assert len(_actions(_given(1, "Mail.Read", 0), other)) == 2


def test_changes_nobody_is_named_for_are_never_put_together():
    nobody = {"user": None, "app": None}
    assert len(_actions(_given(1, "Mail.Read", 0, by=nobody), _given(2, "Mail.Send", 1, by=nobody))) == 2


def test_a_quiet_event_doesnt_hide_a_serious_one_beside_it():
    a, b = _actions(_role(1, "Directory Readers", 0), _role(2, "Global Administrator", 30), _role(3, "X", 90))[::-1]
    assert a.detail == "2 roles, including Global Administrator" and a.parts[0] == "Global Administrator"
    assert b.detail == "X"
    [two] = _actions(_credential(1, 0, [("k1", "Password")], []), _credential(2, 5, [("k2", "Password")], []))
    assert two.detail == "Added secret; Added secret"


@pytest.mark.parametrize(
    ("app_id", "says"),
    [
        ("5e000000-0000-4000-8000-00000000000a", "Renewed its own certificate, and removed the old one"),
        ("5e000000-0000-4000-8000-00000000000b", "Added certificate, Removed certificate"),  # by one app to another
    ],
)
@responses.activate
def test_an_app_renewing_its_own_certificate_says_so_and_stays_on_the_list(db, two_tenants, factory, app_id, says):
    alpha, _ = two_tenants
    me = {"user": None, "app": {"displayName": "Backup", "appId": None, "servicePrincipalId": "sp-self"}}
    old, new = ("k1", "AsymmetricX509Cert"), ("k2", "AsymmetricX509Cert")
    log = [
        _credential(1, 0, [old, new], [old], by=me, app_id=app_id),
        _credential(2, 9, [new], [old, new], by=me, app_id=app_id),
    ]
    responses.get(AUDITS, json={"value": log})
    _run(db, alpha, "admin_activity", factory)
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'app_consents', 'succeeded', 'manual', ?, ?)",
        (alpha, ad.ago(0), ad.ago(0)),
    ).lastrowid
    store.add_objects(
        db,
        run,
        "service_principal",
        [("sp-self", {"displayName": "Backup", "appId": "5e000000-0000-4000-8000-00000000000a"})],
    )
    [row] = _report(db, alpha)[1]["Changes to review"].rows
    assert str(row[4]) == says


@responses.activate
def test_the_report_counts_actions(db, two_tenants, factory):
    alpha, _ = two_tenants
    log = [_given(n, p, n) for n, p in enumerate(("Mail.Read", "Mail.Send", "User.Read.All"))] + [
        _role(1, "Global Administrator", 5),
        ad.PASSWORD_RESET,
    ]
    responses.get(AUDITS, json={"value": log})
    _run(db, alpha, "admin_activity", factory)
    report, sections = _report(db, alpha)
    review, every, who = (sections[t] for t in ("Changes to review", "All admin changes", "Who made changes"))
    assert (len(review.rows), len(every.rows)) == (2, 3)
    assert {r[0]: r[2] for r in who.rows} == {"sam@x.com": 2, ad.ADMIN: 1}
    assert [t.value for t in report.tiles] == [2, 3, 2]
    assert [c.subject for c in changes.audit_changes(db, alpha, ad.ago(5))] == ["Payroll Sync", "bob@x.com"]
    only = data_reports.build(
        db, store.get_tenant(db, alpha), "admin-activity", datetime.now(UTC), only="changes-to-review"
    )
    assert (len(only.sections[0].rows), only.sections[1].unmade, only.sections[2].unmade) == (2, 3, 2)
