"""A year's plan with costs: each line against the record it came from, that nothing counts twice, what's said when a
price isn't known, and that no cost reaches the client. Microsoft is simulated at the HTTP level."""

import io
import json
import re
import zipfile
from datetime import UTC, date, datetime, timedelta
from html import unescape

import pytest

from officesentry import (
    change_plan,
    laptops,
    licences,
    permissions,
    projects,
    renewals,
    roles,
    store,
    support,
    year_plan,
)
from officesentry.lifecycle import delete_tenant
from officesentry.reports import data_reports, precomputed
from officesentry.year_plan import CHANGE, LAPTOP, OWN, PROJECT, RENEWAL, Quarter
from tests import devicedata as dd
from tests import licencedata as ld
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_laptops import pc

SPB, ODD = "SPB", "MADE_UP_PLAN"
COST, LAPTOP_COST = 17.31, 843.17  # the MSP's own prices: neither they nor what they come to may reach a client


def in_days(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


def sku(part: str, paid: int, used: int) -> dict:
    return {
        "skuId": f"sku-{part}",
        "skuPartNumber": part,
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": paid, "warning": 0, "suspended": 0, "lockedOut": 0},
        "consumedUnits": used,
        "servicePlans": [
            {"servicePlanName": plan, "provisioningStatus": "Success"} for plan in ("AAD_PREMIUM", "INTUNE_A")
        ],
    }


def sub(part: str, total: int, ends_in: int, sid: str = "") -> dict:
    return ld.subscription(sid or f"s-{part}", f"sku-{part}", part, total=total, ends_in=ends_in)


def people(part: str, n: int) -> list[dict]:
    return [
        {
            **ld.user(f"id-{i}", f"P{i}", [ld.state(f"sku-{part}")]),
            "createdDateTime": "2024-03-01T09:00:00Z",
            "signInActivity": {"lastSignInDateTime": ld.days_from_now(-2)},
        }
        for i in range(n)
    ]


OLD = 5 * 365  # days since it was enrolled: due now
PCS = [
    pc("d1", "OLD-1", enrolled=OLD, serialNumber="AAAA111"),
    pc("d2", "OLD-2", enrolled=OLD, serialNumber="BBBB222"),
    pc("d3", "NEW-1", enrolled=10, serialNumber="CCCC333"),
]
SKUS = [sku(SPB, 12, 8), sku(ODD, 3, 3)]
SUBS = [sub(SPB, 12, 100), sub(ODD, 3, 100)]


def collect(db, tenant_id, pcs=PCS, subs=SUBS, **more):
    with pytest.MonkeyPatch.context() as swap:
        swap.setattr(dd, "MANAGED_DEVICES", pcs)
        seed_tenant(db, tenant_id, users=people(SPB, 8), skus=SKUS, subscriptions=subs, **more)
    return store.get_tenant(db, tenant_id)


@pytest.fixture(autouse=True)
def print_view(monkeypatch):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)


@pytest.fixture
def alpha(db, two_tenants):
    db.execute("INSERT INTO sku_prices VALUES (?, ?, '2026-10-01')", (SPB, COST))
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (laptops.PRICE_KEY, str(LAPTOP_COST)))
    return collect(db, two_tenants[0])


@pytest.fixture
def boss(db, client):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    return client


def of(plan, source) -> list[year_plan.Entry]:
    return [e for e in plan.everything if e.source == source]


def one(plan, source, title="") -> year_plan.Entry:
    (found,) = [e for e in of(plan, source) if title in e.title]
    return found


def text_of(resp) -> str:
    html = re.sub(r"<(script|style).*?</\1>", " ", resp.get_data(as_text=True), flags=re.S)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def url(tenant, more="") -> str:
    return f"/tenants/{tenant['id']}/year-plan{more}"


def change(c, tenant, entry, **form):
    resp = c.post(url(tenant), data={"id": entry.id, "line": entry.tokens, "quarter": "leave", **form})
    assert resp.status_code == 302, text_of(resp)


def tick(c, tenant, entries, priced=()):
    data = {
        "entry": [json.dumps(e.tokens) for e in entries],
        "shown": [e.id for e in entries],
        "priced": [e.id for e in priced],
    }
    assert c.post(url(tenant, "/client"), data=data).status_code == 302


# -- Quarters ------------------------------------------------------------------------------------------------


def test_a_plan_starts_with_the_next_quarter_when_this_one_is_nearly_over():
    assert year_plan.default_start(date(2026, 12, 25)) == Quarter(2027, 1)
    assert year_plan.default_start(date(2026, 11, 1)) == Quarter(2026, 4)
    assert Quarter(2026, 4).plus(1).label == "January to March 2027"
    assert Quarter(2027, 1).last == date(2027, 3, 31)
    assert Quarter.parse("2027-Q3").key == "2027-Q3" and Quarter.parse("2027-Q5") is None


# -- The records ----------------------------------------------------------------------------------------------


def test_each_line_is_its_record_with_the_same_number(db, alpha):
    plan = year_plan.build(db, alpha)
    report = data_reports.build(db, alpha, "laptop-replacement")
    due = next(t.value for t in report.tiles if t.label == "Replace now")
    old = one(plan, LAPTOP)
    assert len(old.lines) == due == 2 and old.cost == round(due * LAPTOP_COST, 2)
    assert old.title == "Replace 2 laptops"

    (renewal,) = [
        r
        for r in renewals.work_out(
            renewals.facts(db, alpha, horizon=200), {}, licences.price_book(db, alpha), in_days(0)
        )
        if r.due == in_days(100)
    ]
    spb = next(x for x in renewal.lines if x.part == SPB)
    assert one(plan, RENEWAL, spb.name).cost == round(spb.quantity * COST * 12, 2)

    assert {e.first.ref for e in of(plan, PROJECT)} == {r.project.key for r in projects.recommend(db, alpha)}
    assert of(plan, PROJECT)
    affected = {c.deadline.ref for c in change_plan.build(db, [alpha]).changes if c.on_plan}
    assert {e.first.ref for e in of(plan, CHANGE)} <= affected


def test_every_line_opens_its_record(db, alpha, boss):
    plan = year_plan.build(db, alpha)
    assert {e.source for e in plan.everything} >= {LAPTOP, RENEWAL, PROJECT}
    for e in plan.everything:
        assert e.href and boss.get(e.href.partition("#")[0]).status_code == 200, e.title
    names = text_of(boss.get(one(plan, LAPTOP).href.partition("#")[0]))
    assert "OLD-1" in names and "OLD-2" in names and " 2 of 3 " in names


def test_a_laptop_enrolled_twice_is_one_line(db, two_tenants, alpha):
    again = pc("d9", "OLD-1-AGAIN", enrolled=OLD, seen=0, serialNumber="aaaa111 ")
    tenant = collect(db, alpha["id"], [*PCS, again])
    plan = year_plan.build(db, tenant)
    entry = one(plan, LAPTOP)
    assert sorted(x.title for x in entry.lines) == ["OLD-1-AGAIN", "OLD-2"]
    assert entry.cost == round(2 * LAPTOP_COST, 2)
    assert any("enrolled in Intune more than once" in text for text, _ in plan.notes)


@pytest.mark.parametrize("serial", ["To be filled by O.E.M.", "0000000", "", None, "System Serial Number"])
def test_laptops_without_a_real_serial_number_stay_apart(db, alpha, serial):
    pcs = [pc(f"x{n}", f"PC-{n}", enrolled=OLD, serialNumber=serial) for n in range(3)]
    assert len(one(year_plan.build(db, collect(db, alpha["id"], pcs)), LAPTOP).lines) == 3


def test_moving_some_laptops_moves_those_and_counts_each_once(db, alpha, boss):
    plan = year_plan.build(db, alpha)
    entry, before = one(plan, LAPTOP), plan.total.amount
    later = plan.start.plus(2)
    assert boss.post(url(alpha), data={"line": entry.tokens[:1], "quarter": later.key}).status_code == 302
    after = year_plan.build(db, alpha)
    assert [len(e.lines) for e in of(after, LAPTOP)] == [1, 1]
    assert after.parts[2].entries[0].tokens == entry.tokens[:1]
    assert after.total.amount == before
    tokens = [x.token for e in after.everything for x in e.lines]
    assert len(tokens) == len(set(tokens))


def test_a_re_enrolled_laptop_keeps_what_was_said(db, alpha, boss):
    change(
        boss, alpha, one(year_plan.build(db, alpha), LAPTOP), agreed="1", quarter=year_plan.places(in_days(0))[3].key
    )
    wiped = pc("fresh", "OLD-1", enrolled=1, serialNumber="AAAA111")
    plan = year_plan.build(db, collect(db, alpha["id"], [wiped, *PCS[1:]]))
    assert len(one(plan, LAPTOP).lines) == 2 and one(plan, LAPTOP).first.agreed and not plan.gone


def test_looking_further_ahead_changes_no_renewal_page(db, two_tenants):
    """Spare licences come off the soonest renewal, then the undated one, as on Renewals to prepare."""
    soon, undated, far = sub(SPB, 4, 20, "soon"), sub(SPB, 4, 20, "undated"), sub(SPB, 4, 200, "far")
    undated["nextLifecycleDateTime"] = None
    tenant = collect(db, two_tenants[0], subs=[soon, undated, far])
    book, today = licences.price_book(db, tenant), in_days(0)

    def numbers(horizon):
        found = renewals.work_out(renewals.facts(db, tenant, horizon=horizon), {}, book, today)
        return {x.subscription: x.suggested for r in found for x in r.lines}

    near, whole = numbers(renewals.HORIZON), numbers(400)
    assert near.keys() == {"soon", "undated"} and whole.keys() == {"soon", "undated", "far"}
    assert {k: whole[k] for k in near} == near
    assert sum(whole.values()) == 8  # the eight in use, however they're split


def test_next_year_s_renewal_starts_afresh(db, alpha, boss):
    entry = one(year_plan.build(db, alpha), RENEWAL, licences.sku_name(SPB))
    change(boss, alpha, entry, price="2000", agreed="1")
    moved = year_plan.build(db, collect(db, alpha["id"], subs=[sub(SPB, 12, 110), sub(ODD, 3, 100)]))
    assert one(moved, RENEWAL, entry.title).first.agreed  # ten days later is the same renewal
    renewed = year_plan.build(db, collect(db, alpha["id"], subs=[sub(SPB, 12, 100 + 365), sub(ODD, 3, 100)]))
    fresh = one(renewed, RENEWAL, entry.title)
    assert not fresh.first.agreed and fresh.price is None and not renewed.gone


def test_a_record_that_goes_leaves_the_total_and_is_named(db, alpha, boss):
    change(boss, alpha, one(year_plan.build(db, alpha), LAPTOP), price="999", agreed="1")
    tenant = collect(db, alpha["id"], PCS[1:])
    plan = year_plan.build(db, tenant)
    assert [r.title for r in plan.gone] == ["OLD-1"] and one(plan, LAPTOP).cost == 999
    assert "No longer in its report" in text_of(boss.get(url(alpha)))
    boss.post(url(alpha, "/clear"), data={"line": [plan.gone[0].token, one(plan, LAPTOP).id]})
    after = year_plan.build(db, tenant)
    assert not after.gone and one(after, LAPTOP).price == 999  # one still on the plan isn't cleared by that form


def test_a_report_that_cannot_be_read_is_not_a_laptop_that_has_gone(db, alpha, boss):
    change(boss, alpha, one(year_plan.build(db, alpha), LAPTOP), agreed="1")
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = 'devices'", (alpha["id"],))
    plan = year_plan.build(db, alpha)
    assert not plan.gone and [what for what, _ in plan.problems] == ["Laptop replacement plan"]
    assert "client's version" not in plan.problems[0][1]
    db.execute("UPDATE year_plan_lines SET shown = 1")
    (_, why), *_ = year_plan.build(db, alpha).problems
    assert "The client's version is missing 2 lines from there." in why
    page = text_of(boss.get(url(alpha)))
    assert "Laptop replacement plan isn't on this plan" in page and "No longer in" not in page


def test_agreeing_a_project_is_the_project_s_own_status(db, alpha, boss):
    entry = of(year_plan.build(db, alpha), PROJECT)[0]
    projects.set_status(db, alpha["id"], entry.first.ref, "proposed", "Call Ann first", "boss")
    change(boss, alpha, entry, agreed="1", quarter=year_plan.default_start(in_days(0)).key)
    kept = projects.statuses(db, alpha["id"])[entry.first.ref]
    assert (kept["status"], kept["note"]) == ("agreed", "Call Ann first")
    assert not db.execute("SELECT 1 FROM year_plan_lines WHERE agreed_at IS NOT NULL").fetchone()
    projects.set_status(db, alpha["id"], entry.first.ref, "declined", "", "boss")
    plan = year_plan.build(db, alpha)
    assert entry.id not in {e.id for e in plan.everything} and not plan.gone


# -- Money ----------------------------------------------------------------------------------------------------


def test_what_has_no_price_is_said_and_never_nothing(db, alpha, boss):
    plan = year_plan.build(db, alpha)
    odd = one(plan, RENEWAL, licences.sku_name(ODD))
    assert odd.cost is None
    assert plan.total.unpriced == sum(e.cost is None for e in plan.entries) > 0
    page = text_of(boss.get(url(alpha)))
    assert "Not priced" in page and "£0.00" not in page
    assert f"with {plan.total.unpriced} line" in year_plan.lead(plan)


@pytest.mark.parametrize("typed", ["0", "0.00", "-5", "lots", "1.234", "nan", "1e5", "99999999999"])
def test_a_price_that_is_not_one_is_refused(db, alpha, boss, typed):
    entry = one(year_plan.build(db, alpha), LAPTOP)
    resp = boss.post(url(alpha), data={"id": entry.id, "line": entry.tokens, "price": typed})
    assert resp.status_code == 400 and "Nothing was saved" in text_of(resp)
    assert not db.execute("SELECT 1 FROM year_plan_lines").fetchone()


def test_a_price_for_another_number_of_licences_stops_counting(db, alpha, boss):
    name = licences.sku_name(SPB)
    entry = one(year_plan.build(db, alpha), RENEWAL, name)
    n = entry.first.quantity
    change(boss, alpha, entry, price="2222")
    entry = one(year_plan.build(db, alpha), RENEWAL, name)
    tick(boss, alpha, [entry], [entry])
    assert "£2,222.00" in text_of(boss.get(url(alpha, ".pdf")))
    db.execute("UPDATE year_plan_lines SET basis = ?", (n + 1,))
    now = one(year_plan.build(db, alpha), RENEWAL, name)
    assert now.first.stale and now.price is None and now.cost == now.worked_out
    said = text_of(boss.get(url(alpha, ".pdf")))
    assert "2,222" not in said and "Price to follow" in said


def test_a_subscription_nobody_renews_has_nothing_to_pay(db, alpha):
    due = in_days(100).isoformat()
    renewals.save(db, alpha["id"], due, [renewals.Plan(f"s-{ODD}", ODD, 3, 3, 0, "Not used")], "boss")
    entry = one(year_plan.build(db, alpha), RENEWAL, licences.sku_name(ODD))
    assert entry.first.ends and entry.cost == 0 and "Let it end" in entry.client_detail


# -- What the client gets ---------------------------------------------------------------------------------------


def money_never_shown(tenant, plan) -> set[str]:
    """Every amount only staff may see, as a page would write it, with and without its pence and separators."""
    amounts = {COST, LAPTOP_COST, 55.55, 555.5}
    amounts |= {x for e in plan.everything for x in (e.worked_out, e.first.worked_out, e.first.before_margin) if x}
    amounts |= {t.amount for t in (plan.total, *(p.total for p in plan.parts)) if t.amount}
    return {w for a in amounts for w in (f"{a:,.2f}", f"{a:.2f}", f"{a:,.0f}") if len(w) > 2}


def test_no_cost_reaches_the_client(db, alpha, boss):
    db.execute("INSERT INTO settings (key, value) VALUES ('prices.margin', '20')")
    db.execute(
        "INSERT INTO bills (id, distributor, month, state, file_hash, uploaded_by, uploaded_at)"
        " VALUES (1, 'N', '2026-12', 'kept', 'x', 'jo', '2026-12-02T00:00:00Z')"
    )
    db.execute(
        "INSERT INTO bill_lines (bill_id, row, customer, customer_key, product, product_key, quantity, amount, kind)"
        " VALUES (1, 2, ?, 'x', 'Microsoft 365 Business Premium', 'x', 10, 5555000, 'full')",
        (alpha["name"],),
    )
    plan = year_plan.build(db, alpha)
    laptop = one(plan, LAPTOP)
    tick(boss, alpha, plan.everything, plan.everything)  # with a price ticked for every line, though none was typed
    said = text_of(boss.get(url(alpha, ".pdf")))
    assert "Replace 2 laptops" in said and "£" not in said and "Price to follow" in said
    assert "have no price" in said or "don't have prices" in said

    change(boss, alpha, laptop, price="1250")
    assert "£" not in text_of(boss.get(url(alpha, ".pdf")))  # typed, but not ticked
    laptop = one(year_plan.build(db, alpha), LAPTOP)
    tick(boss, alpha, [laptop], [laptop])
    resp = boss.get(url(alpha, ".pdf"))
    said = text_of(resp)
    assert set(re.findall(r"£[\d,.]*\d", said)) == {"£2,500.00"}
    html = resp.get_data(as_text=True)
    plan = year_plan.build(db, alpha)
    for amount in money_never_shown(alpha, plan) - {"2,500.00", "2500.00", "2,500"}:
        assert not re.search(rf"(?<![\d.,]){re.escape(amount)}(?![\d.,]*\d)", said), amount
    for staff in ("worked out", "margin", "OLD-1", "ann@x.com", "Handed to", "boss"):
        assert staff not in html, staff


def test_the_client_s_plan_has_no_field_for_a_cost():
    assert set(year_plan.ClientLine.__dataclass_fields__) == {"title", "detail", "price", "ends", "agreed"}
    assert set(year_plan.ClientPlan.__dataclass_fields__) == {"client", "label", "quarters", "currency", "prepared"}


def test_the_client_s_plan_has_only_what_was_ticked(db, alpha, boss):
    assert boss.get(url(alpha, ".pdf")).status_code == 302
    plan = year_plan.build(db, alpha)
    chosen, others = one(plan, LAPTOP), [e for e in plan.everything if e.source != LAPTOP]
    tick(boss, alpha, [chosen])
    said = text_of(boss.get(url(alpha, ".pdf")))
    assert chosen.client_title in said
    for e in others:
        assert e.client_title not in said


def test_the_client_s_total_adds_up_only_the_prices_it_shows(db, alpha, boss):
    now = Quarter.of(datetime.now(UTC).date()).plus(1).key
    for title, price in (("Firewall", "1200"), ("Cabling", "4321.99")):
        boss.post(url(alpha, "/add"), data={"title": title, "price": price, "quarter": now})
    plan = year_plan.build(db, alpha)
    firewall, cabling = one(plan, OWN, "Firewall"), one(plan, OWN, "Cabling")
    tick(boss, alpha, [firewall, cabling], [firewall])
    said = text_of(boss.get(url(alpha, ".pdf")))
    assert "Cabling" in said and re.findall(r"£[\d,.]*\d", said) == ["£1,200.00", "£1,200.00"]
    assert "1 item has no price yet and isn't in that total" in said


def test_a_new_line_is_hidden_and_a_price_typed_later_waits_to_be_ticked(db, alpha, boss):
    laptop = one(year_plan.build(db, alpha), LAPTOP)
    change(boss, alpha, laptop, price="1250")
    laptop = one(year_plan.build(db, alpha), LAPTOP)
    tick(boss, alpha, [laptop], [laptop])
    change(boss, alpha, laptop, price="")
    change(boss, alpha, laptop, price="1300")
    assert "£" not in text_of(boss.get(url(alpha, ".pdf")))
    more = pc("d5", "OLD-5", enrolled=OLD, serialNumber="EEEE555")
    collect(db, alpha["id"], [*PCS, more])
    assert "Replace 2 laptops" in text_of(boss.get(url(alpha, ".pdf")))


@pytest.mark.parametrize(
    ("title", "price", "ok"),
    [
        ("New firewall", "1200", True),
        ("Two 4K screens for reception", "1200", True),
        ("New firewall, £1,200", "", False),
        ("New firewall 1200", "1200", False),
        ("Support at 40 a month", "", False),
        ("", "10", False),
    ],
)
def test_adding_a_line_of_your_own(db, alpha, boss, title, price, ok):
    start = year_plan.default_start(in_days(0))
    resp = boss.post(url(alpha, "/add"), data={"title": title, "price": price, "quarter": start.key})
    assert resp.status_code == (302 if ok else 400)
    mine = of(year_plan.build(db, alpha), OWN)
    assert [(e.title, e.cost) for e in mine] == ([(title, float(price))] if ok else [])
    if ok:
        change_and_remove(db, alpha, boss, mine[0])


def change_and_remove(db, alpha, boss, entry):
    change(boss, alpha, entry, title="Firewall", detail="The old one is out of support", price="")
    (entry,) = of(year_plan.build(db, alpha), OWN)
    assert (entry.title, entry.detail, entry.cost) == ("Firewall", "The old one is out of support", None)
    change(boss, alpha, entry, remove="1")
    assert not of(year_plan.build(db, alpha), OWN)


# -- Who sees it ---------------------------------------------------------------------------------------------------


def as_role(db, app, tenant, key, name, tenants=None):
    role = roles.by_key(db, key)
    tenants = [tenant["id"]] if tenants is None else tenants
    uid = make_user(db, name, permissions.ROLE_COLUMN[role.kind], False, tenants)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role.id, uid))
    c = app.test_client()
    login(c, name)
    return c, role


def test_each_role_sees_and_changes_what_it_may(db, app, alpha, boss):
    tick(boss, alpha, [one(year_plan.build(db, alpha), RENEWAL, licences.sku_name(SPB))])
    for n, row in enumerate(db.execute("SELECT key FROM roles WHERE key IS NOT NULL").fetchall()):
        c, role = as_role(db, app, alpha, row["key"], f"u{n}")
        sees = {"billing.view", "reports.tenant"} <= set(role.capabilities)
        assert (c.get(url(alpha)).status_code == 200) is sees, role.key
        assert (c.get(url(alpha, ".pdf")).status_code == 200) is (sees and "export" in role.capabilities), role.key
        if not (sees and "billing.manage" in role.capabilities):
            for path in ("", "/add", "/client", "/clear"):
                assert c.post(url(alpha, path)).status_code in (403, 404), role.key
        if role.kind == permissions.CLIENT:
            for page in ("/", f"/tenants/{alpha['id']}", f"/tenants/{alpha['id']}/reports"):
                assert "year-plan" not in c.get(page, follow_redirects=True).get_data(as_text=True)


def test_someone_without_device_reports_sees_no_laptop_and_cannot_send_half_a_plan(db, app, alpha, boss):
    tick(boss, alpha, year_plan.build(db, alpha).everything)
    c, role = as_role(db, app, alpha, "account_manager", "sam")
    assert "reports.devices" not in role.capabilities
    page = text_of(c.get(url(alpha)))
    assert "Replace 2 laptops" not in page and "OLD-1" not in page
    assert "Laptop replacement plan: not shown, because your role can't open that report" in page
    assert c.get(url(alpha, ".pdf")).status_code == 302
    token = f"{LAPTOP}:AAAA111"
    c.post(url(alpha), data={"line": token, "price": "5"})
    assert not db.execute("SELECT 1 FROM year_plan_lines WHERE price IS NOT NULL").fetchone()


def test_somebody_else_s_client_is_not_there(db, app, alpha, two_tenants):
    c, _ = as_role(db, app, alpha, "account_manager", "sam", [two_tenants[1]])
    assert [c.get(url(alpha, p)).status_code for p in ("", ".pdf")] == [404, 404]
    assert {c.post(url(alpha, p)).status_code for p in ("", "/add", "/client", "/clear")} == {404}


def test_it_is_kept_nowhere_else(db, alpha, boss, cfg):
    boss.post(url(alpha, "/add"), data={"title": "Zanzibar move", "price": "4321.99", "quarter": "none"})
    entry = one(year_plan.build(db, alpha), OWN)
    tick(boss, alpha, [entry], [entry])
    boss.get(url(alpha, ".pdf"))
    precomputed.refresh(db, alpha)
    tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE '%VIRTUAL%'").fetchall()
    for row in tables:
        if row["name"] != "year_plan_lines":
            kept = " ".join(str(tuple(r)) for r in db.execute(f"SELECT * FROM {row['name']}"))
            assert "Zanzibar" not in kept and "4321.99" not in kept, row["name"]
    with zipfile.ZipFile(io.BytesIO(support.as_zip(support.build(db, cfg, include_identifiers=True)))) as z:
        assert "Zanzibar" not in " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
    delete_tenant(db, alpha, "boss")
    assert not db.execute("SELECT COUNT(*) FROM year_plan_lines").fetchone()[0]


def test_a_client_with_nothing_collected(db, two_tenants, boss):
    tenant = store.get_tenant(db, two_tenants[1])
    page = text_of(boss.get(url(tenant)))
    assert "Nothing is planned" in page and "Laptop replacement plan isn't on this plan" in page and "£0" not in page
