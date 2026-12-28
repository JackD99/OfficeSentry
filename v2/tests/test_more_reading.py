"""What's read about devices, apps and policies beyond what the first reports needed (2.29): kept when Microsoft
answers, missing (not empty) when it refuses the question, and never a key, a password or a passcode."""

import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from officesentry import intune_apps, store
from officesentry.collectors.devices import MORE_FIELDS
from officesentry.graph import GraphClient
from officesentry.snapshot import TenantSnapshot
from tests import autopilotdata as apd
from tests import devicedata as dd
from tests import graphdata as gd
from tests import intuneappsdata as iad
from tests import intunedata as idata
from tests import laptopdata, seed
from tests import weaknessdata as wkd

SECRET = iad.SECRET
ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
DENIED = (403, {"error": {"code": "Forbidden", "message": "Insufficient privileges"}})
V1 = "https://graph.microsoft.com/v1.0"


def _rows(db, tenant_id, collector, kind) -> dict[str, dict]:
    found = TenantSnapshot(db, store.get_tenant(db, tenant_id)).objects(collector, kind)
    return {r["_id"]: r for r in found or []}


def _run(db, tenant_id, collector) -> str:
    return store.latest_run(db, tenant_id, collector)["status"]


@pytest.fixture
def refuse(monkeypatch):
    """Microsoft answers 400 to a request for ``path`` that asks for ``field``, as it does for a field a client's
    Microsoft 365 doesn't have."""

    def add(path: str, field: str):
        mocked = seed.mock_tenant

        def wrong(request):
            asked = request.params.get("$select", "").split(",")
            return field in asked, "another field"

        def mock(rsps, **kwargs):
            body = {"error": {"code": "BadRequest", "message": f"Could not find a property named '{field}'"}}
            rsps.get(V1 + path, status=400, json=body, match=[wrong])
            mocked(rsps, **kwargs)

        monkeypatch.setattr(seed, "mock_tenant", mock)

    return add


# -- Devices ---------------------------------------------------------------------------------------


def _phone(**more):
    return {**dd.MANAGED_DEVICES[0], "id": "md-phone", "operatingSystem": "Android", **more}


def test_how_a_device_came_in_and_what_a_phone_says(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    more = {
        "deviceCategoryDisplayName": "Drivers",
        "deviceEnrollmentType": "androidEnterpriseFullyManaged",
        "enrollmentProfileName": "Vans",
        "isSupervised": False,
        "subscriberCarrier": "EE",
        "androidSecurityPatchLevel": "2026-03-01",
        "partnerReportedThreatState": "secured",
    }
    passcode = {"deviceActionResults": [{"actionName": "resetPasscode", "passcode": SECRET}]}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [*dd.MANAGED_DEVICES, _phone(**more, **passcode)])
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "devices", "managed_device")["md-phone"]
    assert {k: row[k] for k in more} == more
    assert SECRET not in str(row)


def test_a_refused_field_loses_only_the_extra_ones(db, two_tenants, refuse):
    alpha, _ = two_tenants
    refuse("/deviceManagement/managedDevices", "partnerReportedThreatState")
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "devices", "managed_device")["md1"]
    assert not set(MORE_FIELDS.split(",")) & set(row)  # not there, so nothing reads them as empty
    assert row["managementCertificateExpirationDate"] and row["serialNumber"] == "7GQ2ZX3"
    assert _run(db, alpha, "devices") == "succeeded"


def test_every_request_for_managed_devices_names_its_fields(db, two_tenants, monkeypatch):
    """Without ``$select`` Microsoft adds what an admin last did to a device, which can hold a phone's new passcode."""
    alpha, _ = two_tenants
    asked, send = [], GraphClient._get

    def watched(self, url, params, headers, *args, **kwargs):
        asked.append((url, dict(params or {})))
        return send(self, url, params, headers, *args, **kwargs)

    monkeypatch.setattr(GraphClient, "_get", watched)
    seed.seed_tenant(db, alpha)
    checked = 0
    for url, params in asked:
        path = url.split("?")[0].rstrip("/").split("/")
        if "managedDevices" not in path[-2:]:  # neither the list nor one device
            continue
        fields = params.get("$select") or parse_qs(urlsplit(url).query).get("$select", [""])[0]
        assert fields and "deviceActionResults" not in fields, url
        checked += 1
    assert checked > 2


def test_defender_versions(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    first = next(iter(laptopdata.ANTIVIRUS))
    answer = {**laptopdata.ANTIVIRUS[first], "engineVersion": "1.1.25080.5", "antiMalwareVersion": "4.18.25080.5"}
    answer["signatureVersion"] = "1.435.1.0"
    monkeypatch.setitem(laptopdata.ANTIVIRUS, first, answer)
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "device_health", "antivirus_state")[first]
    assert (row["engine"], row["app"], row["signatureVersion"]) == ("1.1.25080.5", "4.18.25080.5", "1.435.1.0")


def test_risk_and_exposure_are_microsofts_own_words_or_nothing(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    levels = [("High", "Low"), ("Informational", "None"), ("Terrible", ""), (None, 3), ("None", "High")]
    given = [{**d, "riskScore": r, "exposureLevel": e} for d, (r, e) in zip(wkd.DEVICES, levels, strict=True)]
    monkeypatch.setattr(wkd, "DEVICES", given)
    seed.seed_tenant(db, alpha)
    rows = _rows(db, alpha, "software_weaknesses", "weakness_device")
    assert [(rows[d["id"]]["riskScore"], rows[d["id"]]["exposureLevel"]) for d in given] == [
        ("High", "Low"),
        ("Informational", "None"),
        (None, None),
        (None, None),
        ("None", "High"),
    ]


def test_every_weakness_once_and_the_worst_kept(db, two_tenants, monkeypatch):
    alpha, beta = two_tenants
    seed.seed_tenant(db, alpha)
    rows = _rows(db, alpha, "software_weaknesses", "weakness_cve")
    assert set(rows) == {"CVE-2026-1001", "CVE-2026-1002", "CVE-2026-1003", "CVE-2026-2001"}
    worst = rows["CVE-2026-1001"]
    assert (worst["severity"], worst["score"], worst["devices"]) == ("critical", 9.6, 2)
    assert worst["software"] == ["va-_-google-_-chrome"]
    assert worst["first"] == wkd._ago(40)[:10]  # the first of the two computers to have it
    assert "m-ann" not in str(rows)  # how many devices, never which
    monkeypatch.setattr("officesentry.collectors.software_weaknesses.CVE_LIMIT", 1)
    seed.seed_tenant(db, beta)
    assert set(_rows(db, beta, "software_weaknesses", "weakness_cve")) == {"CVE-2026-1001"}
    assert _rows(db, beta, "software_weaknesses", "weakness_status")["status"]["cvesLeftOut"] == 3


# -- Apps ------------------------------------------------------------------------------------------

PRINT = "52ED9B5038A47B9E2E2190715CC238359D4F8F73"


def _certificate(key, thumb, usage="Sign"):
    return {
        "keyId": key,
        "customKeyIdentifier": thumb,
        "usage": usage,
        "startDateTime": "2026-01-01T00:00:00Z",
        "endDateTime": "2029-01-01T00:00:00Z",
        "key": SECRET,
    }


SAML = {
    "id": "sp-hr",
    "appId": "app-hr",
    "displayName": "HR portal",
    "appOwnerOrganizationId": "hr-tenant",
    "servicePrincipalType": "Application",
    "preferredSingleSignOnMode": "saml",
    "loginUrl": f"https://ann:{SECRET}@hr.example.com/login/{SECRET}?customer={SECRET}",
    "disabledByMicrosoftStatus": "DisabledDueToViolationOfServicesAgreement",
    "notificationEmailAddresses": ["it@x.com"],
    "preferredTokenSigningKeyThumbprint": PRINT,
    "tags": ["WindowsAzureActiveDirectoryIntegratedApp", "HideApp"],
    "notes": SECRET,
    "passwordCredentials": [],
    "keyCredentials": [
        _certificate("k-old", base64.b64encode(b"another certificate!").decode()),
        _certificate("k-new", base64.b64encode(bytes.fromhex(PRINT)).decode()),
    ],
}


def test_how_people_sign_in_to_an_app(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, SAML])
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "app_consents", "service_principal")["sp-hr"]
    assert (row["signOn"], row["signInHost"], row["hidden"], row["told"]) == (
        "saml",
        "hr.example.com",
        True,
        ["it@x.com"],
    )
    assert row["microsoftStatus"] == "DisabledDueToViolationOfServicesAgreement"
    assert {c["keyId"]: c["inUse"] for c in row["credentials"]} == {"k-old": False, "k-new": True}
    assert SECRET not in str(row) and PRINT not in str(row)


def test_which_certificate_is_in_use_isnt_guessed(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    other = {**SAML, "preferredTokenSigningKeyThumbprint": "00" * 20}
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, other])
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "app_consents", "service_principal")["sp-hr"]
    assert all("inUse" not in c for c in row["credentials"])


ASKING = {
    "id": "app-reg",
    "appId": "a-reg",
    "displayName": "Stock app",
    "signInAudience": "AzureADMyOrg",
    "createdDateTime": "2024-01-01T00:00:00Z",
    "passwordCredentials": [],
    "keyCredentials": [],
    "requiredResourceAccess": [
        {
            "resourceAppId": "00000003-0000-0000-c000-000000000000",
            "resourceAccess": [
                {"id": "r-mailread", "type": "Role"},
                {"id": "s-calendars", "type": "Scope"},
                {"id": "s-unknown", "type": "Scope"},
            ],
        },
        {"resourceAppId": "never-connected", "resourceAccess": [{"id": "x", "type": "Role"}]},
    ],
    "web": {
        "redirectUris": [
            f"https://ann:{SECRET}@stock.example.com/back?key={SECRET}#{SECRET}",
            "http://stock.example.com/",
        ],
        "implicitGrantSettings": {"enableAccessTokenIssuance": True, "enableIdTokenIssuance": False},
    },
    "spa": {"redirectUris": ["http://localhost:3000"]},
    "publicClient": {"redirectUris": ["stock://auth"]},
    "isFallbackPublicClient": True,
}


def test_what_a_registration_asks_for(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "APPLICATIONS", [*gd.APPLICATIONS, ASKING])
    roles = {
        **gd.RESOURCE_APP_ROLES["sp-graph"],
        "oauth2PermissionScopes": [{"id": "s-calendars", "value": "Calendars.Read"}],
    }
    monkeypatch.setitem(gd.RESOURCE_APP_ROLES, "sp-graph", roles)
    monkeypatch.setitem(gd.GRAPH_APP_ROLES, "oauth2PermissionScopes", roles["oauth2PermissionScopes"])
    seed.seed_tenant(db, alpha)
    row = _rows(db, alpha, "app_consents", "application")["app-reg"]
    assert [(a["resource"], a["permission"], a["named"], a["alone"]) for a in row["asks"]] == [
        ("Microsoft Graph", "Mail.Read", True, True),
        ("Microsoft Graph", "Calendars.Read", True, False),
        ("Microsoft Graph", "s-unknown", False, False),
        ("never-connected", "x", False, True),
    ]
    assert [(a["kind"], a["address"]) for a in row["addresses"]] == [
        ("web", "https://stock.example.com/back"),
        ("web", "http://stock.example.com/"),
        ("spa", "http://localhost:3000"),
        ("publicClient", "stock://auth"),
    ]
    assert (row["implicitAccess"], row["implicitId"], row["publicClient"]) == (True, False, True)
    assert SECRET not in str(row)
    granted = _rows(db, alpha, "app_consents", "app_permission")["ara1"]
    assert granted["permission"] == "Mail.Read"  # named as before


def test_refused_app_fields_are_missing_and_the_apps_are_still_read(db, two_tenants, refuse):
    alpha, _ = two_tenants
    refuse("/servicePrincipals", "tags")
    refuse("/applications", "spa")
    seed.seed_tenant(db, alpha)
    app = _rows(db, alpha, "app_consents", "service_principal")["sp-zoom"]
    registration = _rows(db, alpha, "app_consents", "application")["app1"]
    assert app["displayName"] == "Zoom" and not {"signOn", "hidden", "told"} & set(app)
    assert registration["credentials"] and not {"asks", "addresses", "publicClient"} & set(registration)


# -- Policies --------------------------------------------------------------------------------------


def test_a_custom_profile_keeps_the_names_of_its_settings_and_no_value(db, two_tenants):
    alpha, _ = two_tenants
    path = "./Vendor/MSFT/Policy/Config/ADMX_x"
    custom = {
        "@odata.type": "#microsoft.graph.windows10CustomConfiguration",
        "id": "custom",
        "displayName": "Local admin",
        "omaSettings": [{"displayName": "Admin password", "omaUri": path, "value": SECRET}],
        "assignments": [],
    }
    seed.seed_tenant(db, alpha, intune_kw={"configurations": [*idata.CONFIGURATIONS, custom]})
    rows = _rows(db, alpha, "intune_policies", "configuration_profile")
    assert rows["custom"]["custom"] == [{"name": "Admin password", "path": path}]
    assert "custom" not in rows["ring-broad"] and SECRET not in str(rows)


LIMIT = {
    "@odata.type": "#microsoft.graph.deviceEnrollmentLimitConfiguration",
    "id": "lim_Limit",
    "displayName": "Engineers",
    "priority": 1,
    "limit": 15,
}
SETUP = {
    "@odata.type": "#microsoft.graph.windows10EnrollmentCompletionPageConfiguration",
    "id": "esp_Windows10EnrollmentCompletionPageConfiguration",
    "displayName": "New laptops",
    "priority": 1,
    "showInstallationProgress": True,
    "installProgressTimeoutInMinutes": 60,
    "allowDeviceUseOnInstallFailure": False,
    "selectedMobileAppIds": ["app-chrome"],
}


def _given(id_, *rows):
    return {id_: [idata._target("groupAssignmentTarget", g) for g in rows]}


def test_other_enrolment_settings_and_who_gets_them(db, two_tenants):
    alpha, _ = two_tenants
    given = {**_given("lim_Limit", "g-eng"), **_given("esp_Windows10EnrollmentCompletionPageConfiguration", "g-new")}
    seed.seed_tenant(
        db, alpha, autopilot_kw={"policies": [*apd.POLICIES, LIMIT, SETUP], "assignments": given, "notices": []}
    )
    rows = _rows(db, alpha, "autopilot", "enrolment_setting")
    assert {k: r["kind"] for k, r in rows.items()} == {
        "7f1c_DefaultLimit": "limit",
        "7f1c_DefaultWindowsHelloForBusiness": "hello",
        "lim_Limit": "limit",
        "esp_Windows10EnrollmentCompletionPageConfiguration": "setup",
    }
    everybody, engineers = rows["7f1c_DefaultLimit"], rows["lim_Limit"]
    assert everybody["default"] and everybody["settings"] == {"limit": 5} and "assignments" not in everybody
    assert not engineers["default"] and [a["groupId"] for a in engineers["assignments"]] == ["g-eng"]
    assert rows["esp_Windows10EnrollmentCompletionPageConfiguration"]["apps"] == ["app-chrome"]


def test_an_enrolment_setting_whose_groups_werent_read_says_so(db, two_tenants):
    alpha, _ = two_tenants
    seed.seed_tenant(db, alpha, autopilot_kw={"policies": [LIMIT], "assignments": {}, "notices": []})
    assert "assignments" not in _rows(db, alpha, "autopilot", "enrolment_setting")["lim_Limit"]


# -- Apps sent out by Intune -----------------------------------------------------------------------


def _status(db, tenant_id) -> list[str]:
    return list(intune_apps.status(TenantSnapshot(db, store.get_tenant(db, tenant_id))).values())


def test_apps_intune_sends_out(db, two_tenants):
    alpha, _ = two_tenants
    seed.seed_tenant(db, alpha)
    rows = _rows(db, alpha, "intune_apps", "intune_app")
    assert _status(db, alpha) == ["read"] * 3 and _run(db, alpha, "intune_apps") == "succeeded"
    assert "app-everyones" not in rows  # one Intune lists for everybody
    chrome, zipped = rows["app-chrome"], rows["app-7zip"]
    assert (chrome["type"], chrome["version"]) == ("win32LobApp", "140.0.7339.80")
    assert [(g["intent"], g["kind"]) for g in chrome["given"]] == [("required", "all_devices")]
    assert [(g["intent"], g["groupId"]) for g in zipped["given"]] == [
        ("available", "g-sales"),
        ("uninstall", "g-old-team"),
    ]
    assert rows["app-old"]["given"] == []
    assert rows["app-outlook-ios"]["licences"] == {"bought": 50, "used": 48, "account": "Contoso"}
    settings = _rows(db, alpha, "intune_apps", "intune_app_setting")
    assert settings["set-outlook-ios"]["settings"] == [
        "IntuneMAMAllowedAccountsOnly",
        "com.microsoft.outlook.EmailProfile",
    ]
    assert settings["set-teams-android"]["settings"] == ["sign_in"]
    assert settings["A_edge"]["apps"] == ["com.microsoft.msedge"]
    covered = _rows(db, alpha, "intune_apps", "intune_covered_apps")
    assert covered["T_android-outlook"]["apps"] == ["com.microsoft.office.outlook"]
    for found in (rows, settings, covered):
        assert SECRET not in json.dumps(found)


def test_an_app_whose_groups_werent_read_isnt_one_nobody_gets(db, two_tenants):
    alpha, _ = two_tenants
    seed.seed_tenant(
        db, alpha, intune_apps_kw={"status": {"app-chrome/assignments": ERROR, "T_ios-office/apps": ERROR}}
    )
    rows = _rows(db, alpha, "intune_apps", "intune_app")
    assert "given" not in rows["app-chrome"] and rows["app-office"]["given"]
    assert set(_rows(db, alpha, "intune_apps", "intune_covered_apps")) == {"T_android-outlook"}


@pytest.mark.parametrize(
    ("answer", "state"),
    [
        (ERROR, "failed"),
        (DENIED, "unavailable"),
        ((404, {"error": {"code": "NotFound", "message": "x"}}), "unavailable"),
    ],
)
def test_one_list_that_isnt_answered_doesnt_lose_the_others(db, two_tenants, answer, state):
    alpha, _ = two_tenants
    seed.seed_tenant(db, alpha, intune_apps_kw={"status": {"mobileApps": answer}})
    assert _status(db, alpha) == [state, "read", "read"]
    assert not _rows(db, alpha, "intune_apps", "intune_app")
