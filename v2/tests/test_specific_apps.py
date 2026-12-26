"""The report library's reports on connected apps: the rows made for them, and each report the demo data has nothing for
seen finding the rows it should, and only those."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import roles, store
from officesentry.app_access import HIGH_RISK_PERMISSIONS, SENSITIVE_DELEGATED, TAKEOVER
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES, apps_tables
from officesentry.reports.specific.judge import judge, table_of
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.specificdata import some, tell


def _ahead(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(starts: str, ends: str, name: str | None = "s1", type_: str = "secret", **more) -> dict:
    return {"type": type_, "displayName": name, "startDateTime": starts, "endDateTime": ends, "keyId": ends, **more}


def _can(permission: str) -> dict:
    """Zoom may do something else by itself."""
    return {"app_permission": {"ara2": {"permission": permission}}}


def _holds(*keys: dict) -> dict:
    """Current connector has these secrets and certificates."""
    return {"application": {"app2": {"credentials": list(keys)}}}


SURVEY, ZOOM, EVIL, CURRENT = "Survey Tool", "Zoom", "Mail Sync Pro", "Current connector"
SOON, LATER = _ahead(20), _ahead(80)
IN_USE = {"app_activity": {"a2": {"like": "app-zoom"}}}

# What Microsoft says instead, and the names of the rows the report should then find.
CASES = {
    "apps-ours": ({"service_principal": {"sp-survey": {"ownTenant": True}}}, [SURVEY]),
    "apps-microsoft": (
        {
            "service_principal": {"sp-explorer": {"like": "sp-graph", "displayName": "Graph Explorer", "appId": "ge"}},
            "delegated_grant": {"g9": {"like": "g2", "clientId": "sp-explorer"}},
        },
        ["Graph Explorer"],
    ),
    "apps-managed-identities": ({"service_principal": {"sp-survey": {"type": "ManagedIdentity"}}}, [SURVEY]),
    "apps-no-maker": ({"service_principal": {"sp-survey": {"publisherName": None}}}, [SURVEY]),
    "apps-same-name": ({"service_principal": {"sp-survey": {"displayName": "zoom"}}}, [ZOOM, "zoom"]),
    "apps-off": ({"service_principal": {"sp-survey": {"accountEnabled": False}}}, [SURVEY]),
    "apps-off-access": (
        {"service_principal": {"sp-survey": {"accountEnabled": False}, "sp-evil": {"accountEnabled": False}}},
        [EVIL],
    ),
    "apps-off-lately": (
        {"service_principal": {"sp-zoom": {"accountEnabled": False}, "sp-evil": {"accountEnabled": False}}},
        [ZOOM],
    ),
    "apps-not-read": ({"service_principal": {"sp-survey": {"permissionsUnread": True}}}, [SURVEY]),
    "permissions-new": ({"app_permission": {"ara2": {"createdDateTime": days_ago(4)}}}, [ZOOM]),
    "permissions-old-style": (_can("full_access_as_app"), [ZOOM]),
    "permissions-unknown": (_can("dc50a0fb-09a3-484d-be87-e023b12c6440"), [ZOOM]),
    "permissions-takeover": (_can("RoleManagement.ReadWrite.Directory"), [ZOOM]),
    "permissions-change": (_can("Files.ReadWrite.All"), [ZOOM]),
    "apps-send-email": (_can("Mail.Send"), [ZOOM]),
    "apps-files": (_can("Sites.Read.All"), [ZOOM]),
    "apps-calendars": (_can("Calendars.Read"), [ZOOM]),
    "apps-contacts": (_can("Contacts.Read"), [ZOOM]),
    "apps-chats": (_can("ChannelMessage.Read.All"), [ZOOM]),
    "apps-meetings": (_can("OnlineMeetingTranscript.Read.All"), [ZOOM]),
    "apps-directory": (_can("Group.ReadWrite.All"), [ZOOM]),
    "apps-devices": (_can("DeviceManagementManagedDevices.PrivilegedOperations.All"), [ZOOM]),
    "apps-security": (_can("Policy.Read.All"), [ZOOM]),
    "apps-admin-rights": (_can("Application.ReadWrite.All"), [ZOOM]),
    "consents-leavers": (
        {
            "delegated_grant": {
                "g8": {"like": "g2", "principalId": "u2"},
                "g9": {"like": "g2", "principalId": "u-gone"},
            }
        },
        ["Account u-gone", "bob@x.com"],
    ),
    "consents-guests": ({"delegated_grant": {"g9": {"like": "g2", "principalId": "u3"}}}, ["g#EXT#@x.com"]),
    "secrets-30": (_holds(_key(days_ago(300), SOON), _key(days_ago(1), LATER)), [CURRENT]),
    "secrets-90": (_holds(_key(days_ago(300), SOON), _key(days_ago(1), LATER)), [CURRENT, CURRENT]),
    "secrets-no-spare": (_holds(_key(days_ago(300), SOON)), [CURRENT]),
    "secrets-expired-in-use": ({**_holds(_key(days_ago(300), days_ago(3))), **IN_USE}, [CURRENT]),
    "sign-in-certificates": (
        {
            "service_principal": {
                "sp-zoom": {
                    "credentials": [
                        _key(days_ago(9), LATER, type_="certificate", usage="Sign"),
                        _key(days_ago(9), LATER, type_="certificate", usage="Verify"),
                        _key(days_ago(9), LATER),
                    ]
                }
            }
        },
        [ZOOM],
    ),
    "secrets-year": (_holds(_key(days_ago(2), _ahead(500)), _key(days_ago(2), _ahead(300))), [CURRENT, EVIL]),
    "secrets-two-years": (_holds(_key(days_ago(2), _ahead(900)), _key(days_ago(2), _ahead(500))), [CURRENT]),
    "secrets-new": (_holds(_key(days_ago(2), LATER), _key(days_ago(90), LATER)), [CURRENT]),
    "secrets-unnamed": (_holds(_key(days_ago(2), LATER, None), _key(days_ago(2), SOON)), [CURRENT]),
    "registrations-new": ({"application": {"app2": {"createdDateTime": days_ago(3)}}}, [CURRENT]),
    "registrations-personal": (
        {"application": {"app2": {"audience": "AzureADandPersonalMicrosoftAccount"}}},
        [CURRENT],
    ),
    "registrations-several": (_holds(_key(days_ago(2), LATER), _key(days_ago(2), SOON)), [CURRENT]),
    "registrations-not-set-up": (
        {"service_principal": {"sp-current": {"like": "sp-survey", "appId": "A2", "displayName": CURRENT}}},
        ["Old connector"],
    ),
}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


def _table(db, tenant, title, key="app-details") -> list[dict]:
    built = data_reports.build(db, tenant, key, datetime.now(UTC), opens=data_reports.everything)
    section = next(s for s in built.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


@pytest.mark.parametrize("key", CASES)
def test_a_report_the_demo_has_nothing_for_finds_its_rows_and_no_others(db, seeded, monkeypatch, key):
    changes, names = CASES[key]
    tell(monkeypatch, changes)
    assert some(db, seeded, key) == names


def test_an_app_has_the_risk_and_the_last_use_its_own_reports_give_it(db, seeded):
    now = datetime.now(UTC)
    tables = {r["App"]: r for r in _table(db, seeded, apps_tables.APPS)}
    third = data_reports.build(db, seeded, "apps", now).sections[0]
    assert third.rows
    for row in third.rows:
        told = dict(zip(third.columns, row, strict=True))
        assert tables[told["App"]]["Risk"] == str(told["Risk"]).split(":")[0]
    unused = data_reports.build(db, seeded, "unused-apps", now)
    for row in unused.sections[0].rows:
        told = dict(zip(unused.sections[0].columns, row, strict=True))
        mine = tables[told["App"]]
        assert (mine["Made by"], mine["Last used"], mine["Activity"]) == (
            told["Made by"],
            told["Last sign-in"],
            told["Activity"],
        )
    tile = next(t for t in unused.tiles if t.label.startswith("Unused for"))
    assert len(some(db, seeded, "apps-unused")) == tile.value


def test_no_sign_in_dates_is_not_the_same_as_never_used(db, seeded, monkeypatch):
    tell(monkeypatch, {"app_sign_in_status": {"status": {"available": False}}})
    built = data_reports.build(db, seeded, "app-details", datetime.now(UTC), opens=data_reports.everything)
    for key in ("apps-unused", "apps-never-used", "secrets-unused", "registrations-unused"):
        assert not judge(built, ENTRIES[key]).known
    assert judge(built, ENTRIES["apps-high-risk"]).known  # what doesn't ask for a date still answers


def test_none_is_never_said_while_an_apps_permissions_are_unread(db, seeded, monkeypatch):
    tell(monkeypatch, {"service_principal": {"sp-zoom": {"permissionsUnread": True}}})
    built = data_reports.build(db, seeded, "app-details", datetime.now(UTC), opens=data_reports.everything)
    found = judge(built, ENTRIES["apps-chats"])
    assert not found.rows and not found.known and "1 app may do by itself" in found.partly


def test_a_secrets_name_is_never_in_the_rows(db, seeded, monkeypatch):
    """People paste the secret itself into its description."""
    tell(monkeypatch, _holds(_key(days_ago(2), LATER, "Zx8~pasted-by-mistake")))
    built = data_reports.build(db, seeded, "app-details", datetime.now(UTC), opens=data_reports.everything)
    assert "pasted-by-mistake" not in repr(built)
    assert table_of(built, "secrets-and-certificates").rows


def test_one_sign_in_certificate_is_one_row(db, seeded, monkeypatch):
    tell(monkeypatch, CASES["sign-in-certificates"][0])
    assert [r["Kind"] for r in _table(db, seeded, apps_tables.CREDENTIALS) if r["App"] == ZOOM] == [apps_tables.SIGNING]


def test_every_permission_that_matters_has_a_place_to_look():
    """A powerful permission under "Something else" would be missed by whoever looks for what it reaches."""
    for permission in HIGH_RISK_PERMISSIONS | SENSITIVE_DELEGATED | TAKEOVER:
        assert apps_tables.area(permission) not in (apps_tables.OTHER, apps_tables.NOT_KNOWN), permission
    for permission in TAKEOVER:
        assert apps_tables.writes(permission) == "Yes", permission
    assert apps_tables.writes("Mail.Read") == "No"
    assert apps_tables.writes("user_impersonation") == apps_tables.NOT_KNOWN


def test_what_people_agreed_to_needs_both_kinds_of_report(client, db, seeded):
    for name, holds, status in (
        ("both", ["reports.devices", "reports.identity"], 200),
        ("devices", ["reports.devices"], 403),
        ("identity", ["reports.identity"], 403),
    ):
        role = roles.create(db, "admin", name, "", "staff", "tenants", holds)
        user = make_user(db, name, "analyst", tenants=[seeded["id"]])
        db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role, user))
        theirs = client.application.test_client()
        login(theirs, name)
        assert theirs.get(f"/tenants/{seeded['id']}/library/consents").status_code == status, name
