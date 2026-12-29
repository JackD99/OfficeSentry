"""Unused apps, All users, and Empty, nested and dynamic groups: their collectors and reports."""

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import responses

from officesentry import store
from officesentry.graph import GRAPH_ROOT, GraphClient
from officesentry.reports import library
from officesentry.reports.data_reports import GROUPS, REPORTS, build
from officesentry.worker import execute_run
from tests import graphdata as gd
from tests import groupdata as grp
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_collectors import SIGNED_IN, USERS

V1, BETA = f"{GRAPH_ROOT}/v1.0", f"{GRAPH_ROOT}/beta"
ACTIVITY = f"{BETA}/reports/servicePrincipalSignInActivities"


def _run(db, tenant_id, collector):
    store.enqueue_run(db, tenant_id, collector)
    run = store.claim_next_run(db)
    return run["id"], execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))


def _sections(report):
    return {s.title: s for s in report.sections}


def _rows(section):
    return {str(r[0]): (r, f) for r, f in zip(section.rows, section.flags, strict=True)}


def _query(call) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(call.request.url).query).items()}


# -- Collectors --------------------------------------------------------------------------------------


@responses.activate
def test_app_sign_ins_keeps_each_apps_latest_sign_in_by_kind(db, two_tenants):
    alpha, _ = two_tenants
    responses.get(ACTIVITY, json={"value": gd.APP_SIGN_INS[:1], "@odata.nextLink": ACTIVITY + "?$skiptoken=2"})
    responses.get(ACTIVITY + "?$skiptoken=2", json={"value": gd.APP_SIGN_INS[1:]})
    run_id, status = _run(db, alpha, "app_sign_ins")
    assert status == "succeeded"
    apps = {a["_id"]: a for a in store.run_objects(db, run_id, "app_activity")}
    assert set(apps) == {"app-zoom", "app-evil", "00000003-0000-0000-c000-000000000000"}
    assert apps["app-zoom"]["delegatedClient"] and apps["app-zoom"]["appClient"] is None
    assert apps["app-evil"]["appClient"] == apps["app-evil"]["last"]
    status = store.run_objects(db, run_id, "app_sign_in_status")[0]
    assert status["available"] is True and status["apps"] == 3
    assert all(c.request.method == "GET" for c in responses.calls)


@responses.activate
def test_app_sign_ins_without_the_licence_or_permission_say_why(db, two_tenants):
    alpha, bravo = two_tenants
    responses.get(
        ACTIVITY,
        status=403,
        json={
            "error": {
                "code": "Authentication_RequestFromNonPremiumTenantOrB2CTenant",
                "message": "Neither tenant is B2C or tenant doesn't have premium license",
            }
        },
    )
    run_id, status = _run(db, alpha, "app_sign_ins")
    assert status == "partial"
    assert store.run_objects(db, run_id, "app_sign_in_status")[0]["reason"] == "licence"
    report = build(db, store.get_tenant(db, alpha), "unused-apps")
    assert "Entra ID P1" in report.unavailable

    responses.replace(
        responses.GET,
        ACTIVITY,
        status=403,
        json={
            "error": {
                "code": "Authorization_RequestDenied",
                "message": "Insufficient privileges to complete the operation.",
            }
        },
    )
    run_id, status = _run(db, bravo, "app_sign_ins")
    assert store.run_objects(db, run_id, "app_sign_in_status")[0]["reason"] == "permission"
    assert "AuditLog.Read.All" in build(db, store.get_tenant(db, bravo), "unused-apps").unavailable


@responses.activate
def test_user_details_reads_department_and_manager(db, two_tenants):
    alpha, _ = two_tenants
    responses.get(f"{V1}/users", json={"value": USERS})
    run_id, status = _run(db, alpha, "user_details")
    assert status == "succeeded"
    query = _query(responses.calls[0])
    assert "department" in query["$select"] and query["$expand"].startswith("manager(")
    people = {p["_id"]: p for p in store.run_objects(db, run_id, "person")}
    assert people["u1"]["department"] == "Sales" and people["u1"]["jobTitle"] == "Sales lead"
    assert people["u1"]["manager"] == {"id": "u2", "name": "Bob", "upn": "bob@x.com", "type": "user", "enabled": False}
    assert people["u2"]["manager"] is None and people["u2"]["department"] is None


@responses.activate
def test_group_nesting_reads_members_of_security_groups_and_lists_only(db, two_tenants):
    alpha, _ = two_tenants
    responses.get(f"{V1}/groups", json={"value": grp.GROUPS})

    def members(request):
        gid = request.path_url.split("?")[0].split("/")[3]
        return 200, {}, json.dumps({"value": grp.MEMBERS.get(gid, [])})

    responses.add_callback(
        responses.GET, re.compile(rf"{V1}/groups/[^/]+/members"), callback=members, content_type="application/json"
    )
    run_id, status = _run(db, alpha, "group_nesting")
    assert status == "succeeded"
    read = {c.request.path_url.split("?")[0].split("/")[3] for c in responses.calls if "/members" in c.request.url}
    assert read == {"s1", "s2", "s3", "m1", "d1"}  # teams and Microsoft 365 groups can't hold groups
    groups = {g["_id"]: g for g in store.run_objects(db, run_id, "group")}
    assert groups["s2"]["groupIds"] == ["s3"] and groups["s2"]["memberCount"] == 2
    assert groups["s2"]["userIds"] == ["u1"] and groups["s2"]["userIdsComplete"] is True
    assert groups["s3"]["memberCount"] == 0 and groups["s3"]["examined"]
    assert groups["s1"]["dynamic"] and groups["s1"]["ruleState"] == "On"
    assert groups["g1"]["examined"] is False and groups["g1"]["isTeam"]


# -- Reports -------------------------------------------------------------------------------------------


def test_unused_apps_flags_apps_unused_for_90_days_that_still_hold_permissions(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = build(db, store.get_tenant(db, alpha), "unused-apps", datetime.now(UTC))
    assert report.unavailable is None
    apps = _rows(_sections(report)["Enterprise apps"])
    assert "Microsoft Graph" not in apps and "Office Sentry (read-only)" not in apps  # Microsoft's and ours
    row, flag = apps["Mail Sync Pro"]
    assert row[3] == "Over 90 days ago" and row[4].parts == ("On its own",) and flag == "medium"
    assert row[5].parts == ("Mail.Read",) and row[7] == "1 person"
    assert apps["Survey Tool"][0][3] == "No sign-in on record" and apps["Survey Tool"][1] == "low"
    assert apps["Zoom"][0][3] == "Last 30 days" and apps["Zoom"][0][7] == "Everyone" and apps["Zoom"][1] is None
    assert list(apps)[0] == "Mail Sync Pro"  # what to remove first leads
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Unused for 90+ days"].value == 2 and tiles["Unused for 90+ days"].tone == "warn"
    assert tiles["Unused but still has access"].value == 1 and tiles["Unused but still has access"].tone == "bad"
    assert tiles["No sign-in on record"].value == 1 and tiles["Used in the last 30 days"].value == 1


def test_unused_registrations_with_working_credentials_are_flagged(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    now = datetime.now(UTC)

    def registration(n: str, days_old: int, ends: str = "2099-01-01T00:00:00Z") -> dict:
        return {
            "id": f"reg-{n}",
            "appId": f"app-{n}",
            "displayName": n.title(),
            "createdDateTime": (now - timedelta(days=days_old)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "passwordCredentials": [{"endDateTime": ends}, {"endDateTime": "2025-01-01T00:00:00Z"}],
            "keyCredentials": [],
        }

    regs = [
        registration("busy", 400),
        registration("fresh", 5),
        registration("forgotten", 400),
        registration("lapsed", 400, "2025-01-01T00:00:00Z"),
        registration("evil", 400),  # the enterprise app Mail Sync Pro, which holds Mail.Read
    ]
    monkeypatch.setattr(gd, "APPLICATIONS", regs)
    monkeypatch.setattr(gd, "APP_SIGN_INS", [*gd.APP_SIGN_INS, gd._activity("app-busy", delegatedClient=2)])
    seed_tenant(db, alpha)
    report = build(db, store.get_tenant(db, alpha), "unused-apps", now)
    section = _sections(report)["App registrations"]
    found = {row[0]: (row[3], row[4], flag) for row, flag in zip(section.rows, section.flags, strict=True)}
    assert found == {
        "Evil": ("Over 90 days ago", "1 secret", "medium"),  # and it still reaches mail
        "Forgotten": ("No sign-in on record", "1 secret", "low"),
        "Busy": ("Last 30 days", "1 secret", None),
        "Fresh": ("New, no sign-in yet", "1 secret", None),
        "Lapsed": ("No sign-in on record", "None", None),
    }
    assert [r[0] for r in section.rows][:2] == ["Evil", "Forgotten"]
    assert section.rows[0][6].parts[0] == "Mail.Read" and section.rows[0][5] == "2099-01-01"
    tile = next(t for t in report.tiles if t.label == "Unused with working credentials")
    assert (tile.value, tile.foot, tile.tone) == (2, "Of 5 app registrations", "warn")


def test_unused_apps_reads_a_collection_from_before_the_status_kind(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    unpack(db)
    db.execute("UPDATE objects SET kind = 'sign_in_status' WHERE kind = 'app_sign_in_status'")
    report = build(db, store.get_tenant(db, alpha), "unused-apps", datetime.now(UTC))
    assert report.unavailable is None and "Mail Sync Pro" in _rows(_sections(report)["Enterprise apps"])


def test_all_users_lists_every_account_with_manager_and_flags_blocked_managers(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, signins=[])
    report = build(db, store.get_tenant(db, alpha), "all-users", datetime.now(UTC))
    assert report.unavailable is None and not report.notes
    s = _sections(report)
    every = _rows(s["Every account"])
    ann, flag = every["ann@x.com"]
    assert ann[1:7] == ["Ann", "Member", "Allowed", "Sales", "Sales lead", "Bob"] and flag == "medium"
    assert ann[7].parts == ("Microsoft 365 Business Premium",) and ann[10] == SIGNED_IN[:10]
    assert every["bob@x.com"][0][3] == "Blocked" and every["bob@x.com"][1] is None
    assert every["g#EXT#@x.com"][0][2] == "Guest"
    bob, flag = _rows(s["Managers"])["bob@x.com"]
    assert bob[2:5] == ["Blocked", "", 1] and bob[5].parts == ("Ann",) and flag == "medium"
    assert [r[0] for r in s["Departments"].rows] == ["Sales", "No department"]
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Accounts"].value == 3 and tiles["Accounts"].foot == "2 members, 1 guest"
    assert tiles["Report to a blocked manager"].value == 1 and tiles["Sign-in blocked"].foot == "1 still licensed"
    assert tiles["Members with no manager"].value == 0


def test_all_users_before_departments_and_managers_are_collected(db, two_tenants):
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    assert "Refresh Users" in build(db, tenant, "all-users").unavailable
    seed_tenant(db, alpha)
    db.execute("DELETE FROM runs WHERE collector = 'user_details'")
    report = build(db, tenant, "all-users")
    assert report.unavailable is None and "Departments and managers" in report.notes[0]
    assert len(report.sections[0].rows) == 3 and report.sections[0].rows[0][6] == ""
    assert {t.label: t.value for t in report.tiles}["Members with no manager"] == "Not checked"


def test_group_structure_shows_empty_nested_and_dynamic_groups(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = build(db, store.get_tenant(db, alpha), "group-structure", datetime.now(UTC))
    assert report.unavailable is None and not report.notes
    s = _sections(report)
    empty = _rows(s["Empty groups"])
    assert list(empty) == ["Group creators"] and empty["Group creators"][1] == "low"
    nested = _rows(s["Groups inside groups"])
    assert nested["Info"][0][2].parts == ("Finance alerts",) and nested["Info"][0][4] == 3
    assert nested["Info"][1] == "low"  # three levels down
    assert nested["VPN Users"][0][3].parts == ("Finance alerts",) and nested["VPN Users"][1] is None
    dynamic = _rows(s["Dynamic groups"])
    assert dynamic["All Staff"][0][2:5] == ['(user.userType -eq "Member")', "Running", 2]
    every = _rows(s["Every group"])
    assert every["Sales"][0][1:4] == ["Team", "Assigned", 3]  # members from Groups and Teams
    assert every["VPN Users"][0][2] == "Synced from AD"
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Empty groups"].value == 1 and tiles["Groups inside groups"].foot == "Deepest: 3 levels"
    assert tiles["Paused dynamic rules"].value == 0 and tiles["Paused dynamic rules"].tone == "ok"


def test_a_paused_dynamic_rule_and_a_group_loop_are_reported(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    groups = [dict(g, membershipRuleProcessingState="Paused") if g["id"] == "s1" else g for g in grp.GROUPS]
    # Group creators holds Info, which (three levels down) holds Group creators.
    monkeypatch.setitem(grp.MEMBERS, "s3", [{"@odata.type": "#microsoft.graph.group", "id": "d1"}])
    seed_tenant(db, alpha, groups=groups)
    report = build(db, store.get_tenant(db, alpha), "group-structure")
    s = _sections(report)
    assert _rows(s["Dynamic groups"])["All Staff"][1] == "medium"
    assert {t.label: t.tone for t in report.tiles}["Paused dynamic rules"] == "bad"
    assert _rows(s["Groups inside groups"])["Info"][0][4] == 4  # each group in the loop counted once
    assert not s["Empty groups"].rows


def _expiring_groups(now):
    expiry = {"g4": 20, "g2": 50, "g1": 200}  # days from now; Sales is past the horizon
    out = []
    for g in grp.GROUPS:
        if g["id"] in expiry:
            g = {**g, "expirationDateTime": (now + timedelta(days=expiry[g["id"]])).strftime("%Y-%m-%dT%H:%M:%SZ")}
        out.append(g)
    out.append(grp._group("s4", "Helpdesk admins", unified=False, mail=False, security=True, isAssignableToRole=True))
    return out


def test_group_structure_shows_expiring_role_assignable_and_blocked_members(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    now = datetime.now(UTC)
    monkeypatch.setitem(grp.MEMBERS, "s4", [grp._member("u1"), grp._member("u3"), grp._member("u2")])
    monkeypatch.setitem(grp.OWNERS, "s4", [grp.ANN])  # read for a role-assignable group, though it's no team
    monkeypatch.setitem(grp.MEMBERS, "m1", [*grp.MEMBERS["m1"], grp._member("u2")])
    seed_tenant(db, alpha, groups=_expiring_groups(now))
    report = build(db, store.get_tenant(db, alpha), "group-structure", now)
    assert report.unavailable is None and not report.notes
    s = _sections(report)

    expiring = _rows(s["Expiring soon"])
    assert list(expiring) == ["Board", "Project Phoenix"]  # Sales expires in 200 days
    board, flag = expiring["Board"]
    assert board[1:4] == ["Team", (now + timedelta(days=20)).strftime("%Y-%m-%d"), 20] and flag == "low"
    assert board[4].parts == ("Ann",) and board[5] == 2
    phoenix, flag = expiring["Project Phoenix"]
    assert phoenix[3] == 50 and phoenix[4].parts == ("Bob",) and flag == "medium"  # Bob is blocked: nobody renews

    role = _rows(s["Role-assignable groups"])
    assert list(role) == ["Helpdesk admins"]
    assert role["Helpdesk admins"][0][1:4] == ["Security group", 3, 1] and role["Helpdesk admins"][1] == "medium"
    assert role["Helpdesk admins"][0][4].parts == ("Ann",)

    blocked = _rows(s["Blocked members"])
    assert list(blocked) == ["Finance alerts", "Helpdesk admins", "Project Phoenix"]
    assert blocked["Finance alerts"][0][2].parts == ("Bob",) and blocked["Finance alerts"][1] == "low"
    assert blocked["Helpdesk admins"][1] == "medium"  # a blocked account in a role-assignable group
    assert blocked["Project Phoenix"][0][3:5] == [1, 3]
    assert _rows(s["Every group"])["Board"][0][7] == (now + timedelta(days=20)).strftime("%Y-%m-%d")

    tiles = {t.label: t for t in report.tiles}
    assert (tiles["Expiring soon"].value, tiles["Expiring soon"].foot, tiles["Expiring soon"].tone) == (
        2,
        "1 with nobody to renew",
        "warn",
    )
    assert (tiles["Role-assignable groups"].value, tiles["Role-assignable groups"].tone) == (1, "bad")
    assert (tiles["Blocked members"].value, tiles["Blocked members"].foot) == (3, "3 blocked accounts still in groups")
    assert tiles["Blocked members"].rows.table == "Blocked members"


def test_shared_mailboxes_are_not_leavers_and_synced_groups_may_not_be_empty(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setitem(grp.MEMBERS, "s4", [grp._member("u1"), grp._member("u2")])
    monkeypatch.setitem(grp.MEMBERS, "m1", [*grp.MEMBERS["m1"], grp._member("u2")])
    monkeypatch.setitem(grp.MEMBERS, "s2", [])  # VPN Users, synced from AD
    seed_tenant(db, alpha, groups=_expiring_groups(datetime.now(UTC)))
    tenant = store.get_tenant(db, alpha)
    before = _rows(_sections(build(db, tenant, "group-structure"))["Blocked members"])
    assert list(before) == ["Finance alerts", "Helpdesk admins", "Project Phoenix"]
    run = store.enqueue_run(db, alpha, "mailboxes")
    shared = {"RecipientTypeDetails": "SharedMailbox", "ExternalDirectoryObjectId": "u2"}
    store.add_objects(db, run, "mailbox", [("shared-bob", shared)])
    store.finish_run(db, run, "succeeded")
    report = build(db, tenant, "group-structure")
    s = _sections(report)
    # Bob's account holds a shared mailbox, so its sign-in is meant to be blocked; a role is still worth a look.
    assert list(_rows(s["Blocked members"])) == ["Helpdesk admins"]
    assert "1 shared, room or equipment mailbox is left out" in s["Blocked members"].intro
    assert _rows(s["Empty groups"])["VPN Users"][1] is None and "check those in AD" in s["Empty groups"].intro
    tile = next(t for t in report.tiles if t.label == "Empty groups")
    assert tile.foot.endswith("not counting 1 synced from AD")


def test_group_structure_without_users_or_expiring_groups(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = build(db, store.get_tenant(db, alpha), "group-structure", datetime.now(UTC))
    s = _sections(report)
    assert not s["Expiring soon"].rows and not s["Role-assignable groups"].rows
    assert list(_rows(s["Blocked members"])) == ["Project Phoenix"]  # Bob, its blocked owner, is a member too
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Expiring soon"].foot == "Within 90 days" and tiles["Role-assignable groups"].value == 0
    db.execute("DELETE FROM runs WHERE collector = 'users' AND tenant_id = ?", (alpha,))
    report = build(db, store.get_tenant(db, alpha), "group-structure", datetime.now(UTC))
    assert report.notes == [
        "Users not collected yet, so these may be missing something: Blocked members. "
        'Refresh "Users" on the client page.'
    ]
    assert _sections(report)["Blocked members"].empty == "Not checked: Users not collected yet."
    assert {t.label: t for t in report.tiles}["Blocked members"].value == "Not checked"


def test_reports_are_listed_and_render_with_downloads(client, db, two_tenants):
    alpha, _ = two_tenants
    keys = ("unused-apps", "all-users", "group-structure")
    menu = {k for _, _, group in GROUPS for k in group}
    assert all(k in REPORTS and k in menu for k in keys)
    cleanup = next(u for u in library.USES if u.key == "cleanup")
    assert all(k in cleanup.reports for k in keys)
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for key, text in (
        ("unused-apps", b"Mail Sync Pro"),
        ("all-users", b"Sales lead"),
        ("group-structure", b"Group creators"),
    ):
        page = client.get(f"/tenants/{alpha}/data/{key}")
        assert page.status_code == 200 and text in page.data, key
        assert text in client.get(f"/tenants/{alpha}/data/{key}.csv").data
        assert client.get(f"/tenants/{alpha}/data/{key}.xlsx").status_code == 200
        assert client.get(f"/tenants/{alpha}/data/{key}.pdf").status_code == 200
    page = client.get("/reports?q=empty+groups").data
    assert b"Empty, nested and dynamic groups" in page
