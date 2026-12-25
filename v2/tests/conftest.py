import faulthandler
import importlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
import traceback
import zlib
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from officesentry import download_limits, logs, store, tasks
from officesentry.certs import generate_certificate
from officesentry.config import ENV_PREFIX, load_config
from officesentry.crypto import Vault
from officesentry.db import connect, migrate, utcnow
from officesentry.web import create_app
from tests import quicker

quicker.install()

PASSWORD = "correct horse battery"
# Hashed once, cheaply: the portal's scrypt costs ~0.1 s per hash and per sign-in, hundreds of times a run.
# Verification reads the method from the hash, so signing in as these users is cheap too. Accounts the
# portal creates still use scrypt (test_access.py::test_setup_creates_first_admin_once checks).
PASSWORD_HASH = generate_password_hash(PASSWORD, method="pbkdf2:sha256:1")


def pytest_addoption(parser):
    # tests/browser: screenshots and accessibility in a real browser (tests/browser/README.md).
    parser.addoption("--ui", action="store_true", help="run the browser tests in tests/browser")
    parser.addoption(
        "--update", action="store_true", help="with --ui or --nightly: save new screenshot or PDF page baselines"
    )
    parser.addoption("--save-all", action="store_true", help="with --ui: save every capture in tests/browser/output")
    # tests/nightly: release upgrades, PDF snapshots and the 200-tenant timing run (tests/nightly/README.md).
    parser.addoption("--nightly", action="store_true", help="run the slow scheduled suite in tests/nightly")
    # tests/layout: every page at three laptop widths and a phone, for sideways scrolling, cut-off text,
    # overlaps and controls off the screen (tests/layout/README.md).
    parser.addoption("--layout", action="store_true", help="run the layout checks in tests/layout")
    # CI splits the suite across machines that run at the same time (.github/workflows/v2.yml).
    parser.addoption("--shard", metavar="K/N", help="run only part K of N of the tests (every part, together: all)")
    parser.addoption(
        "--shard-list", metavar="FILE", help="with --shard: write the part's tests to FILE as JSON, for CI to check"
    )


# The test-data modules date what they hold from the moment they load ("renews in 150 days", "last signed in
# 2 days ago"), listed so each comes after the ones it reads. A run that passes midnight UTC loads them
# again before its next test, so a test never compares yesterday's data with today's clock.
DATED_DATA = (
    "tests.exchangedata",
    "tests.mailflowdata",
    "tests.quarantinedata",
    "tests.emailthreatsdata",
    "tests.mailprotectiondata",
    "tests.graphdata",
    "tests.licencedata",
    "tests.usagedata",
    "tests.teamsdata",
    "tests.adminactivitydata",
    "tests.deadlinesdata",
    "tests.devicedata",
    "tests.laptopdata",
    "tests.weaknessdata",
    "tests.hybriddata",
    "tests.sharepoint_data",
)
_data_dated = {"on": datetime.now(UTC).date()}


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Before the test's fixtures, which may read the data."""
    today = datetime.now(UTC).date()
    if today != _data_dated["on"]:
        for name in DATED_DATA:
            if name in sys.modules:
                importlib.reload(sys.modules[name])
        _data_dated["on"] = today
    _stacks_before_own_timeout(item)


def _stacks_before_own_timeout(item) -> None:
    """pyproject.toml's faulthandler_timeout dumps every thread's stack ten seconds before the usual timeout.
    A test with a longer timeout of its own (@pytest.mark.timeout(600)) has its dump ten seconds before that
    one instead. Dumped while the test is still busy, a thread's stack can change as it's read and end the
    worker ("node down: Not properly terminated"), as the link crawl did past 110 seconds under coverage."""
    marker = item.get_closest_marker("timeout")
    own = (marker.args[0] if marker.args else marker.kwargs.get("timeout")) if marker else None
    usual = float(item.config.getini("faulthandler_timeout") or 0)
    if not own or not usual or float(own) <= usual + 10:
        return
    from _pytest import faulthandler as plugin  # where pytest's own dump goes

    if (key := getattr(plugin, "fault_handler_stderr_fd_key", None)) is not None and key in item.config.stash:
        faulthandler.dump_traceback_later(float(own) - 10, file=item.config.stash[key])
    else:
        faulthandler.cancel_dump_traceback_later()


def pytest_ignore_collect(collection_path, config):
    if collection_path.name == "browser" and not config.getoption("--ui"):
        return True
    if collection_path.name == "nightly" and not config.getoption("--nightly"):
        return True
    if collection_path.name == "layout" and not config.getoption("--layout"):
        return True
    return None


def shard_of(nodeid: str, parts: int) -> int:
    """Which part (1 to ``parts``) a test runs in: a hash of its id, so the parts are about the same size, a
    test stays in its part when others are added, and each test is in exactly one."""
    return zlib.crc32(nodeid.encode()) % parts + 1


def pytest_collection_modifyitems(config, items):
    shard = config.getoption("--shard")
    if not shard:
        return
    try:
        part, parts = (int(n) for n in shard.split("/"))
    except ValueError:
        part = parts = 0
    if not 1 <= part <= parts:
        raise pytest.UsageError(f"--shard takes K/N with 1 <= K <= N, such as 2/4, not {shard!r}")
    total = len(items)
    kept = [item for item in items if shard_of(item.nodeid, parts) == part]
    config.hook.pytest_deselected(items=[item for item in items if shard_of(item.nodeid, parts) != part])
    items[:] = kept
    # .github/scripts/check_shards.py reads these from every part and fails unless together they hold each
    # collected test exactly once. Under xdist every worker collects the same tests; the first one writes.
    out = config.getoption("--shard-list")
    if out and getattr(config, "workerinput", {}).get("workerid", "gw0") == "gw0":
        tests = [item.nodeid for item in kept]
        data = {"part": part, "parts": parts, "collected": total, "tests": tests}
        Path(out).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_settings_from_the_shell(monkeypatch):
    """The developer's shell may carry OFFICESENTRY_* settings (a data folder, the public demo switch, a
    two-step policy, the live test tenant); a test sees none of them and sets the ones it needs itself."""
    for var in list(os.environ):
        if var.startswith(ENV_PREFIX):
            monkeypatch.delenv(var)


class TrackedConnection(sqlite3.Connection):
    """A connection that knows whether it was closed, so the test can tell at its end."""

    closed = False

    def close(self):
        self.closed = True
        super().close()


@pytest.fixture
def connection_grace():
    """Seconds ``_every_connection_is_closed`` waits for the test's connections to close before it counts
    them: none, except where a folder's tests run a portal whose own threads may still be finishing
    (tests/browser and tests/layout set their own)."""
    return 0


@pytest.fixture(autouse=True)
def _every_connection_is_closed(monkeypatch, connection_grace):
    """A database connection opened during a test and still open when it ends fails the test. Python only
    warns about those (and only when the object is collected, so the warning lands on whichever test runs
    next), and nothing turned the warnings into failures; a connection the code under test forgets stays
    open on a server for as long as the process runs. Fixtures of a wider scope (``seeded`` and the like)
    open theirs before this runs and close them in their own teardown."""
    real, opened = sqlite3.connect, []

    def connect(*args, **kwargs):
        kwargs.setdefault("factory", TrackedConnection)
        conn = real(*args, **kwargs)
        if isinstance(conn, TrackedConnection):
            where = traceback.StackSummary.extract(traceback.walk_stack(None), limit=10, lookup_lines=False)
            where.reverse()
            opened.append((conn, where, args[0] if args else kwargs.get("database")))
        return conn

    monkeypatch.setattr(sqlite3, "connect", connect)
    yield
    deadline = time.monotonic() + connection_grace
    while time.monotonic() < deadline and not all(conn.closed for conn, _, _ in opened):
        time.sleep(0.05)
    monkeypatch.undo()
    left = []
    for conn, where, database in opened:
        if conn.closed:
            continue
        left.append(f"{database}, opened from:\n" + "".join(where.format()))
        try:
            conn.close()
        except sqlite3.ProgrammingError:  # another thread's; it goes when the thread does
            pass
    assert not left, f"{len(left)} database connection(s) left open at the end of the test:\n" + "\n".join(left)


@pytest.fixture(autouse=True)
def _roomy_disk(monkeypatch):
    """The test machine's disk is whatever it is: report it 40% full, so no test sends a disk alert by chance.
    tests/test_system_health.py sets its own figures."""
    from officesentry import system_health

    monkeypatch.setattr(system_health, "disk_usage", lambda path: (40.0, 60 * 2**30, 100 * 2**30))


@pytest.fixture(autouse=True)
def _logs_end_with_the_test():
    """An app keeps a log file in its data folder until another app is made. The folder goes with the test, so its
    file does too, or the next test's lines would be written to a folder that isn't there."""
    before = dict(logs._installed)
    yield
    for process, handler in list(logs._installed.items()):
        if before.get(process) is not handler:
            logging.getLogger().removeHandler(logs._installed.pop(process))
            handler.close()


@pytest.fixture(autouse=True)
def _fresh_mail_pacer(monkeypatch):
    """Each test starts with nothing sent this minute, so emails sent by earlier tests never make it wait."""
    from officesentry import mailer

    monkeypatch.setattr(mailer, "PACER", mailer.Pacer())


@pytest.fixture(autouse=True)
def _no_pause_for_documentation_tools(monkeypatch):
    """The stand-ins for Hudu and IT Glue have no limit, so nothing waits a quarter of a second between requests."""
    from officesentry.documentation import tools

    monkeypatch.setattr(tools, "PAUSE", 0)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for var in ("SECRET_KEY", "ENCRYPTION_KEYS", "DATA_DIR"):
        monkeypatch.delenv("OFFICESENTRY_" + var, raising=False)
    # Two-step sign-in is off here so other tests can sign in with a password;
    # tests/test_login_security.py turns it on. So is the worker's nightly backup (tests/test_backups.py).
    return load_config(
        data_dir=tmp_path / "data",
        testing=True,
        secure_cookies=False,
        require_mfa="off",
        backup_cron="",
        extra={"disable_csrf": True, "disable_confirm": True},
    )


@pytest.fixture
def storage_kind():
    """Which stand-in cloud storage backups go to: fake_s3.py's, or in some files fake_azure.py's too."""
    return "s3"


@pytest.fixture(scope="session")
def empty_database(tmp_path_factory):
    """Where this process keeps the new database each test's is a copy of."""
    return tmp_path_factory.mktemp("empty") / "empty.db"


@pytest.fixture
def db(cfg, empty_database):
    if not cfg.db_path.exists():
        quicker.new_database(cfg.db_path, empty_database)
    conn = connect(cfg.db_path)
    migrate(conn)
    yield conn
    conn.close()


@pytest.fixture
def vault(cfg):
    return Vault(cfg.encryption_keys)


@pytest.fixture
def app(cfg, db):
    return create_app(cfg)


@pytest.fixture
def confirming(cfg):
    """Forms ask to confirm it's you, as they do when installed (web/confirm.confirm_first)."""
    cfg.extra.pop("disable_confirm")


@pytest.fixture
def no_download_limits(db):
    """For a test where one person opens every download there is."""
    download_limits.save(db, download_limits.Limits(0, 0))


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def nothing_unpicked(monkeypatch):
    """No check waits for somebody to pick its report for the client, so a seeded client's month has nothing to
    decide about before it's approved (what happens when it has: test_no_false_all_clear.py)."""
    monkeypatch.setattr("officesentry.client_portal.CHECKS_BY_NAME", {})


def make_user(db, username, role="admin", all_tenants=False, tenants=()):
    cur = db.execute(
        "INSERT INTO users (username, password_hash, role, all_tenants, created_at) VALUES (?, ?, ?, ?, ?)",
        (username, PASSWORD_HASH, role, int(all_tenants), utcnow()),
    )
    for t in tenants:
        db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (cur.lastrowid, t))
    return cur.lastrowid


def owned(db) -> dict:
    """The owner and review date a form accepting a severe risk sends: the first analyst, in a year."""
    owner = db.execute("SELECT id FROM users WHERE role NOT IN ('client') ORDER BY id").fetchone()[0]
    return {"owner": owner, "until": f"{datetime.now(UTC) + timedelta(days=365):%Y-%m-%d}"}


def login(client, username, password=PASSWORD):
    return client.post("/login", data={"username": username, "password": password})


def approve(client, url, data=None, **kwargs):
    """Press Approve on a client's month-end review or on the Reviews list: opens the page the form is on, and sends
    what it says it showed (``month_end.looked_at``) with ``data``."""
    page = client.get(url.removesuffix("/approve")).get_data(as_text=True)
    shown = dict(re.findall(r'name="(seen[-0-9]*)" value="([^"]+)"', page))
    return client.post(url, data=shown | (data or {}), **kwargs)


def confirmed(client, resp, url, data):
    """Send a change again the way the page that asks does: every hidden field it drew."""
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and "Nothing has been saved yet" in html
    fields = re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', html)
    sent = {}
    for name, value in fields:
        sent.setdefault(name, []).append(unescape(value))
    for name, value in data.items():
        assert sent[name] == ([value] if isinstance(value, str) else list(value)), name
    return client.post(url, data=sent)


def check_now(client, app, db, vault, cfg, url, data=None) -> str:
    """Press a button that has the worker sign in to Microsoft (``signin_checks.py``), let the worker do it,
    and return the page that shows what it found."""
    resp = client.post(url, data=data)
    waiting = client.get(resp.headers["Location"]).get_data(as_text=True)
    assert "data-progress=" in waiting and "Waiting for the background worker" in waiting
    assert tasks.drain(app, db, vault, cfg) == 1
    return client.get(resp.headers["Location"]).get_data(as_text=True)


def forged(signed: str) -> str:
    """A signed value (``itsdangerous``) with its signature changed. The signature's first character is changed:
    the last one's lowest bits are dropped on decoding, so changing that one leaves it valid now and then."""
    value, signature = signed.rsplit(".", 1)
    return f"{value}.{'B' if signature[0] == 'A' else 'A'}{signature[1:]}"


@pytest.fixture(scope="session")
def test_certificate():
    """The test app's certificate, made once: a key takes longer to make than many a test."""
    return generate_certificate("test")


@pytest.fixture
def connection_id(db, vault, test_certificate):
    cid = store.create_connection(
        db, vault, "Test app", test_certificate, client_id="11111111-2222-3333-4444-555555555555"
    )
    return cid


def had_reports(db) -> None:
    """Make every client one of some time, that has had reports: tests/test_first_reports.py has those that haven't."""
    db.execute("INSERT INTO first_reports (tenant_id, source) SELECT id, 'before' FROM tenants")


@pytest.fixture
def two_tenants(db, connection_id):
    a = store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id)
    b = store.create_tenant(db, "Bravo Inc", "bravo.onmicrosoft.com", connection_id)
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")  # connected and consented
    had_reports(db)
    return a, b


@pytest.fixture
def full_client_portal(db):
    """Exercise every client-facing route, as on an upgrade with existing client accounts.

    Tests of roles, exports and isolation must reach those pages even when a new installation's
    suggested portal would hide them. Keep the normal default for every other test.
    """
    from officesentry import client_portal

    client_portal.save(db, client_portal.EVERYTHING, "upgrade")
