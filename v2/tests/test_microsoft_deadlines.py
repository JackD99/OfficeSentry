"""Microsoft deadlines: what each dated change finds at a client, and that data that couldn't be read is never shown
as nothing affected. Microsoft is simulated at the HTTP level (``tests.seed``, ``tests.deadlinesdata``)."""

import copy
import io
import zipfile
from datetime import UTC, date, datetime

import pytest

from officesentry import deadlines, delivery, devices, phone_codes, report_access, store
from officesentry.reports import data_reports, month_changes, rollups, views
from officesentry.reports import microsoft_deadlines as page
from officesentry.snapshot import TenantSnapshot
from tests import deadlinesdata as dld
from tests import devicedata as dd
from tests import graphdata as gd
from tests import groupdata as grp
from tests import hybriddata as hd
from tests import licencedata as ld
from tests import sharepoint_data as sd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_auth_methods import _reg, _user
from tests.test_collectors import SKUS
from tests.test_mail_access import _row, _schedule
from tests.test_people_and_leavers import reader

NOW = datetime(2026, 12, 23, 9, tzinfo=UTC)
ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
NO_P1 = [{**SKUS[0], "servicePlans": [{"servicePlanName": "EXCHANGE_S_STANDARD", "provisioningStatus": "Success"}]}]


def _check(db, tenant_id, now=NOW) -> dict[str, deadlines.Match]:
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    return {r.deadline.key: r.match for r in deadlines.check(snap, now)}


def _report(db, tenant_id, now=NOW, opens=None):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "microsoft-deadlines", now, opens=opens)


def _table(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _exchange(org=None, transport=None, cas=None, **more):
    data = copy.deepcopy(gd.EXCHANGE)
    if org is not None:
        data["Get-OrganizationConfig"] = org if callable(org) else [{"AuditDisabled": False, **org}]
    if transport is not None:
        data["Get-TransportConfig"] = [{"SmtpClientAuthenticationDisabled": transport}]
    if cas is not None:
        data["Get-CASMailbox"] = [
            {
                "ExternalDirectoryObjectId": uid,
                "PrimarySmtpAddress": address,
                "SmtpClientAuthenticationDisabled": off,
            }
            for (uid, address), off in zip((("u1", "ann@x.com"), ("u7", "info@x.com")), cas, strict=True)
        ]
    return {**data, **more}


def _names(match) -> list[str]:
    return [r.name for r in match.rows]


# -- Each deadline ------------------------------------------------------------------------------------------


def test_groups_on_the_old_memberof_rule(db, two_tenants):
    alpha, beta = two_tenants
    groups = [*grp.GROUPS, dld.member_of_group("mo1", "All sales"), dld.member_of_group("mo2", "All support")]
    seed_tenant(db, alpha, groups=groups, deadlines_kw={"priority": {"mo1": None, "mo2": "Standard"}})
    # The replacement's rule looks the same, so without its priority nobody can say which one a group is on.
    found = _check(db, alpha)["member-of"]
    assert found.state == deadlines.CHECK and _names(found) == ["All sales"]

    seed_tenant(db, alpha, groups=groups, deadlines_kw={"priority": {"mo1": "High", "mo2": "Standard"}})
    found = _check(db, alpha)["member-of"]
    assert (found.state, found.summary, _names(found)) == (deadlines.AFFECTED, "1 group", ["All sales"])

    seed_tenant(db, beta, groups=groups, deadlines_kw={"status": {dld.PRIORITY_URL: ERROR}})
    found = _check(db, beta)["member-of"]
    assert found.state == deadlines.CHECK and _names(found) == ["All sales", "All support"]


def test_groups_page_flags_the_old_rule(db, two_tenants):
    alpha, _ = two_tenants
    groups = [*grp.GROUPS, dld.member_of_group("mo1", "All sales"), dld.member_of_group("mo2", "All support")]
    seed_tenant(db, alpha, groups=groups, deadlines_kw={"priority": {"mo1": "High", "mo2": "Standard"}})
    report = data_reports.build(db, store.get_tenant(db, alpha), "group-structure", NOW)
    section = next(s for s in report.sections if s.title == "Dynamic groups")
    rows = {r[0]: (r[3], f) for r, f in zip(section.rows, section.flags, strict=True)}
    assert rows["All sales"] == ("Stopped by Microsoft", "medium") and rows["All support"] == ("Running", None)
    assert next(t.value for t in report.tiles if t.label == "Old memberOf rules") == 1


def test_only_asks_about_priority_when_a_rule_needs_it(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, deadlines_kw={"status": {dld.PRIORITY_URL: ERROR}})
    asked = {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests")}
    assert not any("groups" in e and "beta" in e for e in asked)
    assert _check(db, alpha)["member-of"].state == deadlines.CLEAR


def test_smtp_auth_lists_who_used_it(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    found = _check(db, alpha)["smtp-auth"]
    assert (found.state, _names(found)) == (deadlines.AFFECTED, ["info@x.com"])
    assert "last on" in found.rows[0].why


def test_smtp_auth_unused_or_off(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha, signins=gd.SIGNINS)
    assert _check(db, alpha)["smtp-auth"].summary == "Nothing sent with SMTP AUTH in the last 30 days"
    seed_tenant(db, beta, skus=NO_P1, exchange=_exchange(transport=True, cas=[None, True]))
    assert _check(db, beta)["smtp-auth"].summary == "SMTP AUTH is already off for every mailbox"


def test_smtp_auth_without_the_sign_in_log_is_never_clear(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=NO_P1, exchange=_exchange(transport=False, cas=[False, None]))
    found = _check(db, alpha)["smtp-auth"]
    assert found.state == deadlines.CHECK and "Entra ID P1" in found.summary
    assert _names(found) == ["Whole organisation", "ann@x.com"]
    seed_tenant(db, alpha, skus=NO_P1, exchange=_exchange(transport=True, **{"Get-CASMailbox": ERROR}))
    assert _check(db, alpha)["smtp-auth"].state == deadlines.UNKNOWN  # each mailbox's setting failed to read


def _allow(ids):
    """Exchange gives the list only when asked for it by name."""

    def answer(params):
        row = {"AuditDisabled": False, "EwsEnabled": True}
        return [row | {"EwsAllowedAppIDs": ids}] if params.get("RetrieveEwsOperationAccessPolicy") is True else [row]

    return answer


def test_ews_apps_with_the_permission(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setitem(
        gd.APP_ROLE_ASSIGNMENTS,
        "sp-evil",
        [
            {
                "id": "ews1",
                "resourceId": "sp-graph",
                "resourceDisplayName": "Office 365 Exchange Online",
                "appRoleId": "full_access_as_app",
                "createdDateTime": "2025-01-01T00:00:00Z",
            }
        ],
    )
    monkeypatch.setattr(
        gd,
        "DELEGATED_GRANTS",
        [
            {
                "id": "ews2",
                "clientId": "sp-zoom",
                "consentType": "AllPrincipals",
                "resourceId": "sp-exo",
                "scope": "openid EWS.AccessAsUser.All",
            }
        ],
    )
    seed_tenant(db, alpha)
    found = _check(db, alpha)["ews"]
    assert (found.state, found.summary) == (deadlines.AFFECTED, "2 apps")
    assert {r.name: r.why for r in found.rows} == {
        "Mail Sync Pro": "Has permission to open every mailbox through it",
        "Zoom": "Has permission to use it for the people who sign in",
    }


def test_ews_uses_exchanges_own_list_when_its_on(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha, exchange=_exchange(org=_allow("APP-ZOOM, 9b1c0000-unknown")))
    found = _check(db, alpha)["ews"]
    assert (found.state, _names(found)) == (deadlines.AFFECTED, ["9b1c0000-unknown", "Zoom"])
    seed_tenant(db, beta, exchange=_exchange(org=_allow("")))
    assert _check(db, beta)["ews"].summary == "Exchange already blocks it for every app"


@pytest.mark.parametrize(
    ("org", "state"),
    [
        ({"EwsEnabled": False}, deadlines.CLEAR),
        ({"EwsEnabled": None}, deadlines.CLEAR),  # Microsoft's default, and no app has the permission
        ({}, deadlines.UNKNOWN),  # Exchange didn't say
        ({"EwsEnabled": True, "EwsAllowedAppIDs": None}, deadlines.CLEAR),
    ],
)
def test_ews_off_default_or_unread(db, two_tenants, org, state):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, exchange=_exchange(org=org))
    assert _check(db, alpha)["ews"].state == state


def test_ews_list_left_out_is_unknown(db, two_tenants):
    alpha, _ = two_tenants
    answer = [{"AuditDisabled": False, "EwsEnabled": True}]  # asked for the list, and it isn't in the answer
    seed_tenant(db, alpha, exchange=_exchange(org=lambda params: answer))
    assert _check(db, alpha)["ews"].state == deadlines.UNKNOWN


def test_ews_list_refused_is_unknown(db, two_tenants):
    alpha, _ = two_tenants

    def refuse(params):
        denied = (400, {"error": {"code": "BadRequest", "message": "no such parameter"}})
        return denied if params else [{"AuditDisabled": False, "EwsEnabled": True}]

    seed_tenant(db, alpha, exchange=_exchange(org=refuse))
    assert _check(db, alpha)["ews"].state == deadlines.UNKNOWN
    assert store.latest_run(db, alpha, "mailboxes")["status"] == "succeeded"


PHONE_USERS = [
    _user("u1", "Ann", "ann@x.com", "2026-01-01T00:00:00Z"),  # holds Global Administrator
    _user("u6", "Carl", "carl@x.com", "2026-01-01T00:00:00Z"),
    _user("u8", "Dana", "dana@x.com", "2026-01-01T00:00:00Z"),
    _user("u9", "Left", "left@x.com", "2026-01-01T00:00:00Z") | {"accountEnabled": False},
]
PHONE_REGISTRATION = [
    _reg("u1", "ann@x.com", ["mobilePhone"], admin=True),
    _reg("u6", "carl@x.com", ["mobilePhone", "securityQuestion"]),
    _reg("u8", "dana@x.com", ["securityQuestion"]),
    _reg("u9", "left@x.com", ["mobilePhone", "securityQuestion"]),
]


def test_codes_and_security_questions(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=PHONE_USERS, registration=PHONE_REGISTRATION)
    found = _check(db, alpha)
    assert _names(found["text-codes"]) == ["carl@x.com"] and _names(found["text-codes-later"]) == ["ann@x.com"]
    # The same people the Passwords and sign-in methods report counts.
    people = phone_codes.people(TenantSnapshot(db, store.get_tenant(db, alpha)))
    assert len(people) == sum(len(found[k].rows) for k in ("text-codes", "text-codes-later"))
    # Whoever has nothing else comes first.
    assert [(r.name, r.why) for r in found["security-questions"].rows] == [
        ("dana@x.com", "Nothing else set up to reset a password with"),
        ("carl@x.com", "Also has Mobile phone (SMS or call)"),
    ]


def test_security_questions_need_microsofts_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=PHONE_USERS, skus=NO_P1)
    found = _check(db, alpha)["security-questions"]
    assert found.state == deadlines.UNKNOWN and "Entra ID P1" in found.summary


def test_custom_controls(db, two_tenants):
    alpha, _ = two_tenants
    duo = copy.deepcopy(gd.CA_MFA_ALL) | {"id": "ca9", "displayName": "Duo for everyone"}
    duo["grantControls"] = {"operator": "OR", "builtInControls": [], "customAuthenticationFactors": ["RequireDuoMfa"]}
    seed_tenant(db, alpha, ca=[gd.CA_MFA_ALL, duo])
    found = _check(db, alpha)["custom-controls"]
    assert [(r.name, r.why) for r in found.rows] == [("Duo for everyone", "On. Uses RequireDuoMfa")]


def test_entra_connect_is_only_ever_to_check(db, two_tenants, monkeypatch):
    alpha, beta = two_tenants
    assert_state = lambda t, s: _check(db, t)["connect-sync"].state == s  # noqa: E731
    seed_tenant(db, beta)
    assert assert_state(beta, deadlines.CLEAR)
    monkeypatch.setattr(gd, "ORGANIZATION", hd.ORGANIZATION)
    seed_tenant(db, alpha)
    found = _check(db, alpha)["connect-sync"]
    assert found.state == deadlines.CHECK and "may still use a password" in found.rows[0].why
    app = {"id": "sync1", "appId": "s1", "displayName": "ConnectSyncProvisioning_SRV01_1a2b", "keyCredentials": []}
    monkeypatch.setattr(gd, "APPLICATIONS", [app])
    seed_tenant(db, alpha)
    found = _check(db, alpha)["connect-sync"]
    assert _names(found) == ["ConnectSyncProvisioning_SRV01_1a2b"] and "Signs in as an app" in found.rows[0].why


def test_standalone_plans(db, two_tenants):
    alpha, _ = two_tenants
    plan = {
        "skuId": "sku-od",
        "skuPartNumber": "WACONEDRIVESTANDARD",
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": 5},
        "consumedUnits": 4,
        "servicePlans": [],
    }
    bought = ld.subscription("s-od", "sku-od", "WACONEDRIVESTANDARD", total=5, ends_in=90)
    # SharePoint inside Business Premium has the same service plan name and isn't affected.
    seed_tenant(db, alpha, skus=[*SKUS, plan], subscriptions=[*ld.SUBSCRIPTIONS, bought])
    found = _check(db, alpha)["standalone-plans"]
    assert (found.state, len(found.rows)) == (deadlines.AFFECTED, 1)
    assert found.rows[0].why.startswith("5 licences. The current term ends on ")
    seed_tenant(db, alpha)
    assert _check(db, alpha)["standalone-plans"].state == deadlines.CLEAR


def _plan_sku(key, *plans):
    return {
        "skuId": f"sku-{key}",
        "skuPartNumber": key.upper(),
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": 5},
        "consumedUnits": 1,
        "servicePlans": [{"servicePlanName": n, "servicePlanId": i, "provisioningStatus": "Success"} for n, i in plans],
    }


GB = 1024**3
FRONTLINE = _plan_sku("f3", ("SHAREPOINTDESKLESS", "902b47e5-dcb2-4fdc-858b-c63a90a2bdb9"))
TEAMS = _plan_sku("teams", ("ONEDRIVE_BASIC_P2", "4495894f-534f-41ca-9d3b-0ebf1220a423"))
CLIPCHAMP = _plan_sku(
    "clip",
    ("ONEDRIVECLIPCHAMP", "f7e5b77d-f293-410a-bae8-f941f19fe680"),
    ("CLIPCHAMP", "a1ace008-72f3-4ea0-8dac-33b3a23a2472"),
)
COPILOT = _plan_sku("copilot", ("M365_COPILOT_SHAREPOINT", "0AEDF20C-091D-420B-AADF-30C042609612"))
SMALL_PLANS = [*SKUS, FRONTLINE, TEAMS, CLIPCHAMP, COPILOT]


def _storage(monkeypatch, db, tenant, *people, skus=SMALL_PLANS, **drive):
    """Seed people as (name, licences, GB stored), each with a 1 TB OneDrive unless ``drive`` says otherwise."""
    users = [
        _user(f"p{i}", n, f"{n}@x.com", None) | {"assignedLicenses": [{"skuId": f"sku-{s}"} for s in held]}
        for i, (n, held, _) in enumerate(people)
    ]
    drives = [sd._drive(f"{n}@x.com", int(gb * GB)) | drive for n, _, gb in people]
    monkeypatch.setattr(sd, "ONEDRIVE_USAGE", drives)
    seed_tenant(db, tenant, users=users, skus=skus)
    return _check(db, tenant)["onedrive-limits"]


def test_onedrives_going_back_to_a_smaller_limit(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    found = _storage(
        monkeypatch,
        db,
        alpha,
        ("near", ["f3", "copilot"], 1.9),
        ("over", ["f3", "copilot"], 5.5),
        ("room", ["f3", "copilot"], 1),
        ("teams", ["teams", "copilot"], 10.01),
        ("clip", ["f3", "clip"], 60),  # the larger of the two small plans
        ("full", ["bp", "copilot", "f3"], 500),  # has 1 TB by right
        ("nothing", ["copilot"], 500),  # no plan with a OneDrive
    )
    assert (found.state, found.summary) == (
        deadlines.AFFECTED,
        "3 people: 2 over the new limit, 1 close to the new limit",
    )
    assert {r.name: r.why for r in found.rows} == {
        "over@x.com": "3.5 GB over the new limit. Stores 5.5 GB, and the new limit is 2 GB",
        "teams@x.com": "10 MB over the new limit. Stores 10 GB, and the new limit is 10 GB",
        "near@x.com": "Close to the new limit. Stores 1.9 GB, and the new limit is 2 GB",
    }


def test_who_stores_too_much_needs_the_onedrive_report(client, db, two_tenants, monkeypatch, no_download_limits):
    """Without it, the report and Coming up say how many people, but not who they are or what they store."""
    alpha, _ = two_tenants
    _storage(monkeypatch, db, alpha, ("over", ["f3", "copilot"], 5.5))
    for name, denied, shown in (("files", (), True), ("no-files", ("reports.files",), False)):
        reader(db, name, alpha, *denied)
        login(client, name)
        text = client.get(f"/tenants/{alpha}/data/microsoft-deadlines").get_data(as_text=True)
        assert ("Stores 5.5 GB" in text, "over@x.com" in text) == (shown, shown), name
        assert "1 person: 1 over the new limit" in text
        coming = client.get("/upcoming").get_data(as_text=True)
        assert "1 person: 1 over the new limit" in coming and "over@x.com" not in coming
        client.post("/logout")
    table = next(s for s in _report(db, alpha, opens=data_reports.everything).sections if s.title == page.STORAGE)
    assert table.rows and not table.compare  # What changed is worked out once, for everyone who opens this report


def _text(files) -> str:
    """Everything the sent files say, workbooks unpacked."""
    out = []
    for name, _type, data in files:
        if name.endswith(".xlsx"):
            book = zipfile.ZipFile(io.BytesIO(data))
            data = b" ".join(book.read(n) for n in book.namelist() if n.endswith(".xml"))
        out.append(data.decode())
    return " ".join(out)


def test_an_email_counts_full_onedrives_without_naming_them(app, db, two_tenants, monkeypatch):
    """Everybody who's sent it gets the same file, so no copy says who, or what they store, whoever set it up."""
    alpha, beta = two_tenants
    _storage(monkeypatch, db, alpha, ("over", ["f3", "copilot"], 5.5), ("near", ["f3", "copilot"], 1.9))
    tenant, now = store.get_tenant(db, alpha), datetime.now(UTC)
    query = f"sort={views.slug(page.STORAGE)}/person:asc&sort={views.slug(page.TABLE)}/date:asc"
    chosen = [delivery.ScheduledView("microsoft-deadlines", "All of it", query, fmt) for fmt in ("xlsx", "csv")]
    one = delivery._attachments(app, db, tenant, ["data:microsoft-deadlines"], True, now, chosen_views=chosen)
    across = delivery.views_data(db, chosen, None, now)["views"]
    texts = [_text(one), *(_text([("a.xlsx", "", data_reports.to_xlsx(v.report))]) for v in across)]
    assert len(one) >= 3 and len(texts) == 3
    for text in texts:
        assert "2 people: 1 over the new limit, 1 close to the new limit" in text
        assert not [secret for secret in ("over@x.com", "near@x.com", "Stores ", "5.5 GB", "1.9 GB") if secret in text]
        assert page.STORAGE in text  # it says that table was left out, and where to see it
    assert "Left out of emailed copies" in delivery.view_report(db, tenant, chosen[0], now).notes[-1]


def test_who_can_be_emailed_it_is_as_before_onedrives(db, two_tenants):
    """Nobody loses the email over a table that's never in it: it needs the report's own area, as in 2.14."""
    alpha, _ = two_tenants
    assert report_access.whole_report_capabilities("microsoft-deadlines") == {"reports.tenant"}
    assert report_access.sent_report_capabilities(db, "data:microsoft-deadlines") == {"reports.tenant"}
    assert report_access.sent_report_capabilities(db, "view:microsoft-deadlines") == {"reports.tenant"}
    reader(db, "manager@msp.com", alpha, role="account_manager")  # no file reports
    for key, gets in (("data:microsoft-deadlines", True), ("data:onedrive", False)):
        schedule = _row(db, "email_schedules", _schedule(db, alpha, [(None, "manager@msp.com")], reports=(key,)))
        got, left = delivery.who_gets(db, schedule)
        assert (len(got), len(left)) == ((1, 0) if gets else (0, 1)), key


def test_onedrives_with_room_or_already_corrected(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    found = _storage(monkeypatch, db, alpha, ("room", ["f3", "copilot"], 1))
    assert (found.state, found.rows) == (deadlines.CLEAR, ()) and found.summary.startswith("1 OneDrive may get")
    found = _storage(monkeypatch, db, alpha, ("done", ["f3", "copilot"], 5), storageAllocatedInBytes=2 * GB)
    assert (found.state, found.summary) == (deadlines.CLEAR, "No OneDrive here has more than its plan allows")
    seed_tenant(db, alpha)
    assert _check(db, alpha)["onedrive-limits"].state == deadlines.CLEAR


def test_onedrives_it_cant_be_sure_of(db, two_tenants, monkeypatch):
    """At 1 TB on a small plan, with no licence known to set off the mistake: to check, never left out."""
    alpha, _ = two_tenants
    found = _storage(monkeypatch, db, alpha, ("odd", ["f3"], 5))
    assert (found.state, _names(found)) == (deadlines.CHECK, ["odd@x.com"]) and "isn't clear" in found.rows[0].why
    both = _storage(monkeypatch, db, alpha, ("odd", ["f3"], 5), ("over", ["f3", "copilot"], 5))
    assert both.summary == "1 person: 1 over the new limit. 1 more to check" and len(both.rows) == 2
    # A limit somebody chose isn't this mistake.
    chosen = _storage(monkeypatch, db, alpha, ("odd", ["f3"], 5), storageAllocatedInBytes=50 * GB)
    assert chosen.state == deadlines.CLEAR
    unlisted = _storage(monkeypatch, db, alpha, ("who", ["gone"], 5))
    assert unlisted.state == deadlines.UNKNOWN and unlisted.summary.startswith("1 person couldn't be checked")
    both = _storage(monkeypatch, db, alpha, ("who", ["gone"], 5), ("over", ["f3", "copilot"], 5))
    assert both.summary.startswith("1 person: 1 over the new limit. 1 person couldn't be checked")


def test_onedrives_without_their_storage_are_unknown(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    hidden = {
        "siteUrl": None,
        "ownerPrincipalName": "E6F3956464556EB0F7E310CCFAEBE1D1",
        "ownerDisplayName": "8815384BBDE8447FBF5C03DF8E19EBA2",
    }
    found = _storage(monkeypatch, db, alpha, ("over", ["f3", "copilot"], 5), **hidden)
    assert found.state == deadlines.UNKNOWN and "hiding names" in found.summary
    _storage(monkeypatch, db, alpha, ("over", ["f3", "copilot"], 5))
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = 'sharepoint_usage'", (alpha,))
    found = _check(db, alpha)["onedrive-limits"]
    assert (found.state, found.summary) == (deadlines.UNKNOWN, "SharePoint and OneDrive usage hasn't been read")


def test_windows_follows_the_release_list(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    item = deadlines.windows(NOW.date())
    assert item.when == date(2027, 10, 12) and item.title == "Windows 11 24H2 and 25H2 updates"
    assert deadlines.windows(date(2027, 10, 13)).when == min(
        d for r in devices.WINDOWS_RELEASES for d in (r.pro_end, r.enterprise_end) if d >= date(2027, 10, 13)
    )
    found = _check(db, alpha)["windows"]
    assert _names(found) == ["DESK-RECEPTION", "LAPTOP-ANN"] and "Home and Pro" in found.rows[0].why
    assert any(d["deviceName"] == "LAPTOP-ANN" for d in dd.MANAGED_DEVICES)


# -- What it says when it can't say ---------------------------------------------------------------------------


def test_nothing_collected(db, two_tenants):
    alpha, _ = two_tenants
    assert "Nothing has been collected" in _report(db, alpha).unavailable


def test_a_source_not_read_is_never_clear(db, two_tenants):
    """With any one source missing, whatever reads it says so rather than counting nothing affected."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    reads = {
        "group_nesting": {"member-of"},
        "tenant_profile": {"standalone-plans", "onedrive-limits", "copilot-charges"},
        "mailboxes": {"ews"},
        "app_consents": {"ews"},
        "users": {"text-codes", "security-questions", "text-codes-later", "onedrive-limits"},
        "mfa_registration": {"text-codes", "security-questions", "text-codes-later"},
        "conditional_access": {"custom-controls"},
        "directory_sync": {"connect-sync"},
        "devices": {"windows"},
    }
    for collector, keys in reads.items():
        db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = ?", (alpha, collector))
        found = _check(db, alpha)
        assert {k: found[k].state for k in keys} == dict.fromkeys(keys, deadlines.UNKNOWN), collector
        db.execute("UPDATE runs SET status = 'succeeded' WHERE tenant_id = ? AND collector = ?", (alpha, collector))


def test_other_clouds_only_get_dates_microsoft_gave_them(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    snap = TenantSnapshot(db, dict(store.get_tenant(db, alpha)) | {"cloud": "gcc_high"})
    results = deadlines.check(snap, NOW)
    known = {r.deadline.key for r in results if "this client's cloud" not in r.match.summary}
    assert known == {"ews", "windows"}
    assert all(r.state == deadlines.UNKNOWN for r in results if r.deadline.key not in known)


# -- The report -----------------------------------------------------------------------------------------------


def test_report_counts_match_its_tables(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=PHONE_USERS, registration=PHONE_REGISTRATION)
    report = _report(db, alpha)
    tiles = {t.label: t.value for t in report.tiles}
    affects, who = _table(report, page.TABLE), _table(report, page.WHO)
    assert tiles["Affect this client"] == sum(r["Here"] == "Affected" for r in affects) == 5
    assert tiles["Next date"] == "From the end of January 2027"
    everything = [*affects, *_table(report, page.NOT_CHECKED), *_table(report, page.NOTHING)]
    assert len(everything) == len(deadlines.DEADLINES) + 1  # each change is in exactly one table
    assert {r["What's ending"] for r in who} == {r["What's ending"] for r in affects}
    assert [r["Days left"] for r in affects] == sorted(r["Days left"] for r in affects)
    assert all(r["Microsoft's page"].safe_href for r in everything)
    make_user(db, "admin")
    login(client, "admin")
    html = client.get(f"/tenants/{alpha}/data/microsoft-deadlines").get_data(as_text=True)
    assert "Sending email with a password" in html and f"/tenants/{alpha}/users/u6" in html


def test_a_passed_date_stays_while_something_depends_on_it(db, two_tenants):
    alpha, _ = two_tenants
    groups = [*grp.GROUPS, dld.member_of_group("mo1", "All sales")]
    seed_tenant(db, alpha, groups=groups, deadlines_kw={"priority": {"mo1": "High"}})
    report = _report(db, alpha)
    first = _table(report, page.TABLE)[0]
    assert (first["Date"], first["Days left"], report.sections[0].flags[0]) == ("3 Nov 2026", "Passed", "high")
    assert report.tiles[0].foot == "1 already past its date" and report.tiles[0].tone == "bad"
    assert report.tiles[1].value == "From the end of January 2027"  # the next date is still ahead


def test_across_clients(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, beta, users=PHONE_USERS, registration=PHONE_REGISTRATION)
    tenants = [store.get_tenant(db, t) for t in (alpha, beta)]
    rollup = rollups.build(db, tenants, "microsoft-deadlines", now=NOW)
    assert "Affect this client" in [c.label for c in rollup.columns]


def test_what_changed_skips_a_day_that_read_less(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    full = _report(db, alpha)
    assert set(full.parts.values()) == {"read"}
    seed_tenant(db, alpha, exchange=_exchange(org={}))
    assert _report(db, alpha).parts["ews"] == "failed"
    assert month_changes._parts_note(full.parts, _report(db, alpha).parts).startswith("Parts of it couldn't be read")


def test_every_deadline_is_documented():
    for d in (*deadlines.DEADLINES, deadlines.windows(NOW.date())):
        assert d.source.startswith(("https://learn.microsoft.com/", "https://techcommunity.microsoft.com/")), d.key
        assert d.stops.endswith(".") and d.action.endswith(".") and d.checked <= date.today()
    keys = [d.key for d in deadlines.DEADLINES]
    assert len(keys) == len(set(keys))
