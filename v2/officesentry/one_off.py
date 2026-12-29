"""One report, emailed once: with the filters and columns somebody has on the page, to a client's contacts or the team.

Two steps, so nobody sends what they haven't seen. ``make`` builds the files and keeps them with who it's for and the
note (``report_drafts``); the page shows the email and those files; ``send`` sends exactly them. ``seen`` stands for
all of it, who it goes to included, and the page gives it back with Send now: when anything has changed since, such as
a contact removed or an account disabled, the page is shown again instead (as a scheduled email's preview does).

* It holds what a scheduled email of the same view would: ``data_reports.to_send`` leaves out what's never emailed, and
  the report is one, not the others shown on its page. A view of who or what changed isn't emailed either.
* A list of findings that goes to the client leaves out the checks left out of their copy of the month, as every
  other list they get does. The page names them.
* What went to a client's contact is kept in its report history. A copy for the team only is in the delivery history,
  and isn't kept with the client's reports, which the client can open.
* It's never a client's first report (``first_reports``), and doesn't count as one.

A draft holds a client's data, so it's deleted once it's sent, and after a day whatever happened (``prune``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from . import client_portal, delivery, issued, mail_access, mailer, once, store
from .checks import RULES
from .mailer import Email, MailError
from .report_access import sent_report_capabilities, view_kind
from .reports import answers, borrowed, branding, data_reports, findings_report, pdf_choice, views
from .snapshot import TenantSnapshot
from .text import plural
from .times import ISO

log = logging.getLogger(__name__)

KEPT = timedelta(days=1)
FORMATS = {"pdf": "PDF", "xlsx": "Excel", "both": "PDF and Excel"}
SUBJECT_MAX, MESSAGE_MAX = 200, 1000
# Not a real schedule: nobody can have been kept on an email that didn't exist, so no such choice counts here.
_NEW_EMAIL = mail_access.About(schedule_id=0)


class Refused(ValueError):
    """Why this can't be emailed, for the person who asked."""


@dataclass
class About:
    """What a draft's files hold, for the page and the email."""

    title: str
    description: str = ""
    as_it_was: str = ""  # the past day it shows, in words
    filtered: list[str] = field(default_factory=list)
    tables: list[tuple[str, int]] = field(default_factory=list)  # (title, rows)
    people: int = 0  # accounts and addresses named in it
    names: list[str] = field(default_factory=list)  # the first few
    cut: bool = False  # the PDF hasn't room for every row
    left_out: list[str] = field(default_factory=list)  # titles of the checks the client's copy leaves out

    @property
    def rows(self) -> int:
        return sum(n for _, n in self.tables)


@dataclass
class Draft:
    row: dict
    tenant: dict
    about: About
    files: list[tuple[str, str, bytes]]
    email: Email
    left: list[mail_access.LeftOut]
    to_client: bool  # somebody at the client gets it
    out_since: list[str] = field(default_factory=list)  # checks left out of the client's copy since it was made

    @property
    def id(self) -> int:
        return self.row["id"]

    @property
    def seen(self) -> str:
        """Stands for everything the page shows. A different one means it isn't what was looked at."""
        e = self.email
        digest = hashlib.sha256(json.dumps([e.to, e.bcc, e.subject, e.text, e.html]).encode())
        for name, _kind, data in self.files:
            digest.update(f"\0{name}\0".encode() + hashlib.sha256(data).digest())
        return digest.hexdigest()

    @property
    def stopped(self) -> bool:
        """Whether somebody pressed Send and nothing says how it went."""
        return self.row["sending_at"] is not None


def capabilities(conn, key: str, others=()) -> set[str]:
    """What sending the report ``key``, or getting it as a member of staff, needs on its client. ``others`` are the
    reports it has columns from (``views.View.reports``)."""
    return sent_report_capabilities(conn, view_kind(key, others))


def _others(row) -> list[str]:
    """The reports a draft has columns from."""
    return views.View.parse(row["query"]).reports


def exists(key: str) -> bool:
    return delivery.can_schedule_view(key)


def title_of(key: str) -> str:
    return delivery.view_report_title(key)


def usual_subject(tenant, key: str) -> str:
    return f"{tenant['name']}: {title_of(key)}"


def formats() -> dict[str, str]:
    """The formats there are here: a PDF needs WeasyPrint."""
    return FORMATS if delivery.export.pdf_available() else {"xlsx": FORMATS["xlsx"]}


# -- Making one ------------------------------------------------------------------------------------------


def contacts_for(conn, tenant_id: int, ids) -> list:
    """Those of ``ids`` who are contacts of this client or the team, clients first."""
    wanted = set(ids)
    return [c for c in (*delivery.tenant_contacts(conn, tenant_id), *delivery.team_contacts(conn)) if c["id"] in wanted]


def who_gets(conn, tenant, key: str, contacts, others=()) -> tuple[list, list[mail_access.LeftOut]]:
    """The people it goes to now, and those who may no longer get it (``mail_access``)."""
    asked = frozenset(capabilities(conn, key, others))
    needs = mail_access.Needs({tenant["id"]: asked}, {tenant["id"]: tenant["name"]})
    return mail_access.sort_out(conn, contacts, needs, _NEW_EMAIL)


def _left_out(conn, app, tenant) -> frozenset[str]:
    """The checks left out of the client's copy of this month."""
    from . import month_end  # imports delivery

    period = month_end.current_period(delivery._cfg(app).timezone)
    month = month_end.report_context(conn, tenant["id"], period, staff=False, approved_only=True)["month_end"]
    return frozenset(month_end.checks_left_out(month["hidden"]))


def _report(conn, app, tenant, key: str, view: views.View, on, to_client: bool, now: datetime):
    """The report as it's sent, with the view applied, and the titles of the checks left out of it."""
    if key in findings_report.TITLES:
        resolved = key == findings_report.RESOLVED_KEY
        without = _left_out(conn, app, tenant) if to_client else frozenset()
        named = _check_titles(conn, tenant["id"], without, resolved)
        return views.apply(
            findings_report.build(conn, tenant, resolved=resolved, now=now, without=without), view
        ), named
    report = answers.build(conn, tenant, key, now, as_of=on.as_of if on else None)
    if report.unavailable:
        raise Refused(f"There's nothing to send: {report.unavailable}")
    lender = borrowed.for_email(conn, tenant, now, as_of=on.as_of if on else None)
    return views.apply(lender.add(data_reports.to_send(report), view), view), []


def _check_titles(conn, tenant_id: int, without, resolved: bool) -> list[str]:
    """The titles of these checks that have a finding the list would have shown."""
    has = {
        r["rule_key"]
        for r in conn.execute(
            "SELECT DISTINCT rule_key FROM findings WHERE tenant_id = ?"
            f" AND resolved_at IS {'NOT NULL' if resolved else 'NULL'}",
            (tenant_id,),
        )
    }
    return sorted(r.problem for r in RULES if r.key in without and r.key in has)


_ADDRESS = re.compile(r"[^\s@,;()<>\"']+@[^\s@,;()<>\"']+\.[^\s@,;()<>\"']+")
_BETWEEN = re.compile(r"[,;\n()]| and ")


def _named(conn, tenant, report) -> tuple[int, list[str]]:
    """How many of the client's accounts, and other people's addresses, the report's figures and rows name, and the
    first few."""
    known: dict[str, str] = {}
    for u in TenantSnapshot(conn, tenant).objects("users", "user") or ():
        name = str(u.get("displayName") or u.get("userPrincipalName") or "").strip()
        for said in (u.get("displayName"), u.get("userPrincipalName"), u.get("mail")):
            if said and str(said).strip():
                known.setdefault(str(said).strip().casefold(), name)
    found: dict[str, str] = {}

    def look(value) -> None:
        for one in value if isinstance(value, (list, tuple)) else (value,):
            text = str(one)
            for part in (text, *_BETWEEN.split(text)):
                if name := known.get(part.strip().casefold()):
                    found.setdefault(name.casefold(), name)
            for address in _ADDRESS.findall(text):
                name = known.get(address.casefold(), address)
                found.setdefault(name.casefold(), name)

    for figure in (*report.tiles, *report.highlights):
        look(figure.value)
        look(figure.foot)
    for section in report.sections:
        for row in section.rows:
            for value in row:
                look(value)
    return len(found), list(found.values())[:3]


def make(
    app,
    conn,
    tenant,
    *,
    key: str,
    view: views.View,
    on=None,
    contact_ids,
    fmt: str,
    subject: str,
    message: str,
    user,
    pdf: str = "",
) -> int:
    """Build the report's files and keep them, ready to look at. Returns the draft's id, or raises ``Refused``."""
    from .web.printing import cap_rows  # the web package imports delivery

    if refused := delivery.not_sending_to(tenant):
        raise Refused(refused)
    if view.asks_about_rows:
        raise Refused(NOT_EMAILED)
    contacts = contacts_for(conn, tenant["id"], contact_ids)
    if not contacts:
        raise Refused("Choose who to send it to.")
    if len(contacts) > mailer.MAX_RECIPIENTS:
        raise Refused(f"One email goes to at most {mailer.MAX_RECIPIENTS} people.")
    now = datetime.now(UTC)
    to_client = any(c["tenant_id"] is not None for c in contacts)
    past = on if on is not None and on.on else None
    report, left_out = _report(conn, app, tenant, key, view, past, to_client, now)
    people, names = _named(conn, tenant, report)
    fmt = fmt if fmt in formats() else next(iter(formats()))
    stem = delivery.tables.filename(key, tenant["name"], on=past.on if past else now.date())
    capped = cap_rows(report)
    files = []
    if fmt in ("pdf", "both"):
        page = delivery._pdf(
            app,
            conn,
            "reports/detail.html",
            pdf_choice.parse(pdf),
            links=not to_client,
            no_sheet=fmt == "pdf",
            report=capped,
            **({"day": past} if past else {}),
        )
        files.append((f"{stem}.pdf", "application/pdf", page))
    if fmt in ("xlsx", "both"):
        files.append((f"{stem}.xlsx", delivery.XLSX, data_reports.to_xlsx(report, brand=branding.load(conn))))
    about = About(
        title=report.title,
        description=report.description,
        as_it_was=past.label if past else "",
        filtered=list(report.filtered),
        tables=[(s.title, len(s.rows)) for s in report.sections],
        people=people,
        names=names,
        cut=fmt == "pdf" and any(s.cut for s in capped.sections),
        left_out=left_out,
    )
    subject = " ".join(subject.split())[:SUBJECT_MAX] or usual_subject(tenant, key)
    with store.atomic(conn):
        prune(conn, now)
        draft_id = conn.execute(
            "INSERT INTO report_drafts (tenant_id, report_key, query, on_day, format, pdf, contacts, subject, message,"
            " about, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant["id"],
                key,
                view.query(),
                past.on.isoformat() if past else None,
                fmt,
                pdf,
                json.dumps([c["id"] for c in contacts]),
                subject,
                message.strip()[:MESSAGE_MAX],
                json.dumps(asdict(about)),
                user,
                now.strftime(ISO),
            ),
        ).lastrowid
        conn.executemany(
            "INSERT INTO report_draft_files (draft_id, n, filename, content_type, data) VALUES (?, ?, ?, ?, ?)",
            [(draft_id, n, *f) for n, f in enumerate(files)],
        )
    return draft_id


NOT_YOURS = "It has a column from a report you can't open. Take that column out first."
NOT_EMAILED = (
    "This is filtered on who each row is about or on what changed, which can come from other reports, so it isn't"
    " emailed. Take that filter off, or download it."
)


def prune(conn, now: datetime | None = None) -> None:
    conn.execute("DELETE FROM report_drafts WHERE created_at < ?", (((now or datetime.now(UTC)) - KEPT).strftime(ISO),))


# -- Looking at it, and sending it -----------------------------------------------------------------------


def row_of(conn, tenant_id: int, draft_id: int):
    """The draft's row, only if it's this client's and less than a day old."""
    return conn.execute(
        "SELECT * FROM report_drafts WHERE id = ? AND tenant_id = ? AND created_at >= ?",
        (draft_id, tenant_id, (datetime.now(UTC) - KEPT).strftime(ISO)),
    ).fetchone()


def load(app, conn, tenant, draft_id: int) -> Draft | None:
    """The email as it would go now: what was made, to those of the people chosen who may still get it."""
    row = row_of(conn, tenant["id"], draft_id)
    if row is None:
        return None
    raw = json.loads(row["about"])
    about = About(**{**raw, "tables": [tuple(t) for t in raw["tables"]]})
    contacts, left = who_gets(
        conn, tenant, row["report_key"], contacts_for(conn, tenant["id"], json.loads(row["contacts"])), _others(row)
    )
    files = [
        (f["filename"], f["content_type"], bytes(f["data"]))
        for f in conn.execute("SELECT * FROM report_draft_files WHERE draft_id = ? ORDER BY n", (row["id"],))
    ]
    to, bcc = delivery.split_recipients(contacts)
    look, inline = delivery.email_brand(conn)
    words = {
        "subject": row["subject"],
        "message": row["message"],
        "tenant": tenant,
        "about": about,
        "files": [name for name, _, _ in files],
        **look,
    }
    html = delivery.render(app, "emails/one_report.html", **words)
    email = Email(
        to=to, bcc=bcc, subject=row["subject"], text=_text(**words), html=html, attachments=files, inline=inline
    )
    to_client = any(c["tenant_id"] is not None for c in contacts)
    out_since = _out_since(conn, app, tenant, row["report_key"], about) if to_client else []
    return Draft(dict(row), dict(tenant), about, files, email, left, to_client, out_since)


def _out_since(conn, app, tenant, key: str, about: About) -> list[str]:
    """The titles of the checks the client's copy leaves out now and didn't when the files were made."""
    if key not in findings_report.TITLES:
        return []
    titles = _check_titles(conn, tenant["id"], _left_out(conn, app, tenant), key == findings_report.RESOLVED_KEY)
    # A draft made before 2.23 kept each check by its good name.
    kept = {*about.left_out, *(r.problem for r in RULES if r.title in about.left_out)}
    return [t for t in titles if t not in kept]


def _text(*, message: str, tenant, about: About, files: list[str], msp_name: str, **_) -> str:
    lines = [f"{tenant['name']}: {about.title}", ""]
    if message:
        lines += [message, ""]
    if about.as_it_was:
        lines += [f"As it was on {about.as_it_was}.", ""]
    if about.filtered:
        lines += ["Only part of the report:", *(f"  {f}" for f in about.filtered), ""]
    lines += [f"  {title}: {plural(n, 'row')}" for title, n in about.tables]
    lines += ["", "Attached:", *(f"  {name}" for name in files), "", f"Sent by {msp_name} with Office Sentry."]
    return "\n".join(lines)


def too_big(conn, draft: Draft) -> bool:
    """Whether Microsoft 365 would refuse it for its size."""
    size = sum(len(data) for _, _, data in (*draft.email.attachments, *draft.email.inline))
    return mailer.transport(mailer.mail_settings(conn)) == "graph" and size > mailer.GRAPH_MAX_ATTACHMENT_BYTES


def unusual(conn, draft: Draft) -> bool:
    """Whether the client's people don't see this report in their portal, or one it has a column from."""
    portal, key = client_portal.for_tenant(conn, draft.tenant["id"]), draft.row["report_key"]
    if key in findings_report.TITLES:
        return not portal.shows_page("findings")
    return not all(portal.shows_report(k) for k in (key, *_others(draft.row)))


OUT_SINCE = "A check has been left out of the client's copy since this was made. Press Change, then look at it again."
BEING_SENT = "It's being sent now. Look in the email history in a minute."


def send(app, conn, vault, draft: Draft, user: str) -> str | None:
    """Send the draft as it was looked at. Returns why it didn't go, or None. Sent, its draft is gone; otherwise it
    stays, to try again."""
    now = datetime.now(UTC)
    if refused := delivery.not_sending_to(draft.tenant):
        return refused
    if draft.out_since:
        return OUT_SINCE
    claimed = conn.execute(
        "UPDATE report_drafts SET sending_at = ?, error = NULL WHERE id = ? AND (sending_at IS NULL OR sending_at < ?)",
        (now.strftime(ISO), draft.id, (now - once.UNDER_WAY).strftime(ISO)),
    ).rowcount
    if not claimed:
        return BEING_SENT

    def build() -> delivery.Built:
        if not draft.email.to:
            raise MailError(mail_access.nobody_left(draft.left) if draft.left else "Nobody is left to send it to.")
        return delivery.Built(draft.email, [name for name, _, _ in draft.files])

    out = delivery._attempt(conn, vault, build, "report", tenant_id=draft.tenant["id"])

    def write() -> None:
        delivery.record(
            conn,
            kind="report",
            email=draft.email,
            subject=draft.email.subject,
            error=out.error,
            transport=out.transport,
            trigger="manual",
            user=user,
            tenant_id=draft.tenant["id"],
            left=draft.left,
        )
        if out.error is not None:
            conn.execute("UPDATE report_drafts SET sending_at = NULL, error = ? WHERE id = ?", (out.error, draft.id))
            return
        if draft.to_client:
            _keep(conn, draft, user)
        conn.execute("DELETE FROM report_drafts WHERE id = ?", (draft.id,))

    delivery._recorded(conn, write)
    return out.error


def _keep(conn, draft: Draft, user: str) -> None:
    """The client's copy, in its report history. Never fails the send."""
    title = draft.about.title + (" (filtered)" if draft.about.filtered else "")
    try:
        issued.archive(
            conn,
            draft.tenant["id"],
            [issued.IssuedFile(view_kind(draft.row["report_key"], _others(draft.row)), title, *f) for f in draft.files],
            period=None,
            trigger="manual",
            user=user,
            to=draft.email.to,
            bcc=draft.email.bcc,
        )
    except Exception:
        log.exception("Keeping a copy of the report sent to tenant %s failed", draft.tenant["id"])
