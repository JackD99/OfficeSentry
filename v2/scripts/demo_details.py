"""What the demo's detailed device and app reports read: how each device came into Intune, the apps Intune sends out and
who gets them, what enrolment asks for, how people sign in to each app, what the apps registered here ask for, the apps
on each company computer and the work apps people use on phones.

Used by ``demo_data.py`` and ``demo_world.py``, which add it to the fixtures of their clients. Every name is made up,
except those of well-known apps.
"""

from __future__ import annotations

import zlib
from datetime import UTC, datetime, timedelta

from officesentry import extra_data
from officesentry.intune_apps import PHONE_APPS
from tests import autopilotdata, devicedata, graphdata, groupdata, intunedata, laptopdata, trustdata, weaknessdata
from tests.computerappsdata import GB, computer, used
from tests.intuneappsdata import app, to

GRAPH_ID = "00000003-0000-0000-c000-000000000000"
SCOPES = ("openid", "profile", "email", "offline_access", "User.Read", "Mail.Read", "Mail.Send", "Calendars.Read")


def _iso(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now(swaps: dict, module, name: str):
    return swaps.get(module, {}).get(name, getattr(module, name))


def _put(swaps: dict, module, name: str, value) -> None:
    swaps[module] = {**swaps.get(module, {}), name: value}


def add(swaps: dict, seed: dict, base: str, name: str, users: list[dict]) -> None:
    """Add all of it to a client's fixtures (``swaps``) and to what its tenant is made from (``seed``). ``users`` are
    its people, whose names the devices are in."""

    def pick(what: str, who: str = "") -> float:
        return zlib.crc32(f"{base}|details|{what}|{who}".encode()) / 0xFFFFFFFF

    _devices(swaps, pick)
    _defender(swaps, pick)
    _records(swaps, pick, users)
    _sign_on(swaps, pick, base)
    _registrations(swaps)
    if not (seed.get("intune_kw") or {}).get("status"):  # a client without Intune sends nothing out
        groups = _groups(swaps)
        _enrolment(swaps, seed, groups)
        _custom(seed)
        seed["intune_apps_kw"] = _apps(swaps, seed, pick, groups, name)
        seed["detected_apps"] = [*(seed.get("detected_apps") or trustdata.DETECTED_APPS), *_more_apps(swaps, pick)]
        seed["computer_apps_kw"] = {
            "computers": _on_computers(swaps, seed, pick),
            "phones": _on_phones(swaps, pick, users),
        }


def _groups(swaps: dict) -> tuple[str, str, str]:
    """A group with staff in it, a smaller one, and one that has nobody."""
    members = _now(swaps, groupdata, "MEMBERS")
    ids = [g["id"] for g in _now(swaps, groupdata, "GROUPS")]
    filled = sorted((g for g in ids if members.get(g)), key=lambda g: -len(members[g]))
    return filled[0], filled[-1], next((g for g in ids if not members.get(g)), filled[-1])


def told(db, tenant_id: int, at: str) -> None:
    """The client was told about the extra data that's kept, on this day."""
    extra_data.told(db, tenant_id, [i.key for i in extra_data.offered(db, tenant_id)], "demo")
    for table, column in (("extra_data_told", "told_at"), ("audit_log", "ts")):
        only = " AND action = 'extra_data_on'" if table == "audit_log" else ""
        db.execute(f"UPDATE {table} SET {column} = ? WHERE tenant_id = ?{only}", (at, tenant_id))


# -- What's on each computer and phone -------------------------------------------------------------


def _more_apps(swaps: dict, pick) -> list[dict]:
    """What nearly every computer has, and what somebody put on one or two of them."""
    pcs = sum(d["operatingSystem"] == "Windows" for d in _now(swaps, devicedata, "MANAGED_DEVICES"))
    if not pcs:
        return []
    rows = [
        ("Microsoft Teams", "25290.205.4069.4894", pcs - 1, "Microsoft Corporation"),
        ("Adobe Acrobat (64-bit)", "25.001.20756", max(1, round(pcs * 0.9)), "Adobe"),
        ("Company Portal", "11.2.1495.0", pcs - 1, "Microsoft Corporation"),
        ("Dropbox", "236.4.5918", max(1, pcs // 18), "Dropbox, Inc."),
        ("Java 8 Update 401", "8.0.4010.10", max(1, pcs // 14), "Oracle Corporation"),
        ("Steam", "2.10.91.91", 1, "Valve Corporation"),
        ("NordVPN", "7.48.2.0", 1, "Nord Security"),
        ("Nmap 7.98", "7.98", 1, "Nmap Project"),
    ]
    return [
        trustdata._app(f"more{n}", name, version, on, maker)
        for n, (name, version, on, maker) in enumerate(rows)
        if n < 3 or pick("has", name) < 0.7
    ]


def _on_computers(swaps: dict, seed: dict, pick) -> list[dict]:
    """The apps Installed apps lists, each on as many computers as it says, for the company's own. One computer was
    never finished: it has none of what everybody else has."""
    managed = [d for d in _now(swaps, devicedata, "MANAGED_DEVICES") if d["operatingSystem"] in ("Windows", "macOS")]
    systems = {d["id"]: "macOS" if d["operatingSystem"] == "macOS" else "windows" for d in managed}
    owned = [d for d in managed if d.get("managedDeviceOwnerType") == "company"]
    unfinished = max((d["id"] for d in owned), key=lambda i: pick("unfinished", i), default=None)
    on: dict[str, list[dict]] = {i: [] for i in systems}
    for one in seed.get("detected_apps") or trustdata.DETECTED_APPS:
        name, known = one["displayName"].strip(), (seed.get("on_devices") or {}).get(one["id"])
        if known is not None:
            chosen = [d["id"] for d in known]
        else:
            free = [
                i
                for i, system in systems.items()
                if system == one["platform"] and i != unfinished and not any(a["displayName"] == name for a in on[i])
            ]
            chosen = sorted(free, key=lambda i: pick(name, i))[: one["deviceCount"]]
        for i in chosen if name else ():
            on[i].append(one)
    out = []
    for d in owned:
        n = pick("memory", _model(d))
        memory = 4 if n < 0.08 else 8 if n < 0.35 else 16 if n < 0.9 else 32
        home = systems[d["id"]] == "windows" and pick("edition", d["id"]) > 0.95
        out.append(computer(d["id"], *on[d["id"]], memory=memory * GB, sku=101 if home else 48))
    return out


def _model(device: dict) -> str:
    return f"{device.get('manufacturer')} {device.get('model')}"


def _on_phones(swaps: dict, pick, users: list[dict]) -> list[dict]:
    """Outlook, Teams and more on the phones that read mail in the Outlook app, most of them under a policy."""
    ours, managed = {u["id"] for u in users}, {}
    for d in _now(swaps, devicedata, "MANAGED_DEVICES"):
        managed.setdefault((d.get("userPrincipalName"), d["operatingSystem"]), d["id"])
    names = {u["id"]: u["userPrincipalName"] for u in users}
    out = []
    for d in _now(swaps, graphdata, "EXCHANGE").get("Get-MobileDevice", ()):
        who, tag, runs = d["Identity"].split("\\")[0], d["Guid"], d["DeviceOS"].split()[0]
        n, ident = pick("work apps", tag), managed.get((names.get(who), runs))
        if who not in ours or d["ClientType"] != "Outlook" or runs not in ("iOS", "Android") or (n > 0.8 and not ident):
            continue
        system, last = "ios" if runs == "iOS" else "android", 1 + int(n * 6) if n > 0.06 else 110
        for name in ("Outlook", "Teams", *(["OneDrive"] if n < 0.4 else []), *(["Excel"] if n > 0.6 else [])):
            app_id = PHONE_APPS[name][0 if system == "ios" else 1]
            more = {"managedDeviceId": ident} if ident else {}
            row = used(f"reg-{tag}-{name}", who, app_id, tag, system=system, days=last, **more)
            out.append({**row, "flaggedReasons": ["rootedDevice"] if 0.5 < n < 0.51 else ["none"]})
    return out


# -- Devices ---------------------------------------------------------------------------------------


def _devices(swaps: dict, pick) -> None:
    out = []
    for d in _now(swaps, devicedata, "MANAGED_DEVICES"):
        n, system = pick("came in", d["id"]), d.get("operatingSystem")
        personal = d.get("managedDeviceOwnerType") == "personal"
        more = {
            "enrollmentProfileName": "",
            "isSupervised": False,
            "subscriberCarrier": "",
            "partnerReportedThreatState": "",
        }
        if system == "Windows":
            way = "windowsAzureADJoin" if n < 0.6 else "windowsAutoEnrollment" if n < 0.9 else "deviceEnrollmentManager"
            category = "Meeting rooms" if way == "deviceEnrollmentManager" else "Office" if n < 0.75 else "Unknown"
            more |= {"enrollmentProfileName": "Office laptops" if n < 0.4 else ""}
        elif system in ("iOS", "Android"):
            android = system == "Android"
            way = (
                "userEnrollment"
                if personal
                else "androidEnterpriseFullyManaged"
                if android
                else "appleBulkWithUser"
                if n < 0.6
                else "userEnrollment"
            )
            category = "People's own phones" if personal else "Company phones"
            more |= {
                "isSupervised": way == "appleBulkWithUser",
                "enrollmentProfileName": "Company phones" if way == "appleBulkWithUser" else "",
                "subscriberCarrier": ("EE", "Vodafone", "O2")[int(n * 2.99)],
                "androidSecurityPatchLevel": _iso(200 if n < 0.45 else 25)[:10] if android else "",
                "partnerReportedThreatState": "highSeverity" if n > 0.94 else "secured",
            }
        else:
            way, category = "appleBulkWithUser", "Office"
        out.append({**d, "deviceEnrollmentType": way, "deviceCategoryDisplayName": category, **more})
    _put(swaps, devicedata, "MANAGED_DEVICES", out)


def _defender(swaps: dict, pick) -> None:
    """A few computers whose Defender is months behind, and how risky each device is by the weaknesses on it."""
    states = {}
    for id_, state in _now(swaps, laptopdata, "ANTIVIRUS").items():
        n = pick("defender", id_)
        back = 5 if n > 0.95 else 1 if n > 0.75 else 0
        month = 2511 - back
        version = {"antiMalwareVersion": f"4.18.{month}0.5", "engineVersion": f"1.1.{month}0.1"} if back else {}
        states[id_] = {**state, **version}
    _put(swaps, laptopdata, "ANTIVIRUS", states)
    serious: dict[str, int] = {}
    for row in _now(swaps, weaknessdata, "WEAKNESSES"):
        if row.get("vulnerabilitySeverityLevel") in ("Critical", "High"):
            serious[row["deviceId"]] = serious.get(row["deviceId"], 0) + 1
    devices = []
    for d in _now(swaps, weaknessdata, "DEVICES"):
        n, open_ = pick("risk", d["id"]), serious.get(d["id"], 0)
        risk = "High" if n > 0.98 else "Medium" if n > 0.94 else "Low" if n > 0.88 else "None"
        quiet = d.get("healthStatus") != "Active" or d.get("onboardingStatus") != "onboarded"
        exposed = "None" if quiet else "High" if open_ > 20 else "Medium" if open_ > 6 else "Low"
        devices.append({**d, "riskScore": risk, "exposureLevel": exposed})
    _put(swaps, weaknessdata, "DEVICES", devices)


def _records(swaps: dict, pick, users: list[dict]) -> None:
    """Whose name each Entra ID record is in: whoever has the device, somebody since deleted, or nobody."""
    ids = {u["userPrincipalName"]: u["id"] for u in users}
    people = {
        d.get("azureADDeviceId"): {"id": ids[upn], "userPrincipalName": upn}
        for d in _now(swaps, devicedata, "MANAGED_DEVICES")
        if (upn := d.get("userPrincipalName")) in ids
    }
    out = []
    for e in _now(swaps, devicedata, "ENTRA_DEVICES"):
        owner = people.get(e.get("deviceId"))
        if owner is None and pick("record", e["id"]) < 0.6:
            owner = {"id": f"gone-{e['id']}", "userPrincipalName": "former.colleague@example.com"}
        out.append({**e, "registeredOwners": [owner] if owner else []})
    _put(swaps, devicedata, "ENTRA_DEVICES", out)


# -- Connected apps --------------------------------------------------------------------------------


def _sign_on(swaps: dict, pick, base: str) -> None:
    out = []
    for sp in _now(swaps, graphdata, "SERVICE_PRINCIPALS"):
        signing = [k for k in sp.get("keyCredentials") or [] if k.get("usage") == "Sign"]
        n = pick("sign on", sp["id"])
        mode = (
            "saml" if signing else "password" if sp["id"] == "sp-expense" or n > 0.85 else "oidc" if n < 0.4 else None
        )
        blocked = "DisabledDueToViolationOfServicesAgreement" if sp["id"] == "sp-survey" and n < 0.5 else "NotDisabled"
        told = [] if "travel" in sp["displayName"].lower() or n > 0.9 else [f"it@{base}.example"]
        more = {
            "preferredSingleSignOnMode": mode,
            "loginUrl": f"https://{sp['id'].removeprefix('sp-')}.example/login" if mode else None,
            "disabledByMicrosoftStatus": blocked,
            "notificationEmailAddresses": told if signing else [],
            "tags": [
                "WindowsAzureActiveDirectoryIntegratedApp",
                *(["HideApp"] if "ackup" in sp["displayName"] else []),
            ],
        }
        if signing:  # the oldest is the one in use until somebody changes over
            thumb = {k["keyId"]: f"{zlib.crc32(k['keyId'].encode()):08X}" * 5 for k in signing}
            more["keyCredentials"] = [
                {**k, "customKeyIdentifier": thumb.get(k["keyId"])} for k in sp.get("keyCredentials") or []
            ]
            first = min(signing, key=lambda k: k["endDateTime"])
            more["preferredTokenSigningKeyThumbprint"] = thumb[first["keyId"]]
        out.append({**sp, **more})
    _put(swaps, graphdata, "SERVICE_PRINCIPALS", out)


def _registrations(swaps: dict) -> None:
    """The first app asks for more than was agreed and has a test address left in; an older one signs in the old way."""
    roles = _now(swaps, graphdata, "RESOURCE_APP_ROLES")
    names = [{"id": f"s-{s.lower()}", "value": s} for s in SCOPES]
    _put(
        swaps,
        graphdata,
        "RESOURCE_APP_ROLES",
        {**roles, "sp-graph": {**roles["sp-graph"], "oauth2PermissionScopes": names}},
    )
    held = {r["value"]: r["id"] for r in roles["sp-graph"]["appRoles"]}
    out = []
    for n, a in enumerate(_now(swaps, graphdata, "APPLICATIONS")):
        old = n > 0 and "Sync" not in a["displayName"]
        asks = [{"id": "s-user.read", "type": "Scope"}, {"id": "s-mail.send", "type": "Scope"}]
        if old:
            asks.append({"id": held["User.Read.All"], "type": "Role"})
        web = [f"https://forms-{n}.azurewebsites.net/signin", "https://localhost:7071/signin"]
        out.append(
            {
                **a,
                "requiredResourceAccess": [{"resourceAppId": GRAPH_ID, "resourceAccess": asks}],
                "web": {
                    "redirectUris": ["http://crm.example/callback"] if old else web,
                    "implicitGrantSettings": {"enableAccessTokenIssuance": old, "enableIdTokenIssuance": old},
                },
                "spa": {"redirectUris": []},
                "publicClient": {"redirectUris": ["http://localhost"] if old else []},
                "isFallbackPublicClient": old,
            }
        )
    _put(swaps, graphdata, "APPLICATIONS", out)
    # The website's form was once given more than it asks for now.
    first = out[0]
    sps, sid = _now(swaps, graphdata, "SERVICE_PRINCIPALS"), f"sp-{first['id']}"
    if any(sp.get("appId") == first["appId"] for sp in sps):
        return
    _put(
        swaps,
        graphdata,
        "SERVICE_PRINCIPALS",
        [
            *sps,
            {
                "id": sid,
                "appId": first["appId"],
                "displayName": first["displayName"],
                "appOwnerOrganizationId": _now(swaps, graphdata, "ORGANIZATION")["id"],
                "servicePrincipalType": "Application",
                "accountEnabled": True,
                "passwordCredentials": [],
                "keyCredentials": [],
                "appRoleAssignmentRequired": False,
                "preferredSingleSignOnMode": None,
                "loginUrl": None,
                "disabledByMicrosoftStatus": None,
                "notificationEmailAddresses": [],
                "tags": [],
            },
        ],
    )
    grant = {
        "clientId": sid,
        "resourceId": "sp-graph",
        "consentType": "AllPrincipals",
        "scope": "User.Read Calendars.Read",
    }
    _put(
        swaps,
        graphdata,
        "DELEGATED_GRANTS",
        [*_now(swaps, graphdata, "DELEGATED_GRANTS"), {"id": f"grant-{sid}", **grant}],
    )


# -- Intune ----------------------------------------------------------------------------------------


def _enrolment(swaps: dict, seed: dict, groups: tuple[str, str, str]) -> None:
    kind = "#microsoft.graph."
    limit, setup, hello = (
        "deviceEnrollmentLimitConfiguration",
        "windows10EnrollmentCompletionPageConfiguration",
        "deviceEnrollmentWindowsHelloForBusinessConfiguration",
    )
    progress = {
        "showInstallationProgress": True,
        "installProgressTimeoutInMinutes": 60,
        "allowDeviceUseOnInstallFailure": True,
        "allowDeviceResetOnInstallFailure": True,
        "trackInstallProgressForAutopilotOnly": True,
        "disableUserStatusTrackingAfterFirstUser": True,
    }
    rows = [
        {
            "@odata.type": kind + limit,
            "id": "dm_Limit",
            "displayName": "IT and meeting rooms",
            "priority": 1,
            "limit": 15,
        },
        {
            **progress,
            "@odata.type": kind + setup,
            "id": "esp_Windows10EnrollmentCompletionPageConfiguration",
            "displayName": "New laptops",
            "priority": 1,
            "allowDeviceUseOnInstallFailure": False,
            "selectedMobileAppIds": ["app-office", "app-chrome"],
        },
        {
            "@odata.type": kind + setup,
            "id": "7f1c_DefaultWindows10EnrollmentCompletionPageConfiguration",
            "displayName": "All users and all devices",
            "priority": 0,
            "showInstallationProgress": False,
        },
        {
            "@odata.type": kind + hello,
            "id": "7f1c_DefaultWindowsHelloForBusiness",
            "displayName": "All users and all devices",
            "priority": 0,
            "state": "enabled",
            "pinMinimumLength": 6,
            "pinMaximumLength": 127,
            "pinExpirationInDays": 0,
            "securityDeviceRequired": True,
            "unlockWithBiometricsEnabled": True,
            "securityKeyForSignIn": "enabled",
        },
    ]
    had = [p for p in _now(swaps, autopilotdata, "POLICIES") if p["id"] != "7f1c_DefaultWindowsHelloForBusiness"]
    changed = {"createdDateTime": _iso(500), "lastModifiedDateTime": _iso(150)}
    _put(swaps, autopilotdata, "POLICIES", [*had, *({**changed, **r} for r in rows)])
    given = {r["id"]: [{"id": f"{r['id']}-a", "target": _target(groups[r["id"] == "dm_Limit"])}] for r in rows[:2]}
    seed["autopilot_kw"] = {**(seed.get("autopilot_kw") or {}), "assignments": given, "notices": []}


def _target(group: str) -> dict:
    return intunedata._target("groupAssignmentTarget", group)["target"]


def _custom(seed: dict) -> None:
    """Two settings somebody wrote by hand, years ago."""
    kept = {**(seed.get("intune_kw") or {})}
    profile = {
        "@odata.type": "#microsoft.graph.windows10CustomConfiguration",
        "id": "cfg-by-hand",
        "displayName": "Old desktop settings",
        "createdDateTime": _iso(1100),
        "lastModifiedDateTime": _iso(900),
        "omaSettings": [
            {"displayName": "Turn off consumer features", "omaUri": f"{CSP}/Experience/AllowWindowsConsumerFeatures"},
            {"displayName": "Hide the News button", "omaUri": f"{CSP}/NewsAndInterests/AllowNewsAndInterests"},
        ],
        "assignments": [intunedata.ALL_DEVICES],
    }
    kept["configurations"] = [*(kept.get("configurations") or intunedata.CONFIGURATIONS), profile]
    seed["intune_kw"] = kept


CSP = "./Device/Vendor/MSFT/Policy/Config"


def _apps(swaps: dict, seed: dict, pick, groups: tuple[str, str, str], name: str) -> dict:
    """The apps sent out: some offered, one taken off everybody, one for a group since deleted, one nobody finished."""
    staff, few, empty = groups
    phone = {"vppTokenOrganizationName": name}
    people = len(_now(swaps, groupdata, "MEMBERS").get(staff, []))
    changed = _iso(40 + 300 * pick("changed"))
    apps = [
        app(
            "app-office", "officeSuiteApp", "Microsoft 365 Apps for Windows 10 and later", "Microsoft", changed=changed
        ),
        app("app-chrome", "win32LobApp", "Google Chrome", "Google", displayVersion="139.0.7258.67", changed=_iso(130)),
        app("app-7zip", "win32LobApp", "7-Zip", "Igor Pavlov", displayVersion="24.09", changed=_iso(500)),
        app("app-reader", "winGetApp", "Adobe Acrobat Reader", "Adobe", changed=changed),
        app("app-vpn", "windowsMobileMSI", "Office VPN", "Contoso", displayVersion="5.2", changed=_iso(800)),
        app("app-toolbar", "win32LobApp", "Shopping Toolbar", "", changed=_iso(300)),
        app("app-survey", "win32LobApp", "Site survey tool", "Contoso", changed=_iso(640)),
        app("app-old", "windowsMobileMSI", "Fax Printer Driver", "Contoso", assigned=False, changed=_iso(1200)),
        app("app-half", "win32LobApp", "Label Designer", assigned=False, publishingState="notPublished"),
        app(
            "app-outlook-ios",
            "iosVppApp",
            "Microsoft Outlook",
            "Microsoft",
            bundleId="com.microsoft.Office.Outlook",
            totalLicenseCount=people + 5,
            usedLicenseCount=people + 3,
            **phone,
        ),
        app(
            "app-scan-ios",
            "iosVppApp",
            "Pocket Scanner",
            "Contoso",
            bundleId="com.contoso.scanner",
            totalLicenseCount=60,
            usedLicenseCount=9,
            **phone,
        ),
        app(
            "app-teams-android",
            "androidManagedStoreApp",
            "Microsoft Teams",
            "Microsoft",
            packageId="com.microsoft.teams",
        ),
    ]
    assigned = {
        "app-office": [to("required")],
        "app-chrome": [to("required")],
        "app-7zip": [to("available", staff)],
        "app-reader": [to("available")],
        "app-vpn": [to("required", few)],
        "app-toolbar": [to("uninstall")],
        "app-survey": [to("required", "g-deleted-surveyors" if pick("survey") < 0.6 else empty)],
        "app-outlook-ios": [to("required", staff)],
        "app-scan-ios": [to("available", staff)],
        "app-teams-android": [to("available", staff)],
    }
    outlook = {
        "@odata.type": "#microsoft.graph.iosMobileAppConfiguration",
        "id": "set-outlook",
        "displayName": "Outlook on company iPhones",
        "createdDateTime": _iso(420),
        "lastModifiedDateTime": _iso(210),
        "targetedMobileApps": ["app-outlook-ios"],
        "settings": [
            {"appConfigKey": "com.microsoft.outlook.EmailProfile.EmailAddress", "appConfigKeyValue": "x"},
            {"appConfigKey": "IntuneMAMAllowedAccountsOnly", "appConfigKeyValue": "x"},
        ],
    }
    edge = {
        "@odata.type": "#microsoft.graph.targetedManagedAppConfiguration",
        "id": "A_edge",
        "displayName": "Edge home page on phones",
        "createdDateTime": _iso(300),
        "lastModifiedDateTime": _iso(300),
        "customSettings": [{"name": "com.microsoft.intune.mam.managedbrowser.homepage", "value": "x"}],
    }
    office = ("word", "excel", "powerpoint")
    covered = {
        "T_ios-office": ["com.microsoft.office.outlook", "com.microsoft.skype.teams", "com.microsoft.skydrive"]
        + [f"com.microsoft.office.{a}" for a in office],
        "T_android-outlook": ["com.microsoft.office.outlook"]
        + (["com.microsoft.teams", "com.microsoft.skydrive"] if pick("android") < 0.5 else []),
        "A_edge": ["com.microsoft.msedge"],
    }
    given = {"set-outlook": assigned["app-outlook-ios"], "A_edge": [to("required", staff)]}
    return {
        "apps": [{**a, "createdDateTime": _iso(1300)} for a in apps],
        "assigned": assigned,
        "device_settings": [outlook],
        "app_settings": [edge],
        "covered": covered,
        "given": given,
    }
