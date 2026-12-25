"""Someone who can't open findings on a client isn't told about them by the pages of its people, mailboxes, groups
and sites, the lists of those or their downloads (``web/reporting.findings_seen``)."""

import io
import re
from datetime import UTC, datetime

import openpyxl
import pytest

from officesentry import roles
from officesentry.reports import group_page, mailbox_page, object_page, site_page
from officesentry.reports import profile as profiles

from .conftest import login
from .seed import seed_tenant
from .test_roles import role_user, store_user

SAYS = "You can't open findings for this client, so they aren't shown here."
LISTS = {
    "users": (profiles, "id"),
    "mailboxes": (mailbox_page, "id"),
    "groups": (group_page, "id"),
    "sites": (site_page, "key"),
}


@pytest.fixture
def pages(client, db, two_tenants):
    """The path of each list, and of its thing with the most open findings, on a client seen by "ana"."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    found = {}
    for name, (module, key) in LISTS.items():
        rows = module.directory(db, tenant)[0]
        if not any(r.findings for r in rows):  # the seed has none for this kind: give its first row one
            _give(db, alpha, getattr(rows[0], key))
            rows = module.directory(db, tenant)[0]
        worst = max(rows, key=lambda r: r.findings)
        assert worst.findings, name
        found[f"/tenants/{alpha}/{name}"] = f"/tenants/{alpha}/{name}/{getattr(worst, key)}"
    uid = role_user(db, "ana", "second_line", tenants=[alpha])

    def sign_in(closed: bool):
        over = [roles.Override("reports.security", alpha, False)] if closed else []
        roles.set_overrides(db, "owner", store_user(db, uid), over)
        db.commit()
        login(client, "ana")
        return found

    sign_in.tenant = alpha
    return sign_in


def _give(db, tenant_id, object_id):
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'admin_mfa', ?, 'high', 'x', 'Canary detail', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (tenant_id, object_id),
    )
    db.commit()


def _card(page: str) -> str:
    """The card with the open findings: on a person's page that's *Needs attention*, with what else is wrong."""
    return page.split('id="open-findings"')[1].split("</section>")[0]


def _table(page: str) -> str:
    return page.split('class="card flush"')[1].split("</section>")[0]


def _cells(client, path) -> list[tuple]:
    book = openpyxl.load_workbook(io.BytesIO(client.get(path + ".xlsx").data))
    return [row for sheet in book for row in sheet.iter_rows(values_only=True)]


def test_with_findings_the_pages_list_them(client, pages):
    for listed, one in pages(closed=False).items():
        page = client.get(listed).text
        assert "Open findings" in page and "open findings" in page
        assert 'class="sevtext' in _card(client.get(one).text), one
        assert ("Check", "Detail", "First seen") in [r[-3:] for r in _cells(client, one)], one


def test_without_findings_the_pages_say_so(client, pages):
    for listed, one in pages(closed=True).items():
        page = client.get(listed)
        assert page.status_code == 200 and "findings" not in _table(page.text).lower(), listed
        assert SAYS in (card := _card(client.get(one).text)) and "All findings" not in card
        assert ("of-finding" if "/users/" in one else "sevtext") not in card
        said = [c for r in _cells(client, one) for c in r if isinstance(c, str) and "findings" in c.lower()]
        assert any("aren't included" in c for c in said), one


def test_without_findings_nothing_depends_on_them(client, db, pages):
    """The same words and the same order whether there are findings or not: neither says there are any."""

    def read():
        out = {}
        for listed, one in pages(closed=True).items():
            out[listed], out[one] = (_steady(client.get(p).text) for p in (listed, one))
            out[one + ".xlsx"] = [r for r in _cells(client, one) if not any(_clock(c) for c in r)]
        return out

    before = read()
    db.execute("DELETE FROM findings")
    db.commit()
    assert read() == before


def _clock(cell) -> bool:
    return isinstance(cell, str) and re.search(r"\d\d:\d\d", cell) is not None


def _steady(page: str) -> str:
    """A page without what changes at each request: the nonce, form tokens and the badge in its frame."""
    return re.sub(r'nonce="[^"]*"|value="[^"]*"|content="[^"]*"', "", page.split("<main", 1)[1].split("</main>")[0])


def test_an_object_page_is_not_silent_about_it():
    """A page built without findings differs from one with none, so nobody reads a closed area as a clean one."""
    page = object_page.ObjectPage("group", {"name": "A"}, "g", datetime.now(UTC), "G", "/", "Groups", "/")
    titles = [s.title for s in page.as_report().sections]
    page.findings = None
    assert [s.title for s in page.as_report().sections if s.title not in titles] == ["Open findings"]
