"""The Summary and Detailed PDFs: what each report's paper names is really in the report, every figure is the
report's own, rows that aren't printed are counted, and links only open Microsoft."""

import importlib
import re
from dataclasses import replace
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from officesentry import download_limits, microsoft_links
from officesentry.checks import RULES
from officesentry.reports import detailed, export, owner, papers, registry, review_words
from officesentry.reports.paper_links import SITE_PAGES, Links
from officesentry.reports.papers.model import COLOURS, Read

from .conftest import login, make_user
from .paperdata import demo, known, numbers, summary_of, summary_words  # noqa: F401 - demo is a fixture
from .test_pdf_export import needs_pdf

REPORTS = Path(papers.__file__).parents[1]
AREAS = sorted(
    p.stem for p in Path(papers.__file__).parent.glob("*.py") if p.stem not in ("__init__", "documents", "model")
)
KEYS = [(area, key) for area in AREAS for key in importlib.import_module(f"officesentry.reports.papers.{area}").PAPERS]
MICROSOFT = re.compile(r"(^|\.)(microsoft|sharepoint|azure|office|microsoftonline|windowsazure)\.(com|us|cn)$")
pytestmark = pytest.mark.timeout(400)


def _worked_out(area: str, report) -> set[str]:
    """Numbers a Summary says that its report doesn't: the area's own tests add them up from the report again."""
    if not (Path(__file__).parent / f"test_papers_{area}.py").exists():
        return set()
    rule = importlib.import_module(f"tests.test_papers_{area}").WORKED_OUT.get(report.key)
    return numbers(" ".join(rule(Read(report)))) if rule else set()


def _hrefs(html: str) -> list[str]:
    return [unescape(h) for h in re.findall(r'<a\b[^>]*href="([^"]*)"', html)]


# -- what a paper says about its report ----------------------------------------------------------------------------


@pytest.mark.parametrize("area, key", KEYS)
def test_a_paper_names_what_its_report_has(demo, area, key):  # noqa: F811
    paper = papers.PAPERS[key]
    assert key in registry.REPORTS
    made = demo.reports(key)
    source = " ".join(p.read_text(encoding="utf-8") for p in REPORTS.rglob("*.py") if "papers" not in p.parts)
    for title in [*(b.table for b in paper.blocks), *paper.beside, *([paper.where.table] if paper.where else [])]:
        seen = [s for r in made for s in r.sections if s.title == title]
        assert seen or f'"{title}"' in source, f"{key} has no table called {title!r}"
    for b in paper.blocks:
        assert b.colour in ("", *COLOURS) and {kind for _, kind in b.opens} <= set(SITE_PAGES), b.table
        assert not b.do or b.how, f"{key}: say how to {b.do!r}"
        assert not (b.name and b.columns), f"{key}: {b.table} is rows or a table, not both"
        for _, place in detailed.LINK.findall(b.how + paper.before):
            assert place in microsoft_links.ADDRESSES or place.startswith("https://learn.microsoft.com/"), place
        for s in (s for r in made for s in r.sections if s.title == b.table):
            wanted = {b.when, b.figure, b.group, *b.columns} - {""}
            for part in (b.name, *b.under):
                slots = detailed.SLOT.findall(part)
                wanted |= {c for c, _, _ in slots} | {to for _, _, to in slots if to} if slots else {part} - {""}
            assert wanted <= set(s.columns), f"{key}: {s.title} has no {wanted - set(s.columns)}"
    if paper.where:
        for s in (s for r in made for s in r.sections if s.title == paper.where.table):
            assert {paper.where.name, *(c[0] for c in (*paper.where.plain, *paper.where.shaded))} <= set(s.columns)
    labels = {f.label for r in made for f in (*r.tiles, *r.highlights)}
    for label in [*(paper.figures or ()), *(b.worth for b in paper.blocks if isinstance(b.worth, str) and b.worth)]:
        assert label in labels or f'"{label}"' in source, f"{key} has no figure called {label!r}"


@pytest.mark.parametrize("area, key", KEYS)
def test_a_summary_says_only_what_its_report_does(demo, area, key):  # noqa: F811
    paper = papers.PAPERS[key]
    if not paper.owner:
        pytest.skip("written by the plain rule")
    made = [(r, found) for r in demo.reports(key) if (found := summary_of(r))]
    assert made, f"{key}'s Summary gives up on every client of the demo's"
    for report, found in made:
        extra = numbers(summary_words(found)) - known(report) - _worked_out(area, report)
        extra -= {"1", "2", "3", "365"}
        assert not extra, f"{key}, {report.tenant['name']}: {extra} isn't in the report"
        assert len(found.asks) <= 3 and len(found.figures) <= 4, key
        assert len(found.story.headline.split()) <= 5 and found.story.deck.endswith((".", "?")), key
        words = summary_words(found)
        assert "—" not in words and "None" not in words.split() and "  " not in words, words


# -- the Detailed PDF, for every report ----------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(registry.REPORTS))
def test_detailed_counts_every_row(demo, key):  # noqa: F811
    paper = papers.PAPERS.get(key, papers.Paper())
    for tenant in demo.tenants:
        report = demo.report(tenant, key)
        mine = (paper, *(papers.PAPERS.get(j.key, papers.Paper()) for j in report.joined))
        some = {b.table for one in mine for b in one.blocks if b.only}
        if report.unavailable:
            continue
        made = detailed.of(report, demo.links(tenant))
        drawn = {}
        for s in made.pages:
            printed = sum(len(g.rows) + g.more for g in s.groups)
            assert printed == s.total, f"{key}: {s.table}"
            drawn[s.table] = max(drawn.get(s.table, 0), s.total)  # a row can be in two jobs
        beside, clear = dict(made.beside), dict(made.clear + made.unknown)
        for section in report.sections:
            n = section.matched or len((section.uncut or section).rows)
            if section.title in some:
                assert drawn.get(section.title, 0) <= n
            else:
                found = (drawn.get(section.title), beside.get(section.title))
                assert not n or section.title in clear or n in found, section.title


def test_links_open_microsoft_and_the_public_demo_has_none(demo):  # noqa: F811
    seen = set()
    for tenant in demo.tenants:
        for key in registry.REPORTS:
            report = demo.report(tenant, key)
            for links in (demo.links(tenant), Links(None)):
                made = detailed.of(report, links)
                for s in made.pages:
                    found = [p for g in s.groups for p in (*g.name, *g.opens)] + s.how
                    found += [p for g in s.groups for r in g.rows for p in (*r.name, *r.under, *sum(r.cells, []))]
                    for href in {p.href for p in found if p.href}:
                        at = urlsplit(href)
                        assert at.scheme == "https" and MICROSOFT.search(at.hostname), (key, s.table, href)
                        if links.client is None:
                            assert "entra." not in href and "intune." not in href, (key, href)
                        else:
                            seen.add(at.hostname)
    assert {"entra.microsoft.com"} < seen and any(h.endswith(".sharepoint.com") for h in seen)


# -- the files themselves -------------------------------------------------------------------------------------------


@pytest.fixture
def signed_in(demo, monkeypatch):  # noqa: F811
    from officesentry.config import load_config
    from officesentry.web import create_app

    folder = Path(demo.db.execute("PRAGMA database_list").fetchone()["file"]).parent
    monkeypatch.setattr(export, "pdf_available", lambda: False)  # the page a browser prints: the same, and quicker
    download_limits.save(demo.db, download_limits.Limits(0, 0))
    if not demo.db.execute("SELECT 1 FROM users WHERE username = 'papers'").fetchone():
        make_user(demo.db, "papers")
    cfg = load_config(data_dir=folder, testing=True, secure_cookies=False, require_mfa="off")
    cfg.extra.update(disable_csrf=True, disable_confirm=True)
    client = create_app(cfg).test_client()
    login(client, "papers")
    return client


@pytest.mark.parametrize("style", ["magazine", "detailed"])
def test_every_report_is_made_in_both_styles(demo, signed_in, style):  # noqa: F811
    for tid in demo.ids:
        for key in registry.REPORTS:
            page = signed_in.get(f"/tenants/{tid}/data/{key}.pdf?style={style}")
            if page.status_code == 404 and key.startswith("azure"):  # not switched on for this client
                continue
            assert page.status_code == 200, (key, tid, page.location)
            text = page.get_data(as_text=True)
            assert demo.report(demo.tenants[demo.ids.index(tid)], key).title in unescape(text), key
            assert not re.search(r'<[a-z][^>]* style="', text), f"{key}: the page's policy blocks inline styles"
            inside = {h[1:] for h in _hrefs(text) if h.startswith("#")}
            assert inside <= set(re.findall(r'id="([^"]+)"', text)), key


def test_a_rule_that_fails_leaves_the_plain_version(demo, monkeypatch, caplog):  # noqa: F811
    def broken(read):
        raise KeyError("odd")

    report = demo.reports("licences")[0]
    monkeypatch.setitem(papers.PAPERS, "licences", replace(papers.PAPERS["licences"], owner=broken, answer=broken))
    assert owner.of(report).story.headline == report.title
    assert detailed.of(report, Links(None)).pages
    assert "couldn't write about this client" in caplog.text


def test_a_filtered_report_isnt_summed_up_as_the_whole(demo):  # noqa: F811
    report = replace(demo.reports("licences")[0], filtered=["Only those from Sales."])
    assert owner.of(report).story.headline == report.title


def test_a_very_large_report_is_cut_and_says_so(demo):  # noqa: F811
    report = demo.reports("sharepoint-storage")[0]
    big = [replace(s, rows=s.rows * 400, flags=s.flags * 400, uncut=None) if s.rows else s for s in report.sections]
    made = detailed.of(replace(report, sections=big), Links(None))
    assert made.cut
    for s in made.pages:
        assert sum(len(g.rows) for g in s.groups) <= detailed.JOB_ROWS + detailed.SPARE * max(len(s.groups), 1)
        assert sum(len(g.rows) + g.more for g in s.groups) == s.total
    table = owner.of(replace(report, sections=big)).table
    assert len(table.shown(6)) <= 6 and f"{len(table.rows):,}" in table.said(6)


def test_every_check_has_words_for_the_owner_and_for_the_work():
    assert set(review_words.CHECKS) == {r.key for r in RULES}
    for key, words in review_words.CHECKS.items():
        assert len(words.owner) <= 80 and not words.owner.endswith("."), key
        assert not re.search(r"\b(MFA|tenant|Entra|Intune|policy|SPF|DKIM|DMARC|admins?)\b", words.owner), key
        assert words.do.endswith(".") and len(words.do) <= 190, (key, len(words.do))
        assert words.why.endswith(".") and len(words.why) <= 95, (key, len(words.why))


def test_a_name_opens_what_it_stands_for_only_when_one_thing_has_it(demo):  # noqa: F811
    links = demo.links(demo.tenants[0])
    links._indexes["index", "people"] = {"zara edwards": "00000000-0000-4000-8000-000000000001"}
    links._indexes["index", "sites"] = {
        "finance": "https://x.sharepoint.com/sites/finance",
        "odd": "https://x.example/",
    }
    assert links.cell("Zara Edwards (disabled)", "Owners").endswith("000000000001")
    assert links.cell("Finance / Documents", "Location") == "https://x.sharepoint.com/sites/finance"
    assert links.cell("Odd", "Site") == links.cell("Zara Edwards", "Status") == links.cell("Nobody", "Owners") == ""


@needs_pdf
@pytest.mark.parametrize("key", ["licences", "mfa"])
@pytest.mark.parametrize("style", ["magazine", "detailed"])
def test_no_page_is_left_nearly_empty(demo, key, style):  # noqa: F811
    from officesentry.config import load_config
    from officesentry.reports import styles
    from officesentry.web import create_app

    folder = Path(demo.db.execute("PRAGMA database_list").fetchone()["file"]).parent
    app = create_app(load_config(data_dir=folder, testing=True, secure_cookies=False))
    from flask import render_template

    for report in demo.reports(key):
        with app.test_request_context():
            more = styles.context(style, styles.TABLE, {"report": report, "msp": "Harbour IT"})
            html = render_template(
                styles.template(style, styles.TABLE), pdf=True, report=report, print_view=False, **more
            )
        pages = export.lay_out(html, styles.STATIC.as_uri() + "/").pages
        assert all(export.reach(p) > export.FULL for p in pages[1:]), [round(export.reach(p), 2) for p in pages]


@pytest.mark.parametrize("key", sorted(papers.PAPERS))
def test_letter_says_what_the_report_covers(key):
    """Its letter would otherwise say the same general thing for phone calls as for administrators."""
    letter = papers.PAPERS[key].letter
    assert re.fullmatch(r"It shows [^.!?]+\.", letter) and len(letter) <= 160, key
