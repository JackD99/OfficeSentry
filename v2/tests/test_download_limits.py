"""How much one person can download in an hour: counted before the file is made, asked for the password past so many
clients, stopped past so many files, and no file sent that isn't counted."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import download_limits as dl
from officesentry import portal_alerts, store
from officesentry.api import tokens
from officesentry.db import audit, connect
from officesentry.web import download_limits as web
from tests.conftest import PASSWORD, login, make_user
from tests.test_confirm_first import _app
from tests.test_isolation_walk import _form, _url, world  # noqa: F401

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)


def _user(db, name="alex", **kw):
    make_user(db, name, **kw)
    return db.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _held(db, user_id) -> int:
    return db.execute("SELECT COALESCE(SUM(files), 0) FROM download_claims WHERE user_id = ?", (user_id,)).fetchone()[0]


def _fill(db, user_id, files, at=None, tenant_id=None):
    at = at or datetime.now(UTC)
    db.executemany(
        "INSERT INTO download_claims (user_id, tenant_id, files, at) VALUES (?, ?, 1, ?)",
        [(user_id, tenant_id, dl._exact(at))] * files,
    )


def _clients(db, connection_id, n) -> list[int]:
    made = [store.create_tenant(db, f"Client {i:03}", f"c{i}.onmicrosoft.com", connection_id) for i in range(n)]
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    return made


# -- Counting ------------------------------------------------------------------------------------------------------


def test_sixty_at_once_at_290_of_300_lets_ten_through(cfg, db):
    user = _user(db)
    _fill(db, user, 290)
    got, start = [], threading.Barrier(60)

    def one():
        conn = connect(cfg.db_path)
        try:
            start.wait()
            got.append(dl.claim(conn, user, datetime.now(UTC), 300).id)
        finally:
            conn.close()

    threads = [threading.Thread(target=one) for _ in range(60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 60 and sum(g is not None for g in got) == 10
    assert _held(db, user) == 300


def test_each_person_has_their_own_count_and_it_passes(db):
    alex, sam = _user(db), _user(db, "sam")
    _fill(db, alex, 300, NOW)
    assert dl.claim(db, alex, NOW, 300).id is None
    assert dl.claim(db, sam, NOW, 300).id
    assert dl.claim(db, alex, NOW + timedelta(minutes=59), 300).id is None
    assert dl.claim(db, alex, NOW + timedelta(minutes=61), 300).id


def test_a_file_about_several_clients_counts_as_ten(db):
    user = _user(db)
    _fill(db, user, 291, NOW)
    assert dl.claim(db, user, NOW, 300, covers=3).id is None
    assert dl.claim(db, user, NOW, 300).id
    assert dl.free_at(db, user, NOW, 300, dl.ACROSS) == NOW + dl.HOUR


def test_which_changes_let_people_take_more():
    old = dl.Limits(25, 300)
    assert dl.looser(old, dl.Limits(50, 300)) and dl.looser(old, dl.Limits(0, 300))
    assert dl.looser(old, dl.Limits(10, 600)) and dl.looser(old, dl.Limits(25, 0))
    assert not dl.looser(old, dl.Limits(10, 100)) and not dl.looser(old, old)
    assert not dl.looser(dl.Limits(0, 0), old)


# -- Every way a file leaves ------------------------------------------------------------------------------------------


@pytest.mark.timeout(300)  # some 340 addresses, twice: 47 s on a fast machine, and over the usual 120 on a slow one
def test_every_file_is_counted_or_says_why_not(app, client, db, world):  # noqa: F811
    """Opens every address there is, twice: with room to spare, when each file sent must have been counted; and past
    the limit, when none may be sent. One left out is in ``UNCOUNTED``, with its reason."""
    _alpha, bravo, ids = world
    make_user(db, "boss")
    login(client, "boss")
    user = db.execute("SELECT id FROM users WHERE username = 'boss'").fetchone()[0]
    values = {**ids, "tenant_id": bravo}
    skip = {"static", "auth.logout", "downloads.ask", "downloads.ready"}
    rules = [r for r in app.url_map.iter_rules() if r.endpoint not in skip and not r.rule.startswith(("/api/", "/mcp"))]
    sent, missed = set(), []

    def walk():
        for rule in rules:
            try:
                url = _url(rule, values)
            except KeyError:
                continue
            for method in sorted(rule.methods & {"GET", "POST"}):
                if method == "POST" and rule.endpoint not in ("support.package", "trouble.sheet"):
                    continue  # the others change things: ``late`` covers a file from one of them
                resp = client.open(url, method=method, data=_form(rule, values) if method == "POST" else None)
                yield rule, url, web._is_file(resp)

    for rule, url, is_file in walk():
        counted = _held(db, user)
        db.execute("DELETE FROM download_claims")
        if is_file and rule.endpoint not in web.UNCOUNTED:
            sent.add(rule.endpoint)
            if not counted:
                missed.append(url)
        elif counted:
            missed.append(f"{url} (counted, and sent nothing)")
    assert not missed
    assert len(sent) > 30 and {"reports.tenant_report_pdf", "across.rollup_download"} <= sent
    _fill(db, user, 300)
    past = {rule.endpoint for rule, _url_, is_file in walk() if is_file}
    assert past <= set(web.UNCOUNTED)


def test_the_uncounted_ones_exist(app):
    assert {*web.UNCOUNTED, *web.PAGES, *web.ONE_CLIENT} <= set(app.view_functions)


# -- Asking, and stopping ---------------------------------------------------------------------------------------------


@pytest.fixture
def asking(cfg, db, connection_id):
    """Someone at a browser, with the real confirmation on, and thirty clients."""
    portal = _app(cfg, require_mfa="off")
    ids = _clients(db, connection_id, 30)
    _user(db)
    c = portal.test_client()
    login(c, "alex")
    return c, ids


def _get(c, tenant_id):
    return c.get(f"/tenants/{tenant_id}/findings.csv")


def test_past_25_clients_it_asks_once_then_goes_on_to_the_file(asking, db):
    c, ids = asking
    assert {_get(c, t).status_code for t in ids[:25]} == {200}
    assert _get(c, ids[3]).status_code == 200  # one of the same clients again
    asked = _get(c, ids[25])
    assert asked.status_code == 302 and "/downloads/confirm" in asked.location
    page = c.get(asked.location).get_data(as_text=True)
    assert "Confirm it" in page and "more than 25 clients" in page
    wrong = c.post(asked.location, data={"confirm_password": "nope"})
    assert "Confirm it" in wrong.get_data(as_text=True) and _get(c, ids[25]).status_code == 302
    ready = c.post(asked.location, data={"confirm_password": PASSWORD}, follow_redirects=True)
    assert ready.headers["Refresh"] == f"0; url=/tenants/{ids[25]}/findings.csv"
    assert {_get(c, t).status_code for t in ids[25:]} == {200}


def test_one_file_about_more_than_25_clients_asks(asking):
    c, _ids = asking
    assert "/downloads/confirm" in c.get("/changes.csv").location


def test_an_msp_with_25_clients_is_never_asked(cfg, db, connection_id):
    c = _app(cfg, require_mfa="off").test_client()
    ids = _clients(db, connection_id, 25)
    _user(db)
    login(c, "alex")
    assert c.get("/changes.csv").status_code == 200
    assert {_get(c, t).status_code for t in ids} == {200}


def test_a_month_end_by_hand_for_200_clients_asks_once(cfg, db, connection_id):
    c = _app(cfg, require_mfa="off").test_client()
    ids = _clients(db, connection_id, 200)
    _user(db)
    login(c, "alex")
    asked = 0
    for t in ids:
        resp = _get(c, t)
        if resp.status_code == 302:
            asked += 1
            c.post(resp.location, data={"confirm_password": PASSWORD})
            resp = _get(c, t)
        assert resp.status_code == 200
    assert asked == 1


def test_past_300_files_it_stops_and_administrators_are_told_once(asking, db):
    c, ids = asking
    portal_alerts.look(db, datetime.now(UTC))
    user = db.execute("SELECT id FROM users WHERE username = 'alex'").fetchone()[0]
    _fill(db, user, 300, tenant_id=ids[0])
    for _ in range(3):
        resp = _get(c, ids[0])
        assert resp.status_code == 429 and "You can download again at" in resp.get_data(as_text=True)
        assert 0 < int(resp.headers["Retry-After"]) <= 3601
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'downloads_stopped'").fetchone()[0] == 1
    [item] = [i for i in portal_alerts.look(db, datetime.now(UTC)) if i.data["kind"] == "downloads"]
    assert item.subject == "alex's downloads were stopped after 300 files in an hour"
    assert c.get(f"/tenants/{ids[0]}").status_code == 200  # pages still open


def test_an_error_isnt_counted(asking, db):
    c, _ids = asking
    assert c.get("/tenants/99999/findings.csv").status_code == 404
    assert db.execute("SELECT COUNT(*) FROM download_claims").fetchone()[0] == 0


@pytest.mark.parametrize("target", ["https://evil.example/x", "//evil.example", "/\\evil.example"])
def test_it_only_goes_on_to_our_own_addresses(asking, target):
    c, _ids = asking
    assert "evil" not in c.get("/downloads/ready", query_string={"next": target}).headers["Refresh"]


# -- Changing the limits --------------------------------------------------------------------------------------------


def _save(c, ask, stop, **more):
    return c.post("/admin/alerts/downloads", data={"ask": ask, "stop": stop, **more})


def test_raising_a_limit_asks_and_is_alerted_and_lowering_isnt(asking, db):
    c, _ids = asking
    assert _save(c, 10, 100).status_code == 302
    assert dl.limits(db) == dl.Limits(10, 100)
    assert "Confirm it" in _save(c, 10, 0).get_data(as_text=True)
    assert dl.limits(db) == dl.Limits(10, 100)
    _save(c, 10, 0, confirm_password=PASSWORD)
    assert dl.limits(db) == dl.Limits(10, 0)
    logged = [r[0] for r in db.execute("SELECT action FROM audit_log WHERE action LIKE 'download_limits%'")]
    assert logged == ["download_limits_changed", "download_limits_loosened"]
    assert "download_limits_loosened" in portal_alerts._ACTIONS
    assert _save(c, 3, 7).status_code == 400


def test_both_off_counts_nothing(asking, db):
    c, ids = asking
    dl.save(db, dl.Limits(0, 0))
    assert {_get(c, t).status_code for t in ids} == {200}
    assert db.execute("SELECT COUNT(*) FROM download_claims").fetchone()[0] == 0


# -- The API: noticed, not stopped -------------------------------------------------------------------------------------


@pytest.fixture
def token(db):
    user = _user(db)
    db.execute(
        "INSERT INTO api_tokens (id, user_id, name, token_hash, created_at, expires_at)"
        " VALUES (1, ?, 'Nightly', 'h', '2026-01-01T00:00:00Z', '2999-01-01T00:00:00Z')",
        (user,),
    )
    return 1


def _new(db, days):
    db.execute("UPDATE api_tokens SET created_at = ?", (dl.iso(NOW - timedelta(days=days)),))


def test_a_new_token_past_25_clients_is_told_of_once(db, token, connection_id):
    _new(db, 2)
    ids = _clients(db, connection_id, 30)
    dl.note_api(db, token, set(ids[:25]), NOW)
    assert dl.unusual_tokens(db, NOW) == []
    dl.note_api(db, token, set(ids[20:26]), NOW)
    [found] = dl.unusual_tokens(db, NOW)
    assert (found.clients, found.busiest) == (26, None)
    state = {}
    [item] = portal_alerts._tokens(db, state, NOW)
    assert item.subject == "The API token Nightly read 26 clients in an hour"
    assert portal_alerts._tokens(db, state, NOW + timedelta(minutes=1)) == []
    dl.note_api(db, token, set(ids), NOW + timedelta(days=1))  # the next night
    assert portal_alerts._tokens(db, state, NOW + timedelta(days=1)) == []


def test_an_older_token_is_compared_with_its_own_busiest_hour(db, token, connection_id):
    ids = _clients(db, connection_id, 30)
    dl.note_api(db, token, set(ids[:14]), NOW - timedelta(days=3))
    dl.note_api(db, token, set(ids[:27]), NOW)
    assert dl.unusual_tokens(db, NOW) == []
    dl.note_api(db, token, set(ids[:28]), NOW)
    assert [(u.clients, u.busiest) for u in dl.unusual_tokens(db, NOW)] == [(28, 14)]


def test_reading_over_the_api_is_noted_and_never_stopped(app, db, connection_id):
    ids = _clients(db, connection_id, 3)
    _user(db)
    row = db.execute("SELECT * FROM users WHERE username = 'alex'").fetchone()
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (tokens.SETTING,))
    _fill(db, row["id"], 300)
    _token, secret = tokens.create(db, row, "Nightly", 30)
    headers = {"Authorization": f"Bearer {secret}"}
    c = app.test_client()
    assert c.get(f"/api/v1/clients/{ids[0]}/findings", headers=headers).status_code == 200
    assert c.get("/api/v1/clients/9999/findings", headers=headers).status_code == 404
    assert [r[0] for r in db.execute("SELECT clients FROM api_hours")] == [1]
    assert c.get("/api/v1/upcoming", headers=headers).status_code == 200
    assert [r[0] for r in db.execute("SELECT clients FROM api_hours")] == [3]


def test_what_has_passed_is_removed(db, token, connection_id):
    [t] = _clients(db, connection_id, 1)
    for back in (timedelta(), timedelta(hours=3), timedelta(days=70)):
        dl.note_api(db, token, {t}, NOW - back)
        _fill(db, 1, 1, NOW - back)
    dl.prune(db, NOW)
    kept = [
        db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("download_claims", "api_reads", "api_hours")
    ]
    assert kept == [1, 1, 2]


def test_the_older_alert_still_works(db):
    """The one that compares a day with someone's busiest reads the activity log, not these counts."""
    portal_alerts.look(db, datetime.now(UTC))
    for _ in range(45):
        audit(db, "alex", "report_downloaded")
    assert any(i.data["kind"] == "downloads" for i in portal_alerts.look(db, datetime.now(UTC)))


def test_a_client_they_cant_see_looks_the_same_as_none(asking, db):
    """Past a limit, being asked or stopped for one and not the other would say which clients exist."""
    c, ids = asking
    user = _user(db, "sam", role="analyst", tenants=ids[:27])
    c = c.application.test_client()
    login(c, "sam")
    for t in ids[:25]:
        assert _get(c, t).status_code == 200
    assert _get(c, ids[26]).status_code == 302
    assert (_get(c, ids[29]).status_code, _get(c, 99999).status_code) == (404, 404)
    _fill(db, user, 300)
    assert _get(c, ids[26]).status_code == 429
    assert (_get(c, ids[29]).status_code, _get(c, 99999).status_code) == (404, 404)
