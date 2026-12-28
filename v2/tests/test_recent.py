"""Recently viewed (web/recent.py): what is noted, where it lists, and that nothing the person can no longer open is
ever in it. Also this release's new reports on the Reports page (reports/library.ADDED)."""

from __future__ import annotations

import pytest

from officesentry import lifecycle, roles, store
from officesentry.db import connect
from officesentry.reports import data_reports, designs, library
from officesentry.web import jump, public_demo, recent, saved_views
from tests.conftest import login, make_user
from tests.test_roles import role_user


def _noted(db, username="admin"):
    """(client or None, report key), newest first."""
    return [
        tuple(r)
        for r in db.execute(
            "SELECT tenant_id, report_key FROM recent_reports r JOIN users u ON u.id = r.user_id"
            " WHERE u.username = ? ORDER BY r.id DESC",
            (username,),
        )
    ]


def _box(client, *places, at=""):
    """The empty jump box: its rows, and which of the browser's places still open."""
    resp = client.get("/jump/recent", query_string={"at": at, "open": list(places)})
    assert resp.status_code == 200, resp.status_code
    return resp.get_json()


def _rows(client, at=""):
    return [(r["title"], r["where"], r["href"]) for r in _box(client, at=at)["rows"]]


def _section(page: str, label: str = "Recently viewed") -> str:
    """The list under a heading, or "" where the page has none."""
    start = page.find(f">{label}<")
    if start < 0:
        return ""
    ends = [i for i in (page.find("</ul>", start), page.find("</div>", start)) if i > 0]
    return page[start : min(ends)]


def _viewed(client, tenant_id: int) -> str:
    """The recently viewed on a client's Reports page, or "" where there are none."""
    return "".join(_html(client, f"/tenants/{tenant_id}/data").split('data-group="recent"')[1:]).split("</section>")[0]


def _html(client, url) -> str:
    resp = client.get(url)
    assert resp.status_code == 200, (url, resp.status_code)
    return resp.get_data(as_text=True)


@pytest.fixture
def admin(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    return client


def test_a_report_is_noted_however_it_was_opened(admin, db, two_tenants):
    alpha, bravo = two_tenants
    design = designs.create(db, "Board pack", "admin", designs.STARTERS["executive"][2])
    for url in (
        f"/tenants/{alpha}/data/mfa",
        f"/tenants/{bravo}/report",
        f"/tenants/{bravo}/evidence",
        f"/tenants/{bravo}/evidence/cyber-essentials",  # part of the evidence
        f"/tenants/{alpha}/findings",
        f"/tenants/{alpha}/changes",
        f"/tenants/{alpha}/designs/{design}",
        "/across/mfa",
        "/across/checks",
        "/changes",
    ):
        _html(admin, url)
    assert _noted(db) == [
        (None, "changes"),
        (None, "findings"),
        (None, "mfa"),
        (alpha, f"design:{design}"),
        (alpha, "changes"),
        (alpha, "findings"),
        (bravo, "evidence"),
        (bravo, "review"),
        (alpha, "mfa"),
    ]
    # Opened again: first, and still once. Filtering the report that's first writes nothing.
    _html(admin, f"/tenants/{alpha}/data/mfa")
    assert _noted(db)[0] == (alpha, "mfa") and len(_noted(db)) == 9
    before = db.execute("SELECT MAX(id) FROM recent_reports").fetchone()[0]
    _html(admin, f"/tenants/{alpha}/data/mfa?sort=mfa/name")
    assert db.execute("SELECT MAX(id) FROM recent_reports").fetchone()[0] == before


def test_only_a_report_that_showed_is_noted(admin, db, two_tenants):
    alpha, _ = two_tenants
    assert admin.get(f"/tenants/{alpha}/data/nope").status_code == 404
    assert admin.get(f"/tenants/{alpha}/data/files-and-mailboxes").status_code == 404  # the add-on is off
    assert admin.get("/tenants/999/data/mfa").status_code == 404
    assert admin.get(f"/tenants/{alpha}/data/mfa.xlsx").status_code == 200  # a download isn't a view
    assert admin.head(f"/tenants/{alpha}/data/mfa").status_code == 200
    _html(admin, f"/tenants/{alpha}/data")
    _html(admin, f"/tenants/{alpha}")
    admin.get(f"/tenants/{alpha}/data?key=mfa")  # a redirect to it
    assert _noted(db) == []


def test_the_newest_few_are_kept(admin, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(recent, "KEPT", 2)
    for key in ("mfa", "licences", "mailboxes"):
        _html(admin, f"/tenants/{alpha}/data/{key}")
    assert _noted(db) == [(alpha, "mailboxes"), (alpha, "licences")]


def test_where_they_list(admin, db, two_tenants):
    alpha, bravo = two_tenants
    assert "Recently viewed" not in _html(admin, "/reports")  # nothing yet, so no empty heading
    for url in (f"/tenants/{alpha}/data/licences", "/across/domains", f"/tenants/{bravo}/data/mfa"):
        _html(admin, url)
    mfa = ("MFA coverage", "Bravo Inc", f"/tenants/{bravo}/data/mfa")
    domains = ("Email domains", "All clients", "/across/domains")
    licences = ("Licence waste", "Alpha Ltd", f"/tenants/{alpha}/data/licences")
    assert _rows(admin) == [mfa, domains, licences]
    # The report on screen is left out, so "/" then Enter goes back to the one before it.
    assert _rows(admin, at=f"/tenants/{bravo}/data/mfa") == [domains, licences]
    assert _rows(admin, at=f"/tenants/{alpha}/data/mfa") == [mfa, domains, licences]
    assert _rows(admin, at="/across/domains/rows/domains") == [mfa, licences]
    kinds = {r["title"]: (r["kind"], r["detail"]) for r in _box(admin)["rows"]}
    assert kinds["MFA coverage"] == ("report", "Report · Sign-in and MFA")
    assert kinds["Email domains"][0] == "across"

    shown = _section(_html(admin, "/reports"))
    assert [shown.index(f'href="{h}"') for _, _, h in (mfa, domains, licences)] == sorted(
        shown.index(f'href="{h}"') for _, _, h in (mfa, domains, licences)
    )
    assert "Bravo Inc" in shown and "All clients" in shown
    assert "Recently viewed" not in _html(admin, "/reports?use=offboarding")
    # On one client: the same reports there, whichever client they were opened on.
    for shown in (_section(_html(admin, f"/reports?tenant={alpha}")), _viewed(admin, alpha)):
        for key in ("mfa", "domains", "licences"):
            assert f'href="/tenants/{alpha}/data/{key}"' in shown
        assert f"/tenants/{bravo}/" not in shown
    page = _html(admin, f"/tenants/{alpha}/data/domains")  # the Change report menu, less the report it's on
    menu = _section(page)
    assert f"/tenants/{alpha}/data/mfa" in menu and f"/tenants/{alpha}/data/domains" not in menu
    assert '<optgroup label="Recently viewed"><option value="mfa">' in page
    admin.set_cookie("officesentry_design", "previous")  # Compact has the same menu
    assert f"/tenants/{alpha}/data/mfa" in _section(_html(admin, f"/tenants/{alpha}/data/domains"))


def test_a_client_no_longer_theirs_is_gone_everywhere(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "tech", role="analyst", tenants=[alpha, bravo])
    login(client, "tech")
    _html(client, f"/tenants/{alpha}/data/mfa")
    _html(client, f"/tenants/{bravo}/data/licences")
    assert {w for _, w, _ in _rows(client)} == {"Alpha Ltd", "Bravo Inc"}
    db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id = ?", (uid, bravo))
    assert _rows(client) == [("MFA coverage", "Alpha Ltd", f"/tenants/{alpha}/data/mfa")]
    for url in ("/reports", f"/tenants/{alpha}/data", f"/tenants/{alpha}/data/mfa"):
        page = _html(client, url)
        assert "Bravo Inc" not in page and f"/tenants/{bravo}/" not in page
    # Archived, renamed and deleted.
    db.execute("UPDATE tenants SET archived_at = '2026-01-01T00:00:00Z' WHERE id = ?", (alpha,))
    assert _rows(client) == []
    db.execute("UPDATE tenants SET archived_at = NULL, name = 'Alpha Group' WHERE id = ?", (alpha,))
    assert _rows(client) == [("MFA coverage", "Alpha Group", f"/tenants/{alpha}/data/mfa")]
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert _rows(client) == [] and _noted(db, "tech") == [(bravo, "licences")]


def test_a_report_their_role_lost_is_gone(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "tech", role="analyst", all_tenants=True)
    login(client, "tech")
    for url in (f"/tenants/{alpha}/data/licences", "/across/licences", f"/tenants/{alpha}/data/mfa", "/across/mfa"):
        _html(client, url)
    assert len(_rows(client)) == 4
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (roles.by_key(db, "first_line").id, uid))
    left = _rows(client)
    assert ("MFA coverage", "Alpha Ltd", f"/tenants/{alpha}/data/mfa") in left
    assert not any("licences" in href for _, _, href in left)
    for _, _, href in left:  # and what's left opens
        _html(client, href)
    assert "Licence waste" not in _section(_html(client, "/reports")) + _viewed(client, alpha)
    # Taken away on one client only.
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (roles.by_key(db, "second_line").id, uid))
    _html(client, f"/tenants/{bravo}/data/mfa")
    access = roles.access_for(db, db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
    area = "reports.identity"
    assert access.can(area, alpha)
    db.execute(
        "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at) VALUES (?, ?, ?, 0, '')",
        (uid, area, alpha),
    )
    hrefs = [href for _, _, href in _rows(client)]
    assert f"/tenants/{bravo}/data/mfa" in hrefs and f"/tenants/{alpha}/data/mfa" not in hrefs
    assert "MFA coverage" not in _viewed(client, alpha)


def test_a_report_switched_off_or_deleted_is_gone(admin, db, two_tenants):
    alpha, _ = two_tenants
    uid = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    design = designs.create(db, "Board pack", "admin", designs.STARTERS["executive"][2])
    _html(admin, f"/tenants/{alpha}/designs/{design}")
    assert _rows(admin) == [("Board pack", "Alpha Ltd", f"/tenants/{alpha}/designs/{design}")]
    assert "Board pack" in _viewed(admin, alpha)
    db.execute("DELETE FROM report_designs WHERE id = ?", (design,))
    for key in ("files-and-mailboxes", "a-report-that-was-removed", "design:x"):  # the add-on switched off since
        recent.remember(db, uid, key, alpha)
        recent.remember(db, uid, key, None)
    assert _rows(admin) == []
    assert "Recently viewed" not in _html(admin, f"/tenants/{alpha}/data")


def test_each_persons_own_and_goes_with_them(admin, db, two_tenants):
    alpha, _ = two_tenants
    other = make_user(db, "other", role="analyst", all_tenants=True)
    _html(admin, f"/tenants/{alpha}/data/mfa")
    admin.post("/logout")
    login(admin, "other")
    assert _rows(admin) == []
    _html(admin, f"/tenants/{alpha}/data/licences")
    db.execute("DELETE FROM users WHERE id = ?", (other,))
    assert [r[1] for r in db.execute("SELECT user_id, report_key FROM recent_reports")] == ["mfa"]


def test_not_for_clients_nor_while_looking_at_a_clients_portal(client, db, two_tenants, full_client_portal):
    alpha, _ = two_tenants
    make_user(db, "them", role="client", tenants=[alpha])
    login(client, "them")
    _html(client, f"/tenants/{alpha}/data/mfa")
    assert "Recently viewed" not in _html(client, "/reports") and client.get("/jump/recent").status_code == 403
    client.post("/logout")
    role_user(db, "tech", "second_line", tenants=[alpha])
    login(client, "tech")
    _html(client, f"/tenants/{alpha}/data/licences")
    assert client.post(f"/tenants/{alpha}/client-portal/preview").status_code == 302
    _html(client, f"/tenants/{alpha}/data/mfa")
    assert "Recently viewed" not in _html(client, f"/tenants/{alpha}/data")
    assert _noted(db, "them") == [] and _noted(db, "tech") == [(alpha, "licences")]


def test_not_on_the_public_demo(cfg, db, two_tenants):
    """Every visitor is the same account there: one would see what another opened."""
    from officesentry.web import create_app

    alpha, _ = two_tenants
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
    cfg.public_demo = True
    uid = make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    recent.remember(db, uid, "licences", alpha)
    visitor = create_app(cfg).test_client()
    _html(visitor, f"/tenants/{alpha}/data/mfa")
    assert _noted(db, public_demo.USERNAME) == [(alpha, "licences")]
    assert "Recently viewed" not in _html(visitor, "/reports")
    # The browser remembers a report itself there, so the box still offers it.
    place = f"/tenants/{alpha}/data/mfa"
    assert _box(visitor, place) == {"rows": [], "places": [{"href": place, "client": "Alpha Ltd"}]}


def test_the_browsers_places_show_only_where_they_open(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "tech", role="analyst", tenants=[alpha])
    saved_views.store(db, uid, "mfa", "Gaps", "sort=mfa/name")
    login(client, "tech")
    opens = {
        f"/tenants/{alpha}": "Alpha Ltd",
        f"/tenants/{alpha}/users/u1": "Alpha Ltd",
        f"/tenants/{alpha}/data/mfa?sort=mfa/name": "Alpha Ltd",  # a saved view, not just its report
        f"/tenants/{alpha}/data/mfa.pdf": "Alpha Ltd",
        "/upcoming": "",
    }
    refused = (
        f"/tenants/{bravo}",
        f"/tenants/{bravo}/users/u1",
        f"/tenants/{bravo}/data/mfa.pdf",
        "/tenants/999",
        f"/tenants/{alpha}/data/files-and-mailboxes.pdf",
        f"/tenants/{alpha}/data/mfa",  # the portal's own list has the reports
        "/admin/users",
        "/no-such-page",
        "//evil.example/x",
        "https://evil.example/upcoming",
        "javascript:alert(1)",
        "",
    )
    found = {p["href"]: p["client"] for half in (list(opens), refused) for p in _box(client, *half)["places"]}
    assert found == opens
    assert len(_box(client, *["/upcoming"] * 50)["places"]) == 12


def test_a_report_shows_while_the_database_is_busy(admin, cfg, db, two_tenants):
    alpha, _ = two_tenants
    other = connect(cfg.db_path)
    try:
        other.execute("BEGIN IMMEDIATE")
        _html(admin, f"/tenants/{alpha}/data/mfa")
        other.execute("ROLLBACK")
    finally:
        other.close()
    assert _noted(db) == []


# -- This release's new reports ---------------------------------------------------------------------------

# Every report there was before ADDED was kept, in 2.8.0.
BEFORE = frozenset(
    """
    access-reviews admin-activity admin-units admins agents all-users apps auth-methods auto-replies autopilot
    ca-history ca-sessions cloud-pcs conditional-access copilot deleted-items devices distribution-lists domains
    file-permissions files-and-mailboxes group-membership group-structure groups guests hybrid inactive
    inbox-rules installed-apps intune-admins intune-policies legacy-auth licence-changes licence-features
    licence-rightsizing licences mail-apps mail-flow mail-protection mailbox-auditing mailbox-holds
    mailbox-permissions mailbox-size mailbox-trend mailboxes message-revisions mfa mobile-devices onedrive
    phishing-training pim-activations quarantine risk-detections risky-users secure-score security-alerts
    service-health shared-files shared-mailboxes sharepoint sharepoint-storage sign-ins site-access
    site-permissions subscriptions teams tenant-settings trusted-access unused-apps usage
    """.split()
)


def test_every_new_report_is_listed_under_its_release():
    listed = {k for keys in library.ADDED.values() for k in keys}
    unlisted = set(data_reports.REPORTS) - BEFORE - listed
    assert not unlisted, f"add to library.ADDED, under the release they're for: {sorted(unlisted)}"


def test_new_reports_are_a_job_of_their_own(admin, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(library, "__version__", "2.10.3")
    page = _html(admin, "/reports")
    assert "New in 2.10" in page and page.index("New in 2.10") < page.index("Has a leaver lost all access?")
    page = _html(admin, f"/reports?tenant={alpha}&use=new")
    assert "The reports version 2.10 added." in page
    assert f'href="/tenants/{alpha}/data/laptop-protection"' in page
    assert f'href="/tenants/{alpha}/data/mfa"' not in page
    monkeypatch.setattr(library, "__version__", "2.99.0")  # a release that added none
    assert "New in" not in _html(admin, "/reports?use=new")


@pytest.mark.parametrize(
    ("typed", "key"),
    [
        ("retirements", "microsoft-deadlines"),
        ("what is ending", "microsoft-deadlines"),
        ("safe links", "email-threats"),
        ("phishing stopped", "email-threats"),
        ("antivirus", "laptop-protection"),
        ("malware on laptops", "laptop-protection"),
        ("old pcs", "laptop-replacement"),
        ("warranty", "laptop-replacement"),
        ("windows 11", "laptop-replacement"),
        ("knowbe4", "phishing-training"),
        ("impossible travel", "risk-detections"),
        ("cloud pcs", "cloud-pcs"),
        ("new starters", "all-users"),
    ],
)
def test_the_words_people_type_find_the_newer_reports(admin, typed, key):
    hrefs = [r["href"] for r in admin.get("/jump", query_string={"q": typed}).get_json()["rows"]]
    assert f"/across/{key}" in hrefs[:3], hrefs


def test_linking_words_dont_have_to_match(admin, two_tenants):
    alpha, _ = two_tenants
    rows = admin.get("/jump", query_string={"q": "mfa for alpha"}).get_json()["rows"]
    assert rows[0]["href"] == f"/tenants/{alpha}/data/mfa"
    assert jump.tokens_of("mfa for alpha") == ["mfa", "alpha"]
    assert jump.tokens_of("alpha on") == ["alpha", "on"]  # on the way to OneDrive
