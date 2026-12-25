"""Renewals to prepare: the numbers against the licence reports they come from, what's said when a price or a date
isn't known, changing the suggestion, and what the client gets. Microsoft is simulated at the HTTP level."""

import io
import re
import zipfile
from datetime import UTC, date, datetime, timedelta
from html import unescape

import pytest

from officesentry import licences, permissions, renewals, roles, store, support
from officesentry.lifecycle import delete_tenant
from officesentry.renewals import ADD, MOVES, NO_DATE, SUGGESTED
from officesentry.reports import data_reports, precomputed
from tests import licencedata as ld
from tests import usagedata as ud
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_reporting_trust import _replace_objects

SPB, STANDARD, BASIC, ODD = "SPB", "O365_BUSINESS_PREMIUM", "O365_BUSINESS_ESSENTIALS", "MADE_UP_PLAN"
PRICES = {SPB: 1234.56, STANDARD: 10.30, BASIC: 4.90}


def on(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).date().isoformat()


def sku(part: str, paid: int, used: int | None, applies="User") -> dict:
    return {
        "skuId": f"sku-{part}",
        "skuPartNumber": part,
        "appliesTo": applies,
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": paid, "warning": 0, "suspended": 0, "lockedOut": 0},
        "consumedUnits": used,
        "servicePlans": [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}],  # so sign-ins are read
    }


def sub(part: str, total: int | None, ends_in: int | None = 30, status="Enabled", sid="", **more) -> dict:
    return ld.subscription(sid or f"s-{part}", f"sku-{part}", part, status, total=total, ends_in=ends_in, **more)


def staff(part: str, *names: str, enabled=True, seen: int = 2) -> list[dict]:
    return [
        {
            **ld.user(f"id-{n.lower()}", n, [ld.state(f"sku-{part}")], enabled=enabled),
            "createdDateTime": "2024-03-01T09:00:00Z",
            "signInActivity": {"lastSignInDateTime": ld.days_from_now(-seen)},
        }
        for n in names
    ]


# 12 Business Premium: 8 assigned, one of them blocked and one not signed in for 200 days, so 6 in use and 6 unused.
# 5 Business Standard for Carol, who only uses it on the web, and Dan, who uses nothing.
USERS = [
    *staff(SPB, "Ada", "Ben", "Cid", "Dot", "Eli", "Flo"),
    *staff(SPB, "Gus", enabled=False),
    *staff(SPB, "Hal", seen=200),
    *staff(STANDARD, "Carol", "Dan"),
]
SKUS = [sku(SPB, 12, 8), sku(STANDARD, 5, 2)]
SUBS = [sub(SPB, 12), sub(STANDARD, 5)]


# How they use Microsoft 365: Carol's and Dan's rows of the tests' own usage reports.
USAGE = {
    "active": [u for u in ud.ACTIVE_USERS if u["userPrincipalName"] in ("carol@x.com", "dan@x.com")],
    "apps": [u for u in ud.APP_USERS if u["userPrincipalName"] in ("carol@x.com", "dan@x.com")],
}


def collect(db, tenant_id, users=USERS, skus=SKUS, subs=SUBS, usage_kw=USAGE, **more):
    more["usage_kw"] = usage_kw
    seed_tenant(db, tenant_id, users=users, skus=skus, subscriptions=subs, **more)
    return store.get_tenant(db, tenant_id)


@pytest.fixture(autouse=True)
def print_view(monkeypatch):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)


@pytest.fixture
def priced(db):
    db.executemany("INSERT INTO sku_prices VALUES (?, ?, '2026-10-01')", list(PRICES.items()))


@pytest.fixture
def alpha(db, two_tenants, priced):
    return collect(db, two_tenants[0])


@pytest.fixture
def boss(db, client):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    return client


def worked_out(db, tenant, **how) -> list[renewals.Renewal]:
    today = datetime.now(UTC).date()
    saved = renewals.plans(db, [tenant["id"]])[tenant["id"]]
    return renewals.work_out(renewals.facts(db, tenant), saved, licences.price_book(db, tenant), today, **how)


def lines(renewal) -> dict[str, tuple]:
    return {x.part: (x.was, x.suggested) for x in renewal.lines}


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def page(client, tenant, status=200, **args) -> str:
    resp = client.get(f"/tenants/{tenant['id']}/renewals", query_string=args)
    assert resp.status_code == status, resp.get_data(as_text=True)[:500]
    return resp.get_data(as_text=True)


def fields_of(html: str) -> dict[str, str]:
    """The form as the page draws it."""
    form = re.search(r'<form[^>]*id="numbers".*?</form>', html, re.S)[0]
    out = dict(re.findall(r'<input type="hidden" name="(on|numbers)" value="([^"]*)"', form))
    out |= dict(re.findall(r'<input class="count" name="([^"]+)"[^>]*value="([^"]*)"', form))
    return {
        k: unescape(v)
        for k, v in (out | dict(re.findall(r'<textarea name="([^"]+)"[^>]*>(.*?)</textarea>', form))).items()
    }


def save(client, tenant, change=None, **args):
    data = fields_of(page(client, tenant, **args)) | (change or {})
    return client.post(f"/tenants/{tenant['id']}/renewals", data=data)


def client_page(resp) -> str:
    """The page for the client, as the print view of the PDF's template."""
    assert resp.status_code == 200, resp.status_code
    return text_of(re.sub(r"<(style|script).*?</\1>", " ", resp.get_data(as_text=True), flags=re.S))


# -- The suggestion -------------------------------------------------------------------------------------


def test_the_suggestion_is_the_licences_in_use(db, alpha):
    [r] = worked_out(db, alpha)
    assert r.key == on(30) and r.days == 30 and not r.lapsed
    assert lines(r) == {SPB: (12, 6), STANDARD: (5, 2)}
    premium = next(x for x in r.lines if x.part == SPB)
    assert premium.why == (
        "8 of 12 are assigned, but 1 is on an account blocked from sign-in and 1 is on an account nobody has signed in "
        "to for 90 days."
    )
    assert r.cost.now == round(12 * 1234.56 + 5 * 10.30, 2) and r.cost.then == round(6 * 1234.56 + 2 * 10.30, 2)
    assert r.cost.whole and r.cost.saving == round(r.cost.now - r.cost.then, 2)


def test_every_number_is_the_licence_reports(db, alpha, boss):
    def rows(key, title):
        report = data_reports.build(db, alpha, key)
        section = next(s for s in report.sections if s.title == title)
        return [dict(zip(section.columns, row, strict=True)) for row in section.rows]

    [r] = worked_out(db, alpha)
    waste = {row["Licence"]: row for row in rows("licences", "Waste by subscription")}
    for x in r.lines:
        row = waste[x.name]
        idle = (row["On disabled accounts"], row["On inactive accounts"])
        assert (x.sku.paid, x.sku.assigned, x.sku.unassigned) == (row["Purchased"], row["Assigned"], row["Unassigned"])
        assert (x.sku.disabled, x.sku.inactive) == idle and x.sku.unused == x.sku.unassigned + sum(idle)
        assert round(x.sku.unused * x.price.monthly, 2) == float(row["Waste / month"])
        assert x.price.monthly == float(row["Price / month"])
    people = renewals.people(db, alpha, r, datetime.now(UTC), snap=renewals.TenantSnapshot(db, alpha))
    could, review, _ = people.sections
    assert could.rows == [list(x.values()) for x in rows("licence-rightsizing", "Could move to a cheaper licence")]
    assert review.rows == [list(x.values()) for x in rows("licences", "Accounts to review")]
    said = text_of(page(boss, alpha))
    assert "We suggest renewing 8 licences in place of 17." in said and "£14,866.22" in said


def test_a_later_renewal_does_not_take_the_same_spare_ones_off(db, two_tenants, priced):
    subs = [sub(SPB, 8, 60, sid="later"), sub(SPB, 4, 10, sid="sooner")]
    first, second = worked_out(db, collect(db, two_tenants[0], subs=subs, skus=[sku(SPB, 12, 8)]))
    assert (first.lines[0].was, first.lines[0].suggested) == (4, 0)  # 6 in use, 8 of them on the other
    assert (second.lines[0].was, second.lines[0].suggested) == (8, 6)
    assert "Another subscription covers 8." in first.lines[0].why


def test_two_subscriptions_for_one_licence_on_one_day_share_it(db, two_tenants, priced):
    subs = [sub(SPB, 7, sid="a"), sub(SPB, 5, sid="b")]
    [r] = worked_out(db, collect(db, two_tenants[0], subs=subs, skus=[sku(SPB, 12, 8)]))
    assert [(x.was, x.suggested) for x in r.lines] == [(7, 6), (5, 0)]


def test_more_in_use_than_there_are_asks_for_more(db, two_tenants, priced):
    [r] = worked_out(db, collect(db, two_tenants[0], users=USERS[:6], subs=[sub(SPB, 4)], skus=[sku(SPB, 4, 6)]))
    assert lines(r) == {SPB: (4, 6)} and r.lines[0].why == "6 are assigned but only 4 can be used."
    assert renewals.lead(r) == "We suggest renewing 6 licences in place of 4."


def test_what_is_left_out_and_what_is_kept(db, two_tenants, priced):
    skus = [sku(SPB, 12, 8), sku(STANDARD, 5, 2), sku(BASIC, 3, 3), sku("FLOW_FREE", 10000, 4)]
    subs = [
        sub(SPB, 12, 91),  # after the 90 days
        sub(STANDARD, 5, 90),
        sub(BASIC, 3, 20, "Warning"),
        sub(ODD, 9, 20, trial=True, sid="trial"),
        sub(ODD, 2, 20, "Deleted"),
        sub("FLOW_FREE", 10000, 20),
    ]
    first, second = worked_out(db, collect(db, two_tenants[0], skus=skus, subs=subs))
    assert (first.key, lines(first)) == (on(20), {BASIC: (3, 3)}) and first.lapsed
    assert first.lines[0].lapsed == "Grace period"
    assert (second.key, lines(second)) == (on(90), {STANDARD: (5, 2)})


def test_a_suspended_subscription_costs_nothing_now(db, two_tenants, priced):
    s = {**sku(STANDARD, 0, 2), "prepaidUnits": {"enabled": 0, "suspended": 5}, "capabilityStatus": "Suspended"}
    [r] = worked_out(db, collect(db, two_tenants[0], skus=[s], subs=[sub(STANDARD, 5, -4, "Suspended")]))
    assert r.lapsed and r.when == "4 days ago" and r.cost.now == 0


# -- What isn't known -----------------------------------------------------------------------------------


def test_a_date_microsoft_does_not_give_or_that_has_passed(db, two_tenants, priced, boss):
    tenant = collect(db, two_tenants[0], subs=[sub(SPB, 12, None), sub(STANDARD, 5, -3)])
    [r] = worked_out(db, tenant)
    assert r.due is None and r.key == NO_DATE and len(r.lines) == 2
    said = text_of(page(boss, tenant))
    assert "Date not known" in said and "which has passed, so its next date isn't known" in said
    assert save(boss, tenant).status_code == 302
    text = client_page(boss.get(f"/tenants/{tenant['id']}/renewals.pdf?on={NO_DATE}"))
    assert "Date to be confirmed" in text
    assert "Not known" in text_of(boss.get("/renewals").get_data(as_text=True))


def test_a_price_nobody_entered_is_said_and_left_out(db, two_tenants, priced, boss):
    tenant = collect(db, two_tenants[0], skus=[*SKUS, sku(ODD, 3, 3)], subs=[*SUBS, sub(ODD, 3)])
    [r] = worked_out(db, tenant)
    odd = next(x for x in r.lines if x.part == ODD)
    assert odd.cost_now is None and odd.suggested == 3
    assert r.cost.unpriced == [odd.name] and not r.cost.whole
    assert r.cost.now == round(12 * 1234.56 + 5 * 10.30, 2)
    said = text_of(page(boss, tenant))
    assert "The cost leaves something out." in said and f"No price for {odd.name}." in said and "Not priced" in said
    assert "in part" in text_of(boss.get("/renewals").get_data(as_text=True))


def test_a_licence_nobody_can_count_has_no_suggestion(db, two_tenants, priced, boss):
    tenant = collect(db, two_tenants[0], skus=[sku(BASIC, 1, 1)], subs=[sub(SPB, 12)])
    [r] = worked_out(db, tenant)
    assert lines(r) == {SPB: (12, None)} and r.cost.then is None and r.cost.uncounted
    said = text_of(page(boss, tenant))
    assert "How many to renew isn't known for Microsoft 365 Business Premium." in said and "No suggestion" in said
    resp = save(boss, tenant)
    assert resp.status_code == 400 and "type how many to renew" in unescape(resp.get_data(as_text=True))
    key = f"q:{r.lines[0].key}"
    assert save(boss, tenant, {key: "9", key.replace("q:", "why:"): "Agreed by phone"}).status_code == 302
    assert worked_out(db, tenant)[0].quantity == 9


def test_subscriptions_that_were_never_read_or_refused(db, two_tenants, boss):
    a, b = two_tenants
    said = text_of(page(boss, store.get_tenant(db, a)))
    assert "Renewals not known" in said and renewals.NOT_READ in said
    collect(db, b)
    run = store.latest_run(db, b, "tenant_profile")
    _replace_objects(db, run["id"], "subscription_status", [("subscriptions", {"available": False})])
    db.execute("DELETE FROM summary_cache")
    found = renewals.overview(db, [store.get_tenant(db, t) for t in (a, b)])
    assert {t["id"]: why for t, why in found.unknown} == {a: renewals.NOT_READ, b: renewals.REFUSED}
    listed = text_of(boss.get("/renewals").get_data(as_text=True))
    assert "Renewals not known" in listed and renewals.REFUSED in listed


def test_old_numbers_say_so(db, alpha):
    db.execute("UPDATE runs SET finished_at = ?", (ld.days_from_now(-9),))
    assert any("were last read on" in note for note in renewals.facts(db, alpha)["notes"])


def test_nothing_renewing(db, two_tenants, boss):
    tenant = collect(db, two_tenants[0], subs=[sub(SPB, 12, 200)])
    assert "Nothing renews in the next 90 days" in page(boss, tenant)
    assert boss.get(f"/tenants/{tenant['id']}/renewals.pdf").status_code == 302


# -- Moves to a cheaper licence -------------------------------------------------------------------------


def test_moves_are_offered_and_never_assumed(db, alpha, boss):
    said = text_of(page(boss, alpha))
    assert "2 people could move to a cheaper licence or do without" in said and "2 suggested" in said
    html = page(boss, alpha, numbers=MOVES)
    sent = fields_of(html)
    assert sent["q:s-O365_BUSINESS_PREMIUM"] == "0" and sent[f"q:{ADD}{BASIC}"] == "1"
    assert "These numbers count on 2 people moving" in text_of(html)
    assert boss.post(f"/tenants/{alpha['id']}/renewals", data=sent).status_code == 302
    [r] = worked_out(db, alpha)
    assert {x.part: x.quantity for x in r.lines} == {SPB: 6, STANDARD: 0, BASIC: 1} and r.prepared
    assert r.cost.then == round(6 * 1234.56 + 4.90, 2)
    # Saved with nobody to move to it, the licence to add goes.
    save(boss, alpha, {f"q:{ADD}{BASIC}": "0", f"why:{ADD}{BASIC}": "Staying put"})
    assert BASIC not in lines(worked_out(db, alpha)[0])


def test_hidden_names_leave_moves_out(db, two_tenants, priced, boss):
    hidden = dict(ud.active_user("F" * 32, ["MICROSOFT 365 BUSINESS STANDARD"], exchange=1), displayName="A" * 32)
    tenant = collect(db, two_tenants[0], usage_kw={"active": [hidden], "apps": []})
    said = text_of(page(boss, tenant, numbers=MOVES))
    assert "Microsoft hides names" in said and "These numbers count on" not in said


# -- Changing it ----------------------------------------------------------------------------------------


def test_a_change_needs_a_reason_without_a_price(db, alpha, boss):
    q, why = "q:s-SPB", "why:s-SPB"
    for change, says in (
        ({q: "9"}, "say why it's 9 and not the number suggested"),
        ({q: "9", why: ""}, "say why it's 9"),
        ({q: "nine"}, "type how many to renew"),
        ({q: "-1"}, "type how many to renew"),
        ({q: "9", why: "Costs £12.50 each"}, "leave prices out of it"),
        ({q: "9", why: "It's 12 GBP"}, "leave prices out of it"),
    ):
        resp = save(boss, alpha, change)
        html = resp.get_data(as_text=True)
        assert resp.status_code == 400 and says in unescape(html), change
        assert fields_of(html)[q] == change[q]  # nothing typed is lost
    assert renewals.plans(db, [alpha["id"]])[alpha["id"]] == {}
    assert save(boss, alpha, {q: "1,009", why: "Three starters <b>in</b> March"}).status_code == 302
    [r] = worked_out(db, alpha)
    assert r.quantity == 1011 and r.saved.by == "boss"
    html = page(boss, alpha)
    assert "Renew 1,011 licences in place of 17." in html and "<b>in</b>" not in html


def test_what_moved_since_it_was_saved_is_said_and_can_be_cleared(db, alpha, boss):
    save(boss, alpha)
    assert "Something has changed" not in page(boss, alpha)
    collect(db, alpha["id"], skus=[sku(SPB, 15, 8), SKUS[1]], subs=[sub(SPB, 15), SUBS[1]])
    said = text_of(page(boss, alpha))
    assert "there are 15 Microsoft 365 Business Premium, and there were 12" in said
    assert "These aren't saved. boss saved others" in text_of(page(boss, alpha, numbers=SUGGESTED))
    boss.post(f"/tenants/{alpha['id']}/renewals/clear", data={"on": on(30)})
    assert not renewals.plans(db, [alpha["id"]])[alpha["id"]] and "Nobody has saved" in page(boss, alpha)


def test_a_form_from_before_the_renewal_changed_saves_nothing(db, alpha, boss):
    sent = fields_of(page(boss, alpha))
    collect(db, alpha["id"], skus=[*SKUS, sku(BASIC, 1, 1)], subs=[*SUBS, sub(BASIC, 1)])
    said = boss.post(f"/tenants/{alpha['id']}/renewals", data=sent, follow_redirects=True).get_data(as_text=True)
    assert "the renewal changed since you opened it" in said
    assert not renewals.plans(db, [alpha["id"]])[alpha["id"]]
    # Nor does the PDF go out once a licence in it has no saved number.
    save(boss, alpha)
    collect(db, alpha["id"], skus=[*SKUS, sku(BASIC, 1, 1), sku(ODD, 1, 1)], subs=[*SUBS, sub(BASIC, 1), sub(ODD, 1)])
    assert boss.get(f"/tenants/{alpha['id']}/renewals.pdf").status_code == 302


def test_a_date_that_is_not_coming_up(db, alpha, boss):
    resp = boss.get(f"/tenants/{alpha['id']}/renewals?on=2020-01-01", follow_redirects=True)
    assert "isn't coming up any more" in unescape(resp.get_data(as_text=True))


# -- What the client gets -------------------------------------------------------------------------------

REASON = "A remark only this renewal has"


@pytest.mark.parametrize(
    "reason",
    "1200 a year|Down to 1,200 per annum|About 22 per licence|9 each|12.50|10,30|5 euros less|20 quid|50p|1.2k saved"
    "|18/user|18 pcm|180 pa|Keeps our margin|¥900|900 € in all".split("|"),
)
def test_an_amount_without_a_currency_is_refused_too(reason):
    line = renewals.Line("s", "SPB", was=10, suggested=8)
    plan, problem = renewals.check(line, "9", reason)
    assert plan is None and "leave prices out of it" in problem


@pytest.mark.parametrize(
    "reason",
    "Three starters in March|2 leavers, 3 starters|12 people start on 01.03.2027|1,009 in the new office"
    "|Two for each site|4 every Monday|Office 365 E3 replaces 5 of them|80% in use|E5 for the 2027 audit".split("|"),
)
def test_ordinary_reasons_are_kept(reason):
    line = renewals.Line("s", "SPB", was=10, suggested=8, price=licences.Price(20.6, 20.6, "yours", 0))
    assert renewals.check(line, "9", reason)[0].reason == reason


def test_what_it_costs_is_refused_as_a_bare_number():
    line = renewals.Line("s", "SPB", was=20, suggested=8, price=licences.Price(20.0, 16.0, "yours", 25))
    for reason in ("We get 180 for it", "It comes to 2,160", "Down from 400", "Costs us 144"):
        assert "leave prices out of it" in renewals.check(line, "9", reason)[1], reason
    assert renewals.check(line, "9", "150 people, 9 of them in the office")[0]


def saved_with_reason(boss, tenant):
    assert save(boss, tenant, {"q:s-SPB": "7", "why:s-SPB": REASON}).status_code == 302


def test_the_clients_page_has_no_price_name_or_suggestion(db, alpha, boss):
    assert boss.get(f"/tenants/{alpha['id']}/renewals.pdf").status_code == 302  # nothing saved, nothing to send
    saved_with_reason(boss, alpha)
    text = client_page(boss.get(f"/tenants/{alpha['id']}/renewals.pdf"))
    assert "Alpha Ltd" in text and REASON in text and "5 fewer" in text
    for private in (
        "£",
        "GBP",
        "1,234",
        "1234",
        "10.30",
        "8,641",
        "8641",
        "boss",
        "Carol",
        "Gus",
        "suggested",
        "month",
    ):
        assert private not in text, private
    allowed = {"client", "due", "lapsed", "lines", "saved_at", "name", "was", "quantity", "reason"}
    fields = {f for c in (renewals.ClientCopy, renewals.ClientLine) for f in c.__dataclass_fields__}
    assert fields == allowed


def test_no_client_account_reaches_any_of_it(db, app, alpha, boss, full_client_portal):
    saved_with_reason(boss, alpha)
    make_user(db, "ceo", role="client", tenants=[alpha["id"]])
    c = app.test_client()
    login(c, "ceo")
    base = f"/tenants/{alpha['id']}/renewals"
    assert {c.get(u).status_code for u in ("/renewals", base, f"{base}.pdf")} <= {403, 404}
    assert {c.post(u).status_code for u in (base, f"{base}/clear")} <= {403, 404}
    for url in ("/", f"/tenants/{alpha['id']}", f"/tenants/{alpha['id']}/reports", "/search?q=renewals"):
        html = c.get(url, follow_redirects=True).get_data(as_text=True)
        assert REASON not in html and "/renewals" not in html, url


def test_who_sees_it_and_who_can_change_it(db, app, alpha, boss):
    saved_with_reason(boss, alpha)
    base = f"/tenants/{alpha['id']}/renewals"
    for n, row in enumerate(db.execute("SELECT key FROM roles WHERE key IS NOT NULL").fetchall()):
        role = roles.by_key(db, row["key"])
        everywhere = role.kind != permissions.CLIENT
        uid = make_user(
            db, f"u{n}", permissions.ROLE_COLUMN[role.kind], everywhere, () if everywhere else [alpha["id"]]
        )
        db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role.id, uid))
        c = app.test_client()
        login(c, f"u{n}")
        sees, works = (cap in role.capabilities for cap in ("billing.view", "billing.manage"))
        assert (c.get(base).status_code == 200) is sees, role.key
        assert (c.get("/renewals").status_code == 200) is sees, role.key
        assert (c.get(f"{base}.pdf").status_code == 200) is (sees and "export" in role.capabilities), role.key
        if sees:
            assert ("Save these numbers" in c.get(base).get_data(as_text=True)) is works
        if not works:
            assert c.post(base, data={"on": on(30)}).status_code in (403, 404), role.key
            assert c.post(f"{base}/clear", data={"on": on(30)}).status_code in (403, 404), role.key


def test_somebody_else_s_client_is_not_there(db, app, alpha, boss, two_tenants):
    saved_with_reason(boss, alpha)
    make_user(db, "sam", "analyst", tenants=[two_tenants[1]])
    role = roles.by_key(db, "account_manager")
    db.execute("UPDATE users SET role_id = ? WHERE username = 'sam'", (role.id,))
    c = app.test_client()
    login(c, "sam")
    base = f"/tenants/{alpha['id']}/renewals"
    assert [c.get(u).status_code for u in (base, f"{base}.pdf")] == [404, 404]
    assert [c.post(u, data={"on": on(30)}).status_code for u in (base, f"{base}/clear")] == [404, 404]
    assert "Alpha Ltd" not in c.get("/renewals").get_data(as_text=True)
    assert renewals.plans(db, [alpha["id"]])[alpha["id"]]


def test_the_numbers_are_kept_nowhere_else(db, alpha, boss, cfg):
    saved_with_reason(boss, alpha)
    boss.get(f"/tenants/{alpha['id']}/renewals.pdf")
    precomputed.refresh(db, alpha)
    logged = [
        tuple(r)
        for r in db.execute(
            "SELECT action, detail FROM audit_log WHERE action IN ('renewal_saved', 'report_downloaded')"
        )
    ]
    assert logged == [("renewal_saved", on(30)), ("report_downloaded", f"renewal.pdf, {on(30)}")]
    for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE '%VIRTUAL%'"
    ).fetchall():
        if row["name"] != "renewal_plans":
            said = " ".join(str(tuple(r)) for r in db.execute(f"SELECT * FROM {row['name']}"))
            assert REASON not in said, row["name"]
    kept = db.execute("SELECT data FROM summary_cache WHERE kind = 'renewals'").fetchone()
    assert "1234.56" not in str(tuple(kept))
    with zipfile.ZipFile(io.BytesIO(support.as_zip(support.build(db, cfg, include_identifiers=True)))) as z:
        assert REASON not in " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def test_deleting_a_client_deletes_its_numbers(db, alpha, boss):
    saved_with_reason(boss, alpha)
    delete_tenant(db, alpha, "boss")
    assert not db.execute("SELECT COUNT(*) FROM renewal_plans").fetchone()[0]


# -- Every client ---------------------------------------------------------------------------------------


def test_the_list_has_the_same_numbers_as_each_page(db, alpha, two_tenants, boss):
    bravo = collect(db, two_tenants[1], subs=[sub(SPB, 12, 12)], skus=SKUS[:1])
    saved_with_reason(boss, alpha)
    html = boss.get("/renewals").get_data(as_text=True)
    said = text_of(html)
    assert "2 renewals, 1 to prepare." in said
    [r] = worked_out(db, alpha)
    for amount in (r.cost.now, r.cost.then):
        assert f"£{amount:,.2f}" in said and f"£{amount:,.2f}" in text_of(page(boss, alpha))
    assert f'href="/tenants/{bravo["id"]}/renewals?on={on(12)}"' in html
    ready = boss.get("/renewals?show=done").get_data(as_text=True)
    table = re.search(r"<tbody>.*?</tbody>", ready, re.S)[0]
    assert "Alpha Ltd" in table and "Bravo Inc" not in table


def test_the_stored_row_is_what_a_page_would_work_out(db, alpha):
    fresh = renewals.facts(db, alpha)
    precomputed.refresh(db, alpha)
    assert renewals.read(db, [alpha])[alpha["id"]] == fresh
    assert date.fromisoformat(fresh["subs"][0]["due"]) == date.fromisoformat(on(30))
