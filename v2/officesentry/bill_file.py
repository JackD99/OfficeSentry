"""Reading a distributor's bill: the CSV a distributor gives an MSP of what each of its clients was charged for.

Every distributor's file looks different, so the headings say which column is which (``FIELDS``), and a person can put
that right on the page. The names come from what is published: Microsoft's reconciliation file for new commerce
(learn.microsoft.com/partner-center/billing/modern-invoice-reconciliation-file) and the invoice items of Pax8's API
(devx.pax8.com), then the words other exports use. Nothing here touches the database, and an uploaded file is
untrusted: its size, rows, columns and cells are limited, and every name in it is plain text.

Each line is one of three kinds, which decides what it says about how many licences a client pays for:

* ``full``: a whole period's charge. Its quantity is how many licences there are.
* ``change``: part of a period, a credit or an adjustment. Its quantity is added to, or taken from, a full one.
* ``money``: a rebate, a set-up fee, a trial. It counts in what the bill comes to and never as licences.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .price_list import CURRENCIES, heading, normalise

MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10_000
MAX_COLUMNS = 200
MAX_CELL = 200  # characters kept of a name or a code
HEADING_ROWS = 20  # how far down the headings may be, below a title or an address
SCALE = 10_000  # amounts are whole numbers of ten-thousandths

FULL, CHANGE, MONEY = "full", "change", "money"

# The headings each field goes by, best first, without spaces or punctuation. Exact names only: "Tax total" isn't a
# total, and "Subscription start date" isn't when a charge starts.
FIELDS: dict[str, tuple[str, ...]] = {
    "customer": (
        "customername",
        "companyname",
        "endcustomername",
        "endcustomer",
        "endcustomercompany",
        "endcustomercompanyname",
        "customercompanyname",
        "customercompany",
        "clientname",
        "endusername",
        "enduser",
        "organisationname",
        "organizationname",
        "accountname",
        "tenantname",
        "customer",
        "client",
        "company",
        "organisation",
        "organization",
    ),
    "directory": (
        "customertenantid",
        "microsofttenantid",
        "microsoftcustomerid",
        "entratenantid",
        "azuretenantid",
        "m365tenantid",
        "tenantid",
        "directoryid",
    ),
    "domain": (
        "customerdomainname",
        "customerdomain",
        "primarydomainname",
        "primarydomain",
        "tenantdomain",
        "microsoftdomain",
        "onmicrosoftdomain",
        "domainname",
        "domain",
    ),
    "reference": (
        "companyid",
        "customerid",
        "endcustomerid",
        "customeraccountid",
        "customeraccountnumber",
        "customernumber",
        "customerreference",
        "clientid",
        "accountid",
        "accountnumber",
    ),
    "product": (
        "skuname",
        "productname",
        "offername",
        "licencename",
        "licensename",
        "subscriptiondescription",
        "productdescription",
        "servicename",
        "itemname",
        "itemdescription",
        "product",
        "offer",
        "licence",
        "license",
        "description",
        "item",
        "service",
        "details",
    ),
    "code": (
        "skupartnumber",
        "productsku",
        "vendorsku",
        "skucode",
        "sku",
        "productcode",
        "partnumber",
        "vendorpartnumber",
        "manufacturerpartnumber",
        "itemcode",
        "offerid",
        "productid",
    ),
    "maker": ("publishername", "vendorname", "manufacturername", "vendor", "publisher", "manufacturer", "brand"),
    "quantity": (
        "billablequantity",
        "billedquantity",
        "billedqty",
        "quantity",
        "qty",
        "licencequantity",
        "licensequantity",
        "licencecount",
        "licensecount",
        "seatcount",
        "seats",
        "licences",
        "licenses",
        "units",
        "numberoflicences",
        "numberoflicenses",
    ),
    "amount": (
        "costtotal",
        "totalcost",
        "partnertotal",
        "buytotal",
        "totalbuyprice",
        "extendedcost",
        "subtotal",
        "nettotal",
        "netamount",
        "netvalue",
        "net",
        "totalexvat",
        "totalextax",
        "totalexclvat",
        "amountexvat",
        "amountextax",
        "linetotal",
        "lineamount",
        "extendedprice",
        "extendedamount",
        "totalprice",
        "pretaxcharges",
        "amount",
        "charge",
        "cost",
        "total",
    ),
    "unit": (
        "effectiveunitprice",
        "partnerunitcost",
        "partnercost",
        "partnerprice",
        "resellerprice",
        "buyprice",
        "unitbuyprice",
        "unitcost",
        "costperunit",
        "netunitprice",
        "unitnetprice",
        "unitprice",
        "priceperunit",
        "priceperseat",
        "cost",  # beside a "price", which is then what the client pays
        "rate",
        "price",
    ),
    "starts": (
        "chargestartdate",
        "startperiod",
        "periodstart",
        "periodstartdate",
        "periodfrom",
        "billingstartdate",
        "billingstart",
        "billingperiodstart",
        "billingperiodstartdate",
        "servicestartdate",
        "servicestart",
        "startdate",
        "datefrom",
        "fromdate",
        "from",
        "start",
    ),
    "ends": (
        "chargeenddate",
        "endperiod",
        "periodend",
        "periodenddate",
        "periodto",
        "billingenddate",
        "billingend",
        "billingperiodend",
        "billingperiodenddate",
        "serviceenddate",
        "serviceend",
        "enddate",
        "dateto",
        "todate",
        "to",
        "end",
    ),
    "period": ("billingperiod", "chargeperiod", "serviceperiod", "invoiceperiod", "period", "billingmonth", "month"),
    "charge": ("chargetype", "chargetypename", "linetype", "itemtype", "transactiontype", "billingtype", "type"),
    "term": (
        "termandbillingcycle",
        "billingfrequency",
        "billingcycle",
        "billingterm",
        "frequency",
        "commitment",
        "commitmentterm",
        "term",
    ),
    "currency": ("currency", "currencycode", "billingcurrency", "invoicecurrency"),
    "subscription": (
        "subscriptionid",
        "subscriptionreference",
        "subscriptionref",
        "subscriptionnumber",
        "licenceid",
        "licenseid",
        "subscription",
    ),
}
LABELS = {
    "customer": "Client",
    "directory": "Client's Microsoft tenant ID",
    "domain": "Client's domain",
    "reference": "Client's number at the distributor",
    "product": "Product",
    "code": "Product code",
    "maker": "Who makes it",
    "quantity": "How many",
    "amount": "What the line comes to, before tax",
    "unit": "Price of one",
    "starts": "Charged from",
    "ends": "Charged to",
    "period": "Period, when it's in one column",
    "charge": "Kind of charge",
    "term": "How often it's billed",
    "currency": "Currency",
    "subscription": "Subscription ID",
}
# A file has to have these, and one of "amount" and "unit".
NEEDED = ("customer", "product", "quantity")
ORDERS = {"dmy": "Day first (31/12/2026)", "mdy": "Month first (12/31/2026)"}

# What a kind of charge says about a line, by words in it. The first list that has one decides.
MONEY_WORDS = (
    "rebate",
    "customercredit",
    "customer credit",
    "payment credit",
    "service credit",
    "invoice credit",
    "service charge",
    "one time",
    "onetime",
    "activation",
    "trial",
    "usage",
    "discount",
    "set up",
    "setup",
    "tax",
)
CHANGE_WORDS = (
    "prorat",
    "pro rat",
    "addquantity",
    "add quantity",
    "removequantity",
    "remove quantity",
    "movequantity",
    "move quantity",
    "convert",
    "cancel",
    "adjust",
    "credit",
    "refund",
    "part month",
    "partial",
)
# Microsoft writes a changed quantity as two lines: the old number taken off, and the whole new number put on.
SWAP_WORDS = ("addquantity", "removequantity", "movequantity", "convert")
FIRST_WORDS = ("new", "renew", "newpurchase", "new purchase")
SHORT_DAYS = 25  # a charge for fewer days than this is part of a month

_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_HIDDEN = {"Cc", "Cf", "Co", "Cs", "Cn"}  # control characters, and ones that turn text round or can't be seen


def clean(text: str) -> str:
    """A cell as one short line of plain text, without characters that can't be seen or that reorder the rest."""
    text = "".join(" " if c.isspace() else c for c in text[: MAX_CELL * 4] if c.isspace() or _shown(c))
    return " ".join(text.split())[:MAX_CELL]


def _shown(c: str) -> bool:
    return unicodedata.category(c) not in _HIDDEN


def name_key(name: str) -> str:
    """A client's name for telling whether two are the same: no case, accents kept, punctuation as spaces."""
    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def product_key(product: str, code: str = "") -> str:
    """A product's name without what says nothing about which licence it is, so a name is asked about once."""
    return normalise(product) or heading(product) or name_key(product) or f"code {name_key(code)}"


@dataclass(frozen=True)
class Line:
    row: int
    customer: str
    customer_key: str
    directory_id: str
    domain: str
    product: str
    product_key: str
    code: str
    maker: str
    quantity: float
    amount: int | None
    currency: str
    starts: str
    ends: str
    kind: str
    charge: str
    term: str
    subscription: str

    @property
    def content(self) -> str:
        """What the line says, wherever it is in the file."""
        said = (
            self.customer_key,
            self.product.casefold(),
            self.code.casefold(),
            f"{self.quantity:g}",
            str(self.amount),
            self.starts,
            self.ends,
            self.charge.casefold(),
            self.subscription.casefold(),
        )
        return "\x1f".join(said)


@dataclass
class Bill:
    headings: list[str] = field(default_factory=list)
    columns: dict[str, int] = field(default_factory=dict)  # field -> its column
    order: str = ""  # which way round its dates are: dmy, mdy, or "" when it doesn't matter
    lines: list[Line] = field(default_factory=list)
    unread: list[tuple[int, str, str]] = field(default_factory=list)  # (row, what it's about, what's wrong)
    passed: int = 0  # rows that aren't lines: totals, blank ones, notes
    error: str = ""  # nothing can be read until it's put right
    missing: tuple[str, ...] = ()  # fields it needs and has no column for
    ask_order: bool = False  # its dates could be either way round

    @property
    def ok(self) -> bool:
        return not self.error and not self.missing and not self.ask_order and bool(self.lines)

    @property
    def dated(self) -> bool:
        return any(x.starts for x in self.lines)

    @property
    def currencies(self) -> list[str]:
        return sorted({x.currency for x in self.lines})

    @property
    def hash(self) -> str:
        return hashlib.sha256("\n".join(sorted(x.content for x in self.lines)).encode()).hexdigest()

    @property
    def month(self) -> str:
        """The month most of its whole charges start in, or "" when it has no dates. A charge from late in a month
        belongs to the one most of it is in."""
        found = Counter()
        for x in self.lines:
            if x.kind == FULL and x.starts and x.ends:
                start, end = date.fromisoformat(x.starts), date.fromisoformat(x.ends)
                found[f"{start + min((end - start) / 2, timedelta(days=15)):%Y-%m}"] += 1
        return min(found, key=lambda m: (-found[m], m)) if found else ""


# -- The file -------------------------------------------------------------------------------------------


def not_text(data: bytes) -> str:
    """Why an upload can't be a CSV, by how it starts, or ""."""
    if data[:4] == b"PK\x03\x04" or data[:4] == b"\xd0\xcf\x11\xe0":
        return "That's an Excel workbook. Open it in Excel, choose Save as, then CSV, and upload that."
    if data[:5] == b"%PDF-":
        return "That's a PDF. Download the CSV of the same bill from your distributor and upload that."
    if not data.strip():
        return "That file is empty."
    return ""


def _delimiter(text: str) -> str:
    """The character between its columns: the one that splits its first rows into the most, and evenly."""
    rows = [r for r in text[:20_000].splitlines() if r.strip()][:HEADING_ROWS]
    return max(",;\t|", key=lambda d: sorted(r.count(d) for r in rows)[len(rows) // 2] if rows else 0)


def _rows(text: str) -> tuple[list[tuple[int, list[str]]], str]:
    delimiter = _delimiter(text)
    out = []
    try:
        for n, row in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), start=1):
            if len(row) > MAX_COLUMNS:
                return [], f"That file has over {MAX_COLUMNS} columns, so it isn't a bill Office Sentry can read."
            if any(c.strip() for c in row):
                out.append((n, row))
            if len(out) > MAX_ROWS:
                return [], f"That bill has over {MAX_ROWS:,} rows. Split it into smaller files."
    except csv.Error:
        return [], "That doesn't read as a CSV file. Download it again from your distributor."
    return out, ""


def _compact(text: str) -> str:
    """A heading without spaces, punctuation or the currency it names: "Net amount (EUR)" is a net amount."""
    words = heading(text).split()
    return "".join(w for w in words if w.upper() not in CURRENCIES.values() or len(words) == 1)


def columns_in(headings: list[str]) -> dict[str, int]:
    """Which column is which, going by the headings alone. No column is used twice."""
    flat = [_compact(h) for h in headings]
    known = {name: n for n, name in reversed(list(enumerate(flat))) if name}
    out: dict[str, int] = {}
    used: set[int] = set()
    # "Cost" is one licence's price beside a total, and the line's total when it's alone.
    order = [f for f in FIELDS if f not in ("amount", "unit")] + ["amount", "unit"]
    for name in order:
        for word in FIELDS[name]:
            at = known.get(word)
            if at is not None and at not in used and not (word == "cost" and name == "amount" and _has_total(known)):
                out[name] = at
                used.add(at)
                break
    # Microsoft's own file calls the client's tenant ID "CustomerId". Anyone else's customer ID is their own number.
    if "directory" not in out and "reference" in out and {"partnerid", "mpnid", "customerdomainname"} <= set(flat):
        out["directory"] = out.pop("reference")
    return out


def _has_total(known: dict[str, int]) -> bool:
    return any(w in known for w in FIELDS["amount"] if w not in ("cost", "amount", "charge"))


def _lacking(columns: dict[str, int]) -> tuple[str, ...]:
    out = [f for f in NEEDED if f not in columns]
    return (*out, *(["amount"] if "amount" not in columns and "unit" not in columns else []))


def read(text: str, layout: dict | None = None) -> Bill:
    """What a bill's text holds. ``layout`` (``Bill.layout``'s keys: headings, columns, order) is what somebody chose
    for it, or for an earlier bill whose headings were the same."""
    layout = layout or {}
    rows, error = _rows(text.replace("\x00", ""))
    if error:
        return Bill(error=error)
    if len(rows) < 2:
        return Bill(error="That file has no lines in it. Upload the CSV of the bill with its headings.")
    at, columns = _headings(rows)
    out = Bill([clean(h) for h in rows[at][1]], columns)
    if layout.get("headings") == out.headings:
        chosen = layout.get("columns") or {}
        out.columns = {
            f: n for f, n in chosen.items() if f in FIELDS and isinstance(n, int) and 0 <= n < len(out.headings)
        }
        out.order = layout.get("order") if layout.get("order") in ORDERS else ""
    out.missing = _lacking(out.columns)
    if out.missing:
        return out
    body = rows[at + 1 :]
    _Reader(out, body).read()
    if not out.lines and not out.unread and not out.ask_order:
        out.error = "No line in that file has a client, a product and a number of licences."
    return out


def layout_of(bill: Bill) -> dict:
    return {"headings": bill.headings, "columns": bill.columns, "order": bill.order}


def _headings(rows) -> tuple[int, dict[str, int]]:
    """The row the headings are on, and the columns they name: the first row that has all a bill needs, else the one
    that has the most of it, so a person can choose the rest."""
    best, found = 0, {}
    for n, (_, row) in enumerate(rows[:HEADING_ROWS]):
        columns = columns_in(row)
        if not _lacking(columns):
            return n, columns
        if len(columns) > len(found):
            best, found = n, columns
    if not found:  # nothing it knows: the first row that is wide enough to be headings
        best = next((n for n, (_, r) in enumerate(rows[:HEADING_ROWS]) if sum(bool(c.strip()) for c in r) >= 3), 0)
    return best, found


# -- Its cells ------------------------------------------------------------------------------------------

_PLAIN = re.compile(r"[+-]?\d{1,15}(\.\d{0,60})?([eE][+-]?\d{1,2})?")
_DOTS = re.compile(r"\d{1,3}(\.\d{3})+")
_COMMAS = re.compile(r"\d{1,3}(,\d{3})+")


def number(text: str, comma: bool = False) -> Decimal | None:
    """A cell as a number, or None: "'1.0000", "£1,234.50", "(12.00)", "12.00-", "1.234,50" and "0E-20" all read.
    ``comma``: this file writes decimals with a comma."""
    text = text.strip().lstrip("'").replace("\N{MINUS SIGN}", "-").replace("\N{EN DASH}", "-").strip()
    if len(text) > 80:
        return None
    if _PLAIN.fullmatch(text) and not (comma and _DOTS.fullmatch(text.lstrip("+-"))):
        return _bounded(text)
    below = text.startswith("-") or text.endswith("-") or (text.startswith("(") and text.endswith(")"))
    below = below or bool(re.match(r"[^\d\s.,]{0,4}\s?-\s?\d", text))
    digits = re.findall(r"\d[\d.,\s']*", text)
    if len(digits) != 1:
        return None
    kept = re.sub(r"[\s']", "", digits[0]).rstrip(".,")
    if "," in kept and "." in kept:
        point = max(kept.rindex(","), kept.rindex("."))
        kept = re.sub(r"[.,]", "", kept[:point]) + "." + kept[point + 1 :]
    elif "," in kept:
        kept = kept.replace(",", "") if _COMMAS.fullmatch(kept) and not comma else kept.replace(",", ".")
    elif comma and _DOTS.fullmatch(kept):
        kept = kept.replace(".", "")
    return _bounded(("-" if below else "") + kept)


def _bounded(text: str) -> Decimal | None:
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() and abs(value) <= 1_000_000_000 else None


_NUMERIC_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")
_WORDED = ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%d %b %y")
_MONTH = ("%B %Y", "%b %Y", "%Y-%m")


def day(text: str, order: str) -> date | None:
    """A cell as a date. ``order`` says which of 01/02/2026's numbers is the day."""
    text = text.strip().lstrip("'")
    if re.match(r"\d{4}-\d{2}-\d{2}(?!\d)", text):
        return _date(int(text[:4]), int(text[5:7]), int(text[8:10]))
    if found := _NUMERIC_DATE.match(text):
        a, b, year = (int(x) for x in found.groups())
        year += 2000 if year < 100 else 0
        return _date(year, a, b) if order == "mdy" else _date(year, b, a)
    words = " ".join(re.sub(r"[,\-]", " ", text[:40]).split())
    for style in _WORDED:
        try:
            return _sensible(datetime.strptime(words, style).date())
        except ValueError:
            continue
    return None


def _date(year: int, month: int, day_: int) -> date | None:
    try:
        return _sensible(date(year, month, day_))
    except ValueError:
        return None


def _sensible(found: date) -> date | None:
    return found if 2000 <= found.year <= 2100 else None


def _period(text: str, order: str) -> tuple[date | None, date | None]:
    """One cell's "01/12/2026 - 31/12/2026" or "December 2026"."""
    text = " ".join(text.split())[:80]
    for style in _MONTH:
        try:
            first = datetime.strptime(text, style).date()
        except ValueError:
            continue
        return first, (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    parts = re.split(r" (?:-|to|until|\N{EN DASH}) ", text)
    return (day(parts[0], order), day(parts[1], order)) if len(parts) == 2 else (None, None)


def _currency(text: str) -> str:
    text = text.strip()
    if re.fullmatch(r"[A-Za-z]{3}", text):
        return text.upper()
    if found := re.search(r"\b(GBP|USD|EUR|AUD|CAD|NZD|CHF|SEK|NOK|DKK|PLN)\b", text.upper()):
        return found[1]
    # A dollar sign could be any of several countries' dollars, so it doesn't say which.
    return next((code for symbol, code in CURRENCIES.items() if symbol in text and symbol != "$"), "")


def kind_of(charge: str, term: str, days: int | None, below: bool) -> str:
    said, often = heading(charge), heading(term)
    if any(w in said for w in MONEY_WORDS) or any(w in often for w in ("one time", "trial", "activation", "rebate")):
        return MONEY
    if below or any(w in said for w in CHANGE_WORDS):
        return CHANGE
    if days is not None and days < SHORT_DAYS and said not in FIRST_WORDS:
        return CHANGE
    return FULL


class _Reader:
    """The lines of one bill, once its columns are known."""

    def __init__(self, bill: Bill, body: list[tuple[int, list[str]]]):
        self.bill, self.body = bill, body
        self.comma = self._decimal_comma()

    def cell(self, row: list[str], name: str) -> str:
        at = self.bill.columns.get(name)
        return row[at].strip() if at is not None and at < len(row) else ""

    def _decimal_comma(self) -> bool:
        cells = [self.cell(r, f) for _, r in self.body for f in ("quantity", "amount", "unit")]
        comma = any(re.search(r"\d,\d{1,2}\D*$", c) for c in cells)
        return comma and not any(re.search(r"\d\.\d{1,2}\D*$", c) for c in cells)

    def _date_order(self) -> None:
        """Settle which way round its dates are, or ask."""
        if self.bill.order:
            return
        first = second = 0
        seen = False
        for _, row in self.body:
            for name in ("starts", "ends", "period"):
                for a, b, _year in _NUMERIC_DATE.findall(self.cell(row, name)[:80]):
                    seen, first, second = True, max(first, int(a)), max(second, int(b))
        if seen and first > 12 >= second:
            self.bill.order = "dmy"
        elif seen and second > 12 >= first:
            self.bill.order = "mdy"
        elif seen:
            self.bill.ask_order = True

    def read(self) -> None:
        self._date_order()
        if self.bill.ask_order:
            return
        named = _currency(
            " ".join(self.bill.headings[n] for f, n in self.bill.columns.items() if f in ("amount", "unit"))
        )
        for n, row in self.body:
            self._line(n, row, named)
        # Who makes each product only means something if some of them are Microsoft's: a column called "Vendor" may
        # hold the distributor's own name.
        if not any(is_microsoft(x.maker) for x in self.bill.lines):
            self.bill.lines = [replace(x, maker="") for x in self.bill.lines]

    def _dates(self, row: list[str]) -> tuple[date | None, date | None]:
        start, end = day(self.cell(row, "starts"), self.bill.order), day(self.cell(row, "ends"), self.bill.order)
        if start is None or end is None:
            start, end = _period(self.cell(row, "period"), self.bill.order)
        return (start, end) if start and end and start <= end else (None, None)

    def _line(self, n: int, row: list[str], named: str) -> None:
        customer, product = clean(self.cell(row, "customer")), clean(self.cell(row, "product"))
        code = clean(self.cell(row, "code"))
        raw = {f: self.cell(row, f) for f in ("quantity", "amount", "unit")}
        product = product or code
        if (
            not product
            or not any(raw.values())
            or (not customer and heading(product).startswith(("total", "subtotal")))
        ):
            self.bill.passed += 1
            return
        if heading(customer) in ("total", "grand total", "subtotal", "totals"):
            self.bill.passed += 1
            return
        read = {f: number(v, self.comma) if v else None for f, v in raw.items()}
        wrong = [LABELS[f].lower() for f, v in raw.items() if v and read[f] is None]
        if wrong:
            self.bill.unread.append((n, product, f"Can't read {' or '.join(wrong)}"))
            return
        quantity, amount = read["quantity"], read["amount"]
        if amount is None and read["unit"] is not None and quantity is not None:
            amount = read["unit"] * quantity
        if quantity is None and amount is None:
            self.bill.unread.append((n, product, "No number of licences and no amount"))
            return
        below = (amount or 0) < 0 or (quantity or 0) < 0
        start, end = self._dates(row)
        charge, term = clean(self.cell(row, "charge")), clean(self.cell(row, "term"))
        kind = kind_of(charge, term, (end - start).days + 1 if start else None, below) if quantity else MONEY
        ref = clean(self.cell(row, "reference"))
        directory = self.cell(row, "directory").lower()
        directory = directory if _GUID.fullmatch(directory) else ""
        self.bill.lines.append(
            Line(
                row=n,
                customer=customer,
                customer_key=f"id {ref.casefold()}" if ref else f"name {name_key(customer)}",
                directory_id=directory,
                domain=clean(self.cell(row, "domain")).lower(),
                product=product,
                product_key=product_key(product, code),
                code=code,
                maker=clean(self.cell(row, "maker")),
                quantity=float(-abs(quantity) if below else quantity) if quantity else 0.0,
                amount=None if amount is None else int((amount * SCALE).to_integral_value(ROUND_HALF_UP)),
                currency=_currency(self.cell(row, "currency")) or _currency(raw["amount"]) or named,
                starts=start.isoformat() if start else "",
                ends=end.isoformat() if end else "",
                kind=kind,
                charge=charge,
                term=term,
                subscription=clean(self.cell(row, "subscription")),
            )
        )


def is_microsoft(maker: str) -> bool:
    said = heading(maker)
    return "microsoft" in said or said in ("msft", "ms")


# -- What its lines say about how many licences there are ------------------------------------------------


def months(starts: str, ends: str) -> int | None:
    """How many months a charge is for, or None when it isn't a whole number of them."""
    if not starts or not ends:
        return None
    days = (date.fromisoformat(ends) - date.fromisoformat(starts)).days + 1
    found = round(days / 30.4375)
    return found if found and abs(days - found * 30.4375) <= 2.5 + found / 6 else None


def _overlap(a, b) -> bool:
    return (a.starts, a.ends) == (b.starts, b.ends) or max(a.starts, b.starts) < min(a.ends, b.ends)


def settle(lines) -> tuple[int | None, str]:
    """How many licences these lines, all of one product for one client on one subscription, leave it with; else None
    and why the bill doesn't say. ``lines`` are ``Line``s or rows with the same names.

    Only the latest period counts: a bill often puts last month's adjustments beside this month's charge."""
    counting = [x for x in lines if x.kind != MONEY]
    if not counting:
        return 0, ""
    if any(x.quantity != int(x.quantity) for x in counting):
        return None, "The bill charges for part of a licence, so it doesn't say how many there are."
    dated = [x for x in counting if x.starts]
    if dated:
        last = max(dated, key=lambda x: (x.ends, x.kind == FULL, x.starts))
        counting = [x for x in counting if not x.starts or _overlap(x, last)]
    full = [x for x in counting if x.kind == FULL]
    changes = [x for x in counting if x.kind == CHANGE]
    if full:
        periods = [x for x in full if x.starts]
        if len(periods) > 1 and not all(_overlap(a, b) for a in periods for b in periods):
            return None, "The bill charges for this over periods that follow each other, so it doesn't say how many."
        found = int(sum(x.quantity for x in full) + sum(x.quantity for x in changes))
        return (found, "") if found >= 0 else (None, "The bill takes off more licences than it charges for.")
    if all(x.quantity < 0 for x in changes) and any("cancel" in heading(x.charge) for x in changes):
        return 0, ""
    if all(any(w in _compact(x.charge) for w in SWAP_WORDS) for x in changes):
        off = Counter(int(-x.quantity) for x in changes if x.quantity < 0)
        on = Counter(int(x.quantity) for x in changes if x.quantity > 0)
        left = on - off
        if off and left.total() == 1 and (off - on).total() == 1:
            return next(iter(left)), ""
    return None, "The bill only has a part-month charge or a credit for this, not how many there are now."
