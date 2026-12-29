"""How many reports and checks there are is said the same everywhere: in the documents, on the website and in the app.
The number of reports is ``library.count()``. The detailed ones behind them are ``specific.count()``, given in round
figures in what's written, and never added to it."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from officesentry.reports import library, registry, specific
from officesentry.rules import RULES
from tests.conftest import login, make_user
from tests.seed import seed_tenant

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fill_counts", ROOT / "v2" / "scripts" / "fill_counts.py")
fill_counts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fill_counts)


@pytest.mark.skipif(not (ROOT / "website").is_dir(), reason="only the whole repository has the website")
def test_the_documents_and_the_website_say_how_many_there_are():
    """Nobody types these numbers: ``scripts/fill_counts.py`` writes them."""
    texts = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in fill_counts.documents()}
    old = [path for path, text in texts.items() if fill_counts.filled(text) != text]
    assert not old, "run: cd v2; PYTHONPATH=. python scripts/fill_counts.py"
    assert not [path for path, text in texts.items() if re.search(r"\b\d+ detail reports", text)]
    assert f"{library.count()} reports" in texts["README.md"] and f"{len(RULES)} checks" in texts["README.md"]
    assert f"{len(RULES)} checks" in texts["v2/docs/checks.md"]


def test_only_our_own_numbers_are_filled_in():
    right = f"{library.count()} reports, about {specific.count() // 100 * 100:,} detailed ones and {len(RULES)} checks"
    assert fill_counts.filled("70 reports, about 1,100 detailed ones and 60 checks") == right
    for theirs in (
        "over 140 Microsoft 365 reports",
        "over 140 reports",
        "It ticks 16 checks",
        "2 of 85 checks could run",
    ):
        assert fill_counts.filled(theirs) == theirs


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
