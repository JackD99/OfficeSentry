"""The report library's reports on what's read since 2.29: how devices came in, Intune's apps, how people sign in to
apps, what registrations ask for and every weakness. Each is seen finding the rows it should, and none says "None" for
what Microsoft wouldn't answer."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.device_setup_tables import _month
from officesentry.reports.specific.intune_apps_tables import plain
from officesentry.reports.specific.judge import judge, table_of
from officesentry.reports.specific.sign_on_tables import AZURE, OWN_COMPUTER, PLAIN, WILDCARD, doubt
from officesentry.snapshot import TenantSnapshot
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.specificdata import some, tell

PHONE, PC, OTHER_PC = "md3", "md1", "md2"
ANDROID = {"operatingSystem": "Android", "osVersion": "16", "managedDeviceOwnerType": "company"}
IPHONE = {"operatingSystem": "iOS", "osVersion": "26.1", "managedDeviceOwnerType": "company"}
SIGN = {"keyId": "c1", "type": "certificate", "usage": "Sign", "startDateTime": days_ago(400)}


def _certificates(*held: tuple[int, bool | None], told=("it@x.com",)) -> dict:
    """Zoom signs people in with these: how many days each has left, and whether it's the one in use."""
    keys = [
        {**SIGN, "keyId": f"c{n}", "endDateTime": days_ago(-left), **({} if used is None else {"inUse": used})}
        for n, (left, used) in enumerate(held)
    ]
    return {"service_principal": {"sp-zoom": {"credentials": keys, "told": list(told), "signOn": "saml"}}}


def _asks(*wanted: tuple[str, bool], **more) -> dict:
    """The app that reads mail is registered here too, and asks for these: a permission, and whether by itself."""
    asks = [{"resource": "Microsoft Graph", "permission": p, "named": True, "alone": a} for p, a in wanted]
    fields = {"displayName": "Mail Sync Pro", "appId": "app-evil", "asks": asks, "addresses": [], "addressCount": 0}
    return {"application": {"app1": {**fields, **more}}}


def _addresses(*rows: tuple[str, str]) -> dict:
    found = [{"kind": k, "address": a} for k, a in rows]
    return _asks(addresses=found, addressCount=len(found))


# What Microsoft says (its kind, then its ID), and the names of the rows the report should then find.
CASES = {
    "device-enrolment-manager": (
        {
            "managed_device": {
                PC: {"deviceEnrollmentType": "deviceEnrollmentManager"},
                OTHER_PC: {"deviceEnrollmentType": "userEnrollment"},
            }
        },
        ["LAPTOP-ANN"],
    ),
    "device-enrolment-unsupervised": (
        {
            "managed_device": {
                PHONE: {**IPHONE, "isSupervised": False},
                "md-good": {"like": PHONE, **IPHONE, "deviceName": "Good phone", "isSupervised": True},
                PC: {"isSupervised": False},  # it means nothing on a computer
            }
        },
        ["Ann's iPhone"],
    ),
    "device-enrolment-no-category": (
        {
            "managed_device": {
                PC: {"deviceCategoryDisplayName": "Unknown"},  # Intune's word for none
                OTHER_PC: {"deviceCategoryDisplayName": "Office"},
                PHONE: {"deviceCategoryDisplayName": "Phones"},
            }
        },
        ["LAPTOP-ANN"],
    ),
    "phones-old-patch": (
        {
            "managed_device": {
                "md-old": {
                    "like": PHONE,
                    **ANDROID,
                    "deviceName": "Old",
                    "androidSecurityPatchLevel": days_ago(200)[:10],
                },
                "md-new": {
                    "like": PHONE,
                    **ANDROID,
                    "deviceName": "New",
                    "androidSecurityPatchLevel": days_ago(20)[:10],
                },
            }
        },
        ["Old"],
    ),
    "phones-at-risk": (
        {
            "managed_device": {
                PHONE: {"partnerReportedThreatState": "highSeverity"},
                "md-safe": {"like": PHONE, "deviceName": "Safe", "partnerReportedThreatState": "secured"},
            }
        },
        ["Ann's iPhone"],
    ),
    "defender-versions-old": (
        {
            "antivirus_state": {
                PC: {"app": "4.18.25080.5", "engine": "1.1.25110.1"},
                OTHER_PC: {"like": PC, "app": "4.18.25110.5", "engine": "1.1.25110.1"},
            }
        },
        ["LAPTOP-ANN"],
    ),
    "device-record-owners-left": (
        {
            "entra_device": {
                "ed1": {"registeredOwners": [{"id": "gone", "userPrincipalName": "cat@x.com"}]},
                "ed2": {"registeredOwners": [{"id": "u1", "userPrincipalName": "ann@x.com"}]},
                "ed3": {"registeredOwners": [{"id": "u2", "userPrincipalName": "bob@x.com"}]},  # blocked
            }
        },
        ["LAPTOP-ANN", "OLD-PC"],
    ),
    "weaknesses-old": (
        {"weakness_cve": {"CVE-2026-1": {"like": None, "severity": "low", "devices": 1, "first": days_ago(120)[:10]}}},
        ["CVE-2026-1"],
    ),
    "app-sign-on-password": ({"service_principal": {"sp-zoom": {"signOn": "password"}}}, ["Zoom"]),
    "app-sign-on-blocked": (
        {"service_principal": {"sp-zoom": {"microsoftStatus": "DisabledDueToViolationOfServicesAgreement"}}},
        ["Zoom"],
    ),
    "app-sign-on-hidden": ({"service_principal": {"sp-zoom": {"hidden": True}}}, ["Zoom"]),
    "certificates-in-use-ending": (_certificates((20, True), (900, False)), ["Zoom"]),
    "certificates-nobody-told": (
        {
            "service_principal": {
                "sp-zoom": {"credentials": [{**SIGN, "endDateTime": days_ago(-90)}], "told": ["bob@x.com"]},  # blocked
                "sp-survey": {"credentials": [{**SIGN, "endDateTime": days_ago(-90)}], "told": ["ann@x.com"]},
            }
        },
        ["Zoom"],
    ),
    "certificates-spare": (_certificates((20, True), (900, False)), ["Zoom"]),
    "registration-asks-not-agreed": (
        _asks(("Mail.Read", False), ("Mail.Send", False), ("User.Read", False)),
        ["Mail Sync Pro"],
    ),
    "registration-addresses-check": (
        _addresses(("web", "https://ok.example/in"), ("web", "http://bad.example/in")),
        ["Mail Sync Pro"],
    ),
    "registration-implicit": (_asks(implicitAccess=True), ["Mail Sync Pro"]),
    "registration-public": (_asks(publicClient=True), ["Mail Sync Pro"]),
    "intune-apps-reach-nobody": (
        {
            "group": {"g-empty": {"like": None, "displayName": "Nobody yet", "memberCount": 0}},
            "intune_app": {"app-office": {"given": [{"kind": "group", "groupId": "g-empty", "intent": "required"}]}},
        },
        ["7-Zip", "Microsoft 365 Apps for Windows 10 and later", "Microsoft Outlook", "Microsoft Teams"],
    ),
}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


def _build(db, tenant, key):
    return data_reports.build(db, tenant, key, datetime.now(UTC), opens=data_reports.everything)


def _rows(db, tenant, key, table) -> list[dict]:
    found = table_of(_build(db, tenant, key), table)
    return [dict(zip(found.columns, row, strict=True)) for row in found.rows]


@pytest.mark.parametrize("key", CASES)
def test_it_finds_its_rows_and_no_others(db, seeded, monkeypatch, key):
    changes, names = CASES[key]
    tell(monkeypatch, changes)
    assert some(db, seeded, key) == names


# -- What Microsoft wouldn't answer ----------------------------------------------------------------

# A kind, the fields a refusal leaves out of it, and the reports that then can't say "None".
UNREAD = [
    ("managed_device", ("deviceEnrollmentType",), ["device-enrolment-manager"]),
    ("managed_device", ("isSupervised",), ["device-enrolment-unsupervised"]),
    ("managed_device", ("deviceCategoryDisplayName",), ["device-enrolment-no-category", "device-categories"]),
    ("managed_device", ("androidSecurityPatchLevel",), ["phones-old-patch"]),
    ("managed_device", ("partnerReportedThreatState",), ["phones-at-risk"]),
    ("antivirus_state", ("app", "engine"), ["defender-versions-old"]),
    ("weakness_device", ("riskScore", "exposureLevel"), ["device-risk-high", "device-risk-exposed"]),
    ("entra_device", ("registeredOwners",), ["device-record-owners-left", "device-record-no-owner"]),
    (
        "service_principal",
        ("signOn", "microsoftStatus", "hidden", "signInHost", "told"),
        ["app-sign-on-password", "app-sign-on-blocked", "app-sign-on-hidden"],
    ),
    (
        "application",
        ("asks", "addresses", "addressCount", "implicitAccess", "implicitId", "publicClient"),
        ["registration-asks-not-agreed", "registration-extra", "registration-addresses-check"]
        + ["registration-implicit", "registration-public"],
    ),
    ("intune_app", ("given",), ["intune-apps-nobody", "intune-apps-reach-nobody", "intune-app-groups-deleted"]),
]


@pytest.mark.parametrize(("kind", "fields", "keys"), UNREAD, ids=[f"{k}-{f[0]}" for k, f, _ in UNREAD])
def test_what_wasnt_answered_is_never_none(db, seeded, monkeypatch, kind, fields, keys):
    real = TenantSnapshot.objects

    def without(snap, collector, wanted):
        rows = real(snap, collector, wanted)
        if wanted != kind or rows is None:
            return rows
        return [{k: v for k, v in r.items() if k not in fields} for r in rows]

    monkeypatch.setattr(TenantSnapshot, "objects", without)
    for key in keys:
        found = judge(_build(db, seeded, ENTRIES[key].report), ENTRIES[key])
        assert not found.known, key


@pytest.mark.parametrize(
    ("kind", "keys"),
    [
        ("enrolment_setting", ["enrolment-limits", "enrolment-setup-screen", "enrolment-hello"]),
        ("weakness_cve", ["weaknesses", "weaknesses-critical"]),
        ("intune_app_status", ["intune-apps", "phone-apps-unprotected"]),
    ],
)
def test_a_list_never_read_is_never_none(db, seeded, monkeypatch, kind, keys):
    real = TenantSnapshot.objects
    monkeypatch.setattr(TenantSnapshot, "objects", lambda s, c, k: None if k == kind else real(s, c, k))
    for key in keys:
        assert judge(_build(db, seeded, ENTRIES[key].report), ENTRIES[key]).problem, key


def test_a_part_of_intune_apps_that_failed_says_so(db, two_tenants):
    denied = (500, {"error": {"code": "InternalServerError", "message": "x"}})
    seed_tenant(db, two_tenants[0], intune_apps_kw={"status": {"mobileApps": denied}})
    tenant = store.get_tenant(db, two_tenants[0])
    built = _build(db, tenant, "intune-app-details")
    assert "couldn't be read" in judge(built, ENTRIES["intune-apps"]).problem
    assert judge(built, ENTRIES["phone-apps-protected"]).rows  # the other parts were read


# -- How each thing is told ------------------------------------------------------------------------


def test_what_an_app_has_and_doesnt_ask_for(db, seeded, monkeypatch):
    """Mail Sync Pro may read mail and stay connected. It only asks to send."""
    tell(monkeypatch, _asks(("Mail.Send", False)))
    rows = {
        (r["Permission"], r["How"]): r for r in _rows(db, seeded, "app-registration-details", "asked-for-and-agreed")
    }
    extra, wanted = rows["Mail.Read", "With somebody signed in"], rows["Mail.Send", "With somebody signed in"]
    assert (extra["Asked for"], extra["Agreed for"]) == ("No", "For some people")
    assert (wanted["Asked for"], wanted["Agreed for"]) == ("Yes", "Nobody")


def test_a_permission_microsoft_gave_no_name_for_isnt_called_missing(db, seeded, monkeypatch):
    changes = _asks(("Mail.Send", False))
    changes["application"]["app1"]["asks"][0] |= {"named": False, "permission": "e383f46e-2787-4529-855e-0e479a3ffac0"}
    tell(monkeypatch, changes)
    rows = _rows(db, seeded, "app-registration-details", "asked-for-and-agreed")
    mine = [r for r in rows if r["App"] == "Mail Sync Pro"]
    assert {r["Agreed for"] for r in mine if r["Asked for"] == "Yes"} == {"Not known"}
    assert "No" not in {r["Asked for"] for r in mine}


@pytest.mark.parametrize(
    ("kind", "address", "wrong"),
    [
        ("web", "https://app.example/in", ""),
        ("web", "http://app.example/in", PLAIN),
        ("web", "https://*.app.example/in", WILDCARD),
        ("spa", "http://localhost:3000", OWN_COMPUTER),
        ("web", "https://127.0.0.1/in", OWN_COMPUTER),
        ("publicClient", "http://localhost", ""),  # how an app on a computer is meant to work
        ("publicClient", "msal1234://auth", ""),
        ("web", "https://old-form.azurewebsites.net/in", AZURE),
        ("web", "https://notazurewebsites.net/in", ""),
        ("web", "https://[broken", ""),
    ],
)
def test_which_sign_in_addresses_are_in_doubt(kind, address, wrong):
    assert doubt(kind, address) == wrong


def test_a_shared_mailbox_is_somebody_who_hears(db, seeded, monkeypatch):
    """Its own account is blocked, as it should be."""
    changes = _certificates((90, True), told=["bob@x.com"])
    changes["mailbox"] = {
        "mb-bob": {"like": None, "RecipientTypeDetails": "SharedMailbox", "ExternalDirectoryObjectId": "u2"}
    }
    tell(monkeypatch, changes)
    (row,) = [
        r for r in _rows(db, seeded, "app-certificates", "who-hears-about-each-certificate") if r["App"] == "Zoom"
    ]
    assert row["Somebody hears"] == "Yes"


def test_the_age_of_a_defender_version():
    assert _month("4.18.25110.5") - _month("4.18.25080.5") == 3
    assert _month("1.1.26010.1") - _month("1.1.25110.1") == 2  # over a new year
    assert _month("4.18.2009.7") == _month("4.18.20090.7")  # as they were written until 2023
    assert _month("1.1.17600.5") is None and _month("") is None


@pytest.mark.parametrize(
    ("installed", "same"),
    [
        ("7-Zip 24.09 (x64)", "7-zip"),
        ("Microsoft 365 Apps for Windows 10 and later", "microsoft 365 apps"),
        ("Zoom (64-bit)", "zoom"),
        ("Notepad++ (32-bit x86)", "notepad++"),
        ("Windows 11 Upgrade Tool", "windows 11 upgrade tool"),  # a number that's part of the name
    ],
)
def test_an_installers_additions_arent_part_of_the_name(installed, same):
    assert plain(installed) == same


def test_risk_none_isnt_safe_and_no_answer_isnt_none(db, seeded, monkeypatch):
    first = next(iter(TenantSnapshot(db, seeded).objects("software_weaknesses", "weakness_device")))["_id"]
    tell(monkeypatch, {"weakness_device": {first: {"riskScore": None, "exposureLevel": "None"}}})
    rows = _rows(db, seeded, "device-risk", "risk-of-each-device")
    assert ("Not known", "No data") in {(r["Risk"], r["Exposure"]) for r in rows}


def test_who_may_open_the_risk_of_each_device():
    for key in ("device-risk", "device-risk-high", "device-risk-exposed"):
        entry = ENTRIES[key]
        assert entry.staff_only and not entry.sent and not entry.source.dated
        assert set(entry.source.needs) == {"reports.devices", "reports.tenant"}


def test_no_report_on_software_says_whose_device_its_on(db, seeded):
    for key in ("intune-app-details", "weakness-list"):
        built = _build(db, seeded, key)
        for name in ("LAPTOP-ANN", "Ann's iPhone", "ann@x.com"):
            assert name not in repr(built), key
