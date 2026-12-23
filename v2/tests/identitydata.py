"""What the 2.8 permission batch reads about identity: Entra ID Protection's risk detections, Intune's own admin
roles and access reviews, with dates relative to now, as Graph answers them."""

from __future__ import annotations

from tests.devicedata import days_ago

GRAPH = "https://graph.microsoft.com/v1.0"
DETECTIONS_URL = f"{GRAPH}/identityProtection/riskDetections"
INTUNE_ROLES_URL = f"{GRAPH}/deviceManagement/roleDefinitions"
INTUNE_ASSIGNMENTS_URL = f"{GRAPH}/deviceManagement/roleAssignments"
ALL_DEVICES = "adadadad-808e-44e2-905a-0b7873a8a531"


def _detection(id_, uid, upn, kind, level, state, days, city="London", country="GB", detail="none", ip="203.0.113.7"):
    return {
        "id": id_,
        "riskEventType": kind,
        "riskLevel": level,
        "riskState": state,
        "riskDetail": detail,
        "detectionTimingType": "offline" if kind == "leakedCredentials" else "realtime",
        "activity": "user" if kind == "leakedCredentials" else "signin",
        "activityDateTime": days_ago(days),
        "detectedDateTime": days_ago(days),
        "ipAddress": None if kind == "leakedCredentials" else ip,
        "location": None if kind == "leakedCredentials" else {"city": city, "state": None, "countryOrRegion": country},
        "userId": uid,
        "userPrincipalName": upn,
        "userDisplayName": upn.split("@")[0].title(),
    }


# Why RISKY_USERS (``graphdata``) are at risk: Ann signed in from an unfamiliar place, Bob's password leaked, and
# info@ was put right by a password reset.
RISK_DETECTIONS = [
    _detection("rd1", "u1", "ann@x.com", "unfamiliarFeatures", "medium", "atRisk", 5, "Paris", "FR"),
    _detection("rd2", "u2", "bob@x.com", "leakedCredentials", "high", "confirmedCompromised", 6),
    _detection(
        "rd3", "u7", "info@x.com", "passwordSpray", "high", "remediated", 30, "Lagos", "NG",
        "userPerformedSecuredPasswordReset", "198.51.100.20",
    ),
    _detection("rd4", "u1", "ann@x.com", "unfamiliarFeatures", "low", "dismissed", 41, "Lyon", "FR",
               "adminDismissedAllRiskForUser"),
]  # fmt: skip


def _role(id_, name, built_in=True):
    return {
        "@odata.type": "#microsoft.graph.deviceAndAppManagementRoleDefinition",
        "id": id_,
        "displayName": name,
        "description": f"What a {name} may do in Intune",
        "isBuiltIn": built_in,
        "rolePermissions": [],
    }


INTUNE_ROLES = [
    _role("ir-operator", "Help Desk Operator"),
    _role("ir-readonly", "Read Only Operator"),
    _role("ir-custom", "Branch device admin", built_in=False),
]


def _assignment(id_, name, members, scopes):
    return {
        "@odata.type": "#microsoft.graph.deviceAndAppManagementRoleAssignment",
        "id": id_,
        "displayName": name,
        "description": "",
        "members": members,
        "resourceScopes": scopes,
    }


INTUNE_ASSIGNMENTS = [
    _assignment("ia1", "Help desk", ["ig-helpdesk"], [ALL_DEVICES]),
    _assignment("ia2", "Branch office", ["ig-branch"], ["ig-devices"]),
]
# Which assignments Microsoft lists under each role.
INTUNE_ROLE_ASSIGNMENTS = {"ir-operator": ["ia1"], "ir-custom": ["ia2"]}


def _person(uid, name, upn, user_type="Member"):
    return {
        "@odata.type": "#microsoft.graph.user",
        "id": uid,
        "displayName": name,
        "userPrincipalName": upn,
        "accountEnabled": True,
        "userType": user_type,
    }


GROUP_NAMES = {"ig-helpdesk": "Help desk team", "ig-branch": "Branch IT", "ig-devices": "Branch laptops"}
GROUP_PEOPLE = {
    "ig-helpdesk": [_person("u1", "Ann", "ann@x.com"), _person("u5", "Eve", "eve@x.com")],
    "ig-branch": [_person("u3", "Guest", "g#EXT#@x.com", "Guest")],
}


# -- Access reviews ----------------------------------------------------------------------------------

REVIEWS_URL = f"{GRAPH}/identityGovernance/accessReviews/definitions"
GA_ROLE = "62e90394-69f5-4237-9190-012177145e10"
ROLE_SCOPE = {
    "@odata.type": "#microsoft.graph.principalResourceMembershipsScope",
    "principalScopes": [
        {
            "@odata.type": "#microsoft.graph.accessReviewQueryScope",
            "query": "/v1.0/users",
            "queryType": "MicrosoftGraph",
        }
    ],
    "resourceScopes": [
        {
            "@odata.type": "#microsoft.graph.accessReviewQueryScope",
            "query": f"/beta/roleManagement/directory/roleDefinitions/{GA_ROLE}",
            "queryType": "MicrosoftGraph",
        }
    ],
}
GUEST_SCOPE = {
    "@odata.type": "#microsoft.graph.accessReviewQueryScope",
    "query": "./members/microsoft.graph.user/?$count=true&$filter=(userType eq 'Guest')",
    "queryType": "MicrosoftGraph",
}
EVERY_GROUP = {
    "@odata.type": "#microsoft.graph.accessReviewQueryScope",
    "query": "/groups?$filter=(groupTypes/any(c:c+eq+'Unified'))&$count=true",
    "queryType": "MicrosoftGraph",
}


def review(id_, name, scope, every=None, months=3, reviewers=None, status="InProgress"):
    pattern = {"type": "absoluteMonthly", "interval": months, "dayOfMonth": 0}
    return {
        "id": id_,
        "displayName": name,
        "status": status,
        "createdDateTime": days_ago(400),
        "scope": scope,
        "instanceEnumerationScope": every,
        "reviewers": reviewers or [],
        "settings": {"recurrence": {"pattern": pattern, "range": {"type": "noEnd"}} if months else None},
    }


def ran(id_, start, end, status="Applied"):
    """One time a review ran, ``start`` and ``end`` in days before today."""
    return {"id": id_, "startDateTime": days_ago(start), "endDateTime": days_ago(end), "status": status}


def decided(**counts) -> list[dict]:
    """Decisions of one round: ``decided(Approve=2, NotReviewed=1)``."""
    nobody = {"id": "00000000-0000-0000-0000-000000000000", "displayName": "", "userPrincipalName": ""}
    ann = {"id": "u1", "displayName": "Ann", "userPrincipalName": "ann@x.com"}
    return [
        {"id": f"{d}-{n}", "decision": d, "reviewedBy": nobody if d == "NotReviewed" else ann}
        for d, count in counts.items()
        for n in range(count)
    ]


OWNERS = [{"query": "./owners", "queryType": "MicrosoftGraph", "queryRoot": None}]
ACCESS_REVIEWS = [
    review("ar-admins", "Global Administrators, quarterly", ROLE_SCOPE, reviewers=[{"query": "/v1.0/users/u1"}]),
    review("ar-guests", "Guests in every team", GUEST_SCOPE, every=EVERY_GROUP, months=1, reviewers=OWNERS),
]
# When each ran. The guests' review runs once in each group.
REVIEW_ROUNDS = {
    "ar-admins": [ran("i1", 100, 86), ran("i2", 10, -4, "InProgress")],
    "ar-guests": [ran("i3", 40, 26), ran("i4", 40, 26)],
}
REVIEW_DECISIONS = {
    "i1": decided(Approve=2, Deny=1),
    "i2": decided(NotReviewed=3),
    "i3": decided(Approve=1, NotReviewed=4),
    "i4": decided(NotReviewed=5),
}
