"""Teams fixtures (channels, channel members, installed apps, the team activity report), shaped like Graph's.

The teams are ``groupdata``'s: Sales (g1), Project Phoenix (g2) and Board (g4).
"""

import json
import re
from datetime import UTC, datetime, timedelta

import responses

from officesentry.graph import GRAPH_ROOT

V1 = f"{GRAPH_ROOT}/v1.0"
BETA = f"{GRAPH_ROOT}/beta"
TODAY = datetime.now(UTC).date()
HOME = "home-tenant-id"
PARTNER = "partner-tenant-id"


def _channel(cid, name, kind="standard", created="2025-02-01T09:00:00Z"):
    return {
        "id": cid,
        "displayName": name,
        "membershipType": kind,
        "createdDateTime": created,
        "tenantId": HOME,
        "isArchived": False,
        "email": "",
    }


def _member(name, email, roles=(), tenant=HOME):
    return {
        "@odata.type": "#microsoft.graph.aadUserConversationMember",
        "id": f"m-{email}",
        "roles": list(roles),
        "displayName": name,
        "userId": f"u-{email}",
        "email": email,
        "tenantId": tenant,
    }


CHANNELS = {
    "g1": [_channel("c1", "General"), _channel("c2", "Deals", "private")],
    "g2": [
        _channel("c3", "General"),
        _channel("c4", "Design"),
        _channel("c5", "Supplier", "shared", "2026-03-01T09:00:00Z"),
    ],
    "g4": [_channel("c6", "General")],
}
MEMBERS = {
    "c2": [_member("Alice", "alice@x.com", ["owner"]), _member("Bob", "bob@x.com")],
    "c5": [
        _member("Carol", "carol@x.com", ["owner"]),
        _member("Gail Guest", "gail@partner.example", ["guest"]),
        _member("Pat Partner", "pat@partner.example", tenant=PARTNER),
    ],
}


def _app(name, method, version="1.0.0"):
    return {
        "id": f"i-{name}",
        "teamsApp": {"id": f"a-{name}", "displayName": name, "distributionMethod": method},
        "teamsAppDefinition": {"id": f"d-{name}", "displayName": name, "version": version},
    }


APPS = {
    "g1": [_app("Planner", "store"), _app("Expenses bot", "sideloaded", "0.3")],
    "g2": [_app("Planner", "store"), _app("Contoso CRM", "organization")],
    "g4": [],
}


def _ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


def _activity(tid, name, last, users, messages=0, *, channels=None, guests=0):
    return {
        "reportRefreshDate": _ago(2),
        "teamId": tid,
        "teamName": name,
        "teamType": "Private",
        "lastActivityDate": last,
        "isDeleted": False,
        "details": [
            {
                "reportPeriod": 90,
                "activeUsers": users,
                "activeChannels": (1 if users else 0) if channels is None else channels,
                "activeSharedChannels": 0,
                "activeExternalUsers": 0,
                "guests": guests,
                "channelMessages": messages,
                "postMessages": 0,
                "replyMessages": 0,
                "meetingsOrganized": 0,
            }
        ],
    }


ACTIVITY = [
    _activity("g1", "Sales", _ago(3), 6, 120),
    _activity("g2", "Project Phoenix", _ago(20), 3, 14),
    _activity("g4", "Board", _ago(140), 0),
]
# The same report where Microsoft hides names in usage reports (its default): every team's ID is all zeros
# and its name a code, as the test tenant answered on 12 Oct 2026.
CONCEALED_ACTIVITY = [
    _activity("00000000-0000-0000-0000-000000000000", f"{n:032X}", last, users)
    for n, (last, users) in enumerate(((_ago(3), 6), (_ago(20), 3), (None, 0)), start=1)
]


def group_activity(gid, name, last) -> dict:
    """One group in Microsoft's activity report (getOffice365GroupsActivityDetail)."""
    return {
        "reportRefreshDate": _ago(2),
        "groupId": gid,
        "groupDisplayName": name,
        "isDeleted": False,
        "ownerPrincipalName": "",
        "lastActivityDate": last,
        "groupType": "Private",
        "memberCount": 3,
        "exchangeReceivedEmailCount": 0,
        "sharePointActiveFileCount": 0,
        "reportPeriod": "90",
    }


GROUP_ACTIVITY = [
    group_activity("g1", "Sales", _ago(3)),
    group_activity("g2", "Project Phoenix", _ago(20)),
    group_activity("g3", "Marketing", _ago(5)),
    group_activity("g4", "Board", None),
    group_activity("g5", "Provisioned", _ago(200)),
]


# What the recording of a real tenant lacks: a team's own settings, and the groups activity report where names are
# hidden, as the teams one was.
LIVE_STAND_INS = {
    "/beta/reports/getOffice365GroupsActivityDetail(period='D90')": {
        "value": [group_activity("00000000-0000-0000-0000-000000000000", f"{n:032X}", None) for n in range(1, 4)]
    },
}


def settings(members=True, guests=False, archived=False) -> dict:
    """GET /teams/{id}, as far as Office Sentry reads it: ``members`` may change anything, and so may ``guests``."""
    return {
        "isArchived": archived,
        "memberSettings": dict.fromkeys(
            (
                "allowCreateUpdateChannels",
                "allowCreatePrivateChannels",
                "allowDeleteChannels",
                "allowAddRemoveApps",
                "allowCreateUpdateRemoveTabs",
                "allowCreateUpdateRemoveConnectors",
            ),
            members,
        ),
        "guestSettings": {"allowCreateUpdateChannels": guests, "allowDeleteChannels": guests},
        "messagingSettings": {
            "allowUserEditMessages": True,
            "allowUserDeleteMessages": True,
            "allowOwnerDeleteMessages": True,
        },
    }


LIVE_STAND_INS["/v1.0/teams/{id}"] = settings()
SETTINGS = {"g2": settings(guests=True)}


def mock_teams(
    rsps, *, channels=None, members=None, apps=None, activity=None, status=200, gone=(), team_settings=None, groups=None
):
    """Graph's Teams calls for the seeded teams. ``status`` answers every per-team call (403: not approved); teams and
    channels in ``gone`` answer 404, as one being deleted does."""
    channels = CHANNELS if channels is None else channels
    members = MEMBERS if members is None else members
    apps = APPS if apps is None else apps
    denied = {"error": {"code": "Forbidden", "message": "Missing role permissions on the request."}}

    def serve(table):
        def callback(request):
            key = request.path_url.split("?")[0].split("/")[-2]
            if status != 200:
                return status, {}, json.dumps(denied)
            if key in gone:
                return 404, {}, json.dumps({"error": {"code": "NotFound", "message": "No such thread."}})
            return 200, {}, json.dumps({"value": table.get(key, [])})

        return callback

    for pattern, table in (
        (r"/teams/[^/]+/channels(\?.*)?$", channels),
        (r"/teams/[^/]+/channels/[^/]+/members(\?.*)?$", members),
        (r"/teams/[^/]+/installedApps(\?.*)?$", apps),
    ):
        rsps.add_callback(
            responses.GET, re.compile(re.escape(V1) + pattern), callback=serve(table), content_type="application/json"
        )
    rsps.get(
        f"{BETA}/reports/getOffice365GroupsActivityDetail(period='D90')",
        json={"value": GROUP_ACTIVITY if groups is None else groups},
    )
    given = SETTINGS if team_settings is None else team_settings

    def team(request):  # Directory.Read.All is enough for this one, so ``status`` doesn't touch it
        tid = request.path_url.split("?")[0].split("/")[-1]
        if tid in gone:
            return 404, {}, json.dumps({"error": {"code": "NotFound", "message": "No such team."}})
        return 200, {}, json.dumps({"id": tid, **given.get(tid, settings())})

    rsps.add_callback(
        responses.GET, re.compile(re.escape(V1) + r"/teams/[^/?]+$"), callback=team, content_type="application/json"
    )
    rsps.get(
        f"{BETA}/reports/getTeamsTeamActivityDetail(period='D90')",
        json={"value": ACTIVITY if activity is None else activity},
    )
