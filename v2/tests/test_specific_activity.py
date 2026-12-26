"""The activity reports (reports/specific/activity.py): each change in the directory audit log is in the reports that
ask for it and in no other, once, and what wasn't read is never called nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import directory_access as access
from officesentry import directory_changes as changes
from officesentry import directory_objects as objects
from officesentry import events, store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests.adminactivitydata import (
    ADMIN,
    APP_ROLE,
    CA_ON,
    CONSENT,
    SECRET_ADDED,
    by_app,
    by_user,
    event,
    prop,
    target,
)

DAY, HOUR, MINUTE = 1.0, 1 / 24, 1 / 1440
# test_activity_people.py has the ones about who makes the changes.
OURS = [e for e in ENTRIES.values() if e.report.startswith("log-") and e.report not in ("log-who", "log-history")]


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")


def person(name: str, *props, tid: str = "") -> dict:
    return target("User", None, f"{name}@x.com", props, tid=tid or f"id-{name}@x.com")


@pytest.fixture
def log(db, two_tenants):
    """Writes events to the client's history, as if the log had been read for ``days``, and gives an entry's rows."""
    tenant = two_tenants[0]

    class Log:
        tenant_id = tenant

        def write(self, *found, days=400, gaps=(), window=None):
            run = store.enqueue_run(db, tenant, "admin_activity")
            store.add_objects(db, run, "audit_window", [("window", window or {"available": True})])
            store.finish_run(db, run, "succeeded")
            store.finish_run(db, store.enqueue_run(db, tenant, "users"), "succeeded")
            base, key = events.root(db), events.tenant_key(db, tenant, create=True)
            events.add_audits(base, key, [e | {"id": f"{n}"} for n, e in enumerate(found)])
            now = int(datetime.now(UTC).timestamp())
            cov = events.coverage(db, tenant, "audits")
            cov.since, cov.read_to, cov.gaps = now - days * 86400, now, [list(g) for g in gaps]
            events.save_coverage(db, tenant, cov)
            return self

        def report(self, key, tenant_id=tenant):
            return data_reports.build(
                db, store.get_tenant(db, tenant_id), key, datetime.now(UTC) + timedelta(seconds=5),
                opens=data_reports.everything,
            )  # fmt: skip

        def found(self, key):
            return judge(self.report(ENTRIES[key].report), ENTRIES[key])

        def rows(self, key, column="Account"):
            found = self.found(key)
            assert not found.problem, found.problem
            at = found.section.columns.index(column)
            return [str(found.section.rows[r][at]) for r in found.rows]

    return Log()


def user_event(activity, when, by, who, *props, **more):
    return event("e", "UserManagement", activity, ago(when), by, [person(who, *props)], **more)


def role_event(activity, when, by, who, role="Exchange Administrator", kind="User", **more):
    holder = person(who) if kind == "User" else target(kind, who, tid=f"id-{who}")
    holder = holder | {"modifiedProperties": [prop("Role.DisplayName", role)]}
    return event("r", "RoleManagement", activity, ago(when), by, [target("Role", role, tid="role"), holder], **more)


BOSS = by_user(ADMIN)


# -- Accounts ------------------------------------------------------------------------------------


def test_accounts_are_in_the_reports_that_ask_for_them(log):
    log.write(
        user_event("Add user", 20, BOSS, "ann"),
        user_event("Add user", 19, by_user("Sync_DC1_abc@x.onmicrosoft.com"), "synced"),
        user_event("Add user", 18, by_app("HR Joiner"), "joiner"),
        user_event("Delete user", 17, BOSS, "gone"),
        user_event("Delete user", 16, by_user("Sync_DC1_abc@x.onmicrosoft.com"), "moved"),
        user_event("Delete user", 15, BOSS, "guest_out.example#EXT#"),
        user_event("Hard Delete user", 14, BOSS, "gone"),
        user_event("Restore user", 13, BOSS, "moved"),
        user_event("Disable account", 12, BOSS, "leaver"),
        user_event("Enable account", 11, BOSS, "leaver"),
        user_event("Disable account", 10, BOSS, "protected", result="failure", reason="Insufficient privileges"),
        user_event("Change user license", 9, BOSS, "ann"),
        user_event("Delete user", 380, BOSS, "last-year"),
    )
    assert len(log.rows("changes-accounts")) == 10
    assert log.rows("changes-accounts-created") == ["joiner@x.com", "synced@x.com", "ann@x.com"]
    assert log.rows("changes-accounts-deleted") == ["guest_out.example#EXT#@x.com", "moved@x.com", "gone@x.com"]
    assert log.rows("changes-guests-deleted") == ["guest_out.example#EXT#@x.com"]
    assert log.rows("changes-accounts-deleted-for-good") == ["gone@x.com"]
    assert log.rows("changes-accounts-restored") == ["moved@x.com"]
    assert log.rows("changes-accounts-blocked") == log.rows("changes-accounts-unblocked") == ["leaver@x.com"]
    assert log.rows("changes-accounts-by-app") == ["joiner@x.com"]
    assert log.rows("changes-accounts-by-sync") == ["moved@x.com", "synced@x.com"]
    assert log.rows("changes-accounts-sync-deleted") == ["moved@x.com"]
    assert log.rows("changes-accounts-failed", "Why it didn't work") == ["Insufficient privileges"]


def test_a_deleted_account_has_the_name_it_had(log):
    log.write(user_event("Delete user", 3, BOSS, "3f2504e04f8911d39a0c0305e82c3301ann"))
    assert log.rows("changes-accounts-deleted") == ["ann@x.com"]


def test_an_account_that_did_not_last(log):
    log.write(
        user_event("Add user", 9, BOSS, "test"),
        user_event("Delete user", 9 - 3 * HOUR, by_user("other@x.com"), "test"),
        user_event("Add user", 30, BOSS, "stayed"),
        user_event("Delete user", 20, BOSS, "stayed"),
    )
    assert log.rows("changes-accounts-short") == ["test@x.com"]
    assert log.rows("changes-accounts-short", "Lasted") == ["3 hours"]
    assert log.rows("changes-accounts-short", "Deleted by") == ["other@x.com"]


def test_details_are_a_row_each_and_a_phone_number_is_never_one(log):
    said = [
        prop("Department", ["Sales"], ["Support"]),
        prop("JobTitle", ["Lead"], []),
        prop("Mobile", ["+44 7700 900123"], ["+44 7700 900999"]),
        prop("Included Updated Properties", "Department, JobTitle, Mobile"),
    ]
    log.write(
        user_event("Update user", 5, BOSS, "ann", *said),
        user_event("Update user", 4, BOSS, "bob", prop("UserPrincipalName", ["bob@x.com"], ["rob@x.com"])),
        user_event("Update user", 3, BOSS, "cat", prop("UserType", ["Member"], ["Guest"])),
        user_event("Update user", 2, BOSS, "dan", prop("LastDirSyncTime", ["2026"], ["2025"])),
        event("m", "UserManagement", "Set user manager", ago(1), BOSS, [person("eve"), person("boss")]),
        user_event("Update user", 100, BOSS, "old", prop("Department", ["A"], ["B"])),
    )
    assert log.rows("changes-jobs", "Detail") == ["Manager", "Department", "Job title"]
    assert log.rows("changes-jobs", "Before") == ["", "Support", ""]
    assert log.rows("changes-jobs", "After") == ["boss@x.com", "Sales", "Lead"]
    assert log.rows("changes-sign-in-names", "Before") == ["rob@x.com"]
    assert log.rows("changes-guest-to-member") == ["cat@x.com"]
    assert log.rows("changes-member-to-guest") == []
    assert log.rows("changes-phones") == ["ann@x.com"]
    assert "7700" not in str([s.rows for s in log.report("log-account-details").sections])


# -- Passwords and sign-in methods ---------------------------------------------------------------


def test_one_reset_is_one_row(log):
    """The password service and the directory each write one, the second by an account of Microsoft's."""
    service = by_user("fim_password_service@support.onmicrosoft.com")
    log.write(
        user_event("Reset password (self-service)", 5, by_user("ann@x.com"), "ann"),
        user_event("Reset user password", 5 - MINUTE / 2, service, "ann"),
        user_event("Reset password (by admin)", 4, BOSS, "bob"),
        user_event("Reset user password", 4 - MINUTE / 2, service, "bob"),
        user_event("Reset user password", 3, BOSS, "cat"),
        user_event("Reset user password", 3 - MINUTE / 2, BOSS, "cat"),
        user_event("Change password (self-service)", 2, by_user("dan@x.com"), "dan"),
        user_event(
            "Reset password (self-service)", 1, by_user("eve@x.com"), "eve", result="failure", reason="Too weak"
        ),
    )
    assert log.rows("changes-passwords-self") == ["ann@x.com"]
    assert log.rows("changes-passwords-admin") == ["cat@x.com", "cat@x.com", "bob@x.com"]
    assert log.rows("changes-passwords-admin", "By")[2] == ADMIN
    assert log.rows("changes-passwords-changed") == ["dan@x.com"]
    assert log.rows("changes-passwords-failed") == ["eve@x.com"]


def test_methods_say_which_and_what_stands_out(log):
    def said(activity, when, who, reason, by=None):
        return user_event(activity, when, by or by_user(f"{who}@x.com"), who, reason=reason)

    log.write(
        user_event("Reset password (by admin)", 10, BOSS, "ann"),
        said("User registered security info", 10 - 2 * HOUR, "ann", "User registered Mobile Phone SMS"),
        said("User registered security info", 8.5, "ann", "User registered Authenticator App with Notification"),
        said("User deleted security info", 6, "bob", "User deleted Mobile Phone"),
        said("User registered security info", 6 - 20 * MINUTE, "bob", "User registered Mobile Phone SMS"),
        said("Admin registered security info", 5, "cat", "Admin registered phone method for user", BOSS),
        user_event("Admin registered temporary access pass method for user", 4, BOSS, "cat"),
        user_event("Add Passkey (device-bound)", 3, by_user("dan@x.com"), "dan"),
        user_event("Suspicious activity reported", 2, by_user("dan@x.com"), "dan"),
    )
    assert log.rows("changes-methods-added", "Method") == [
        "Mobile Phone SMS",
        "Authenticator App with Notification",
        "Mobile Phone SMS",
    ]
    assert log.rows("changes-methods-after-reset") == ["ann@x.com"]
    assert log.rows("changes-methods-swapped") == ["bob@x.com", "bob@x.com"]
    assert log.rows("changes-methods-admin", "Method") == ["Phone"]
    assert log.rows("changes-methods-pass") == ["cat@x.com"]
    assert log.rows("changes-methods-passwordless", "Method") == ["Passkey"]
    assert log.rows("changes-prompts-reported") == ["dan@x.com"]


# -- Admin roles ---------------------------------------------------------------------------------


def test_roles_given_to_whom_and_how(log):
    pim = by_app("MS-PIM")
    log.write(
        role_event("Add member to role", 20, BOSS, "ann", "Global Administrator"),
        role_event("Add member to role", 19, BOSS, "guest_out.example#EXT#"),
        role_event("Add member to role", 18, BOSS, "Backup App", kind="ServicePrincipal"),
        role_event("Add member to role", 17, BOSS, "brief"),
        role_event("Remove member from role", 17 - 3 * HOUR, BOSS, "brief"),
        # Switched on through PIM: its own record, then the directory's, and the same again when it ends.
        role_event("Add member to role completed (PIM activation)", 10, by_user("pat@x.com"), "pat"),
        role_event("Add member to role", 10 - MINUTE / 2, pim, "pat"),
        role_event("Remove member from role (PIM activation expired)", 9.8, pim, "pat"),
        role_event("Remove member from role", 9.8 - MINUTE / 2, pim, "pat"),
        # Given outside PIM, which notices later.
        role_event("Add member to role", 6, BOSS, "round"),
        role_event("Add member to role outside of PIM (permanent)", 5.9, pim, "round"),
        role_event("Add member to role request denied (PIM activation)", 3, BOSS, "pat"),
        role_event(
            "Add member to role", 2, by_user("mallory@x.com"), "mallory", result="failure", reason="Not allowed"
        ),
        event("g", "GroupManagement", "Add member to role", ago(1), BOSS, [person("not-a-role")]),
    )
    given = ["round@x.com", "brief@x.com", "Backup App", "guest_out.example#EXT#@x.com", "ann@x.com"]
    assert log.rows("changes-roles-given") == given
    assert log.rows("changes-roles-global") == ["ann@x.com"]
    assert log.rows("changes-roles-guests") == ["guest_out.example#EXT#@x.com"]
    assert log.rows("changes-roles-apps") == ["Backup App"]
    assert log.rows("changes-roles-brief") == log.rows("changes-roles-taken") == ["brief@x.com"]
    assert log.rows("changes-roles-outside-pim") == ["round@x.com"]
    assert log.rows("changes-roles-activated") == log.rows("changes-roles-refused") == ["pat@x.com"]
    assert log.rows("changes-roles-failed", "Why it didn't work") == ["Not allowed"]


# -- Everything else in the directory ------------------------------------------------------------


def policy_event(when, new, old=None, activity="Update conditional access policy"):
    said = prop("ConditionalAccessPolicy", new, old)
    return event("p", "Policy", activity, ago(when), BOSS, [target("Policy", "MFA for all", props=[said], tid="ca1")])


def test_policies_say_what_changed_and_how_long_they_were_off(log):
    users = {"includeUsers": ["All"], "excludeUsers": ["u1"]}
    more = CA_ON | {"conditions": {"users": users | {"excludeUsers": ["u1", "u2"]}}}
    plain = CA_ON | {"conditions": {"users": users}}
    off, watching = plain | {"state": "disabled"}, plain | {"state": "enabledForReportingButNotEnforced"}
    log.write(
        policy_event(30, plain, activity="Add conditional access policy"),
        policy_event(20, off, plain),
        policy_event(19, plain, off),
        policy_event(10, more, plain),
        policy_event(5, watching, more),
        event("n", "Policy", "Update named location", ago(3), BOSS, [target("Policy", "Head office")]),
    )
    on = "Policy or place"
    assert len(log.rows("changes-ca", on)) == 6
    assert log.rows("changes-ca-added", on) == log.rows("changes-ca-off", on) == ["MFA for all"]
    assert log.rows("changes-ca-off", "After") == ["State: Off"]
    assert log.rows("changes-ca-on", "Before") == ["State: Off"]
    assert len(log.rows("changes-ca-report-only", on)) == 1
    assert log.rows("changes-ca-exceptions", "After") == ["Users excluded: u1, u2"]
    assert log.rows("changes-ca-places", on) == ["Head office"]
    assert log.rows("changes-ca-times-off", "Off for") == ["Still off", "24 hours"]
    assert log.rows("changes-ca-still-off", "Off for") == ["Still off"]


def test_a_setting_never_shows_what_could_be_a_secret(log):
    def setting(when, activity, name, *props):
        return event("s", "DirectoryManagement", activity, ago(when), BOSS, [target("Other", name, props=props)])

    log.write(
        setting(9, "Set password policy", "x.com", prop("PasswordValidityPeriodDays", ["2147483647"], ["90"])),
        setting(8, "Set federation settings on domain", "x.com", prop("SigningCertificate", "MIIC-HIDE", "MIIC-HIDE2")),
        setting(7, "Update company settings", "Settings", prop("SharedSecret", "HIDE-me"), prop("Mode", {"a": "HIDE"})),
        setting(
            6, "Update authorization policy", "Rules", prop("AllowInvitesFrom", "everyone", "adminsAndGuestInviters")
        ),
        setting(5, "Add unverified domain", "new.com"),
        setting(4, "Add member to restricted management administrative unit", "Board"),
        setting(3, "Set Company Information", "x", prop("Included Updated Properties", "")),
    )
    assert log.rows("changes-settings-passwords", "Before") == ["Password validity period days: 90"]
    assert log.rows("changes-domains-sign-in", "Details changed") == ["Signing certificate"]
    assert log.rows("changes-settings-people-may", "After") == ["Allow invites from: everyone"]
    assert log.rows("changes-domains-added", "On") == ["new.com"]
    assert log.rows("changes-role-rules-units", "On") == ["Board"]
    assert log.rows("changes-settings-company", "On") == []  # Microsoft writes one of these when nothing changed
    assert "HIDE" not in str([s.rows for s in log.report("log-settings").sections])


def test_apps_approved_changed_and_given_out(log):
    def app(when, activity, *props, kind="Application", name="Payroll", first=()):
        found = [*first, target(kind, name, props=props, tid="app-1")]
        return event("a", "ApplicationManagement", activity, ago(when), BOSS, found)

    def address(url):
        return [{"AddressType": 0, "Address": url}]

    given = [prop("User.UPN", "ann@x.com")]
    log.write(
        CONSENT,
        APP_ROLE,
        SECRET_ADDED,
        app(20, "Add application"),
        app(19, "Update application", prop("AppAddress", address("https://b.example"), address("https://a.example"))),
        app(18, "Update application", prop("SignInAudience", ["AzureADMultipleOrgs"], ["AzureADMyOrg"])),
        app(17, "Update service principal", prop("AccountEnabled", [False], [True]), kind="ServicePrincipal"),
        app(16, "Update service principal", prop("Included Updated Properties", ""), kind="ServicePrincipal"),
        app(15, "Add owner to application", first=[person("ann")]),
        event(
            "g", "UserManagement", "Add app role assignment grant to user", ago(14), BOSS,
            [target("ServicePrincipal", "Payroll", props=given), person("ann")],
        ),
        event(
            "d", "ApplicationManagement", "Remove delegated permission grant", ago(13), BOSS,
            [target("ServicePrincipal", "Microsoft Graph", props=[
                prop("DelegatedPermissionGrant.Scope", "User.Read", "User.Read Mail.Read"),
                prop("ServicePrincipal.DisplayName", "Mail Sync Pro"),
            ])],
        ),
    )  # fmt: skip
    assert len(log.rows("changes-apps", "App")) == 9
    assert log.rows("changes-apps-for-all", "App") == ["Mail Sync Pro"]
    assert log.rows("changes-apps-own-access", "Detail") == ["Mail.ReadWrite on Microsoft Graph"]
    assert sorted(log.rows("changes-apps-powerful", "Change")) == ["Approved for everyone", "Given access of its own"]
    assert log.rows("changes-apps-secrets", "App") == ["Payroll Sync"]
    assert log.rows("changes-apps-secrets-gone", "App") == []
    assert log.rows("changes-apps-registered", "App") == ["Payroll"]
    assert log.rows("changes-apps-addresses", "After") == ["https://b.example"]
    assert log.rows("changes-apps-opened", "Change") == ["App switched off", "Opened to other organisations"]
    assert log.rows("changes-apps-owners", "Detail") == ["ann@x.com"]
    assert log.rows("changes-apps-permission-gone", "App") == ["Mail Sync Pro"]
    assert log.rows("changes-apps-permission-gone", "Detail") == ["Mail.Read"]
    assert log.rows("changes-app-people-given", "Person or group") == ["ann@x.com"]
    assert log.rows("changes-app-people-given", "App") == ["Payroll"]


def test_groups_and_who_joined_them(log, db):
    def group(when, activity, *props, first=()):
        return event(
            "g", "GroupManagement", activity, ago(when), BOSS, [*first, target("Group", "Sales", props=props, tid="g1")]
        )

    def member(when, activity, who, group_id="g1", name="Sales"):
        # As Microsoft writes it: the group's name is only in the details.
        said = [prop("Group.ObjectID", group_id), prop("Group.DisplayName", name)]
        return event(
            "m", "GroupManagement", activity, ago(when), BOSS, [person(who, *said), target("Group", None, tid=group_id)]
        )

    log.write(
        group(20, "Add group"),
        group(19, "Update group", prop("DisplayName", ["Sales"], ["Sale"]), prop("MembershipRule", ["b"], ["a"])),
        group(18, "Update group", prop("Visibility", ["Public"], ["Private"])),
        group(17, "Update group", prop("Included Updated Properties", "")),
        group(16, "Remove owner from group", first=[person("ann")]),
        group(15, "Delete group"),
        member(9, "Add member to group", "ann"),
        member(8, "Remove member from group", "ann"),
        member(7, "Add member to group", "guest_out.example#EXT#", "g2", "Admins"),
        member(100, "Add member to group", "long-ago"),
    )
    run = store.enqueue_run(db, log.tenant_id, "admin_roles")
    store.add_objects(db, run, "role_assignment", [("r1", {"principalId": "g2", "roleName": "User Administrator"})])
    store.finish_run(db, run, "succeeded")
    assert log.rows("changes-groups-created", "Group") == log.rows("changes-groups-deleted", "Group") == ["Sales"]
    assert log.rows("changes-groups-renamed", "Before") == ["Sale"]
    assert log.rows("changes-groups-rule", "After") == ["b"]
    assert log.rows("changes-groups-public", "Group") == ["Sales"]
    assert log.rows("changes-groups-owners", "Owner") == ["ann@x.com"]
    assert log.rows("changes-members", "Group") == ["Admins", "Sales", "Sales"]
    assert log.rows("changes-members-removed") == ["ann@x.com"]
    guest = "guest_out.example#EXT#@x.com"
    assert log.rows("changes-members-guests") == log.rows("changes-members-admin") == [guest]


def test_guests_by_who_invited_them_and_where_they_are_from(log):
    def invited(when, who, by=BOSS, activity="Invite external user"):
        found = user_event(activity, when, by, who)
        name = who.removesuffix("#EXT#").replace("_", "@")
        return found | {"additionalDetails": [{"key": "InvitedUserEmailAddress", "value": name}]}

    log.write(
        invited(9, "ann_out.example#EXT#"),
        invited(8, "bob_out.example#EXT#", by_user("ann_out.example#EXT#@x.com")),
        invited(7, "ann_out.example#EXT#", activity="Redeem external user invite"),
    )
    assert log.rows("changes-guests-invited", "Organisation") == ["out.example", "out.example"]
    assert log.rows("changes-guests-new-organisations", "Guest") == ["ann_out.example#EXT#@x.com"]
    assert log.rows("changes-guests-by-guests", "Guest") == ["bob_out.example#EXT#@x.com"]
    assert log.rows("changes-guests-accepted", "Guest") == ["ann_out.example#EXT#@x.com"]


def test_devices_and_who_read_their_keys(log):
    def device(when, activity, *also):
        return event("d", "Device", activity, ago(when), BOSS, [target("Device", "LAPTOP-1", tid="d1"), *also])

    log.write(
        device(9, "Add device"),
        device(8, "Add registered owner to device", person("ann")),
        device(7, "Read BitLocker key"),
        device(6, "Recover device local administrator password"),
        device(5, "Update device"),
        device(4, "Delete device"),
    )
    assert len(log.rows("changes-devices", "Device")) == 5
    assert log.rows("changes-devices-hands", "Person") == ["ann@x.com"]
    assert log.rows("changes-devices-keys-read", "By") == log.rows("changes-devices-local-read", "By") == [ADMIN]


# -- Every question, seen to find what it asks for -------------------------------------------------


def _user(activity, by=BOSS, *props, **more):
    return lambda name, when: [user_event(activity, when, by, name, *props, **more)]


def _role(activity, by=BOSS, **more):
    return lambda name, when: [role_event(activity, when, by, name, **more)]


def _thing(activity, kind, *props, category="Any", by=BOSS, **more):
    return lambda name, when: [
        event("t", category, activity, ago(when), by, [target(kind, name, props=props, tid=name)], **more)
    ]


def _app(activity, kind, *props):
    return _thing(activity, kind, *props, category="ApplicationManagement")


def _joined(activity, group="g-plain", who="{}"):
    def made(name, when):
        said = [prop("Group.ObjectID", group), prop("Group.DisplayName", f"Group {group}")]
        found = [person(who.format(name), *said), target("Group", None, tid=group)]
        return [event("j", "GroupManagement", activity, ago(when), BOSS, found)]

    return made


def _policy(activity, new=None, old=None):
    def made(name, when):
        said = [prop("ConditionalAccessPolicy", CA_ON | (new or {}), None if old is None else CA_ON | old)]
        return [event("p", "Policy", activity, ago(when), BOSS, [target("Policy", name, props=said, tid=name)])]

    return made


def _then(first, second, gap):
    return lambda name, when: [*first(name, when), *second(name, when - gap)]


def _setting(change):
    """The settings Microsoft has an event of this kind for, each by its own name."""
    return lambda name, when: [_thing(n, "Policy")(name, when)[0] for n in objects.SETTINGS[change]]


SYNC, AN_APP = by_user("Sync_DC1_abc@x.onmicrosoft.com"), by_app("HR Joiner")
EDIT, REFUSED = "Update user", {"result": "failure", "reason": "Not allowed"}
UPDATE_CA, NOBODY_LEFT_OUT = "Update conditional access policy", {"conditions": {"users": {"excludeUsers": []}}}
SOMEBODY_LEFT_OUT = {"conditions": {"users": {"excludeUsers": ["u9"]}}}
ADDED_METHOD = _user("User registered security info", reason="User registered Mobile Phone SMS")
ADDRESSES = [[{"Address": "https://new.example"}], [{"Address": "https://old.example"}]]
CONSENTED = CONSENT["targetResources"][0]["modifiedProperties"]
FOR_ONE = [prop("ConsentContext.IsAdminConsent", "False"), prop("ConsentContext.OnBehalfOfAll", "False")]
A_KEY, NO_KEY = "[KeyIdentifier=k1,KeyType=Password,KeyUsage=Verify,DisplayName=One]", []
SWITCHED_OFF = prop("AccountEnabled", [False], [True])
GIVEN_ROLE = "Add app role assignment to service principal"
CERTIFICATES = "Update application – Certificates and secrets management "
OWN_ACCESS = [prop("AppRole.Value", "User.Read.All"), prop("ServicePrincipal.DisplayName", "changes-apps-own-access")]


# Each entry: what Microsoft writes when what it asks about happens to something with the entry's own name.
def _support(activity):
    return _thing(activity, "Request", category="MicrosoftSupportAccessManagement")


def _guest_from(home, accepts=False):
    """A guest invited from an organisation nobody came from before."""

    def made(name, when):
        guest = f"guest_{home}.example#EXT#"
        invited = [user_event("Invite external user", when, BOSS, guest)]
        return invited + [user_event("Redeem external user invite", when - 1, BOSS, guest)] * accepts

    return made


CASES = {
    "changes-accounts-created": _user("Add user"),
    "changes-accounts-deleted": _user("Delete user"),
    "changes-accounts-deleted-for-good": _user("Hard Delete user"),
    "changes-accounts-restored": _user("Restore user"),
    "changes-accounts-blocked": _user("Disable account"),
    "changes-accounts-unblocked": _user("Enable account"),
    "changes-guests-deleted": lambda name, when: [user_event("Delete user", when, BOSS, f"{name}_out.example#EXT#")],
    "changes-accounts-short": _then(_user("Add user"), _user("Delete user"), 1.0),
    "changes-accounts-by-app": _user("Add user", AN_APP),
    "changes-accounts-by-sync": _user("Add user", SYNC),
    "changes-accounts-sync-deleted": _user("Delete user", SYNC),
    "changes-accounts-failed": _user("Delete user", **REFUSED),
    "changes-sign-in-names": _user(EDIT, BOSS, prop("UserPrincipalName", ["b@x.com"], ["a@x.com"])),
    "changes-names": _user(EDIT, BOSS, prop("DisplayName", ["B"], ["A"])),
    "changes-jobs": _user(EDIT, BOSS, prop("JobTitle", ["B"], ["A"])),
    "changes-email-addresses": _user(EDIT, BOSS, prop("ProxyAddresses", ["smtp:b@x.com"], [])),
    "changes-phones": _user(EDIT, BOSS, prop("Mobile", ["1"], ["2"])),
    "changes-guest-to-member": _user(EDIT, BOSS, prop("UserType", ["Member"], ["Guest"])),
    "changes-member-to-guest": _user(EDIT, BOSS, prop("UserType", ["Guest"], ["Member"])),
    "changes-details-by-app": _user(EDIT, AN_APP, prop("Department", ["B"], ["A"])),
    "changes-details-by-sync": _user(EDIT, SYNC, prop("Department", ["B"], ["A"])),
    "changes-passwords-admin": _user("Reset user password"),
    "changes-passwords-self": _user("Reset password (self-service)"),
    "changes-passwords-changed": _user("Change user password"),
    "changes-passwords-must-change": _user("Set force change user password"),
    "changes-passwords-unlocked": _user("Unlock user account (self-service)"),
    "changes-passwords-stopped": _user("Blocked from self-service password reset"),
    "changes-signed-out": _user("Update StsRefreshTokenValidFrom Timestamp"),
    "changes-app-passwords": _user("Create application password for user"),
    "changes-passwords-failed": _user("Reset user password", **REFUSED),
    "changes-methods-added": ADDED_METHOD,
    "changes-methods-admin": _user("Admin registered security info"),
    "changes-methods-removed": _user("User deleted security info"),
    "changes-methods-after-reset": _then(_user("Reset user password"), ADDED_METHOD, HOUR),
    "changes-methods-swapped": _then(_user("Admin deleted security info"), ADDED_METHOD, 10 * MINUTE),
    "changes-methods-pass": _user("Admin registered temporary access pass method for user"),
    "changes-methods-default": _user("User changed default security info"),
    "changes-methods-passwordless": _user("Add Windows Hello for Business credential"),
    "changes-methods-passwordless-gone": _user("Delete Passkey (device-bound)"),
    "changes-per-user-mfa": _user("Disable Strong Authentication"),
    "changes-mfa-asked-again": _user("Restore multifactor authentication on all remembered devices"),
    "changes-prompts-reported": _user("Fraud reported - no action taken"),
    "changes-mfa-bypass": _user("Add bypass user"),
    "changes-roles-given": _role("Add member to role"),
    "changes-roles-global": _role("Add member to role", role="Global Administrator"),
    "changes-roles-taken": _role("Remove member from role"),
    "changes-roles-eligible": _role("Add eligible member to role"),
    "changes-roles-guests": lambda name, when: _role("Add member to role")(f"{name}_out.example#EXT#", when),
    "changes-roles-apps": _role("Add member to role", kind="ServicePrincipal"),
    "changes-roles-groups": _role("Add member to role", kind="Group"),
    "changes-roles-outside-pim": _role("Add member to role outside of PIM (permanent)"),
    "changes-roles-brief": _then(_role("Add member to role"), _role("Remove member from role"), HOUR),
    "changes-roles-activated": _role("Add member to role completed (PIM activation)"),
    "changes-roles-approved": _role("Add member to role request approved (PIM activation)"),
    "changes-roles-refused": _role("PIM activation request expired"),
    "changes-roles-failed": _role("Add member to role", **REFUSED),
    "changes-ca-added": _policy("Add conditional access policy"),
    "changes-ca-off": _policy(UPDATE_CA, {"state": "disabled"}, {}),
    "changes-ca-report-only": _policy(UPDATE_CA, {"state": "enabledForReportingButNotEnforced"}, {"state": "disabled"}),
    "changes-ca-on": _policy(UPDATE_CA, {}, {"state": "disabled"}),
    "changes-ca-deleted": _policy("Delete conditional access policy"),
    "changes-ca-exceptions": _policy(UPDATE_CA, SOMEBODY_LEFT_OUT, NOBODY_LEFT_OUT),
    "changes-ca-times-off": _then(
        _policy(UPDATE_CA, {"state": "disabled"}, {}), _policy(UPDATE_CA, {}, {"state": "disabled"}), 1.0
    ),
    "changes-ca-still-off": _policy(UPDATE_CA, {"state": "disabled"}, {"state": "enabled"}),
    "changes-ca-places": _thing("Add named location", "Policy"),
    "changes-ca-failed": _thing(UPDATE_CA, "Policy", **REFUSED),
    "changes-settings-people-may": _setting("What people may do"),
    "changes-settings-passwords": _setting("Password rules"),
    "changes-settings-group-rules": _setting("Group rules"),
    "changes-settings-app-rules": _setting("App approval rules"),
    "changes-settings-device-rules": _setting("Device joining rules"),
    "changes-settings-organisations": _setting("Trust with other organisations"),
    "changes-settings-sign-in-page": _setting("Sign-in page"),
    "changes-settings-sync": _setting("Directory sync"),
    "changes-settings-local-sign-in": _setting("Sign-in through the local server"),
    "changes-settings-company": _thing("Set Company Information", "Directory", prop("DisplayName", ["B"], ["A"])),
    "changes-settings-directory": _setting("Directory settings"),
    "changes-settings-advice": _setting("Microsoft's advice dismissed"),
    "changes-settings-failed": _thing("Set password policy", "Domain", **REFUSED),
    "changes-domains-added": _setting("Domain added"),
    "changes-domains-removed": _setting("Domain removed"),
    "changes-domains-sign-in": _setting("How a domain signs in"),
    "changes-partners": _setting("Partners"),
    "changes-rules-methods": _setting("Sign-in methods allowed"),
    "changes-rules-strengths": _setting("MFA strengths"),
    "changes-rules-defaults": _setting("Security defaults"),
    "changes-rules-certificates": _setting("Certificate sign-in"),
    "changes-rules-risk": _setting("Risk policies"),
    "changes-rules-cut-off": _setting("How fast access is cut off"),
    "changes-rules-web": _setting("Web and private access"),
    "changes-terms": _setting("Terms of use"),
    "changes-terms-accepted": _setting("Terms accepted"),
    "changes-terms-declined": _setting("Terms declined"),
    "changes-role-rules-pim": _setting("PIM settings"),
    "changes-role-rules-custom": _setting("Custom roles"),
    "changes-role-rules-warnings": _setting("PIM warnings"),
    "changes-role-rules-azure": _setting("Admin of all Azure"),
    "changes-role-rules-units": _setting("Administrative units"),
    "changes-apps-for-all": _app("Consent to application", "ServicePrincipal", *CONSENTED),
    "changes-apps-for-one": _app("Consent to application", "ServicePrincipal", *FOR_ONE),
    "changes-apps-own-access": _app(GIVEN_ROLE, "ServicePrincipal", *OWN_ACCESS),
    "changes-apps-powerful": _app("Consent to application", "ServicePrincipal", *CONSENTED),
    "changes-apps-permission-gone": _thing(
        "Remove app role assignment from service principal", "ServicePrincipal",
        prop("ServicePrincipal.DisplayName", None, "changes-apps-permission-gone"),
    ),
    "changes-apps-secrets": _app(CERTIFICATES, "Application", prop("KeyDescription", [A_KEY], NO_KEY)),
    "changes-apps-secrets-gone": _app(CERTIFICATES, "Application", prop("KeyDescription", NO_KEY, [A_KEY])),
    "changes-apps-owners": _thing("Remove owner from service principal", "ServicePrincipal"),
    "changes-apps-registered": _thing("Add application", "Application"),
    "changes-apps-first": _thing("Add service principal", "ServicePrincipal"),
    "changes-apps-addresses": _thing("Update application", "Application", prop("AppAddress", *ADDRESSES)),
    "changes-apps-opened": _thing("Update service principal", "ServicePrincipal", SWITCHED_OFF),
    "changes-apps-failed": _thing("Delete application", "Application", **REFUSED),
    "changes-app-people-given": _user("Add app role assignment grant to user"),
    "changes-app-people-taken": _user("Remove app role assignment from user"),
    "changes-groups-created": _thing("Add group", "Group"),
    "changes-groups-deleted": _thing("Hard Delete group", "Group"),
    "changes-groups-restored": _thing("Restore group", "Group"),
    "changes-groups-public": _thing("Update group", "Group", prop("Visibility", ["Public"], ["Private"])),
    "changes-groups-private": _thing("Update group", "Group", prop("Visibility", ["Private"], ["Public"])),
    "changes-groups-owners": _thing("Add owner to group", "Group"),
    "changes-groups-renamed": _thing("Update group", "Group", prop("Mail", ["b@x.com"], ["a@x.com"])),
    "changes-groups-rule": _thing("Update group", "Group", prop("MembershipRule", ["b"], ["a"])),
    "changes-groups-licences": _thing("Set group license", "Group"),
    "changes-groups-labels": _thing("Assign label to group", "Group"),
    "changes-groups-renewed": _thing("Renew group", "Group"),
    "changes-groups-by-app": _thing("Add group", "Group", by=AN_APP),
    "changes-groups-failed": _thing("Add group", "Group", **REFUSED),
    "changes-members-added": _joined("Add member to group"),
    "changes-members-removed": _joined("Remove member from group"),
    "changes-members-guests": _joined("Add member to group", who="{}_out.example#EXT#"),
    "changes-members-admin": _joined("Add member to group", "g-admin"),
    "changes-members-policy": _joined("Add member to group", "g-excluded"),
    "changes-members-licences": _joined("Add member to group", "g-licences"),
    "changes-guests-invited": _user("Invite external user"),
    "changes-guests-accepted": _user("Redeem external user invite"),
    "changes-guests-by-guests": _user("Invite external user", by_user("ann_out.example#EXT#@x.com")),
    "changes-guests-new-organisations": lambda name, when: [
        user_event("Invite external user", when, BOSS, f"{name}_only.example#EXT#")
    ],
    "changes-guests-sponsors": _user("Add user sponsor"),
    "changes-guests-failed": _user("Invite external user", **REFUSED),
    "changes-devices-added": _thing("Register device", "Device"),
    "changes-devices-deleted": _thing("Unregister device", "Device"),
    "changes-devices-restored": _thing("Restore device", "Device"),
    "changes-devices-hands": _thing("Remove registered users from device", "Device"),
    "changes-devices-not-compliant": _thing("Device no longer compliant", "Device"),
    "changes-devices-not-managed": _thing("Device no longer managed", "Device"),
    "changes-devices-keys-read": _thing("Read BitLocker key", "Device"),
    "changes-devices-keys": _thing("Add BitLocker key", "Device"),
    "changes-devices-local-read": _thing("Recover device local administrator password", "Device"),
    "changes-devices-local-changed": _thing("Update device local administrator password", "Device"),
    "changes-devices-failed": _thing("Delete device", "Device", **REFUSED),
    "changes-group-requests-asked": _user("Request to join a group"),
    "changes-group-requests-answered": _user("Approve a pending request to join a group"),
    "changes-organisations-new": _guest_from("changes-organisations-new", accepts=True),
    "changes-organisations-waiting": _guest_from("changes-organisations-waiting"),
    "changes-app-sync-settings": _thing("Disable/pause provisioning configuration", "ServicePrincipal"),
    "changes-app-sync-trouble": _thing("Quarantine", "ServicePrincipal"),
    "changes-remote-access": _thing("Register connector", "Other"),
    "access-packages-asked": _user("User requests access package assignment"),
    "access-packages-decided": _user("Deny access package assignment request"),
    "access-packages-by-admin": _user("Administrator directly assigns user to access package"),
    "access-packages-given": _user("Fulfill access package assignment request"),
    "access-packages-ended": _user("User requests to remove access package assignment"),
    "access-packages-stuck": _user("Failed access package assignment request"),
    "access-package-settings-gives": _thing("Update access package", "Other"),
    "access-package-settings-who": _thing("Create connected organization", "Other"),
    "access-reviews-kept": _user("Approve decision"),
    "access-reviews-refused": _user("Deny decision"),
    "access-reviews-unsure": _user("Don't know decision"),
    "access-reviews-applied": _user("Apply decision"),
    "access-reviews-changed": _thing("Delete access review", "Other"),
    "changes-workflows-ran": _thing("On-demand workflow execution completed", "Other"),
    "changes-workflows-changed": _thing("Disable workflow", "Other"),
    "changes-lists-downloaded": _thing("Download users - finished (bulk)", "Other"),
    "changes-lists-people": _thing("Download role assignments - finished (bulk)", "Other"),
    "changes-lists-jobs": _thing("Bulk delete users - finished (bulk)", "Other"),
    "changes-risk-dismissed": _user("DismissUser"),
    "changes-risk-confirmed": _user("ConfirmAccountCompromised"),
    "changes-support-given": _support("Request approved"),
    "changes-support-asked": _support("Request created"),
    "changes-support-ended": _support("Access removed"),
}  # fmt: skip


def test_every_question_finds_what_it_asks_for_and_not_everything(log, db):
    """One log with all of it in, so each has what the others ask for to leave out."""
    asked = {e.key for e in OURS if e.view.fewer_rows}
    assert asked <= CASES.keys(), asked - CASES.keys()
    log.write(*(e for n, (key, made) in enumerate(CASES.items()) for e in made(key, 40 + n / 10)))
    old = {"userType": "Guest", "userPrincipalName": "old_x.com#EXT#@y.com", "createdDateTime": ago(300)}
    for collector, kind, rows in (
        ("users", "user", [("old", old)]),
        ("admin_roles", "role_assignment", [("r1", {"principalId": "g-admin"})]),
        ("groups", "group", [("g-licences", {"displayName": "Staff", "licenceSkuIds": ["s1"]})]),
        (
            "conditional_access",
            "ca_policy",
            [("c1", CA_ON | {"conditions": {"users": {"excludeGroups": ["g-excluded"]}}})],
        ),
    ):
        run = store.enqueue_run(db, log.tenant_id, collector)
        store.add_objects(db, run, kind, rows)
        store.finish_run(db, run, "succeeded")
    reports, wrong = {}, []
    for key in CASES:
        e = ENTRIES[key]
        found = judge(reports.setdefault(e.report, log.report(e.report)), e)
        rows = [str(found.section.rows[r]) for r in found.rows]
        everything = len(found.section.rows)
        if not any(f"{key}" in row for row in rows) or (e.view.fewer_rows and len(rows) == everything):
            wrong.append((key, len(rows), everything))
    assert not wrong


# -- What wasn't read, and the lists themselves --------------------------------------------------


def test_a_log_that_was_not_read_is_never_nothing(log):
    for e in OURS:
        assert log.found(e.key).problem, e.key
    log.write(window={"available": False, "reason": "No licence"})
    assert "No licence" in log.found("changes-roles").problem
    now = int(datetime.now(UTC).timestamp())
    log.write()
    assert log.found("changes-roles").known
    log.write(gaps=[(now - 9 * 86400, now - 8 * 86400)])
    found = log.found("changes-roles")
    assert not found.known and "gaps" in found.partly
    assert "The last 365 days" in found.section.intro


def test_a_log_read_for_a_month_does_not_answer_for_a_year(log):
    log.write(user_event("Add user", 2, BOSS, "ann"), days=30)
    nobody, found = log.found("changes-accounts-short"), log.found("changes-accounts")
    assert not nobody.known and "weren't read" in nobody.partly
    assert "The last 30 days, as far back as" in found.section.intro


def test_one_client_never_has_anothers_changes(log, two_tenants):
    log.write(user_event("Add user", 2, BOSS, "ann"))
    assert log.report("log-accounts", two_tenants[1]).unavailable


ACCESS = (
    *(access.PACKAGES, access.PACKAGE_SETTINGS, access.REVIEWS, access.WORKFLOWS, access.RISK, access.SUPPORT),
    *(access.LISTS, access.JOIN_REQUESTS, access.APP_SYNC),
)


def test_every_word_for_a_change_is_in_a_report():
    """A change nobody can ask for would only ever be found by reading them all."""
    asked = {
        v for e in OURS for (_, column), values in e.view.filters.items() if column == "change" for v in values
    }  # fmt: skip
    said = {
        *changes.ACCOUNTS.values(),
        *changes.PASSWORDS.values(),
        *changes.METHODS.values(),
        *changes.ROLES.values(),
        *(change for change, _, _ in changes.DETAILS.values()),
        *objects.SETTINGS,
        *filter(None, objects.APPS.values()),
        *objects.APP_PEOPLE.values(),
        *filter(None, objects.GROUPS.values()),
        *objects.GROUP_DETAILS.values(),
        *objects.MEMBERS.values(),
        *objects.GUESTS.values(),
        *objects.DEVICES.values(),
        *(change for names in ACCESS for change in names.values()),
    }
    assert said - asked == {"Activation ended", "Changed by an admin"}
    assert asked <= said | {
        *("Guest made a member", "Member made a guest", objects.PUBLIC, objects.PRIVATE),
        *(objects.ON, objects.OFF, objects.REPORT_ONLY, objects.LEFT_OUT, *objects._CA.values()),
        *(objects.FOR_ALL, objects.FOR_ONE, objects.ITS_OWN, objects.SECRET_ADDED, objects.SECRET_REMOVED),
        *("Reply address changed", "Opened to other organisations", "App switched on", "App switched off"),
    }
    listed = (changes.ACCOUNTS, changes.PASSWORDS, changes.METHODS, changes.ROLES, *objects.SETTINGS.values())
    others = (
        *ACCESS,
        objects.APPS,
        objects.APP_PEOPLE,
        objects.GROUPS,
        objects.MEMBERS,
        objects.GUESTS,
        objects.DEVICES,
    )
    names = [n for some in (*listed, *others) for n in some]
    assert names == [changes.norm(n) for n in names]


def test_a_number_or_address_in_microsofts_own_words_is_never_in_a_row():
    def said(activity, reason, result="success"):
        return {
            "activityDateTime": "2026-12-01T09:00:00Z",
            "activityDisplayName": activity,
            "result": result,
            "resultReason": reason,
            "targetResources": [{"type": "User", "id": "u1", "userPrincipalName": "ann@contoso.com"}],
        }

    found = changes.methods(
        [
            said("User registered security info", "User registered phone +44 7700 900123"),
            said("User changed default security info", "User changed the default security info to +44 7700900123"),
            said("User deleted security info", "User deleted Mobile Phone SMS"),
            said("User registered security info", "Code to ann@home.example or 07700 900123 failed: 50126", "failure"),
        ],
        {},
    )
    assert [c.what for c in found] == ["Phone", "", "Mobile Phone SMS", ""]
    assert found[3].failed == "Code to not shown or not shown failed: 50126"


def test_a_number_is_only_shown_beside_a_secrets_name_when_it_measures_something():
    assert objects.shown("PasswordValidityPeriodInDays", 90) == "90"
    assert objects.shown("PasswordValidityPeriodInDays", "90") == "90"
    assert objects.shown("PasswordProtectionEnabled", True) == "Yes"
    assert objects.shown("RolloutThreshold", 500) == "500"
    for name, value in (("BypassCode", "493817"), ("PinCode", 493817), ("SharedKey", [493817]), ("ClientSecret", "x")):
        assert objects.shown(name, value) == "", name


def test_guests_counted_by_the_organisation_they_are_from(log):
    log.write(
        user_event("Invite external user", 20, BOSS, "ann_new.example#EXT#"),
        user_event("Invite external user", 19, BOSS, "bob_new.example#EXT#"),
        user_event("Redeem external user invite", 17, by_user("ann_new.example#EXT#@x.com"), "ann_new.example#EXT#"),
        user_event("Invite external user", 10, BOSS, "cat_quiet.example#EXT#"),
        user_event("Invite external user", 9, BOSS, "dan_never.example#EXT#", result="failure", reason="No"),
    )
    found = log.found("changes-organisations").section
    rows = {str(r[0]): [str(v) for v in (*r[1:4], r[6])] for r in found.rows}
    assert rows == {"new.example": ["2", "1", "Yes", "3 days"], "quiet.example": ["1", "0", "Yes", ""]}
    assert log.rows("changes-organisations-waiting", "Organisation") == ["quiet.example"]


def test_microsofts_support_is_told_from_other_requests_with_the_same_names(log):
    asked = [target("Request", "Case 1234", tid="c1")]
    log.write(
        event("s", access.SUPPORT_CATEGORY, "Request approved", ago(3), BOSS, asked),
        event("s", "MicrosoftSupportAccessManagement", "Access removed", ago(2), BOSS, asked),
        event("s", "UserManagement", "Request approved", ago(1), BOSS, [target("Request", "Somebody's app", tid="c2")]),
    )
    assert log.rows("changes-support", "Request") == ["Case 1234", "Case 1234"]
    assert log.rows("changes-support-given", "Request") == ["Case 1234"]


def test_a_bulk_job_that_only_started_is_not_one_that_was_done(log):
    log.write(
        *(
            event("b", "UserManagement", name, ago(3), BOSS, [])
            for name in ("Download users - finished (bulk)", "Download users - started (bulk)", "started (bulk)")
        )
    )
    assert log.rows("changes-lists", "Change") == ["Accounts downloaded"]


def test_a_partners_staff_are_named_by_their_company_in_every_report(log):
    them = by_user("user_a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4")
    them["user"]["displayName"] = "Contoso IT Technician"
    log.write(user_event("Reset user password", 3, them, "ann"))
    assert log.rows("changes-passwords", "By") == ["Contoso IT Technician (user_a1b2)"]
    assert log.rows("changes-passwords", "Done by") == [changes.PARTNER]
