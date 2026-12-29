"""The distributors' bills an install saved before 2.32 (``bills.py``), as tables for an administrator's download.

Not a ``@report``: what the MSP pays never reaches the client portal, a scheduled email, the API or an AI assistant."""

from __future__ import annotations

from .. import bills, licences
from ..formatting import day
from .tables import Table

KEY = "distributors-bills"
TITLE = "Distributors' bills"
KINDS = {"full": "Licences", "change": "Part-month or credit", "money": "Not counted as licences"}


def tables(conn) -> list[Table]:
    """Every line saved and whose it is, then the bills, what names were said to mean, and what's bought elsewhere."""
    names = {t["id"]: t["name"] for t in conn.execute("SELECT id, name FROM tenants")}
    return [_lines(conn, names), _bills(conn), _names(conn, names), _elsewhere(conn, names)]


def _lines(conn, names) -> Table:
    lines = bills.saved_lines(conn)
    who = bills.Clients(conn, lines)
    columns = ["Month", "Distributor", "Row in the file", "Client", "Client on the bill", "Product", "Product code"]
    columns += ["Maker", "How many", "Amount before tax", "Currency", "From", "To", "Kind", "Charge", "Term"]
    out = Table("Lines", [*columns, "Subscription"])
    for x in lines:
        amount = "" if x["amount"] is None else x["amount"] / bills.SCALE
        out.rows.append(
            [x["month"], x["distributor"], x["row"], names.get(who.of(x), ""), x["customer"], x["product"]]
            + [x["code"], x["maker"], x["quantity"], amount, x["currency"], _day(x["starts"]), _day(x["ends"])]
            + [KINDS.get(x["kind"], x["kind"]), x["charge"], x["term"], x["subscription"]]
        )
    return out


def _bills(conn) -> Table:
    rows = conn.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM bill_lines l WHERE l.bill_id = b.id) AS n FROM bills b"
        " WHERE state = 'kept' ORDER BY month DESC, distributor, id"
    )
    columns = ["Month", "Distributor", "Lines", "Rows that couldn't be read", "Lines deleted with a client"]
    return Table(
        "Bills",
        [*columns, "Added by", "Added on"],
        [
            [b["month"], b["distributor"], b["n"], b["unread"], b["removed"], b["uploaded_by"], day(b["uploaded_at"])]
            for b in rows
        ],
    )


def _names(conn, names) -> Table:
    rows = conn.execute("SELECT * FROM bill_names ORDER BY kind, distributor, name")
    return Table(
        "Names matched",
        ["Distributor", "Kind", "On the bill", "Matched to", "Matched by", "Matched on"],
        [
            [r["distributor"], "Client" if r["kind"] == "client" else "Product", r["name"], _means(r, names)]
            + [r["set_by"], day(r["set_at"])]
            for r in rows
        ],
    )


def _means(r, names) -> str:
    if r["left_out"]:
        return "Left out"
    return names.get(r["tenant_id"], "") if r["kind"] == "client" else licences.sku_name(r["part"])


def _elsewhere(conn, names) -> Table:
    rows = conn.execute("SELECT * FROM bill_elsewhere ORDER BY tenant_id, licence")
    return Table(
        "Bought elsewhere",
        ["Client", "Licence", "How many", "Note", "Said by", "Said on"],
        [
            [names.get(r["tenant_id"], ""), r["licence"] or "Every licence"]
            + ["However many were missing" if r["quantity"] is None else r["quantity"], r["note"], r["set_by"]]
            + [day(r["set_at"])]
            for r in rows
        ],
    )


def _day(text: str) -> str:
    return day(text) if text else ""
