"""Distributors' bills as tables: a month's differences for the team's own files, and the sentence that sums it up.

Not a ``@report``: a declared report joins the client portal, scheduled emails, the API and AI assistants, and what the
MSP pays is its own business. Names from a bill are plain text here, and ``tables`` keeps one from being a formula."""

from __future__ import annotations

from .. import bills
from ..bill_file import CHANGE, FULL, MONEY, SCALE
from ..formatting import day
from ..seats import listed, month_words
from ..text import plural, verb
from .tables import Table

KEY = "distributor-bills"
TITLE = "Distributors' bills"
KINDS = {FULL: "Licences", CHANGE: "Part-month or credit", MONEY: "Not counted as licences"}


def lead(found: bills.Month) -> tuple[str, str]:
    """What the month comes to, in a sentence, and its tone."""
    differ = [r for r in found.rows if {bills.OVER, bills.UNDER, bills.PRICE} & set(r.results)]
    asked = f"{plural(len(found.asked), 'name')} still to match." if found.asked else ""
    if not differ:
        if asked:
            return f"No differences so far. {asked}", "warn"
        unknown = found.count(bills.UNKNOWN)
        if unknown:
            return f"No differences found, but {plural(unknown, 'licence')} can't be compared.", "warn"
        if not found.rows:
            return "Nothing on these bills could be compared with a client's licences.", "warn"
        return "Every licence compared matches the bill.", "ok"
    clients = len({r.tenant["id"] for r in differ})
    many = f"{plural(len(differ), 'licence')} at {plural(clients, 'client')}"
    said = f"{many} {verb(len(differ), 'differs', 'differ')} from the bill."
    return f"{said} {asked}".strip(), "warn"


def month_table(found: bills.Month) -> Table:
    out = Table(
        month_words(found.month),
        [
            "Client",
            "Licence",
            "Result",
            "On the bill",
            "At the client",
            "Read",
            "Bought elsewhere",
            "Difference",
            "Billed a month each",
            "Billed in",
            "Price you entered",
            "Your prices are in",
            "Too many come to a month",
            "Why it can't be told",
            "Lines on the bill",
        ],
    )
    for r in found.rows:
        many = "However many are missing"
        out.rows.append(
            [
                r.tenant["name"],
                r.licence,
                ", ".join(bills.RESULTS[x] for x in r.results),
                r.billed if r.billed is not None else "Not known",
                r.has if r.has is not None else "Not known",
                day(r.as_of) if r.as_of else "",
                "" if r.elsewhere is None else r.elsewhere.quantity if r.elsewhere.quantity is not None else many,
                r.difference if r.difference is not None else "",
                r.units[0][0] if len(r.units) == 1 else ", ".join(f"{u:.2f}" for u, _ in r.units),
                ", ".join(dict.fromkeys(c for _, c in r.units)),
                r.price if r.price is not None else "",
                r.currency if r.price is not None else "",
                round(r.worth[0], 2) if r.worth else "",
                " ".join([r.why, *r.notes]).strip(),
                "\n".join(bills.in_words(x) for x in [*r.lines, *r.earlier]),
            ]
        )
    return out


def others(found: bills.Month) -> list[Table]:
    """The rest of what the month's page says: clients on no bill, names to match, and lines about something else."""
    out = []
    if found.absent and found.absent_known:
        rows = [[a.tenant["name"], listed(sorted(a.licences)), a.seats, day(a.as_of)] for a in found.absent]
        out.append(Table("Clients on no bill", ["Client", "Licences it has", "How many", "Read"], rows))
    if found.asked:
        rows = [[a.distributor, "Client" if a.kind == "client" else "Product", a.name, a.lines] for a in found.asked]
        out.append(Table("Names to match", ["Distributor", "Kind", "On the bill", "Lines"], rows))
    if found.left_out:
        rows = [
            [x["distributor"], x["row"], x["customer"], x["product"], x["quantity"], _amount(x), x["currency"]]
            for x in found.left_out
        ]
        columns = ["Distributor", "Row", "Client on the bill", "Product", "How many", "Amount", "Currency"]
        out.append(Table("Lines not compared", columns, rows))
    return out


def _amount(x):
    return "" if x["amount"] is None else round(x["amount"] / SCALE, 2)
