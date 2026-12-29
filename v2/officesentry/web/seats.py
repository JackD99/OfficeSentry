"""Seats to bill: every client's people and computers beside what was agreed, one client's month with everyone in it,
and the rules for what counts (``seats.py``, ``seat_records.py``).

What was agreed and its price are the MSP's own business. Every page here is for staff (``billing.view``, which no
client role can hold), changing anything needs ``billing.manage``, and nothing here is offered to the client portal,
the API, AI assistants or a scheduled email. A client's own file (``download``) has counts, names and reasons only, so
it can be sent to that client; the agreed numbers and prices are only on these pages and in the file of every client.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import bills, client_settings, licences, seat_records, seats
from ..db import audit, transaction
from ..reports import branding, data_reports, precomputed, seat_tables, tables, views, workbook
from ..seat_records import Figure, Names, Recorded, Row
from ..text import one_line, plural
from . import client_overrides
from .access import can, can_open, needs, tenant_or_404
from .groups import group_aware, scope, scoped_tenants
from .home import home_url
from .printing import file_response, pdf_response

bp = Blueprint("seats", __name__)

ROWS_WAIT = 3  # seconds a page may spend counting clients the worker hasn't yet
RECORD_WAIT = 20  # and recording the ticked ones; the rest are said to be left
SHOWS = {
    "over": "More than agreed",
    "under": "Fewer than agreed",
    "unknown": "Not known",
    "open": "Not recorded",
    "none": "Nothing agreed",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _month(tenant_ids) -> tuple[str, list[str]]:
    """The month asked for (this one unless another is), and the ones to choose from. 404 for any other."""
    offered = seat_records.months(g.db, tenant_ids, _now())
    this = seats.month_of(_now())
    chosen = request.values.get("month", "") or this
    if chosen not in offered:
        abort(404)
    return chosen, offered


# -- Every client ---------------------------------------------------------------------------------------


def _belongs(row: Row, show: str) -> bool:
    figures = row.figures.values()
    if show == "over":
        return any((f.difference or 0) > 0 for f in figures)
    if show == "under":
        return any((f.difference or 0) < 0 for f in figures)
    if show == "unknown":
        return row.unknown
    if show == "open":
        return row.recorded is None
    return not row.late and all(f.agreed is None for f in figures)


def _worst_first(row: Row):
    """More than agreed by the most first, then what isn't known, then by name."""
    over = max(((f.difference or 0) for f in row.figures.values()), default=0)
    return (-max(over, 0), not row.unknown, row.tenant["name"].casefold())


@bp.get("/seats")
@needs("clients.compare", "billing.view", kind="staff")
@group_aware
def index():
    tenants = scoped_tenants()
    month, months = _month([t["id"] for t in tenants])
    allowance = precomputed.Allowance(ROWS_WAIT)
    rows = sorted(seat_records.overview(g.db, tenants, month, allowance), key=_worst_first)
    precomputed.queue_missing(g.db, allowance.late)
    show = request.args.get("show", "")
    show = show if show in SHOWS else ""
    currency = licences.currency(g.db)
    return render_template(
        "seats.html",
        month=month,
        months=months,
        this=seats.month_of(_now()),
        lines=seat_tables.lines_in(rows),
        rows=[r for r in rows if not show or _belongs(r, show)],
        every=rows,
        show=show,
        shows=[(k, label, sum(_belongs(r, k) for r in rows)) for k, label in SHOWS.items()],
        lead=seat_tables.lead(rows),
        worth=_worth(rows, currency),
        late=sum(r.late for r in rows),
        currency=currency,
        comes_to=seat_tables.comes_to,
        may_record={r.tenant["id"] for r in rows if r.ready and can("billing.manage", r.tenant["id"])},
        **_WORDS,
    )


def _worth(rows: list[Row], currency: str) -> float | None:
    """What everything over the agreed numbers comes to a month, when there's a price for some of it. A month recorded
    in another currency isn't added to it."""
    found = [
        f.worth
        for r in rows
        if r.recorded is None or r.recorded.currency == currency
        for f in r.figures.values()
        if f.worth is not None and f.worth > 0
    ]
    return sum(found) if found else None


_WORDS = {"titles": seats.TITLES, "ones": seats.ONE, "month_words": seats.month_words, "shift": seats.shift}


@bp.get("/seats.xlsx", defaults={"ext": "xlsx"})
@bp.get("/seats.csv", defaults={"ext": "csv"})
@needs("clients.compare", "billing.view", "export", kind="staff")
@group_aware
def index_download(ext: str):
    tenants = scoped_tenants()
    month, _ = _month([t["id"] for t in tenants])
    currency = licences.currency(g.db)
    rows = sorted(seat_records.overview(g.db, tenants, month), key=lambda r: r.tenant["name"].casefold())
    table = seat_tables.across(rows, month, currency)
    chosen = scope().group
    name = tables.filename("all-clients" if chosen is None else f"clients-{chosen.name}", seat_tables.KEY, month)
    audit(g.db, g.user["username"], "report_downloaded", None, f"{seat_tables.KEY}.{ext}, {month}, {scope().label}")
    if ext == "csv":
        return file_response(tables.to_csv(table), name, ext)
    brand = branding.load(g.db)
    cover = workbook.Cover(
        seat_tables.TITLE,
        scope().label,
        _now(),
        brand.display_name,
        accent=brand.accent,
        intro=f"{seats.month_words(month)}. {seat_tables.lead(rows)[0]} Has agreed numbers and prices: for your team.",
    )
    return file_response(tables.to_xlsx([table], cover), name, ext)


def _number(raw: str) -> int | None:
    """An id from a form, or None for anything else."""
    return int(raw) if raw.isdecimal() and len(raw) <= 18 else None


@bp.post("/seats/record")
@needs("clients.compare", "billing.manage", "billing.view", kind="staff")
@group_aware
def record_ticked():
    """Record the ticked clients' month, each only if it's still what was on the page."""
    tenants = {t["id"]: t for t in scoped_tenants()}
    month, _ = _month(tenants)
    ticked = [n for x in request.form.getlist("tenants") if (n := _number(x)) is not None]
    chosen = [tenants[t] for t in dict.fromkeys(ticked) if t in tenants and can("billing.manage", t)]
    back = redirect(url_for("seats.index", month=month, show=request.form.get("show") or None))
    if not chosen:
        flash("Tick at least one client to record.", "error")
        return back
    allowance = precomputed.Allowance(RECORD_WAIT)
    done, moved = 0, []
    for t in chosen:
        problem = allowance.build(t, lambda t=t: _record(t, month, request.form.get(f"digest-{t['id']}", "")))
        if problem == "":
            done += 1
        elif problem is not None:
            moved.append(t["name"])
    if done:
        flash(f"Recorded {seats.month_words(month)} for {plural(done, 'client')}.", "success")
    if moved:
        flash(
            f"Not recorded, because the count or what's agreed changed since you opened the page: {', '.join(moved)}. "
            "Check them and record them again.",
            "error",
        )
    if allowance.late:
        flash(f"{plural(len(allowance.late), 'client')} still to record. Tick them again to carry on.", "error")
    return back


def _record(tenant, month: str, agreed_to: str, reason: str = "", partly: bool = False) -> str:
    """Record one client's month if it's what ``agreed_to`` names. Returns why it wasn't, or ""."""
    if not can("billing.manage", tenant["id"]):
        return "You can't record this client."
    found = seat_records.work_out(g.db, tenant, month)
    if all(f.count is None for f in found.figures.values()):
        return "Nothing about this month is known, so there's nothing to record."
    if not partly and any(f.count is None for f in found.figures.values()):
        return "Part of the count isn't known any more."
    with transaction(g.db):
        tid = tenant["id"]
        if seat_records.latest(g.db, [tid], month) and not reason:
            return "This month is already recorded. Say why to record it again."
        seat_records.with_agreed(found.figures, seat_records.agreements(g.db, [tid])[tid], month)
        if seat_records.digest(found.counted, found.figures, licences.currency(g.db)) != agreed_to:
            return "The count or what's agreed changed since you opened the page. Check it, then record it again."
        version = seat_records.record(g.db, tenant, found, g.user["username"], reason)
        audit(g.db, g.user["username"], "seats_recorded", tid, f"{month}, version {version}")
    return ""


# -- One client -----------------------------------------------------------------------------------------


@dataclass
class Shown:
    """A client's month as its page and its file show it: as recorded, or counted now."""

    month: str
    figures: dict[str, Figure]
    names: Names | None
    rules: dict[str, str]
    currency: str
    record: Recorded | None = None
    digest: str = ""  # counted now: what recording it agrees to
    since: str = ""
    versions: list[Recorded] = field(default_factory=list)  # every version of this month

    @property
    def unknown(self) -> list[Figure]:
        return [f for f in self.figures.values() if f.count is None]

    @property
    def known(self) -> bool:
        return len(self.unknown) < len(self.figures)


def _shown(tenant, month: str) -> Shown:
    """The month as recorded (the version asked for, or the last), unless ``?count=now`` asks for it afresh."""
    tid = tenant["id"]
    versions = [r for r in seat_records.history(g.db, tid) if r.month == month]
    if versions and request.args.get("count") != "now":
        asked = request.args.get("version", "")
        record = next((r for r in versions if str(r.version) == asked), None) if asked else versions[0]
        if record is None:
            abort(404)
        names = seat_records.names_of(g.db, record)
        return Shown(month, record.figures, names, record.rules, record.currency, record, versions=versions)
    found = seat_records.work_out(g.db, tenant, month)
    figures = seat_records.with_agreed(found.figures, seat_records.agreements(g.db, [tid])[tid], month)
    currency = licences.currency(g.db)
    return Shown(
        month,
        figures,
        found.names,
        seats.in_words(found.rules),
        currency,
        digest=seat_records.digest(found.counted, figures, currency),
        since=found.since,
        versions=versions,
    )


@bp.get("/tenants/<int:tenant_id>/seats")
@needs("billing.view", kind="staff")
def client(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    month, months = _month([tenant_id])
    shown = _shown(tenant, month)
    report = seat_tables.client_report(tenant, month, shown.figures, shown.names, shown.rules, private=True)
    view = views.View.parse(request.args)
    keep = {k: request.args[k] for k in ("month", "count", "version") if request.args.get(k)}
    path = url_for("seats.client", tenant_id=tenant_id, **keep)
    chosen = seat_records.choices(g.db, tenant_id)
    own = client_settings.own(g.db, tenant_id, client_settings.SEAT_KEYS)
    this = seats.month_of(_now())
    agreements = seat_records.agreements(g.db, [tenant_id])[tenant_id]
    last = shown.record is not None and shown.record.version == shown.versions[0].version
    return render_template(
        "seats_client.html",
        tenant=tenant,
        shown=shown,
        month=month,
        months=months,
        this=this,
        report=report,
        tables=views.table_views(report, view, path),
        view_query=view.query(),
        keep=keep,
        manage=can("billing.manage", tenant_id) and not tenant["archived_at"],
        agreements=agreements,
        agreed_since=seat_records.agreed_since(shown.figures, agreements, month) if last else {},
        in_force=seat_records.in_force,
        rules=seats.rules(g.db, tenant_id),
        rules_now=seats.in_words(seats.rules(g.db, tenant_id)),
        own=[(seats.LABELS[k], v) for k, v in _own_words(own)],
        choices=[(c, _still_there(shown, key)) for key, c in chosen.items()],
        lead=seat_tables.client_lead(shown.figures),
        currency=licences.currency(g.db),
        history=seat_records.history(g.db, tenant_id),
        starts=[seats.shift(this, n) for n in range(-seat_records.BACK, seat_records.AHEAD + 1)],
        comes_to=seat_tables.comes_to(Row(tenant, shown.figures)),
        **_WORDS,
    )


def _still_there(shown: Shown, key: tuple[str, str]) -> bool:
    """Whether something decided by hand is still in the client's data, as far as this count can say."""
    if shown.record is not None or shown.names is None or key[0] not in shown.names.items:
        return True
    return any(i.key == key[1] for i in shown.names.items[key[0]])


def _own_words(own: dict[str, str]):
    for key in client_settings.SEAT_KEYS:
        name = key.removeprefix(seats.PREFIX)
        value = seats.parse(name, own[key]) if key in own else None
        if value is not None:
            yield name, seats.words(name, value)


@bp.get("/tenants/<int:tenant_id>/seats.pdf", defaults={"ext": "pdf"})
@bp.get("/tenants/<int:tenant_id>/seats.xlsx", defaults={"ext": "xlsx"})
@bp.get("/tenants/<int:tenant_id>/seats.csv", defaults={"ext": "csv"})
@needs("billing.view", "export", kind="staff")
def download(tenant_id: int, ext: str):
    """The client's month to send to the client: counts, names and reasons, never what was agreed."""
    tenant = tenant_or_404(tenant_id)
    month, _ = _month([tenant_id])
    shown = _shown(tenant, month)
    report = seat_tables.client_report(tenant, month, shown.figures, shown.names, shown.rules, private=False)
    name = tables.filename(seat_tables.KEY, tenant["name"], month)
    if ext == "csv":
        resp = file_response(tables.to_csv(seat_tables.client_table(report, shown.figures, shown.names)), name, ext)
    elif ext == "xlsx":
        resp = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db, tenant_id)), name, ext)
    else:
        resp = pdf_response("reports/detail.html", name, report=report)
    audit(g.db, g.user["username"], "report_downloaded", tenant_id, f"{seat_tables.KEY}.{ext}, {month}")
    return resp


def _back(tenant_id: int, anchor: str = "", **args):
    return redirect(url_for("seats.client", tenant_id=tenant_id, _anchor=anchor or None, **args))


@bp.post("/tenants/<int:tenant_id>/seats/record")
@needs("billing.view", "billing.manage", kind="staff")
def record(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    month, _ = _month([tenant_id])
    reason = one_line(request.form.get("reason", ""))[: seat_records.NOTE_MAX]
    problem = _record(tenant, month, request.form.get("digest", ""), reason, partly=True)
    if problem:
        flash(problem, "error")
        return _back(tenant_id, month=month, count="now")
    flash(f"Recorded {seats.month_words(month)} for {tenant['name']}. It stays as it is now.", "success")
    return _back(tenant_id, month=month)


@bp.post("/tenants/<int:tenant_id>/seats/agreed")
@needs("billing.view", "billing.manage", kind="staff")
def agreed(tenant_id: int):
    """Save what's agreed from a month on, or take one agreement away. The activity log says it changed, not to what."""
    tenant = tenant_or_404(tenant_id)
    who, name = g.user["username"], tenant["name"]
    if remove := request.form.get("remove", ""):
        with transaction(g.db):
            number = _number(remove)
            was = seat_records.withdraw(g.db, tenant_id, number) if number is not None else None
            if was is not None:
                detail = f"{seats.TITLES[was.line]} from {was.from_month}: removed"
                audit(g.db, who, "seats_agreed_changed", tenant_id, detail)
        flash("Removed." if was else "That agreement had already gone.", "success" if was else "error")
        return _back(tenant_id, "agreed")
    start = request.form.get("from_month", "")
    this = seats.month_of(_now())
    if not re.fullmatch(seat_records.MONTH_RE, start) or not (
        seats.shift(this, -seat_records.BACK) <= start <= seats.shift(this, seat_records.AHEAD)
    ):
        abort(400)
    wanted, problems = {}, []
    for line in seats.LINES:
        if f"agreed-{line}" not in request.form:
            continue
        number, wrong = seat_records.parse_seats(request.form[f"agreed-{line}"])
        price, bad = seat_records.parse_price(request.form.get(f"price-{line}", ""))
        problems += [f"{seats.TITLES[line]}: {p}" for p in (wrong, bad) if p]
        wanted[line] = (number, price)
    if problems:
        flash("Nothing was saved. " + " ".join(problems), "error")
        return _back(tenant_id, "agreed")
    with transaction(g.db):
        changed = [x for x, typed in wanted.items() if seat_records.agree(g.db, tenant_id, x, start, *typed, who)]
        if changed:
            detail = f"{', '.join(seats.TITLES[line] for line in changed)} from {start}"
            audit(g.db, who, "seats_agreed_changed", tenant_id, detail)
    said = f"Saved what's agreed with {name} from {seats.month_words(start)}."
    flash(said if changed else "Nothing changed.", "success")
    return _back(tenant_id, "agreed")


@bp.route("/tenants/<int:tenant_id>/seats/item", methods=["GET", "POST"])
@needs("billing.view", "billing.manage", kind="staff")
def item(tenant_id: int):
    """One account, computer or mailbox: how it counts now, and deciding it by hand."""
    tenant = tenant_or_404(tenant_id)
    line, key = request.values.get("line", ""), request.values.get("key", "")
    if not line and not key:  # an address someone shortened
        return _back(tenant_id)
    if line not in seats.LINES or not key:
        abort(404)
    chosen = seat_records.choices(g.db, tenant_id)
    choice = chosen.get((line, key))
    rules = seats.rules(g.db, tenant_id)
    counted = seats.count(g.db, tenant, seats.month_of(_now()), rules, chosen).get(line)
    found = next((i for i in counted.items if i.key == key), None) if counted else None
    if found is None and choice is None:
        if counted is not None and counted.count is None:
            flash(f"{counted.problem} Try again once it has been collected.", "error")
            return _back(tenant_id)
        abort(404)
    if request.method == "POST":
        wanted = request.form.get("counts", "")
        if wanted not in ("rules", "always", "never"):
            abort(400)
        note = one_line(request.form.get("note", ""))[: seat_records.NOTE_MAX]
        name = found.name if found else choice.name
        with transaction(g.db):
            if wanted == "rules":
                changed = seat_records.forget(g.db, tenant_id, line, key)
            else:
                about = found or seats.Item(key, name, "", False, "never", "")
                seat_records.choose(g.db, tenant_id, about, line, wanted == "always", note, g.user["username"])
                changed = True
            if changed:
                said = {"rules": "by the rules", "always": "always counted", "never": "never counted"}[wanted]
                detail = f"{seats.TITLES[line]}, {name}: {said}"
                audit(g.db, g.user["username"], "seats_choice_changed", tenant_id, detail)
        said = {"rules": "is counted by your rules again", "always": "is always counted", "never": "is never counted"}
        flash(f"{name} {said[wanted]}. Months already recorded stay as they are.", "success")
        return _back(tenant_id, "decided")
    return render_template(
        "seats_item.html",
        tenant=tenant,
        line=line,
        key=key,
        item=found,
        choice=choice,
        rules_now=seats.in_words(rules).get(line, ""),
        note_max=seat_records.NOTE_MAX,
        **_WORDS,
    )


# -- The rules ------------------------------------------------------------------------------------------

SAME = "same"  # a client's form: this rule follows the one for all clients
OPTIONS: dict[str, list[tuple[str, str]]] = {
    "lines": [
        ("people,computers", "People and computers"),
        ("people", "People"),
        ("computers", "Computers"),
        ("people,mailboxes", "People and shared mailboxes"),
        ("people,computers,mailboxes", "People, computers and shared mailboxes"),
        ("computers,mailboxes", "Computers and shared mailboxes"),
        ("mailboxes", "Shared mailboxes"),
    ],
    "people": [("licensed", "Anyone with a paid licence"), ("enabled", "Anyone who can sign in, licence or not")],
    "computers": [("all", "Every one in Entra ID or Intune"), ("intune", "Only those enrolled in Intune")],
    "stale_days": [(str(n), f"Leave out after {n} days") for n in seats.STALE_CHOICES],
    **{name: [("0", "Leave them out"), ("1", "Count them")] for name in seats.FLAGS},
}
HINTS = {
    "lines": "Each is counted, agreed and priced on its own.",
    "people": "Free licences, such as Power Automate Free, don't make anyone count.",
    "blocked": "Usually people who have left. Some MSPs charge for them until their licence goes.",
    "guests": "People from another organisation, whether they're set up as guests or as members.",
    "shared": "Accounts made for a mailbox, not a person. Count them only if you charge for one like a person.",
    "services": "Accounts for software, directory sync and emergencies, found by their names, such as svc-backup.",
    "names": "What a name or username starts with, separated by commas: scanner, reception, test."
    " Clients can read these words in the files you send them.",
    "computers": "Windows, Mac and Linux. Phones and tablets never count.",
    "personal": "People's own computers, by how they were added to Entra ID or Intune.",
    "servers": "Only servers that Entra ID or Intune lists, which many clients' aren't.",
    "stale_days": "From when each was last seen by Entra ID or Intune, whichever is later.",
}
GROUPS = (
    ("What to count", ("lines",)),
    ("People", ("people", "blocked", "guests", "shared", "services", "names")),
    ("Computers", ("computers", "stale_days", "personal", "servers")),
)


def _typed() -> tuple[dict[str, str | None], list[str]]:
    """Each rule on the form as it's stored (None: the same as for all clients), and the ones that can't be used."""
    out: dict[str, str | None] = {}
    wrong = []
    for name in seats.NAMES:
        raw = request.form.get(name)
        if name == "names" and request.form.get("names_from") == SAME:
            raw = SAME
        if raw is None:
            continue
        if raw == SAME:
            out[name] = None
            continue
        value = seats.parse(name, raw)
        if value is None:
            wrong.append(seats.LABELS[name])
        else:
            out[name] = seats.stored(name, value)
    return out, wrong


@bp.route("/admin/seats", methods=["GET", "POST"])
@needs("settings.manage", kind="staff")
def settings():
    """The rules for every client that hasn't its own."""
    now = seats.rules(g.db)
    if request.method == "POST":
        typed, wrong = _typed()
        if wrong or None in typed.values():
            abort(400)
        changed = [n for n, raw in typed.items() if raw != seats.stored(n, getattr(now, n))]
        with transaction(g.db):
            for name in changed:
                g.db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (seats.PREFIX + name, typed[name]),
                )
            if changed:
                audit(g.db, g.user["username"], "seats_rules_changed", None, _rules_words(changed, typed))
        flash("Saved. Months already recorded stay as they are." if changed else "Nothing changed.", "success")
        return redirect(url_for("seats.settings"))
    return render_template(
        "seats_rules.html",
        tenant=None,
        groups=GROUPS,
        options=OPTIONS,
        hints=HINTS,
        labels=seats.LABELS,
        values={n: seats.stored(n, getattr(now, n)) for n in seats.NAMES},
        in_words=seats.in_words(now),
        differing=client_overrides.differing(*client_settings.SEAT_KEYS),
        names_max=seats.NAMES_MAX,
        **_WORDS,
    )


def _rules_words(changed: list[str], typed: dict[str, str | None]) -> str:
    said = []
    for name in changed:
        value = None if typed[name] is None else seats.parse(name, typed[name])
        said.append(f"{seats.LABELS[name]}: {'same as all clients' if value is None else seats.words(name, value)}")
    return "; ".join(said)


@bp.route("/tenants/<int:tenant_id>/seats/rules", methods=["GET", "POST"])
@needs("billing.view", "billing.manage", kind="staff")
def client_rules(tenant_id: int):
    """One client's own rules, each of them its own or the same as for all clients."""
    tenant = tenant_or_404(tenant_id)
    default = seats.rules(g.db)
    own = client_settings.own(g.db, tenant_id, client_settings.SEAT_KEYS)
    if request.method == "POST":
        typed, wrong = _typed()
        if wrong:
            abort(400)
        changed = [n for n, raw in typed.items() if raw != own.get(seats.PREFIX + n)]
        with transaction(g.db):
            for name in changed:
                if typed[name] is None:
                    client_settings.clear(g.db, tenant_id, seats.PREFIX + name)
                else:
                    client_settings.save(g.db, tenant_id, seats.PREFIX + name, typed[name], g.user["username"])
            if changed:
                audit(g.db, g.user["username"], "seats_rules_changed", tenant_id, _rules_words(changed, typed))
        said = f"Saved for {tenant['name']} only. Months already recorded stay as they are."
        flash(said if changed else "Nothing changed.", "success")
        return _back(tenant_id, "rules")
    return render_template(
        "seats_rules.html",
        tenant=tenant,
        groups=GROUPS,
        options=OPTIONS,
        hints=HINTS,
        labels=seats.LABELS,
        values={n: own.get(seats.PREFIX + n, SAME) for n in seats.NAMES},
        defaults={n: seats.words(n, getattr(default, n)) for n in seats.NAMES},
        in_words=seats.in_words(seats.rules(g.db, tenant_id)),
        differing=[],
        names_max=seats.NAMES_MAX,
        **_WORDS,
    )


@bp.get("/bills")
@bp.get("/bills/<path:rest>")
@needs(kind="staff")
def bills_page(rest: str = ""):
    """Where distributors' bills were until 2.32, for a bookmark."""
    said = "The distributors' bills page has gone."
    if bills.any_saved(g.db):
        said += " An Administrator can download the bills saved here from Data retention."
    flash(said, "info")
    return redirect(url_for("seats.index") if can_open("seats.index") else home_url(g.user))
