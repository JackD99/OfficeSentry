"""Connections for AI assistants (``api/connections.py``, ``web/assistant_pages.py``): one of a person's own, and
one a whole team shares, which reads as nobody and only what an administrator gave it."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from werkzeug.routing.converters import NumberConverter

from officesentry import (
    account_review,
    backups,
    carry_over,
    gate,
    lifecycle,
    permissions,
    portal_alerts,
    reset_access,
    restoring,
    roles,
    secret_tokens,
    store,
    tasks,
)
from officesentry.__main__ import main
from officesentry.api import assistants, connections, tokens
from officesentry.mcp import content
from tests.conftest import PASSWORD, login, make_user
from tests.seed import seed_tenant
from tests.test_mcp import MARK, URL, calls, data, legacy, run
from tests.test_restoring import install  # noqa: F401 (a fixture)
from tests.test_roles import role_user, store_user

V2 = Path(__file__).resolve().parents[1]
IDENTITY = ["reports.identity", "reports.security"]


@pytest.fixture
def env(cfg, monkeypatch):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    return cfg


@pytest.fixture
def unhurried(monkeypatch):
    """No limit per minute, for a test that makes more calls than that."""
    monkeypatch.setattr(tokens.spend, "__defaults__", (10**6, None))


def on(db):
    """AI assistants turned on, for every client without a choice of its own."""
    tokens.switch(db, True, "owner")
    assistants._save(db, assistants.SETTING, assistants.ALLOWED)
    tokens.switch_assistants(db, True, "owner")


def bearer(secret):
    return {"Authorization": "Bearer " + secret}


def team(db, admin, clients, areas=IDENTITY, name="Claude for the team", every=False):
    made, secret = connections.create(db, store_user(db, admin), name, 90, areas, clients, every)
    return made, bearer(secret)


def works(client, header):
    return legacy(client, header, "ping").status_code == 200


@pytest.fixture
def admin(db):
    on(db)
    return make_user(db, "manager")


# -- What a team connection reads ---------------------------------------------------------------------------


def test_a_team_connection_reads_only_what_it_was_given(client, db, two_tenants, admin, unhurried):
    """Every tool, as a connection given one client and two report areas by an administrator who sees both
    clients: nothing of the other client, and nothing outside its areas."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo, mark=MARK)
    made, header = team(db, admin, [alpha])
    assert made.purpose == tokens.TEAM and header["Authorization"].startswith("Bearer os_team_")
    assert [c["id"] for c in data(client, header, "list_clients")] == [alpha]
    refused = set()
    for name, arguments in calls(alpha):
        answer = run(client, header, name, **arguments)
        text = json.dumps(answer)
        assert MARK not in text and "Bravo" not in text and "bravo" not in text, name
        if isinstance(answer, str):
            refused.add(name)
        elif "client_id" not in arguments:
            assert answer["clients_left_out"] == content.LEFT_OUT, name  # its own list is never "every client"
    assert refused == {"get_changes", "list_upcoming"}  # reports.changes and reports.tenant weren't ticked
    for name, arguments in calls(bravo):
        if "client_id" in arguments:
            assert run(client, header, name, **arguments) == run(
                client, header, name, **{**arguments, "client_id": 999}
            )
    seen = db.execute("SELECT username FROM audit_log WHERE action = 'api_used' ORDER BY id DESC").fetchone()
    assert seen["username"] == "Team connection: Claude for the team"  # never its holder


@pytest.mark.parametrize(
    ("stored", "held"),
    [
        ("[]", set()),
        (None, set()),
        ("x", set()),
        ('{"reports.identity": true}', set()),
        ('["settings.manage", "users.manage", "reports.everything", "reports.identity"]', {"reports.identity"}),
    ],
)
def test_stored_areas_are_checked_against_the_list_on_every_read(client, db, two_tenants, admin, stored, held):
    """Whatever the row says, a connection holds only areas named in ``connections.AREAS``, and nothing means none."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    made, header = team(db, admin, [alpha])
    db.execute("UPDATE api_tokens SET areas = ? WHERE id = ?", (stored, made.id))
    token = db.execute("SELECT * FROM api_tokens WHERE id = ?", (made.id,)).fetchone()
    access = connections.access(db, token, connections.principal(db, token))
    assert access.capabilities == connections.ALWAYS | held and not access.is_admin and not access.sees_all
    report = run(client, header, "get_report", client_id=alpha, report="all-users")
    assert isinstance(report, dict) == bool(held)


def test_the_areas_are_named_one_by_one(db):
    """A new capability, whatever its name, joins no team connection until someone adds it to the list."""
    known = {c.key for c in permissions.CAPABILITIES}
    assert set(connections.AREAS) <= known and connections.ALWAYS <= known
    # Left out on purpose. Who rang whom and when is about people, so an assistant a team shares never reads it.
    not_for_teams = {"reports.calls"}
    assert {k for k in known if k.startswith("reports.")} == set(connections.AREAS) | not_for_teams
    with pytest.raises(ValueError, match="not a report area"):
        connections._checked(db, ["settings.manage"], [1], False)


def test_a_team_connection_is_nobodys_account(db, two_tenants, admin):
    made, _ = team(db, admin, [two_tenants[0]])
    token = db.execute("SELECT * FROM api_tokens WHERE id = ?", (made.id,)).fetchone()
    who = connections.principal(db, token)
    assert who["username"] == "Team connection: Claude for the team"
    for column in ("id", "role", "role_id", "all_tenants", "disabled", "entra_tid"):
        with pytest.raises(connections.NotAnAccount):
            who[column]
    for refuses in (roles.access_for, roles.role_of):
        with pytest.raises(connections.NotAnAccount):
            refuses(db, who)


def test_a_connection_with_no_client_to_read_says_so(client, db, two_tenants, admin):
    """No list of its own, or every client it was given since left out or archived: each tool says it reads none,
    rather than "nothing is due" being taken for good news."""
    alpha, bravo = two_tenants
    _, header = team(db, admin, [alpha], areas=connections.AREAS)
    assert run(client, header, "list_upcoming")["clients_left_out"] == content.LEFT_OUT
    assistants.set_client(db, store.get_tenant(db, alpha), False, "owner")
    for name in ("list_clients", "list_upcoming", "search", "compare_clients"):
        arguments = (
            {"query": "ann"} if name == "search" else {"report": "all-users"} if name == "compare_clients" else {}
        )
        answer = run(client, header, name, **arguments)
        assert answer["clients_left_out"] == content.NO_CLIENTS, name
    assert run(client, header, "search", query="ann")["answer"]["searched_every_client"] is False
    assistants.set_client(db, store.get_tenant(db, alpha), True, "owner")
    assert [c["id"] for c in data(client, header, "list_clients")] == [alpha]
    lifecycle.archive(db, store.get_tenant(db, alpha), "owner")
    assert run(client, header, "list_clients")["clients_left_out"] == content.NO_CLIENTS
    # A person's own token says the same when no client is allowed for assistants.
    _, secret = tokens.create(db, store_user(db, admin), "Mine", 90, purpose=tokens.ASSISTANT)
    assistants.set_client(db, store.get_tenant(db, bravo), False, "owner")
    assert run(client, bearer(secret), "list_clients")["clients_left_out"] == content.NO_CLIENTS


def test_every_client_follows_the_assistants_list(client, db, two_tenants, admin):
    alpha, bravo = two_tenants
    _, header = team(db, admin, [], every=True)
    assert [c["id"] for c in data(client, header, "list_clients")] == [alpha, bravo]
    assert "clients_left_out" not in run(client, header, "list_clients")
    assistants.set_client(db, store.get_tenant(db, bravo), False, "owner")
    answer = run(client, header, "list_clients")
    assert [c["id"] for c in answer["answer"]["data"]] == [alpha] and answer["clients_left_out"] == content.LEFT_OUT
    lifecycle.archive(db, store.get_tenant(db, alpha), "owner")
    assert data(client, header, "list_clients") == []
    with pytest.raises(tokens.TokenError, match="at least one client"):
        team(db, admin, [], name="None")
    with pytest.raises(tokens.TokenError, match="at least one kind of report"):
        team(db, admin, [alpha], areas=[], name="Nothing")


def test_deleting_a_client_takes_it_off_every_connection(client, db, two_tenants, admin):
    alpha, bravo = two_tenants
    made, header = team(db, admin, [alpha, bravo])
    lifecycle.delete_tenant(db, store.get_tenant(db, bravo), "owner")
    assert connections.team(db, made.id).clients == {alpha}
    assert [c["id"] for c in data(client, header, "list_clients")] == [alpha]


# -- Where each kind of token works -------------------------------------------------------------------------


def test_each_kind_of_token_has_its_own_prefix_and_place(client, db, two_tenants, admin):
    user = store_user(db, admin)
    _, api = tokens.create(db, user, "Script", 90)
    _, mine = tokens.create(db, user, "Claude on my laptop", 90, purpose=tokens.ASSISTANT)
    _, shared = team(db, admin, [two_tenants[0]])
    shared = shared["Authorization"].removeprefix("Bearer ")
    assert (api[:7], mine[:7], shared[:8]) == ("os_api_", "os_mcp_", "os_team_")
    for secret, at_api in ((api, 200), (mine, 401), (shared, 401)):
        assert works(client, bearer(secret))
        assert client.get("/api/v1/me", headers=bearer(secret)).status_code == at_api
        assert secret not in secret_tokens.redact(f"sent {secret} to it")
    # The prefix has to be the row's own purpose: a row changed underneath never makes one kind into another.
    assert tokens.verify(db, shared, tokens.AT_MCP) and not tokens.verify(db, shared, tokens.AT_API)
    assert not tokens.verify(db, mine, tokens.AT_API) and not tokens.verify(db, shared, ())
    db.execute("UPDATE api_tokens SET purpose = 'api' WHERE purpose = 'team'")
    assert not tokens.verify(db, shared, tokens.AT_MCP) and not works(client, bearer(shared))
    db.execute("UPDATE api_tokens SET purpose = 'team' WHERE purpose = 'assistant'")
    assert not tokens.verify(db, mine, tokens.AT_MCP) and not works(client, bearer(mine))
    with pytest.raises(TypeError):
        tokens.verify(db, api)  # no default that accepts every kind


def _steady(page: bytes) -> bytes:
    """A page without what changes on every request."""
    return re.sub(rb'(nonce|value)="[^"]*"', b"", page)


def test_a_connections_token_opens_no_page_and_no_api_route(app, client, db, two_tenants, admin, monkeypatch):
    """A team connection's token and a personal connection's, on every GET route there is: the answer a wrong token
    gets, at the API and on every page."""
    monkeypatch.setattr(tokens, "REFUSALS_ALLOWED", 10**6)
    alpha, _ = two_tenants
    _, shared = team(db, admin, [alpha])
    _, mine = tokens.create(db, store_user(db, admin), "Claude on my laptop", 90, purpose=tokens.ASSISTANT)
    wrong = bearer("os_team_" + "x" * 43)
    fills = {"tenant_id": alpha, "client_id": alpha}
    asked = 0
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.endpoint == "static":
            continue
        values = {a: fills.get(a, 1) if isinstance(c, NumberConverter) else "x" for a, c in rule._converters.items()}
        path = rule.build(values)[1]
        expected = client.get(path, headers=wrong)
        for header in (shared, bearer(mine)):
            got = client.get(path, headers=header)
            assert got.status_code == expected.status_code, path
            assert got.status_code != 200 or _steady(got.data) == _steady(expected.data), path  # a public page
            if path.startswith("/api/"):
                assert got.status_code == 401, path
        asked += 1
    assert asked > 150


def test_wrong_tokens_from_an_address_never_stop_one_that_works(client, db, two_tenants, admin):
    """An assistant's provider sends everyone's requests from the same addresses."""
    _, header = team(db, admin, [two_tenants[0]])
    wrong = bearer("os_team_" + "x" * 43)
    for _ in range(tokens.REFUSALS_ALLOWED):
        assert legacy(client, wrong, "ping").status_code == 401
    rows = db.execute("SELECT COUNT(*) FROM api_refusals").fetchone()[0]
    assert legacy(client, wrong, "ping").status_code == 429 and works(client, header)
    assert legacy(client, wrong, "ping").status_code == 429 and legacy(client, {}, "ping").status_code == 429
    assert db.execute("SELECT COUNT(*) FROM api_refusals").fetchone()[0] == rows
    # A real token in the wrong place is a mistake, not a guess: it never uses up the address's tries.
    for _ in range(tokens.REFUSALS_ALLOWED + 1):
        client.get("/api/v1/me", headers=header, environ_overrides={"REMOTE_ADDR": "192.0.2.9"})
    assert client.get("/api/v1/me", headers=header, environ_overrides={"REMOTE_ADDR": "192.0.2.9"}).status_code == 401


# -- It can't outlive its holder, or what an administrator chose ------------------------------------------------


@pytest.mark.parametrize("what", ["disabled", "deleted", "ordinary", "limited"])
def test_it_stops_when_its_holder_is_no_longer_an_administrator(client, db, two_tenants, admin, what):
    alpha, _ = two_tenants
    made, header = team(db, admin, [alpha])
    assert works(client, header)
    if what == "disabled":
        db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (admin,))
    elif what == "deleted":
        db.execute("DELETE FROM users WHERE id = ?", (admin,))
    else:
        role = roles.by_key(db, "second_line")
        db.execute(
            "UPDATE users SET role = ?, role_id = ?, all_tenants = ? WHERE id = ?",
            (role.column, role.id, what == "ordinary", admin),
        )
        if what == "limited":
            db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (admin, alpha))
    assert legacy(client, header, "ping").status_code == 401
    assert bool(tokens.get(db, made.id)) == (what != "deleted")  # gone with the account, never left to somebody
    if what in ("ordinary", "limited"):  # refused, but nobody guessed anything
        assert not db.execute("SELECT 1 FROM api_refusals").fetchone()


@pytest.mark.parametrize("what", ["revoke all", "account secured", "every sign-in reset", "lockdown", "assistants off"])
def test_whatever_ends_its_holders_tokens_ends_it(client, db, cfg, two_tenants, admin, what):
    _, header = team(db, admin, [two_tenants[0]])
    other = make_user(db, "second")
    assert works(client, header)
    if what == "revoke all":
        login(client, "manager")
        assert client.post("/account/api/revoke", data={"all": "yes"}).status_code == 302
    elif what == "account secured":
        account_review.secure(db, "second", store_user(db, admin))
    elif what == "every sign-in reset":
        reset_access.reset_every_sign_in(db, "second", way_in=other)
    elif what == "lockdown":
        gate.close(cfg.data_dir, gate.LOCKDOWN, "second")
    else:
        tokens.switch_assistants(db, False, "second")
    assert legacy(client, header, "ping").status_code in (401, 404, 503)
    assert not works(client, header)


def test_revoke_all_says_it_stops_team_connections_too(client, db, two_tenants, admin):
    login(client, "manager")
    tokens.create(db, store_user(db, admin), "Script", 90)
    assert "also stops the team connections" not in client.get("/account/api").text
    team(db, admin, [two_tenants[0]])
    assert "also stops the team connections" in client.get("/account/api").text


def test_a_restored_backup_brings_no_team_connection_back(env, client, db, two_tenants, admin, capsys):
    """The backup's connection read more than an administrator later left it, and a second was turned off since.
    After the restore neither works: an administrator makes them again."""
    alpha, bravo = two_tenants
    wide, wide_header = team(db, admin, [alpha, bravo], areas=connections.AREAS)
    gone, gone_header = team(db, admin, [alpha], name="Turned off since")
    _, own = tokens.create(db, store_user(db, admin), "Script", 90)
    main(["backup"])
    saved = next((env.data_dir / "backups").glob("officesentry-*.db.gz"))
    connections.change(db, wide, IDENTITY, [alpha], False, "manager")
    tokens.revoke(db, gone.id, "manager")
    main(["restore", str(saved)])
    assert connections.team(db, wide.id).clients == {alpha, bravo}  # what the backup held
    assert not works(client, wide_header) and not works(client, gone_header)
    assert works(client, bearer(own))  # a person's own token is carried as before
    log = db.execute("SELECT detail FROM audit_log WHERE action = 'assistant_team_connections_ended'").fetchone()
    assert log["detail"] == "2"
    assert backups._end_team_connections(env.db_path) == 0


def test_a_restore_from_the_app_brings_no_team_connection_back(install, client, db, two_tenants, admin):  # noqa: F811
    """The same from the Backups page, which changes the copy before it goes in (``carry_over``), and says so on
    the page that asks."""
    alpha, bravo = two_tenants
    wide, wide_header = team(db, admin, [alpha, bravo], areas=connections.AREAS)
    _, own = tokens.create(db, store_user(db, admin), "Script", 90)
    name = install.backup()
    connections.change(db, wide, IDENTITY, [alpha], False, "manager")
    assert works(client, wide_header)
    restoring.look_into(db, name, carry_over.LOST, "boss")
    task = tasks.claim_next(db)
    context = tasks.TaskContext(None, db, install.vault, install.own, task, json.loads(task["payload"]))
    lost = restoring._look(context)["lost"]
    assert any(line.startswith("1 team connection for AI assistants, turned off until") for line in lost)
    assert works(client, wide_header)  # looking changes nothing
    install.restore(name)
    assert connections.team(db, wide.id).clients == {alpha, bravo}  # what the copy held
    ended = db.execute("SELECT revoked_at, revoked_by FROM api_tokens WHERE id = ?", (wide.id,)).fetchone()
    assert ended["revoked_at"] and ended["revoked_by"] == "restore"
    assert not works(client, wide_header)
    assert works(client, bearer(own))  # a person's own token is carried as before
    log = db.execute("SELECT * FROM audit_log WHERE action = 'assistant_team_connections_ended'").fetchone()
    assert log["username"] == "boss" and log["detail"].startswith("1,")


# -- The pages ----------------------------------------------------------------------------------------------


def form(alpha, **more):
    return {"name": "Claude for the team", "days": 90, "areas": IDENTITY, "tenants": [alpha], **more}


def shown_token(page: str) -> str:
    return re.search(r'id="token"[^>]*value="(os_[a-z]+_[A-Za-z0-9_-]{43})"', page).group(1)


def test_an_administrator_sets_a_team_connection_up(app, client, db, two_tenants, admin, confirming):
    alpha, bravo = two_tenants
    login(client, "manager")
    page = client.get("/admin/assistants").text
    assert "Set up" in page and "1 of 4 done" in page and 'href="/admin/assistants/team/new"' in page
    new = client.get("/admin/assistants/team/new").text
    assert "whatever their own access in Office Sentry" in new and "not which person asked" in new
    assert " checked" not in new.split('id="areas"')[1].split("</section>")[0]  # nothing is ticked for them
    assert 'name="clients" value="list" checked' in new  # every client is never the default

    asked = client.post("/admin/assistants/team", data=form(alpha))
    assert asked.status_code == 200 and "os_team_" not in asked.text and not connections.listed(db)
    made = client.post("/admin/assistants/team", data=form(alpha, confirm_password=PASSWORD))
    secret = shown_token(made.text)
    assert made.status_code == 200 and secret.startswith("os_team_") and made.cache_control.no_store
    token = connections.listed(db)[0]
    assert secret not in client.get(f"/assistants/{token.id}").text  # shown once
    assert "2 of 4 done" in client.get("/admin/assistants").text
    assert [c["id"] for c in data(client, bearer(secret), "list_clients")] == [alpha]
    page = client.get("/admin/assistants").text
    assert "Set up" not in page and "2 report areas on 1 client" in page and "Team</span>" in page

    # Reading more asks who they are; reading less never does.
    edit = f"/admin/assistants/team/{token.id}"
    db.execute("UPDATE sessions SET confirmed_at = NULL")
    assert client.post(edit, data=form(alpha, areas=["reports.identity"])).status_code == 302
    assert connections.team(db, token.id).areas == ("reports.identity",)
    for wider in (
        form(alpha, tenants=[alpha, bravo]),
        form(alpha, clients="every"),
        form(alpha, areas=list(connections.AREAS)),
    ):
        assert client.post(edit, data=wider).status_code == 200  # asked
        assert connections.team(db, token.id) == connections.Team(("reports.identity",), False, frozenset({alpha}))
    assert client.post(edit, data=form(alpha, clients="every", confirm_password=PASSWORD)).status_code == 302
    assert connections.team(db, token.id).every_client
    assert client.post(edit, data=form(alpha, areas=["settings.manage"])).status_code == 400

    # A new token for the same connection: the old one stops, and whoever replaced it holds it now.
    make_user(db, "second")
    client = app.test_client()
    login(client, "second")
    db.execute("UPDATE sessions SET confirmed_at = NULL")
    assert client.post(edit + "/replace", data={"days": 90}).status_code == 200 and works(client, bearer(secret))
    replaced = client.post(edit + "/replace", data={"days": 90, "confirm_password": PASSWORD})
    new_secret = shown_token(replaced.text)
    assert not works(client, bearer(secret)) and works(client, bearer(new_secret))
    newest = next(t for t in connections.listed(db) if t.active)
    assert newest.username == "second" and connections.team(db, newest.id).every_client
    assert client.post("/admin/assistants/revoke", data={"id": newest.id}).status_code == 302  # never asks
    assert not works(client, bearer(new_secret))
    log = [r[0] for r in db.execute("SELECT action FROM audit_log WHERE action LIKE 'assistant_team%' ORDER BY id")]
    assert log == [
        "assistant_team_connection_created",
        "assistant_team_connection_narrowed",
        "assistant_team_connection_widened",
        "assistant_team_connection_replaced",
    ]
    assert all(a == "assistant_team_connection_narrowed" or a in portal_alerts._ACTIONS for a in log)
    assert "assistant_team_connection_widened" in account_review.SETTINGS


def test_team_connections_are_the_teams_not_their_holders(db, two_tenants, admin):
    alpha, _ = two_tenants
    user = store_user(db, admin)
    for n in range(tokens.MAX_ACTIVE):
        tokens.create(db, user, f"Script {n}", 90)
    made, _ = team(db, admin, [alpha])  # doesn't count as one of the holder's twenty
    with pytest.raises(tokens.TokenError, match="team connection with that name"):
        team(db, make_user(db, "second"), [alpha])
    assert [t.id for t in connections.listed(db)] == [made.id]
    assert connections.listed(db, admin) == []  # and it's on nobody's own list


def test_nobody_is_given_a_token_while_assistants_are_off(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "manager")
    login(client, "manager")
    page = client.get("/admin/assistants").text
    assert "Turn AI assistants on</button>" in page and 'href="/admin/assistants/team/new"' not in page
    assert client.get("/admin/assistants/team/new").status_code == 302
    assert client.post("/admin/assistants/team", data=form(alpha)).status_code == 302
    assert client.post("/account/assistants", data={"name": "Mine", "days": 90}).status_code == 404
    assert not db.execute("SELECT 1 FROM api_tokens").fetchone()
    # Turned on with no client ticked isn't set up: the page says so, where 2.8.0 said it in one line of another page.
    tokens.switch(db, True, "manager")
    tokens.switch_assistants(db, True, "manager")
    page = client.get("/admin/assistants").text
    assert "can't read any client yet" in page and "0 of 4 done" in page


def test_a_person_connects_their_own_assistant(client, db, two_tenants):
    alpha, bravo = two_tenants
    on(db)
    make_user(db, "manager")
    role_user(db, "engineer", "second_line", tenants=[alpha])
    other = role_user(db, "other", "second_line", tenants=[bravo])
    shared, _ = team(db, 1, [alpha])
    login(client, "engineer")
    assert client.get("/admin/assistants").status_code == 403
    page = client.get("/account/assistants").text
    assert "Connect your assistant" in page and "Claude for the team" not in page
    made = client.post("/account/assistants", data={"name": "Claude on my laptop", "days": 90})
    secret = shown_token(made.text)
    assert secret.startswith("os_mcp_") and "claude.ai/customize/connectors" in made.text
    assert [c["id"] for c in data(client, bearer(secret), "list_clients")] == [alpha]
    mine = tokens.for_user(db, 2)[0]
    assert mine.purpose == tokens.ASSISTANT and client.get(f"/assistants/{mine.id}/status").json["state"] == "connected"
    theirs, _ = tokens.create(db, store_user(db, other), "Theirs", 90, purpose=tokens.ASSISTANT)
    for token in (shared, theirs):
        assert client.get(f"/assistants/{token.id}").status_code == 404
        assert client.get(f"/assistants/{token.id}/status").status_code == 404
        assert client.post("/account/assistants/revoke", data={"id": token.id}).status_code == 404
        assert tokens.get(db, token.id).active
    assert client.post("/account/assistants/revoke", data={"id": mine.id}).status_code == 302
    assert not works(client, bearer(secret))


def test_the_connection_page_says_why_it_is_not_working_yet(app, client, db, two_tenants, admin):
    alpha, _ = two_tenants
    made, header = team(db, admin, [alpha])
    role_user(db, "engineer", "second_line", tenants=[alpha])
    _, own = tokens.create(db, store_user(db, 2), "Mine", 90, purpose=tokens.ASSISTANT)
    own_id = tokens.for_user(db, 2)[0].id
    login(client, "manager")
    assistant = app.test_client()  # which has no cookie, as none does

    def state(connection=made.id):
        return client.get(f"/assistants/{connection}/status").json

    assert state()["state"] == "waiting" and "Waiting" in state()["title"]
    tokens.switch_assistants(db, False, "manager")
    assert state()["title"] == "AI assistants are turned off" and "Couldn't find an MCP server" in state()["text"]
    assert legacy(client, header, "ping").status_code == 404  # a browser's request is never taken for one
    tokens.switch_assistants(db, True, "manager")
    assert state()["title"] == "Waiting for the assistant's first request"
    tokens.switch_assistants(db, False, "manager")
    assert legacy(assistant, header, "ping").status_code == 404  # what the assistant is told meanwhile
    assert "A request arrived without a token" not in state()["title"]
    tokens.switch_assistants(db, True, "manager")
    assert state()["title"] == "A request arrived without a token"  # it got this far, while they were off
    legacy(assistant, bearer("os_team_" + "x" * 43), "ping")
    assert state()["state"] == "refused" and "from 127.0.0.1" in state()["text"]
    # On their own page, a person is told only what their own token did, never about other people's requests.
    theirs = app.test_client()
    login(theirs, "engineer")
    status = f"/assistants/{own_id}/status"
    assert theirs.get(status).json["title"] == "Waiting for the assistant's first request"
    assert works(client, bearer(own)) and theirs.get(status).json["state"] == "connected"
    assert works(client, header) and state()["state"] == "connected"
    assistants.set_client(db, store.get_tenant(db, alpha), False, "manager")
    assert state()["title"] == "Connected, but it can't read any client yet"
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (admin,))
    make_user(db, "second")
    client = app.test_client()
    login(client, "second")
    assert state()["title"] == "This connection has stopped"
    assert "Stopped</span>" in client.get("/admin/assistants").text


def test_a_knock_is_one_value_written_once_a_minute(client, db, admin):
    for _ in range(3):
        assert legacy(client, {}, "ping").status_code == 401
    first = tokens.last_knock(db)
    assert first and db.execute("SELECT COUNT(*) FROM settings WHERE key = ?", (tokens.KNOCK,)).fetchone()[0] == 1
    legacy(client, {}, "ping")
    assert tokens.last_knock(db) == first
    assert client.post(URL, json={}, headers={"Origin": "https://elsewhere.example"}).status_code == 403


def test_a_signed_in_browser_posting_there_is_no_knock(client, db, admin):
    """A page that posts to the MCP server for someone signed in changes nothing, not even that."""
    login(client, "manager")
    assert client.post(URL, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    tokens.switch_assistants(db, False, "manager")
    assert client.post(URL).status_code == 404
    assert tokens.last_knock(db) is None


def test_what_the_server_lets_in_is_for_administrators_and_never_the_addresses(
    app, client, db, cfg, two_tenants, admin
):
    alpha, _ = two_tenants
    made, _ = team(db, admin, [alpha])
    login(client, "manager")
    assert 'id="reach"' not in client.get("/admin/assistants").text  # open to everyone: nothing to say
    cfg.portal_ips, cfg.assistant_ips = "198.51.100.7 2001:db8::/32", ""
    page = client.get("/admin/assistants").text
    assert "No addresses are listed for assistants" in page and "198.51.100.7" not in page
    cfg.assistant_ips = "160.79.104.0/21"
    for path in ("/admin/assistants", f"/assistants/{made.id}"):
        page = client.get(path).text
        assert "198.51.100.7" not in page and "160.79.104.0" not in page and "2001:db8" not in page
    role_user(db, "engineer", "second_line", tenants=[alpha])
    mine, _ = tokens.create(db, store_user(db, 2), "Mine", 90, purpose=tokens.ASSISTANT)
    theirs = app.test_client()
    login(theirs, "engineer")
    page = theirs.get(f"/assistants/{mine.id}")
    assert page.status_code == 200 and "only lets listed addresses in" not in page.text


# -- The web server: /mcp alone, for an assistant's addresses ------------------------------------------------


def test_the_web_server_lets_assistants_reach_mcp_and_nothing_else():
    """The rule as it was run against Caddy 2.10: every address that matched ``/mcp`` (``/admin/..%2fmcp``,
    ``/MCP``) is passed on as exactly ``/mcp`` with no query or cookie, and with no address listed it matches
    nobody. Who may open the portal is as it was."""
    text = (V2 / "deploy" / "public" / "Caddyfile").read_text(encoding="utf-8")
    block = re.search(r"\n\t@assistant \{\n(.*?)\n\t\}\n\thandle @assistant \{\n(.*?)\n\t\}\n", text, re.S)
    assert [line.strip() for line in block.group(1).splitlines()] == [
        "method POST",
        "path /mcp",
        "remote_ip {$ASSISTANT_ALLOWED_IPS}",
    ]
    assert [line.strip() for line in block.group(2).splitlines()] == [
        "rewrite * /mcp?",
        "request_header -Cookie",
        "reverse_proxy web:8000",
    ]
    assert text.index("handle @assistant") < text.index("@outside not remote_ip {$PORTAL_ALLOWED_IPS}")
    assert text.count("ASSISTANT_ALLOWED_IPS") == 1
    assert "@assistant" not in (V2 / "Caddyfile").read_text(encoding="utf-8")
    compose = (V2 / "deploy" / "public" / "compose.yml").read_text(encoding="utf-8")
    assert "PORTAL_ALLOWED_IPS: ${OFFICESENTRY_PORTAL_IPS:-0.0.0.0/0 ::/0}" in compose  # as it was
    assert "ASSISTANT_ALLOWED_IPS: ${OFFICESENTRY_ASSISTANT_IPS:-}" in compose  # nobody, unless set


def _address_check() -> str:
    workflow = yaml.safe_load((V2.parent / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))
    steps = [s for job in workflow["jobs"].values() for s in job.get("steps", [])]
    names = [s.get("name", "") for s in steps]
    check = names.index("Check the addresses AI assistants may connect from")
    assert check < names.index("Write the server's settings files")  # before anything on the server changes
    return steps[check]["run"]


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("", True),
        ("160.79.104.0/21 153.61.216.0/21", True),
        ("160.79.104.0/21,\n2001:db8::/32", True),
        ("203.0.113.9", True),
        ("office", False),
        ("127.0.0.1/33", False),
        ("1.2.3.4/255.255.255.0", False),
        ("1.2.3.4/08", False),
        ("10.0.0.1 {$PORTAL_ALLOWED_IPS}", False),
        ("0.0.0.0/0", False),
        ("203.0.113.9 ::/0", False),
    ],
)
def test_a_deploy_refuses_addresses_the_web_server_could_not_read(value, ok, tmp_path):
    """One bad entry stops Caddy from starting, and the portal, website and demo with it."""
    script = tmp_path / "check.sh"
    script.write_text(_address_check(), encoding="utf-8")
    done = subprocess.run(  # noqa: S603
        [shutil.which("bash"), str(script)],
        env={**os.environ, "ASSISTANT_IPS": value},
        capture_output=True,
        text=True,
    )
    assert (done.returncode == 0) == ok, done.stderr
    assert all(entry not in done.stderr for entry in value.replace(",", " ").split())  # never printed
