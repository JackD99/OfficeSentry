"""What a stolen or outlived API token, or one whose owner lost access, still gets: nothing."""

import pytest

from officesentry import permissions, roles
from officesentry.api import tokens
from tests.conftest import PASSWORD, login, make_user
from tests.seed import seed_tenant
from tests.test_api import BASE, issue
from tests.test_roles import role_user, store_user

DATA = [
    "/clients/{t}/findings",
    "/clients/{t}/reports/mfa",
    "/clients/{t}/changes",
    "/clients/{t}/evidence",
    "/clients/{t}/evidence/cyber-essentials",
    "/across/mfa",
    "/upcoming",
]
OPEN = ["/me", "/groups", "/clients", "/clients/{t}", "/reports", "/clients/{t}/reports", "/across"]


def _role_id(db, key):
    return str(roles.by_key(db, key).id)


@pytest.mark.parametrize("action", ["password", "reset-two-step", "sign-out", "disabled", "client"])
def test_securing_an_account_ends_its_tokens_for_good(app, client, db, confirming, action):
    make_user(db, "owner")
    uid = role_user(db, "engineer", "second_line")
    other = role_user(db, "colleague", "second_line")
    _, header = issue(db, uid)
    _, untouched = issue(db, other)
    assert client.get(BASE + "/me", headers=header).status_code == 200
    login(client, "owner")
    page = f"/admin/users/{uid}"
    staff = {"role": _role_id(db, "second_line")}
    # The admin's own password comes first: without it nothing is reset and the token still works.
    if action in ("reset-two-step", "sign-out"):
        client.post(f"{page}/{action}", data={"confirm_password": "wrong"})
        assert client.get(BASE + "/me", headers=header).status_code == 200
        client.post(f"{page}/{action}", data={"confirm_password": PASSWORD})
    else:
        client.post(page, data=staff | {"disabled": "1", "confirm_password": "wrong"})
        assert client.get(BASE + "/me", headers=header).status_code == 200
        client.post(page, data=staff | {"confirm_password": PASSWORD})  # and the browser isn't asked again
    if action == "password":
        client.post(page, data=staff | {"password": "a-brand-new-passphrase-42"})
    elif action == "disabled":
        client.post(page, data=staff | {"disabled": "1"})
        client.post(page, data=staff)
        assert not store_user(db, uid)["disabled"]
    elif action == "client":
        client.post(page, data={"role": _role_id(db, "client_viewer")})
        client.post(page, data=staff)
        assert store_user(db, uid)["role"] != "client"
    assert client.get(BASE + "/me", headers=header).status_code == 401
    assert client.get(BASE + "/me", headers=untouched).status_code == 200
    row = db.execute("SELECT username, detail FROM audit_log WHERE action = 'api_tokens_revoked'").fetchone()
    assert row["username"] == "owner" and "1 token of engineer" in row["detail"]


def test_saving_an_account_keeps_its_tokens_and_so_does_signing_yourself_out(client, db):
    owner = make_user(db, "owner")
    uid = role_user(db, "engineer", "second_line")
    _, header = issue(db, uid)
    _, mine = issue(db, owner)
    login(client, "owner")
    client.post(f"/admin/users/{uid}", data={"role": _role_id(db, "auditor")})
    client.post(f"/admin/users/{owner}/sign-out")
    assert client.get(BASE + "/me", headers=header).json["data"]["role"]["key"] == "auditor"
    assert client.get(BASE + "/me", headers=mine).status_code == 200


def test_the_teams_note_is_only_for_whoever_keeps_notes(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    db.execute("UPDATE findings SET note = 'Leaver, HR to confirm'")
    engineer = role_user(db, "engineer", "second_line", tenants=[alpha, bravo])
    _, auditor = issue(db, role_user(db, "auditor", "auditor", tenants=[alpha, bravo]))
    _, keeper = issue(db, engineer)
    roles.set_overrides(db, "owner", store_user(db, engineer), [roles.Override("findings.manage", bravo, False)])

    def notes(header, tenant):
        rows = client.get(f"{BASE}/clients/{tenant}/findings", headers=header).json["data"]
        assert rows
        return {r["team_note"] for r in rows}

    assert notes(keeper, alpha) == {"Leaver, HR to confirm"}
    assert notes(keeper, bravo) == {None}
    assert notes(auditor, alpha) == {None}


def test_report_data_needs_download_files(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    uid = role_user(db, "engineer", "second_line", tenants=[alpha, bravo])
    _, header = issue(db, uid)

    def get(path, tenant=alpha):
        return client.get(BASE + path.format(t=tenant), headers=header)

    roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override("export", None, False)])
    for path in DATA:
        answer = get(path)
        assert answer.status_code == 403, path
        assert answer.json["error"]["code"] == "no_download_access" and "Download files" in answer.text
    for path in OPEN:
        assert get(path).status_code == 200, path

    # Taken away on one client only: that client's data stops, and lists across clients leave it out.
    roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override("export", bravo, False)])
    for path in DATA[:5]:
        assert get(path).status_code == 200, path
        assert get(path, bravo).json["error"]["code"] == "no_download_access", path
    assert {r["client"]["id"] for r in get("/across/mfa").json["data"]} == {alpha}

    # Another refusal doesn't blame Download files.
    roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override("reports.identity", None, False)])
    assert get("/clients/{t}/reports/mfa").json["error"]["code"] == "forbidden"


def test_every_endpoint_with_report_data_declares_download_files(app):
    """A new endpoint is either listed here as open or needs Download files."""
    summaries = {"me", "openapi", "groups", "clients", "client", "reports", "client_reports", "across_index"}
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith("api."):
            needs = app.view_functions[rule.endpoint].needs
            assert ("export" in needs) != (rule.endpoint.removeprefix("api.") in summaries), rule.endpoint
    assert "export" in permissions.BY_KEY


def test_a_deleted_owners_token_and_a_made_up_one_get_the_same_answer(client, db):
    make_user(db, "owner")
    uid = role_user(db, "engineer", "second_line")
    _, header = issue(db, uid)
    login(client, "owner")
    client.post(f"/admin/users/{uid}/delete")
    assert not tokens.for_user(db, uid)
    gone = client.get(BASE + "/me", headers=header)
    unknown = client.get(BASE + "/me", headers={"Authorization": "Bearer os_api_" + "a" * 43})
    assert gone.status_code == unknown.status_code == 401
    for answer in (gone, unknown):
        answer.json["error"].pop("request_id")
    assert gone.json["error"]["message"] == unknown.json["error"]["message"]
    assert gone.headers["WWW-Authenticate"] == unknown.headers["WWW-Authenticate"]
