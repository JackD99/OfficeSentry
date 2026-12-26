"""The library's file and Teams entries that put a client's files, sharing, teams and people together
(reports/specific/files_tables.py and teams_tables.py): each finds what it should on made-up data and leaves what only
looks like it, and none of them takes something Microsoft was never asked for "none"."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import phone_numbers as phones
from officesentry.collectors import REGISTRY
from officesentry.reports import data_reports, registry
from officesentry.reports.specific import ENTRIES, files_tables, teams_tables
from tests.test_answers_email_files import ago, month  # noqa: F401 (month is a fixture)
from tests.test_specific_files import (
    ACCESS,
    GB,
    GROUP,
    NUMBER,
    ONEDRIVE,
    OUTSIDE,
    SITE,
    STORED,
    TEAM,
    channel,
    day,
    ending,
    filled,
    found,
    shared,
)

SOURCES = sorted(
    k for k, s in registry.SOURCES.items() if s.builder.__module__ in (files_tables.__name__, teams_tables.__name__)
)


def person(name: str, **more) -> dict:
    who = {"upn": f"{name}@x.com", "name": name, "enabled": name in ("ann", "carol")}
    return who | more


def owned(*who: dict, **more) -> dict:
    return {"owners": list(who), "ownerCount": sum(bool(w["enabled"]) for w in who)} | more


GUEST = person("g#EXT#", enabled=True)
STRANGER = person("", upn="pat@supplier.com", enabled=True)


def granted_to(who: str, **more) -> dict:
    return {"grants": [{"who": who, "kind": "person", "how": "Direct", "can": "Edit", "outside": False} | more]}


def by(who: str | None, **more) -> dict:
    return {"sharedBy": who, **OUTSIDE} | more


def in_channel(*members: tuple[str, str], **more) -> list[dict]:
    said = [{"email": e, "name": e, "role": r, "external": e.endswith("@partner.com")} for e, r in members]
    return [channel("one", members=said, memberCount=len(said), **more)]


def app(version: str, key: str = "a1") -> dict:
    return {"appId": key, "name": f"App {key}", "source": "Store", "version": version}


def number(who: str, **more) -> dict:
    return {"use": phones.PERSON, "target": who} | more


def team(**more) -> dict:
    return {"mail": "{}@x.com"} | more


# As RARE in test_specific_files: the entry, where its rows come from, what they usually look like, those it should
# find and those it shouldn't. The last says which column has the row's own name, when it isn't the first.
FINDS = [
    (
        "site-owners-left", "site_access", "site", ACCESS,
        {"blocked": owned(person("bob")), "gone": owned(person("left"))},
        {"here": owned(person("ann")), "guest": owned(GUEST), "elsewhere": owned(STRANGER), "nobody": {}},
    ),
    (
        "site-owners-outside", "site_access", "site", ACCESS,
        {"guest": owned(GUEST), "elsewhere": owned(STRANGER)},
        {"here": owned(person("ann")), "blocked": owned(person("bob"))},
    ),
    (
        "site-admins-left", "site_access", "site", ACCESS,
        {"blocked": {"admins": [person("bob")]}, "gone": {"admins": [person("left")]}},
        {"here": {"admins": [person("ann")]}, "group": {"adminGroups": ["Bob's old team"]}},
    ),
    (
        "site-admins-outside", "site_access", "site", ACCESS,
        {"guest": {"admins": [GUEST]}, "elsewhere": {"admins": [STRANGER]}},
        {"here": {"admins": [person("ann")]}, "blocked": {"admins": [person("bob")]}},
    ),
    (
        "site-admins-groups", "site_access", "site", ACCESS,
        {"group": {"adminGroups": ["Finance leads"]}},
        {"person": {"admins": [person("ann")]}},
    ),
    (
        "sites-no-label", "sharepoint_usage", "site", SITE,
        {"plain": {}},
        {"labelled": {"sensitivityLabel": "label-1"}},
    ),
    (
        "sites-labelled-shared", "sharepoint_usage", "site", SITE | {"sensitivityLabel": "label-1"},
        {"open": {"externalSharing": True}},
        {"closed": {}, "plain": {"externalSharing": True, "sensitivityLabel": None}},
    ),
    (
        "sites-any-computer", "sharepoint_usage", "site", SITE,
        {"open": {"unmanagedDevicePolicy": "None"}},
        {
            "browser": {"unmanagedDevicePolicy": "AllowLimitedAccess"},
            "blocked": {"unmanagedDevicePolicy": "BlockAccess"},
            "not-said": {},
        },
    ),
    (
        "onedrive-no-licence", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"left@x.com": {}},
        {"ann@x.com": {}, "bob@x.com": {}},
    ),
    (
        "onedrive-own-limit", "sharepoint_usage", "onedrive", ONEDRIVE,
        {"ann@x.com": {"storageAllocated": 500 * GB}},
        {"bob@x.com": {}, "carol@x.com": {}, "left@x.com": {"storageAllocated": None}},
    ),
    (
        "sharers-outside", "shared_files", "shared_item", shared(),
        {"ann@x.com": by("ann@x.com"), "bob@x.com": by("bob@x.com")},
        {"carol@x.com": by("carol@x.com", externalPeople=[], exposure="organization")},
    ),
    (
        "sharers-left", "shared_files", "shared_item", shared(),
        {"bob@x.com": by("bob@x.com"), "left@x.com": by("left@x.com")},
        {
            "ann@x.com": by("ann@x.com"),
            "earlier@x.com": by("earlier@x.com", externalPeople=[], exposure="organization"),
        },
    ),
    (
        "files-blocked-accounts", "shared_files", "shared_item", shared(),
        {"bob@x.com": granted_to("bob@x.com")},
        {
            "ann@x.com": granted_to("ann@x.com"),
            "left@x.com": granted_to("left@x.com"),
            "ended": granted_to("bob@x.com", expires=ago(3)),
        },
    ),
    (
        "sharing-libraries", "shared_files", "shared_item", shared(library="{}"),
        {"outside": OUTSIDE, "anyone": ending(None)},
        {"inside": {}, "personal": {**OUTSIDE, "personal": True}},
    ),
    (
        "sites-sharing-not-used", "sharepoint_usage", "site", SITE | {"externalSharing": True},
        {"idle": {}},
        {
            "linked": {"anyoneLinks": 2},
            "guests": {"guestLinks": 1},
            "not-said": {"anyoneLinks": None},
            "closed": {"externalSharing": False},
        },
    ),
    (
        "teams-same-name", "teams", "team", TEAM,
        {"Sales Team": {}, "sales": {}},
        {"Marketing": {}, "Sales North": {}},
    ),
    (
        "teams-unused-guests", "teams", "team", TEAM,
        {"quiet": {"lastActivity": day(200)}, "silent": {"lastActivity": None}},
        {
            "busy": {},
            "new": {"lastActivity": None, "createdDateTime": ago(5)},
            "archived": {"lastActivity": day(200), "isArchived": True},
            "staff": {"lastActivity": day(200)},
        },
    ),
    (
        "teams-few-active", "teams", "team", TEAM,
        {"few": {"activeUsers": 3}},
        {"most": {"activeUsers": 10}, "not-said": {"activeUsers": None}, "small": {"activeUsers": 1}},
    ),
    (
        "channels-owners-left", "teams", "team", TEAM,
        {
            "blocked": {"channels": in_channel(("bob@x.com", "owner"), ("ann@x.com", "member"))},
            "gone": {"channels": in_channel(("left@x.com", "owner"))},
        },
        {
            "one-left": {"channels": in_channel(("bob@x.com", "owner"), ("ann@x.com", "owner"))},
            "partner": {"channels": in_channel(("pat@partner.com", "owner"))},
            "unknown": {"channels": in_channel(("pat@supplier.com", "owner"))},
            "not-all-read": {"channels": in_channel(("bob@x.com", "owner"), membersRead=False)},
            "no-owner": {"channels": in_channel(("ann@x.com", "member"))},
        },
    ),
    (
        "channel-people-left", "teams", "team", TEAM,
        {
            "blocked": {"channels": in_channel(("bob@x.com", "member"))},
            "gone": {"channels": in_channel(("left@x.com", "member"))},
        },
        {
            "here": {"channels": in_channel(("ann@x.com", "member"))},
            "partner": {"channels": in_channel(("pat@partner.com", "member"))},
        },
    ),
]  # fmt: skip


@pytest.fixture
def client(month):  # noqa: F811
    """The client of ``month`` with the groups behind the teams above, and nothing else of its own shared."""
    sizes = {"few": 20, "most": 20, "not-said": 20, "small": 4}
    guests = {"quiet": 2, "silent": 1, "busy": 1, "new": 1, "archived": 1}
    names = {*sizes, *guests, "staff"}
    month.put(
        "now", "groups", "group",
        lambda _: [
            filled(GROUP, n, {"memberCount": sizes.get(n, 5), "guestCount": guests.get(n, 0)}) for n in names
        ],
    )  # fmt: skip
    month.put("now", "shared_files", "shared_item", lambda _: [])
    month.put("now", "site_access", "site", lambda _: [filled(ACCESS, "idle", {})])
    return month


@pytest.mark.parametrize(("key", "collector", "kind", "usual", "yes", "no"), FINDS, ids=[f[0] for f in FINDS])
def test_an_entry_finds_its_rows_and_only_those(client, key, collector, kind, usual, yes, no):
    client.put("now", collector, kind, lambda _: [filled(usual, n, more) for n, more in (yes | no).items()])
    rows = {r.casefold() for r in found(client, key)}
    assert len(rows) == len(yes) and all(any(n.casefold() in r for r in rows) for n in yes), rows
    client.put("now", collector, kind, lambda _: [filled(usual, n, more) for n, more in no.items()])
    if key != "teams-same-name":
        assert found(client, key) == set()


def test_the_only_owner_of_a_site_is_named(client):
    rows = {
        "alone": owned(person("ann"), person("bob")),
        "pair": owned(person("ann"), person("carol")),
        "hidden": owned(person("carol"), ownerCount=None),
        "blocked": owned(person("bob")),
    }
    client.put("now", "site_access", "site", lambda _: [filled(ACCESS, n, more) for n, more in rows.items()])
    assert found(client, "site-owners-only") == {"ann@x.com"}


def test_people_with_a_licence_and_no_onedrive_are_listed_too(client):
    client.put("now", "sharepoint_usage", "onedrive", lambda _: [filled(ONEDRIVE, "ann@x.com", {})])
    rows = _made(client, "onedrive-people").sections[0].rows
    none = {str(r[0]): str(r[1]) for r in rows if r[4] == "No" and r[5] == "Yes"}
    assert none == {"bob@x.com": "Blocked", "carol@x.com": "Can sign in"}
    client.put("now", "sharepoint_usage", "usage_status", lambda rows: [r | {"concealed": True} for r in rows])
    table = _made(client, "onedrive-people").sections[0]
    assert {row[4] for row in table.rows} == {"Not known"}


def test_a_leavers_onedrive_that_is_still_shared(client):
    people = ["ann@x.com", "bob@x.com", "left@x.com"]
    client.put("now", "sharepoint_usage", "onedrive", lambda _: [filled(ONEDRIVE, p, {}) for p in people])
    items = {"ann@x.com": OUTSIDE, "bob@x.com": OUTSIDE, "left@x.com": {}}
    client.put(
        "now", "shared_files", "shared_item",
        lambda _: [filled(shared(personal=True, owner="{}"), p, more) for p, more in items.items()],
    )  # fmt: skip
    assert found(client, "onedrive-leavers-shared") == {"bob@x.com"}


@pytest.mark.parametrize(
    ("settings", "finds", "rules"),
    [
        ({"sharingDomainRestrictionMode": "blockList", "sharingBlockedDomainList": ["Rival.com", "idle.com"]},
         {"rival.com"}, {"rival.com": "Blocked", "idle.com": "Blocked"}),
        ({"sharingDomainRestrictionMode": "allowList", "sharingAllowedDomainList": ["supplier.com"]},
         {"rival.com"}, {"rival.com": "Not on your allowed list", "supplier.com": "Allowed"}),
        ({"sharingDomainRestrictionMode": "none", "sharingBlockedDomainList": ["rival.com"]}, set(), {}),
    ],
)  # fmt: skip
def test_files_shared_with_a_domain_the_settings_rule_out(client, settings, finds, rules):
    client.put("now", "tenant_policies", "sharepoint_settings", lambda _: [{"_id": "settings", **settings}])
    who = ["sam@rival.com", "pat@supplier.com"]
    client.put(
        "now", "shared_files", "shared_item",
        lambda _: [filled(shared(), w, {**OUTSIDE, "externalPeople": [w]}) for w in who],
    )  # fmt: skip
    assert {row[0]: row[1] for row in _made(client, "sharing-domains").sections[0].rows} == rules
    assert found(client, "sharing-domains-broken") == finds


def test_people_and_their_teams(client):
    """Ann alone runs One and helps run Two. Bob, who owned Two and Three with her, is blocked. Carol is in none."""

    def owner(uid, enabled=True):
        return {"id": uid, "type": "user", "name": uid, "enabled": enabled}

    groups = {
        "One": {"memberIds": ["u1", "u3"], "owners": [owner("u1")], "enabledOwnerCount": 1},
        "Two": {"memberIds": ["u1", "u2"], "owners": [owner("u1"), owner("u2", False)], "enabledOwnerCount": 1},
        "Not a team": {"memberIds": ["u9"], "owners": [owner("u9")], "enabledOwnerCount": 1, "isTeam": False},
    }
    client.put("now", "groups", "group", lambda _: [filled(GROUP, n, more) for n, more in groups.items()])
    slept = {"signInActivityAvailable": True, "successfulSignInKnown": True, "lastSuccessfulSignInDateTime": ago(200)}
    client.put("now", "users", "user", lambda us: [u | slept if u["_id"] == "u3" else u for u in us])
    assert found(client, "team-owners-only") == {"ann@x.com"}
    assert found(client, "team-owners-most") == {"ann@x.com"}
    assert found(client, "staff-no-team") == {"carol@x.com"}
    assert len(found(client, "team-guests-quiet")) == 1
    groups["Two"]["examined"] = False  # Carol may be in it, so she isn't said to be in none
    client.put("now", "groups", "group", lambda _: [filled(GROUP, n, more) for n, more in groups.items()])
    assert "Not known" in {str(r[5]) for r in _made(client, "team-people").sections[0].rows}


def test_apps_with_a_different_version_in_some_teams(client):
    apps = {"One": [app("1.0"), app("2.0", "same")], "Two": [app("1.1"), app("2.0", "same")]}
    client.put("now", "teams", "team", lambda _: [filled(TEAM, n, {"apps": a}) for n, a in apps.items()])
    assert found(client, "team-apps-versions") == {"App a1"}


def test_people_with_more_than_one_number(client):
    held = {"001": number("u1"), "002": number("u1"), "003": number("u9"), "004": {}}
    client.put("now", "phone_numbers", "phone_number", lambda _: [filled(NUMBER, n, m) for n, m in held.items()])
    assert found(client, "phone-numbers-several") == {"ann@x.com"}
    place, people = _made(client, "phone-number-places").sections
    assert [str(c) for c in place.rows[0]] == ["United Kingdom", "Leeds", "4", "3", "1", "0"]
    assert "+441632960001" not in str(people.rows)


def test_space_to_free_says_when_the_recycle_bin_wasnt_told(client):
    rows = {"told": {"versions": GB, "recycleBin": GB}, "not-told": {"versions": GB, "recycleBin": None}}
    client.put("now", "sharepoint_storage", "site_storage", lambda _: [filled(STORED, n, m) for n, m in rows.items()])
    freed = {str(r[0]): str(r[1]) for r in _made(client, "site-space").sections[0].rows}
    assert freed == {"told": "2.0 GB", "not-told": "Not known"}


def _made(at, key):
    return data_reports.build(at.db, at.tenant, key, datetime.now(UTC), opens=data_reports.everything)


@pytest.mark.parametrize("key", SOURCES)
def test_what_was_never_read_is_not_taken_for_none(month, key):  # noqa: F811
    """With one of its data sources never read, a table says so, or an entry that looks at it can't say "none"."""
    source = registry.SOURCES[key]
    for collector in source.collectors:
        month.db.execute("SAVEPOINT before")
        month.db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = ?", (month.tenant["id"], collector))
        report = _made(month, key)
        assert not report.failed, collector
        assert report.unavailable or REGISTRY[collector].title in report.gaps, collector
        month.db.execute("ROLLBACK TO before")
        month.db.execute("RELEASE before")


def test_names_of_people_ask_for_the_area_that_has_them():
    """Who is blocked, their department and their manager are in the people reports, so a table with them asks for
    that area as well as its own."""
    for key in SOURCES:
        source = registry.SOURCES[key]
        if {"users", "user_details"} & set(source.collectors):
            assert "reports.identity" in source.needs, key
        assert {"reports.files", "reports.tenant"} & set(source.needs), key


def test_every_entry_of_these_reports_has_a_table(month):  # noqa: F811
    for e in ENTRIES.values():
        if e.report in SOURCES:
            assert found(month, e.key) is not None


TESTED = {case[0] for case in FINDS} | {
    "site-owners-only", "onedrive-leavers-shared", "sharing-domains-broken", "team-owners-only",
    "team-owners-most", "staff-no-team", "team-guests-quiet", "team-apps-versions", "phone-numbers-several",
}  # fmt: skip
