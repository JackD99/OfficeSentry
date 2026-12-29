"""One company's own install reads as one (company_words.py), and an MSP's exactly as before."""

import ast
import re
from collections import Counter
from html import unescape
from io import BytesIO
from itertools import cycle
from pathlib import Path

import jinja2
import pytest
from flask import Flask
from jinja2 import nodes
from openpyxl import load_workbook

import officesentry
from officesentry import company_words, findings, formatting, setup_guide, share_links, store
from officesentry.reports import export
from officesentry.text import plural
from tests import seed
from tests.conftest import login, make_user

CODE = Path(officesentry.__file__).parent
COMPANY, MSP = formatting.Display(company=True), formatting.Display()
BASE = "/tenants/%d/evidence/cyber-essentials"
SAID = re.compile(r"\bclients?\b", re.I)
FEATURES = re.compile(r"\{client\}")  # a placeholder people type, the same on every install


# Names people give things in Microsoft 365, and notes, that are word for word what Office Sentry says somewhere.
NAMES = [
    "Client portal",
    "Client documentation",
    "Client accounts",
    "All clients",
    "Every client",
    "Client groups",
    "Tier 1 client VPN",
    "Month-over-month changes for a client.",
    "This client has no retention labels.",
]
NOTE = "The client has agreed this. Phase 1 client only."


def _in_code() -> set[str]:
    return {
        n.value
        for path in CODE.rglob("*.py")
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "lient" in n.value
    }


def _in_templates() -> str:
    """Every string in the templates, one to a line, spaced as company_words.json is."""
    env = jinja2.Environment(extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"], autoescape=True)
    found = []
    for path in (CODE / "web" / "templates").rglob("*.*"):
        for n in env.parse(path.read_text(encoding="utf-8")).find_all((nodes.TemplateData, nodes.Const)):
            text = n.data if isinstance(n, nodes.TemplateData) else n.value
            if isinstance(text, str) and "lient" in text:
                found.append(" ".join(text.split()))
    return "\n".join(found)


def draw(source: str, **values) -> str:
    env = company_words.Words(Flask("words"))
    env.filters["ours"], env.filters["plural"] = company_words.said, lambda n, noun: plural(n, noun)
    return env.from_string(source).render(**values)


def test_every_listed_sentence_is_still_in_the_code():
    """Reworded in the code only, a sentence would quietly say "client" to a company again."""
    code, templates = _in_code(), _in_templates()
    assert [text for text in company_words.words()["code"] if text not in code] == []
    assert [phrase for phrase in company_words.words()["templates"] if phrase not in templates] == []


def test_no_sentence_for_a_company_calls_it_a_client():
    for listed in company_words.words().values():
        for phrase, words in listed.items():
            assert SAID.search(phrase), phrase
            assert not SAID.search(FEATURES.sub("", words)), words


def test_a_templates_own_words_change_and_what_its_given_never_does():
    source = (
        "<tr><th>Client</th><td data-label='x' title=\"This client has no {{ v }}\">{{ v }}</td></tr>"
        "<h2>All clients ({{ n }})</h2><p>{{ n|plural('client') }}</p>{{ 'Every client' if v == 'All clients' }}"
        "<b title=\"{{ v }}\">Every client</b><script>var a = 'Every client';</script><i>{{ 'Every client'|ours }}</i>"
    )
    with formatting.using(MSP):
        assert draw(source, v="All clients", n=1) == (
            "<tr><th>Client</th><td data-label='x' title=\"This client has no All clients\">All clients</td></tr>"
            "<h2>All clients (1)</h2><p>1 client</p>Every client"
            "<b title=\"All clients\">Every client</b><script>var a = 'Every client';</script><i>Every client</i>"
        )
    with formatting.using(COMPANY):
        said = draw(source, v="All clients", n=1)
        assert said == (
            "<tr><th>Company</th><td data-label='x' title=\"This client has no All clients\">All clients</td></tr>"
            "<h2>Your company (1)</h2><p>1 company</p>Your company"
            "<b title=\"All clients\">Your company</b><script>var a = 'Every client';</script><i>Your company</i>"
        )
        for name in [*NAMES, NOTE]:
            assert draw("<td>{{ v }}</td>", v=name) == f"<td>{name}</td>"
        assert company_words.said(NOTE) == NOTE and company_words.said("Tier 1 client VPN") == "Tier 1 client VPN"


def test_a_label_before_a_box_and_a_tables_heading_change():
    """The label runs up to a tag that's broken by its own value, and a heading reaches the page as a value."""
    with formatting.using(COMPANY):
        assert draw('<label>Client name <input value="{{ v }}">', v="Client name") == (
            '<label>Company name <input value="Client name">'
        )
        assert [company_words.column(name) for name in ("Client", "Clients", "Client secret")] == [
            "Company",
            "Companies",
            "Client secret",
        ]
    with formatting.using(MSP):
        assert company_words.column("Client") == "Client"


def test_what_somebody_outside_reads_says_the_company():
    with formatting.using(COMPANY):
        assert draw("<p>Every client</p>") == "<p>Your company</p>"
        assert draw("<p>Every client</p>", pdf=True) == "<p>The company</p>"
        assert draw("<textarea readonly>Every client</textarea>") == "<textarea readonly>The company</textarea>"


def _cells(page: str) -> Counter:
    """How many table cells say each planted name, whatever else they hold."""
    cells = [re.sub(r"<[^>]+>", "\n", c) for c in re.findall(r"<td\b.*?</td>", page, re.S)]
    lines = [" ".join(unescape(line).split()) for c in cells for line in c.split("\n")]
    return Counter(line for line in lines if line in NAMES)


def test_names_notes_and_downloads_never_change(client, db, connection_id, monkeypatch):
    """What came from Microsoft or was typed reads exactly the same whichever way the install is set, in pages, CSV
    files and spreadsheets, even when it's word for word one of our own sentences."""
    turn = cycle(NAMES)

    def plant(data, _mark):
        if isinstance(data, dict):
            for key in ("displayName", "DisplayName"):
                if isinstance(data.get(key), str) and data[key]:
                    data[key] = next(turn)
        for value in data.values() if isinstance(data, dict) else data if isinstance(data, list) else ():
            plant(value, _mark)

    monkeypatch.setattr(seed, "mark_names", plant)
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    seed.seed_tenant(db, own, mark="planted")
    make_user(db, "admin")
    login(client, "admin")
    for (finding,) in db.execute("SELECT id FROM findings WHERE tenant_id = ? LIMIT 3", (own,)).fetchall():
        findings.accept(db, finding, "admin", NOTE, None)
    base = f"/tenants/{own}"
    pages = [f"{base}/data/{key}" for key in ("all-users", "apps", "groups", "devices", "mailboxes", "mfa")]
    pages += [f"{base}/findings", f"{base}/findings?status=accepted", f"{base}/report"]

    def read():
        got = {url: client.get(url) for url in [*pages, *(u + ".csv" for u in pages if "/data/" in u)]}
        assert {r.status_code for r in got.values()} == {200}, {u: r.status_code for u, r in got.items()}
        shown = {url: got[url].text for url in pages}
        files = {url: r.data for url, r in got.items() if url.endswith(".csv")}
        book = load_workbook(BytesIO(client.get(pages[0] + ".xlsx").data))
        rows = [[c.value for c in row] for sheet in book.worksheets[1:] for row in sheet.iter_rows()]
        return shown, files, rows

    shown, files, rows = read()
    setup_guide.choose(db, "company")
    now_shown, now_files, now_rows = read()
    assert "Your company" in now_shown[pages[0]]
    assert (now_files, now_rows) == (files, rows)
    planted = Counter()
    for url in pages:
        assert _cells(now_shown[url]) == _cells(shown[url]), url
        assert now_shown[url].count(NOTE) == shown[url].count(NOTE), url
        planted += _cells(shown[url])
    assert len(planted) > 5 and any(NOTE in page for page in shown.values())


def test_what_was_shared_stays_as_it_was_shared(app, client, db, connection_id, monkeypatch):
    monkeypatch.setattr(export, "pdf_available", lambda: False)
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    seed.seed_tenant(db, own)
    make_user(db, "admin")
    login(client, "admin")
    share_links.switch(db, True, "admin")
    paths = []
    for use in ("msp", "company"):
        setup_guide.choose(db, use)
        made = client.post(f"{BASE % own}/share", data={"name": f"Insurer for {use}", "days": 14}).text
        paths += re.findall(r'value="https?://[^/"]+(/shared/os_link_[\w-]{43}/)"', made)
    stranger = app.test_client()
    pack = {p + f: stranger.get(p + f).data for p in paths for f in ("", "pack.csv", "pack.txt", "pack.docx")}
    assert len(pack) == 8 and b"our company" not in pack[paths[1]]
    for use in ("msp", "company"):
        setup_guide.choose(db, use)
        assert pack == {url: stranger.get(url).data for url in pack}


def test_a_role_somebody_named_keeps_its_name(client, db, connection_id):
    store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    make_user(db, "admin")
    login(client, "admin")
    setup_guide.choose(db, "company")
    assert ">Report account<" in client.get("/admin/roles").text
    db.execute("UPDATE roles SET name = 'Client portal' WHERE key = 'client_viewer'")
    db.execute("UPDATE roles SET name = 'Client viewer' WHERE key = 'auditor'")
    page = client.get("/admin/roles").text
    assert ">Client portal<" in page and ">Client viewer<" in page


@pytest.mark.parametrize("path", ["/manage", "/client-portal", "/seats/rules", "/schedules", "/overrides", "/answers"])
def test_a_companys_pages_dont_call_it_a_client(client, db, connection_id, path):
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    seed.seed_tenant(db, own)
    make_user(db, "admin")
    login(client, "admin")
    url = f"/tenants/{own}{path}"
    told = client.get(url).get_data(as_text=True)
    assert re.search(r"\b(this|the|all) clients?\b", told, re.I)
    setup_guide.choose(db, "company")
    page = client.get(url).get_data(as_text=True)
    words = re.sub(r"<(script|style).*?</\1>|<!--.*?-->|<[^>]+>", " ", page, flags=re.S)
    assert "our company" in words and not re.search(r"\b(this|the|your|every|each|a) clients?\b", words, re.I)
