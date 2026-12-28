"""Evidence packs by scheme: one client judged against Cyber Essentials, a framework or a form, with downloads.

The client's Evidence page (``reports.evidence_pack``) lists every scheme with its verdict; each scheme has
its own page here, with the controls, the fixes, the form's answers to paste, and a comparison with an earlier
day (``?since=``). Saved answers post to ``reports.evidence_answer`` with the scheme to come back to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from flask import Blueprint, Response, abort, g, render_template, request

from .. import client_portal, share_links
from ..db import audit
from ..reports import (
    branding,
    evidence_answers,
    questionnaires,
    scheme_export,
    schemes,
    schemes_cis,  # noqa: F401  (registers the schemes)
    schemes_cyber_essentials,  # noqa: F401
    schemes_essential_eight,  # noqa: F401
    schemes_forms,  # noqa: F401
    schemes_hipaa,  # noqa: F401
    schemes_iasme,  # noqa: F401
    schemes_iso27001,  # noqa: F401
    schemes_microsoft_baseline,  # noqa: F401
    schemes_nist_csf,  # noqa: F401
    schemes_soc2,  # noqa: F401
    schemes_uk_gdpr,  # noqa: F401
    tables,
)
from ..reports.docx_writer import MIMETYPE as DOCX
from .access import can, can_open, is_staff, needs, opens_on, tenant_or_404
from .printing import MIMETYPES, pdf_response
from .standard_answers import manages_answers

bp = Blueprint("evidence", __name__)

SINCE = {"1m": ("last month", 30), "3m": ("3 months ago", 91), "12m": ("a year ago", 365)}


def scheme_or_404(key: str) -> schemes.Scheme:
    if key not in schemes.SCHEMES:
        abort(404)
    return schemes.SCHEMES[key]


def since_day(raw: str | None, now: datetime | None = None) -> datetime | None:
    """``?since=1m|3m|12m`` or a day (``2025-10-01``), as the end of that UTC day; None for nothing."""
    if not raw:
        return None
    now = now or datetime.now(UTC)
    if raw in SINCE:
        return (now - timedelta(days=SINCE[raw][1])).replace(hour=23, minute=59, second=59, microsecond=0)
    try:
        day = date.fromisoformat(raw[:10])
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=UTC)


def held_back(tenant) -> frozenset[str]:
    """The checks a pack leaves out for whoever is reading: for a client's own people, those whose report nobody
    picked for them."""
    return frozenset() if is_staff() else client_portal.checks_held_back(g.db, tenant["id"])


def _result(tenant, key: str) -> schemes.SchemeResult:
    scheme_or_404(key)
    since = since_day(request.args.get("since"))
    return schemes.assess(g.db, tenant, key, since=since, held_back=held_back(tenant), opens=opens_on(tenant["id"]))


@dataclass
class IndexEntry:
    """One section of a pack in the index at its top: how far it is, and what's left in it."""

    anchor: str
    title: str
    done: int
    total: int
    word: str  # what done counts: "pass" or "answered"
    left: list[tuple[str, str]] = field(default_factory=list)  # (tone, "2 to fix"), worst first


def _left(*counts: tuple[str, int, str]) -> list[tuple[str, str]]:
    return [(tone, f"{n} {words}") for tone, n, words in counts if n]


def index(r: schemes.SchemeResult) -> list[tuple[str, list[IndexEntry]]]:
    """A pack's sections with their counts: the controls by theme, then the form's parts. A pack runs to tens of
    screens on a phone, so its page opens with this and every section links back to it."""
    controls = []
    for t in r.themes:
        n = t.counts
        left = _left(
            ("bad", n[schemes.FAIL], "not met" if r.scheme.unread else "to fix"),
            ("warn", n[schemes.PARTLY], "partly met" if r.scheme.unread else "to review"),
            ("accent", n[schemes.MANUAL], "for your evidence"),
            ("", n[schemes.UNKNOWN], r.scheme.say(schemes.UNKNOWN).lower()),
        )
        word = "met" if r.scheme.unread else "pass"
        entry = IndexEntry(f"section-{t.theme.key}", t.theme.title, n[schemes.PASS], len(t.controls), word, left)
        controls.append(entry)
    answers = []
    for part, rows in r.sheet.parts if r.sheet else ():
        states = [row.state for row in rows]
        waiting = states.count(questionnaires.INPUT)
        attention = states.count(questionnaires.PARTLY) + states.count(questionnaires.NO)
        left = _left(("accent", waiting, "for your input"), ("warn", attention, "Partly or No"))
        entry = IndexEntry(f"part-{tables.slug(part)}", part, len(rows) - waiting, len(rows), "answered", left)
        answers.append(entry)
    return [
        (title, found)
        for title, found in ((f"{r.scheme.noun.capitalize()}s", controls), ("Answers for the form", answers))
        if found
    ]


def _name(tenant, key: str, ext: str) -> str:
    return f"evidence-{tables.slug(tenant['name'])}-{key}.{ext}"


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>")
@needs("reports.security")
def scheme_page(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    show = request.args.get("show") if request.args.get("show") in ("input", "attention") else ""
    since = request.args.get("since") if request.args.get("since") in SINCE else ""
    copy_all = questionnaires.to_text(r.sheet, branding.load(g.db).display_name) if r.sheet is not None else ""
    return render_template(
        "evidence_scheme.html",
        r=r,
        scheme=r.scheme,
        tenant=t,
        groups=schemes.grouped(),
        index=index(r),
        show=show,
        since=since,
        since_options=SINCE,
        copy_all=copy_all,
        answers=evidence_answers.ANSWERS,
        staff=can("findings.manage", t["id"]),
        sharing=share_links.allowed(g.db, t["id"])
        and not g.public_demo
        and can_open("share.manage", tenant_id=t["id"], scheme=scheme),
        max_note=evidence_answers.MAX_NOTE,
        managing=manages_answers() and can("findings.manage", t["id"]),
        V=schemes,
    )


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>.pdf")
@needs("reports.security", "export")
def scheme_pdf(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    resp = pdf_response("reports/scheme_pack.html", _name(t, scheme, "pdf")[:-4], r=r, V=schemes)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"evidence-{scheme}.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>.txt")
@needs("reports.security", "export")
def scheme_text(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"evidence-{scheme}.txt")
    return Response(
        scheme_export.to_text(r, branding.load(g.db).display_name),
        mimetype="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{_name(t, scheme, "txt")}"'},
    )


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>.docx")
@needs("reports.security", "export")
def scheme_docx(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"evidence-{scheme}.docx")
    return Response(
        scheme_export.to_docx(r, branding.load(g.db).display_name),
        mimetype=DOCX,
        headers={"Content-Disposition": f'attachment; filename="{_name(t, scheme, "docx")}"'},
    )


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>.xlsx")
@needs("reports.security", "export")
def scheme_xlsx(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"evidence-{scheme}.xlsx")
    return Response(
        scheme_export.to_xlsx(r, brand=branding.load(g.db)),
        mimetype=MIMETYPES["xlsx"],
        headers={"Content-Disposition": f'attachment; filename="{_name(t, scheme, "xlsx")}"'},
    )


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>.csv")
@needs("reports.security", "export")
def scheme_csv(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    r = _result(t, scheme)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"evidence-{scheme}.csv")
    table = tables.Table(r.scheme.title, scheme_export.columns(r), scheme_export.rows(r))
    return Response(
        tables.to_csv(table),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{_name(t, scheme, "csv")}"'},
    )
