"""Distributors' bills: adding one from a file, saying whose its names are, and what differs from what clients have
(``bill_file.py``, ``bills.py``).

What a distributor charges is the MSP's own business, and one bill names many clients, so every page here needs
``bills.manage``, which only works for a member of staff who sees every client and has it on every one of them
(``permissions.EVERY_CLIENT``, ``ALL_OR_NONE``). Nothing here is offered to the client portal, the API,
AI assistants, share links or a scheduled email. The activity log says that a bill was
added, matched or deleted, never what's on it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import bill_file, bills, formatting, licences, seat_records, seats
from ..db import audit, transaction
from ..onboarding import decode
from ..reports import bill_tables, branding, tables, workbook
from ..text import one_line, plural
from .access import needs, tenant_or_404
from .printing import file_response

bp = Blueprint("bills", __name__, url_prefix="/bills")

MAX_BODY = bill_file.MAX_BYTES + 64 * 1024  # the file and the few words beside it
ASK_AT_ONCE = 40  # names on the page at a time
SAMPLE = 100  # lines shown while a bill is checked
LEFT_OUT = "none"  # in a list to pick from: not a client here, or not a Microsoft 365 licence


def _now() -> datetime:
    return datetime.now(UTC)


def _months() -> list[str]:
    """The months a bill can be for: the next one, this one, and as far back as bills are kept to compare."""
    this = seats.month_of(_now())
    return [seats.shift(this, n) for n in range(1, -25, -1)]


def _bill_or_404(bill_id: int, state: str | None = None):
    row = bills.get(g.db, bill_id)
    if row is None or (state and row["state"] != state):
        abort(404)
    return row


def amounts(totals: dict[str, int]) -> str:
    """Amounts in words, each currency on its own: "£1,240.50 and €99.00"."""
    said = [bills.money(total, currency) for currency, total in sorted(totals.items())]
    return seats.listed(said) if said else bills.money(0, licences.currency(g.db))


_WORDS = {"month_words": seats.month_words, "amounts": amounts, "results": bills.RESULTS, "money_of": bills.money}


@bp.get("")
@needs("bills.manage", kind="staff")
def index():
    kept = bills.every(g.db)
    months: dict[str, list[bills.Kept]] = {}
    for b in kept:
        months.setdefault(b.month, []).append(b)
    newest = bills.compare(g.db, kept[0].month, _now()) if kept else None
    return render_template(
        "bills.html",
        months=months,
        newest=newest,
        lead=bill_tables.lead(newest) if newest else None,
        asked=len(_asked()) if kept else 0,
        drafts=g.db.execute("SELECT * FROM bills WHERE state = 'draft' ORDER BY id DESC").fetchall(),
        **_WORDS,
    )


# -- Adding a bill --------------------------------------------------------------------------------------


@bp.route("/add", methods=["GET", "POST"])
@needs("bills.manage", kind="staff")
def upload():
    """Read an uploaded bill and show what it says. Nothing is compared until somebody has checked it."""
    typed, problem = "", ""
    if request.method == "POST":
        typed = bills.distributor_name(g.db, request.form.get("distributor", ""))
        file = request.files.get("file")
        data = file.read(bill_file.MAX_BYTES + 1) if file and file.filename else None
        if not typed:
            problem = "Say which distributor the bill is from."
        elif data is None:
            problem = "Choose the bill's file."
        elif len(data) > bill_file.MAX_BYTES:
            problem = f"That file is over {bill_file.MAX_BYTES // 1024 // 1024} MB. Split it into smaller files."
        else:
            problem = bill_file.not_text(data)
        if not problem:
            text = decode(data)
            problem = bill_file.read(text).error
        if not problem:
            with transaction(g.db):
                bill_id = bills.draft(g.db, typed, data, text, g.user["username"], _now())
            return redirect(url_for("bills.bill", bill_id=bill_id))
    page = render_template("bill_add.html", distributors=bills.distributors(g.db), typed=typed, problem=problem)
    return (page, 400) if problem else page


@bp.get("/<int:bill_id>")
@needs("bills.manage", kind="staff")
def bill(bill_id: int):
    """One bill: what was read from a file still being checked, or the lines that were kept."""
    row = _bill_or_404(bill_id)
    if row["state"] == "draft":
        return _check_page(row)
    kept = next(b for b in bills.every(g.db, row["month"]) if b.id == bill_id)
    lines = bills.lines_of(g.db, [bill_id])
    clients, products = bills.Clients(g.db, lines), bills.Products(g.db, bills.paid_parts(g.db))
    shown = [(x, clients.of(x), products.of(x)) for x in lines]
    return render_template(
        "bill.html",
        bill=kept,
        lines=shown,
        names={i: t["name"] for i, t in clients.tenants.items()},
        kinds=bill_tables.KINDS,
        **_WORDS,
    )


def _check_page(row, status: int = 200, **typed):
    read = bills.reading(row)
    distributor, month = typed.get("distributor", row["distributor"]), typed.get("month", row["month"])
    totals: dict[str, int] = {}
    for x in read.lines:
        totals[x.currency] = totals.get(x.currency, 0) + (x.amount or 0)
    page = render_template(
        "bill_check.html",
        bill=row,
        read=read,
        seen=bills.seen_before(g.db, read, distributor, month) if read.ok else bills.Seen(),
        copy=bills.same_file(g.db, row),
        distributor=distributor,
        month=month,
        months=_months() if month in _months() else [*_months(), month],
        totals=totals,
        clients=len({x.customer_key for x in read.lines if x.customer}),
        sample=read.lines[:SAMPLE],
        fields=bill_file.LABELS,
        needed=bill_file.NEEDED,
        orders=bill_file.ORDERS,
        kinds=bill_tables.KINDS,
        currency=licences.currency(g.db),
        currencies=price_currencies(),
        **_WORDS,
    )
    return page, status


def price_currencies() -> list[str]:
    ours = licences.currency(g.db)
    return [ours, *(c for c in formatting.CURRENCY_SYMBOLS if c != ours)]


@bp.post("/<int:bill_id>/columns")
@needs("bills.manage", kind="staff")
def columns(bill_id: int):
    """Read a bill again, with somebody's choice of its columns or of which way round its dates are."""
    row = _bill_or_404(bill_id, "draft")
    read = bills.reading(row)
    chosen = dict(read.columns)
    for name in bill_file.FIELDS:
        raw = request.form.get(f"column-{name}")
        if raw is None:
            continue
        chosen.pop(name, None)
        if raw.isdecimal() and len(raw) <= 3 and int(raw) < len(read.headings):
            chosen[name] = int(raw)
    order = request.form.get("order", read.order)
    with transaction(g.db):
        bills.set_layout(g.db, row, chosen, order if order in bill_file.ORDERS else "")
    return redirect(url_for("bills.bill", bill_id=bill_id))


@bp.post("/<int:bill_id>/keep")
@needs("bills.manage", kind="staff")
def keep(bill_id: int):
    row = _bill_or_404(bill_id, "draft")
    distributor = bills.distributor_name(g.db, request.form.get("distributor", ""))
    month, currency = request.form.get("month", ""), request.form.get("currency", "")
    if month not in {*_months(), row["month"]}:
        abort(400)
    if not distributor:
        flash("Say which distributor the bill is from.", "error")
        return _check_page(row, 400)
    if currency and currency not in formatting.CURRENCY_SYMBOLS:
        abort(400)
    how = request.form.get("how", "")
    replace = [int(x) for x in request.form.getlist("replace") if x.isdecimal() and len(x) <= 18]
    beside = {b.id for b in bills.seen_before(g.db, bills.reading(row), distributor, month).beside}
    if beside and how not in ("beside", "instead"):
        flash(
            f"You already have a bill from {distributor} for {seats.month_words(month)}. Say whether this one goes "
            "beside it or replaces it.",
            "error",
        )
        return _check_page(row, 409, distributor=distributor, month=month)
    try:
        with transaction(g.db):
            going = [*replace, *(beside if how == "instead" else ())]
            n = bills.keep(g.db, row, distributor, month, currency, going, g.user["username"])
            detail = f"{distributor}, {month}: {plural(n, 'line')}" + (", replacing another" if going else "")
            audit(g.db, g.user["username"], "bill_added", None, detail)
    except bills.Refused as exc:
        flash(str(exc), "error")
        return _check_page(row, 409, distributor=distributor, month=month)
    if _asked():
        flash("Bill added. Match the names below and they won't be asked about again.", "success")
        return redirect(url_for("bills.names"))
    flash("Bill added. Every name on it is matched.", "success")
    return redirect(url_for("bills.month", period=month))


@bp.post("/<int:bill_id>/delete")
@needs("bills.manage", kind="staff")
def delete(bill_id: int):
    row = _bill_or_404(bill_id)
    with transaction(g.db):
        bills.remove(g.db, bill_id)
        if row["state"] == "kept":
            audit(g.db, g.user["username"], "bill_deleted", None, f"{row['distributor']}, {row['month']}")
    flash("Bill deleted." if row["state"] == "kept" else "That file wasn't added, and it's gone from here.", "success")
    return redirect(url_for("bills.index"))


# -- Whose a name is ------------------------------------------------------------------------------------


def _asked(clients=None, products=None) -> list[bills.Asked]:
    lines = bills.lines_of(g.db, [b.id for b in bills.every(g.db)])
    clients = clients or bills.Clients(g.db, lines)
    return bills.to_ask(lines, clients, products or bills.Products(g.db, bills.paid_parts(g.db)))


def _field(distributor: str, kind: str, key: str) -> str:
    """The form field for one name. What comes back is looked up among the names asked about, never trusted."""
    return "is-" + hashlib.sha256("\x1f".join((distributor.casefold(), kind, key)).encode()).hexdigest()[:24]


@bp.route("/names", methods=["GET", "POST"])
@needs("bills.manage", kind="staff")
def names():
    """The names nobody has matched, then the ones somebody has."""
    lines = bills.lines_of(g.db, [b.id for b in bills.every(g.db)])
    clients, products = bills.Clients(g.db, lines), bills.Products(g.db, bills.paid_parts(g.db))
    asked = _asked(clients, products)
    said = g.db.execute("SELECT * FROM bill_names ORDER BY kind, name COLLATE NOCASE, distributor").fetchall()
    if request.method == "POST":
        return _save_names(asked, said, set(clients.tenants), {part for part, _ in products.choices})
    return render_template(
        "bill_names.html",
        asked=asked[:ASK_AT_ONCE],
        more=max(len(asked) - ASK_AT_ONCE, 0),
        said=said,
        field=_field,
        tenants=sorted(clients.tenants.values(), key=lambda t: t["name"].casefold()),
        close=clients.close,
        names={i: t["name"] for i, t in clients.tenants.items()},
        licences=products.choices,
        sku_name=licences.sku_name,
        left_out=LEFT_OUT,
        **_WORDS,
    )


def _save_names(asked, said, tenants: set[int], parts: set[str]):
    done = {"client": 0, "product": 0}
    with transaction(g.db):
        for a in asked:
            raw = request.form.get(_field(a.distributor, a.kind, a.key), "")
            if not raw:
                continue
            if raw == LEFT_OUT:
                target = None
            elif a.kind == "client" and raw.isdecimal() and len(raw) <= 18 and int(raw) in tenants:
                target = int(raw)
            elif a.kind == "product" and raw in parts:
                target = raw
            else:
                abort(400)
            bills.say(g.db, a.distributor, a.kind, a.key, a.name, target, g.user["username"])
            done[a.kind] += 1
        gone = request.form.get("forget", "")
        forgotten = next((r for r in said if str(r["id"]) == gone), None) if gone else None
        if forgotten is not None:
            g.db.execute("DELETE FROM bill_names WHERE id = ?", (forgotten["id"],))
            what = "a client's name" if forgotten["kind"] == "client" else "a product's name"
            audit(g.db, g.user["username"], "bill_name_forgotten", None, f"{forgotten['distributor']}: {what}")
        if any(done.values()):
            words = [plural(n, f"{kind} name") for kind, n in done.items() if n]
            audit(g.db, g.user["username"], "bill_names_matched", None, seats.listed(words))
    if forgotten is not None:
        flash("Forgotten. If it's still on a bill, it's asked about again.", "success")
    elif any(done.values()):
        flash(f"Saved {plural(sum(done.values()), 'name')}. They won't be asked about again.", "success")
        if not _asked():
            return redirect(url_for("bills.month", period=bills.every(g.db)[0].month))
    else:
        flash("Pick what at least one name is.", "error")
    return redirect(url_for("bills.names"))


# -- A month --------------------------------------------------------------------------------------------


def _month_or_404(period: str) -> bills.Month:
    if not re.fullmatch(seat_records.MONTH_RE, period):
        abort(404)
    found = bills.compare(g.db, period, _now())
    if not found.bills:
        abort(404)
    return found


@bp.get("/month/<period>")
@needs("bills.manage", kind="staff")
def month(period: str):
    found = _month_or_404(period)
    show = request.args.get("show", "")
    show = show if show in (*bills.RESULTS, "all") else ""
    rows = found.rows if show == "all" else [r for r in found.rows if show in r.results] if show else found.differing
    return render_template(
        "bill_month.html",
        found=found,
        rows=rows,
        show=show,
        months=sorted({b.month for b in bills.every(g.db)}, reverse=True),
        lead=bill_tables.lead(found),
        in_words=bills.in_words,
        currency=licences.currency(g.db),
        **_WORDS,
    )


@bp.get("/month/<period>.xlsx", defaults={"ext": "xlsx"})
@bp.get("/month/<period>.csv", defaults={"ext": "csv"})
@needs("bills.manage", "export", kind="staff")
def download(period: str, ext: str):
    """Everything compared, with prices, for the team."""
    found = _month_or_404(period)
    table = bill_tables.month_table(found)
    name = tables.filename(bill_tables.KEY, period)
    audit(g.db, g.user["username"], "report_downloaded", None, f"{bill_tables.KEY}.{ext}, {period}")
    if ext == "csv":
        return file_response(tables.to_csv(table), name, ext)
    brand = branding.load(g.db)
    cover = workbook.Cover(
        bill_tables.TITLE,
        seats.month_words(period),
        _now(),
        brand.display_name,
        accent=brand.accent,
        intro=f"{bill_tables.lead(found)[0]} Has what you pay: for your team, not for a client.",
    )
    return file_response(tables.to_xlsx([table, *bill_tables.others(found)], cover), name, ext)


@bp.route("/elsewhere", methods=["GET", "POST"])
@needs("bills.manage", kind="staff")
def elsewhere():
    """Say that a client buys a licence, or all of them, somewhere whose bill isn't here."""
    raw, licence = request.values.get("client", ""), one_line(request.values.get("licence", ""))[:200]
    if not raw.isdecimal() or len(raw) > 18:
        abort(404)
    tenant = tenant_or_404(int(raw))
    period = request.values.get("month", "")
    period = period if re.fullmatch(seat_records.MONTH_RE, period) else ""
    back = url_for("bills.month", period=period) if period else url_for("bills.index")
    was = bills.elsewhere(g.db).get((tenant["id"], licence))
    if request.method == "POST":
        what = "a licence" if licence else "every licence"
        if request.form.get("remove") == "1":
            with transaction(g.db):
                g.db.execute("DELETE FROM bill_elsewhere WHERE tenant_id = ? AND licence = ?", (tenant["id"], licence))
                audit(g.db, g.user["username"], "bill_elsewhere_changed", tenant["id"], f"{what}: on the bill again")
            flash(f"{tenant['name']} is compared in full again.", "success")
            return redirect(back)
        typed = request.form.get("quantity", "").strip()
        if typed and (not typed.isdecimal() or not 0 < int(typed[:9]) <= bills.QUANTITY_MAX or len(typed) > 7):
            flash("Enter a whole number, or leave it empty for however many are missing from the bill.", "error")
        else:
            note = one_line(request.form.get("note", ""))[: bills.NOTE_MAX]
            quantity = int(typed) if typed and licence else None
            with transaction(g.db):
                bills.buys_elsewhere(g.db, tenant["id"], licence, quantity, note, g.user["username"])
                audit(g.db, g.user["username"], "bill_elsewhere_changed", tenant["id"], f"{what}: bought elsewhere")
            flash("Saved. It's taken into account every month until you change it.", "success")
            return redirect(back)
    return render_template(
        "bill_elsewhere.html",
        tenant=tenant,
        licence=licence,
        was=was,
        period=period,
        back=back,
        note_max=bills.NOTE_MAX,
    )
