"""What Microsoft answers for the settings only its security baseline asks about (``collectors/microsoft_baseline.py``),
in its documented shapes: a client that has started on them, with some on, some partly and some off."""

from __future__ import annotations

GRAPH = "https://graph.microsoft.com"
DEFAULT_URL = f"{GRAPH}/beta/policies/defaultAppManagementPolicy"
POLICIES_URL = f"{GRAPH}/beta/policies/appManagementPolicies"
APPROVALS_URL = f"{GRAPH}/beta/deviceManagement/operationApprovalPolicies"
ENROLMENT_URL = f"{GRAPH}/beta/deviceManagement/deviceEnrollmentConfigurations"
INTUNE_URL = f"{GRAPH}/v1.0/deviceManagement"
EVERYONE = "#microsoft.graph.allLicensedUsersAssignmentTarget"
GROUP = "#microsoft.graph.groupAssignmentTarget"


def restriction(kind: str, state: str = "enabled", since: str | None = None, exempt=()) -> dict:
    return {
        "restrictionType": kind,
        "state": state,
        "restrictForAppsCreatedAfterDateTime": since,
        "maxLifetime": None,
        **({"excludeActors": {"customSecurityAttributes": list(exempt)}} if exempt else {}),
    }


def default_policy(*, on=True, state="enabled", since=None, tenants="enabled") -> dict:
    """The policy for every app, blocking new passwords and shared keys and apps open to every organisation."""
    added = [restriction(k, state, since) for k in ("passwordAddition", "symmetricKeyAddition")]
    return {
        "id": "00000000-0000-0000-0000-000000000000",
        "displayName": "Default app management tenant policy",
        "isEnabled": on,
        "applicationRestrictions": {
            "passwordCredentials": added,
            "keyCredentials": [],
            "audiences": {"azureAdMultipleOrgs": {"state": tenants, "restrictForAppsCreatedAfterDateTime": since}},
        },
        "servicePrincipalRestrictions": {"passwordCredentials": added, "keyCredentials": []},
    }


def app_policy(id_: str, name: str, state: str = "disabled", on: bool = True) -> dict:
    """A policy given to a few apps, which wins over the default for them."""
    added = [restriction(k, state) for k in ("passwordAddition", "symmetricKeyAddition")]
    return {
        "id": id_,
        "displayName": name,
        "isEnabled": on,
        "restrictions": {"passwordCredentials": added, "keyCredentials": []},
    }


def approval(id_: str, kind: str, platform: str = "notApplicable", approvers=("g-approvers",)) -> dict:
    return {
        "id": id_,
        "displayName": f"Approve {kind}",
        "policyType": kind,
        "policyPlatform": platform,
        "policySet": {"policyType": kind, "policyPlatform": platform},
        "approverGroupIds": list(approvers),
    }


def notice(id_: str, platform: str = "allPlatforms") -> dict:
    return {
        "@odata.type": "#microsoft.graph.deviceEnrollmentNotificationConfiguration",
        "id": id_,
        "displayName": f"New device ({platform})",
        "deviceEnrollmentConfigurationType": "enrollmentNotificationsConfiguration",
        "platformType": platform,
    }


def given(target: str = EVERYONE, **extra) -> dict:
    return {"id": f"a-{target[-12:]}", "target": {"@odata.type": target, **extra}}


DEFAULT_POLICY = default_policy()
APP_POLICIES = [app_policy("ap-scanner", "Scanner apps")]
APPROVALS = [approval("op-app", "app"), approval("op-script", "script")]
NOTICES = [notice("n-ios", "ios"), notice("n-win", "windows")]
ASSIGNMENTS = {"n-ios": [given()], "n-win": [given(GROUP, groupId="g1")]}
SECURE_BY_DEFAULT = False
LEGACY_SHAREPOINT = True  # goes in Microsoft's answer about SharePoint's settings

LIVE_STAND_INS = {
    "/beta/policies/defaultAppManagementPolicy": default_policy(on=False),
    "/beta/policies/appManagementPolicies": {"value": []},
    "/beta/deviceManagement/operationApprovalPolicies": {"value": []},
    "/v1.0/deviceManagement": {"settings": {"secureByDefault": False}},
}


def mock_baseline(rsps, *, default=None, policies=None, approvals=None, secure=None, status=None) -> None:
    """``status`` maps an address to an (HTTP status, body) answer instead. The notices are among the enrolment
    policies, so ``tests.seed.mock_autopilot`` answers with them."""
    status = status or {}
    for url, body in (
        (DEFAULT_URL, DEFAULT_POLICY if default is None else default),
        (POLICIES_URL, {"value": APP_POLICIES if policies is None else policies}),
        (APPROVALS_URL, {"value": APPROVALS if approvals is None else approvals}),
        (INTUNE_URL, {"settings": {"secureByDefault": SECURE_BY_DEFAULT if secure is None else secure}}),
    ):
        code, answer = status.get(url, (200, body))
        rsps.get(url, status=code, json=answer)


def mock_notices(rsps, assignments=None) -> None:
    for id_, rows in (ASSIGNMENTS if assignments is None else assignments).items():
        rsps.get(f"{ENROLMENT_URL}/{id_}/assignments", json={"value": rows})
