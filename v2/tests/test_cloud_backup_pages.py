"""Connecting cloud storage and the recovery key on Settings > Backups (web/backup_pages.py)."""

import json

import pytest

from officesentry import backup_copies, backups, cloud_backups, cloud_log, permissions, roles, tasks, tenant_keys
from officesentry.crypto import Vault
from officesentry.web import appearance
from tests.conftest import PASSWORD, login, make_user
from tests.test_backup_page import worker  # noqa: F401 (a fixture)
from tests.test_confirm_first import asking  # noqa: F401 (a fixture)
from tests.test_public_demo import demo_app  # noqa: F401 (a fixture)

SECRET = "StorageSecretKey9f3kQz"
PAGES = (
    ("get", "/cloud"),
    ("post", "/cloud"),
    ("post", "/cloud/check"),
    ("post", "/cloud/test"),
    ("post", "/cloud/send"),
    ("post", "/cloud/off"),
    ("post", "/cloud/log"),
    ("post", "/cloud/log/off"),
    ("post", "/cloud/stop"),
    ("get", "/recovery-key"),
    ("post", "/recovery-key"),
)


@pytest.fixture
def form(worker, client, db, cfg):  # noqa: F811
    """What the connect page sends, from an Administrator, once the worker has published its key."""
    tenant_keys.seal_everything(db, Vault(cfg.encryption_keys, tenant_keys.read(worker)))
    make_user(db, "admin")
    login(client, "admin")
    return {
        "endpoint": "s3.eu-central-003.backblazeb2.com/",
        "bucket": "msp-backups",
        "region": "",
        "key_id": "0031234567890ab",
        "secret": SECRET,
        "recovery_public": cloud_backups.new_identity()[1],
    }


def _connect(client, form, **changes):
    return client.post("/admin/backups/cloud", data=form | changes)


def _actions(db):
    return [r[0] for r in db.execute("SELECT action FROM audit_log WHERE action LIKE 'backup_%' ORDER BY id")]


def test_connecting_saves_what_was_typed_and_has_the_worker_check_it(form, client, db, cfg):
    assert "Connect cloud storage" in client.get("/admin/backups").get_data(as_text=True)
    assert _connect(client, form).headers["Location"] == "/admin/backups"
    d = cloud_backups.destination(db)
    assert (d["endpoint"], d["region"], d["provider"]) == (
        "https://s3.eu-central-003.backblazeb2.com",
        "eu-central-003",
        "b2",
    )
    assert d["recovery_public"] == form["recovery_public"] and tenant_keys.is_sealed(d["secret_enc"])
    assert [t["key"] for t in db.execute("SELECT key FROM tasks WHERE kind = 'cloud_backup'")] == ["backup:cloud"]
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'backup_cloud_connected'").fetchone()[0]
    assert detail == "msp-backups at https://s3.eu-central-003.backblazeb2.com"
    for page in ("/admin/backups", "/admin/backups/cloud", "/admin/backups/recovery-key"):
        text = client.get(page).get_data(as_text=True)
        assert SECRET not in text and d["secret_enc"] not in text
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Backblaze B2" in page and "Bucket: msp-backups" in page  # what to keep with the recovery key


def test_the_page_comes_back_without_the_secret_when_somethings_wrong(form, client, db):
    right = form["recovery_public"]
    mistyped = right[:-1] + ("p" if right.endswith("q") else "q")
    for changes, says in (
        ({"endpoint": "http://storage.example"}, "starts with https://"),
        ({"endpoint": "https://storage.example/bucket"}, "Use only the server"),
        ({"bucket": "Not A Bucket"}, "isn&#39;t a bucket name"),
        ({"key_id": "a b"}, "Enter the key ID"),
        ({"secret": ""}, "Enter the secret key"),
        ({"recovery_public": ""}, "It starts with age1"),
        ({"recovery_public": mistyped}, "typing mistake"),
    ):
        answer = _connect(client, form, **changes)
        text = answer.get_data(as_text=True)
        assert answer.status_code == 400 and says in text and SECRET not in text, changes
        assert "msp-backups" in text or "bucket" in changes  # what isn't secret needn't be typed again
    assert cloud_backups.destination(db) is None and _actions(db) == []


def test_a_private_key_sent_by_mistake_is_neither_kept_nor_shown(form, client, db):
    private = cloud_backups.new_identity()[0]
    answer = _connect(client, form, recovery_public=private)
    assert answer.status_code == 400 and private not in answer.get_data(as_text=True)
    _connect(client, form)
    answer = client.post("/admin/backups/recovery-key", data={"recovery_public": private})
    assert answer.status_code == 400 and private not in answer.get_data(as_text=True)
    assert private not in "\n".join(db.iterdump())


def test_the_storage_key_is_kept_only_for_the_storage_it_was_saved_for(form, client, db):
    _connect(client, form)
    was = cloud_backups.destination(db)
    assert _connect(client, form, secret="", region="").status_code == 302
    now = cloud_backups.destination(db)
    assert (now["secret_enc"], now["folder"]) == (was["secret_enc"], was["folder"])
    answer = _connect(client, form, secret="", endpoint="https://s3.evil.example")
    assert answer.status_code == 400 and "only works for the storage it was saved for" in answer.get_data(as_text=True)
    # The connect page never changes the recovery key: that's on its own page, and in the activity log by name.
    _connect(client, form, recovery_public=cloud_backups.new_identity()[1])
    assert cloud_backups.destination(db)["recovery_public"] == form["recovery_public"]


def test_the_page_says_for_a_day_that_it_was_turned_on(form, client, db, worker):  # noqa: F811
    _connect(client, form)
    backup_copies.make(db, worker, "asked")
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    db.execute("DELETE FROM tasks")
    page = " ".join(client.get("/admin/backups").get_data(as_text=True).split())
    assert "Cloud backups were turned on" in page and "The first copy goes to Backblaze B2 on" in page
    assert "Until then nothing is sent, and backups go on being made on this server" in page
    assert "docker compose exec worker python -m officesentry cloud-send-now" in page
    # One press, and no password: it only keeps data from leaving.
    assert client.post("/admin/backups/cloud/stop").status_code == 302
    assert cloud_backups.destination(db) is None and _actions(db)[-1] == "backup_cloud_stopped"
    assert client.post("/admin/backups/cloud/stop").status_code == 404
    # Once copies go there, turning them off takes the password.
    _connect(client, form)
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    cloud_backups.skip_wait(db, worker, cloud_backups.destination(db))
    client.post("/admin/backups/cloud/stop")
    assert cloud_backups.destination(db) is not None
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Stop cloud backups" not in page and "cloud-send-now" not in page


def test_the_button_in_the_alert_stops_it_without_signing_in(form, client, db, worker):  # noqa: F811
    _connect(client, form)
    cloud = cloud_backups.notice(db, worker, cloud_backups.destination(db))
    path = f"/admin/backups/stop/{cloud_backups.stop_code(worker, cloud)}"
    anyone = client.application.test_client()
    assert anyone.get(path[:-1] + "0").status_code == 404 or path.endswith("0")
    page = anyone.get(path).get_data(as_text=True)
    assert "Stop cloud backups?" in page and "msp-backups" not in page
    assert cloud_backups.destination(db) is not None  # a mail filter opening the link changes nothing
    assert "are stopped" in anyone.post(path).get_data(as_text=True)
    assert cloud_backups.destination(db) is None and _actions(db)[-1] == "backup_cloud_stopped"
    assert anyone.post(path).status_code == 404
    # It's over once copies go there.
    _connect(client, form)
    cloud = cloud_backups.notice(db, worker, cloud_backups.destination(db))
    cloud_backups.skip_wait(db, worker, cloud_backups.destination(db))
    assert anyone.post(f"/admin/backups/stop/{cloud_backups.stop_code(worker, cloud)}").status_code == 404
    assert cloud_backups.destination(db) is not None


def test_back_up_now_says_where_to(form, client, db, worker, monkeypatch):  # noqa: F811
    stamps = iter(("20261223-033100", "20261223-101500", "20261223-111500"))
    monkeypatch.setattr(backups, "_stamp", lambda: next(stamps))

    def page():
        return " ".join(client.get("/admin/backups").get_data(as_text=True).split())

    backup_copies.make(db, worker, "asked")  # the night's, which was due
    assert "Server only" not in page() and "Back up now</button>" in page()  # one plain button without cloud storage
    client.post("/admin/backups/now", data={"where": "server"})
    assert db.execute("SELECT payload FROM tasks WHERE kind = 'backup'").fetchone()[0] == "{}"
    db.execute("DELETE FROM tasks")

    _connect(client, form)
    db.execute("DELETE FROM tasks")
    cloud_backups.notice(db, worker, cloud_backups.destination(db))
    text = page()
    assert "Server and cloud</strong>" in text and "Nothing goes to Backblaze B2 until" in text
    assert "Send the newest to the cloud" not in text  # it can't go yet
    cloud_backups.skip_wait(db, worker, cloud_backups.destination(db))
    text = page()
    assert "Saved on this server, then sent to Backblaze B2." in text and "Send the newest to the cloud" in text

    client.post("/admin/backups/now", data={"where": "server"})
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'backup_requested' ORDER BY id DESC").fetchone()[0]
    assert detail == "on this server only"
    monkeypatch.setattr(cloud_backups, "due", lambda *a: None)
    tasks.drain(None, db, None, worker)
    text = page()
    assert "Server only<div" in text and "Isn't sent to the cloud" in text
    assert client.post("/admin/backups/cloud/send").status_code == 302
    assert json.loads(db.execute("SELECT payload FROM tasks ORDER BY id DESC").fetchone()[0]) == {"asked": "copy"}


def test_testing_a_copy_is_noted_and_not_repeated_at_once(form, client, db, monkeypatch):
    _connect(client, form)
    db.execute("DELETE FROM tasks")
    assert client.post("/admin/backups/cloud/test").status_code == 302
    assert json.loads(db.execute("SELECT payload FROM tasks").fetchone()[0]) == {"asked": "test"}
    assert _actions(db)[-1] == "backup_test_requested"
    db.execute("DELETE FROM tasks")
    monkeypatch.setattr(cloud_backups, "just_tested", lambda *a: True)
    answer = client.post("/admin/backups/cloud/test", follow_redirects=True).get_data(as_text=True)
    assert "passed its test less than an hour ago" in answer
    assert not db.execute("SELECT 1 FROM tasks").fetchone() and _actions(db).count("backup_test_requested") == 1


def test_the_page_and_the_note_name_the_key_in_use(form, client, db):
    _connect(client, form)
    end = form["recovery_public"][-12:]
    code = f"{end[:4]}-{end[4:8]}-{end[8:]}"
    page = client.get("/admin/backups").get_data(as_text=True)
    assert f'<dd class="mono">{code}</dd>' in page and f"Key code: {code}\n" in page
    # A new key's code is filled in by the browser that makes it.
    page = client.get("/admin/backups/recovery-key").get_data(as_text=True)
    assert "Key code: {code}\n" in page and code not in page


def test_a_new_recovery_key_is_kept_when_the_reason_is_missing(form, client, db):
    _connect(client, form)
    private, new = cloud_backups.new_identity()
    answer = client.post("/admin/backups/recovery-key", data={"recovery_public": new})
    assert answer.status_code == 400 and f'value="{new}"' in answer.get_data(as_text=True)


def test_a_new_recovery_key_needs_a_reason(form, client, db):
    _connect(client, form)
    new = cloud_backups.new_identity()[1]
    right = {"recovery_public": new, "why": "leaked"}
    for data in (right | {"recovery_public": "age1"}, right | {"why": ""}):
        assert client.post("/admin/backups/recovery-key", data=data).status_code == 400
    assert cloud_backups.destination(db)["recovery_public"] == form["recovery_public"]
    assert client.post("/admin/backups/recovery-key", data=right).status_code == 302
    d = cloud_backups.destination(db)
    assert (d["recovery_public"], d["old_key_leaked"]) == (new, 1)
    assert _actions(db)[-1] == "backup_recovery_key_changed"


def test_turning_it_off_forgets_the_storage_key(form, client, db):
    _connect(client, form)
    client.post("/admin/backups/cloud/off")
    assert cloud_backups.destination(db) is None and _actions(db)[-1] == "backup_cloud_disconnected"
    assert client.post("/admin/backups/cloud/check").status_code == 404
    assert client.get("/admin/backups/recovery-key").status_code == 404


@pytest.mark.parametrize("design", ["compare", "previous"])
def test_the_pages_open_in_both_layouts_for_someone_who_confirmed_long_ago(form, client, db, asking, design):  # noqa: F811
    _connect(client, form)  # from the portal that doesn't ask
    browser = asking.test_client()
    login(browser, "admin")
    browser.post("/account/appearance", data={"theme": "light", "accent": "ink", "design": design})
    db.execute("UPDATE sessions SET confirmed_at = '2020-01-01T00:00:00Z'")
    for path in ("", "/cloud", "/recovery-key"):
        page = browser.get(f"/admin/backups{path}")
        assert page.status_code == 200 and 'class="settings-back" href="/admin/settings"' in page.text, path
        assert f'data-design="{appearance.Look("", "", design).layout}"' in page.text
    assert 'name="confirm_password"' in browser.get("/admin/backups/cloud").text


def test_every_change_is_confirmed_with_the_password_first(form, client, db, asking):  # noqa: F811
    """And a form that would be refused is refused at once, so the page that asks never holds a private key."""
    browser = asking.test_client()
    login(browser, "admin")
    private, new = cloud_backups.new_identity()
    asks = "To change where backups go"
    text = _connect(browser, form, recovery_public=private).get_data(as_text=True)
    assert asks not in text and private not in text
    assert 'name="confirm_password"' in browser.get("/admin/backups/cloud").get_data(as_text=True)
    text = _connect(browser, form).get_data(as_text=True)
    assert asks in text and SECRET not in text and "secret key, again" in text and "msp-backups" in text
    assert asks in _connect(browser, form, confirm_password="wrong").get_data(as_text=True)
    assert cloud_backups.destination(db) is None
    _connect(client, form)  # from the portal that doesn't ask
    text = browser.post("/admin/backups/recovery-key", data={"recovery_public": private}).get_data(as_text=True)
    assert "To change the recovery key" not in text and private not in text
    for path, data, what in (
        ("recovery-key", {"recovery_public": new, "why": "lost"}, "change the recovery key"),
        ("cloud/off", {}, "turn off cloud backups"),
        ("schedule", {"times": "1", "first": "01:00", "keep": "14"}, "change when backups are made"),
    ):
        assert f"To {what}." in browser.post(f"/admin/backups/{path}", data=data).get_data(as_text=True)
    assert cloud_backups.destination(db)["recovery_public"] == form["recovery_public"]
    assert _connect(browser, form, confirm_password=PASSWORD).status_code == 302  # and then not again for a while
    assert browser.post("/admin/backups/cloud/off").status_code == 302
    assert cloud_backups.destination(db) is None


def test_only_an_administrator_changes_where_backups_go(form, client, db):
    _connect(client, form)
    client.post("/logout")
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    assert [getattr(client, m)(f"/admin/backups{p}").status_code for m, p in PAGES] == [403] * len(PAGES)
    client.post("/logout")
    ops = roles.create(db, "test", "Ops", "", permissions.STAFF, permissions.ALL_CLIENTS, {"system.manage"})
    uid = make_user(db, "ops", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (ops, uid))
    login(client, "ops")
    page = client.get("/admin/backups").get_data(as_text=True)
    assert (
        "Backblaze B2" in page and "/admin/backups/cloud/off" not in page and "/admin/backups/recovery-key" not in page
    )
    assert [getattr(client, m)(f"/admin/backups{p}").status_code for m, p in PAGES] == [
        403,
        403,
        302,
        302,
        302,
        403,
        403,
        403,
        403,
        403,
        403,
    ]


def test_the_public_demo_changes_nothing(db, demo_app):  # noqa: F811
    form = {"provider": "b2", "endpoint": "https://s3.x.example", "region": "x", "bucket": "msp-backups", "key_id": "K"}
    form["recovery_public"] = cloud_backups.new_identity()[1]
    cloud_backups.save(db, demo_app.extensions["officesentry.vault"], form, SECRET, "x")
    was = tuple(cloud_backups.destination(db))
    visitor = demo_app.test_client()
    for method, page in PAGES:
        assert getattr(visitor, method)(f"/admin/backups{page}", data=form).status_code in (302, 403), page
    assert tuple(cloud_backups.destination(db)) == was


def test_what_the_worker_published_is_shown_as_text(form, client, db, worker):  # noqa: F811
    """The portal can write that setting, so nothing in it is trusted to be what the worker would write."""
    _connect(client, form)
    backup_copies.make(db, worker, "asked")
    found = json.loads(db.execute("SELECT value FROM settings WHERE key = 'backup.copies'").fetchone()[0])
    found["cloud"] = {
        "for": cloud_backups.fingerprint(cloud_backups.destination(db)),
        "since": "2026-12-23T00:00:00Z",
        "wait_from": "2026-12-23T00:00:00Z",
        "ready": False,
        "reader": None,
        "recovery": "x",
        "last": {"ok": False, "at": "x", "error": "<script>1</script>"},
        "check": {"ok": True, "protected": False, "at": "2026-12-23T00:00:00Z", "why": "<script>2</script>"},
        "copies": [{"name": "<script>3</script>", "made_at": "2026-12-23T00:00:00Z", "bytes": 5, "until": "x"}],
    }
    backup_copies.store_setting(db, "backup.copies", json.dumps(found))
    answer = client.get("/admin/backups")
    text = answer.get_data(as_text=True)
    assert answer.status_code == 200 and "&lt;script&gt;1" in text and "&lt;script&gt;2" in text
    assert not any(f"<script>{n}" in text for n in (1, 2, 3))
    good = found["cloud"]
    for cloud in ([], "x", *(good | bad for bad in ({"copies": 3}, {"check": "x"}, {"copies": [1]}, {"since": None}))):
        backup_copies.store_setting(db, "backup.copies", json.dumps(found | {"cloud": cloud}))
        assert client.get("/admin/backups").status_code == 200, cloud


def test_the_activity_logs_copy_is_turned_on_and_off_by_an_administrator(form, client, db, cfg, worker):  # noqa: F811
    assert "Copy of the activity log" not in client.get("/admin/backups").get_data(as_text=True)
    assert client.post("/admin/backups/cloud/log").status_code == 404  # there's nowhere for it to go
    _connect(client, form)
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Only your recovery key opens it" in page and "names of people and clients you delete here" in page
    assert client.post("/admin/backups/cloud/log").headers["Location"] == "/admin/backups"
    client.post("/admin/backups/cloud/log")  # pressed twice
    assert cloud_log.wanted(db) and _actions(db) == ["backup_cloud_connected", "backup_cloud_log_on"]
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Nothing yet" in page and "/admin/backups/cloud/log/off" in page
    client.post("/admin/backups/cloud/log/off")
    assert not cloud_log.wanted(db) and _actions(db)[-1] == "backup_cloud_log_off"
    client.post("/admin/backups/cloud/log")
    client.post("/admin/backups/cloud/off")
    assert not cloud_log.wanted(db)  # other storage is asked about again
