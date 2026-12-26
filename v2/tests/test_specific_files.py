"""The library's SharePoint, sharing, Teams and phone entries (reports/specific/files.py, sharing.py and teams.py) whose
rows are rare, each on made-up data with what it should find beside what only looks like it. An entry that finds nothing
says "None found", so one that can't find anything would say so for every client."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests.test_answers_email_files import ago, month  # noqa: F401 (month is a fixture)

MB, GB = 1024**2, 1024**3


def ahead(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(days: int) -> str:
    return ago(days)[:10]


# What each kind of row looks like when nothing about it is out of the ordinary. ``{}`` is the row's own name.
SITE = {
    "url": "https://x.sharepoint.com/sites/{}", "siteId": "id-{}", "template": "Group", "files": 40, "activeFiles": 2,
    "storageUsed": GB, "storageAllocated": 100 * GB, "lastActivityDate": day(2), "externalSharing": False,
    "anyoneLinks": 0, "guestLinks": 0, "companyLinks": 0, "memberLinks": 0, "pageViews": 4, "owner": "Ann",
    "ownerPrincipalName": "ann@x.com", "deleted": False, "concealed": False,
}  # fmt: skip
# Ann and Carol work here, Bob's account is blocked and Left's is gone, so a OneDrive's name here is its owner's.
ONEDRIVE = {
    "url": "https://x-my.sharepoint.com/personal/{}", "owner": "{}", "ownerPrincipalName": "{}", "files": 40,
    "activeFiles": 2, "storageUsed": GB, "storageAllocated": 100 * GB, "lastActivityDate": day(2), "deleted": False,
    "concealed": False,
}  # fmt: skip
ACCESS = {
    "url": "https://x.sharepoint.com/sites/{}", "name": "{}", "template": "Group", "access": [], "admins": [],
    "adminGroups": [], "everyone": None, "everyoneKnown": True, "externalSharing": False, "group": None, "guests": [],
    "guestCount": 0, "memberCount": 3, "ownerCount": 2, "owners": [], "userList": True, "sharePointRead": True,
}  # fmt: skip
LIBRARY = {
    "site": "Finance", "siteUrl": "https://x.sharepoint.com/sites/finance", "library": "{}", "files": 40, "folders": 1,
    "current": GB, "versions": 0, "total": GB, "maxVersion": 1, "personal": False, "preservationHold": False,
    "lastModified": ago(2), "complete": True,
}  # fmt: skip
STORED = {
    "site": "{}", "siteUrl": "https://x.sharepoint.com/sites/{}", "url": "https://x.sharepoint.com/sites/{}",
    "used": GB, "current": GB, "versions": 0, "recycleBin": 0, "staleBytes": 0, "limit": None, "state": "normal",
    "system": False, "personal": False, "lastModified": ago(2), "complete": True,
}  # fmt: skip
NUMBER = {
    "number": "+4416329601{}", "state": "activated", "use": "unassigned", "line": "primary", "type": "callingPlan",
    "city": "Leeds", "country": "GB", "target": None,
}  # fmt: skip


def shared(**more) -> dict:
    return {
        "name": "{}", "path": "{}", "site": "Finance", "library": "Documents", "personal": False, "folder": False,
        "siteUrl": "https://x.sharepoint.com/sites/finance", "sharedBy": "ann@x.com", "sharedAt": ago(40),
        "lastModified": ago(2), "links": [], "people": [], "grants": [], "externalPeople": [], "internalPeople": [],
        "exposure": None, "anyoneLinks": 0, "orgLinks": 0, "neverExpires": False, "expires": None,
    } | more  # fmt: skip


def company_link(can: str) -> dict:
    link = {"scope": "organization", "type": can, "expires": None, "external": [], "people": [], "password": False}
    return {"links": [link], "orgLinks": 1, "exposure": "organization"}


def ending(when: str) -> dict:
    grant = {"who": "Anyone with the link", "kind": "anyone", "how": "Anyone link", "can": "View", "outside": True}
    link = {"scope": "anonymous", "type": "view", "expires": when, "external": [], "people": [], "password": False}
    return {"grants": [{**grant, "expires": when}], "links": [link], "exposure": "anyone", "expires": when}


OUTSIDE = {"externalPeople": ["pat@supplier.com"], "exposure": "external"}


def channel(name: str, **more) -> dict:
    return {
        "id": name, "name": name, "type": "private", "createdDateTime": ago(400), "membersRead": True, "memberCount": 2,
        "ownerCount": 1, "guestCount": 0, "externalCount": 0, "members": [],
    } | more  # fmt: skip


def granted(how: str) -> dict:
    return {"access": [{"who": "Somebody", "how": how, "can": "View", "outside": False}]}


def in_group(kind: str) -> dict:
    who = {"id": "somebody", "name": "Somebody", "kind": kind, "outside": False}
    return {"groups": [{"id": 1, "name": "Readers", "role": "visitors", "memberCount": 1, "members": [who]}]}


GROUP = {
    "displayName": "{}", "kind": "microsoft365", "isTeam": True, "examined": True, "visibility": "Private",
    "memberCount": 5, "guestCount": 0, "guests": [], "createdDateTime": ago(400), "outsideMemberCount": 0,
    "enabledOwnerCount": 2,
    "owners": [{"type": "user", "name": "Ann", "upn": "ann@x.com", "enabled": True}] * 2,
}  # fmt: skip
NOBODY = {"owners": [], "enabledOwnerCount": 0}
TEAM = {
    "displayName": "{}", "visibility": "Private", "createdDateTime": ago(400), "lastActivity": day(2), "activeUsers": 3,
    "channels": [], "apps": [],
}  # fmt: skip

# The entry, where its rows come from, what they usually look like, those it should find and those it shouldn't.
RARE = [
    ("sites-empty", "sharepoint_usage", "site", SITE, {"bare": {"files": 0}}, {"one": {"files": 1}}),
    (
        "sites-never-used", "sharepoint_usage", "site", SITE,
        {"never": {"lastActivityDate": None}},
        {"long-ago": {"lastActivityDate": day(200)}, "lately": {}},
    ),
    (
        "sites-unused-shared", "sharepoint_usage", "site", SITE,
        {"open": {"lastActivityDate": day(120), "externalSharing": True}},
        {
            "closed": {"lastActivityDate": day(120)},
            "used": {"externalSharing": True},
            "not-said": {"lastActivityDate": day(120), "externalSharing": None},
        },
    ),
    (
        "sites-open-to-guests-too", "site_access", "site", ACCESS,
        {"all": {"everyone": "all"}},
        {"staff": {"everyone": "members"}, "few": {}, "unread": {"everyoneKnown": False}},
    ),
    (
        "sites-access-unknown", "site_access", "site", ACCESS,
        {"unread": {"everyoneKnown": False}},
        {"all": {"everyone": "all"}, "few": {}},
    ),
    (
        "site-grants-groups", "site_access", "site", ACCESS,
        {"by-group": granted("Microsoft 365 or security group")},
        {"by-site-group": granted("Site members group"), "by-link": granted("Sharing link")},
    ),
    (
        "site-grants-links", "site_access", "site", ACCESS,
        {"by-link": granted("Sharing link")},
        {"by-group": granted("Microsoft 365 or security group"), "by-guest": granted("Guest")},
    ),
    (
        "site-people-security-groups", "site_permissions", "site",
        {"url": "https://x.sharepoint.com/sites/{}", "name": "{}", "lists": [], "subsites": []},
        {"security": in_group("security_group")},
        {"team": in_group("group_members"), "person": in_group("person"), "all": in_group("everyone")},
    ),
    (
        "libraries-empty", "sharepoint_storage", "library_storage", LIBRARY,
        {"bare": {"files": 0}},
        {"one": {"files": 1}, "ten": {"files": 10}},
    ),
    (
        "libraries-many-files", "sharepoint_storage", "library_storage", LIBRARY,
        {"at": {"files": 300_000}, "over": {"files": 1_200_000}},
        {"under": {"files": 299_999}},
    ),
    (
        "site-storage-own-limit", "sharepoint_storage", "site_storage", STORED,
        {"own": {"limit": 10 * GB}},
        {"shared-pool": {}},
    ),
    (
        "onedrives-empty", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"ann@x.com": {"files": 0}},
        {"carol@x.com": {"files": 1}},
    ),
    (
        "onedrives-quiet", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"ann@x.com": {"lastActivityDate": day(120)}},
        {"carol@x.com": {}, "bob@x.com": {"lastActivityDate": day(120)}, "left@x.com": {"lastActivityDate": day(120)}},
    ),
    (
        "onedrives-too-big-to-sync", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"ann@x.com": {"files": 300_000}},
        {"carol@x.com": {"files": 299_999}},
    ),
    (
        "onedrives-deleted-people", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"left@x.com": {}},
        {"ann@x.com": {}, "bob@x.com": {}},
    ),
    (
        "links-ending-week", "shared_files", "shared_item", shared(),
        {"soon": ending(ahead(3)), "seventh": ending(ahead(7))},
        {"eighth": ending(ahead(8)), "ended": ending(ago(3)), "never": ending(None)},
    ),
    (
        "company-links-edit", "shared_files", "shared_item", shared(),
        {"edit": company_link("edit")},
        {"view": company_link("view"), "outside": OUTSIDE},
    ),
    (
        "shared-outside-old", "shared_files", "shared_item", shared(),
        {"old": {**OUTSIDE, "lastModified": ago(400)}},
        {"newer": {**OUTSIDE, "lastModified": ago(300)}, "inside": {"lastModified": ago(400)}},
    ),
    (
        "onedrive-sharers-outside", "shared_files", "shared_item", shared(personal=True, owner="{}"),
        {"outside": OUTSIDE},
        {"company": company_link("view")},
    ),
    (
        "teams-new", "teams", "team", TEAM,
        {"new": {"createdDateTime": ago(5)}},
        {"older": {"createdDateTime": ago(40)}, "not-said": {"createdDateTime": None}},
    ),
    (
        "teams-one-person", "groups", "group", GROUP,
        {"one": {"memberCount": 1}, "nobody": {"memberCount": 0}},
        {"two": {"memberCount": 2}, "unread": {"examined": False, "memberCount": None},
         "group": {"memberCount": 1, "isTeam": False}},
    ),
    (
        "teams-no-owner", "groups", "group", GROUP,
        {"nobody": NOBODY},
        {"owned": {}, "unread": {**NOBODY, "examined": False}, "group": {**NOBODY, "isTeam": False}},
    ),
    (
        "phone-numbers-conferences", "phone_numbers", "phone_number", NUMBER,
        {"001": {"use": "conferenceAssigned"}},
        {"002": {}, "003": {"use": "voiceApplicationAssigned"}, "004": {"use": "somethingNew"}},
    ),
    (
        "phone-numbers-private", "phone_numbers", "phone_number", NUMBER,
        {"001": {"line": "private"}},
        {"002": {}, "003": {"line": "alternate"}, "004": {"line": None}},
    ),
    (
        "phone-numbers-not-working", "phone_numbers", "phone_number", NUMBER,
        {"001": {"state": "assignmentPending"}, "002": {"state": "updateFailed"}},
        {"003": {}},
    ),
]  # fmt: skip


def filled(usual: dict, name: str, more: dict) -> dict:
    """The usual row under a name of its own, with what's different about it."""
    own = {k: v.replace("{}", name) if isinstance(v, str) else v for k, v in (usual | more).items()}
    return {**own, "_id": name}


def found(month, key: str, column: int = 0) -> set[str]:  # noqa: F811
    entry = ENTRIES[key]
    report = data_reports.build(month.db, month.tenant, entry.report, datetime.now(UTC), opens=data_reports.everything)
    says = judge(report, entry)
    assert not says.problem, says.problem
    return {str(says.section.rows[r][column]) for r in says.rows}


@pytest.mark.parametrize(("key", "collector", "kind", "usual", "yes", "no"), RARE, ids=[r[0] for r in RARE])
def test_an_entry_finds_its_rows_and_only_those(month, key, collector, kind, usual, yes, no):  # noqa: F811
    month.put("now", collector, kind, lambda _: [filled(usual, n, more) for n, more in (yes | no).items()])
    rows = found(month, key)
    assert len(rows) == len(yes) and all(any(n in row.casefold() for row in rows) for n in yes), rows
    month.put("now", collector, kind, lambda _: [filled(usual, n, more) for n, more in no.items()])
    assert found(month, key) == set()


def test_sites_that_got_smaller_are_told_from_a_month_ago(month):  # noqa: F811
    was = {"smaller": 3 * GB, "a-little": GB + 100, "same": GB, "bigger": GB - 500 * MB}
    month.put(
        "then", "sharepoint_usage", "site", lambda _: [filled(SITE, n, {"storageUsed": v}) for n, v in was.items()]
    )
    month.put("now", "sharepoint_usage", "site", lambda _: [filled(SITE, n, {}) for n in (*was, "new")])
    (row,) = found(month, "sites-shrinking")
    assert row == "Smaller"


@pytest.mark.parametrize(
    ("key", "yes"),
    [("channels-no-owner", {"alone"}), ("channels-new", {"new"}), ("channels-not-read", {"unread"})],
)
def test_channels_that_need_a_look(month, key, yes):  # noqa: F811
    channels = [
        channel("usual"),
        channel("alone", ownerCount=0),
        channel("new", createdDateTime=ago(3)),
        channel("unread", membersRead=False, memberCount=None, ownerCount=None),
        channel("open", type="standard", ownerCount=0, createdDateTime=ago(3), membersRead=False),
    ]
    month.put("now", "teams", "team", lambda _: [filled(TEAM, "Sales", {"channels": channels})])
    assert found(month, key, column=1) == yes


def test_personal_addresses_are_told_from_a_companys(month):  # noqa: F811
    def item(who):
        grant = {"who": who, "kind": "guest", "how": "Direct", "can": "View", "outside": True, "expires": None}
        return filled(shared(), who, {"externalPeople": [who], "exposure": "external", "grants": [grant]})

    people = ["sam@gmail.com", "pat@supplier.com"]
    month.put("now", "shared_files", "shared_item", lambda _: [item(p) for p in people])
    rows = found(month, "outside-people-personal")
    assert "sam@gmail.com" in rows and "pat@supplier.com" not in rows
