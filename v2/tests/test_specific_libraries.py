"""The library's entries about what's in the client's files and how libraries, teams, channels and phone numbers are
set up (reports/specific/libraries_tables.py and team_details_tables.py), and what the collectors keep for them. Each
entry finds what it should on made-up data, and what was collected before these details were asked for is "not known",
never "none"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import file_kinds, store
from officesentry.collectors.phone_numbers import phone_number
from officesentry.collectors.teams import activity_rows
from officesentry.reports import data_reports, registry
from officesentry.reports.specific import ENTRIES, libraries_tables, team_details_tables
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import teamsdata
from tests.phonedata import number
from tests.seed import seed_tenant
from tests.test_answers_email_files import ago, month  # noqa: F401 (month is a fixture)
from tests.test_specific_files import GB, NUMBER, ONEDRIVE, TEAM, channel, filled, found

MB = 1024**2
NOW = datetime.now(UTC)
MINE = sorted(
    k
    for k, s in registry.SOURCES.items()
    if s.builder.__module__ in (libraries_tables.__name__, team_details_tables.__name__)
)


def made(at, key):
    return data_reports.build(at.db, at.tenant, key, datetime.now(UTC), opens=data_reports.everything)


# -- Counting files --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "ending"),
    [
        ("Plan v2.docx", "docx"), ("OLD.XLS", "xls"), ("a.tar.gz", "gz"), ("README", ""), (".gitignore", ""),
        ("Notes 1. draft", ""), ("scan.001", ""), ("Smith v. Jones", ""), (None, ""), ("", ""),
    ],
)  # fmt: skip
def test_a_files_ending(name, ending):
    assert file_kinds.ending(name) == ending


def test_no_ending_is_in_two_kinds():
    endings = [e for held in file_kinds.KINDS.values() for e in held.split()]
    assert len(endings) == len(set(endings))


def test_a_tally_adds_up_and_keeps_the_endings_asked_for():
    tally = file_kinds.Tally(NOW)
    files = [(f"f.x{n}q", 1000 + n) for n in range(60)] + [("small.ps1", 1), ("none", 0), ("not-said.docx", None)]
    for name, size in files:
        tally.add(name, f"a/{name}", size or 0, ago(10), size is not None)
    data = tally.data()
    for part in (data["kinds"].values(), data["ages"], data["sizes"]):
        assert [sum(p[i] for p in part) for i in (0, 1)] == [len(files), sum(s or 0 for _, s in files)]
    assert data["kinds"]["ps1"] == [1, 1] and data["kinds"][file_kinds.OTHER][0] > 0
    assert len(data["kinds"]) <= file_kinds.KINDS_KEPT + 3
    assert data["sizes"][0] == [1, 0] and data["sizes"][-1] == [1, 0]  # one empty, one Microsoft didn't say


@pytest.mark.parametrize(
    ("days", "band"), [(10, 0), (400, 1), (1200, 2), (2000, 3), (3000, 4), (None, 5)], ids=lambda v: str(v)
)
def test_the_band_a_file_is_in_by_age(days, band):
    tally = file_kinds.Tally(NOW)
    tally.add("a.txt", "a.txt", 5, ago(days) if days else None, True)
    assert [n for n, _ in tally.data()["ages"]].index(1) == band


def test_long_paths_are_counted_from_the_sites_address():
    tally = file_kinds.Tally(NOW)
    for length in (349, 350, 400, 401):
        tally.add("a.txt", "/" + "x" * length, 1, ago(1), True)
    assert tally.data()["longPaths"] == [1, 2]


def test_the_scan_counts_each_library(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    libraries = {x["_id"]: x for x in snap.objects("sharepoint_storage", "library_storage") if not x["personal"]}
    tallies = {x["_id"]: x for x in snap.objects("sharepoint_storage", "library_tally")}
    assert tallies.keys() == libraries.keys()  # no OneDrive: only nearly full ones are read, so a total would mislead
    for key, t in tallies.items():
        for part in (t["kinds"].values(), t["ages"], t["sizes"]):
            assert [sum(p[i] for p in part) for i in (0, 1)] == [libraries[key]["files"], libraries[key]["total"]]
    docs = next(t for t in tallies.values() if t["library"] == "Documents")
    assert docs["kinds"] == {"pst": [1, 2 * GB], "xlsx": [1, 1 * GB], "zip": [1, 500 * MB]}
    assert docs["ages"][2] == [1, 500 * MB]
    assert "Plan" not in str(tallies)  # counts only, never a file's name


# -- What else the collectors keep -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("more", "has"),
    [
        ({"locationId": "4040949c-2424-469c-a9bc-563a5e5964f3"}, True),
        ({"civicAddressId": "822d4d26-2c43-460f-921c-179163b106f8"}, True),
        ({"locationId": "00000000-0000-0000-0000-000000000000"}, False),
        ({"locationId": None, "civicAddressId": ""}, False),
    ],
)
def test_whether_a_number_has_an_emergency_address(more, has):
    row = phone_number(number("n", "+441632960123", **more))
    assert row["emergencyAddress"] is has
    assert not any(v in str(row) for v in more.values() if v)  # not which address


def test_details_microsoft_leaves_out_of_a_number_arent_no():
    row = phone_number({"telephoneNumber": "+441632960123"})
    assert row["emergencyAddress"] is None and row["can"] is None


def test_a_channels_email_address_isnt_kept(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    first, second = teamsdata.CHANNELS["g1"]
    before = [{k: v for k, v in c.items() if k not in ("isArchived", "email")} for c in teamsdata.CHANNELS["g2"]]
    now = [first | {"email": "3fa8.x.com@emea.teams.ms"}, second | {"isArchived": True}]
    kept = teamsdata.CHANNELS | {"g1": now, "g2": before}
    monkeypatch.setattr(teamsdata, "CHANNELS", kept)
    seed_tenant(db, alpha)
    teams = TenantSnapshot(db, store.get_tenant(db, alpha)).objects("teams", "team")
    said = {c["name"]: (c["archived"], c["takesEmail"]) for t in teams for c in t["channels"] if t["_id"] == "g1"}
    assert said == {"General": (False, True), "Deals": (True, False)}
    others = {(c["archived"], c["takesEmail"]) for t in teams for c in t["channels"] if t["_id"] == "g2"}
    assert others == {(None, None)}  # Microsoft didn't say
    assert "emea.teams.ms" not in str(teams)


def test_what_the_activity_report_says_of_a_team():
    row = teamsdata._activity("g1", "Sales", None, 3)
    row["details"][0] |= {"guests": 2, "activeSharedChannels": 1, "activeExternalUsers": 4}
    (kept,) = activity_rows([row]).values()
    assert (kept["reportedGuests"], kept["activeSharedChannels"], kept["activeExternalUsers"]) == (2, 1, 4)


# -- The entries -----------------------------------------------------------------------------------


def tally(**more) -> dict:
    """One library of a site of its own: {} is its name."""
    return {
        "site": "{}", "siteUrl": "https://x.sharepoint.com/sites/{}", "library": "{}",
        "webUrl": "https://x.sharepoint.com/sites/{}/Docs", "preservationHold": False, "files": 10, "total": 10 * MB,
        "complete": True, "kinds": {"docx": [10, 10 * MB]}, "ages": [[10, 10 * MB], *[[0, 0]] * 5],
        "sizes": [[0, 0], [10, 10 * MB], *[[0, 0]] * 5], "longPaths": [0, 0],
    } | more  # fmt: skip


def kind(ending: str) -> dict:
    return {"kinds": {"docx": [9, 9 * MB], ending: [1, MB]}}


def aged(*sizes: int) -> dict:
    return {"ages": [[int(s > 0), s * MB] for s in sizes]}


KINDS = {
    "file-kinds-media": ["mp4", "mp3", "jpg"],
    "file-kinds-old-office": ["doc", "xls", "ppt"],
    "file-kinds-mail": ["pst", "ost"],
    "file-kinds-backups": ["bak", "vhdx"],
    "file-kinds-zip": ["zip", "rar"],
    "file-kinds-programs": ["exe", "ps1"],
    "file-kinds-databases": ["accdb", "qbw"],
    "file-kinds-drawings": ["dwg", "indd"],
}


def put_libraries(at, rows: dict[str, dict]) -> None:
    for name in ("library_tally", "library_storage"):
        at.put("now", "sharepoint_storage", name, lambda _: [filled(tally(), n, more) for n, more in rows.items()])


@pytest.mark.parametrize("key", KINDS)
def test_sites_with_a_kind_of_file(month, key):  # noqa: F811
    others = {e: kind(e) for held in KINDS.values() for e in held if held is not KINDS[key]}
    put_libraries(month, {"plain": {}, **others, **{e: kind(e) for e in KINDS[key]}})
    assert found(month, key) == set(KINDS[key])
    put_libraries(month, {"plain": {}, **others})
    assert found(month, key) == set()


def test_a_site_counts_all_its_libraries_and_no_held_files(month):  # noqa: F811
    one = {"site": "Finance", "siteUrl": "https://x.sharepoint.com/sites/finance"}
    put_libraries(month, {"a": one | kind("mp4"), "b": one | kind("mp4"), "hold": one | {"preservationHold": True}})
    kinds, sites, endings = made(month, "file-kinds").sections
    assert [[str(c) for c in r] for r in kinds.rows] == [
        ["Documents", "18", "18.0 MB", "90%", "1", "Finance"], ["Video", "2", "2.0 MB", "10%", "1", "Finance"],
    ]  # fmt: skip
    assert [[str(c) for c in r[:3]] for r in sites.rows] == [["Finance", "Documents", "18"], ["Finance", "Video", "2"]]
    assert [[str(c) for c in r] for r in endings.rows][1] == [".mp4", "Video", "2", "2.0 MB", "2"]


def test_endings_nobody_knows(month):  # noqa: F811
    put_libraries(month, {"plain": kind("lockbit"), "none": kind(""), "rest": kind("other")})
    assert found(month, "file-endings-odd") == {".lockbit", "Other endings"}


def test_files_by_age_and_size_add_up(month):  # noqa: F811
    put_libraries(month, {"plain": {}, "old": aged(0, 0, 0, 0, 10, 0)})
    ages, sizes, _ = made(month, "file-ages").sections
    assert {str(r[0]): (r[1], str(r[3])) for r in ages.rows if r[1]} == {
        "Under 1 year": (10, "10.0 MB"), "Over 7 years": (1, "10.0 MB"),
    }  # fmt: skip
    assert "No date given" not in {str(r[0]) for r in ages.rows}
    assert {str(r[0]): r[1] for r in sizes.rows if r[1]} == {"Under 1 MB": 20}


LIBRARIES = [
    ("libraries-mostly-old", {"three": aged(4, 0, 6, 0, 0, 0), "seven": aged(1, 0, 0, 0, 9, 0)},
     {"half": aged(5, 0, 5, 0, 0, 0), "two": aged(0, 10, 0, 0, 0, 0), "undated": aged(0, 0, 0, 0, 0, 10)}),
    ("libraries-seven-years", {"seven": aged(9, 0, 0, 0, 1, 0)}, {"five": aged(0, 0, 0, 10, 0, 0)}),
    ("libraries-empty-files", {"empty": {"sizes": [[2, 0], [8, 10 * MB], *[[0, 0]] * 5]}},
     {"not-said": {"sizes": [[0, 0], [8, 10 * MB], *[[0, 0]] * 4, [2, 0]]}}),
    ("libraries-long-paths", {"long": {"longPaths": [3, 0]}}, {"near": {"longPaths": [0, 3]}}),
    ("libraries-nearly-long", {"near": {"longPaths": [0, 3]}}, {"long": {"longPaths": [3, 0]}}),
]  # fmt: skip


@pytest.mark.parametrize(("key", "yes", "no"), LIBRARIES, ids=[x[0] for x in LIBRARIES])
def test_libraries_by_what_is_in_them(month, key, yes, no):  # noqa: F811
    put_libraries(month, {"plain": {}, **yes, **no})
    assert found(month, key) == set(yes)


def test_a_library_that_isnt_counted_yet_isnt_said_to_have_none(month):  # noqa: F811
    put_libraries(month, {"plain": {}})
    month.put("now", "sharepoint_storage", "library_storage",
              lambda _: [filled(tally(), n, {}) for n in ("plain", "new")])  # fmt: skip
    assert not judge(made(month, "file-ages"), ENTRIES["libraries-long-paths"]).known
    month.put("now", "sharepoint_storage", "library_tally", lambda _: [])  # as it was before the update
    for key in ("file-kinds", "file-ages"):
        assert "haven't been counted" in made(month, key).unavailable
    month.put("now", "sharepoint_storage", "library_storage", lambda _: [])
    assert made(month, "file-kinds").unavailable is None


def library(title: str, **more) -> dict:
    url = f"https://x.sharepoint.com/sites/a/{title}"
    return {"title": title, "url": url, "versioning": True, "majorLimit": 500, "minorVersions": False} | more


def test_libraries_by_the_versions_they_keep(month):  # noqa: F811
    held = [
        library("usual"), library("off", versioning=False), library("few", majorLimit=99),
        library("many", majorLimit=50000), library("drafts", minorVersions=True), library("not-said", versioning=None),
        library("no-limit", majorLimit=0), library("SitePages", versioning=False),
    ]  # fmt: skip
    site = {"_id": "s", "name": "A", "url": "https://x.sharepoint.com/sites/a", "libraries": held}
    month.put("now", "site_permissions", "site", lambda _: [site])
    assert found(month, "library-versions-off") == {"off"}
    assert found(month, "library-versions-few") == {"few"}
    assert found(month, "library-versions-many") == {"many"}
    assert found(month, "library-versions-drafts") == {"drafts"}
    assert "SitePages" not in found(month, "library-versions")
    site["libraries"] = [library("usual"), library("not-said", versioning=None)]
    month.put("now", "site_permissions", "site", lambda _: [site])
    assert not judge(made(month, "library-versions"), ENTRIES["library-versions-off"]).known


SETTINGS = {
    "idleSessionSignOut": {"isEnabled": True, "warnAfterInSeconds": 2700, "signOutAfterInSeconds": 3600},
    "deletedUserPersonalSiteRetentionPeriodInDays": 90, "personalSiteDefaultStorageLimitInMB": 1048576,
    "isSyncButtonHiddenOnPersonalSite": True, "excludedFileExtensionsForSyncApp": ["pst", "*.iso"],
    "allowedDomainGuidsForSyncApp": [], "isMacSyncAppEnabled": False,
}  # fmt: skip


def test_settings_in_words(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "SHAREPOINT_SETTINGS", gd.SHAREPOINT_SETTINGS | SETTINGS)
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "file-settings", NOW, opens=data_reports.everything)
    now = {r[1]: r[2] for r in report.sections[0].rows}
    assert now["Signs people out when idle"] == "Yes, after 60 minutes"
    assert now["A deleted person's OneDrive is kept for"] == "90 days"
    assert now["Space for each person"] == "1.00 TB"
    assert now["The Sync button is shown in OneDrive"] == "No" and now["Macs can sync"] == "No"
    assert now["Kinds of file that aren't synced"] == ".pst, .iso"
    assert now["Domains whose computers can sync"] == 0
    assert now["People can create sites"] == "Not known"  # Microsoft didn't say


def test_settings_from_before_they_were_asked_for(month):  # noqa: F811
    old = {"_id": "sharepoint", "sharingCapability": "disabled", "siteCreationDefaultStorageLimitInMB": 1}
    month.put("now", "tenant_policies", "sharepoint_settings", lambda _: [old])
    assert "haven't been collected yet" in made(month, "file-settings").unavailable


def put_leavers(at, days, **ago_by) -> None:
    at.put("now", "tenant_policies", "sharepoint_settings",
           lambda _: [{"_id": "x", "deletedUserPersonalSiteRetentionPeriodInDays": days}])  # fmt: skip
    at.put("now", "deleted_items", "deleted_status", lambda _: [{"_id": "x", "users": True, "groups": True}])
    at.put("now", "deleted_items", "deleted_user", lambda _: [
        {"_id": n, "userPrincipalName": f"{'0a' * 16}{n}@x.com", "deletedDateTime": ago(d)} for n, d in ago_by.items()
    ])  # fmt: skip
    drives = ["soon@x.com", "later@x.com", "ann@x.com"]
    at.put("now", "sharepoint_usage", "onedrive", lambda _: [filled(ONEDRIVE, d, {}) for d in drives])


def test_when_each_leavers_onedrive_goes(month):  # noqa: F811
    """Ann's old account is deleted, but somebody has her address now. Nodrive never had a OneDrive."""
    put_leavers(month, 30, soon=25, later=2, ann=25, nodrive=25)
    rows = {str(r[0]): r for r in made(month, "onedrive-kept").sections[0].rows}
    assert rows.keys() == {"soon@x.com", "later@x.com"}
    assert str(rows["soon@x.com"][5]) == (NOW - timedelta(days=25) + timedelta(days=30)).date().isoformat()
    assert found(month, "onedrive-kept-week") == {"soon@x.com"}
    put_leavers(month, None, soon=25)
    assert not judge(made(month, "onedrive-kept"), ENTRIES["onedrive-kept-week"]).known
    month.put("now", "sharepoint_usage", "usage_status", lambda rows: [r | {"concealed": True} for r in rows])
    assert "hides people's names" in made(month, "onedrive-kept").unavailable


def channels(count: int, shared: int = 0) -> list[dict]:
    kinds = ["shared"] * shared + ["standard"] * (count - shared)
    return [channel(f"c{i}") | {"type": k} for i, k in enumerate(kinds)]


USED = {"activeChannels": 4, "activeSharedChannels": 1, "reportedGuests": 0, "activeExternalUsers": 0}
READ = {"settingsRead": True, "isArchived": False}
PLAIN = {
    "guestSettings": {"allowCreateUpdateChannels": False, "allowDeleteChannels": False},
    "memberSettings": {"allowDeleteChannels": False, "allowAddRemoveApps": False},
    "messagingSettings": {"allowUserDeleteMessages": False, "allowOwnerDeleteMessages": True},
}


def may(part: str, setting: str, value: bool = True) -> dict:
    return {part: PLAIN[part] | {setting: value}}


TEAMS = [
    ("teams-guests-active", {"guests": {"reportedGuests": 2}}, {"none": {}}),
    ("teams-companies-active", {"partner": {"activeExternalUsers": 1}}, {"none": {}}),
    ("teams-few-channels-used", {"few": {"activeChannels": 1}},
     {"half": {"activeChannels": 2}, "small": {"channels": channels(2), "activeChannels": 0}}),
    ("teams-shared-channels-idle", {"idle": {"channels": channels(4, 1), "activeSharedChannels": 0}},
     {"used": {"channels": channels(4, 1)}, "no-shared": {"activeSharedChannels": 0}}),
    ("teams-archived", {"away": {"isArchived": True}}, {"open": {}}),
    ("teams-guests-delete", {"yes": may("guestSettings", "allowDeleteChannels")}, {"no": {}}),
    ("teams-guests-add", {"yes": may("guestSettings", "allowCreateUpdateChannels")}, {"no": {}}),
    ("teams-members-apps", {"yes": may("memberSettings", "allowAddRemoveApps")}, {"no": {}}),
    ("teams-members-delete", {"yes": may("memberSettings", "allowDeleteChannels")}, {"no": {}}),
    ("teams-messages-delete", {"yes": may("messagingSettings", "allowUserDeleteMessages")}, {"no": {}}),
    ("teams-messages-owners", {"no": may("messagingSettings", "allowOwnerDeleteMessages", False)}, {"yes": {}}),
    ("channels-archived", {"away": {"channels": [channel("c") | {"archived": True}]}},
     {"open": {"channels": [channel("c") | {"archived": False}]}}),
    ("channels-email", {"mail": {"channels": [channel("c") | {"takesEmail": True}]}},
     {"none": {"channels": [channel("c") | {"takesEmail": False}]}}),
]  # fmt: skip


@pytest.mark.parametrize(("key", "yes", "no"), TEAMS, ids=[t[0] for t in TEAMS])
def test_teams_by_how_they_are_set_up_and_used(month, key, yes, no):  # noqa: F811
    usual = TEAM | {"channels": channels(4)} | USED | READ | PLAIN
    put = {n: more for n, more in (yes | no).items()}
    month.put("now", "teams", "team", lambda _: [filled(usual, n, more) for n, more in put.items()])
    assert found(month, key) == set(yes)


OLD = ["teams-guests-active", "teams-few-channels-used", "teams-shared-channels-idle", "channels-archived",
       "channels-email", "teams-messages-delete"]  # fmt: skip


@pytest.mark.parametrize("key", OLD)
def test_teams_collected_before_these_details_cant_say_none(month, key):  # noqa: F811
    old = TEAM | {"channels": channels(4, 1)}
    month.put("now", "teams", "team", lambda _: [filled(old, "old", {})])
    assert not judge(made(month, ENTRIES[key].report), ENTRIES[key]).known


SET_UP = {"emergencyAddress": True, "moving": None, "can": ["userAssignment"]}
NUMBERS = [
    ("phone-numbers-no-address", {"emergencyAddress": False}),
    ("phone-numbers-moving", {"moving": "firmOrderCommitmentAccepted"}),
    ("phone-numbers-for-menus", {"can": ["voiceApplicationAssignment", "userAssignment"]}),
]


@pytest.mark.parametrize(("key", "more"), NUMBERS, ids=[n[0] for n in NUMBERS])
def test_numbers_by_how_they_are_set_up(month, key, more):  # noqa: F811
    def put(rows):
        month.put("now", "phone_numbers", "phone_number", lambda _: [filled(NUMBER, n, m) for n, m in rows.items()])

    put({"001": SET_UP, "002": SET_UP | more, "003": SET_UP | {"moving": "completed"}})
    assert found(month, key) == {"+44 ••• 002"}
    put({"001": {}})
    assert not judge(made(month, "phone-number-details"), ENTRIES[key]).known


@pytest.mark.parametrize("key", MINE)
def test_what_was_never_read_is_not_taken_for_none(month, key):  # noqa: F811
    source = registry.SOURCES[key]
    month.db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = ?",
                     (month.tenant["id"], source.collectors[0]))  # fmt: skip
    report = made(month, key)
    assert not report.failed and report.unavailable


def test_every_entry_of_these_reports_has_a_table(month):  # noqa: F811
    put_libraries(month, {"plain": {}})
    month.put("now", "tenant_policies", "sharepoint_settings", lambda _: [{"_id": "x"} | SETTINGS])
    put_leavers(month, 30, soon=25)
    for e in ENTRIES.values():
        if e.report in MINE:
            assert found(month, e.key) is not None


TESTED = (
    {*KINDS, "file-endings-odd", "onedrive-kept-week"}
    | {x[0] for x in (*LIBRARIES, *TEAMS, *NUMBERS)}
    | {f"library-versions-{k}" for k in ("off", "few", "many", "drafts")}
    | {f"file-settings-{k}" for k in ("sites", "sync", "onedrive")}
)
