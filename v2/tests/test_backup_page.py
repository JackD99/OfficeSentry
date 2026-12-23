"""Settings > Backups (web/backup_pages.py)."""

import copy as copying
import json

import pytest

from officesentry import backup_copies, backups, permissions, roles, tasks, tenant_keys
from tests.conftest import login, make_user


@pytest.fixture
def worker(cfg, db, two_tenants, tmp_path):
    own = copying.copy(cfg)
    own.tenant_keys_file = tmp_path / "tenant-keys" / tenant_keys.FILE_NAME
    tenant_keys.write_file(own.tenant_keys_file, [tenant_keys.new_key()])
    own.backup_cron = cfg.backup_cron = "30 3 * * *"
    return own


def _page(client):
    return client.get("/admin/backups").get_data(as_text=True)


def test_back_up_now_queues_one_backup_and_shows_it(worker, client, db, monkeypatch):
    stamps = iter(("20261223-033100", "20261223-101500"))  # not both in the same second
    monkeypatch.setattr(backups, "_stamp", lambda: next(stamps))
    make_user(db, "admin")
    login(client, "admin")
    assert "No copies yet" in _page(client)
    backup_copies.make(db, worker, "asked")  # the night's, which was due
    for _ in range(3):  # pressed again while it's waiting
        assert client.post("/admin/backups/now").status_code == 302
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'backup'").fetchone()[0] == 1
    assert client.get("/admin/backups/progress").json == {"done": False}
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'backup_requested'").fetchone()[0] == 1
    tasks.drain(None, db, None, worker)
    assert client.get("/admin/backups/progress").json == {"done": True}
    page = _page(client)
    assert "2 copies, newest first" in page and "Made by hand" in page and "Good" in page
    # Nothing to download, and nothing about the worker's key.
    name = backup_copies.published(db)["copies"][-1]["name"]
    assert f'href="/data/backups/{name}' not in page and "backup_signing" not in page
    assert client.get(f"/admin/backups/{name}").status_code == 404


def test_the_page_says_what_was_changed_or_not_made_by_the_worker(worker, client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    dest, _ = backup_copies.make(db, worker, "scheduled")
    (cfg.data_dir / "backups" / "officesentry-<script>.db.gz").write_bytes(b"planted")
    dest.write_bytes(b"changed")
    backup_copies.look(db, worker)
    page = _page(client)
    assert "The newest backup was changed after it was made" in page and "Changed since it was made" in page
    assert "1 other file in the backups folder" in page and "officesentry-&lt;script&gt;.db.gz" in page
    db.execute("UPDATE settings SET value = '[1]' WHERE key = 'backup.copies'")
    assert client.get("/admin/backups").status_code == 200


def test_an_administrator_changes_the_schedule(worker, client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    form = {"times": "2", "first": "14:15", "keep": "14"}
    assert backup_copies.cron(db, cfg) == "30 3 * * *"
    client.post("/admin/backups/schedule", data=form)
    assert backup_copies.cron(db, worker) == "15 2,14 * * *" and backup_copies.keep(db, worker) == 14
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'backup_schedule_updated'").fetchone()[0]
    assert detail == "backs up every day at 02:15 and 14:15; keeps 14 copies (was 7)"
    page = _page(client)
    assert "Every day at 02:15 and 14:15" in page and 'value="02:15"' in page
    for bad in ({"times": "3"}, {"first": "25:00"}, {"keep": "0"}, {"keep": "1"}, {"times": ""}):
        client.post("/admin/backups/schedule", data={**form, **bad})
        assert backup_copies.cron(db, cfg) == "15 2,14 * * *" and backup_copies.keep(db, cfg) == 14


def test_who_can_do_what(worker, client, db):
    """System covers looking and backing up; only an Administrator changes the schedule."""
    paths = (("get", ""), ("get", "/progress"), ("post", "/now"), ("post", "/schedule"))
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    assert [getattr(client, m)(f"/admin/backups{p}").status_code for m, p in paths] == [403] * 4
    client.post("/logout")
    ops = roles.create(db, "test", "Ops", "", permissions.STAFF, permissions.ALL_CLIENTS, {"system.manage"})
    uid = make_user(db, "ops", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (ops, uid))
    login(client, "ops")
    page = _page(client)
    assert "Back up now" in page and 'name="keep"' not in page and "An Administrator can change this" in page
    assert [getattr(client, m)(f"/admin/backups{p}").status_code for m, p in paths] == [200, 200, 302, 403]


def test_the_portal_cannot_keep_the_schedule_from_firing(worker, db, cfg):
    """The setting is only ever a schedule that runs every day, however it got into the database."""
    for bad in ("off", "0 0 1 1 *", "* * * * *", "99 3 * * *", "0 3 * * * *", json.dumps({"a": 1}), "0 24 * * *"):
        backup_copies.store_setting(db, backup_copies.CRON, bad)
        assert backup_copies.cron(db, worker) == "30 3 * * *"
