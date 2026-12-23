"""Made-up answers for Microsoft deadlines and what shipped beside it: Apple's certificate and tokens in Intune, what
activating each admin role asks for (PIM), groups on the old memberOf rule, and Exchange Web Services.

Shaped as Microsoft documents them, with the secrets it would send if asked (``KEEP-ME-OUT``) to prove they're never
stored.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import responses

from officesentry.graph import GRAPH_ROOT
from tests import graphdata as gd
from tests.groupdata import _group

PUSH_URL = f"{GRAPH_ROOT}/v1.0/deviceManagement/applePushNotificationCertificate"
APPS_URL = f"{GRAPH_ROOT}/v1.0/deviceAppManagement/vppTokens"
ENROLMENT_URL = f"{GRAPH_ROOT}/beta/deviceManagement/depOnboardingSettings"
ROLES_URL = f"{GRAPH_ROOT}/v1.0/policies/roleManagementPolicyAssignments"
PRIORITY_URL = f"{GRAPH_ROOT}/beta/groups"


def ahead(days: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def push(days: float, account: str | None = "apple@x.com") -> dict:
    return {
        "id": "6f3d1c1e-0000-4000-8000-000000000001",
        "appleIdentifier": account,
        "topicIdentifier": "com.apple.mgmt.External.1c1e",
        "lastModifiedDateTime": ahead(days - 365),
        "expirationDateTime": ahead(days),
        "certificateUploadStatus": None,
        "certificate": "KEEP-ME-OUT",
    }


def apps_token(tid: str, name: str, days: float, state: str = "valid") -> dict:
    return {
        "id": tid,
        "organizationName": name,
        "vppTokenAccountType": "business",
        "appleId": "apps@x.com",
        "expirationDateTime": ahead(days),
        "lastSyncDateTime": ahead(-1),
        "token": "KEEP-ME-OUT",
        "state": state,
        "lastSyncStatus": "completed",
    }


def enrolment_token(tid: str, name: str, days: float) -> dict:
    return {
        "id": tid,
        "appleIdentifier": "apple@x.com",
        "tokenExpirationDateTime": ahead(days),
        "lastModifiedDateTime": ahead(days - 365),
        "lastSuccessfulSyncDateTime": ahead(-1),
        "tokenName": name,
        "tokenType": "dep",
    }


APPLE_PUSH: dict | None = push(20)
APPLE_APPS = [apps_token("vpp1", "Contoso", 200)]
APPLE_ENROLMENT = [enrolment_token("dep1", "Contoso phones", 60)]


ASKED = ("MultiFactorAuthentication", "Justification")


def role_policy(role: str, *, asks=ASKED, approval=False, lasts="PT8H", context=None):
    """A role's PIM policy with the rules that matter and two that don't, as ``$expand`` returns them."""
    prefix = "#microsoft.graph.unifiedRoleManagementPolicy"
    return {
        "id": f"DirectoryRole_policy_{role}",
        "policyId": f"DirectoryRole_{role}",
        "scopeId": "/",
        "scopeType": "DirectoryRole",
        "roleDefinitionId": role,
        "policy": {
            "id": f"DirectoryRole_{role}",
            "displayName": "DirectoryRole",
            "rules": [
                {
                    "@odata.type": f"{prefix}ExpirationRule",
                    "id": "Expiration_Admin_Eligibility",
                    "isExpirationRequired": False,
                    "maximumDuration": "P365D",
                },
                {
                    "@odata.type": f"{prefix}EnablementRule",
                    "id": "Enablement_Admin_Assignment",
                    "enabledRules": ["Justification"],
                },
                {
                    "@odata.type": f"{prefix}ExpirationRule",
                    "id": "Expiration_EndUser_Assignment",
                    "isExpirationRequired": True,
                    "maximumDuration": lasts,
                },
                {
                    "@odata.type": f"{prefix}EnablementRule",
                    "id": "Enablement_EndUser_Assignment",
                    "enabledRules": list(asks),
                },
                {
                    "@odata.type": f"{prefix}ApprovalRule",
                    "id": "Approval_EndUser_Assignment",
                    "setting": {"isApprovalRequired": approval, "approvalStages": []},
                },
                {
                    "@odata.type": f"{prefix}AuthenticationContextRule",
                    "id": "AuthenticationContext_EndUser_Assignment",
                    "isEnabled": bool(context),
                    "claimValue": context or "",
                },
            ],
        },
    }


ROLE_POLICIES = [
    role_policy(gd.GA, approval=True, lasts="PT4H"),
    role_policy(gd.EXCH),
    role_policy(gd.READER, asks=()),  # not a privileged role
]

# Whether each group whose rule uses memberOf moved to MemberOf Next: "Standard" once it has. By group ID.
GROUP_PRIORITY: dict[str, str | None] = {}


def member_of_group(gid: str, name: str) -> dict:
    return _group(gid, name, unified=False, mail=False, security=True) | {
        "groupTypes": ["DynamicMembership"],
        "membershipRule": "user.memberOf -any (group.objectId -in ['s1'])",
        "membershipRuleProcessingState": "On",
    }


def mock_deadlines(rsps, *, push=None, apps=None, enrolment=None, roles=None, priority=None, status=None) -> None:
    """``status`` maps a URL to an (HTTP status, body) answer instead. Like Microsoft, each answers only the fields
    asked for, so a request that forgets its ``$select`` would get a certificate or token back: that fails the run."""
    status = status or {}
    priorities = GROUP_PRIORITY if priority is None else priority

    def only(request, row: dict) -> dict:
        fields = parse_qs(urlsplit(request.url).query).get("$select", [""])[0]
        sent = {k: v for k, v in row.items() if k in fields.split(",")} if fields else row
        assert "KEEP-ME-OUT" not in str(sent), f"{request.url} asks for a secret"
        return sent

    def add(url: str, rows, one: bool = False) -> None:
        def answer(request):
            if one:
                return 200, {}, json.dumps(only(request, rows))
            return 200, {}, json.dumps({"value": [only(request, r) for r in rows]})

        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            rsps.add_callback(responses.GET, url, callback=answer, content_type="application/json")

    certificate = APPLE_PUSH if push is None else push
    if certificate:
        add(PUSH_URL, certificate, one=True)
    else:  # none uploaded
        rsps.get(PUSH_URL, status=404, json={"error": {"code": "ResourceNotFound", "message": "Not found"}})
    add(APPS_URL, APPLE_APPS if apps is None else apps)
    add(ENROLMENT_URL, APPLE_ENROLMENT if enrolment is None else enrolment)
    add(ROLES_URL, ROLE_POLICIES if roles is None else roles)
    add(PRIORITY_URL, [{"id": g, "dynamicMembershipPriority": p} for g, p in priorities.items()])
