"""Every check has two names: how things should be, for what passed, and the problem, for what was found. No list of
problems may read as good news, and what was saved under the good name before 2.23 has to go on working."""

from __future__ import annotations

import json
import re
from html import unescape
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import alerts, findings, new_lists, new_rows, one_off, standards, store, tenant_groups, ticketing
from officesentry.checks import PROBLEM_NAMES, RULES, RuleResult, evaluate, rule
from officesentry.reports import findings_report, our_standard, views
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_alerts import add_finding
from tests.test_email import _smtp_ready, fake_smtp  # noqa: F401
from tests.test_only_new import email_of, guest, night, said, send  # noqa: F401

GOOD = {r.key: r.title for r in RULES}


@pytest.fixture
def seeded(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    findings.sync(db, store.get_tenant(db, alpha))
    return alpha


def _open(db, tenant_id: int) -> set[str]:
    sql = "SELECT DISTINCT rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
    return {r[0] for r in db.execute(sql, (tenant_id,))}


def _good_names_in(text: str, keys) -> list[str]:
    return [GOOD[k] for k in keys if GOOD[k] in text]


# -- The names ------------------------------------------------------------------------------------


def test_every_check_has_a_problem_name_of_its_own():
    names = [r.problem for r in RULES]
    assert len({n.casefold() for n in (*names, *GOOD.values())}) == 2 * len(RULES)
    for r in RULES:
        assert r.problem[:1].isupper() and not r.problem.endswith(".") and len(r.problem) <= 80, r.key
        # Names that open like this are how good ones read.
        assert not re.match(r"(No|Every|Nobody|Only|Between|All) ", r.problem), (r.key, r.problem)


def test_a_check_cannot_be_added_with_one_name():
    before = list(RULES)
    with pytest.raises(TypeError):
        rule("half_named", "Nothing is wrong", "Test", "Do this.")
    assert before == RULES


@pytest.mark.parametrize(
    ("status", "good"), [("pass", True), ("unavailable", True), ("fail", False), ("accepted", False)]
)
def test_a_result_is_called_what_it_is(status, good):
    r = RuleResult("admin_mfa", GOOD["admin_mfa"], "Admins", status, "")
    assert r.name == (GOOD if good else PROBLEM_NAMES)["admin_mfa"]


# -- Where they show ------------------------------------------------------------------------------


def test_no_list_of_problems_reads_as_good_news(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    failing = _open(db, seeded)
    assert len(failing) > 20
    row = db.execute("SELECT * FROM findings WHERE tenant_id = ? AND rule_key = 'admin_mfa'", (seeded,)).fetchone()
    base = f"/tenants/{seeded}"
    named = {}
    for path in (
        f"{base}/findings",
        f"{base}/findings/{row['id']}",
        f"{base}/users/{row['object_id']}",
        f"{base}/changes",
        f"{base}/timeline",
        f"{base}/grade",
        f"{base}/findings.csv?section=1",
        f"{base}/report.csv",
        "/today",
        "/my-work",
        "/upcoming",
    ):
        page = client.get(path, follow_redirects=True)
        assert page.status_code == 200, path
        # A grade lists what each part is made of, whatever its result.
        text = unescape(re.sub(r'<details class="part-checks">.*?</details>', "", page.text, flags=re.S))
        assert not _good_names_in(text, failing), path
        named[path] = sum(PROBLEM_NAMES[k] in text for k in failing)
    assert named[f"{base}/findings"] == len(failing)
    assert all(named[p] for p in (f"{base}/findings/{row['id']}", f"{base}/grade", f"{base}/report.csv")), named


def test_what_passed_keeps_its_good_name(client, db, seeded):
    make_user(db, "admin")
    login(client, "admin")
    results = evaluate(TenantSnapshot(db, store.get_tenant(db, seeded)))
    passed = [r for r in results if r.status == "pass"]
    failed = [r for r in results if r.status == "fail"]
    page = unescape(client.get(f"/tenants/{seeded}/report").text)
    assert passed and all(r.title in page and r.problem not in page for r in passed)
    book = load_workbook(BytesIO(client.get(f"/tenants/{seeded}/report.xlsx").data))["Checks"]
    cells = {c for line in book.iter_rows(values_only=True) for c in line}
    assert {r.title for r in passed} <= cells and len({r.problem for r in failed} & cells) > 20
    assert not {r.title for r in failed} & cells


def test_our_standard_names_what_is_missing_as_a_problem(db, seeded):
    group = tenant_groups.create(db, {"name": "Managed", "category": "", "description": ""}, "boss")
    tenant_groups.set_members(db, group, [seeded])
    standards.save(db, None, "Promised", list(GOOD), [group], "boss")
    (row,) = our_standard.build(db, [store.get_tenant(db, seeded)]).rows
    wrong = {our_standard.MISSING, our_standard.EXCEPTION}
    assert {i.state for i in row.items} >= {our_standard.MISSING, our_standard.MET, our_standard.UNREAD}
    for i in row.items:
        assert i.title == (PROBLEM_NAMES if i.state in wrong else GOOD)[i.key]


def test_alerts_and_tickets_name_the_problem_and_the_webhook_keeps_its_title(db, two_tenants):
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    items = alerts.opened_items(db, alpha, [add_finding(db, alpha)], "low")
    message = alerts.findings_message("https://portal.example/tenants/1", tenant, items)
    for text in (
        ticketing.description(message),
        str(alerts.teams_payload(message)),
        str(alerts.slack_payload(message)),
    ):
        assert PROBLEM_NAMES["admin_mfa"] in text and GOOD["admin_mfa"] not in text
    (sent,) = alerts.generic_payload(message)["findings"]
    assert sent["check_title"] == GOOD["admin_mfa"] and sent["problem"] == PROBLEM_NAMES["admin_mfa"]


# -- What was kept under the good name ------------------------------------------------------------


@pytest.mark.parametrize("way", ["f", "x"])
def test_a_link_or_saved_view_from_before_opens_the_same_rows(db, seeded, way):
    report = findings_report.build(db, store.get_tenant(db, seeded))
    for key in _open(db, seeded):
        old, new = (views.View.parse([(way, f"open-findings/check:{n}")]) for n in (GOOD[key], PROBLEM_NAMES[key]))
        assert old == new and old.query() == new.query()
        rows = views.apply(report, old).sections[0].rows
        has = {str(r[1]) for r in rows}
        assert has == {PROBLEM_NAMES[key]} if way == "f" else rows and PROBLEM_NAMES[key] not in has


def test_an_email_of_only_whats_new_does_not_start_again(db, two_tenants, send):  # noqa: F811
    """Its starting point is kept with the filter as it was then. Read as another filter, it would start again and never
    tell what came in between."""
    alpha, _ = two_tenants
    _smtp_ready(db)
    old = f"f=open-findings/check:{GOOD['admin_mfa']}"
    sid = email_of(db, alpha, ("findings", "Admins", old))
    at = night(db, alpha, 0, [guest(1)])
    add_finding(db, alpha, object_id="u1", subject="one@x.com")
    out, went = send(sid, at)
    assert went, out
    assert "You'll hear" in went[0]["Subject"]
    before = new_rows.filter_of("findings", views.View.parse(old)).replace(
        PROBLEM_NAMES["admin_mfa"], GOOD["admin_mfa"]
    )
    assert GOOD["admin_mfa"] in before
    assert db.execute("UPDATE view_checks SET filter = ?", (before,)).rowcount == 1

    out, went = send(sid, night(db, alpha, 1, [guest(1)]))
    assert isinstance(out, new_lists.NothingSent) and not went  # nor is what it knew told again
    at = night(db, alpha, 2, [guest(1)])
    add_finding(db, alpha, object_id="u2", subject="two@x.com")
    text = said(send(sid, at)[1][0]).replace("\u200a", "")
    assert "1 new" in text and "two@x.com" in text and "one@x.com" not in text
    assert "filter changed" not in text


def test_a_filter_that_did_change_still_starts_again():
    now = new_rows.filter_of("findings", views.View.parse(f"f=open-findings/check:{PROBLEM_NAMES['admin_mfa']}"))
    other = json.dumps(["findings", [["f", f"open-findings/check:{GOOD['legacy_auth_blocked']}"]]])
    assert not any(new_rows.same_filter(kept, now) for kept in ("", "null", "[1]", '["findings", [1]]', other))


def test_a_draft_made_before_the_update_can_still_be_sent(db, seeded, monkeypatch):
    monkeypatch.setattr(one_off, "_left_out", lambda *a: frozenset({"admin_mfa", "legacy_auth_blocked"}))
    about = type("About", (), {"left_out": [GOOD["admin_mfa"]]})
    since = one_off._out_since(db, None, store.get_tenant(db, seeded), "findings", about)
    assert since == [PROBLEM_NAMES["legacy_auth_blocked"]]
