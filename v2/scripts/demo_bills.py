"""Distributors' bills in the demos: two made-up distributors and two months, worked out from what each client has. This
month's have what the page is for: licences nobody has any more, one left off, a price that went up, a part-month charge
and a name still to match."""

from __future__ import annotations

import csv
import io
from calendar import monthrange
from datetime import UTC, datetime

from officesentry import bills, licences, seats, store
from officesentry.db import transaction

FIRST, SECOND = "Northwind Cloud", "Fabrikam Supply"
HEADINGS = ["Customer", "Product", "Quantity", "Unit cost", "Net total", "Currency", "Charge type", "From", "To"]


def _text(rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([HEADINGS, *rows])
    return out.getvalue()


def _keep(db, distributor: str, month: str, rows: list, user: str, at: str) -> None:
    text = _text(rows)
    with transaction(db):
        bill = bills.draft(db, distributor, text.encode(), text, user)
        bills.keep(db, bills.get(db, bill), distributor, month, "", (), user)
        db.execute("UPDATE bills SET uploaded_at = ? WHERE id = ?", (at, bill))


def fill(db, ids: list[int], user: str = "demo", now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    this = seats.month_of(now)
    book = licences.price_book(db)
    for month in (seats.shift(this, -1), this):
        start, end = f"{month}-01", f"{month}-{monthrange(int(month[:4]), int(month[5:]))[1]:02}"
        by = {FIRST: [], SECOND: []}
        for at, tenant_id in enumerate(ids):
            tenant = store.get_tenant(db, tenant_id)
            for n, (name, held) in enumerate(sorted(bills.held(db, tenant, this, now).licences.items())):
                quantity, price = held.quantity, book.entered.get(held.part, 9.5)
                if month == this and n == 0:
                    quantity += {0: 3, 3: 1}.get(at, 0)  # licences nobody took off the bill
                    price += {1: 1.35}.get(at, 0)
                if month == this and (at, n) == (0, 1):
                    continue  # one that was never billed
                customer = f"{tenant['name']} (UK)" if at == 1 else tenant["name"]
                line = [customer, name, quantity, f"{price:.2f}", f"{quantity * price:.2f}", book.currency]
                by[SECOND if at in (2, 5) else FIRST].append([*line, "Subscription", start, end])
        if by[FIRST]:
            some = by[FIRST][0]
            by[FIRST].append([some[0], some[1], 0, "0.00", "-4.20", book.currency, "Rebate", start, end])
        if month == this and by[FIRST]:
            by[FIRST].append(
                ["Harbourside Pilates", "Microsoft 365 Business Basic", 4, "4.60", "18.40", book.currency,
                 "Subscription", start, end]
            )  # fmt: skip
        for distributor, rows in by.items():
            if rows:
                _keep(db, distributor, month, rows, user, f"{month}-02T09:30:00Z")
        if len(ids) > 1 and month != this:
            name = store.get_tenant(db, ids[1])["name"] + " (UK)"
            with transaction(db):
                bills.say(db, FIRST, "client", f"name {bills.bill_file.name_key(name)}", name, ids[1], user)
