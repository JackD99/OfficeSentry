"""The restore pages (web/restore_pages.py), with the worker's part done in between."""

import html
import json
import re

import pytest

from officesentry import autotask, backup_copies, carry_over, gate, restoring, store, tasks, worker
from officesentry.db import utcnow
from tests.conftest import PASSWORD, login, make_user
from tests.test_confirm_first import asking  # noqa: F401 (a fixture)
from tests.test_history_check import _month_files
from tests.test_public_demo import demo_app  # noqa: F401 (a fixture)
from tests.test_restoring import install  # noqa: F401 (a fixture)


@pytest.fixture
def portal(install, client, db):  # noqa: F811
    worker.beat(db)
    login(client, "boss")
    return client


def _text(answer) -> str:
    return html.unescape(answer.get_data(as_text=True))


def _look(install, client, name):  # noqa: F811
    assert client.post(f"/admin/backups/restore/{name}/look").status_code == 302
    page = _text(client.get(f"/admin/backups/restore/{name}"))
    assert "Waiting for the worker" in page and "Type <strong>restore</strong>" not in page
    tasks.drain(None, install.db, install.vault, install.own)
    return _text(client.get(f"/admin/backups/restore/{name}"))


def test_a_restore_from_the_page_and_the_list_afterwards(portal, install, db, two_tenants):  # noqa: F811
    make_user(db, "left")
    name = install.backup()
    db.execute("DELETE FROM users WHERE username = 'left'")
    db.execute("DELETE FROM tenants WHERE id = ?", (two_tenants[1],))
    store.create_tenant(db, "New since", "33333333-3333-3333-3333-333333333333", None)
    backup_copies.look(db, install.own)
    assert f"/admin/backups/restore/{name}" in _text(portal.get("/admin/backups"))
    page = _look(install, portal, name)
    assert "1 client added: New since" in page and "Bring back Bravo Inc" in page and "holds 2 clients" in page
    ask = {"why": carry_over.LOST, "word": "Restore ", "bring_back": str(two_tenants[1])}
    for wrong in ({"word": "yes"}, {"why": ""}, {"why": carry_over.UNDO}):
        portal.post(f"/admin/backups/restore/{name}", data=ask | wrong)
        assert not restoring.busy(install.cfg.data_dir)
    assert portal.post(f"/admin/backups/restore/{name}", data=ask).headers["Location"] == "/admin/backups/restoring"
    assert "Office Sentry closes for everyone in a moment" in _text(portal.get("/admin/backups/restoring"))

    install.start()  # the worker replaced the database, and is starting again: everyone sees how far it is
    for browser in (portal, portal.application.test_client()):
        shut = browser.get("/admin/backups/restoring")
        page = _text(shut)
        assert shut.status_code == 503 and "A backup is being restored" in page
        assert re.search(r'class="current"><div class="step-title">Start again', page) and "boss" not in page
    install.start()

    assert portal.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"
    assert "/login" in portal.get("/admin/backups/restored").headers["Location"]
    login(portal, "boss")
    assert "paused since a backup was restored" in _text(portal.get("/admin/users"))
    page = _text(portal.get("/admin/backups/restored"))
    assert "1 account came back that you had deleted" in page and ">left</a>" in page
    assert "Undo this restore" in page
    assert (
        "1 client came back. Besides those who see every client, it's seen by:" in page and "Bravo Inc: nobody" in page
    )
    assert install.names("SELECT name FROM tenants ORDER BY id")[1] == "Bravo Inc"
    portal.post("/admin/backups/restored/finish")  # without having looked
    assert gate.holding(install.cfg.data_dir)
    assert portal.post("/admin/backups/restored/finish", data={"access": "1"}).status_code == 302
    assert not gate.holding(install.cfg.data_dir) and not gate.quiet(db)
    assert portal.post("/admin/backups/restored/finish", data={"access": "1"}).status_code == 404
    page = _text(portal.get("/admin/backups"))
    assert "Before the restore" in page and restoring.read(install.cfg.data_dir)["safety"] in page
    log = install.names("SELECT action FROM audit_log ORDER BY id")
    assert [a for a in log if "restore" in a and a != "login"] == [
        "backup_restore_requested",
        "backup_restored",
        "restore_looked_over",
    ]


def test_months_of_history_that_wont_come_back_are_named_before_and_after(portal, install, db, two_tenants):  # noqa: F811
    _month_files(install.cfg, "2026-06", "2026-07", "2026-08", "2026-09")
    name = install.backup()
    for gone in (install.cfg.data_dir / "events", backup_copies.folder(install.cfg) / "events"):
        for file in (gone / "signins").glob("2026-07.db*"):
            file.unlink()
    (install.cfg.data_dir / "events" / "signins" / "2026-08.db").unlink()  # which the copy still has
    page = _look(install, portal, name)
    assert "There's no activity history for sign-ins for July 2026, in this copy or on this server." in page
    form = {"why": "lost", "word": "restore"}
    assert portal.post(f"/admin/backups/restore/{name}", data=form).status_code == 302
    for _ in range(2):  # the worker restores it, and starts again
        install.start()
    login(portal, "boss")
    page = _text(portal.get("/admin/backups/restored"))
    assert "There's nothing for sign-ins for July 2026. An older copy may still have it." in page


def test_after_a_break_in_only_the_browser_that_asked_gets_back_in(portal, install, db):  # noqa: F811
    name = install.backup()
    _look(install, portal, name)
    portal.post(f"/admin/backups/restore/{name}", data={"why": carry_over.BROKE_IN, "word": "restore"})
    install.start()
    assert portal.get("/admin/backups/restoring").status_code == 503
    install.start()
    stranger = portal.application.test_client()
    assert stranger.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"
    login(stranger, "boss")
    assert stranger.get("/admin/users").status_code == 302  # the old password opens nothing
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/login/new-password"
    new = {"password": "a wholly new passphrase", "confirm": "a wholly new passphrase"}
    assert "/login/new-password" not in portal.post("/login/new-password", data=new).headers["Location"]
    portal.get("/logout")
    # Once, and not again once there's a password.
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"


@pytest.mark.parametrize(
    "changes", [{"finished_at": "soon"}, {"finished_at": None}, {"way_in": "\u00e9"}, {"way_in": None}]
)
def test_a_note_of_a_restore_that_makes_no_sense_lets_nobody_in(portal, install, db, changes):  # noqa: F811
    """The note is a file in the data folder, and the page that reads it is open to anyone."""
    name = install.backup()
    _look(install, portal, name)
    portal.post(f"/admin/backups/restore/{name}", data={"why": carry_over.BROKE_IN, "word": "restore"})
    install.start()
    install.start()
    path = install.cfg.data_dir / restoring.FILE
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | changes), encoding="utf-8")
    assert portal.get("/admin/backups/restoring").headers["Location"] == "/admin/backups/restored"


def test_only_the_reports_that_are_ticked_go_out(portal, install, db, two_tenants):  # noqa: F811
    gate.hold(install.cfg.data_dir, "boss", "x")
    restoring._write(install.cfg.data_dir, id="x", state="done", made_at=utcnow(), finished_at=utcnow(), said={})
    for tenant_id in two_tenants:
        contact = db.execute(
            "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, 'A', 'a@example.com', ?)",
            (tenant_id, utcnow()),
        ).lastrowid
        schedule = db.execute(
            "INSERT INTO email_schedules (kind, tenant_id, reports, frequency, day_of_month, day_of_week, hour,"
            " last_period, created_at, created_by) VALUES ('report', ?, '[]', 'monthly', 1, 0, 8, '2020-01', ?, 'x')",
            (tenant_id, utcnow()),
        ).lastrowid
        db.execute("INSERT INTO email_schedule_recipients VALUES (?, ?)", (schedule, contact))
    page = _text(portal.get("/admin/backups/restored"))
    first, second = install.names("SELECT id FROM email_schedules ORDER BY id")
    assert "2 scheduled reports came due" in page and f'name="send" value="{first}"' in page
    portal.post("/admin/backups/restored/finish", data={"access": "1", "send": first})
    assert install.names("SELECT last_period FROM email_schedules WHERE id = ?", first) == ["2020-01"]
    assert install.names("SELECT last_period FROM email_schedules WHERE id = ?", second) != ["2020-01"]


def test_after_a_break_in_the_list_says_to_replace_the_keys(portal, install):  # noqa: F811
    """They come back with the copy, on the same server too. A new one has it with what's said about the old server."""
    for why, said, times in (
        (carry_over.BROKE_IN, {}, 1),
        (carry_over.BROKE_IN, {"new_server": 1}, 1),
        ("lost", {}, 0),
    ):
        restoring._write(install.cfg.data_dir, id="x", state="done", why=why, finished_at=utcnow(), said=said)
        page = _text(portal.get("/admin/backups/restored"))
        assert page.count('<a class="btn sm" href="/admin/trouble/keys">Replace every key</a>') == times
        assert ("The keys from the copy" in page) is (times == 1 and not said)


def test_the_list_says_to_check_autotasks_companies(portal, install, db):  # noqa: F811
    broke_in, moved = (carry_over.BROKE_IN, {}), (carry_over.LOST, {"new_server": 1})
    for connected in (False, True):
        if connected:
            values = dict.fromkeys(("username", "secret_enc", "code_enc", "zone_api"), "x")
            autotask.save_settings(db, {f"autotask.{k}": v for k, v in values.items()})
        for (why, said), words in ((broke_in, "has none now"), (moved, "it's wrong again"), (("lost", {}), "")):
            restoring._write(install.cfg.data_dir, id="x", state="done", why=why, finished_at=utcnow(), said=said)
            page = _text(portal.get("/admin/backups/restored"))
            assert ("Autotask companies" in page) is (connected and bool(words)) and (not connected or words in page)


@pytest.mark.parametrize("outcome", ["none", "failed"])
def test_emails_can_be_turned_on_again_whatever_the_last_restore_did(portal, install, outcome):  # noqa: F811
    """An earlier restore isn't looked over yet, and then one from the command line ran, or another failed."""
    gate.hold(install.cfg.data_dir, "boss", "earlier")
    if outcome == "failed":
        said = {"disabled": ["boss"]}
        restoring._write(install.cfg.data_dir, id="x", state="failed", error="No.", finished_at=utcnow(), said=said)
    page = _text(portal.get("/admin/backups/restored"))
    assert "Turn them back on" in page and "came back" not in page
    assert ("The restore didn't work" in page and "paused since an earlier restore" in page) is (outcome == "failed")
    portal.post("/admin/backups/restored/finish", data={"access": "1"})
    assert not gate.holding(install.cfg.data_dir)
    assert portal.get("/admin/backups/restored").status_code == (200 if outcome == "failed" else 404)


def test_a_client_that_doesnt_answer_afterwards_is_named(portal, install, db, two_tenants):  # noqa: F811
    gate.hold(install.cfg.data_dir, "boss", "x")
    restoring._write(install.cfg.data_dir, id="x", state="done", made_at=utcnow(), finished_at=utcnow(), said={})
    failed = [{"id": two_tenants[0], "name": "Alpha Ltd", "problem": "its certificate has expired"}]
    done = json.dumps({"tried": 2, "failed": failed})
    task = tasks.enqueue(db, restoring.SIGN_INS, key=restoring.SIGN_INS)
    db.execute(
        "UPDATE tasks SET status = 'succeeded', finished_at = ?, result = ? WHERE id = ?", (utcnow(), done, task)
    )
    page = _text(portal.get("/admin/backups/restored"))
    assert "1 of 2 clients answered" in page and "its certificate has expired" in page
    assert f'href="/tenants/{two_tenants[0]}/manage"' in page


def test_a_copy_that_cant_be_restored_says_why(portal, install, db):  # noqa: F811
    name = install.backup()
    path = backup_copies.folder(install.cfg) / name
    path.write_bytes(path.read_bytes() + b"x")
    page = _look(install, portal, name)
    assert "This copy can't be restored here" in page and "was changed" in page
    portal.post(f"/admin/backups/restore/{name}", data={"why": "lost", "word": "restore"})
    assert not restoring.busy(install.cfg.data_dir)
    for other in ("officesentry-20200101-000000.db.gz", "..%2Fsecrets.json"):
        assert portal.get(f"/admin/backups/restore/{other}").status_code == 404


def test_only_an_administrator_restores_and_confirms_it_first(install, client, db, asking):  # noqa: F811
    name = install.backup()
    worker.beat(db)
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    paths = (("get", f"restore/{name}"), ("post", f"restore/{name}/look"), ("post", f"restore/{name}"),
             ("get", f"restore/{name}/progress"), ("get", "restored"), ("get", "restored/progress"),
             ("post", "restored/finish"))  # fmt: skip
    assert {getattr(client, m)(f"/admin/backups/{p}").status_code for m, p in paths} == {403}
    browser = asking.test_client()
    login(browser, "boss")
    _look(install, browser, name)
    ask = {"why": "lost", "word": "restore"}
    assert "To restore a backup." in _text(browser.post(f"/admin/backups/restore/{name}", data=ask))
    assert not restoring.busy(install.cfg.data_dir)
    browser.post(f"/admin/backups/restore/{name}", data=ask | {"confirm_password": PASSWORD})
    assert restoring.busy(install.cfg.data_dir)


def test_the_public_demo_restores_nothing(demo_app):  # noqa: F811
    browser = demo_app.test_client()
    for path in ("restored", "restore/officesentry-20261223-010000.db.gz"):
        assert browser.get(f"/admin/backups/{path}").status_code in (302, 403, 404)
