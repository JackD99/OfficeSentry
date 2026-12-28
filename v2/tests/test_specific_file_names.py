"""The library's reports that name files and who last changed them (reports/specific/file_names_tables.py), and what the
storage scan keeps for them (collectors/sharepoint_files.py): nothing until the client has been told, never more than
agreed, only as it is now, and only for staff."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import extra_data, extra_data_delete, report_access, retention, store
from officesentry.collectors.sharepoint_files import KINDS, TOTALS, FilesByName
from officesentry.file_kinds import ARCHIVE, DATABASE, LONG_PATH, PROGRAM
from officesentry.reports import data_reports, registry
from officesentry.reports.specific import ENTRIES, file_names_tables
from officesentry.reports.specific.files_tables import FILES, IDENTITY
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests import sharepoint_data as sd
from tests.test_answers_email_files import ago, month  # noqa: F401 (month is a fixture)
from tests.test_specific_files import found
from tests.test_specific_libraries import put_libraries
from tests.unanswered import collect

MB = 1024**2
STORAGE = "sharepoint_storage"
SOURCES = sorted(k for k, s in registry.SOURCES.items() if s.builder.__module__ == file_names_tables.__name__)
EVERY = (*KINDS.values(), *TOTALS.values())


# -- What the scan keeps ---------------------------------------------------------------------------


@pytest.fixture
def told(monkeypatch):
    """What the client has been told of: everything, until a test takes something away."""
    items = set(KINDS)
    monkeypatch.setattr(extra_data, "kept", lambda conn, tenant_id: frozenset(items))
    monkeypatch.setattr(extra_data, "why_not", lambda *_: None)
    return items


def scan(db, tenant_id, broken="") -> dict[str, list[dict]]:
    # The lookups of the collection just before would be used again, so nothing would be asked for.
    db.execute("UPDATE runs SET finished_at = '2026-01-01T00:00:00Z' WHERE collector = ?", (STORAGE,))
    collect(db, tenant_id, STORAGE, broken)
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    return {kind: snap.objects(STORAGE, kind) or [] for kind in (*EVERY, "library_tally")}


@pytest.fixture
def finance(monkeypatch):
    """The finance site, with files worth naming. The held copy of a password list isn't one of the site's own."""
    more = [
        sd._li(sd.DOCS + "/IT/Passwords.xlsx", total=MB, by="bob@x.com"),
        sd._li(sd.DOCS + "/IT/setup.exe", total=5 * MB, by="Bob@x.com"),
        sd._li(sd.DOCS + "/" + "d" * 400 + "/Note.txt", total=MB),
        sd._li(sd.DOCS + "/Old/ledger.accdb", total=MB) | {"lastModifiedBy": {}},
    ]
    held = [sd._li("/sites/finance/PreservationHoldLibrary/Passwords.xlsx", total=MB, by="carol@x.com")]
    kept = sd.LIST_ITEMS | {"lst-docs": sd.LIST_ITEMS["lst-docs"] + more, "lst-hold": held}
    monkeypatch.setattr(sd, "LIST_ITEMS", kept)


def test_what_is_kept_once_the_client_has_been_told(db, two_tenants, told, finance):
    kept = scan(db, two_tenants[0])
    (site,) = kept["site_editors"]
    assert [(who.lower(), n) for who, n, _ in site["editors"]] == [("ann@x.com", 3), ("bob@x.com", 3)]
    assert (site["unnamed"], site["others"]) == (1, 0)
    assert [(r["name"], r["why"], r["modifiedBy"]) for r in kept["named_file"]] == [
        ("Passwords.xlsx", "passwords", "bob@x.com")
    ]
    assert {r["name"]: r["why"] for r in kept["noted_file"]} == {
        "setup.exe": [PROGRAM], "Mail export.pst": [ARCHIVE], "ledger.accdb": [DATABASE], "Note.txt": [LONG_PATH],
    }  # fmt: skip
    assert [t["counts"] for t in kept["named_file_total"]] == [{"files": 1}]
    assert [t["counts"] for t in kept["noted_file_total"]] == [
        dict.fromkeys((ARCHIVE, PROGRAM, LONG_PATH, DATABASE), 1)
    ]


def test_nothing_is_kept_until_the_client_has_been_told(db, two_tenants, told, finance):
    told.clear()
    kept = scan(db, two_tenants[0])
    assert not any(kept[kind] for kind in EVERY)
    assert kept["library_tally"] and "asswords" not in str(kept)


@pytest.mark.parametrize("item", KINDS)
def test_each_is_kept_by_itself(db, two_tenants, told, finance, item):
    told.intersection_update({item})
    kept = scan(db, two_tenants[0])
    assert {kind for kind in EVERY if kept[kind]} == {KINDS[item], TOTALS.get(item, KINDS[item])}
    told.clear()  # nothing of it is left on the rows that are kept anyway
    assert scan(db, two_tenants[0])["library_tally"] == kept["library_tally"]


@pytest.mark.parametrize("broken", [r"/sites/[^/]+/drive\b(?!/)", r"/lists/[^/]+/items"])
def test_a_night_microsoft_doesnt_answer(db, two_tenants, told, finance, broken):
    """What was read last stays, but not once the client is no longer told of it."""

    def plain(kept: dict) -> dict:
        return {kind: sorted(rows, key=lambda r: r["_id"]) for kind, rows in kept.items()}

    before = scan(db, two_tenants[0])
    assert plain(scan(db, two_tenants[0], broken)) == plain(before)
    told.clear()
    after = scan(db, two_tenants[0], broken)
    assert not any(after[kind] for kind in EVERY)
    assert plain(after)["library_tally"] == plain(before)["library_tally"]
    told.update(KINDS)  # told again, but not read again yet: not known, rather than none
    assert not any(scan(db, two_tenants[0], broken)[kind] for kind in EVERY)


def test_the_tick_on_the_client_page_is_what_decides(db, two_tenants, finance):
    alpha, bravo = two_tenants

    def shown(tenant_id: int, key: str) -> str | list[int]:
        report = data_reports.build(db, store.get_tenant(db, tenant_id), key, opens=data_reports.everything)
        return report.unavailable or [len(s.rows) for s in report.sections]

    scan(db, alpha)
    assert {shown(alpha, key) for key in SOURCES} == {extra_data.OFF}
    db.execute("UPDATE runs SET started_at = '2026-01-01T00:00:00Z'")  # it began before anybody ticked
    extra_data.told(db, alpha, [i.key for i in extra_data.offered(db, alpha)], "priya")
    assert {shown(alpha, key) for key in SOURCES} == {extra_data.NEXT}
    assert all(scan(db, alpha)[kind] for kind in EVERY)
    assert shown(alpha, "library-secret-names") == [1, 1] and shown(alpha, "notable-files") == [3, 1]
    assert not any(scan(db, bravo)[kind] for kind in EVERY)  # the other client hasn't been told
    extra_data.stop(db, alpha, "priya", delete=True)
    assert {shown(alpha, key) for key in SOURCES} == {extra_data.OFF}
    extra_data_delete.forget(db, alpha)
    left = {r["kind"] for r in db.execute("SELECT DISTINCT kind FROM objects")}
    assert "library_tally" in left and not left & set(EVERY)
    assert not any(scan(db, alpha)[kind] for kind in EVERY)


def test_what_is_to_be_deleted_isnt_carried_on(db, two_tenants, finance):
    """Told again before the delete has run, on a night Microsoft doesn't answer."""
    alpha = two_tenants[0]
    items = [i.key for i in extra_data.offered(db, alpha)]
    extra_data.told(db, alpha, items, "priya")
    assert all(scan(db, alpha)[kind] for kind in EVERY)
    extra_data.stop(db, alpha, "priya", delete=True)
    extra_data.told(db, alpha, items, "priya")
    first, again = "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"
    db.execute("UPDATE runs SET started_at = ?", (first,))
    db.execute("UPDATE extra_data_told SET told_at = ?", (first,))
    db.execute("UPDATE extra_data_told SET stopped_at = ?, forget_at = ? WHERE stopped_at IS NOT NULL", (again, again))
    db.execute("UPDATE extra_data_told SET told_at = ? WHERE stopped_at IS NULL", (again,))
    kept = scan(db, alpha, r"/lists/[^/]+/items")
    assert kept["library_tally"] and not any(kept[kind] for kind in EVERY)
    assert all(scan(db, alpha)[kind] for kind in EVERY)


def _files(names, **more) -> list[dict]:
    row = {"library": "Docs", "webUrl": None, "total": MB, "lastModified": ago(5), "modifiedBy": "ann@x.com"} | more
    return [row | {"name": n, "path": n} for n in names]


def _fed(files: dict[str, list[dict]]) -> dict[str, list[dict]]:
    lists = FilesByName(lambda _: True)
    for site, rows in files.items():
        where = {"site": site, "siteUrl": f"https://x/{site}"}
        lists.begin(where)
        for row in rows:
            lists.add(where | row, row["path"])
    return {kind: [r for _, r in rows] for kind, rows in lists.rows().items()}


def test_no_list_is_longer_than_agreed():
    secrets = {f"s{s:02}": _files([f"passwords {n}.txt" for n in range(12)]) for s in range(12)}
    named = [r["site"] for r in _fed(secrets)["named_file"]]
    assert len(named) == 100 and max(map(named.count, named)) == 10
    kinds = [f"{n}.{ending}" for ending in ("exe", "ps1", "pst", "bak", "qbw") for n in range(70)]
    paths = ["x" * 401 + f"{n}.txt" for n in range(120)]
    noted = _fed({"a": _files([*kinds, *paths])})["noted_file"]
    each = [why for r in noted for why in r["why"]]
    assert {why: each.count(why) for why in each} == {PROGRAM: 100, ARCHIVE: 100, DATABASE: 70, LONG_PATH: 100}
    people = [f for n in range(130) for f in _files(["a.txt"] * (130 - n), modifiedBy=f"p{n:03}@x.com")]
    (site,) = _fed({"a": people})["site_editors"]
    assert len(site["editors"]) == 100 and site["editors"][0][:2] == ["p000@x.com", 130]
    assert site["others"] == sum(range(1, 31))


def test_the_largest_and_the_latest_are_the_ones_kept():
    programs = [f | {"total": n} for n, f in enumerate(_files([f"{n}.exe" for n in range(130)]))]
    assert min(r["total"] for r in _fed({"a": programs})["noted_file"]) == 30
    lists = [f | {"lastModified": ago(n)} for n, f in enumerate(_files([f"passwords {n}.txt" for n in range(12)]))]
    assert {r["name"] for r in _fed({"a": lists})["named_file"]} == {f"passwords {n}.txt" for n in range(10)}


def test_they_are_only_as_they_are_now_and_only_in_these_reports():
    assert set(EVERY) <= retention.LATEST_ONLY
    assert set(EVERY) <= report_access.ONLY_IN_REPORTS


# -- The reports -----------------------------------------------------------------------------------


@pytest.fixture
def at(month, monkeypatch):  # noqa: F811
    """Three sites, all read for these: Finance rests on Bob, who is blocked, and on Gone, whose account is deleted."""
    monkeypatch.setattr(extra_data, "why_not", lambda *_: None)
    month.read = {n: {} for n in ("Finance", "Sales", "Mostly", "Empty")}
    put_libraries(month, month.read)
    editors = {
        "Finance": [["bob@x.com", 6, ago(400)], ["gone@x.com", 1, ago(90)], ["ann@x.com", 3, ago(1)]],
        "Sales": [["ann@x.com", 9, ago(1)], ["partner@other.com", 1, ago(1)]],
        "Mostly": [["ann@x.com", 6, ago(1)], ["bob@x.com", 4, ago(400)]],
        "Empty": [],
    }
    rows = [_site(n) | {"_id": n, "editors": e, "others": 0, "unnamed": 0} for n, e in editors.items()]
    month.put("now", STORAGE, "site_editors", lambda _: rows)
    month.editors = rows
    set_totals(month)
    return month


def set_totals(at, **finance) -> None:
    """How many files there are on each site: ``finance`` for that one, by kind of row, and none on the others."""
    for kind in TOTALS.values():
        rows = [_site(n) | {"_id": n, "counts": finance.get(kind, {}) if n == "Finance" else {}} for n in at.read]
        at.put("now", STORAGE, kind, lambda _, rows=rows: rows)


def _site(name: str) -> dict:
    return {"site": name, "siteUrl": f"https://x.sharepoint.com/sites/{name}"}


def made(at, key):
    return data_reports.build(at.db, at.tenant, key, datetime.now(UTC), opens=data_reports.everything)


def test_who_last_changed_the_files(at):
    each, sites = made(at, "site-last-changed").sections
    said = {(str(r[0]), r[1]): [str(c) for c in (r[2], *r[4:6])] for r in each.rows if str(r[0]) != "Mostly"}
    assert said == {
        ("Finance", "bob@x.com"): ["Blocked", "6", "60%"],
        ("Finance", "gone@x.com"): ["Deleted", "1", "10%"],
        ("Finance", "ann@x.com"): ["Can sign in", "3", "30%"],
        ("Sales", "ann@x.com"): ["Can sign in", "9", "90%"],
        ("Sales", "partner@other.com"): ["No account here", "1", "10%"],
    }
    assert {str(r[0]): [str(c) for c in r[1:]] for r in sites.rows}["Finance"] == ["10", "3", "7", "70%", ago(90)[:10]]
    assert found(at, "site-last-changed-left") == {"Finance"}


def test_a_site_past_a_hundred_people_isnt_said_to_have_no_leavers(at):
    at.editors[1] |= {"others": 40, "unnamed": 2}
    at.put("now", STORAGE, "site_editors", lambda _: at.editors)
    each, sites = made(at, "site-last-changed").sections
    assert {r[1]: r[4] for r in each.rows if str(r[0]) == "Sales"} == {
        "ann@x.com": 9, "partner@other.com": 1, "Everybody past the first 100": 40, "No name": 2,
    }  # fmt: skip
    assert next(r for r in sites.rows if str(r[0]) == "Sales")[1:5] == [52, "Over 100", "Not known", "Not known"]


def _stored(files: list[dict], site="Finance") -> list[dict]:
    return [f | _site(site) | {"_id": f"{site}{f['name']}"} for f in files]


def test_files_named_like_passwords_and_how_many_in_all(at):
    rows = _stored(_files(["Passwords.xlsx"], why="passwords") + _files(["Vault.kdbx"], why=".kdbx"))
    rows[1] |= {"modifiedBy": "gone@x.com", "path": "IT/Old/Vault.kdbx"}
    at.put("now", STORAGE, "named_file", lambda _: rows)
    set_totals(at, named_file_total={"files": 14})
    report = made(at, "library-secret-names")
    said = {str(r[0]): [str(c) for c in (r[1], r[3], r[6])] for r in report.sections[0].rows}
    assert said == {
        "Passwords.xlsx": ["Says “passwords”", "Docs", "Can sign in"],
        "Vault.kdbx": ["Ends in .kdbx", "Docs/IT/Old", "Deleted"],
    }
    assert any("14 files" in n and "lists 2" in n for n in report.notes)
    assert found(at, "library-secret-sites") == {"Finance"}
    assert [r[1:] for r in report.sections[1].rows] == [[14, 2]]


def test_programs_archives_databases_and_long_paths(at):
    whys = {"setup.exe": [PROGRAM], "old.pst": [ARCHIVE], "books.qbw": [DATABASE, LONG_PATH], "deep.txt": [LONG_PATH]}
    rows = [_files([n], why=why, pathLength=410)[0] for n, why in whys.items()]
    at.put("now", STORAGE, "noted_file", lambda _: _stored(rows))
    set_totals(at, noted_file_total={PROGRAM: 250, ARCHIVE: 1, LONG_PATH: 2})
    assert found(at, "notable-files") == {"setup.exe", "old.pst", "books.qbw"}
    assert found(at, "notable-files-programs") == {"setup.exe"}
    assert found(at, "notable-files-archives") == {"old.pst"}
    assert found(at, "notable-files-databases") == {"books.qbw"}
    assert found(at, "files-long-paths") == {"books.qbw", "deep.txt"}
    (cut,) = [n for n in made(at, "notable-files").notes if "in all" in n]
    assert "250 programs and scripts" in cut and "paths" not in cut and "archives" not in cut


@pytest.mark.parametrize("key", SOURCES)
def test_what_hasnt_been_read_isnt_none(at, key):
    entries = [e for e in ENTRIES.values() if e.report == key]
    put_libraries(at, at.read | {"New": {}})  # one site not read since the client was told
    assert all(not judge(made(at, key), e).known or judge(made(at, key), e).rows for e in entries)
    for kind in EVERY:
        at.put("now", STORAGE, kind, lambda _: [])
    assert "hasn't been read yet" in made(at, key).unavailable


@pytest.mark.parametrize("key", SOURCES)
def test_the_page_says_why_when_the_client_hasnt_been_told(at, monkeypatch, key):
    monkeypatch.setattr(extra_data, "why_not", lambda *_: "Off until you've told the client.")
    assert made(at, key).unavailable == "Off until you've told the client."


def test_they_are_for_staff_alone():
    assert len(SOURCES) == 3
    for key in SOURCES:
        s = registry.SOURCES[key]
        assert (s.staff_only, s.sent, s.across, s.dated, s.recorded, s.kept) == (True, False, False, False, True, False)
        assert {FILES, IDENTITY} <= set(s.needs)
    assert all(e.staff_only for e in ENTRIES.values() if e.report in SOURCES)


TESTED = {
    "site-last-changed-left", "library-secret-sites", "notable-files-programs", "notable-files-archives",
    "notable-files-databases", "files-long-paths",
}  # fmt: skip
