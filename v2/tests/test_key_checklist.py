"""The checklist for replacing every key: nothing secret is missing from it, and a step is done only when the old key
no longer works."""

from __future__ import annotations

import json
import re

import pytest

from officesentry import (
    backup_signing,
    key_checklist,
    outside_services,
    own_app,
    reset_access,
    secret_tokens,
    store,
    tenant_keys,
    totp,
)
from officesentry.__main__ import ENCRYPTED_COLUMNS, ENCRYPTED_SETTINGS, main
from officesentry.config import load_config, new_secrets
from officesentry.db import audit
from tests.conftest import PASSWORD, login, make_user
from tests.graphdata import OUR_APP

NEW = "CD" * 20


def _set(db, **settings):
    for key, value in settings.items():
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key.replace("__", "."), value))


@pytest.fixture(autouse=True)
def service(monkeypatch):
    """A connected service, whichever integrations there are."""
    one = outside_services.Service("docs", "Docs", ("Make a new key there.",), "system.status", "The Docs API key")
    monkeypatch.setitem(outside_services.SERVICES, "docs", one)


def _everything(db, vault):
    """An installation with everything set up."""
    enc = vault.encrypt("x")
    _set(
        db,
        smtp_password_enc=enc,
        graph_secret_enc=enc,
        graph_key_enc=enc,
        alerts__url_enc=enc,
        alerts__secret_enc=enc,
        autotask__secret_enc=enc,
        autotask__code_enc=enc,
        autotask__username="api@msp.example",
        sso_client_id="app",
        sso_key_enc=enc,
        health__token_hash="h",
    )
    _cloud(db)
    outside_services.save_key(db, vault, "docs", "api_key", "https://docs.example", "x")


def _cloud(db, recovery="age1old", key="OLD"):
    """Backups going to cloud storage, with this recovery key and this storage key."""
    db.execute("DELETE FROM backup_destinations")
    values = {"provider": "other", "endpoint": "https://s3.example.com", "bucket": "copies", "key_id": key}
    values |= {"recovery_public": recovery, "secret_enc": "x"}
    for _, name, kind, required, default, _ in db.execute("PRAGMA table_info(backup_destinations)").fetchall():
        if required and default is None and name not in values:
            values[name] = 1 if kind == "INTEGER" else "x"
    marks = ", ".join("?" * len(values))
    db.execute(f"INSERT INTO backup_destinations ({', '.join(values)}) VALUES ({marks})", (*values.values(),))


def _state(db, key) -> key_checklist.Line:
    return next(x for x in key_checklist.lines(db, key_checklist.current(db)) if x.step.key == key)


@pytest.fixture
def started(db, two_tenants):
    key_checklist.start(db, key_checklist.SERVER, "admin")


# -- Nothing is forgotten -------------------------------------------------------------------------------------------


def test_everything_secret_has_a_step(db, vault, connection_id, tmp_path, monkeypatch):
    """Something new that's encrypted, a new kind of token or a new entry in a key file fails this until a step in
    ``key_checklist.steps`` says it covers it."""
    _everything(db, vault)
    path = tmp_path / "tenant-keys.json"
    tenant_keys.write_file(path, [tenant_keys.new_key()], exclusive=True)
    cfg = load_config(data_dir=tmp_path / "d", tenant_keys_file=path)
    backup_signing.ensure(cfg)
    keys = tenant_keys.read(cfg)
    monkeypatch.setattr(tenant_keys, "published", lambda conn: keys.public)
    held = {
        *(f"column {t}.{c}" for t, _k, c in ENCRYPTED_COLUMNS),
        *(f"setting {k}" for k in ENCRYPTED_SETTINGS),
        *(f"file {k}" for k in json.loads(path.read_text(encoding="utf-8"))),
        *(f"file {k}" for k in new_secrets()),
        *(f"token {k}" for k in secret_tokens.KINDS),
    }
    covered = {c for s in key_checklist.steps(db, "", {}) for c in s.covers} | set(key_checklist.SHORT_LIVED)
    covered |= set(key_checklist.OPENS_NOTHING)
    assert held - covered == set()
    assert covered - held == {"setting health.token_hash"}  # only its hash is kept


def test_every_app_has_a_step_for_its_certificate(db, connection_id):
    for kind in (store.AUDIT, store.DEFENDER):
        db.execute(
            "INSERT INTO app_connections (name, client_id, thumbprint, kind, cert_pem, key_enc, not_after, created_at)"
            " VALUES (?1, ?1, 'x', ?1, 'x', 'x', 'x', 'x')",
            (kind,),
        )
    steps = [s for s in key_checklist.steps(db, "", {}) if s.key.startswith("certificate:")]
    assert len(steps) == 3 and len({s.title for s in steps}) == 3


def test_the_order_puts_what_opens_the_rest_first(db, vault, connection_id):
    _everything(db, vault)
    found = key_checklist.steps(db, "", {})
    groups = [s.group for s in found]
    assert groups == sorted(groups, key=list(key_checklist.GROUPS).index)
    assert [s.key for s in found][:3] == ["hosting", "ssh", "github"]
    assert len({s.key for s in found}) == len(found)


def test_only_what_is_set_up_is_listed(db, connection_id):
    keys = {s.key for s in key_checklist.steps(db, "", {})}
    assert not keys & {"sso", "mail_secret", "mail_certificate", "smtp", "webhook", "autotask", "monitoring", "worker"}


# -- Done means that the old one no longer works -----------------------------------------------------------------------


def _looked(db, tenant_id, certificates, at="2999-01-01T00:00:00Z"):
    """The nightly look at the app registration."""
    store.enqueue_run(db, tenant_id, own_app.COLLECTOR)
    run = store.claim_next_run(db)["id"]
    store.add_objects(
        db, run, own_app.STATUS, [(OUR_APP, {"registration": own_app.READ, "certificates": certificates})]
    )
    db.execute("UPDATE runs SET status = 'succeeded', finished_at = ? WHERE id = ?", (at, run))


def _switch(db, connection_id):
    old = db.execute("SELECT thumbprint FROM app_connections WHERE id = ?", (connection_id,)).fetchone()[0]
    db.execute(
        "UPDATE app_connections SET old_thumbprint = thumbprint, thumbprint = ?, switched_at = '2990-01-01T00:00:00Z'"
        " WHERE id = ?",
        (NEW, connection_id),
    )
    return old


def test_a_certificate_cant_be_ticked_while_the_old_one_is_in_use(db, started, connection_id):
    key = f"certificate:{connection_id}"
    with pytest.raises(key_checklist.ChecklistError, match="Still the certificate"):
        key_checklist.mark(db, key, "done", "admin")
    _switch(db, connection_id)
    assert _state(db, key).state == "open"  # a new one alone isn't enough
    key_checklist.mark(db, key, "done", "sam")
    assert (_state(db, key).state, _state(db, key).by) == ("done", "sam")


def test_a_certificate_still_in_entra_isnt_done_whatever_was_ticked(db, started, connection_id, two_tenants):
    key = f"certificate:{connection_id}"
    old = _switch(db, connection_id)
    key_checklist.mark(db, key, "done", "sam")
    _looked(db, two_tenants[0], [NEW, old.upper()])
    assert _state(db, key).state == "open"
    with pytest.raises(key_checklist.ChecklistError, match="still in Entra"):
        key_checklist.mark(db, key, "done", "sam")
    _looked(db, two_tenants[0], [NEW])
    line = _state(db, key)
    assert (line.state, line.by, line.step.seen.text) == ("done", "", "The old one is gone from Entra")


def test_a_look_from_before_the_switch_proves_nothing(db, started, connection_id, two_tenants):
    _switch(db, connection_id)
    _looked(db, two_tenants[0], [NEW], at="2980-01-01T00:00:00Z")
    assert _state(db, f"certificate:{connection_id}").state == "open"
    _looked(db, two_tenants[0], None)  # one that couldn't be read
    assert _state(db, f"certificate:{connection_id}").state == "open"


def test_resetting_every_sign_in_ticks_itself(db, vault, started):
    totp.recovery_key(db, vault)
    with pytest.raises(key_checklist.ChecklistError):
        key_checklist.mark(db, "sign_ins", "done", "admin")
    reset_access.reset_every_sign_in(db, "admin")
    assert _state(db, "sign_ins").state == "done"
    assert not db.execute("SELECT 1 FROM settings WHERE key = ?", (totp.KEY_SETTING,)).fetchone()


def test_new_keys_on_the_server_tick_themselves(cfg, db, started, monkeypatch):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    assert _state(db, "encryption").state == "open"
    main(["rotate-keys", "--new"])
    assert _state(db, "encryption").state == "done"


def test_the_workers_keys_tick_once_both_are_changed(cfg, db, vault, two_tenants, tmp_path, monkeypatch):
    path = tmp_path / "tenant-keys.json"
    tenant_keys.write_file(path, [tenant_keys.new_key()], exclusive=True)
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(path))
    worker = load_config(data_dir=cfg.data_dir, tenant_keys_file=path)
    vault.tenant_keys = tenant_keys.open_for_worker(db, worker)
    tenant_keys.seal_everything(db, vault)
    backup_signing.ensure(worker)
    key_checklist.start(db, key_checklist.LEAK, "admin")
    with pytest.raises(key_checklist.ChecklistError, match="Still the key"):
        key_checklist.mark(db, "worker", "done", "admin")
    main(["rotate-keys", "--new"])
    line = _state(db, "worker")
    assert (line.state, line.by) == ("done", "")


def test_the_cloud_backups_two_keys_cant_be_ticked_while_theyre_the_old_ones(db, two_tenants):
    _cloud(db)
    key_checklist.start(db, key_checklist.SERVER, "admin")
    first = [s.key for s in key_checklist.steps(db, "", {}) if s.group == key_checklist.KEYS]
    assert first[0] == "recovery"  # each copy holds the server's own keys, so it goes before them
    for key in ("recovery", "cloud_storage"):
        with pytest.raises(key_checklist.ChecklistError, match="Still the key"):
            key_checklist.mark(db, key, "done", "admin")
    _cloud(db, recovery="age1new", key="NEW")
    for key in ("recovery", "cloud_storage"):
        assert _state(db, key).state == "open"  # the old copies, and the old key at the provider, are for a person
        key_checklist.mark(db, key, "done", "admin")
        assert _state(db, key).state == "done"


def test_what_happened_before_the_start_doesnt_count(db, two_tenants):
    audit(db, "cli", "keys_rotated")
    db.execute("UPDATE audit_log SET ts = '2020-01-01T00:00:00Z'")
    key_checklist.start(db, key_checklist.ROUTINE, "admin")
    assert _state(db, "encryption").state == "open"


# -- One at a time, and kept --------------------------------------------------------------------------------------


def test_one_at_a_time(db, started):
    with pytest.raises(key_checklist.ChecklistError, match="already"):
        key_checklist.start(db, key_checklist.LEAK, "sam")
    assert db.execute("SELECT COUNT(*) FROM key_replacements").fetchone()[0] == 1


def test_a_closed_one_keeps_what_was_left(db, started):
    key_checklist.mark(db, "ssh", "done", "sam")
    key_checklist.mark(db, "github", "left_out", "sam")
    assert key_checklist.finish(db, "admin") is False
    [old] = key_checklist.past(db)
    stood = {r["title"]: r["state"] for r in old["record"]}
    assert stood["The server's SSH keys"] == "done" and stood["The hosting account"] == "open"
    assert key_checklist.current(db) is None


def test_no_secret_or_key_is_stored_or_shown(client, db, vault, connection_id, two_tenants):
    _everything(db, vault)
    make_user(db, "boss")
    login(client, "boss")
    client.post("/admin/trouble/keys/start", data={"reason": "leak"})
    page = client.get("/admin/trouble/keys").get_data(as_text=True)
    stored = [r["value"] for r in db.execute("SELECT value FROM settings WHERE key LIKE '%\\_enc' ESCAPE '\\'")]
    row = db.execute("SELECT baseline FROM key_replacements").fetchone()[0]
    key = db.execute("SELECT key_enc FROM app_connections").fetchone()[0]
    for value in {*stored, key, PASSWORD}:
        assert value not in page and value not in row


# -- The page -----------------------------------------------------------------------------------------------------


def test_the_way_in_leaves_the_shortcuts_box_its_id(client, db, vault, two_tenants):
    """keys.js finds the box "?" opens by its ID, and takes the first thing on the page that has it."""
    make_user(db, "boss")
    login(client, "boss")
    page = client.get("/admin/trouble").get_data(as_text=True)
    assert "Replace every key" in page and page.count('id="keys"') == 1


def test_the_page_from_start_to_finish(client, db, vault, two_tenants):
    _everything(db, vault)
    make_user(db, "boss")
    login(client, "boss")
    assert "Start the checklist" in client.get("/admin/trouble/keys").get_data(as_text=True)
    client.post("/admin/trouble/keys/start", data={"reason": "nonsense"})
    assert key_checklist.current(db) is None
    client.post("/admin/trouble/keys/start", data={"reason": "server"})
    page = client.get("/admin/trouble/keys").get_data(as_text=True)
    assert "Do this on a new server" in page and "--distrust-old-backups" in page
    for link in re.findall(r'<a class="btn sm" href="([^"]+)"', page):
        assert client.get(link).status_code == 200, link
    client.post("/admin/trouble/keys/mark", data={"step": "ssh", "state": "done"})
    client.post("/admin/trouble/keys/mark", data={"step": "nope", "state": "done"})
    assert "Only new SSH keys can sign in to the server: boss" in client.get("/admin/trouble/keys").get_data(True)
    client.post("/admin/trouble/keys/mark", data={"step": "ssh", "state": "open"})
    assert _state(db, "ssh").state == "open"
    client.post("/admin/trouble/keys/finish")
    assert "not done" in client.get("/admin/trouble/keys").get_data(as_text=True)
    actions = {r[0] for r in db.execute("SELECT action FROM audit_log WHERE action LIKE 'key_%'")}
    assert actions == {"key_checklist_started", "key_step_done", "key_step_reopened", "key_checklist_finished"}


def test_a_yearly_change_keeps_trusting_old_backups(db, two_tenants):
    key_checklist.start(db, key_checklist.ROUTINE, "admin")
    assert "--distrust" not in _state(db, "encryption").step.command


@pytest.mark.parametrize("role", ["analyst", "client"])
def test_only_administrators_open_it(app, db, role, two_tenants):
    make_user(db, "other", role=role, all_tenants=role != "client", tenants=two_tenants[:1])
    c = app.test_client()
    login(c, "other")
    assert c.get("/admin/trouble/keys").status_code in (403, 404)
    assert c.post("/admin/trouble/keys/start", data={"reason": "leak"}).status_code in (403, 404)


def test_a_new_key_for_a_connected_service_is_seen(db, vault, two_tenants):
    outside_services.save_key(db, vault, "docs", "api_key", "https://docs.example", "x")
    key_checklist.start(db, key_checklist.SERVER, "admin")
    assert _state(db, "service_docs").step.seen.blocks
    outside_services.save_key(db, vault, "docs", "api_key", "https://docs.example", "y")
    assert not _state(db, "service_docs").step.seen.blocks
