"""A client's Reports page: each report as a line with what it says (``reports/report_lines.py``,
``web/client_reports.py``)."""

import json
import re
from datetime import UTC, datetime
from html import unescape
from pathlib import Path

import pytest

from officesentry import client_portal, domain_lookups, store
from officesentry.report_access import report_capabilities
from officesentry.reports import answers, data_reports, precomputed, registry, report_lines
from officesentry.web import client_reports
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_specific import role_user

NAMED = ("inbox-rules", "mailbox-permissions", "leavers", "people-first")
SOURCE = "\n".join(p.read_text(encoding="utf-8") for p in Path(data_reports.__file__).parent.glob("*.py"))


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def _lines(db, tenant_id, opens=data_reports.everything, keys=None):
    tenant = store.get_tenant(db, tenant_id)
    found, whole = report_lines.read(db, tenant, keys or list(data_reports.REPORTS), opens, wait=60)
    assert whole
    return found


def _page(client, tenant_id) -> str:
    resp = client.get(f"/tenants/{tenant_id}/data")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _rows(page: str) -> dict[str, dict]:
    """The first row for each address: its sentence ("" where it only says what it's about), its figure's words, and
    whether it needs somebody."""
    out = {}
    row = re.compile(r'<li class="list-row([^>]*)>.*?<a class="row-name" href="([^"]+)"(.*?)</li>', re.S)
    for more, href, body in row.findall(page):
        about, say, figure = re.search(
            r'class="row-say( about)?">(.*?)</span>\s*<span class="row-figure">(.*?)$', body, re.S
        ).groups()
        text = " ".join(unescape(re.sub(r"<[^>]+>", " ", figure)).split())
        out.setdefault(
            href, {"say": "" if about else unescape(say), "figure": text, "needs": " needs" in more.split('"')[0]}
        )
    return out


def test_every_report_says_the_same_as_its_own_page(db, alpha):
    tenant, lines = store.get_tenant(db, alpha), _lines(db, alpha)
    assert lines.keys() == data_reports.REPORTS.keys()
    said = 0
    for key, line in lines.items():
        report = answers.build(db, tenant, key, opens=data_reports.everything)
        if report.unavailable:
            assert line == report_lines.Line(), key  # never a 0 for what wasn't read
            continue
        values = [str(t.value) for t in (*report.tiles, *report.highlights)]
        shown = line.figure.replace(",", "")
        assert not shown or shown in [v.replace(",", "") for v in values], (key, line, values)
        if report.answer and report.answer.first and key not in report_lines.SHORTER:
            assert report.answer.text.startswith(line.say.rstrip(".")), key
            said += 1
        flagged = any(f in ("critical", "high") for s in report.sections for f in s.flags)
        assert not line.needs or (flagged and shown not in ("", "0")), key
    assert said > 10 and any(line.needs for line in lines.values()) and not all(line.needs for line in lines.values())


def test_the_figures_are_named_as_the_reports_name_them():
    """A figure renamed on its report would leave its line without one."""
    assert report_lines.FIGURES.keys() == data_reports.REPORTS.keys()
    missing = [
        (key, label)
        for key, choices in report_lines.FIGURES.items()
        for label, _words in choices
        if label.rstrip("*").strip() not in SOURCE
    ]
    assert not missing
    assert report_lines.SAYS.keys() <= data_reports.REPORTS.keys()


@pytest.mark.parametrize(
    ("text", "cut"),
    [
        ("Short and whole, and left alone.", "Short and whole, and left alone."),
        (f"{'A' * 60} is one thing. {'B' * 60} is another.", f"{'A' * 60} is one thing."),
        (f"{'A' * 60} is one thing, and {'B' * 60} another.", f"{'A' * 60} is one thing."),
        (f"“{'A' * 40}, and {'B' * 20}” is the name of a policy here.", None),
        (f"{'A' * 100} has nowhere to stop.", None),
    ],
)
def test_a_long_sentence_ends_where_it_can(text, cut):
    assert report_lines._cut(text) == (cut or text)


def _kept(db) -> dict[str, dict]:
    return json.loads(db.execute("SELECT data FROM summary_cache WHERE kind = 'lines'").fetchone()["data"])


def test_only_somebody_who_opens_them_all_gets_what_others_found(db, alpha):
    every = _lines(db, alpha)
    kept = _kept(db)
    assert any(v["asked"] for v in kept.values()) and not any(v["alone"] for v in kept.values())
    for key, entry in kept.items():
        # What's left is what the report's own page says to somebody who opens nothing else.
        report = answers.build(db, store.get_tenant(db, alpha), key, opens=lambda k, key=key: k == key)
        by_itself = report_lines.of(report)
        assert _lines(db, alpha, lambda k, key=key: k == key, [key])[key] == by_itself, key
        # Each other report a sentence asked about is enough to lose it.
        for closed in entry["asked"]:
            assert _lines(db, alpha, lambda k, closed=closed: k != closed, [key])[key] == by_itself, (key, closed)
        for other in registry.DECLARED[key].draws_on:
            assert other in entry["asked"]
    assert every["leavers"].say and not report_lines.Line(**_kept(db)["leavers"]["alone"]).say


def _made_alone(db, tenant_id) -> set[str]:
    precomputed.refresh(db, store.get_tenant(db, tenant_id), rebuild=True)
    return {key for key, entry in _kept(db).items() if entry["alone"]}


def test_the_worker_makes_the_shorter_line_only_where_somebody_gets_it(client, db, two_tenants, alpha, monkeypatch):
    make_user(db, "admin")
    make_user(db, "all", "analyst", tenants=(alpha,))
    role_user(db, "elsewhere", {"reports.identity"}, (two_tenants[1],))
    role_user(db, "gone", {"reports.identity"}, (alpha,))
    db.execute("UPDATE users SET disabled = 1 WHERE username = 'gone'")
    assert _made_alone(db, alpha) == set()
    role_user(db, "narrow", {"reports.identity"}, (alpha,))  # leavers' mailboxes, say, are in another area
    made = _made_alone(db, alpha)
    kept = _kept(db)
    assert "leavers" in made and all(kept[key]["asked"] for key in made)
    assert {report_capabilities(key) for key in made} == {("reports.identity",)}
    # That's all their page needs, and with nothing made for them they never get the longer one.
    login(client, "narrow")
    with monkeypatch.context() as m:
        m.setattr(report_lines.Making, "add", lambda *a, **k: pytest.fail("made again"))
        theirs = _rows(_page(client, alpha))[f"/tenants/{alpha}/data/leavers"]
    assert theirs["say"] == "" and kept["leavers"]["whole"]["say"]
    db.execute("UPDATE summary_cache SET data = ? WHERE kind = 'lines'",
               (json.dumps({k: v | {"alone": None} for k, v in kept.items()}),))  # fmt: skip
    db.commit()
    with monkeypatch.context() as m:
        m.setattr(client_reports, "WAIT", 0)
        page = _page(client, alpha)
        assert "Still working out what some of these say" in page
        assert _rows(page)[f"/tenants/{alpha}/data/leavers"] == {"say": "", "figure": "", "needs": False}
    precomputed.refresh(db, store.get_tenant(db, alpha))  # which the page asked for, and nothing else has changed
    assert _kept(db) == kept


def test_the_worker_makes_what_a_clients_own_people_get(db, alpha):
    make_user(db, "owner", role="client", tenants=(alpha,))
    client_portal.save(
        db, client_portal.Choice(frozenset(), frozenset({"leavers", "mfa"}), frozenset()), "admin", tenant_id=alpha
    )
    assert "leavers" in _made_alone(db, alpha) <= {"leavers", "mfa"}


def test_the_worker_and_the_page_keep_the_same(db, alpha):
    """The worker hands over a report that's already built, which has to count all that went into it too."""
    precomputed.refresh(db, store.get_tenant(db, alpha))
    worker = _kept(db)
    db.execute("DELETE FROM summary_cache WHERE kind = 'lines'")
    _lines(db, alpha)
    page = _kept(db)
    assert {k: worker[k] for k in page} == page
    for key, entry in worker.items():
        for other in entry["asked"]:
            if other in data_reports._quietly(key):
                assert set(registry.DECLARED[other].draws_on) <= set(entry["asked"]), (key, other)


def test_switching_domain_lookups_makes_them_again(db, alpha):
    _lines(db, alpha)
    domain_lookups.switch(db, not domain_lookups.enabled(db), "admin")
    assert not db.execute("SELECT 1 FROM summary_cache WHERE kind = 'lines'").fetchone()


def test_a_clients_own_people_get_descriptions(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    page = _page(client, alpha)
    team = _rows(page)
    assert any(r["needs"] for r in team.values()) and ">Needs somebody<" in page
    client.post("/logout")
    client_portal.save(
        db,
        client_portal.Choice(frozenset(), frozenset({*NAMED, "mfa", "admins"}), frozenset()),
        "admin",
        tenant_id=alpha,
    )
    make_user(db, "owner", role="client", tenants=(alpha,))
    login(client, "owner")
    page = _page(client, alpha)
    rows = {h.rsplit("/", 1)[1]: r for h, r in _rows(page).items() if "/data/" in h}
    assert set(rows) <= {*NAMED, "mfa", "admins"} and "mfa" in rows
    assert "Needs somebody" not in page and "needs somebody" not in page and "Report library" not in page
    for key, row in rows.items():
        assert row["say"] == data_reports.REPORTS[key][1] and not row["needs"], key
        assert "licence" not in row["figure"].lower()


def test_the_page_reads_what_the_worker_made(client, db, alpha, monkeypatch):
    tenant = store.get_tenant(db, alpha)
    precomputed.refresh(db, tenant)
    kept = _kept(db)
    assert kept.keys() == {*data_reports.REPORTS, report_lines.EVIDENCE}
    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(report_lines.Making, "add", lambda *a, **k: pytest.fail("made again"))
    rows = _rows(_page(client, alpha))
    mfa = report_lines.Line(**kept["mfa"]["whole"])
    assert rows[f"/tenants/{alpha}/data/mfa"]["say"] == mfa.say
    assert rows[f"/tenants/{alpha}/data/mfa"]["figure"].startswith(f"{mfa.figure} {mfa.unit}")


def test_a_decision_makes_them_out_of_date(db, alpha):
    tenant = store.get_tenant(db, alpha)
    before = precomputed.Rows(db, report_lines.KIND, [tenant], datetime.now(UTC)).fingerprint(tenant)
    for change in ("snoozed_until = '2999-01-01T00:00:00Z'", "accepted_at = '2026-01-01T00:00:00Z'"):
        first = "SELECT MIN(id) FROM findings WHERE tenant_id = ?"
        db.execute(f"UPDATE findings SET {change} WHERE id = ({first})", (alpha,))
        after = precomputed.Rows(db, report_lines.KIND, [tenant], datetime.now(UTC)).fingerprint(tenant)
        assert after != before
        before = after


def test_out_of_time_the_names_still_show_and_the_worker_is_asked(client, db, alpha, monkeypatch):
    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(client_reports, "WAIT", 0)
    page = _page(client, alpha)
    assert "Still working out what some of these say" in page
    row = _rows(page)[f"/tenants/{alpha}/data/mfa"]
    assert row["say"] == "" and row["figure"] == ""
    assert db.execute("SELECT 1 FROM tasks WHERE kind = 'precompute' AND tenant_id = ?", (alpha,)).fetchone()


def test_one_report_that_fails_leaves_the_rest(client, db, alpha, monkeypatch):
    make_user(db, "admin")
    login(client, "admin")
    real = report_lines.of
    monkeypatch.setattr(report_lines, "of", lambda r: 1 / 0 if r.key == "mfa" else real(r))
    rows = _rows(_page(client, alpha))
    assert rows[f"/tenants/{alpha}/data/mfa"]["say"] == "" and rows[f"/tenants/{alpha}/data/admins"]["figure"]


def test_a_report_that_wasnt_read_says_so(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    db.execute("DELETE FROM runs WHERE collector = 'autopilot' AND tenant_id = ?", (alpha,))
    precomputed.refresh(db, store.get_tenant(db, alpha))
    row = _rows(_page(client, alpha))[f"/tenants/{alpha}/data/autopilot"]
    assert row == {"say": "", "figure": "Not read", "needs": False}


def test_the_counts_in_the_menu_are_the_rows_they_show(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    page = _page(client, alpha)
    body = page.split('id="client-reports"')[1]
    counts = dict(re.findall(r'data-show="([a-z-]*)"[^>]*>.*?<span class="n">(\d+)</span></a>', page))
    groups = re.findall(r'data-group="([a-z-]+)"(?! data-picked)(.*?)</section>', body, re.S)
    for key, rows in groups:
        if key == "plan":  # pages to plan with, not reports: named without a number, and in none of the others
            assert key not in counts
            continue
        assert int(counts[key]) == rows.count('<li class="list-row'), key
    listed = "".join(rows for key, rows in groups if key != "plan")
    assert int(counts[""]) == listed.count('<li class="list-row')
    assert int(counts["needs"]) == listed.count('<li class="list-row needs"')
