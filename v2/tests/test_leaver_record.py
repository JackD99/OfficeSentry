"""The dated record of what was done for a leaver (2.18): on their page, and on the sheet the client signs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from flask import render_template

from officesentry import events, state_history, store
from officesentry.reports import user_profile
from officesentry.reports.profile import leaver_record
from tests import adminactivitydata as ad
from tests.conftest import login
from tests.test_roles import role_user

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
LEE, UPN = "1ee00000-0000-4000-8000-000000000001", "lee@contoso.example"
SKU, OTHER = "5b631642-bd26-49fe-bd20-1daaa972ef80", "6fd2c87f-b296-42f0-b197-1e91e994b900"
TITLE = "What was done, and when"


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def read(db, tenant_id, collector: str, days: float, *objects, status: str = "succeeded") -> int:
    """One stored read, ``days`` ago, of (kind, id, data)."""
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, object_count)"
        " VALUES (?, ?, ?, 'manual', ?, ?, ?)",
        (tenant_id, collector, status, ago(days), ago(days), len(objects)),
    ).lastrowid
    for kind, object_id, data in objects:
        store.add_objects(db, run, kind, [(object_id, data)])
    return run


def lee(enabled: bool, *skus: str, **more) -> tuple:
    fields = {"userPrincipalName": UPN, "displayName": "Lee Marsh", "userType": "Member"}
    return "user", LEE, {**fields, "accountEnabled": enabled, "skuIds": list(skus), **more}


def laptop(owner: str = UPN) -> tuple:
    return "managed_device", "d1", {"userPrincipalName": owner, "deviceName": "LT-LEE", "operatingSystem": "Windows"}


ROLES = ("role_definition", "rd1", {"displayName": "User Administrator"})
INTUNE = ("intune_status", "intune", {"available": True})


def logged(db, tenant_id, *made) -> None:
    base, key = events.root(db), events.tenant_key(db, tenant_id, create=True)
    events.add_audits(base, key, list(made))
    cov = events.coverage(db, tenant_id, "audits")
    cov.since, cov.read_to = int((NOW - timedelta(days=90)).timestamp()), int(NOW.timestamp())
    events.save_coverage(db, tenant_id, cov)


def did(event_id: str, activity: str, days: float, *props, by: str = "sam@msp.example", category="UserManagement"):
    target = ad.target("User", UPN, props=list(props), tid=LEE)
    return ad.event(event_id, category, activity, ago(days), ad.by_user(by), [target])


def record(db, tenant_id, opens=None, **kw):
    return user_profile.leaver_sheet(db, store.get_tenant(db, tenant_id), LEE, NOW, opens, **kw).record


def lines(found) -> list[tuple[str, str, str, str]]:
    return [(s.when, s.area, s.title, s.who) for s in found.steps]


@pytest.fixture
def left(db, two_tenants):
    """Lee's account, read each night: blocked between day 10 and 9, and tidied up over the next days."""
    alpha, _ = two_tenants
    signed_in = {"successfulSignInKnown": True, "lastSuccessfulSignInDateTime": ago(11)}
    for days, state in ((40, True), (10, True), (9, False)):
        read(db, alpha, "users", days, lee(state, SKU, OTHER, **signed_in))
    read(db, alpha, "users", 5, lee(False, OTHER, **signed_in))
    read(db, alpha, "users", 1, lee(False, OTHER, **signed_in))
    role = {"principalId": LEE, "roleName": "User Administrator", "assignment": "active", "privileged": True}
    read(db, alpha, "admin_roles", 10, ("role_assignment", "r1", role))
    read(db, alpha, "admin_roles", 9, ROLES)
    read(db, alpha, "devices", 10, INTUNE, laptop())
    read(db, alpha, "devices", 8, ("intune_status", "intune", {"available": False}))
    read(db, alpha, "devices", 7, INTUNE, laptop())
    read(db, alpha, "devices", 6, INTUNE, laptop("new@contoso.example"))
    box = {"ExternalDirectoryObjectId": LEE, "PrimarySmtpAddress": UPN}
    read(db, alpha, "mailboxes", 8, ("mailbox", LEE, {**box, "RecipientTypeDetails": "UserMailbox"}))
    read(db, alpha, "mailboxes", 7, ("mailbox", LEE, {**box, "RecipientTypeDetails": "SharedMailbox"}))
    db.commit()
    return alpha


def test_each_step_is_dated_between_the_two_reads_that_show_it(db, left):
    found = record(db, left)
    assert lines(found) == [
        ("9 Dec 2026, 12:00 UTC", "Sign-in", "Last signed in", ""),
        ("Between 10 and 11 Dec 2026", "Sign-in", "Sign-in blocked", ""),
        ("Between 10 and 11 Dec 2026", "Admin role", "Removed: User Administrator", ""),
        ("Between 12 and 13 Dec 2026", "Mailbox", "Changed to a shared mailbox", ""),
        ("Between 13 and 14 Dec 2026", "Device", "No longer theirs in Intune: LT-LEE", ""),
        ("Between 11 and 15 Dec 2026", "Licence", "Removed: a licence", ""),
    ]
    assert found.days_since(NOW) == 9 and not found.logged


def test_it_reads_as_far_back_as_the_history_goes(db, left):
    """Each night's own copy goes after 30 days, and the history keeps what changed."""
    before = lines(record(db, left))
    for run in db.execute("SELECT id FROM runs ORDER BY id").fetchall():
        assert state_history.record_run(db, db.execute("SELECT * FROM runs WHERE id = ?", (run["id"],)).fetchone())
    newest = [store.latest_run(db, left, c)["id"] for c in ("users", "mailboxes", "devices", "admin_roles")]
    db.execute(f"DELETE FROM objects WHERE run_id NOT IN ({','.join('?' * len(newest))})", newest)
    assert lines(record(db, left)) == before


def test_the_audit_log_gives_the_time_and_who(db, left):
    licence = ad.prop("AssignedLicense", f"[SkuName=SPB, SkuId={SKU}]", "[]", raw=True)
    logged(
        db,
        left,
        did("a", "Disable account", 9.5),
        did("b", "Update StsRefreshTokenValidFrom Timestamp", 9.4),
        did("c", "Change user license", 6, licence, by="kim@msp.example"),
        did("d", "Remove member from role", 9.3, ad.prop("Role.DisplayName", None, "User Administrator"),
            category="RoleManagement"),
        {**did("e", "Disable account", 9.6), "result": "failure"},
    )  # fmt: skip
    told = {(area, title): (when, by) for when, area, title, by in lines(record(db, left))}
    assert told["Sign-in", "Sign-in blocked"] == ("11 Dec 2026, 00:00 UTC", "sam@msp.example")
    assert told["Sign-in", "Signed out everywhere"][1] == "sam@msp.example"
    assert told["Licence", "Removed: a licence"] == ("14 Dec 2026, 12:00 UTC", "kim@msp.example")
    assert told["Admin role", "Removed: User Administrator"] == ("11 Dec 2026, 04:48 UTC", "sam@msp.example")
    assert told["Device", "No longer theirs in Intune: LT-LEE"][1] == ""


def test_a_password_reset_is_one_step_wherever_it_shows(db, left):
    read(db, left, "users", 0.5, lee(False, OTHER, lastPasswordChangeDateTime=ago(9)))
    logged(db, left, did("a", "Reset user password", 9), did("b", "Reset password (by admin)", 8, by="kim@msp.example"))
    found = [(s.at, s.title, s.who) for s in record(db, left).steps if s.area == "Password"]
    assert found == [
        (NOW - timedelta(days=9), "Password reset", "sam@msp.example"),
        (NOW - timedelta(days=8), "Password reset", "kim@msp.example"),
    ]


def test_two_events_that_could_be_the_one_give_no_time(db, left):
    logged(db, left, did("a", "Disable account", 9.5), did("b", "Disable account", 9.4, by="kim@msp.example"))
    blocked = next(s for s in record(db, left).steps if s.title == "Sign-in blocked")
    assert (blocked.when, blocked.who) == ("Between 10 and 11 Dec 2026", "")


def test_somebody_elses_event_is_never_used(db, left):
    other = did("a", "Disable account", 9.5)
    other["targetResources"][0]["id"] = "0000"
    other["additionalDetails"] = [{"key": "about", "value": LEE}]
    logged(db, left, other)
    assert not any(s.who for s in record(db, left).steps)


def test_only_what_the_reader_can_open(db, left):
    logged(db, left, did("a", "Disable account", 9.5))
    without = record(db, left, opens=lambda key: key not in ("admin-activity", "devices"))
    assert "Device" not in {s.area for s in without.steps} and not any(s.who for s in without.steps)
    assert without.closed and not record(db, left, opens=lambda key: True).closed


def test_what_a_read_could_not_see_is_not_taken_as_gone(db, left):
    db.execute("DELETE FROM runs WHERE collector IN ('devices', 'admin_roles')")
    read(db, left, "devices", 10, INTUNE, laptop())
    read(db, left, "devices", 2, ("intune_status", "intune", {"available": False}))
    role = {"principalId": LEE, "roleName": "User Administrator", "assignment": "active"}
    read(db, left, "admin_roles", 10, ("role_assignment", "r1", role))
    read(db, left, "admin_roles", 2, ROLES, status="partial")
    assert not {"Device", "Admin role"} & {s.area for s in record(db, left).steps}


def test_a_phone_listed_under_its_owners_name_is_not_removed(db, left):
    phone = {"FriendlyName": "Lee's iPhone", "DeviceType": "iPhone"}
    read(db, left, "mobile_devices", 9, ("mobile_device", "p1", {**phone, "mailboxId": LEE}))
    read(db, left, "mobile_devices", 8, ("mobile_device", "p1", {**phone, "mailboxId": "Lee Marsh"}))
    assert "Phone" not in {s.area for s in record(db, left).steps}
    read(db, left, "mobile_devices", 7)
    db.execute("DELETE FROM runs WHERE collector = 'mobile_devices' AND finished_at = ?", (ago(8),))
    phones = [s for s in record(db, left).steps if s.area == "Phone"]
    assert len(phones) == 1 and phones[0].title.startswith("Removed from the mailbox: ")


def test_an_account_blocked_since_the_first_read_says_by_when(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, "users", 20, lee(False))
    assert lines(record(db, alpha)) == [("On or before 30 Nov 2026", "Sign-in", "Sign-in blocked", "")]


def test_a_blocked_shared_mailbox_is_not_a_leaver(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, "users", 20, lee(False))
    box = {"ExternalDirectoryObjectId": LEE, "PrimarySmtpAddress": UPN, "RecipientTypeDetails": "SharedMailbox"}
    read(db, alpha, "mailboxes", 20, ("mailbox", LEE, box))
    assert record(db, alpha) is None


def test_the_page_and_the_sheet_show_it(app, client, db, left):
    profile = user_profile.build(db, store.get_tenant(db, left), LEE, NOW)
    part = next(p for p in profile.parts if p.key == "leaver-record")
    assert profile.parts[1] is part and part.title == TITLE and part.summary == "5 steps"
    left_open = len(user_profile.leaver_sheet(db, store.get_tenant(db, left), LEE, NOW).checklist.left_open)
    assert dict(part.facts)["Still open"] == f"{left_open} thing, 9 days after sign-in was blocked"
    sheet = user_profile.leaver_sheet(db, store.get_tenant(db, left), LEE, NOW)
    options = {"pdf": False, "print_view": True, "print_name": "x", "pdf_available": False, "css_href": "/x.css"}
    with app.test_request_context():
        html = render_template("reports/leaver.html", sheet=sheet, **options)
    assert TITLE in html and "Between 10 and 11 Dec 2026" in html
    role_user(db, "tech", "second_line", tenants=(left,))
    login(client, "tech")
    assert TITLE in client.get(f"/tenants/{left}/users/{LEE}").get_data(as_text=True)


def test_an_allowed_account_has_it_only_when_asked(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, "users", 20, lee(True))
    tenant = store.get_tenant(db, alpha)
    assert not [p for p in user_profile.build(db, tenant, LEE, NOW).parts if p.key == "leaver-record"]
    part = next(p for p in user_profile.build(db, tenant, LEE, NOW, leaver=True).parts if p.key == "leaver-record")
    assert part.summary == "Nothing recorded" and "last 30 days" in part.empty


def test_the_names_of_the_activities_are_as_they_are_compared():
    for name in (*leaver_record.SIGN_OUT, *leaver_record.PASSWORD):
        assert name == leaver_record.adminactivity._norm(name)
