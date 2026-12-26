"""Routes to admin fixtures: which apps hold a Microsoft Graph permission, as Microsoft lists them from Graph's own
side, and who owns each app. Shaped like the real Graph responses."""

from __future__ import annotations

import json
import re

import responses

from officesentry.graph import GRAPH_ROOT
from tests import graphdata as gd

V1 = f"{GRAPH_ROOT}/v1.0"
OWNERS_URL = re.compile(re.escape(V1) + r"/(servicePrincipals|applications)/[^/]+/owners(\?.*)?$")
ASSIGNED_URL = re.compile(re.escape(V1) + r"/servicePrincipals/[^/]+/appRoleAssignedTo(\?.*)?$")

GRANTS: dict[str, list[str]] = {}  # permissions on Microsoft Graph, by service principal, on top of graphdata's
GIVEN: dict[str, list[dict]] = {}  # who an app was given to, by its service principal
OWNERS: dict[str, list[dict]] = {}  # by the id of the app here, or of its registration

# For the live recording, which predates both calls: no app was given a permission worth a route, and nobody owns one.
LIVE_STAND_INS: dict[str, dict] = {
    "/v1.0/servicePrincipals/{id}/appRoleAssignedTo": {"value": []},
    "/v1.0/servicePrincipals/{id}/owners": {"value": []},
    "/v1.0/applications/{id}/owners": {"value": []},
}


def owner(uid: str, name: str, upn: str | None, **fields) -> dict:
    kind = "user" if upn else "servicePrincipal"
    person = {"userPrincipalName": upn, "accountEnabled": True, "userType": "Member"} if upn else {}
    return {"@odata.type": f"#microsoft.graph.{kind}", "id": uid, "displayName": name, **person, **fields}


def granted(sid: str, permission: str) -> dict:
    return {
        "id": f"{sid}-{permission}",
        "appRoleId": gd._role_id(permission),
        "createdDateTime": "2025-05-20T08:00:00Z",
        "resourceId": "sp-graph",
        "resourceDisplayName": "Microsoft Graph",
    }


def mock_admin_apps(rsps, *, grants=None, owners=None, status=None) -> None:
    """``status`` answers a path ending in "appRoleAssignedTo" or "owners" with an (HTTP status, body) instead."""
    grants = GRANTS if grants is None else grants
    owners = OWNERS if owners is None else owners

    def assigned(request):
        resource = request.path_url.split("?")[0].split("/")[3]
        found = {**gd.APP_ROLE_ASSIGNMENTS}
        for sid, permissions in grants.items():
            found[sid] = [*found.get(sid, []), *(granted(sid, p) for p in permissions)]
        names = {sp["id"]: sp["displayName"] for sp in gd.SERVICE_PRINCIPALS}
        return GIVEN.get(resource, []) + [
            {**a, "principalId": sid, "principalType": "ServicePrincipal", "principalDisplayName": names.get(sid, sid)}
            for sid, given in found.items()
            for a in given
            if isinstance(a, dict) and a["resourceId"] == resource
        ]

    def owned(request):
        return owners.get(request.path_url.split("?")[0].split("/")[3], [])

    for url, answer in ((ASSIGNED_URL, assigned), (OWNERS_URL, owned)):
        refusal = next((r for path, r in (status or {}).items() if path in url.pattern), None)

        def callback(request, answer=answer, refusal=refusal):
            if refusal:
                return refusal[0], {}, json.dumps(refusal[1])
            return 200, {}, json.dumps({"value": answer(request)})

        rsps.add_callback(responses.GET, url, callback=callback, content_type="application/json")
