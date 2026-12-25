"""The page a client reads before approving Office Sentry: one plain page for whoever decides, first in the consent pack
and, without signing in, on a signed address of its own (``web/onboarding.page``)."""

import html
import re
from datetime import datetime, timedelta

import pytest

from officesentry import client_settings, gate, lifecycle, onboarding, retention, secret_tokens, store
from officesentry.web import onboarding as pages
from tests.conftest import login, make_user

QUESTIONS = [
    "What is it?",
    "What can it see?",
    "What can't it do?",
    "What should I know before I say yes?",
    "Where is the information kept?",
    "Who sees it?",
    "How do I switch it off?",
    "What do I do now?",
    "Who do I ring?",
]
TWO_MINUTES = 460  # words, at about 230 a minute


@pytest.fixture
def staff(client, db):
    make_user(db, "root", role="admin", all_tenants=True)
    login(client, "root")
    return client


def _path(staff, tenant_id: int) -> str:
    """The page's address, as the message to the client has it."""
    found = re.search(r"https?://[^/\s]+(/approval/\S+)", staff.get(f"/admin/onboarding/{tenant_id}").text)
    return html.unescape(found[1])


def _words(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def _first(page: str) -> str:
    """What whoever decides reads: everything before the part for their IT person."""
    return page[page.index('<div class="plain-page">') : page.rindex("<", 0, page.index('class="it-part"'))]


def _set(db, **values):
    for key, value in values.items():
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def test_the_first_page_answers_what_an_owner_asks(app, staff, two_tenants):
    page = app.test_client().get(_path(staff, two_tenants[0])).text
    first = _first(page)
    assert [html.unescape(q) for q in re.findall(r"<h[23]>(.*?)</h[23]>", first)] == QUESTIONS
    assert len(_words(first).split()) <= TWO_MINUTES
    # Microsoft's names for things belong to the part behind it, which has every one of them.
    assert not re.search(r"\.Read|Entra|Graph|tenant|consent|Global Reader|certificate", _words(first))
    behind = page[page.index('class="it-part"') :]
    assert all(
        html.escape(words) in behind or words in html.unescape(behind) for words in onboarding.CLIENT_WORDS.values()
    )


def test_it_says_what_the_permissions_would_allow_and_what_one_key_opens(app, staff, two_tenants):
    first = _words(_first(app.test_client().get(_path(staff, two_tenants[0])).text))
    assert "would also allow opening them" in first and "built never to open either" in first
    assert "one key for all its clients" in first and "could open your files" in first


def test_a_portal_closed_to_the_client_sends_them_to_the_pdf(staff, two_tenants, monkeypatch, cfg):
    """docs/deploy/private.md: with the approval pages let through, the link stays; with nothing let through, it goes."""
    url = f"/admin/onboarding/{two_tenants[0]}"
    for setting, linked in (("internet", True), ("approvals", True), ("private", False)):
        monkeypatch.setattr(cfg, "reach", setting)
        page = html.unescape(staff.get(url).text)
        message = page[page.index('id="email-body">') : page.index("</textarea>")]
        assert ("/approval/" in message) is linked and "\n\n\n" not in message, setting
        assert ("first page of the attached PDF" in message) is not linked
        assert "See the page they read" in page  # still there for whoever is about to send it


def test_the_pack_opens_with_the_same_page(app, staff, two_tenants, monkeypatch):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)
    web = _words(_first(app.test_client().get(_path(staff, two_tenants[0])).text))
    pack = _words(_first(staff.get(f"/admin/onboarding/{two_tenants[0]}/pack.pdf").text))
    assert pack == web.replace("the steps are below", "the steps are on the next page")


def test_it_fits_one_sheet_with_long_names(staff, db, two_tenants, monkeypatch):
    from officesentry.reports import export

    if not export.pdf_available():
        pytest.skip("needs WeasyPrint")
    import weasyprint

    alpha = two_tenants[0]
    db.execute(
        "UPDATE tenants SET name = 'Marlborough and Kensington Independent Schools Partnership Trust' WHERE id = ?",
        (alpha,),
    )
    _set(
        db,
        brand_name="Harbour Information Technology Services Limited",
        brand_support_name="Harbour Information Technology service desk",
        brand_support_phone="+44 (0)1234 567890",
        brand_support_email="servicedesk@harbour-information-technology.example",
    )
    drawn = {}

    def draw(page, base):
        drawn["pages"] = weasyprint.HTML(string=page, base_url=base).render().pages
        return b"%PDF"

    monkeypatch.setattr(export, "to_pdf", draw)
    assert staff.get(f"/admin/onboarding/{alpha}/pack.pdf").status_code == 200
    # The part for their IT person starts on the second sheet, so everything before it fitted on the first.
    where = [n for n, page in enumerate(drawn["pages"], 1) if "it-part" in page.anchors]
    assert where[0] == 2


def test_who_to_ring(app, staff, db, two_tenants):
    alpha, bravo = two_tenants
    path, other = _path(staff, alpha), _path(staff, bravo)

    def ring(where):
        return _words(_first(app.test_client().get(where).text)).split("Who do I ring?")[1].strip()

    assert ring(path) == "The person who sent you this"
    assert "nobody for the client to ring" in staff.get(f"/admin/onboarding/{alpha}").text
    _set(db, brand_name="Harbour IT", brand_contact="harbourit.example")
    assert ring(path) == "Harbour IT · harbourit.example"
    assert "nobody for the client to ring" not in staff.get(f"/admin/onboarding/{alpha}").text
    _set(db, brand_support_name="Service desk", brand_support_phone="01234 567890")
    assert ring(path) == "Service desk · 01234 567890"
    assert 'href="tel:01234567890"' in app.test_client().get(path).text
    # A client with a contact of its own sees that one, and no other client does.
    contact = '{"name": "Priya", "email": "", "phone": "0999"}'
    client_settings.save(db, alpha, client_settings.SUPPORT_KEY, contact, "root")
    assert ring(path) == "Priya · 0999" and ring(other) == "Service desk · 01234 567890"


def test_how_long_is_what_the_settings_say(app, cfg, staff, db, two_tenants):
    path = _path(staff, two_tenants[0])
    said = _words(app.test_client().get(path).text)
    assert "Every sign-in is kept for 180 days, monthly copies of what it reads for 12 months" in said
    assert "changes to accounts and settings for 7 years" in said
    _set(db, **{"retention.history_signin_days": "90", "retention.history_audit_years": "forever"})
    policy = retention.load(db, cfg, two_tenants[0])
    assert (policy.history_signin_days, policy.history_audit_years) == (90, None)
    said = _words(app.test_client().get(path).text)
    assert "Every sign-in is kept for 90 days" in said and "changes to accounts and settings forever" in said


def test_each_address_opens_one_client_and_nothing_of_the_portal(app, staff, db, two_tenants):
    alpha, bravo = two_tenants
    path = _path(staff, alpha)
    stranger = app.test_client()
    page = stranger.get(path)
    assert page.status_code == 200 and "Alpha Ltd" in page.text and "Bravo" not in page.text
    links = re.findall(r'(?:href|src|action)="([^"]+)"', page.text)
    assert not [
        h for h in links if not h.startswith(("#", "https://", "mailto:", "tel:", "data:", "/static/", "/brand.css"))
    ]
    assert "<script" not in page.text and "<form" not in page.text and "root" not in page.text
    # The same for everyone, signed in or not, and no cookie.
    assert staff.get(path).data == page.data and "Set-Cookie" not in page.headers
    assert page.headers["Referrer-Policy"] == "no-referrer" and page.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert page.headers["Cache-Control"] == "no-store"
    assert stranger.post(path).status_code == 405


def test_an_address_that_isnt_ours_opens_nothing(app, staff, db, two_tenants):
    alpha, bravo = two_tenants
    path = _path(staff, alpha)
    signed = path.rsplit("/", 1)[1]
    signature = signed.split(".", 1)[1]
    last = signed.split(".", 1)[0].split("-")[1]
    state = re.search(r"state=([\w.%-]+)", staff.get(f"/admin/onboarding/{alpha}").text)[1]
    stranger = app.test_client()
    tries = [
        f"/approval/{bravo}-{last}.{signature}",  # another client's number
        f"/approval/{alpha}-{int(last) + 10000}.{signature}",  # a later last day
        f"/approval/{alpha}.{signature}",
        f"/approval/{alpha}-{last}",
        f"/approval/{alpha}-{last}.",
        path[:-1],
        path + "x",
        f"/approval/{state}",  # the consent link's own state
        f"/approval/{'9' * 40}-{last}.{signature}",
        f"/approval/\u0661-{last}.{signature}",
        "/approval/x",
    ]
    answers = [stranger.get(url) for url in tries]
    assert {a.status_code for a in answers} == {404}
    said = {re.sub(r'nonce="[^"]+"', "", a.text) for a in answers}
    assert len(said) == 1 and "work" in said.pop()
    # Nor is a page's address ever taken for the state Microsoft brings back.
    back = stranger.get(f"/consent/callback?admin_consent=True&state={path.rsplit('/', 1)[1]}")
    assert "Thank you" not in back.text
    assert db.execute("SELECT COUNT(*) FROM onboarding WHERE approved_at IS NOT NULL").fetchone()[0] == 0


def test_it_stops_after_its_last_day(app, staff, two_tenants, monkeypatch):
    path = _path(staff, two_tenants[0])
    real = datetime

    def on(days):
        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + timedelta(days=days)

        monkeypatch.setattr(pages, "datetime", Clock)
        return app.test_client().get(path).status_code

    assert [on(0), on(pages.PAGE_DAYS), on(pages.PAGE_DAYS + 1)] == [200, 200, 404]


def test_no_log_or_support_package_has_its_address(staff, two_tenants):
    path = _path(staff, two_tenants[0])
    assert secret_tokens.redact(f"GET {path} HTTP/1.1") == "GET /approval/[address removed] HTTP/1.1"


def test_it_stops_with_the_client(app, staff, db, two_tenants):
    alpha, bravo = two_tenants
    path, other = _path(staff, alpha), _path(staff, bravo)
    stranger = app.test_client()
    lifecycle.archive(db, store.get_tenant(db, alpha), "root")
    assert stranger.get(path).status_code == 404 and stranger.get(other).status_code == 200
    # A later client that's given the same number has an address of its own.
    db.execute("UPDATE tenants SET created_at = '2020-01-01T00:00:00Z' WHERE id = ?", (bravo,))
    assert stranger.get(other).status_code == 404


def test_its_closed_while_locked_down_and_on_the_public_demo(app, cfg, staff, db, two_tenants, monkeypatch):
    path = _path(staff, two_tenants[0])
    monkeypatch.setattr("officesentry.web.public_demo.active", lambda conn: True)
    assert app.test_client().get(path).status_code == 404
    monkeypatch.undo()
    assert app.test_client().get(path).status_code == 200
    staff.post("/admin/trouble/lock")
    assert gate.closed(cfg.data_dir)
    shut = app.test_client().get(path)
    assert shut.status_code == 503 and "Alpha Ltd" not in shut.text


def test_the_mail_merge_has_it_too(staff, db, two_tenants):
    alpha = two_tenants[0]
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (alpha,))
    path = _path(staff, alpha)
    rows = staff.get("/admin/onboarding/export.csv").text.splitlines()
    assert rows[0].rstrip().endswith("Page to read first") and path in rows[1]
