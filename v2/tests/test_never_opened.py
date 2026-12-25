"""Office Sentry never opens a client's files, or mail held in quarantine, though Microsoft's permissions would allow it
(``Sites.Read.All``, and the Global Reader role). Clients are told so wherever they're asked to approve access, so a
change that would open either fails here, and so does a page that goes back to saying the permission isn't there.

The catalogue is every call the collectors may make: one that isn't in it fails the run telemetry tests
(``test_ratelimit.py``), and Exchange refuses any cmdlet that isn't on its list.
"""

import html
import re
from pathlib import Path

import pytest

import officesentry
from officesentry import endpoints, onboarding
from officesentry.exchange import READ_ONLY_CMDLETS
from officesentry.purview import READ_ONLY_CMDLETS as PURVIEW_CMDLETS
from tests import replay
from tests.conftest import login, make_user

SOURCE = Path(officesentry.__file__).parent
ROOT = SOURCE.parents[1]
# How Graph and SharePoint hand over what's inside a file: its content, a link to download or preview it, a picture
# of its pages, or a conversion of it.
OPENS = re.compile(
    r"/content\b|\$value|downloadUrl|/thumbnails|/preview\b|/versions\b|/onenote|/pages\b|getfile|openbinary|/extractSensitivity",
    re.IGNORECASE,
)


def test_no_call_opens_a_file():
    paths = [e.path for e in (*endpoints.GRAPH, *endpoints.SHAREPOINT)]
    assert any("/drives/" in p for p in paths)
    assert [p for p in paths if OPENS.search(p)] == []
    asked = [e["url"] for e in replay.load()["entries"] if e["api"] in ("graph", "sharepoint")]
    assert asked and [u for u in asked if OPENS.search(u)] == []


def test_no_collector_names_one():
    """The audit log add-on's feed has a ``/subscriptions/content`` of its own: its batches of audit records."""
    found = [
        (path.name, line.strip())
        for path in sorted((SOURCE / "collectors").rglob("*.py"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if OPENS.search(line)
    ]
    assert found == []


def test_no_command_opens_quarantined_mail_or_a_calendar():
    allowed = READ_ONLY_CMDLETS | PURVIEW_CMDLETS
    assert "Get-QuarantineMessage" in allowed
    assert {c for c in allowed if c.startswith(("Preview-", "Export-")) or c == "Get-QuarantineMessageHeader"} == set()
    assert not [c for c in allowed if "Calendar" in c]


ALLOWS = "would allow opening"


@pytest.fixture
def page(client, db, two_tenants, monkeypatch):
    """A page about asking the client to approve; the PDFs as the web page they're made from."""
    alpha, _ = two_tenants
    make_user(db, "root", role="admin", all_tenants=True)
    login(client, "root")
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)

    def read(path: str) -> str:
        resp = client.get(f"/admin/onboarding/{alpha}{path}")
        assert resp.status_code == 200, path
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", resp.get_data(as_text=True))))

    return read


@pytest.mark.parametrize("path", ["", "/pack.pdf", "/whats-new.pdf"])
def test_the_client_is_told_what_the_permission_would_allow(page, path):
    text = page(path)
    assert "never opens" in text and (ALLOWS in text or "would allow it, but Office Sentry never opens" in text)
    assert "Manage Exchange As Application" in text and "all of them read-only" not in text
    # No company name yet: the client reads "your IT provider", never that Office Sentry uses Office Sentry.
    assert "Office Sentry uses Office Sentry" not in text and "a Office Sentry" not in text


def test_the_client_reads_the_companys_name_once_there_is_one(page, db):
    assert "Your IT provider uses Office Sentry" in page("/pack.pdf")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    text = page("/pack.pdf")
    assert "Harbour IT uses Office Sentry" in text and "a page from Harbour IT saying thank you" in text
    assert "IT provider" not in text.replace("unless your IT provider sets otherwise", "")


def test_both_sharepoint_permissions_say_so():
    for name, words in onboarding.CLIENT_WORDS.items():
        if name.endswith("Sites.Read.All"):
            assert (
                "would" in words and "allow opening the files" in words and words.endswith("Office Sentry never does.")
            )


def test_the_documents_agree():
    said = re.sub(r"\s+", " ", (ROOT / "v2/docs/what-office-sentry-reads.md").read_text(encoding="utf-8"))
    denied, allowed = said.split("### What it has no permission to read", 1)[1].split(
        "### What Microsoft's permissions would allow, but it never opens", 1
    )
    assert "Mail.Read" in denied and "`Sites.Read.All`" not in denied
    assert "`Sites.Read.All` lets an app read every document" in allowed and "Global Reader" in allowed
    assert "calendar" not in denied and "Get-CalendarDiagnosticObjects" in allowed
    assert "tests/test_never_opened.py" in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
