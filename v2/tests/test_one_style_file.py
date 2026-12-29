"""Compact and Modern are drawn by the same style files, so a fix made once reaches both (DESIGN.md, "Where a rule
goes")."""

from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path

import pytest
import tinycss2

from officesentry.web import appearance, style_files
from tests.conftest import login, make_user
from tests.seed import seed_tenant

STATIC = Path(__file__).resolve().parents[1] / "officesentry" / "web" / "static"
STYLES = {p.name: p.read_text(encoding="utf-8") for p in STATIC.rglob("*.css")}
# More of the smaller file's lines than this in another file, and it's a copy. Today's most alike share 14%.
ALIKE = 0.2


def _lines(css: str) -> set[str]:
    """The rules a file holds, a line each, whatever the spaces; short lines (a bracket) say nothing."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return {line for raw in css.splitlines() if len(line := re.sub(r"\s", "", raw)) > 12}


def _alike(one: str, other: str) -> float:
    a, b = _lines(one), _lines(other)
    return len(a & b) / max(1, min(len(a), len(b)))


def test_no_style_file_is_a_copy_of_another():
    copies = {
        (a, b): round(share, 2)
        for a, b in combinations(sorted(STYLES), 2)
        if (share := _alike(STYLES[a], STYLES[b])) > ALIKE
    }
    assert not copies, "Write what differs for a layout beside the rule, not in a second file"


def test_a_copy_with_some_rules_changed_would_be_noticed():
    changed = STYLES["app.css"].replace("var(--space-3)", "13px").replace("  ", "    ")
    assert _alike(STYLES["app.css"], changed) > ALIKE * 2


def _stylesheets(page: str) -> list[str]:
    return re.findall(r'<link rel="stylesheet" href="([^"]+)"', page)


def test_both_layouts_load_the_same_style_files(client, db, two_tenants):
    seed_tenant(db, two_tenants[0])
    make_user(db, "admin")
    login(client, "admin")
    for path in ("/", "/reports", "/admin/tenants", f"/tenants/{two_tenants[0]}/data/mfa"):
        loaded = {}
        for design in appearance.DESIGNS:
            client.set_cookie(appearance.COOKIE, design)
            page = client.get(path).get_data(as_text=True)
            loaded[re.search(r'data-design="(\w+)"', page).group(1)] = _stylesheets(page)
        assert set(loaded) == {"compact", "modern"}, path
        assert loaded["compact"] == loaded["modern"], path
        assert sum("/app.css" in href for href in loaded["modern"]) == 1, path


@pytest.mark.parametrize("name", sorted(STYLES))
def test_a_rule_for_one_layout_names_a_layout_there_is(name):
    """A rule for the name a layout used to have ("previous") would do nothing, without a word."""
    assert set(re.findall(r'\[data-design=["\']?([\w-]+)', STYLES[name])) <= {"compact", "modern"}


# -- What a browser downloads (web/style_files.py) --------------------------------------------------


def _meaning(css: str) -> str:
    """The file as a browser reads it: its rules, without comments or how they're spaced."""
    rules = tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True)
    return re.sub(r"\s+", " ", re.sub(r"/\*.*?\*/", " ", tinycss2.serialize(rules), flags=re.S))


@pytest.mark.parametrize("name", sorted(STYLES))
def test_a_style_file_is_sent_whole_but_for_its_comments(client, name):
    sent = client.get(f"/static/{name}")
    assert sent.status_code == 200 and sent.mimetype == "text/css"
    css = sent.get_data(as_text=True)
    assert "/*" not in css and len(css) < len(STYLES[name])
    assert _meaning(css) == _meaning(STYLES[name])


def test_only_comments_go_and_a_quoted_one_stays():
    css = """a::after { content: "/* kept */"; } /* it's gone */ b { color: red; }"""
    assert style_files.without_comments(css) == """a::after { content: "/* kept */"; }   b { color: red; }\n"""


def test_a_style_file_the_browser_has_isnt_sent_again(client):
    first = client.get("/static/app.css")
    again = client.get("/static/app.css", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and not again.data
    assert int(first.headers["Content-Length"]) == len(first.data)
    assert client.get("/static/not-here.css").status_code == 404
