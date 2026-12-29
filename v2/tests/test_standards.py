"""Our own standards (standards.py, reports/our_standard.py): who may change one, how a client stands against its own,
and what's never said (an unread check as met, another client, an internal note to a client)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import findings, standards, store, tenant_groups
from officesentry.checks import PROBLEM_NAMES, base, evaluate
from officesentry.reports import export, monthly_review, our_standard, rollups
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_rollups import _backdate

NOW = datetime.now(UTC)


def group(db, name, members):
    gid = tenant_groups.create(db, {"name": name, "category": "Tier", "description": ""}, "test")
    tenant_groups.set_members(db, gid, members)
    return gid


def promise(db, name, checks, groups):
    return standards.save(db, None, name, set(checks), groups, "sam")[0]


def tenants(db):
    return db.execute("SELECT * FROM tenants ORDER BY id").fetchall()


def rows(db, now=None):
    return {r.tenant["id"]: r for r in our_standard.build(db, tenants(db), now).rows}


def by_status(db, tenant_id):
    """The checks of the seeded client by how they came out."""
    out: dict[str, list[str]] = {}
    for key, c in rollups.check_matrix(db, [store.get_tenant(db, tenant_id)]).rows[0].cells.items():
        out.setdefault("unsure" if c.status == "pass" and c.unsure else c.status, []).append(key)
    return out


@pytest.fixture
def judged(db, two_tenants):
    """Alpha read, in Gold; Bravo never read, in Silver. Both standards promise a passing and a failing check."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    found = by_status(db, alpha)
    gold, silver = group(db, "Gold", [alpha]), group(db, "Silver", [bravo])
    checks = [found["pass"][0], found["fail"][0]]
    promise(db, "Gold promise", checks, [gold])
    promise(db, "Silver promise", checks[:1], [silver])
    return alpha, bravo, found


# -- How a client stands -------------------------------------------------------------------------


def test_each_client_against_its_own_standard(db, judged):
    alpha, bravo, found = judged
    held = rows(db)
    a, b = held[alpha], held[bravo]
    assert (a.result, a.standard, a.total) == ("below", "Gold promise", 2)
    assert [i.key for i in a.having("missing")] == found["fail"][:1]
    assert [i.key for i in a.having("met")] == found["pass"][:1]
    # Nothing was ever read for Bravo, so nothing is said to be met.
    assert (b.result, b.items, b.standard) == ("unsure", [], "Silver promise") and b.note
    every = our_standard.build(db, tenants(db))
    assert every.rows[0].tenant["id"] == alpha and every.held == 2
    assert "1 of 2 clients is below what you promised." in every.sentence


def test_an_accepted_risk_is_an_exception_until_its_review_date(db, judged):
    alpha, _, found = judged
    key = found["fail"][0]
    open_rows = db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ?", (alpha, key)).fetchall()
    until = (NOW.date() + timedelta(days=30)).isoformat()
    for r in open_rows:
        findings.accept(db, r["id"], "priya", "Agreed with the owner", until)
    row = rows(db)[alpha]
    [item] = row.having("exception")
    assert row.result == "meets" and item.key == key and len(item.agreed) == len(open_rows)
    assert (item.agreed[0].by, item.agreed[0].note, item.agreed[0].until[:10]) == (
        "priya",
        "Agreed with the owner",
        until,
    )
    later = rows(db, NOW + timedelta(days=31))[alpha]
    assert not later.having("exception") and [i.key for i in later.having("missing")] == [key]


def test_what_couldnt_be_read_is_never_met(db, judged):
    alpha, _, found = judged
    keys = found.get("unavailable", []) + found.get("unsure", [])
    assert keys
    promise(db, "Everything", standards.TITLES, [group(db, "All", [alpha])])
    row = rows(db)[alpha]
    states = {i.key: i.state for i in row.items}
    assert len(states) == len(standards.TITLES)
    assert all(states[k] in ("unread", "nothing") for k in keys)
    assert all(i.summary for i in row.having("unread"))
    # A client whose data is old: what passed can't be vouched for now.
    old = rows(db, NOW + timedelta(days=20))[alpha]
    assert not old.having("met") and old.having("unread")


def test_a_pass_that_may_have_missed_something_says_so(db, judged):
    alpha, _, _ = judged
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    whole = next(r for r in evaluate(snap, NOW) if r.status == "pass" and not r.keep)
    assert rollups.unsure(snap, whole, NOW) == ""
    assert rollups.unsure(snap, replace(whole, keep=["x"]), NOW)


def test_a_check_the_licences_dont_cover_isnt_left_out():
    """No Intune or Conditional Access isn't nothing to check: the promise still can't be said to be kept."""
    absent = rollups.CheckCell("unavailable", "Not there", absent=True)
    assert our_standard._item("antivirus_on", absent, None, []).state == "unread"
    assert our_standard._item("device_code_blocked", absent, None, []).state == "unread"
    assert our_standard._item("external_forwarding", absent, None, []).state == "nothing"  # no mailboxes at all
    assert our_standard._item("external_forwarding", replace(absent, absent=False), None, []).state == "unread"


def test_a_client_in_two_groups_keeps_every_promise(db, judged):
    alpha, _, found = judged
    promise(db, "Extra", found["fail"][1:2], [group(db, "Clinics", [alpha])])
    row = rows(db)[alpha]
    assert row.standard == "Extra and Gold promise" and row.total == 3


def test_slipped_is_missing_now_and_met_a_month_ago(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    fails, passes = (by_status(db, alpha)[s] for s in ("fail", "pass"))
    _backdate(db, alpha, 32)
    seed_tenant(db, alpha)
    promise(db, "Gold promise", fails[:1] + passes[:1], [group(db, "Gold", [alpha])])
    assert not rows(db)[alpha].slipped  # missing then as well
    before = our_standard.before(db, tenants(db)[:1])[alpha]
    assert before[fails[0]] == "missing" and before[passes[0]] == "met"
    earlier = {**before, fails[0]: "met"}
    cell = rollups.CheckCell("fail", "x", "high", 1)
    assert our_standard._item(fails[0], cell, earlier[fails[0]], []).slipped
    for then in ("missing", "unread", "nothing", None):  # what wasn't known then is no claim now
        assert not our_standard._item(fails[0], cell, then, []).slipped


# -- Changing one --------------------------------------------------------------------------------


def last_audit(db, action):
    r = db.execute("SELECT * FROM audit_log WHERE action = ? ORDER BY id DESC LIMIT 1", (action,)).fetchone()
    return r and r["detail"]


def test_an_administrator_makes_changes_and_deletes_a_standard(client, db, two_tenants):
    alpha, bravo = two_tenants
    gold, silver = group(db, "Gold", [alpha]), group(db, "Silver", [bravo])
    make_user(db, "admin")
    login(client, "admin")
    assert "Start with our suggestion of 16 checks" in client.get("/admin/standards").get_data(as_text=True)
    page = client.get("/admin/standards/new").get_data(as_text=True)
    assert page.count('name="checks"') == len(standards.TITLES) and page.count(" checked>") == len(standards.STARTER)
    assert not standards.any_kept(db)  # looking at the suggestion keeps nothing

    form = {"name": " Gold  promise ", "checks": ["dmarc_policy", "audit_log", "no_such"], "groups": [gold]}
    assert client.post("/admin/standards/new", data=form).status_code == 302
    [kept] = standards.every(db)
    assert (kept.name, kept.checks, kept.groups) == ("Gold promise", {"dmarc_policy", "audit_log"}, ((gold, "Gold"),))
    assert "Gold promise: added 2 checks" in last_audit(db, "standard_created")
    assert "held to the standard “Gold promise”" in client.get("/admin/groups").get_data(as_text=True)

    again = client.post("/admin/standards/new", data={**form, "name": "gold PROMISE"})
    assert again.status_code == 400 and "already a standard called" in again.get_data(as_text=True)
    for bad in ({**form, "name": " "}, {**form, "checks": []}):
        assert client.post("/admin/standards/new", data=bad).status_code == 400
    assert len(standards.every(db)) == 1

    url = f"/admin/standards/{kept.id}"
    client.post(url, data={"name": "Gold promise", "checks": ["audit_log"], "groups": [silver]})
    said = last_audit(db, "standard_updated")
    assert "taken out 1 check" in said and "now for Silver" in said and "no longer for Gold" in said
    count = db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'standard_updated'").fetchone()[0]
    client.post(url, data={"name": "Gold promise", "checks": ["audit_log"], "groups": [silver]})
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'standard_updated'").fetchone()[0] == count

    client.post(f"{url}/delete")
    assert not standards.any_kept(db) and last_audit(db, "standard_deleted") == "Gold promise"
    assert client.get(url).status_code == 404


def test_a_group_has_one_standard(db, two_tenants):
    gid = group(db, "Gold", [two_tenants[0]])
    first = promise(db, "First", ["audit_log"], [gid])
    _, said = standards.save(db, None, "Second", {"dmarc_policy"}, [gid], "sam")
    assert "now for Gold (had First)" in said
    assert standards.get(db, first).groups == ()
    db.execute("DELETE FROM tenant_groups WHERE id = ?", (gid,))
    assert len(standards.every(db)) == 2 and not standards.of_clients(db, [two_tenants[0]])


@pytest.mark.parametrize("role", ["analyst", "client"])
def test_only_who_manages_groups_changes_a_standard(client, db, judged, role):
    alpha, bravo, _ = judged
    make_user(db, "who", role=role, all_tenants=False, tenants=[alpha])
    login(client, "who")
    [gold, _] = standards.every(db)
    assert client.get("/admin/standards").status_code == 403
    for url in ("/admin/standards/new", f"/admin/standards/{gold.id}", f"/admin/standards/{gold.id}/delete"):
        assert client.post(url, data={"name": "Mine", "checks": ["audit_log"]}).status_code == 403
    assert standards.every(db)[0] == gold
    assert client.get(f"/tenants/{bravo}/standard").status_code == (404 if role == "analyst" else 403)
    assert client.get(f"/tenants/{alpha}/standard").status_code == (200 if role == "analyst" else 403)


# -- The pages -----------------------------------------------------------------------------------


def test_the_page_for_all_clients_opens_what_it_counts(client, db, judged):
    alpha, bravo, found = judged
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/standard").get_data(as_text=True)
    assert "1 of 2 clients is below what you promised." in page
    assert f"/tenants/{alpha}/standard#missing" in page
    below = client.get("/across/standard?show=below").get_data(as_text=True)
    assert f"/tenants/{alpha}/standard" in below and f"/tenants/{bravo}/standard" not in below
    book = load_workbook(BytesIO(client.get("/across/standard.xlsx?show=below").data))
    names = {r[0].value for r in book["Clients"].iter_rows()}
    assert store.get_tenant(db, alpha)["name"] in names and store.get_tenant(db, bravo)["name"] not in names
    one = client.get(f"/tenants/{alpha}/standard").get_data(as_text=True)
    assert f"/tenants/{alpha}/findings#check-{found['fail'][0]}" in one and "Below standard" in one
    assert "/standard" in client.get(f"/tenants/{alpha}/findings").get_data(as_text=True)


def test_somebody_with_one_client_sees_only_that_one(client, db, judged):
    alpha, bravo, _ = judged
    make_user(db, "one", role="analyst", all_tenants=False, tenants=[alpha])
    login(client, "one")
    page = client.get("/across/standard").get_data(as_text=True)
    assert store.get_tenant(db, bravo)["name"] not in page and "Silver promise" not in page
    assert "/admin/standards" not in page


def test_before_theres_a_standard(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert "Set up our standard" in client.get("/across/standard").get_data(as_text=True)
    assert "has no standard yet" in client.get(f"/tenants/{two_tenants[0]}/standard").get_data(as_text=True)
    make_user(db, "tech", role="analyst", all_tenants=True)
    client.post("/logout")
    login(client, "tech")
    page = client.get("/across/standard").get_data(as_text=True)
    assert "Set up our standard" not in page and "Say what you promise" in page


def test_the_suggestion_needs_no_dearer_licence():
    needs = {r.key: set(r.needs) for r in base.RULES}
    assert all(k in needs for k in standards.STARTER)
    assert not any(needs[k] & {"intune", "entra_p2"} for k in standards.STARTER)


# -- In the client's monthly review ----------------------------------------------------------------


@pytest.fixture
def reviewed(db, judged):
    """Alpha's promise with one check met, one missing and one an exception somebody wrote a private reason for."""
    alpha, bravo, found = judged
    agreed = found["fail"][1]
    [gold, _] = standards.every(db)
    checks = {*gold.checks, agreed}
    standards.save(db, gold.id, gold.name, checks, [gid for gid, _ in gold.groups], "sam")
    for r in db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ?", (alpha, agreed)).fetchall():
        findings.accept(db, r["id"], "priya.private", "They won't pay for it", "2099-01-31")
    return alpha, found["pass"][0], found["fail"][0], agreed


def review(db, tenant_id):
    return monthly_review.build(db, store.get_tenant(db, tenant_id), NOW)


def block(page: str) -> str:
    start = page.index('<details class="part" id="standard"')
    return page[start : page.index("</details>", start)]


def test_the_review_says_nothing_until_somebody_chooses_it(client, db, reviewed):
    alpha, *_ = reviewed
    assert review(db, alpha).standard is None
    make_user(db, "admin")
    login(client, "admin")
    assert "What we promised" not in client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    client.post(f"/tenants/{alpha}/standard/review", data={"show": "1"})
    assert last_audit(db, "client_standard_in_review") == "Our standard: shown"
    assert "What we promised" in client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    client.post(f"/tenants/{alpha}/standard/review", data={"show": "0"})
    assert review(db, alpha).standard is None
    # Following its standard again leaves nothing stored; differing from it does.
    assert not db.execute("SELECT 1 FROM client_settings WHERE key = 'standard.in_review'").fetchone()
    [gold, _] = standards.every(db)
    form = {"name": gold.name, "checks": list(gold.checks), "groups": [g for g, _ in gold.groups], "in_reviews": "1"}
    client.post(f"/admin/standards/{gold.id}", data=form)
    assert "now in the monthly review" in last_audit(db, "standard_updated")
    assert review(db, alpha).standard.standard == "Gold promise"
    client.post(f"/tenants/{alpha}/standard/review", data={"show": "0"})
    assert review(db, alpha).standard is None


def test_the_client_reads_the_promise_without_who_or_why(client, db, reviewed):
    alpha, met, missing, agreed = reviewed
    standards.show_in_review(db, alpha, True, "sam")
    held = review(db, alpha).standard
    assert {i.key: i.state for i in held.items} == {met: "met", missing: "missing", agreed: "exception"}
    assert [i.key for i in held.items if not i.summary] == [agreed]  # not even what the exception is for
    row = rows(db)[alpha]  # the same as the team's page
    assert {i.key: i.state for i in row.items} == {i.key: i.state for i in held.items}
    make_user(db, "owner", role="client", tenants=[alpha])
    login(client, "owner")
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    said = block(page)
    assert "Our standard for you has 3 checks: 1 is met, 1 is missing and 1 is an agreed exception." in said
    assert "To look at again on 31 Jan 2099" in said
    for secret in ("priya.private", "They won&#39;t pay", "They won't pay", "Silver promise", "Bravo", "Gold,"):
        assert secret not in said
    assert client.post(f"/tenants/{alpha}/standard/review", data={"show": "0"}).status_code == 403
    book = load_workbook(BytesIO(export.to_xlsx(review(db, alpha))))
    cells = [str(c.value) for r in book["What we promised"].iter_rows() for c in r]
    assert PROBLEM_NAMES[missing] in cells and not any("priya" in c or "pay for" in c for c in cells)


def test_what_a_reviewer_leaves_out_stays_out_of_the_promise(db, reviewed):
    alpha, _, missing, _ = reviewed
    standards.show_in_review(db, alpha, True, "sam")
    report = review(db, alpha)
    kept = monthly_review.leave_out(report, {f"check:{missing}"}).standard
    # Not named, but not passed off as all there is either.
    assert missing not in {i.key for i in kept.items} and kept.left_out == 1
    assert monthly_review.leave_out(report, {"part:standard"}).standard is None
    assert monthly_review.leave_out(report, {"part:standard", f"check:{missing}"}).standard is None
    assert len(report.standard.items) == 3


def test_accepting_a_risk_says_the_client_can_read_why(client, db, judged):
    alpha, *_ = judged
    make_user(db, "admin")
    login(client, "admin")
    r = db.execute("SELECT id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL LIMIT 1", (alpha,)).fetchone()
    page = client.get(f"/tenants/{alpha}/findings/{r['id']}").get_data(as_text=True)
    assert "Reason, which the client can read" in page
    assert "under Accepted risks, with this reason and that your IT provider accepted it, not your name" in page
