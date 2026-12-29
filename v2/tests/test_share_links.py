"""Links for auditors (share_links.py, web/share.py): one frozen evidence pack, opened without an account."""

import io
import re
import sys
import zipfile
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import client_portal, client_settings, lifecycle, retention, roles, secret_tokens, share_links, store
from officesentry.reports import export
from officesentry.reports.evidence_answers import QUESTIONS
from officesentry.times import ISO
from tests.conftest import login, make_user
from tests.seed import seed_tenant

SCHEME = "cyber-essentials"
HAS_PDF = export.pdf_available()


@pytest.fixture
def shared(client, db, two_tenants):
    """An admin signed in, the feature on, and Alpha with data."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    share_links.switch(db, True, "admin")
    return alpha, bravo


@pytest.fixture(autouse=True)
def _no_pdf(monkeypatch):
    """Drawing the PDF takes seconds, so only the test that reads it does."""
    monkeypatch.setattr(export, "pdf_available", lambda: False)


def make(client, tenant: int, name: str = "Northgate Insurance", days=14, scheme: str = SCHEME) -> str:
    """Share a pack as the signed-in person: the link's path."""
    page = client.post(f"/tenants/{tenant}/evidence/{scheme}/share", data={"name": name, "days": days})
    assert page.status_code == 200, page.status_code
    [path] = re.findall(r'value="https?://[^/"]+(/shared/os_link_[\w-]{43}/)"', page.text)
    return path


def test_a_stranger_opens_the_pack_and_its_downloads(app, client, db, shared):
    alpha, _ = shared
    path, stranger = make(client, alpha), app.test_client()
    page = stranger.get(path)
    assert page.status_code == 200 and page.mimetype == "text/html"
    assert "Alpha Ltd" in page.text and "Shared with <strong>Northgate Insurance</strong> until" in page.text
    for ext in ("docx", "xlsx", "csv", "txt"):
        assert f'href="pack.{ext}"' in page.text
        got = stranger.get(f"{path}pack.{ext}")
        assert got.status_code == 200 and "attachment" in got.headers["Content-Disposition"], ext
    assert zipfile.is_zipfile(io.BytesIO(stranger.get(f"{path}pack.docx").data))
    assert stranger.get(f"{path}pack.exe").status_code == 404
    # Exactly the files kept in the report history.
    kept = db.execute("SELECT data FROM issued_reports WHERE filename LIKE '%.csv'").fetchone()["data"]
    assert stranger.get(f"{path}pack.csv").data == bytes(kept)


def test_the_page_has_no_way_into_the_portal(app, client, shared):
    alpha, _ = shared
    page = app.test_client().get(make(client, alpha)).text
    links = re.findall(r'(?:href|src|action)="([^"]+)"', page)
    inside = [h for h in links if not h.startswith(("#", "https://", "data:", "pack.", "/static/", "/brand.css"))]
    assert not inside, inside
    assert "os_link_" not in page and "<script" not in page and "<form" not in page


def test_everyone_gets_the_same_page_and_no_cookie(app, client, db, shared):
    alpha, _ = shared
    path = make(client, alpha)
    make_user(db, "jo", role="client", tenants=[alpha])
    as_client = app.test_client()
    login(as_client, "jo")
    answers = [c.get(path) for c in (app.test_client(), client, as_client)]
    assert len({a.data for a in answers}) == 1
    closed = client.get("/shared/nope/")
    assert closed.status_code == 404 and "Sign out" not in closed.text and "admin" not in closed.text
    assert not any("Set-Cookie" in a.headers for a in (*answers, closed))


def test_headers_keep_the_address_to_itself(app, client, shared):
    alpha, _ = shared
    path = make(client, alpha)
    for url in (path, f"{path}pack.csv", "/shared/nope/", path.rstrip("/")):
        headers = app.test_client().get(url).headers
        assert headers["Referrer-Policy"] == "no-referrer", url
        assert headers["X-Robots-Tag"] == "noindex, nofollow", url
        assert headers["Cache-Control"] == "no-store", url


def test_the_secret_is_shown_once_and_stored_nowhere(app, client, db, shared):
    alpha, _ = shared
    path = make(client, alpha)
    secret = path.split("/")[2]
    app.test_client().get(path)
    for table in ("share_links", "share_link_files", "share_refusals", "audit_log", "settings", "issued_reports"):
        assert secret not in str([tuple(r) for r in db.execute(f"SELECT * FROM {table}")]), table
    for url in (f"/tenants/{alpha}/evidence/{SCHEME}/share", "/admin/auditor-links", "/admin/activity"):
        page = client.get(url)
        assert page.status_code == 200 and secret not in page.text, url
    row = db.execute("SELECT * FROM share_links").fetchone()
    assert row["token_hash"] == secret_tokens.digest(secret) and row["hint"] == secret[-4:]


def test_refreshing_after_making_a_link_doesnt_make_another(client, db, shared):
    alpha, _ = shared
    url = f"/tenants/{alpha}/evidence/{SCHEME}/share"
    drawn = re.search(r'name="newest" value="(\d+)"', client.get(url).text).group(1)
    form = {"name": "Sam at the insurer", "days": "30", "newest": drawn}
    assert client.post(url, data=form).status_code == 200
    again = client.post(url, data=form, follow_redirects=True)
    assert "already made this link for Sam at the insurer" in again.text
    assert db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0] == 1
    # From a fresh form it is a second link on purpose.
    form["newest"] = re.search(r'name="newest" value="(\d+)"', client.get(url).text).group(1)
    assert client.post(url, data=form).status_code == 200
    assert db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0] == 2


def test_what_was_shared_never_changes(app, client, db, shared):
    alpha, _ = shared
    path, stranger = make(client, alpha), app.test_client()
    before = {url: stranger.get(path + url).data for url in ("", "pack.csv", "pack.txt", "pack.docx")}
    db.execute("UPDATE tenants SET name = 'Renamed Ltd' WHERE id = ?", (alpha,))
    db.execute("DELETE FROM objects")
    assert "Renamed Ltd" in client.get(f"/tenants/{alpha}/evidence/{SCHEME}").text
    assert before == {url: stranger.get(path + url).data for url in before}


def test_the_pack_leaves_out_what_only_staff_see(app, client, db, shared):
    alpha, _ = shared
    for q in QUESTIONS:  # every suggestion replaced, by an answer given when the data said something else
        db.execute(
            "INSERT INTO evidence_answer_overrides (tenant_id, question_key, answer, note, suggested, set_by, set_at)"
            " VALUES (?, ?, 'Partly', 'Agreed wording', ?, 'admin', '2026-01-01T00:00:00Z')",
            (alpha, q.key, "No"),
        )
    db.execute(
        "INSERT INTO finding_notes (tenant_id, rule_key, body, visibility, created_at)"
        " VALUES (?, 'admin_mfa', 'Internal remark', 'staff', '2026-01-01T00:00:00Z')",
        (alpha,),
    )
    # The staff page has them, or their absence below would prove nothing.
    assert "Suggested from the data" in client.get(f"/tenants/{alpha}/evidence/{SCHEME}").text
    path = make(client, alpha)
    for url in ("", "pack.csv", "pack.txt"):
        text = app.test_client().get(path + url).get_data(as_text=True)
        assert "Agreed wording" in text, url
        for hint in ("Suggested from the data", "Data changed", "the suggestion was", "Internal remark"):
            assert hint not in text, (url, hint)


def test_ended_unknown_and_malformed_links_get_one_answer(app, client, db, shared):
    alpha, _ = shared
    expired = make(client, alpha, days=30)
    db.execute("UPDATE share_links SET expires_at = '2020-01-01T00:00:00Z'")
    revoked = make(client, alpha)
    link = share_links.for_tenant(db, alpha)[0]
    revoke = f"/tenants/{alpha}/evidence-links/{link.id}/revoke"
    assert client.post(revoke).status_code == 302
    assert client.post(revoke).status_code == 404  # only once
    unknown = f"/shared/{secret_tokens.issue('link').secret}/"
    other_kind = f"/shared/{secret_tokens.issue('api').secret}/"
    urls = (expired, revoked, f"{revoked}pack.csv", unknown, other_kind, "/shared/x/")
    answers = [app.test_client().get(u) for u in urls]
    assert {a.status_code for a in answers} == {404}
    assert len({re.sub(r'nonce="[^"]+"', "", a.text) for a in answers}) == 1


@pytest.mark.parametrize(
    "ending", ["disabled", "deleted", "made a client", "not granted", "no export", "archived", "client deleted", "off"]
)
def test_a_link_works_only_while_its_maker_could_make_it(app, client, db, shared, ending):
    alpha, bravo = shared
    uid = make_user(db, "sam", role="analyst", tenants=[alpha, bravo])
    sam, stranger = app.test_client(), app.test_client()
    login(sam, "sam")
    path = make(sam, alpha)
    assert stranger.get(path).status_code == 200
    if ending == "disabled":
        db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    elif ending == "deleted":
        db.execute("DELETE FROM users WHERE id = ?", (uid,))
    elif ending == "made a client":
        client_role = roles.by_key(db, "client_viewer")
        db.execute("UPDATE users SET role = 'client', role_id = ? WHERE id = ?", (client_role.id, uid))
    elif ending == "not granted":
        db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id = ?", (uid, alpha))
    elif ending == "no export":
        user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        roles.set_overrides(db, "admin", user, [roles.Override("export", alpha, False)])
    elif ending == "archived":
        lifecycle.archive(db, store.get_tenant(db, alpha), "admin")
    elif ending == "client deleted":
        db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    else:
        share_links.switch(db, False, "admin")
    assert stranger.get(path).status_code == 404
    assert stranger.get(f"{path}pack.csv").status_code == 404


def test_thirty_days_is_the_most(client, db, shared):
    alpha, _ = shared
    url = f"/tenants/{alpha}/evidence/{SCHEME}/share"
    for days in (90, 31, 0, -5, "x", ""):
        assert client.post(url, data={"name": "Auditor", "days": days}).status_code == 302, days
    for name in ("", "   ", "x" * 81, "\u202e\x00"):
        assert client.post(url, data={"name": name, "days": 7}).status_code == 302, name
    user = db.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
    late = (datetime.now(UTC) + timedelta(days=31)).strftime(ISO)
    with pytest.raises(share_links.ShareError):
        share_links.create(db, user, alpha, SCHEME, "Cyber Essentials", "Auditor", late, "<p>", {})
    assert not share_links.for_tenant(db, alpha)
    make(client, alpha, days=30)
    [link] = share_links.for_tenant(db, alpha)
    assert datetime.fromisoformat(link.expires_at) <= datetime.now(UTC) + timedelta(days=30)


def test_who_can_make_one(app, client, db, shared):
    alpha, bravo = shared
    url, pack = f"/tenants/{alpha}/evidence/{SCHEME}/share", f"/tenants/{alpha}/evidence/{SCHEME}"
    form = {"name": "Auditor", "days": 7}
    make_user(db, "jo", role="client", tenants=[alpha])
    make_user(db, "sam", role="analyst", tenants=[bravo])
    kim = make_user(db, "kim", role="analyst", tenants=[alpha])
    user = db.execute("SELECT * FROM users WHERE id = ?", (kim,)).fetchone()
    roles.set_overrides(db, "admin", user, [roles.Override("export", alpha, False)])
    for who, code in (("jo", 403), ("sam", 404), ("kim", 403)):
        c = app.test_client()
        login(c, who)
        assert c.get(url).status_code == code and c.post(url, data=form).status_code == code, who
        assert "Share with an auditor" not in c.get(pack).text, who
    assert "Share with an auditor" in client.get(pack).text
    share_links.switch(db, False, "admin")
    assert client.post(url, data=form).status_code == 404 and client.get(url).status_code == 404
    assert "Share with an auditor" not in client.get(pack).text
    assert not share_links.for_tenant(db, alpha)


def test_a_name_is_only_text(app, client, shared):
    alpha, _ = shared
    page = app.test_client().get(make(client, alpha, name="<script>alert(1)</script> & Co")).text
    assert "<script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; Co" in page


def test_guessing_is_refused_for_a_while(app, client, db, shared):
    alpha, _ = shared
    path, guesser = make(client, alpha), app.test_client()
    for _ in range(share_links.REFUSALS_ALLOWED):
        assert guesser.get(f"/shared/{secret_tokens.issue('link').secret}/").status_code == 404
    wrong = f"/shared/{secret_tokens.issue('link').secret}/"
    refused = guesser.get(wrong)
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0
    assert guesser.get(path).status_code == 200  # other people behind the same address still open theirs
    assert guesser.get(wrong, environ_base={"REMOTE_ADDR": "198.51.100.7"}).status_code == 404
    refusals = "SELECT detail FROM audit_log WHERE action = 'share_link_refused' AND ip = '127.0.0.1'"
    [row] = db.execute(refusals).fetchall()
    assert row["detail"] == f"{share_links.REFUSALS_ALLOWED} attempts"
    later = datetime.now(UTC) + share_links.REFUSAL_WINDOW + timedelta(seconds=1)
    assert share_links.refused_for(db, "127.0.0.1", later) is None


def test_opens_are_counted_by_link_and_address(app, client, db, shared):
    alpha, _ = shared
    first, second = make(client, alpha), make(client, alpha, name="Someone else")
    stranger = app.test_client()
    for url in (first, f"{first}pack.csv", second):
        stranger.get(url)
    stranger.get(first, environ_base={"REMOTE_ADDR": "198.51.100.7"})
    rows = db.execute("SELECT tenant_id, detail, ip FROM audit_log WHERE action = 'share_link_opened' ORDER BY id")
    assert [tuple(r) for r in rows.fetchall()] == [
        (alpha, "2 opens of link #1 (Northgate Insurance), last csv", "127.0.0.1"),
        (alpha, "1 open of link #2 (Someone else), last the page", "127.0.0.1"),
        (alpha, "1 open of link #1 (Northgate Insurance), last the page", "198.51.100.7"),
    ]
    assert {link.id: link.opens for link in share_links.for_tenant(db, alpha)} == {1: 3, 2: 1}
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'share_link_created'").fetchone()[0] == 2


def test_a_client_sees_a_shared_pack_only_when_its_portal_shows_the_scheme(app, client, db, shared):
    alpha, _ = shared
    make(client, alpha)
    make_user(db, "jo", role="client", tenants=[alpha])
    jo = app.test_client()
    login(jo, "jo")
    file_id = db.execute("SELECT id FROM issued_reports WHERE filename LIKE '%.csv'").fetchone()[0]
    history = f"/tenants/{alpha}/report-history"
    file = f"{history}/{file_id}"

    def show(scheme):
        choice = client_portal.Choice(client_portal.PAGE_KEYS, None, frozenset({scheme}))
        client_portal.save(db, choice, "admin", alpha)

    show(SCHEME)
    assert "Shared with a link" in jo.get(history).text and jo.get(file).status_code == 200
    assert "Northgate" not in jo.get(history).text  # who it went to is the team's to know
    show("insurance")
    assert "Shared with a link" not in jo.get(history).text and jo.get(file).status_code == 404
    assert "Shared with a link" not in jo.get(f"/tenants/{alpha}").text
    assert "Northgate" in client.get(history).text and client.get(file).status_code == 200


def test_ended_links_go_and_their_files_stay(app, client, db, cfg, shared):
    alpha, _ = shared
    make(client, alpha)
    retention.apply(db, cfg)
    assert len(share_links.for_tenant(db, alpha)) == 1
    share_links.prune(db, datetime.now(UTC) + timedelta(days=14 + share_links.KEEP_DAYS + 1))
    assert not share_links.for_tenant(db, alpha)
    assert not db.execute("SELECT 1 FROM share_link_files").fetchone()
    assert db.execute("SELECT COUNT(*) FROM issued_reports").fetchone()[0] == 4


def test_the_settings_page_lists_and_switches(client, db, shared):
    alpha, _ = shared
    make(client, alpha)
    page = client.get("/admin/auditor-links").text
    assert "Auditor links are on" in page and "Northgate Insurance" in page and "Alpha Ltd" in page
    client.post("/admin/auditor-links", data={"enabled": "off"})
    assert not share_links.enabled(db)
    # Links can still be revoked while the feature is off.
    [link] = share_links.for_tenant(db, alpha)
    done = client.post(f"/tenants/{alpha}/evidence-links/{link.id}/revoke", data={"from": "settings"})
    assert done.headers["Location"].endswith("/admin/auditor-links")
    assert share_links.for_tenant(db, alpha)[0].state() == "revoked"


@pytest.mark.skipif(not HAS_PDF, reason="WeasyPrint isn't installed")
def test_the_pdf_comes_first(app, client, shared, monkeypatch):
    monkeypatch.setattr(export, "pdf_available", lambda: True)
    alpha, _ = shared
    path, stranger = make(client, alpha), app.test_client()
    page = stranger.get(path).text
    assert page.index('href="pack.pdf"') < page.index('href="pack.docx"')
    got = stranger.get(f"{path}pack.pdf")
    assert got.data.startswith(b"%PDF") and got.mimetype == "application/pdf"


@pytest.mark.skipif(sys.platform == "win32", reason="gunicorn doesn't run on Windows")
def test_the_access_log_never_has_the_secret(monkeypatch):
    from officesentry.access_log import Logger

    path = f"/shared/{secret_tokens.issue('link').secret}/"
    monkeypatch.setattr("gunicorn.glogging.Logger.atoms", lambda *_: {"U": path, "r": f"GET {path}", "D": 5})
    atoms = object.__new__(Logger).atoms(None, None, None, None)
    assert atoms == {"U": "/shared/[os_link removed]/", "r": "GET /shared/[os_link removed]/", "D": 5}


def test_a_client_cant_open_the_auditors_copy_while_its_own_leaves_something_out(app, client, db, shared):
    alpha, _ = shared
    make_user(db, "jo", role="client", tenants=[alpha])
    jo = app.test_client()
    login(jo, "jo")
    share, history = f"/tenants/{alpha}/evidence/{SCHEME}/share", f"/tenants/{alpha}/report-history"

    def reports(shown):
        client_portal.save(db, client_portal.Choice(client_portal.PAGE_KEYS, shown, None), "admin", alpha)

    reports(None)
    assert "An auditor gets the full pack" not in client.get(share).text
    make(client, alpha)
    file = f"{history}/" + str(db.execute("SELECT id FROM issued_reports WHERE filename LIKE '%.csv'").fetchone()[0])
    assert jo.get(file).status_code == 200
    reports(frozenset())
    assert "An auditor gets the full pack" in client.get(share).text
    assert jo.get(file).status_code == 404 and "Shared with a link" not in jo.get(history).text
    assert "Shared with a link" not in jo.get(f"/tenants/{alpha}").text
    assert client.get(file).status_code == 200


def test_a_client_left_out_has_no_links_and_the_others_carry_on(app, client, db, shared):
    alpha, bravo = shared
    seed_tenant(db, bravo)
    stops, works = make(client, alpha), make(client, bravo)
    page = f"/tenants/{alpha}/overrides"
    client.post(page, data={"key": client_settings.SHARE_KEY, "action": "save", "value": "off"})
    stranger = app.test_client()
    assert stranger.get(stops).status_code == stranger.get(f"{stops}pack.csv").status_code == 404
    assert stranger.get(works).status_code == 200
    share = f"/tenants/{alpha}/evidence/{SCHEME}/share"
    assert client.get(share).status_code == client.post(share, data={"name": "x", "days": 5}).status_code == 404
    assert "Auditor links are off for this client" in client.get("/admin/auditor-links").text
    client.post(page, data={"key": client_settings.SHARE_KEY, "action": "clear"})
    assert stranger.get(stops).status_code == 200
