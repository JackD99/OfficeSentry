"""The activity reports (reports/specific/activity.py): each change in the directory audit log is in the reports that
ask for it and in no other, once, and what wasn't read is never called nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import directory_changes as changes
from officesentry import events, store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests.adminactivitydata import ADMIN, by_app, by_user, event, prop, target

DAY, HOUR, MINUTE = 1.0, 1 / 24, 1 / 1440
OURS = [e for e in ENTRIES.values() if e.report.startswith("log-")]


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
    assert "In the last 365 days" in found.section.intro


def test_a_log_read_for_a_month_does_not_answer_for_a_year(log):
    log.write(user_event("Add user", 2, BOSS, "ann"), days=30)
    nobody, found = log.found("changes-accounts-short"), log.found("changes-accounts")
    assert not nobody.known and "weren't read" in nobody.partly
    assert "In the last 30 days, as far back as" in found.section.intro


def test_one_client_never_has_anothers_changes(log, two_tenants):
    log.write(user_event("Add user", 2, BOSS, "ann"))
    assert log.report("log-accounts", two_tenants[1]).unavailable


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
    }
    assert said - asked == {"Activation ended", "Changed by an admin"}
    assert asked <= said | {"Guest made a member", "Member made a guest"}
    names = [n for some in (changes.ACCOUNTS, changes.PASSWORDS, changes.METHODS, changes.ROLES) for n in some]
    assert names == [changes.norm(n) for n in names]
