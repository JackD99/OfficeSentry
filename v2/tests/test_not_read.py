"""A client Microsoft didn't answer for never looks healthy: its old figures are dated wherever they're shown."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import delivery
from officesentry.collectors import core
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import _configure, fake_smtp, sends  # noqa: F401

ISO = "%Y-%m-%dT%H:%M:%SZ"


def _text(response) -> str:
    return re.sub(r"\s+", " ", response.get_data(as_text=True))


def _run(db, tenant_id: int, collector: str, status: str, at: str) -> None:
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, scheduled_for, created_at, started_at, finished_at)"
        " VALUES (?, ?, ?, 'schedule', ?, ?, ?, ?)",
        (tenant_id, collector, status, at, at, at, at),
    )


@pytest.fixture
def unanswered(db, two_tenants):
    """Alpha, last read some days ago, with every collection since refused. Beta was read just now."""
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, beta)

    def nights(days: int, hours: int = 1) -> int:
        now = datetime.now(UTC)
        read, tried = ((now - timedelta(**ago)).strftime(ISO) for ago in ({"days": days}, {"hours": hours}))
        db.execute(
            "UPDATE runs SET created_at = ?, started_at = ?, finished_at = ? WHERE tenant_id = ?",
            (read, read, read, alpha),
        )
        before = (now - timedelta(days=40)).strftime(ISO)
        _run(db, alpha, "users", "succeeded", before)
        db.execute("UPDATE runs SET id = -id WHERE finished_at = ?", (before,))  # an older run has a lower number
        for collector in core():
            _run(db, alpha, collector, "failed", tried)
        return alpha

    return nights


def test_a_failed_reading_doesnt_make_a_clients_data_newer(client, db, unanswered):
    alpha = unanswered(days=5)
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(f"/tenants/{alpha}/findings"))
    read = (datetime.now(UTC) - timedelta(days=5)).strftime("%Y-%m-%d")
    assert re.search(rf'Data from <time[^>]*datetime="{read}', page)


@pytest.mark.parametrize("path", ["/clients", "/across/checks", "/across/checks?view=squares", "/across/mfa"])
def test_lists_over_all_clients_date_the_one_that_wasnt_read(client, db, unanswered, path):
    unanswered(days=5)
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(path))
    said = re.findall(r'(?:warn-text">L|\(l)ast read ([^<)]+|<time[^>]*>[^<]+)', page)
    assert len(said) == 1  # Alpha's, not Beta's
    assert (datetime.now(UTC) - timedelta(days=5)).strftime("%-d %b") in said[0]


@pytest.mark.parametrize(("days", "words"), [(1, "Last reading failed"), (5, "Data out of date")])
def test_the_digest_never_says_nothing_is_new_at_a_client_that_wasnt_read(client, db, unanswered, days, words):
    alpha = unanswered(days=days)
    db.execute("DELETE FROM findings")
    make_user(db, "admin")
    login(client, "admin")
    _configure(client)
    to = delivery.add_contact(db, None, "Me", "me@msp.com")
    form = {"frequency": "weekly", "day_of_week": "0", "day_of_month": "1", "hour": "7", "contacts": [str(to)]}
    client.post("/emails/digests/new", data=form)
    schedule = db.execute("SELECT id FROM email_schedules WHERE kind = 'digest'").fetchone()[0]
    client.post(f"/schedules/{schedule}/send", data={"from": "preview"})
    ((_, _, message, _),) = sends()
    email = message.get_body(("html",)).get_content()
    assert words in email and "all clients up to date" not in email
    name = db.execute("SELECT name FROM tenants WHERE id = ?", (alpha,)).fetchone()[0]
    data = delivery.digest_data(db, "weekly", datetime.now(UTC))
    assert name not in data["quiet"] and data["stale"] + data["unread"] == 1
