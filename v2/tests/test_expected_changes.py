"""\"We expected this": confirming a change on Admin activity, who may, and what it leaves alone."""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import activity_alerts, adminactivity, changes, client_portal, expected_changes, retention, store
from officesentry.graph import GraphClient
from officesentry.reports import about, activity_history, data_reports, monthly_review, rollups, rows
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from tests import adminactivitydata as ad
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import V1, _run

AUDITS = f"{V1}/auditLogs/directoryAudits"
WHY = "Yearly renewal, ticket 4417"
OURS = "your IT provider"  # who confirmed it, to a client, until the MSP has a name


def collect(db, tenant_id, log):
    with responses.RequestsMock() as graph:
        graph.get(AUDITS, json={"value": log})
        made = lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)  # noqa: E731
        assert _run(db, tenant_id, "admin_activity", made)[1] == "succeeded"


def role(n, days, who="bob@x.com", by=ad.ADMIN, what="Global Administrator"):
    given = ad.target("User", None, who, [ad.prop("Role.DisplayName", what)], tid=f"id-{who}")
    return ad.event(f"r{n}", "RoleManagement", "Add member to role", ad.ago(days), ad.by_user(by), [given])


@pytest.fixture
def alpha(db, two_tenants):
    make_user(db, "boss")
    collect(db, two_tenants[0], [role(1, 3), ad.FEDERATION, ad.PASSWORD_RESET])
    return two_tenants[0]


def report(db, tenant_id, **kw):
    built = data_reports.build(db, store.get_tenant(db, tenant_id), "admin-activity", datetime.now(UTC), **kw)
    return built, {s.title: s for s in built.sections}


def key_of(db, tenant_id, change="Add member to role"):
    review = report(db, tenant_id)[1]["Changes to review"]
    return next(k for k, r in zip(review.keys, review.rows, strict=True) if r[1] == change)


def confirm(client, tenant_id, key, note=WHY, **form):
    return client.post(
        f"/tenants/{tenant_id}/expected-changes",
        data={"change": key, "note": note, "say": "expected", **form},
        follow_redirects=True,
    )


def details(client, db, tenant_id, table="expected-changes"):
    """The details of a table's first change, as whoever is signed in reads them."""
    section = next(s for s in report(db, tenant_id)[0].sections if s.title.lower().replace(" ", "-") == table)
    path = f"/tenants/{tenant_id}/data/admin-activity?row={table}.{rows.codes(section)[0]}"
    return client.get(path, headers={"X-Requested-With": "row"}).get_data(as_text=True)


def said(db):
    return [dict(r) for r in db.execute("SELECT * FROM expected_changes ORDER BY id")]


def test_confirming_moves_it_out_of_the_list_to_review_and_hides_nothing(client, db, alpha):
    make_user(db, "sam.lead", role="analyst", tenants=[alpha])
    login(client, "sam.lead")
    before, _ = report(db, alpha)
    page = confirm(client, alpha, key_of(db, alpha)).get_data(as_text=True)
    assert "Confirmed. It&#39;s under Expected changes now." in page and WHY in page

    after, sections = report(db, alpha)
    assert list(sections) == ["Changes to review", "Expected changes", "All admin changes", "Who made changes"]
    assert [r[1] for r in sections["Changes to review"].rows] == ["Set domain authentication"]
    [row] = sections["Expected changes"].rows
    assert row[1:7] == ["Add member to role", ad.ADMIN, "bob@x.com", "Global Administrator", "Medium", OURS]
    assert row[8] == WHY
    every = sections["All admin changes"]
    assert len(every.rows) == 3
    assert [r[-1].split(",")[0] for r in every.rows if r[2] == "Add member to role"] == [OURS]
    # The figure, the table and the count for every client agree.
    assert (before.tiles[0].value, after.tiles[0].value) == (2, 1)
    assert after.tiles[0].foot == "Last 30 days. 1 more was expected"
    assert after.tiles[1].value == before.tiles[1].value == 3
    assert len(rollups.to_review(after)) == 1
    # What changed keeps it and says so; the finding on domains doesn't look at who confirmed what.
    [told] = [c for c in changes.audit_changes(db, alpha, ad.ago(9)) if c.subject == "bob@x.com"]
    assert f"Confirmed as expected by {OURS}, " in told.detail and "sam.lead" not in told.detail
    [audited] = db.execute("SELECT * FROM audit_log WHERE action = 'change_expected'").fetchall()
    assert audited["detail"] == "Add member to role: bob@x.com" and WHY not in str(dict(audited))


def test_activity_history_leaves_it_out_of_its_list_to_review(client, db, alpha, cfg):
    login(client, "boss")
    now = datetime.now(UTC)
    whole = activity_history.build(db, alpha, retention.load(db, cfg), now).review_total
    confirm(client, alpha, key_of(db, alpha))
    assert activity_history.build(db, alpha, retention.load(db, cfg), now).review_total == whole - 1


def test_a_finding_and_an_alert_stay(client, db, alpha):
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha, "Set domain authentication"))
    results = {r.key: r for r in evaluate(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    assert results["domain_federation_changed"].status == "fail"
    event = adminactivity.normalise(role(1, 3))
    assert activity_alerts.match(event, {}).kind == "admin_role"


def test_taking_it_back_adds_to_what_was_said(client, db, alpha):
    login(client, "boss")
    key = key_of(db, alpha)
    confirm(client, alpha, key)
    page = client.post(
        f"/tenants/{alpha}/expected-changes", data={"change": key, "say": "take_back"}, follow_redirects=True
    )
    assert "back under Changes to review" in page.get_data(as_text=True)
    assert [(r["expected"], r["note"]) for r in said(db)] == [(1, WHY), (0, "")]
    assert "Expected changes" not in report(db, alpha)[1] and key_of(db, alpha) == key
    # Saying the same twice keeps one row.
    client.post(f"/tenants/{alpha}/expected-changes", data={"change": key, "say": "take_back"})
    confirm(client, alpha, key)
    confirm(client, alpha, key, note="Again")
    assert [r["expected"] for r in said(db)] == [1, 0, 1]


def test_a_reason_and_a_change_that_is_there_are_needed(client, db, alpha):
    login(client, "boss")
    assert "Say why it was expected" in confirm(client, alpha, key_of(db, alpha), note="  ").get_data(as_text=True)
    for gone in ("0" * 32, "", "<script>"):
        assert "Nothing was saved" in confirm(client, alpha, gone).get_data(as_text=True)
    confirm(client, alpha, key_of(db, alpha), note="x" * 900)
    assert [len(r["note"]) for r in said(db)] == [expected_changes.MAX_NOTE]


def test_more_of_the_same_action_puts_it_back_to_review(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "boss")
    first, second = role(1, 3), role(2, 3, what="Security Administrator")
    collect(db, alpha, [first])
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha))
    collect(db, alpha, [first, {**second, "activityDateTime": first["activityDateTime"]}])  # logged late
    sections = report(db, alpha)[1]
    [row] = sections["Changes to review"].rows
    assert row[4].summary == "2 roles, including Global Administrator" and "Expected changes" not in sections


def test_the_next_change_like_it_is_there_to_review_and_says_it_was_confirmed_before(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "boss")
    collect(db, alpha, [role(1, 3)])
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha))
    collect(db, alpha, [role(2, 1), role(1, 3)])
    assert len(report(db, alpha)[1]["Changes to review"].rows) == 1
    words = expected_changes.words(db, alpha)
    again = expected_changes.find(db, store.get_tenant(db, alpha), key_of(db, alpha))
    assert words.on(again) is None and words.before(again).note == WHY


def test_a_past_day_shows_what_had_been_said_by_then(client, db, alpha):
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha))
    assert "Expected changes" in report(db, alpha)[1]
    assert expected_changes.words(db, alpha, "2020-01-01T00:00:00Z").all == []


def test_it_says_when_somebody_confirms_their_own_change(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "sam.lead", role="analyst", tenants=[alpha])
    db.execute("UPDATE users SET entra_upn = 'Admin@X.com' WHERE username = 'sam.lead'")
    collect(db, alpha, [role(1, 3, by="admin@x.com")])
    login(client, "sam.lead")
    confirm(client, alpha, key_of(db, alpha))
    assert "Confirmed by sam.lead, who made the change, " in details(client, db, alpha)


# -- Who may -----------------------------------------------------------------------------------------------------------


def test_only_staff_who_work_on_findings_and_open_the_report_may(client, db, alpha, two_tenants):
    key, url = key_of(db, alpha), f"/tenants/{alpha}/expected-changes"
    make_user(db, "their.it", role="client", tenants=[alpha])
    make_user(db, "elsewhere", role="analyst", tenants=[two_tenants[1]])
    make_user(db, "reader", role="analyst", tenants=[alpha])
    make_user(db, "no.reports", role="analyst", tenants=[alpha])
    for name, capability in (("reader", "findings.manage"), ("no.reports", "reports.tenant")):
        db.execute(
            "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at)"
            " SELECT id, NULL, ?, 0, '' FROM users WHERE username = ?",
            (capability, name),
        )
    for name, status in (("their.it", 403), ("elsewhere", 404), ("reader", 403), ("no.reports", 403)):
        login(client, name)
        assert client.post(url, data={"change": key, "note": WHY}).status_code == status, name
        client.post("/logout")
    assert said(db) == []


def test_a_client_sees_why_and_that_the_msp_confirmed_it_but_never_who(client, db, alpha):
    make_user(db, "sam.lead", role="analyst", tenants=[alpha])
    login(client, "sam.lead")
    key = key_of(db, alpha)
    assert "that your IT provider confirmed it, not your name" in details(client, db, alpha, "changes-to-review")
    confirm(client, alpha, key)
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    db.commit()
    assert "Confirmed by sam.lead, " in details(client, db, alpha)
    # Staff send clients what they download and the monthly review, so those say no more than a client's own page.
    page = f"/tenants/{alpha}/data/admin-activity"
    book = zipfile.ZipFile(io.BytesIO(client.get(f"{page}.xlsx").data))
    book = "".join(book.read(name).decode() for name in book.namelist())
    review = monthly_review.build(db, store.get_tenant(db, alpha), datetime.now(UTC))
    review = " ".join(c.detail for c in review.changes)
    assert WHY in book and "Harbour IT, " in book and "sam.lead" not in book + review
    assert "Confirmed as expected by Harbour IT, " in review
    make_user(db, "their.it", role="client", tenants=[alpha])
    client_portal.save(db, client_portal.EVERYTHING, "boss", tenant_id=alpha)
    client.post("/logout")
    login(client, "their.it")
    shown = client.get(page)
    assert shown.status_code == 200, shown.status
    shown = shown.get_data(as_text=True)
    assert WHY in shown and "Harbour IT, " in shown and "sam.lead" not in shown
    assert "We expected this" not in shown and "/expected-changes" not in shown
    theirs = details(client, db, alpha)
    assert WHY in theirs and "Harbour IT" in theirs and "sam.lead" not in theirs


def test_the_details_have_the_form_and_go_back_to_the_view(client, db, alpha):
    login(client, "boss")
    page = client.get(f"/tenants/{alpha}/data/admin-activity").get_data(as_text=True)
    assert page.count("We expected this") == 2
    review = report(db, alpha)[0]
    code = rows.codes(review.sections[0])[0]
    path = f"/tenants/{alpha}/data/admin-activity?f=changes-to-review:severity:high&row=changes-to-review.{code}"
    alone = client.get(path, headers={"X-Requested-With": "row"}).get_data(as_text=True)
    assert 'name="change"' in alone and "Why it was expected" in alone
    back = client.post(
        f"/tenants/{alpha}/expected-changes",
        data={"change": key_of(db, alpha), "note": WHY, "say": "expected", "view": path.partition("?")[2]},
    )
    assert back.location.startswith(f"/tenants/{alpha}/data/admin-activity?f=") and "row=" not in back.location


# -- Keeping it --------------------------------------------------------------------------------------------------------


def test_it_is_kept_as_long_as_the_audit_log(client, db, alpha, cfg):
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha))
    policy = retention.load(db, cfg)
    soon = datetime.now(UTC) + timedelta(days=360 * policy.history_audit_years)
    later = datetime.now(UTC) + timedelta(days=367 * policy.history_audit_years)
    retention.prune_history(db, policy, soon)
    retention.prune_history(db, policy, later, dry_run=True)
    assert len(said(db)) == 1
    retention.prune_history(db, policy, later)
    assert said(db) == []


def test_a_stored_row_is_made_again_once_something_is_said(client, db, alpha):
    login(client, "boss")
    tenant = store.get_tenant(db, alpha)

    def to_review():
        return rollups.data_rollup(db, [tenant], "admin-activity").rows[0].attention

    assert to_review() == 2
    confirm(client, alpha, key_of(db, alpha))
    assert to_review() == 1


def test_a_stored_row_is_made_again_once_the_msp_has_another_name(db, alpha):
    before = expected_changes.stamp(db, alpha)
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    assert expected_changes.stamp(db, alpha) != before


def test_the_persons_page_and_the_report_that_follows_them_go_by_it_too(client, db, two_tenants):
    make_user(db, "boss")
    tid = two_tenants[0]
    seed_tenant(db, tid)
    tenant = store.get_tenant(db, tid)
    login(client, "boss")

    def flagged():
        data = about.read(db, tenant)
        seen = about.followed(data, tid, "users/u1", opens=data_reports.everything, hide=frozenset())
        return next(m.flagged for m in seen.named if m.key == "admin-activity")

    assert flagged() == 2  # to review, and among all the changes
    path = f"/tenants/{tid}/data/admin-activity?about=users/u1"
    page = client.get(path).get_data(as_text=True)
    assert "We expected this" in page and "follow-strip" in page
    review = report(db, tid)[1]["Changes to review"]
    key = next(k for k, r in zip(review.keys, review.rows, strict=True) if r[3] == "ann@x.com")
    back = client.post(
        f"/tenants/{tid}/expected-changes",
        data={"change": key, "note": WHY, "say": "expected", "view": path.partition("?")[2]},
    )
    assert "about=users" in back.location  # still following them
    assert flagged() == 0


def test_what_is_kept_is_what_was_shown(client, db, alpha):
    login(client, "boss")
    confirm(client, alpha, key_of(db, alpha))
    [row] = said(db)
    change = json.loads(row["change"])
    assert (change["activity"], change["target"], change["severity"]) == ("Add member to role", "bob@x.com", "medium")
    assert json.loads(row["events"]) == ["Directory_r1"]
