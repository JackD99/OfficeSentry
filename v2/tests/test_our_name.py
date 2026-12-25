"""Clients read that their MSP did something, never which of its staff (``our_name.py``)."""

# ruff: noqa: F811 (fixtures of another file)

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import findings, upcoming
from officesentry.db import utcnow
from officesentry.our_name import ours, starting
from officesentry.reports import evidence_answers, standard_answers
from officesentry.reports.data_reports import REPORTS
from officesentry.reports.schemes import SCHEMES
from officesentry.store import get_tenant
from tests.conftest import login, make_user
from tests.test_isolation_walk import (  # noqa: F401 (fixtures)
    _a_urls,
    _pdf_as_page,
    _readable,
    _sign_in,
    world,
)

STAFF = "quentin.staffname"
NOT_A_PERSON = {"named_by", "matched_by"}  # columns of a table, and how a client was matched
OURS, STANDARD = "mfa_remote", "payment_verification"


def decide(db, tenant: int) -> tuple[int, int]:
    """What the team does that a client can read about: a risk accepted and one due for review, a note, and answers of
    both kinds, each confirmed since. Every column that names one of the team, on every row there is, says ``STAFF``."""
    now = datetime.now(UTC)
    ids = [r["id"] for r in db.execute("SELECT id FROM findings WHERE tenant_id = ? ORDER BY id LIMIT 2", (tenant,))]
    for finding, days in zip(ids, (30, -1), strict=True):
        until = (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        findings.accept(db, finding, STAFF, "Agreed with them", until)
        db.execute(
            "INSERT INTO finding_notes (tenant_id, rule_key, body, visibility, created_by, created_at)"
            " SELECT tenant_id, rule_key, 'A note for them', 'client', ?, ? FROM findings WHERE id = ?",
            (STAFF, utcnow(), finding),
        )
    evidence_answers.set_override(db, tenant, OURS, "Yes", "We wipe every disk.", "No", STAFF)
    db.execute("UPDATE evidence_answer_overrides SET confirmed_at = ?", (utcnow(),))
    standard_answers.save(db, STANDARD, "Yes", "We always do.", [tenant], [tenant], True, STAFF, "")
    db.execute("UPDATE standard_answers SET confirmed_at = ?", (utcnow(),))
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for c in db.execute(f"PRAGMA table_info({table})").fetchall():
            if c["name"].endswith("_by") and c["name"] not in NOT_A_PERSON:
                db.execute(f"UPDATE {table} SET {c['name']} = ?", (STAFF,))
    db.commit()
    return ids[0], ids[1]


@pytest.mark.parametrize("name", ["Harbour IT", ""])
def test_a_client_never_reads_which_of_the_team_did_something(
    full_client_portal,
    no_download_limits,
    app,
    client,
    db,
    world,
    _pdf_as_page,
    name,
):
    alpha, _bravo, ids = world
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('brand_name', ?)", (name,))
    accepted, lapsed = decide(db, alpha)
    _sign_in(client, db, "client", alpha, ids)
    ids["alpha"]["finding_id"] = accepted
    urls = [u for _, u in _a_urls(app, db, alpha, ids)]
    urls += [f"/tenants/{alpha}/data/{key}{ext}" for key in REPORTS for ext in ("", ".xlsx")]
    urls += [f"/tenants/{alpha}/evidence/{s}{ext}" for s in SCHEMES for ext in ("", ".pdf", ".docx", ".txt", ".xlsx")]
    urls += [f"/tenants/{alpha}/findings/{lapsed}", f"/findings/{lapsed}/sheet"]
    read = ""
    for url in dict.fromkeys(urls):
        resp = client.get(url)
        body = _readable(resp).decode("utf-8", "replace")
        assert STAFF not in body, url
        read += body if resp.status_code == 200 else ""
    who = name or "your IT provider"
    for said in (
        f"by {who} on ",
        f"Set by {who} on ",
        f"Answered by {who} on ",
        f"Standard answer, written by {who} on ",
    ):
        assert said in read, said
    assert f"Accepted by {who} until " in read


def test_the_team_reads_who_on_its_own_pages(client, db, world):
    alpha, _bravo, _ids = world
    accepted, _ = decide(db, alpha)
    make_user(db, "boss")
    login(client, "boss")
    page = client.get(f"/findings/{accepted}/sheet").get_data(as_text=True)
    assert f"by {STAFF} on " in page
    page = "".join(client.get(f"/tenants/{alpha}/evidence/{s}").get_data(as_text=True) for s in SCHEMES)
    assert f"Answer set by {STAFF} on " in page and f", confirmed by {STAFF} on " in page


def test_coming_up_is_made_again_once_the_msp_has_another_name(db, world):
    alpha, _bravo, _ids = world
    decide(db, alpha)
    tenant = get_tenant(db, alpha)

    def risk() -> str:
        return next(i.detail for i in upcoming.collect(db, [tenant]).items if i.type == upcoming.RISK)

    assert risk().startswith("Accepted by your IT provider. ")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    assert risk().startswith("Accepted by Harbour IT. ")


def test_what_we_are_called(db):
    assert (ours(db), starting(ours(db))) == ("your IT provider", "Your IT provider")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'harbour it')")
    assert (ours(db), starting(ours(db))) == ("harbour it", "harbour it")
