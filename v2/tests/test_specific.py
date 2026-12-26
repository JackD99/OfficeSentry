"""The report library (reports/specific, web/specific.py): every entry holds up against the data, says what its report
says, opens for exactly the people its report opens for, and keeps the marks on it."""

from __future__ import annotations

import csv
import io
import json
import re
import time
from datetime import UTC, datetime

import pytest

from officesentry import client_portal, delivery, permissions, roles, store
from officesentry.reports import data_reports, kept_rows, precomputed, registry, views
from officesentry.reports.data_reports import Section
from officesentry.reports.specific import CATEGORIES, ENTRIES, JOBS, TOPICS, Category, counts, entry, find
from officesentry.reports.specific.judge import judge, table_of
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
        recorded=True, kept=False,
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


def test_an_entry_has_the_rows_its_report_shows_with_the_same_filters(db, seeded):
    report, today = _built(db, seeded[0]), datetime.now(UTC).date()
    some = 0
    for e in ENTRIES.values():
        found = judge(made := report(e.report), e)
        if found.problem:
            continue
        shown = views.apply(made, e.view)
        section = next(s for s in shown.sections if s.title == found.section.title)
        assert len(section.rows) == len(found.rows), e.key
        some += bool(found.rows)
        assert found.rows == views.rows_shown(found.section, e.table, e.view, today), e.key
    assert some > len(ENTRIES) / 3


def test_a_value_an_entry_filters_on_is_one_its_report_can_say():
    """A filter on a word the report never uses finds nothing, for ever, and looks like good news."""
    from pathlib import Path

    root = Path(data_reports.__file__).parent.parent
    code = "\n".join(p.read_text() for p in root.rglob("*.py") if "specific" not in p.parts)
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
    total = re.search(r"([\d,]+) detailed reports", client.get(f"/library?tenant={seeded[0]}").text)[1]
    assert int(total.replace(",", "")) == len(ENTRIES)


def test_every_job_is_a_short_list_of_reports_that_are_there(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    for job in JOBS:
        assert set(job.entries) <= ENTRIES.keys(), sorted(set(job.entries) - ENTRIES.keys())
        page = client.get(f"/library/for/{job.key}?tenant={seeded[0]}").text
        assert [k for k in re.findall(r"/library/([a-z0-9-]+)\"", page) if k in job.entries] == list(job.entries)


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
        assert (count.n, count.problem) == (len(found.rows), found.problem), key
    key = max(kept, key=lambda k: kept[k].n)
    rows = list(csv.reader(io.StringIO(client.get(f"/tenants/{seeded[0]}/library/{key}.csv").text.lstrip("\ufeff"))))
    assert len(rows) == kept[key].n + 1


@pytest.mark.parametrize(
    ("asked", "key"),
    [
        ("guests who never accepted", "guests-never-accepted"),
        ("leavers still paying for a licence", "leavers-licences"),
        ("who uses text messages for mfa", "methods-phone-only"),
        ("global admins", "admins-global"),
    ],
)
def test_a_question_finds_its_report_first(asked, key):
    hits = find.search(asked, list(ENTRIES.values()))
    assert (hits.exact or hits.near)[0][0].key == key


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

LISTS = ("/library", "/library?q=rows", "/library/test-place")


def _files(tenant_id, key):
    return [f"/tenants/{tenant_id}/library/{key}{ext}" for ext in ("", ".csv", ".xlsx", ".pdf")]


def test_an_entry_opens_for_whoever_opens_its_report_and_no_one_else(client, db, seeded):
    alpha, bravo = seeded
    role_user(db, "mail", ["reports.email", "export"], tenants=(alpha,))
    login(client, "mail")
    for e in list(ENTRIES.values())[::15]:
        assert [client.get(p).status_code for p in _files(alpha, e.key)] == [403] * 4, e.key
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
    for path in LISTS:
        assert client.get(path).status_code in (403, 404), path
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
        assert ("Rows marked" in client.get(f"/library?q=rows+marked&tenant={alpha}").text) == opens, name


def test_a_marked_report_is_only_on_screen_and_in_a_download(client, db, seeded, marked):
    """Not in an email, a table of every client's, the API, AI tools, a search for a name or anything stored."""
    alpha, bravo = seeded
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/library/test-marked-all").text
    assert SECRET in page and "</svg> Schedule" not in page and "Email this" not in page and "All clients" not in page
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


def test_a_source_with_no_marks_does_all_that_a_report_does(client, db, seeded, marked):
    make_user(db, "admin")
    login(client, "admin")
    for t in seeded:
        precomputed.refresh(db, store.get_tenant(db, t))
    page = client.get(f"/tenants/{seeded[0]}/library/test-open-deleted").text
    assert f"{SECRET} 0" in page and f"{SECRET} 1" not in page
    every = client.get("/across/library/test-open-all.csv").text
    assert every.count(SECRET) == 6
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
    top = client.get(f"/library?tenant={seeded[0]}").text
    pinned, recent = re.search(r"Pinned</h2>(.*?)Recent</h2>(.*?)</div></div>", top, re.S).groups()
    assert "Accounts blocked from signing in" in pinned and "never accepted" in recent
    client.post("/library/accounts-blocked/pin", data={"on": "0"})
    assert "Pinned</h2>" not in client.get("/library").text
