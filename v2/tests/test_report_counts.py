"""How many reports and checks there are is said the same everywhere: in the documents, on the website and in the app.
The number of reports is ``library.count()``. The detailed ones behind them are ``specific.count()``, given in round
figures in what's written, and never added to it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from officesentry.reports import library, registry, specific
from officesentry.rules import RULES
from tests.conftest import login, make_user
from tests.seed import seed_tenant

ROOT = Path(__file__).resolve().parents[2]
PLACES = (
    (ROOT, "*.md"),
    (ROOT / "v2", "*.md"),
    (ROOT / "v2" / "docs", "**/*.md"),
    (ROOT / "website" / "pages", "**/*.md"),
    (ROOT / "website" / "templates", "**/*.html"),
)
# Another product's reports, a client's own choice of them, or a release's.
NOT_OURS = re.compile(r"(over|than|first|its|new|of) $", re.I)


def _written():
    for folder, pattern in PLACES:
        for path in folder.glob(pattern):
            if path.name != "CHANGELOG.md":  # what each release had
                yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")


@pytest.mark.skipif(not (ROOT / "website").is_dir(), reason="only the whole repository has the website")
def test_the_documents_and_the_website_say_how_many_there_are():
    found, wrong = set(), []
    for path, text in _written():
        for what, right in (("reports", library.count()), ("checks", len(RULES))):
            for m in re.finditer(rf"\b(?!365)(\d{{2,}}) {what}\b(?! could run)", text):
                if int(m[1]) < right / 2 or NOT_OURS.search(text[max(0, m.start() - 8) : m.start()]):
                    continue  # some of them, such as the checks in one standard
                found.add((path, what))
                if int(m[1]) != right:
                    wrong.append(f"{path} says {m[1]} {what}, and there are {right}")
        for n in re.findall(r"\b\d+ detail reports", text):
            wrong.append(f"{path} says {n}: the number of reports is library.count(), {library.count()} reports")
        for n in re.findall(r"(?:about|over) ([\d,]{5,})\s+(?:of them behind|detailed|specific)", text):
            if not specific.count() - 100 < int(n.replace(",", "")) <= specific.count():
                wrong.append(f"{path} says {n} detailed reports, and there are {specific.count()}")
    assert not wrong
    assert {("README.md", "reports"), ("README.md", "checks"), ("v2/docs/checks.md", "checks")} <= found


def _shown(client, url: str, pattern: str) -> int:
    page = client.get(url, follow_redirects=True).get_data(as_text=True)
    assert (said := re.search(pattern, page, re.S)), url
    return int(said[1].replace(",", ""))


@pytest.mark.parametrize("role", ["admin", "analyst", "client"])
def test_every_page_gives_the_number_it_lists(client, db, two_tenants, role):
    """The Reports page, in words and on its tab, and a client's Reports tab: what the person opens there."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "kim", role=role, tenants=[] if role == "admin" else [alpha])
    login(client, "kim")
    url = f"/reports?tenant={alpha}"
    said = _shown(client, url, r'<div class="sub">([\d,]+) reports')
    assert said == _shown(client, url, r'>All reports<span class="n">([\d,]+)<')
    assert said == _shown(client, f"/tenants/{alpha}/data", r'>All reports<span class="n">([\d,]+)<')
    page = client.get(url).get_data(as_text=True)
    listed = page.partition('id="all-reports"')[2].partition("</main>")[0]
    assert listed.count("<li data-name=") == said  # those with nothing to say are in it, a press away
    groups = re.findall(r'<h2>.*?<span class="n">(\d+)</span></h2>', listed)
    aside = listed.partition("set-aside")[2].count("<li data-name=")
    assert sum(map(int, groups)) + aside == said


def test_one_on_another_reports_page_and_one_that_isnt_there_arent_counted(db):
    listed = [e.key for a in library.catalogue() for e in a.entries]
    assert len(listed) == len(set(listed)) == library.count()
    assert not [k for k in listed if registry.main_of(k) != k]
    off = frozenset({"files-and-mailboxes", "azure-security"})
    assert off <= set(listed) and library.count(off) == library.count() - 2
