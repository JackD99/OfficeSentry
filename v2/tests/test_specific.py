"""The report library (reports/specific, web/specific.py): every entry holds up against the data, says what its report
says, opens for exactly the people its report opens for, and keeps the marks on it."""

from __future__ import annotations

import csv
import io
import json
import re
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest

from officesentry import client_portal, delivery, issued, permissions, report_access, roles, store
from officesentry.reports import data_reports, kept_rows, precomputed, registry, views
from officesentry.reports.data_reports import Section
from officesentry.reports.specific import CATEGORIES, ENTRIES, JOBS, RETIRED, TOPICS, Category, counts, entry, find
from officesentry.reports.specific.judge import Found, judge, table_of
from officesentry.reports.specific.said import flagged, said, urgent
from officesentry.web.reports import rows_page
from tests.conftest import login, make_user
from tests.seed import seed_tenant

SECRET = "Quillfeather"  # in every row of the marked source, and nowhere else


def _category():
    CATEGORIES.append(Category("test-place", "Test place", "For the tests.", "doc"))
    return CATEGORIES[-1]


def role_user(db, username, holds, tenants):
    """Somebody on the team with a role of just these."""
    role = roles.create(db, "admin", f"Role of {username}", "", "staff", "tenants", holds)
    user = make_user(db, username, "analyst", tenants=tenants)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role, user))


def _as(client, username):
    """Somebody else's browser."""
    other = client.application.test_client()
    login(other, username)
    return other


@pytest.fixture
def own_entries(monkeypatch):
    """The library's lists, put back as they were after a test that adds to them."""
    monkeypatch.setattr(entry, "TOPICS_MOST", 99)
    was = [(kept, dict(kept)) for kept in (ENTRIES, TOPICS, registry.SOURCES)]
    yield
    for kept, there in was:
        kept.clear()
        kept.update(there)
    CATEGORIES[:] = [c for c in CATEGORIES if c.key != "test-place"]


@pytest.fixture
def marked(own_entries):
    """A report about individual people, with every mark there is, and one with none from the same kind of source."""

    def rows(snap, now, report):
        table = Section("Everything one person did", ["Person", "What"])
        for n in range(3):
            table.add([f"{SECRET} {n}", "Opened a file" if n else "Deleted a file"])
        report.sections = [table]

    needs = ("reports.identity", "reports.calls")
    registry.source(
        "test-marked", "One person", "What they did.", ("users",), needs=needs, staff_only=True, across=False,
        dated=False, recorded=True, kept=False,
    )(rows)  # fmt: skip
    registry.source("test-open", "Joined rows", "From two places.", ("users",), needs=("reports.identity",))(rows)
    place = _category()
    topic = place.topic("test-one", "One")
    for key in ("marked", "open"):
        family = topic.family(f"Rows {key}", "All of them.", f"test-{key}", "everything-one-person-did")
        family.add(f"test-{key}-all", "All", f"Rows {key}, all", "All of them.")
        family.add(f"test-{key}-deleted", "Deleted", f"Rows {key}, deleted", "Some.", only={"what": "Deleted a file"})


@pytest.fixture
def seeded(db, two_tenants):
    for t in two_tenants:
        seed_tenant(db, t)
    return two_tenants


def _here(db, tenant_id):
    """The entries this client can have: Azure's aren't there for one without it."""
    tenant = store.get_tenant(db, tenant_id)
    gone = data_reports.hidden(db, tenant)
    gone |= {k for k, made in registry.SOURCES.items() if made.shown and not made.shown(db, tenant)}
    return [e for e in ENTRIES.values() if e.report not in gone]


def _built(db, tenant_id):
    tenant, now, made = store.get_tenant(db, tenant_id), datetime.now(UTC), {}

    def report(key):
        if key not in made:
            made[key] = data_reports.build(db, tenant, key, now, opens=data_reports.everything)
        return made[key]

    return report


# -- What's written ------------------------------------------------------------------------------


def test_every_entry_asks_a_report_that_is_there_for_something_no_other_entry_asks():
    asked: dict = {}
    for e in ENTRIES.values():
        assert e.report in registry.REPORTS or registry.source_of(e.report), e.key
        same = (
            e.report,
            e.table,
            tuple(sorted(p for p in e.view.params() if p[0] not in ("sort", "show", "hide", "count"))),
        )
        assert same not in asked, f"{e.key} and {asked[same]} list the same rows"
        asked[same] = e.key
    titles = [e.title.casefold() for e in ENTRIES.values()]
    assert len(titles) == len(set(titles)), sorted({t for t in titles if titles.count(t) > 1})


def test_every_table_and_column_an_entry_names_is_in_its_report(db, seeded):
    report, wrong = _built(db, seeded[0]), []
    for e in ENTRIES.values():
        made = report(e.report)
        if made.unavailable or (section := table_of(made, e.table)) is None:
            continue  # the coverage test below says which these may be
        there = {*views.column_slugs(section), views.FLAG}
        view = e.view
        named = {c for _, c in (*view.reads, *view.shown, *view.hidden)} | {c for c, _ in view.sorts.values()}
        if gone := named - there:
            wrong.append((e.key, sorted(gone), sorted(there)))
    assert not wrong


def test_a_reports_answer_matches_its_rows_and_links_to_the_ones_to_deal_with_first(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    report, today = _built(db, seeded[0]), datetime.now(UTC).date()
    some = 0
    for e in ENTRIES.values():
        found = judge(report(e.report), e)
        words = said(e, found, None, today)
        assert bool(words.now) == bool(found.rows and not found.problem), e.key
        assert not words.before
        if not 0 < words.urgent < len(found.rows):
            continue
        some += 1
        url = f"/tenants/{seeded[0]}/library/{e.key}"
        assert flagged(e).replace("&", "&amp;") in client.get(url).text, e.key
        every, fewer = (len(client.get(f"{url}.csv{q}").text.splitlines()) for q in ("", f"?{flagged(e)}"))
        assert every - fewer == len(found.rows) - words.urgent, e.key
    assert some


def test_a_reports_answer_says_what_changed_only_when_both_days_are_known(db, seeded):
    entry, then = ENTRIES["accounts-blocked"], datetime.now(UTC).date()
    now, old = (_built(db, seeded[0])(entry.report) for _ in range(2))
    n = len(judge(now, entry).rows)
    assert n
    assert not said(entry, judge(now, entry), old, then).before  # the same as it was
    gone = table_of(old, entry.table)
    gone.rows = [r for i, r in enumerate(gone.rows) if i not in judge(old, entry).rows[:1]]
    gone.flags = gone.flags[: len(gone.rows)]
    before = said(entry, judge(now, entry), old, then).before
    assert before.startswith(f"Up from {n - 1}" if n > 1 else "There were none")
    old.notice = "Some accounts couldn't be read."
    assert not said(entry, judge(now, entry), old, then).before


def test_an_entry_has_the_rows_its_report_shows_with_the_same_filters(db, seeded):
    report, today = _built(db, seeded[0]), datetime.now(UTC).date()
    some = judged = 0
    for e in ENTRIES.values():
        found = judge(made := report(e.report), e)
        if found.problem:
            continue
        judged += 1
        shown = views.apply(made, e.view)
        section = next(s for s in shown.sections if s.title == found.section.title)
        assert len(section.rows) == len(found.rows), e.key
        some += bool(found.rows)
        assert found.rows == views.rows_shown(found.section, e.table, e.view, today), e.key
    assert some > judged / 3


def test_a_value_an_entry_filters_on_is_one_its_report_can_say():
    """A filter on a word the report never uses finds nothing, for ever, and looks like good news."""
    from pathlib import Path

    root = Path(data_reports.__file__).parent.parent
    # Its own entries don't count, but the builders of its sources do: they're in files called ..._tables.py.
    said = [p for p in root.rglob("*.py") if "specific" not in p.parts or p.stem.endswith("_tables")]
    code = "\n".join(p.read_text(encoding="utf-8") for p in said)
    unsaid = [
        (e.key, value)
        for e in ENTRIES.values()
        for kept in (e.view.filters, e.view.excluded)
        for (_, column), values in kept.items()
        for value in values
        if value and column != views.FLAG and value not in code
    ]
    assert not unsaid


def test_an_entry_listed_in_two_places_is_one_report(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    both = [e for e in ENTRIES.values() if e.also]
    assert both
    e = ENTRIES["leavers-licences"]
    page = f"/tenants/{seeded[0]}/library/{e.key}"
    for topic in e.topics:
        shown = client.get(f"/library/{topic.category.key}?tenant={seeded[0]}")
        assert page in shown.text and f'id="{topic.key}"' in shown.text, topic.key
    total = re.search(r"([\d,]+) detailed ones", client.get(f"/reports?tenant={seeded[0]}").text)[1]
    assert int(total.replace(",", "")) == len(_here(db, seeded[0]))


def test_what_another_topic_keeps_is_gathered_under_its_full_name(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    e = ENTRIES["leavers-licences"]
    topic = next(t for t in e.topics if t is not e.topic)
    page = client.get(f"/library/{topic.category.key}?tenant={seeded[0]}").text
    section = page[page.index(f'id="{topic.key}"') :].partition("</section>")[0]
    assert e.title in section.partition('class="lib-also"')[2]


def test_a_table_split_several_ways_is_counted_by_the_split_it_shows(db, seeded):
    section = Section("People", ["Group by", "Name", "People"], filter_columns=("Group by",))
    for by, name, n in (("Department", "Sales", 3), ("Department", "HR", 0), ("Office", "Leeds", 3)):
        section.add([by, name, n])
    family = SimpleNamespace(report="x")
    every = entry.Entry("a", "All", "By department", "", "people", "f=people%2Fgroup-by%3ADepartment", family)
    some = entry.Entry(
        "b", "Some", "Busy", "", "people", "f=people%2Fgroup-by%3ADepartment&min=people%2Fpeople%3A1", family
    )
    assert said(every, Found(section, [0, 1]), None, date(2026, 1, 1)).now == "2 in all"
    assert said(some, Found(section, [0]), None, date(2026, 1, 1)).now == "1 out of 2"


def test_every_job_is_a_short_list_of_reports_that_are_there(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    here = {e.key for e in _here(db, seeded[0])}
    for job in JOBS:
        assert set(job.entries) <= ENTRIES.keys(), sorted(set(job.entries) - ENTRIES.keys())
        page = client.get(f"/library/for/{job.key}?tenant={seeded[0]}", follow_redirects=True).text
        assert [k for k in re.findall(r"/library/([a-z0-9-]+)\"", page) if k in job.entries] == [
            k for k in job.entries if k in here
        ]


def test_what_an_entry_cannot_be_is_refused_as_it_is_written(own_entries):
    place = _category()
    family = place.topic("test-one", "One").family("Accounts", "All of them.", "all-users", "every-account")
    for wrong in (
        {"key": "accounts"},  # another entry's
        {"key": "Not A Key"},
        {"label": "A label nobody would read on a button"},
        {"title": "x" * 81},
        {"age": {"created": "someday"}},
        {"needs": ("reports.everything",)},
        {"also": ("nowhere",)},
    ):
        given = {"key": "test-one", "label": "One", "title": "One", "about": "One."} | wrong
        with pytest.raises(ValueError):
            family.add(given.pop("key"), given.pop("label"), given.pop("title"), given.pop("about"), **given)
    assert "test-one" not in ENTRIES
    with pytest.raises(ValueError):
        registry.source("mfa", "Taken", "", (), needs=("reports.identity",))(lambda *_: None)
    with pytest.raises(ValueError):
        registry.source("test-no-needs", "Nobody asked", "", (), needs=())


@pytest.mark.parametrize(
    "empty",
    [
        "Not checked: Users has never been collected.",
        "Alerts couldn't be read; see the Security alerts collection's log.",
        "Alerts will show once the client approves the new permission.",
        "Microsoft Defender has no incidents to give for this tenant.",
        "Microsoft doesn't let Office Sentry read this here, though it could read the rest.",
        "No named locations: they're part of Conditional Access, which needs Entra ID P1.",
        "No members were read.",
        "Safe Links policies need Defender for Office 365.",
        "Links are only checked with Defender for Office 365, which this client doesn't have.",
    ],
)
def test_an_empty_table_nobody_could_fill_is_never_none_found(db, seeded, empty):
    entry = ENTRIES["accounts"]
    report = _built(db, seeded[0])(entry.report)
    section = table_of(report, entry.table)
    section.rows, section.flags = [], []
    section.empty = empty
    found = judge(report, entry)
    assert (found.known, found.problem) == (False, empty)
    section.empty = "No change in the window needs a second look."
    assert judge(report, entry).known


# -- Counts and search ---------------------------------------------------------------------------


def test_the_number_in_a_list_is_the_number_on_its_page(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    tenant = store.get_tenant(db, seeded[0])
    precomputed.refresh(db, tenant)
    kept = counts.for_client(db, tenant, {e.report for e in ENTRIES.values()}, data_reports.everything)
    report = _built(db, seeded[0])
    assert kept.keys() == {e.key for e in ENTRIES.values() if kept_rows.keeps(e.report)}
    for key, count in kept.items():
        found = judge(report(ENTRIES[key].report), ENTRIES[key])
        assert (count.n, count.urgent, count.problem) == (len(found.rows), urgent(found), found.problem), key
    key = max(kept, key=lambda k: kept[k].n)
    rows = list(csv.reader(io.StringIO(client.get(f"/tenants/{seeded[0]}/library/{key}.csv").text.lstrip("\ufeff"))))
    assert sum(len(r) > 1 for r in rows) == kept[key].n + 1  # a line above the headings is what wasn't read


@pytest.mark.parametrize(
    ("asked", "key"),
    [
        ("guests who never accepted", "guests-never-accepted"),
        ("leavers still paying for a licence", "leavers-licences"),
        ("who uses text messages for mfa", "methods-phone-only"),
        ("global admins", "admins-global"),
        ("who hasn't set up MFA", "mfa-none"),
        ("emails being forwarded outside the company", "forwarding-outside"),  # another ending of the word
        ("app secrets about to expire", "secrets-30"),  # said in several words
        ("dynamic groups", "groups-dynamic"),
        ("computers still on windows 10", "windows-10"),
        ("quarintine", "quarantine-waiting"),  # misspelt
        ("unencrypted laptops", "encryption-off"),
        ("files shared with external users", "shared-outside"),
        ("who isn't using copilot", "copilot-unused"),
        ("what does each department cost", "cost-by-department"),
        ("when is the next renewal", "renewals"),
        ("who gave admin rights", "changes-roles-given"),
        ("large zip files", "files-largest"),  # the name of one that was folded into it
    ],
)
def test_a_question_finds_its_report_first(asked, key):
    hits = find.search(asked, list(ENTRIES.values()))
    assert (hits.exact or hits.near)[0][0].key == key


@pytest.mark.parametrize(
    ("asked", "sent"), [("mfa", "mfa"), ("shared mailbox", "shared-mailboxes"), ("secure score", "secure-score")]
)
def test_a_search_names_the_report_to_send_a_client_first(client, db, seeded, asked, sent):
    make_user(db, "admin")
    make_user(db, "limited", "analyst", tenants=[seeded[0]])
    login(client, "admin")
    path = f"/tenants/{seeded[0]}/data/{sent}"
    page = client.get(f"/reports?q={asked}&tenant={seeded[0]}").text
    assert page.index('id="found-reports"') < page.index(f'href="{path}"') < page.index("In more detail")
    assert f'href="/across/{sent}"' in client.get(f"/reports?q={asked}&tenant=").text
    assert 'id="found-reports"' not in client.get(f"/reports?q=zzqqxx&tenant={seeded[0]}").text
    role_user(db, "narrow", {"reports.calls"}, [seeded[0]])  # opens none of them
    assert f'href="{path}"' not in _as(client, "narrow").get(f"/reports?q={asked}").text


def test_a_library_of_thousands_answers_quickly(own_entries):
    place = _category()
    for t in range(10):
        topic = place.topic(f"test-{t}", f"Topic {t}")
        for f in range(20):
            family = topic.family(f"Rows {t} {f}", "All of them.", "all-users", "every-account")
            for n in range(10):
                family.add(f"test-{t}-{f}-{n}", f"Kind {n}", f"Accounts of kind {t} {f} {n}", "Some of them.", top=10)
    assert len(ENTRIES) > 2000
    entries = list(ENTRIES.values())
    find.search("guest", entries)  # reads the words once
    began = time.perf_counter()
    assert find.search("which guests never accepted their invitation", entries).exact
    assert time.perf_counter() - began < 0.5


# -- Who opens what ------------------------------------------------------------------------------


def _files(tenant_id, key):
    return [f"/tenants/{tenant_id}/library/{key}{ext}" for ext in ("", ".csv", ".xlsx", ".pdf")]


def test_an_entry_opens_for_whoever_opens_its_report_and_no_one_else(client, db, seeded):
    alpha, bravo = seeded
    role_user(db, "mail", ["reports.email", "export"], tenants=(alpha,))
    login(client, "mail")
    holds = {"reports.email", "export"}
    for e in _here(db, alpha)[::15]:
        opens = {*report_access.report_capabilities(e.report), *e.needs} <= holds
        assert [client.get(p).status_code for p in _files(alpha, e.key)] == [200 if opens else 403] * 4, e.key
    make_user(db, "all")
    client = _as(client, "all")
    assert client.get(f"/tenants/{alpha}/library/accounts").status_code == 200


def test_no_client_login_opens_the_library(client, db, seeded, marked):
    """Whatever its role holds and its portal shows."""
    held = [c.key for c in permissions.CAPABILITIES if c.client_ok]
    role = roles.create(db, "admin", "Everything a client can", "", "client", "tenants", held)
    make_user(db, "theirs", "client", tenants=(seeded[0],))
    db.execute("UPDATE users SET role_id = ? WHERE username = 'theirs'", (role,))
    client_portal.save(db, client_portal.EVERYTHING, "admin")
    login(client, "theirs")
    for key in ENTRIES:
        for path in (*_files(seeded[0], key), f"/across/library/{key}", f"/across/library/{key}.csv"):
            resp = client.get(path)
            assert resp.status_code in (403, 404) and SECRET not in resp.text, path
            if key not in ("accounts",) and not key.startswith("test-"):
                break  # its page: the files have the same check, asked in full for the rest
    assert client.get("/library/test-place").status_code in (403, 404)
    for path in ("/reports", "/reports?q=rows+marked", "/reports?by=question", "/reports?show=clients"):
        page = client.get(path)  # theirs too, without a word of the detailed ones
        assert page.status_code == 200 and "/library" not in page.text and "etailed" not in page.text, path
    portal = client_portal.for_tenant(db, seeded[0])
    assert not any(portal.shows_report(k) for k in registry.SOURCES)


def test_a_source_needs_every_permission_it_names(client, db, seeded, marked):
    alpha, _ = seeded
    for name, holds, opens in (
        ("one", ["reports.identity", "export"], False),
        ("other", ["reports.calls", "export"], False),
        ("both", ["reports.identity", "reports.calls", "export"], True),
    ):
        role_user(db, name, holds, tenants=(alpha,))
        client = _as(client, name)
        said = client.get(f"/tenants/{alpha}/library/test-marked-all")
        assert (said.status_code == 200, SECRET in said.text) == (opens, opens), name
        assert client.get(f"/tenants/{alpha}/library/test-marked-all.csv").status_code == (200 if opens else 403)
        listed = client.get(f"/library/test-place?tenant={alpha}")
        assert ("Rows marked" in listed.text) == opens, name
        assert ("Rows marked" in client.get(f"/reports?q=rows+marked&tenant={alpha}").text) == opens, name


def test_a_marked_report_is_only_on_screen_and_in_a_download(client, db, seeded, marked):
    """Not in an email, a table of every client's, the API, AI tools, a search for a name or anything stored."""
    alpha, bravo = seeded
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/library/test-marked-all").text
    assert SECRET in page and "</svg> Schedule" not in page and "Email this" not in page
    assert "Compare all clients" not in page and "/across/library/test-marked-all" not in page
    assert SECRET in client.get(f"/tenants/{alpha}/library/test-marked-all.csv").text

    assert client.get(f"/tenants/{alpha}/email-this/test-marked").status_code == 404
    assert not delivery.can_schedule_view("test-marked")
    client.post(f"/tenants/{alpha}/library/test-marked-all/schedule")
    assert not db.execute("SELECT 1 FROM saved_views").fetchone()
    tenant = store.get_tenant(db, alpha)
    sent = data_reports.to_send(data_reports.build(db, tenant, "test-marked", opens=data_reports.emailed))
    assert not sent.sections

    one = client.get("/across/library/test-marked-all")
    assert one.status_code == 200 and SECRET not in one.text and "Which client?" in one.text
    assert client.get("/across/library/test-marked-all.csv").status_code == 404

    for path in (f"/tenants/{alpha}/data/test-marked", "/across/test-marked", f"/tenants/{alpha}/data/test-marked.csv"):
        assert client.get(path).status_code == 404, path
    assert "test-marked" not in json.dumps(client.get("/api/v1/openapi.json").get_json() or {})
    assert SECRET not in client.get(f"/search?q={SECRET}").text.replace(f'"{SECRET}"', "").split("<main")[-1].replace(
        SECRET, "", 3
    )

    precomputed.refresh(db, tenant)
    for table in ("kept_reports", "summary_cache"):
        column = "report" if table == "kept_reports" else "kind"
        assert not db.execute(f"SELECT 1 FROM {table} WHERE {column} LIKE '%test-marked%'").fetchone(), table


def test_opening_and_downloading_a_recorded_report_is_logged_before_it_is_shown(
    client, db, seeded, marked, monkeypatch
):
    make_user(db, "admin")
    login(client, "admin")
    page = f"/tenants/{seeded[0]}/library/test-marked-all"
    looked = f"?f=everything-one-person-did/person:{SECRET}+1"
    for path in (page, page, page + looked, page + ".csv", f"/tenants/{seeded[0]}/library/test-open-all"):
        assert client.get(path).status_code == 200
    said = [r["detail"] for r in db.execute("SELECT detail FROM audit_log WHERE action = 'library_opened' ORDER BY id")]
    assert len(said) == 3 and said[0] == "Opened Rows marked, all" and said[2] == "Downloaded Rows marked, all"
    assert f"{SECRET} 1" in said[1]

    def broken(*_, **__):
        raise OSError("disk full")

    monkeypatch.setattr("officesentry.web.specific.audit", broken)
    client.application.config["PROPAGATE_EXCEPTIONS"] = False
    resp = client.get(f"/tenants/{seeded[0]}/library/test-marked-deleted")
    assert resp.status_code == 500 and SECRET not in resp.text


@pytest.mark.parametrize("gone", ["sent", "across", "dated"])
def test_a_recorded_source_has_no_way_out_that_is_not_logged(own_entries, gone):
    marks = {"sent": False, "across": False, "dated": False} | {gone: True}
    with pytest.raises(ValueError, match="recorded"):
        registry.source("test-way-out", "One person", "", (), needs=("reports.identity",), recorded=True, **marks)


def test_rows_that_are_only_shown_as_they_are_now_ignore_an_earlier_day(client, db, seeded, own_entries):
    asked = []
    for key, dated in (("now", False), ("then", True)):

        def rows(snap, now, report, key=key):
            asked.append((key, now.date(), snap.as_of))
            report.sections = [Section("Rows", ["Person"])]

        registry.source(f"test-{key}", key, "", ("users",), needs=("reports.identity",), dated=dated)(rows)
        family = _category().topic(f"test-{key}", key).family("Rows", "All.", f"test-{key}", "rows")
        family.add(f"test-{key}-all", "All", f"Rows {key}", "All of them.")
    db.execute("UPDATE runs SET finished_at = '2025-01-01T00:00:00+00:00'")
    db.execute("UPDATE state_runs SET finished_at = '2025-01-01T00:00:00+00:00'")
    db.commit()
    make_user(db, "admin")
    login(client, "admin")
    today = datetime.now(UTC).date()
    for key, day in (("now", today), ("then", date(2025, 3, 1))):
        for path in (f"library/test-{key}-all", f"library/test-{key}-all.csv", f"email-this/test-{key}"):
            asked.clear()
            resp = client.get(f"/tenants/{seeded[0]}/{path}?on=2025-03-01")
            assert resp.status_code == 200, path
            assert {(k, d) for k, d, _ in asked} <= {(key, day)}, path
            assert ("1 March 2025" in resp.text) == (key == "then") or path.endswith(".csv"), path
        old = datetime(2025, 3, 1, tzinfo=UTC)
        asked.clear()
        data_reports.build(db, store.get_tenant(db, seeded[0]), f"test-{key}", as_of=old)
        assert [(k, d, bool(held)) for k, d, held in asked] == [(key, day, key == "then")]


def test_a_client_never_gets_a_file_with_the_librarys_own_rows(client, db, seeded, marked):
    held = [c.key for c in permissions.CAPABILITIES if c.client_ok]
    role = roles.create(db, "admin", "Everything a client can", "", "client", "tenants", held)
    make_user(db, "theirs", "client", tenants=(seeded[0],))
    db.execute("UPDATE users SET role_id = ? WHERE username = 'theirs'", (role,))
    client_portal.save(db, client_portal.EVERYTHING, "admin")
    login(client, "theirs")
    for kind, opens in (("data:mfa", 1), ("data:test-open", 0), ("view:test-open", 0), ("view:mfa+test-open", 0)):
        file = issued.IssuedFile(kind, "A file", "file.csv", "text/csv", b"rows")
        made = issued.archive(db, seeded[0], [file], period="2026-10", trigger="manual", user="x")
        db.commit()
        resp = client.get(f"/tenants/{seeded[0]}/report-history/{made[0]}")
        assert (resp.status_code == 200) == bool(opens), kind


def test_the_front_page_points_at_reports_with_the_most_to_deal_with(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/reports?tenant={seeded[0]}").text
    listed = re.search(r">Worth a look<(.*?)</div>", page, re.S)[1]
    keys = re.findall(r"/library/([\w-]+)\"", listed)
    kept = counts.for_client(
        db, store.get_tenant(db, seeded[0]), {e.report for e in ENTRIES.values()}, data_reports.everything
    )
    assert keys and all(2 * kept[k].urgent >= kept[k].n > 0 for k in keys)
    assert len({ENTRIES[k].category.key for k in keys}) == len(keys)


def test_the_library_remembers_whose_numbers_it_showed(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    chosen = f'<option value="{seeded[1]}" selected'
    assert chosen not in client.get("/reports").text
    client.get(f"/reports?tenant={seeded[1]}")
    assert chosen in client.get("/reports").text and chosen in client.get("/library/users").text
    client.get("/reports?tenant=")
    assert chosen not in client.get("/reports").text


def test_a_source_with_no_marks_does_all_that_a_report_does(client, db, seeded, marked):
    make_user(db, "admin")
    login(client, "admin")
    for t in seeded:
        precomputed.refresh(db, store.get_tenant(db, t))
    page = client.get(f"/tenants/{seeded[0]}/library/test-open-deleted").text
    assert f"{SECRET} 0" in page and f"{SECRET} 1" not in page
    every = client.get("/across/library/test-open-all.csv").text
    assert every.count(SECRET) == 6
    assert "6 at 2 clients." in client.get("/across/library/test-open-all").text
    resp = client.post(f"/tenants/{seeded[0]}/library/test-open-deleted/schedule")
    view = db.execute("SELECT * FROM saved_views").fetchone()
    assert resp.status_code == 302 and view["name"] == "Rows open, deleted" and view["report_key"] == "test-open"
    form = client.get(resp.location)
    assert form.status_code == 200 and "Rows open, deleted" in form.text
    sent = client.get(f"/tenants/{seeded[0]}/email-this/test-open?{view['query']}")
    assert sent.status_code == 200, sent.status_code
    chosen = delivery.ScheduledView("test-open", view["name"], view["query"], "xlsx")
    made = delivery.view_report(db, store.get_tenant(db, seeded[0]), chosen, datetime.now(UTC))
    assert [str(r[0]) for s in made.sections for r in s.rows] == [f"{SECRET} 0"]


def test_an_entry_can_need_more_than_its_report(client, db, seeded, own_entries):
    topic = _category().topic("test-one", "One")
    family = topic.family(
        "Held", "All of them.", "all-users", "every-account", needs=("reports.calls",), staff_only=True
    )
    e = family.add("test-held", "All", "Held back", "All of them.")
    assert e.staff_only and not e.sent
    role_user(db, "sees", ["reports.identity"], tenants=(seeded[0],))
    login(client, "sees")
    assert client.get(f"/tenants/{seeded[0]}/library/accounts").status_code == 200
    assert client.get(f"/tenants/{seeded[0]}/library/test-held").status_code == 403
    make_user(db, "admin")
    client = _as(client, "admin")
    page = client.get(f"/tenants/{seeded[0]}/library/test-held").text
    assert "Held back" in page and "</svg> Schedule" not in page and "Email this" not in page


# -- The person's own ----------------------------------------------------------------------------


def test_pins_and_what_was_opened_last_are_at_the_top(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    client.get(f"/tenants/{seeded[0]}/library/guests-never-accepted")
    client.post("/library/accounts-blocked/pin", data={"on": "1"})
    top = client.get(f"/reports?tenant={seeded[0]}").text
    pinned, recent = re.search(r">Your favourites<(.*?)</div>.*?>Recently viewed<(.*?)</div>", top, re.S).groups()
    assert "Accounts blocked from signing in" in pinned and "never accepted" in recent
    client.post("/library/accounts-blocked/pin", data={"on": "0"})
    assert "Your favourites" not in client.get("/reports").text


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_report_menu_opens_a_library_report_viewed_last(client, db, seeded, layout):
    make_user(db, "admin")
    db.execute("UPDATE users SET layout = ?", (layout,))
    login(client, "admin")
    path = f"/tenants/{seeded[0]}/library/guests-never-accepted"
    assert client.get(path).status_code == 200
    menu = client.get(f"/tenants/{seeded[0]}/data/guests").text
    assert f'href="{path}"' in menu and "/data/library:" not in menu
    assert ">Detailed</span>" in menu.partition(f'href="{path}"')[2].partition("</a>")[0]  # not one to send a client
    picked = re.search(r'<option value="(library:[^"]+)"', menu).group(1)  # the list a phone has instead
    assert client.get(f"/tenants/{seeded[0]}/data?key={picked}").headers["Location"] == path


# -- Reports folded into another ------------------------------------------------------------------


def test_a_report_folded_into_another_has_the_same_rows_there(db, seeded):
    report = _built(db, seeded[0])
    assert not RETIRED.keys() & ENTRIES.keys()
    for key, old in RETIRED.items():
        into = ENTRIES[old.into]
        base, whole = report(into.report), judge(report(into.report), into)
        view = views.View.parse(old.query)
        assert view.query() == old.query, key
        assert {v.partition("/")[0].partition(":")[0] for _, v in view.params()} == {into.table}, key
        found = judge(base, replace(into, query=old.query))
        assert set(found.rows) <= set(whole.rows), f"{key} had rows that {old.into} leaves out"


def _asked(path):
    return sorted(parse_qsl(urlsplit(path).query))


def test_an_old_address_opens_the_same_rows_for_whoever_opens_the_new_one(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    old = RETIRED["changes-names"]
    for start, end in (("/tenants/{}/library/", ""), ("/tenants/{}/library/", ".csv"), ("/across/library/", ".xlsx")):
        start = start.format(seeded[0])
        to = client.get(f"{start}changes-names{end}?on=2026-01-02").headers["Location"]
        assert urlsplit(to).path == f"{start}{old.into}{end}"
        assert _asked(to) == sorted([("on", "2026-01-02"), *parse_qsl(old.query)])
    assert client.get(f"/tenants/{seeded[0]}/library/changes-names", follow_redirects=True).status_code == 200
    role_user(db, "narrow", {"reports.calls", "clients.compare", "export"}, seeded)
    for path in (f"/tenants/{seeded[0]}/library/changes-names", "/across/library/changes-names"):
        assert _as(client, "narrow").get(path).status_code == 403
    make_user(db, "elsewhere", "analyst", tenants=[seeded[1]])
    there = _as(client, "elsewhere").get(f"/tenants/{seeded[0]}/library/changes-names")
    assert there.status_code == 404


def test_a_pin_and_a_recent_one_from_before_still_work(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    user = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    db.execute(
        "INSERT INTO report_favourites (user_id, report_key, created_at) VALUES (?, 'library:files-largest-zip', 'x')",
        (user,),
    )
    db.execute(
        "INSERT INTO recent_reports (user_id, report_key, tenant_id) VALUES (?, 'library:groups-m365', ?)",
        (user, seeded[0]),
    )
    db.commit()
    top = client.get(f"/reports?tenant={seeded[0]}").text
    pins, recent = re.search(r">Your favourites<(.*?)</div>.*?>Recently viewed<(.*?)</div>", top, re.S).groups()
    assert "Large ZIP files" in pins and "library/files-largest?has=" in pins
    assert "Microsoft 365 groups" in recent and "library/groups?" in recent
    assert "library/groups?" in client.get(f"/tenants/{seeded[0]}/data/guests").text  # the report menu's too
    assert ">Favourite" in re.sub(r"</svg>\s*", ">", client.get(f"/tenants/{seeded[0]}/library/files-largest").text)
    client.post("/library/files-largest/pin", data={"on": "0"})
    assert not db.execute("SELECT 1 FROM report_favourites").fetchone()


def test_a_schedule_of_a_folded_report_keeps_its_rows(client, db, seeded):
    """It was kept as the rows' own report and filters, so its link opens them, and a button from an old page does."""
    make_user(db, "admin")
    login(client, "admin")
    source = next(k for k, old in RETIRED.items() if ENTRIES[old.into].source)
    old = RETIRED[source]
    with client.application.test_request_context():
        assert rows_page(ENTRIES[old.into].report, seeded[0], old.query).endswith(f"/library/{source}")
    to = client.post(f"/tenants/{seeded[0]}/library/files-largest-zip/schedule").headers["Location"]
    assert "library/files-largest?" in to
