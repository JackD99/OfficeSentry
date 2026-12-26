"""The demo's routes to admin rights: a group that holds a role and is owned by somebody who isn't an admin, and an
app left over from a mailbox move that can still give anyone any role.

Used by ``demo_data.py`` and ``demo_world.py``, which add them to the fixtures of the clients that have them. Every
name is made up.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from tests import adminroutesdata, graphdata, groupdata

GROUP, APP = "g-itadmins", "sp-mover"
PRIVILEGED_ROLE_ADMIN = "e8611ab8-c189-46e8-94e1-60213ab1f814"  # Microsoft's built-in role template ID


def _iso(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _user(u: dict) -> dict:
    fields = ("id", "displayName", "userPrincipalName", "accountEnabled", "userType")
    return {"@odata.type": "#microsoft.graph.user"} | {k: u[k] for k in fields if k in u}


def _plus(swaps: dict, module, name: str, more) -> None:
    """Add to one of a module's fixtures, swapped already or not."""
    given = swaps.get(module, {})
    now = given.get(name, getattr(module, name))
    swaps[module] = {**given, name: [*now, *more] if isinstance(now, list) else {**now, **more}}


def role_group(swaps: dict, admin: dict, owner: dict) -> None:
    """IT administrators holds Privileged Role Administrator; an admin is in it and somebody else owns it."""
    name = "IT administrators"
    locked = {"unified": False, "mail": False, "security": True, "isAssignableToRole": True}
    _plus(swaps, groupdata, "GROUPS", [groupdata._group(GROUP, name, created=_iso(900), **locked)])
    _plus(swaps, groupdata, "OWNERS", {GROUP: [_user(owner)]})
    _plus(swaps, groupdata, "MEMBERS", {GROUP: [_user(admin)]})
    held = {
        "id": "a70",
        "roleDefinitionId": PRIVILEGED_ROLE_ADMIN,
        "principalId": GROUP,
        "directoryScopeId": "/",
        "principal": {"@odata.type": "#microsoft.graph.group", "id": GROUP, "displayName": name},
    }
    _plus(swaps, graphdata, "ROLE_ASSIGNMENTS", [held])


def app_id(name: str) -> str:
    """An app's ID, in Microsoft's form and the same at every client, as one maker's app is."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://demo.invalid/apps/{name}"))


def apps_with_roles(swaps: dict) -> None:
    """An app that holds an admin role is in the client's list of apps too, as it always is at Microsoft."""
    given = swaps.get(graphdata, {})
    apps = {sp["id"] for sp in given.get("SERVICE_PRINCIPALS", graphdata.SERVICE_PRINCIPALS)}
    for a in given.get("ROLE_ASSIGNMENTS", graphdata.ROLE_ASSIGNMENTS):
        holder = a["principal"]
        if holder["@odata.type"].endswith("servicePrincipal") and holder["id"] not in apps:
            apps.add(holder["id"])
            app = {
                "id": holder["id"],
                "appId": app_id(f"{holder['displayName']} {holder['id']}"),
                "displayName": holder["displayName"],
                "appOwnerOrganizationId": f"org-{holder['id']}",
                "publisherName": f"{holder['displayName']} Ltd",
                "servicePrincipalType": "Application",
                "accountEnabled": True,
            }
            _plus(swaps, graphdata, "SERVICE_PRINCIPALS", [app])


def sign_on_apps(swaps: dict) -> None:
    """Two apps people sign in to with their Microsoft 365 account: one's certificate runs out this month, and the
    other's has already been replaced."""
    apps = []
    for name, lasts in (("PeopleBase HR", (24,)), ("Roamly Travel", (24, 1100))):
        ident = f"sp-{name.split()[0].lower()}"
        dates = [{"startDateTime": _iso(max(1095 - days, 0)), "endDateTime": _iso(-days)} for days in lasts]
        apps.append(
            {
                "id": ident,
                "appId": app_id(name),
                "displayName": name,
                "appOwnerOrganizationId": f"org-{ident}",
                "publisherName": f"{name} Ltd",
                "servicePrincipalType": "Application",
                "accountEnabled": True,
                "passwordCredentials": [],
                "keyCredentials": [
                    {"keyId": f"{ident}-{n}", "type": "AsymmetricX509Cert", "usage": usage, **d}
                    for n, d in enumerate(dates)
                    for usage in ("Sign", "Verify")
                ],
            }
        )
    _plus(swaps, graphdata, "SERVICE_PRINCIPALS", apps)


def people_of_apps(swaps: dict, users: list[dict], app: str) -> None:
    """Who may use each app: everybody, but for ``app``, which only ``users`` were given, and the HR one, given to a
    group. The first of them looks after the first app registered there, and nobody after the others."""
    given = swaps.setdefault(graphdata, {})
    limited = {app, "sp-peoplebase"}
    given["SERVICE_PRINCIPALS"] = [
        sp | {"appRoleAssignmentRequired": sp["id"] in limited}
        for sp in given.get("SERVICE_PRINCIPALS", graphdata.SERVICE_PRINCIPALS)
    ]
    everyone = {"principalId": "g-everyone", "principalType": "Group", "principalDisplayName": "All staff"}
    people = [
        {"principalId": u["id"], "principalType": "User", "principalDisplayName": u["displayName"]} for u in users
    ]
    _plus(swaps, adminroutesdata, "GIVEN", {"sp-peoplebase": [everyone], app: people})
    registered = given.get("APPLICATIONS", graphdata.APPLICATIONS)
    _plus(swaps, adminroutesdata, "OWNERS", {registered[0]["id"]: [_user(users[0])]})


def left_over_app(swaps: dict, owner: dict) -> None:
    """The mailbox move finished long ago; its app still has everything it was given, and somebody's name on it."""
    app = {
        "id": APP,
        "appId": app_id("Mailbox Mover"),
        "displayName": "Mailbox Mover",
        "appOwnerOrganizationId": f"org-{APP}",
        "publisherName": "Mailbox Mover Ltd",
        "servicePrincipalType": "Application",
        "accountEnabled": True,
    }
    _plus(swaps, graphdata, "SERVICE_PRINCIPALS", [app])
    given = [
        {**adminroutesdata.granted(APP, p), "createdDateTime": _iso(620)}
        for p in ("RoleManagement.ReadWrite.Directory", "User.Read.All")
    ]
    _plus(swaps, graphdata, "APP_ROLE_ASSIGNMENTS", {APP: given})
    _plus(
        swaps,
        graphdata,
        "APP_SIGN_INS",
        [graphdata._activity(app_id("Mailbox Mover"), applicationAuthenticationClient=540)],
    )
    _plus(swaps, adminroutesdata, "OWNERS", {APP: [_user(owner)]})
