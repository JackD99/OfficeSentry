"""Distributors' bills: reading a file whose shape isn't known, whose each name is, what differs from what clients have,
and who may see any of it. Every bill here is made up, in the published shape of the file it stands for. What clients
have is collected the way the worker does it, from Microsoft simulated at the HTTP level."""

import csv
import io
import re
from datetime import UTC, date, datetime, timedelta
from html import unescape

import pytest

from officesentry import bill_file, bills, permissions, retention, roles, seats, store
from officesentry.db import transaction
from officesentry.lifecycle import delete_tenant
from officesentry.reports import bill_tables
from tests.conftest import login, make_user
from tests.seatdata import World, collect

PREMIUM, BASIC, E3 = "Microsoft 365 Business Premium", "Microsoft 365 Business Basic", "Microsoft 365 E3"
SECRET = "Zanzibar Freight"  # a name on a bill, and a price, that turn up nowhere by chance
COST = "8431.77"


def sku(part: str, bought: int) -> dict:
    return {
        "skuId": f"sku-{part.lower()}",
        "skuPartNumber": part,
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": bought},
        "consumedUnits": 1,
        "servicePlans": [],
    }


def have(db, tenant_id: int, at: datetime | None = None, **bought) -> None:
    """Collect the client with these licences: ``SPB=10``."""
    world = World(skus=[sku(part, n) for part, n in bought.items()])
    done = collect(db, tenant_id, world, at=at or datetime.now(UTC) - timedelta(hours=1), only=("tenant_profile",))
    assert set(done.values()) == {"succeeded"}


THIS = seats.month_of(datetime.now(UTC))
LAST = seats.shift(THIS, -1)


def first(month: str) -> date:
    return date.fromisoformat(f"{month}-01")


def last(month: str) -> date:
    return first(seats.shift(month, 1)) - timedelta(days=1)


def as_csv(*rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


def simple(month: str, *rows, currency="GBP") -> str:
    """A plain distributor's file: (client, product, how many, price of one)."""
    head = ["Customer", "Product", "Qty", "Unit price", "Line total", "Currency", "Period start", "Period end"]
    dates = [first(month).isoformat(), last(month).isoformat()]
    return as_csv(head, *([c, p, n, u, round(n * u, 2), currency, *dates] for c, p, n, u in rows))


# -- Reading a file -------------------------------------------------------------------------------------

MICROSOFT = [
    "PartnerId", "CustomerId", "CustomerName", "CustomerDomainName", "MpnId", "InvoiceNumber", "ProductId",
    "ProductName", "SkuName", "ChargeType", "UnitPrice", "Quantity", "Subtotal", "TaxTotal", "Total",
    "Currency", "PublisherName",
    "SubscriptionId", "ChargeStartDate", "ChargeEndDate", "TermAndBillingCycle", "EffectiveUnitPrice",
    "BillableQuantity", "BillingFrequency",
]  # fmt: skip
GUID = "11111111-2222-3333-4444-555555555555"


def microsoft(*lines, month=THIS) -> str:
    """Rows of (kind of charge, quantity, price, from, to), each on one subscription unless a sixth value names it."""
    rows = []
    for charge, n, price, start, end, *more in lines:
        rows.append(
            ["p", GUID, "Alpha Limited", "alpha.onmicrosoft.com", "9", "G1", "CFQ", "Microsoft 365 Business Premium",
             "Microsoft 365 Business Premium", charge, f"'{price}", f"'{n}.0000", round(n * price, 2), "'0E-20",
             round(n * price * 1.2, 2), "GBP", "Microsoft Corporation", more[0] if more else "s-1",
             f"{start}T00:00:00Z", f"{end}T00:00:00Z", "One-Year commitment for monthly/yearly billing", price,
             f"{n}", "Monthly"]
        )  # fmt: skip
    return as_csv(MICROSOFT, *rows)


def settled(text: str):
    bill = bill_file.read(text)
    assert bill.ok, (bill.error, bill.missing, bill.ask_order)
    return bill_file.settle(bill.lines)[0]


def test_reads_microsofts_own_file():
    bill = bill_file.read(microsoft(("cycleCharge", 12, 16.6, first(THIS), last(THIS))))
    assert bill.ok and not bill.unread and bill.month == THIS
    (x,) = bill.lines
    assert (x.customer, x.directory_id, x.domain) == ("Alpha Limited", GUID, "alpha.onmicrosoft.com")
    assert (x.quantity, x.amount, x.currency, x.kind) == (12, 1_992_000, "GBP", bill_file.FULL)  # before tax


def test_microsofts_changes_of_quantity_are_the_old_number_off_and_the_whole_new_one_on():
    a, b, c, end = first(THIS), first(THIS) + timedelta(10), first(THIS) + timedelta(18), last(THIS)
    assert settled(microsoft(("new", 10, 16.6, a, end))) == 10
    grown = [("new", 10, 16.6, a, end), ("addQuantity", -10, 11, b, end), ("addQuantity", 12, 11, b, end)]
    assert settled(microsoft(*grown)) == 12
    shrunk = [*grown, ("removeQuantity", -12, 6, c, end), ("removeQuantity", 8, 6, c, end)]
    assert settled(microsoft(*shrunk)) == 8
    # In the months after, the change comes alone, and says how many there are all the same.
    assert settled(microsoft(("addQuantity", -10, 11, b, end), ("addQuantity", 12, 11, b, end))) == 12
    assert settled(microsoft(("new", 10, 16.6, a, end), ("cancelImmediate", -10, 16.6, a, end))) == 0


def test_a_credit_for_the_customer_is_money_and_not_licences():
    a, end = first(THIS), last(THIS)
    bill = bill_file.read(microsoft(("cycleCharge", 5, 16.6, a, end), ("customerCredit", -5, 2, a, end)))
    assert bill_file.settle(bill.lines) == (5, "")
    assert [x.kind for x in bill.lines] == [bill_file.FULL, bill_file.MONEY]


def test_reads_pax8_invoice_items_by_what_the_msp_pays():
    head = ["company_name", "sku", "description", "type", "quantity", "price", "sub_total", "cost", "cost_total",
            "start_period", "end_period", "term", "currency_code"]  # fmt: skip
    a, end = first(THIS).isoformat(), last(THIS).isoformat()
    text = as_csv(
        head,
        ["Alpha", "MST-1", PREMIUM, "subscription", 10, 20, 200, 16.6, 166, a, end, "Monthly", "USD"],
        ["Alpha", "MST-1", PREMIUM, "prorate", 2, 10, 20, 8.3, 16.6, f"{THIS}-15", end, "Monthly", "USD"],
        ["Alpha", "MST-1", PREMIUM, "rebate", 1, 0, 0, -3, -3, a, end, "Monthly", "USD"],
        ["", "", "", "", "", "", 220, "", 179.6, "", "", "", ""],
    )
    bill = bill_file.read(text)
    assert bill.ok and [x.kind for x in bill.lines] == ["full", "change", "money"]
    assert sum(x.amount for x in bill.lines) == 1_796_000 and bill.passed == 1
    assert bill_file.settle(bill.lines) == (12, "")


def test_reads_headings_below_a_title_other_separators_and_other_ways_to_write_numbers():
    text = (
        "Contoso Distribution;;;;\nRechnung;;;;\n"
        "End customer;Licence;Seats;Net amount (EUR);Billing period\n"
        '"Müller & Söhne";Microsoft 365 Business Basic;1.200;"6.120,50";01.12.2026 - 31.12.2026\n'
        "Total;;;6.120,50;\n"
    )
    bill = bill_file.read(text)
    assert bill.ok, bill
    (x,) = bill.lines
    assert (x.customer, x.quantity, x.amount, x.currency) == ("Müller & Söhne", 1200, 61_205_000, "EUR")
    assert (x.starts, x.ends) == ("2026-12-01", "2026-12-31")


@pytest.mark.parametrize(
    ("text", "comma", "value"),
    [
        ("'1.0000", False, 1), ("'0E-20", False, 0), ("£1,234.50", False, 1234.5), ("(12.00)", False, -12),
        ("12.00-", False, -12), ("−£4.20", False, -4.2), ("1.234,50", True, 1234.5), ("1,200", False, 1200),
        ("1.200", True, 1200), ("", False, None), ("ten", False, None), ("1e99", False, None), ("nan", False, None),
        ("=1+1", False, None), ("9" * 90, False, None),
    ],
)  # fmt: skip
def test_numbers(text, comma, value):
    found = bill_file.number(text, comma)
    assert (float(found) if found is not None else None) == value


def test_dates_that_could_be_either_way_round_are_asked_about():
    rows = [["Client", "Product", "Qty", "Amount", "From", "To"], ["Alpha", PREMIUM, 1, 5, "01/02/2026", "03/02/2026"]]
    bill = bill_file.read(as_csv(*rows))
    assert bill.ask_order and not bill.lines and not bill.ok
    known = bill_file.read(as_csv(*rows), {**bill_file.layout_of(bill), "order": "mdy"})
    assert (known.lines[0].starts, known.lines[0].ends) == ("2026-01-02", "2026-03-02")
    rows.append(["Alpha", BASIC, 1, 5, "01/02/2026", "28/02/2026"])
    assert bill_file.read(as_csv(*rows)).order == "dmy"


def test_what_cant_be_read_is_said():
    bill = bill_file.read(as_csv(["Client", "Product", "Qty", "Amount"], ["A", PREMIUM, "lots", 5], ["B", BASIC, 2, 9]))
    assert len(bill.lines) == 1 and bill.unread == [(2, PREMIUM, "Can't read how many")]
    assert bill_file.read(as_csv(["Who", "What", "N", "M"], ["A", "B", 1, 2])).missing == (
        "customer", "product", "quantity", "amount",
    )  # fmt: skip
    assert "Excel" in bill_file.not_text(b"PK\x03\x04rest") and "PDF" in bill_file.not_text(b"%PDF-1.7")
    many = "\n".join(["Client,Product,Qty,Amount", *["A,B,1,1"] * (bill_file.MAX_ROWS + 1)])
    assert "Split it" in bill_file.read(many).error
    assert "columns" in bill_file.read("\n".join([",".join("a" * (bill_file.MAX_COLUMNS + 1))] * 3)).error


def test_names_are_one_line_of_plain_text():
    assert bill_file.clean("  Al\u202epha\x07\n\tLtd\u200b ") == "Alpha Ltd"
    assert len(bill_file.clean("x" * 9999)) == bill_file.MAX_CELL


# -- Adding a bill and comparing it ---------------------------------------------------------------------


@pytest.fixture
def boss(db, client):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    return client


def send(client, text, distributor="Northwind Cloud", name="bill.csv"):
    data = text if isinstance(text, bytes) else text.encode()
    return client.post(
        "/bills/add",
        data={"distributor": distributor, "file": (io.BytesIO(data), name)},
        content_type="multipart/form-data",
    )


def add(client, text, month=THIS, distributor="Northwind Cloud", **form):
    """Upload a bill and keep it. The answer to keeping it."""
    sent = send(client, text, distributor)
    assert sent.status_code == 302, words(sent)
    return client.post(f"{sent.location}/keep", data={"distributor": distributor, "month": month, **form})


def words(resp) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", resp.get_data(as_text=True))).split())


def options(client) -> dict[str, str]:
    """The names still asked about -> their field on the page."""
    html = client.get("/bills/names").get_data(as_text=True)
    return {unescape(n): f for f, n in re.findall(r'<select name="(is-\w+)"[^>]*aria-label="What ([^"]+) is"', html)}


def match(client, **what):
    fields = options(client)
    return client.post("/bills/names", data={fields[name.replace("_", " ")]: value for name, value in what.items()})


def rows(db, month=THIS) -> dict[tuple[str, str], bills.Compared]:
    return {(r.tenant["name"], r.licence): r for r in bills.compare(db, month).rows}


def test_two_months_in_a_row_and_the_second_asks_nothing(boss, db, two_tenants):
    alpha, bravo = two_tenants
    then = datetime.combine(last(LAST), datetime.min.time(), UTC) + timedelta(hours=20)
    for at in (then, None):
        have(db, alpha, at, SPB=10, O365_BUSINESS_ESSENTIALS=3)
        have(db, bravo, at, SPE_E3=5)
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 16.60, '2026-01-01')"
    )

    def bill(month):
        return simple(
            month, ("Alpha Group", "M365 BP annual (NCE)", 12, 17.10), ("Bravo Inc", E3, 5, 30.0),
            (SECRET, PREMIUM, 2, 16.6),
        )  # fmt: skip

    done = add(boss, bill(LAST), LAST)
    assert done.location == "/bills/names"
    assert set(options(boss)) == {"Alpha Group", SECRET, "M365 BP annual (NCE)"}  # Bravo and E3 are exactly theirs
    fields = options(boss)
    done = boss.post(
        "/bills/names",
        data={fields["Alpha Group"]: alpha, fields[SECRET]: "none", fields["M365 BP annual (NCE)"]: "SPB"},
    )
    assert done.location == f"/bills/month/{LAST}"

    done = add(boss, bill(THIS), THIS)
    assert done.location == f"/bills/month/{THIS}"  # straight to the differences
    assert not options(boss)
    for month in (LAST, THIS):
        found = rows(db, month)
        premium = found[("Alpha Ltd", PREMIUM)]
        assert (premium.billed, premium.has, premium.difference) == (12, 10, 2)
        assert premium.results == [bills.OVER, bills.PRICE] and premium.worth == (2 * 17.10, "GBP")
        assert found[("Alpha Ltd", BASIC)].results == [bills.UNDER]
        assert found[("Bravo Inc", E3)].results == [bills.SAME]
    page = words(boss.get(f"/bills/month/{THIS}"))
    assert f"row 2: 12 × M365 BP annual (NCE), £205.20, {first(THIS).day}" in page  # its line, beside the client's own
    assert "2 too many" in page and "you entered £16.60" in page and "3 not on the bill" in page
    assert "Bravo Inc" not in page and SECRET not in page  # only the differences
    assert "Bravo Inc" in words(boss.get(f"/bills/month/{THIS}?show=same"))


def test_never_guesses_between_two_clients_or_two_licences(boss, db, two_tenants):
    alpha, bravo = two_tenants
    db.execute("UPDATE tenants SET name = 'Alpha Ltd' WHERE id = ?", (bravo,))  # two clients with one name
    for t in two_tenants:
        have(db, t, SPB=1)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 1, 16), ("Alpha", "Office 365 Business Premium", 1, 9)))
    asked = options(boss)
    assert set(asked) == {"Alpha Ltd", "Alpha", "Office 365 Business Premium"}
    html = boss.get("/bills/names").get_data(as_text=True)
    assert "selected" not in html.split('id="names"')[1].split("</table>")[0]  # offered, never chosen
    assert not bills.compare(db, THIS).rows and not bills.compare(db, THIS).absent_known


def test_two_customers_of_a_distributor_with_one_name_are_told_apart_by_their_number(boss, db, two_tenants):
    alpha, _ = two_tenants
    have(db, alpha, SPB=4)
    head = ["Customer ID", "Customer name", "Product", "Quantity", "Unit price"]
    add(boss, as_csv(head, ["C1", "Alpha Ltd", PREMIUM, 4, 16], ["C2", "Alpha Ltd", PREMIUM, 9, 16]), currency="GBP")
    lines = bills.lines_of(db, [b.id for b in bills.every(db)])
    asked = [a for a in bills.to_ask(lines, bills.Clients(db, lines), bills.Products(db)) if a.kind == "client"]
    assert [a.key for a in asked] == ["id c1", "id c2"]
    with transaction(db):
        bills.say(db, "Northwind Cloud", "client", "id c1", "Alpha Ltd", alpha, "boss")
        bills.say(db, "Northwind Cloud", "client", "id c2", "Alpha Ltd", None, "boss")
    assert rows(db)[("Alpha Ltd", PREMIUM)].billed == 4


def test_a_domain_or_a_tenant_id_says_whose_it_is(db, boss, two_tenants):
    have(db, two_tenants[0], SPB=12)
    assert add(boss, microsoft(("cycleCharge", 12, 16.6, first(THIS), last(THIS)))).location.endswith(THIS)
    assert rows(db)[("Alpha Ltd", PREMIUM)].results == [bills.SAME]


def test_the_same_bill_cant_be_added_twice(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=10)
    text = simple(THIS, ("Alpha Ltd", PREMIUM, 10, 16), ("Alpha Ltd", BASIC, 2, 4))
    add(boss, text)
    head, one, two = text.strip().splitlines()
    for again, month in ((text, THIS), ("\n".join([head, two, one]), THIS), (text, LAST)):
        sent = send(boss, again)
        assert "already here" in words(boss.get(sent.location))
        kept = boss.post(
            f"{sent.location}/keep", data={"distributor": "northwind cloud", "month": month, "how": "beside"}
        )
        assert kept.status_code == 409
    assert len(bills.every(db)) == 1 and rows(db)[("Alpha Ltd", PREMIUM)].billed == 10


def test_a_corrected_bill_replaces_the_first_and_a_second_part_goes_beside_it(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=10)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 12, 16)))
    corrected = simple(THIS, ("Alpha Ltd", PREMIUM, 10, 16))
    assert add(boss, corrected).status_code == 409  # it has to be said which
    assert add(boss, corrected, how="instead").status_code == 302
    assert rows(db)[("Alpha Ltd", PREMIUM)].results == [bills.SAME]
    assert add(boss, simple(THIS, ("Alpha Ltd", BASIC, 1, 4)), how="beside").status_code == 302
    assert len(bills.every(db)) == 2 and rows(db)[("Alpha Ltd", BASIC)].results == [bills.OVER]


def test_a_client_who_buys_from_two_places(boss, db, two_tenants):
    alpha, _ = two_tenants
    have(db, alpha, SPB=10)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 6, 16)))
    assert rows(db)[("Alpha Ltd", PREMIUM)].difference == -4
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 3, 16)), distributor="Fabrikam Supply")
    assert rows(db)[("Alpha Ltd", PREMIUM)].difference == -1
    told = {"client": alpha, "licence": PREMIUM, "month": THIS, "quantity": "1", "note": "From Microsoft"}
    assert boss.post("/bills/elsewhere", data={**told, "quantity": "none"}).status_code == 200
    assert boss.post("/bills/elsewhere", data=told).location == f"/bills/month/{THIS}"
    assert rows(db)[("Alpha Ltd", PREMIUM)].results == [bills.SAME]
    boss.post("/bills/elsewhere", data={**told, "remove": "1"})
    assert rows(db)[("Alpha Ltd", PREMIUM)].difference == -1


def test_a_bill_still_to_come_isnt_a_licence_missing(boss, db, two_tenants):
    alpha, bravo = two_tenants
    have(db, alpha, SPB=10)
    have(db, bravo, SPB=2)
    add(boss, simple(LAST, ("Alpha Ltd", PREMIUM, 3, 16)), LAST)
    add(boss, simple(LAST, ("Alpha Ltd", PREMIUM, 7, 16)), LAST, "Fabrikam Supply")
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 3, 16)))
    found = bills.compare(db, THIS)
    assert found.waiting == {"Fabrikam Supply": LAST} and not found.absent_known
    (row,) = found.rows
    assert row.results == [bills.UNKNOWN] and "Fabrikam Supply isn't here yet" in row.why
    assert "There's no bill from Fabrikam Supply" in words(boss.get(f"/bills/month/{THIS}"))


def test_a_client_on_no_bill_is_listed_once_that_is_known(boss, db, two_tenants):
    alpha, bravo = two_tenants
    have(db, alpha, SPB=1)
    have(db, bravo, SPB=2, FLOW_FREE=10_000)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 1, 16)))
    (absent,) = bills.compare(db, THIS).absent
    assert absent.tenant["id"] == bravo and absent.seats == 2
    assert "Clients on no bill 1" in words(boss.get(f"/bills/month/{THIS}"))
    boss.post("/bills/elsewhere", data={"client": bravo, "licence": "", "month": THIS})
    assert not bills.compare(db, THIS).absent


def test_old_or_missing_data_is_never_a_difference(boss, db, two_tenants):
    have(db, two_tenants[0], datetime.now(UTC) - timedelta(days=20), SPB=1)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 9, 16), ("Bravo Inc", PREMIUM, 9, 16)))
    found = bills.compare(db, THIS)
    assert {r.tenant["name"]: r.results for r in found.rows} == {"Alpha Ltd": ["unknown"], "Bravo Inc": ["unknown"]}
    assert "last read" in found.rows[0].why + found.rows[1].why
    assert "can't be compared" in bill_tables.lead(found)[0]


def test_a_part_month_charge_alone_doesnt_say_how_many_there_are(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=5)
    head = ["Client", "Product", "Qty", "Amount", "Currency", "Type", "Start date", "End date"]
    part = ["Alpha Ltd", PREMIUM, 2, 9, "GBP", "Prorated", f"{THIS}-15", last(THIS).isoformat()]
    add(boss, as_csv(head, part))
    assert rows(db)[("Alpha Ltd", PREMIUM)].results == [bills.UNKNOWN]


def test_a_year_paid_ahead_counts_in_the_months_after(boss, db, two_tenants):
    alpha, bravo = two_tenants
    have(db, alpha, SPB=5)
    have(db, bravo, SPE_E3=1)
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 16.60, '2026-01-01')"
    )
    end = first(seats.shift(LAST, 12)) - timedelta(days=1)
    head = ["Client", "Product", "Qty", "Amount", "Currency", "Start date", "End date"]
    add(boss, as_csv(head, ["Alpha Ltd", PREMIUM, 5, 996, "GBP", first(LAST), end]), LAST)
    year = bills.compare(db, LAST).rows[0]
    assert year.units == [(16.6, "GBP")] and not year.price_differs
    add(boss, as_csv(head, ["Bravo Inc", E3, 1, 30, "GBP", first(THIS), last(THIS)]))
    row = rows(db)[("Alpha Ltd", PREMIUM)]
    assert row.results == [bills.SAME] and row.earlier and not row.lines
    assert "row 2: 5 ×" in words(boss.get(f"/bills/month/{THIS}?show=all"))


def test_currencies_are_asked_for_kept_apart_and_never_converted(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=1, SPE_E3=1)
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 16.60, '2026-01-01')"
    )
    plain = as_csv(["Client", "Product", "Qty", "Amount"], ["Alpha Ltd", PREMIUM, 1, 19.9])
    refused = add(boss, plain)
    assert refused.status_code == 409 and "Choose the currency" in words(refused)
    assert add(boss, plain, currency="ZZZ").status_code == 400
    assert add(boss, plain, currency="USD").status_code == 302
    row = rows(db)[("Alpha Ltd", PREMIUM)]
    assert row.results == [bills.SAME] and "isn't in GBP" in row.notes[0]
    add(boss, simple(THIS, ("Alpha Ltd", E3, 1, 30)), distributor="Fabrikam Supply")
    assert bills.compare(db, THIS).totals == {"USD": 199_000, "GBP": 300_000}


def test_columns_are_chosen_once(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=3)
    odd = [["Wer", "Was", "Wieviel", "Kosten", "Currency"], ["Alpha Ltd", PREMIUM, 3, 48, "GBP"]]
    sent = send(boss, as_csv(*odd))
    assert "Some columns need choosing" in words(boss.get(sent.location))
    refused = boss.post(f"{sent.location}/keep", data={"distributor": "Northwind Cloud", "month": THIS})
    assert refused.status_code == 409 and not bills.every(db)
    chosen = {"column-customer": "0", "column-product": "1", "column-quantity": "2", "column-amount": "3"}
    boss.post(f"{sent.location}/columns", data=chosen)
    page = words(boss.get(sent.location))
    assert "Lines 1" in page and "£48.00" in page
    boss.post(f"{sent.location}/keep", data={"distributor": "Northwind Cloud", "month": LAST})
    odd[1][3] = 50
    assert "£50.00" in words(boss.get(send(boss, as_csv(*odd)).location))  # the next month asks nothing


def test_a_name_can_be_forgotten_and_a_bill_deleted(boss, db, two_tenants):
    alpha, _ = two_tenants
    have(db, alpha, SPB=1)
    add(boss, simple(THIS, ("Alfa", PREMIUM, 1, 16)))
    match(boss, Alfa=alpha)
    assert rows(db)[("Alpha Ltd", PREMIUM)].results == [bills.SAME]
    page = boss.get("/bills/names").get_data(as_text=True)
    boss.post("/bills/names", data={"forget": re.search(r'name="forget" value="(\d+)"', page)[1]})
    assert set(options(boss)) == {"Alfa"}
    bill_id = bills.every(db)[0].id
    boss.post(f"/bills/{bill_id}/delete")
    assert not db.execute("SELECT COUNT(*) FROM bill_lines").fetchone()[0]
    assert boss.get(f"/bills/{bill_id}").status_code == boss.get(f"/bills/month/{THIS}").status_code == 404
    said = [tuple(r) for r in db.execute("SELECT action, detail FROM audit_log WHERE action LIKE 'bill%'")]
    assert [a for a, _ in said] == ["bill_added", "bill_names_matched", "bill_name_forgotten", "bill_deleted"]
    assert not any("Alfa" in d or "16" in d.replace(THIS, "") for _, d in said)  # never what's on it


# -- An uploaded file is untrusted ----------------------------------------------------------------------


def test_what_isnt_a_bill_is_refused_in_words(boss, db):
    for data, says in (
        (b"PK\x03\x04", "Excel workbook"),
        (b"%PDF-1.7", "PDF"),
        (b"", "empty"),
        (b"a" * (bill_file.MAX_BYTES + 1), "over 4 MB"),
        (b"just words", "no lines"),
    ):
        resp = send(boss, data)
        assert resp.status_code == 400 and says in words(resp), says
    assert send(boss, "a,b\n1,2", distributor="  ").status_code == 400
    assert send(boss, b"a" * (bill_file.MAX_BYTES + 200_000)).status_code == 413
    assert not db.execute("SELECT COUNT(*) FROM bills").fetchone()[0]


def test_names_are_never_markup_or_formulas(boss, db, two_tenants):
    have(db, two_tenants[0], SPB=1)
    nasty = '=HYPERLINK("http://x.example","<script>alert(1)</script>")'
    sent = send(boss, simple(THIS, (nasty, "+cmd|' /C calc'!A0", 1, 5), ("Alpha Ltd", PREMIUM, 2, 5)), "<b>Bad</b>")
    pages = [boss.get(sent.location)]
    boss.post(f"{sent.location}/keep", data={"distributor": "<b>Bad</b>", "month": THIS})
    pages += [boss.get(u) for u in (sent.location, "/bills", "/bills/names", f"/bills/month/{THIS}?show=all")]
    for page in pages:
        html = page.get_data(as_text=True)
        assert page.status_code == 200 and "<script>alert" not in html and "<b>Bad" not in html
    match_all = {f: "none" if n == nasty else "SPB" for n, f in options(boss).items()}
    boss.post("/bills/names", data=match_all)
    text = boss.get(f"/bills/month/{THIS}.csv").get_data(as_text=True)
    cells = [c for row in csv.reader(io.StringIO(text.lstrip("\ufeff"))) for c in row]
    assert not [c for c in cells if c[:1] in "=+@" and c]
    assert boss.get(f"/bills/month/{THIS}.xlsx").status_code == 200


def test_only_what_was_offered_can_be_picked(boss, db, two_tenants):
    add(boss, simple(THIS, ("Alfa", "Mystery", 1, 16)))
    fields = options(boss)
    assert boss.post("/bills/names", data={fields["Alfa"]: "99999"}).status_code == 400
    assert boss.post("/bills/names", data={fields["Mystery"]: "=1"}).status_code == 400
    assert not db.execute("SELECT COUNT(*) FROM bill_names").fetchone()[0]


# -- Who sees it, and for how long ----------------------------------------------------------------------

PAGES = ("/bills", "/bills/add", "/bills/names", f"/bills/month/{THIS}", f"/bills/month/{THIS}.csv")


def test_only_staff_who_see_every_client_and_are_given_it(boss, app, db, two_tenants):
    alpha, _ = two_tenants
    have(db, alpha, SPB=1)
    add(boss, simple(THIS, ("Alpha Ltd", PREMIUM, 2, float(COST)), (SECRET, PREMIUM, 1, 5)))
    bill_id = bills.every(db)[0].id
    pages = [*PAGES, f"/bills/{bill_id}", f"/bills/elsewhere?client={alpha}"]
    assert all(boss.get(p).status_code == 200 for p in pages)
    role = roles.create(db, "boss", "Buyer", "", permissions.STAFF, permissions.GRANTED, ["bills.manage", "export"])
    make_user(db, "limited", role="analyst", tenants=[alpha])  # given it, and one client
    db.execute("UPDATE users SET role_id = ? WHERE username = 'limited'", (role,))
    make_user(db, "ann", role="analyst", all_tenants=True)
    make_user(db, "customer", role="client", tenants=[alpha])
    for who in ("limited", "ann", "customer", None):
        other = app.test_client()
        if who:
            login(other, who)
        for p in pages:
            assert other.get(p).status_code in ((302,) if who is None else (403, 404)), (who, p)
        assert send(other, "a,b\n1,2").status_code in (302, 403, 404)
        assert other.post(f"/bills/{bill_id}/delete").status_code in (302, 403, 404)
        if who:
            home = other.get("/", follow_redirects=True).get_data(as_text=True)
            assert 'href="/bills"' not in home
    assert 'href="/bills"' in boss.get("/").get_data(as_text=True)
    assert len(bills.every(db)) == 1


def test_only_administrators_have_it_until_its_ticked(app, db, two_tenants):
    assert "bills.manage" in permissions.EVERY_CLIENT
    assert not [r.name for r in roles.all_roles(db) if "bills.manage" in r.capabilities and r.kind != permissions.ADMIN]
    role = roles.create(db, "boss", "Buyer", "", permissions.STAFF, permissions.ALL_CLIENTS, ["bills.manage"])
    buyer = make_user(db, "buyer", role="analyst")
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role, buyer))
    client = app.test_client()
    login(client, "buyer")
    add(client, simple(THIS, ("Alpha Ltd", PREMIUM, 2, 16)))
    page = client.get(f"/bills/month/{THIS}")
    assert page.status_code == 200 and ".xlsx" not in page.get_data(as_text=True)
    assert client.get(f"/bills/month/{THIS}.csv").status_code == 403  # downloads are given on their own
    # Taken away on one client, it's gone: every page here is about every client.
    user = db.execute("SELECT * FROM users WHERE id = ?", (buyer,)).fetchone()
    roles.set_overrides(db, "boss", user, [roles.Override("bills.manage", two_tenants[1], False)])
    login(client, "buyer")
    assert [client.get(p).status_code for p in PAGES] == [403] * len(PAGES)
    assert 'href="/bills"' not in client.get("/", follow_redirects=True).get_data(as_text=True)
    # And given on one client only, it's nothing.
    db.execute("UPDATE users SET role_id = NULL WHERE id = ?", (buyer,))
    db.execute("UPDATE users SET all_tenants = 1 WHERE id = ?", (buyer,))
    roles.set_overrides(db, "boss", user, [roles.Override("bills.manage", two_tenants[1], True)])
    user = db.execute("SELECT * FROM users WHERE id = ?", (buyer,)).fetchone()
    assert not roles.access_for(db, user).can("bills.manage") and roles.access_for(db, user).sees_all


def test_a_deleted_clients_lines_go_with_it(boss, db, two_tenants):
    alpha, bravo = two_tenants
    have(db, alpha, SPB=1)
    add(boss, simple(THIS, ("Alfa", PREMIUM, 1, 16), ("Bravo Inc", PREMIUM, 3, 16)))
    match(boss, Alfa=alpha)
    send(boss, simple(LAST, ("Alfa", PREMIUM, 1, 16)))  # still being checked
    delete_tenant(db, store.get_tenant(db, alpha), "boss")
    assert [r["customer"] for r in db.execute("SELECT customer FROM bill_lines")] == ["Bravo Inc"]
    assert not db.execute("SELECT COUNT(*) FROM bill_names").fetchone()[0]
    (kept,) = bills.every(db)
    assert kept.removed == 1
    assert "1 line went when a client was deleted" in words(boss.get(f"/bills/{kept.id}"))


def test_bills_go_after_their_months_and_a_file_being_checked_after_a_day(boss, cfg, db, two_tenants):
    old = seats.shift(THIS, -25)
    for month in (old, seats.shift(THIS, -24), THIS):
        with transaction(db):
            i = bills.draft(db, "N", b"x", simple(month, ("Alpha Ltd", PREMIUM, 1, 16)), "boss")
            bills.keep(db, bills.get(db, i), "N", month, "", (), "boss")
    assert db.execute("SELECT COUNT(*) FROM bills WHERE raw IS NOT NULL").fetchone()[0] == 0
    send(boss, simple(THIS, ("Alpha Ltd", BASIC, 1, 16)))
    retention.apply(db, cfg)
    assert old not in {b.month for b in bills.every(db)} and len(bills.every(db)) == 2
    assert db.execute("SELECT COUNT(*) FROM bills WHERE state = 'draft'").fetchone()[0] == 1
    db.execute("UPDATE bills SET uploaded_at = '2020-01-01T00:00:00Z' WHERE state = 'draft'")
    retention.apply(db, cfg)
    assert not db.execute("SELECT COUNT(*) FROM bills WHERE state = 'draft'").fetchone()[0]
