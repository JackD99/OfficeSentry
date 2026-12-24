"""Bearer requests exercise the real Flask gates, reports and grant checks."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from officesentry import roles, secret_tokens, support
from officesentry.api import spec, tokens
from officesentry.reports import views
from tests.conftest import PASSWORD, login, make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user, store_user

BASE = "/api/v1"


def issue(db, uid, now=None):
    tokens.switch(db, True, "owner")
    token, raw = tokens.create(db, store_user(db, uid), "Reporting", 30, now)
    return token, {"Authorization": "Bearer " + raw}


def test_session_is_not_a_token_and_token_is_not_a_session(client, db, app):
    uid = make_user(db, "owner")
    login(client, "owner")
    assert client.get(BASE + "/me").status_code == 404
    assert client.post("/admin/api", data={"password": PASSWORD, "enabled": "on"}).status_code == 302
    assert tokens.enabled(db)
    page = client.post("/account/api", data={"password": PASSWORD, "name": "Example", "days": "30"})
    assert page.status_code == 200
    raw = secret_tokens.PATTERN.search(page.text).group()
    assert raw not in client.get("/account/api").text and raw not in client.get("/admin/api").text
    assert raw not in str([tuple(r) for r in db.execute("SELECT * FROM api_tokens")])
    assert client.get(BASE + "/me?token=" + raw).status_code == 401
    header = {"Authorization": "Bearer " + raw}
    browser = app.test_client()
    assert browser.get("/account", headers=header).status_code == 302
    answer = client.get(BASE + "/me", headers=header)
    assert answer.json["data"]["username"] == "owner" and raw not in answer.text
    assert "Set-Cookie" not in answer.headers and answer.cache_control.no_store
    assert client.post(BASE + "/me", headers=header).status_code == 405
    assert client.options(BASE + "/me", headers=header).status_code == 405
    assert client.get(BASE + "/unknown", headers=header).json["error"]["status"] == 404
    assert raw not in support.Redactor(keep_identifiers=True)(raw)
    token = tokens.for_user(db, uid)[0]
    assert client.post("/account/api/revoke", data={"id": token.id}).status_code == 302
    assert client.get(BASE + "/me", headers=header).status_code == 401


def test_openapi_matches_routes_and_every_endpoint_opens(app, client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _, header = issue(db, make_user(db, "manager"))
    spec = client.get(BASE + "/openapi.json", headers=header).json
    routes = {
        re.sub(r"<(?:int:)?(\w+)>", r"{\1}", rule.rule[len(BASE) :]).replace("{tenant_id}", "{client_id}")
        for rule in app.url_map.iter_rules()
        if rule.endpoint.startswith("api.")
    }
    assert routes == set(spec["paths"])
    for path in sorted(routes):
        url = BASE + path.format(client_id=alpha, key="mfa", scheme="cyber-essentials")
        resp = client.get(url, headers=header)
        assert resp.status_code == 200, (path, resp.status_code)
        assert resp.is_json and "Set-Cookie" not in resp.headers
        assert "Access-Control-Allow-Origin" not in resp.headers
        assert client.get(url).status_code == 401
    page = client.get(BASE + "/clients?limit=1", headers=header).json
    assert page["total"] == 2 and len(page["data"]) == 1
    other = client.get(page["next"], headers=header).json
    assert other["next"] is None and {other["data"][0]["id"], page["data"][0]["id"]} == {alpha, bravo}


def test_openapi_lists_every_view_parameter_and_the_copy_in_docs_matches():
    now = spec.document("x", "")
    for path in ("/clients/{client_id}/reports/{key}", "/upcoming"):
        listed = {p["name"] for p in now["paths"][path]["get"]["parameters"]}
        assert set(views.PARAMS) <= listed
    copy = json.loads((Path(__file__).parents[1] / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert (copy["paths"], copy["components"]) == (now["paths"], now["components"])


def test_current_role_client_grants_and_revocation(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = role_user(db, "engineer", "second_line", tenants=[alpha])
    token, header = issue(db, uid)
    other = role_user(db, "second", "second_line", tenants=[bravo])
    login(client, "second")
    assert client.post("/account/api/revoke", data={"id": token.id}).status_code == 404
    assert client.get("/admin/api").status_code == 403
    assert client.get(BASE + "/clients", headers=header).json["total"] == 1
    for suffix in ("", "/findings", "/changes", "/reports", "/reports/mfa", "/evidence", "/evidence/cyber-essentials"):
        assert client.get(f"{BASE}/clients/{bravo}" + suffix, headers=header).status_code == 404
    assert client.get(f"{BASE}/clients/{alpha}/reports/mfa", headers=header).status_code == 200
    user = store_user(db, uid)
    roles.set_overrides(db, "owner", user, [roles.Override("reports.identity", alpha, False)])
    assert client.get(f"{BASE}/clients/{alpha}/reports/mfa", headers=header).status_code == 403
    db.execute("DELETE FROM user_tenants WHERE user_id=?", (uid,))
    assert client.get(BASE + "/clients", headers=header).json["total"] == 0
    roles.set_overrides(db, "owner", user, [roles.Override("api.tokens", None, False)])
    assert client.get(BASE + "/me", headers=header).status_code == 403
    db.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    assert client.get(BASE + "/me", headers=header).status_code == 401
    assert not tokens.for_user(db, other)


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=501", "limit=²", "cursor=bogus", "group=nope", "limit=" + "1" * 90]
)
def test_invalid_page(client, db, query):
    _, header = issue(db, make_user(db, "owner"))
    answer = client.get(BASE + "/clients?" + query, headers=header)
    assert answer.status_code == 400 and answer.json["error"]["request_id"]


def test_expiry_limits_and_admin_revoke(client, db, monkeypatch):
    now = datetime.now(UTC)
    spend = tokens.spend
    monkeypatch.setattr(tokens, "spend", lambda conn, key: spend(conn, key, now=now))
    uid = make_user(db, "owner")
    _, expired = issue(db, uid, datetime.now(UTC) - timedelta(days=62))
    assert client.get(BASE + "/me", headers=expired).status_code == 401
    assert tokens.prune(db) == 1
    active, header = issue(db, uid)
    for _ in range(tokens.PER_MINUTE):
        tokens.spend(db, active.id)
    response = client.get(BASE + "/me", headers=header)
    assert response.status_code == 429 and response.retry_after
    login(client, "owner")
    assert client.post("/admin/api/revoke", data={"id": active.id}).status_code == 302
    assert client.get(BASE + "/me", headers=header).status_code == 401


def test_client_cannot_manage_tokens(client, db):
    uid = make_user(db, "viewer", role="client")
    tokens.switch(db, True, "owner")
    login(client, "viewer")
    assert client.get("/account/api").status_code == 403
    with pytest.raises(tokens.TokenError):
        tokens.create(db, store_user(db, uid), "Never", 30)


def test_staff_token_cannot_read_another_clients_data(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = role_user(db, "reader", "second_line", tenants=[alpha])
    _, header = issue(db, uid)
    for path in ("/clients", "/across/mfa", "/upcoming", "/groups"):
        result = client.get(BASE + path, headers=header)
        assert result.status_code == 200
        assert db.execute("SELECT name FROM tenants WHERE id=?", (bravo,)).fetchone()[0] not in result.text


def test_refusals_are_limited_by_address(client, db):
    """Wrong tokens from one address are limited. A token that works still works from it: an AI assistant's
    provider sends every customer's requests from the same few addresses, so a stranger's guesses mustn't shut a
    good token out, and with 256 random bits the limit isn't what keeps a guess from working."""
    _, header = issue(db, make_user(db, "operator"))
    wrong = {"Authorization": "Bearer os_api_" + "x" * 43}
    for _ in range(tokens.REFUSALS_ALLOWED):
        assert client.get(BASE + "/me", headers=wrong).status_code == 401

    def written():
        return [
            db.execute("SELECT COUNT(*) FROM api_refusals").fetchone()[0],
            *db.execute("SELECT detail FROM audit_log WHERE action = 'api_token_refused'").fetchall(),
        ]

    before = written()
    assert client.get(BASE + "/me", headers=wrong).status_code == 429
    assert client.get(BASE + "/me").status_code == 429  # and no token at all
    assert client.get(BASE + "/me", headers=header).status_code == 200
    assert client.get(BASE + "/me", headers=wrong).status_code == 429
    assert written() == before  # past the limit, nothing more is written
    assert client.get(BASE + "/me", headers=wrong, environ_overrides={"REMOTE_ADDR": "192.0.2.4"}).status_code == 401


def test_browser_forms_still_require_csrf(app, client, db):
    make_user(db, "owner")
    login(client, "owner")
    app.config["WTF_CSRF_ENABLED"] = True
    assert client.post("/admin/api", data={"password": PASSWORD, "enabled": "on"}).status_code == 400
    assert not tokens.enabled(db)


def test_api_and_portal_settings_say_whose_access_they_change(client, db, two_tenants):
    alpha, _ = two_tenants
    uid = make_user(db, "admin")
    login(client, "admin")
    tokens.switch(db, True, "admin")
    tokens.create(db, store_user(db, uid), "Weekly <reporting>", tokens.DEFAULT_DAYS)
    group = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('Gold', '2026-12-01')").lastrowid
    db.commit()
    for path, scope in {
        "/admin/api": "Applies to everyone.",
        "/account/api": "Applies to you only.",
        "/admin/client-portal": "Team default for every client.",
        f"/admin/client-portal?group={group}": "Clients in Gold.",
        f"/tenants/{alpha}/client-portal": "Alpha Ltd only.",
    }.items():
        page = client.get(path).get_data(as_text=True)
        assert page.count('class="scope"') == 1 and f"<strong>{scope}</strong>" in page, path
    # Revoking asks first, naming the token and, for an admin, whose it is.
    assert "Revoke Weekly &lt;reporting&gt;, admin's token?" in client.get("/admin/api").get_data(as_text=True)
    mine = client.get("/account/api").get_data(as_text=True)
    assert "Revoke Weekly &lt;reporting&gt;? The tool" in mine and "Revoke all your tokens?" in mine
    assert (
        "in the future" not in mine and (datetime.now(UTC) + timedelta(days=tokens.DEFAULT_DAYS)).strftime("%Y") in mine
    )
