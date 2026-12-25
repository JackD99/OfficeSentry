"""How many checks and detail reports there are is said the same everywhere: in the documents, on the website and on
the Reports page."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from officesentry.reports import library
from officesentry.rules import RULES
from tests.conftest import login, make_user

ROOT = Path(__file__).resolve().parents[2]
PLACES = (
    (ROOT, "*.md"),
    (ROOT / "v2", "*.md"),
    (ROOT / "v2" / "docs", "**/*.md"),
    (ROOT / "website" / "pages", "**/*.md"),
    (ROOT / "website" / "templates", "**/*.html"),
)


def _details() -> int:
    entries = [e for area in library.catalogue() for e in area.entries]
    return sum(e.kind == "data" and not library.from_addon(e.key) for e in entries)


@pytest.mark.skipif(not (ROOT / "website").is_dir(), reason="only the whole repository has the website")
def test_the_documents_and_the_website_say_how_many_there_are():
    said = {"detail reports": _details(), "checks": len(RULES)}
    found, wrong = set(), []
    for path in (p for folder, pattern in PLACES for p in folder.glob(pattern)):
        if path.name == "CHANGELOG.md":  # what each release had
            continue
        text = path.read_text(encoding="utf-8")
        for what, right in said.items():
            for n in re.findall(rf"\b(\d{{2,}}) {what}\b(?! could run)", text):
                if int(n) < right / 2:  # some of them, such as the checks in one standard
                    continue
                found.add((path.relative_to(ROOT).as_posix(), what))
                if int(n) != right:
                    wrong.append(f"{path.relative_to(ROOT)} says {n} {what}, and there are {right}")
    assert not wrong
    assert {("README.md", "detail reports"), ("website/templates/home.html", "detail reports")} <= found
    assert ("v2/docs/checks.md", "checks") in found


def test_the_reports_page_says_how_many_are_detail_reports(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/reports").get_data(as_text=True)
    said = re.search(
        r"(\d+) reports, for one client or across all 2\. (\d+) detail reports and (\d+) summaries\.", page
    )
    assert said and int(said[2]) == _details() and int(said[1]) == int(said[2]) + int(said[3])


def test_a_report_that_needs_something_switched_on_is_counted_apart():
    entries = [e for area in library.catalogue() for e in area.entries]
    extras = {e.key for e in entries if e.kind == "data" and library.from_addon(e.key)}
    assert {"files-and-mailboxes", "azure-security"} <= extras
    assert library.breakdown(entries).startswith(f"{_details()} detail reports, 4 summaries and {len(extras)} from")
    assert library.breakdown(e for e in entries if e.key == "mfa") == "1 detail report"
