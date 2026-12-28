"""Intune's, Windows 365's and the provisioning log as Microsoft sends them, and a Microsoft that answers for them.

https://learn.microsoft.com/graph/api/intune-auditing-auditevent-list
https://learn.microsoft.com/graph/api/provisioningobjectsummary-list
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import responses

GRAPH = "https://graph.microsoft.com/v1.0"
INTUNE = "/deviceManagement/auditEvents"
PROVISIONING = "/auditLogs/provisioning"
CLOUD_PCS = "/deviceManagement/virtualEndpoint/auditEvents"
NOW = datetime.now(UTC).replace(microsecond=0)


def ago(days: float = 0, minutes: float = 0) -> str:
    return (NOW - timedelta(days=days, minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def person(upn: str = "ann@alpha.example") -> dict:
    return {
        "type": "ItPro",
        "auditActorType": "ItPro",
        "userPermissions": ["*"],
        "applicationId": "c44b4083-3bb0-49c1-b47d-974e53cbdf3c",
        "applicationDisplayName": "Microsoft Intune portal extension",
        "userPrincipalName": upn,
        "servicePrincipalName": None,
        "ipAddress": None,
        "userId": "u-1",
    }


def app(name: str = "Patch tool") -> dict:
    return {
        "type": "Application",
        "auditActorType": "Application",
        "applicationId": "a-1",
        "applicationDisplayName": name,
        "userPrincipalName": None,
    }


def record(
    rid: str,
    activity: str,
    on: str | list[str],
    *,
    at: str | None = None,
    category: str = "Device",
    component: str = "ManagedDevices",
    resource: str = "ManagedDevice",
    operation: str = "Action",
    who: dict | None = None,
    changed: list[tuple] = (),
    result: str = "Success",
) -> dict:
    return {
        "id": rid,
        "displayName": activity,
        "componentName": component,
        "activity": None,
        "activityDateTime": at or ago(3),
        "activityType": activity,
        "activityOperationType": operation,
        "activityResult": result,
        "correlationId": f"c-{rid}",
        "category": category,
        "actor": who or person(),
        "resources": [
            {
                "displayName": name,
                "auditResourceType": resource,
                "type": resource,
                "resourceId": f"r-{name}",
                "modifiedProperties": [{"displayName": p, "oldValue": a, "newValue": b} for p, a, b in changed],
            }
            for name in ([on] if isinstance(on, str) else on)
        ],
    }


def policy(rid: str, kind: str, name: str, operation: str = "Patch", category: str = "DeviceConfiguration", **more):
    more.setdefault("component", category)
    return record(rid, f"{operation} {kind}", name, operation=operation, category=category, resource=kind, **more)


def account(
    rid: str,
    action: str,
    who: str,
    *,
    at: str | None = None,
    app: str = "Slack",
    status: str = "success",
    code: str = "",
    reason: str = "",
    skip: str = "",
    kind: str = "User",
    changed: list[tuple] = (),
) -> dict:
    return {
        "id": rid,
        "activityDateTime": at or ago(3),
        "tenantId": "t-1",
        "jobId": "Slack.1",
        "cycleId": "cy",
        "changeId": rid,
        "provisioningAction": action,
        "durationInMilliseconds": 120,
        "servicePrincipal": {"id": "sp-1", "displayName": app},
        "sourceSystem": {"id": "1", "displayName": "Azure Active Directory", "details": {}},
        "targetSystem": {"id": "2", "displayName": app, "details": {"ApplicationId": "x"}},
        "initiatedBy": {"id": "", "displayName": "Azure AD Provisioning Service", "initiatorType": "system"},
        "sourceIdentity": {
            "id": f"id-{who}",
            "displayName": who.split("@")[0].title(),
            "identityType": kind,
            "details": {"id": f"id-{who}", "odatatype": kind, "UserPrincipalName": who},
        },
        "targetIdentity": {"id": "", "displayName": "", "identityType": kind, "details": {}},
        "provisioningStatusInfo": {
            "status": status,
            "errorInformation": {
                "errorCode": code,
                "reason": reason,
                "additionalDetails": None,
                "errorCategory": "failure",
                "recommendedAction": None,
            }
            if code
            else None,
        },
        "provisioningSteps": [
            {
                "name": "EntryExportAdd",
                "provisioningStepType": "export",
                "status": status,
                "description": reason,
                "details": {"SkipReason": skip} if skip else {},
            }
        ],
        "modifiedProperties": [{"displayName": p, "oldValue": a, "newValue": b} for p, a, b in changed],
    }


class Microsoft:
    """Answers for the three logs: what's in the time asked for, in no order, a page at a time."""

    def __init__(self, page: int = 50, add=None):
        self.logs: dict[str, list[dict]] = {INTUNE: [], PROVISIONING: [], CLOUD_PCS: []}
        self.answers: dict[str, tuple[int, dict]] = {}  # a path that answers something else
        self.fails = lambda path, lo, hi: False  # a stretch of time it doesn't answer for
        self.asked: list[tuple[str, str, str]] = []
        self.page = page
        self.before = lambda path: None  # what happens while it's being asked
        for path in self.logs:
            (add or responses.add_callback)(responses.GET, GRAPH + path, callback=self._answer)

    def _answer(self, request):
        url = urlsplit(request.url)
        path, asked = url.path.removeprefix("/v1.0"), parse_qs(url.query)
        self.before(path)
        if path in self.answers:
            status, body = self.answers[path]
            return status, {}, json.dumps(body)
        lo, hi = re.fullmatch(
            r"activityDateTime gt (\S+) and activityDateTime lt (\S+)", asked["$filter"][0]
        ).groups()  # fmt: skip
        self.asked.append((path, lo, hi))
        if self.fails(path, lo, hi):
            return 504, {}, json.dumps({"error": {"code": "GatewayTimeout", "message": "Too slow"}})
        held = [r for r in self.logs[path] if lo[:19] < r["activityDateTime"][:19] < hi[:19]]
        held.sort(key=lambda r: r["id"][::-1])
        start = int(asked.get("$skiptoken", ["0"])[0])
        body: dict = {"value": held[start : start + self.page]}
        if start + self.page < len(held):
            body["@odata.nextLink"] = (
                f"{GRAPH}{path}?$filter=activityDateTime gt {lo} and activityDateTime lt {hi}"
                f"&$skiptoken={start + self.page}"
            )
        return 200, {}, json.dumps(body)


def refused(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}
