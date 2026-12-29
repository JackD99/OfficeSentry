"""What the Download menus offer for a PDF, and what somebody chose (``reports/pdf_choice.py``).

The menu (``templates/_pdf_menu.html``) is a form that asks for the PDF's own address: a button for each style, and
two ticks for the covering letter and the legal wording. They start as the settings say for the client, or as this
person last left them. A client's people get what the settings say: the wording is the MSP's, not theirs to leave out.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from urllib.parse import parse_qsl, unquote, urlsplit

from flask import Blueprint, current_app, g, request, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.routing import RequestRedirect

from ..db import try_write
from ..reports import branding, pdf_choice, stationery, styles
from ..reports.pdf_choice import DETAILED, SUMMARY, Choice
from .access import can_open, is_staff

bp = Blueprint("pdf_choices", __name__)

# PDFs that come in every style: the monthly review, and anything drawn as a table report.
STYLED = {
    "reports.tenant_report_pdf",
    "reports.data_report_pdf",
    "reports.findings_download",
    "specific.report_pdf",
    "specific.everywhere_file",
    "across.rows_pdf",
    "across.one_app_download",
    "across.backups_download",
    "upcoming.download",
    "seats.download",
    "site_pages.site_pdf",
    "group_pages.group_pdf",
    "device_pages.device_pdf",
    "mailboxes.mailbox_pdf",
    "timeline.pdf",
    "people.everyone_pdf",
    "people.person_pdf",
    "across.tenant_changes_pdf",
    "across.changes_pdf",
    "across.rollup_pdf",
    "across.our_work_pdf",
}
# A client's documents with one design, which a letter and the wording can go with. Not forms and checklists.
ONE_DESIGN = {
    "designs.tenant_design_pdf",
    "evidence.scheme_pdf",
    "projects.pdf",
}
COVERED = {"reports.tenant_report_pdf", "evidence.scheme_pdf", "designs.tenant_design_pdf"}  # pdf_choice.COVERED


@dataclass(frozen=True)
class Menu:
    action: str
    hidden: list[tuple[str, str]]
    styled: bool
    looks: list[styles.Style]  # the Summary's other looks
    ticks: bool
    letter: bool = False
    legal: bool = False
    letter_ready: bool = True
    brand: branding.Brand | None = None  # whose colour the pictures of the looks are in
    set_up: str = ""  # where the letter is written, when it isn't and this person may


def _theirs() -> Choice:
    """The ticks this person last changed. The demo's visitors share an account, so nobody's there."""
    user = g.get("user")
    if user is None or g.get("public_demo") or not is_staff():
        return Choice()
    return pdf_choice.parse(user["pdf"])


def menu(href: str) -> Menu | None:
    """The PDF part of a Download menu for the PDF at ``href``, or None when it's a plain link."""
    parts = urlsplit(href)
    try:
        endpoint, values = current_app.url_map.bind("").match(unquote(parts.path), method="GET")
    except (HTTPException, RequestRedirect):
        return None
    if endpoint not in STYLED and endpoint not in ONE_DESIGN or values.get("ext", "pdf") != "pdf":
        return None
    tenant_id = values.get("tenant_id")
    own = stationery.load(g.db, tenant_id)
    hidden = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("as", "letter", "legal")]
    looks = [s for s in styles.LOOKS.values() if s.key != pdf_choice.look(own, SUMMARY)] if endpoint in STYLED else []
    brand = branding.load(g.db)
    ticks = is_staff() and tenant_id is not None
    if not ticks:
        return Menu(parts.path, hidden, endpoint in STYLED, looks, False, brand=brand) if endpoint in STYLED else None
    now, ready = _ticks(own, endpoint in COVERED), pdf_choice.has_letter(own)
    where = "" if ready else url_for("stationery.settings", _anchor="letter")
    return Menu(
        parts.path,
        [*hidden, ("chosen", "1")],
        endpoint in STYLED,
        looks,
        True,
        letter=ready and now.letter,
        legal=now.legal,
        letter_ready=ready,
        brand=brand,
        set_up=where if where and can_open(where) else "",
    )


def _ticks(own: stationery.Stationery, covered: bool) -> Choice:
    """How the two ticks start: as this person last left them, else as the settings say."""
    theirs = _theirs()
    letter = pdf_choice.usual_letter(own, covered) if theirs.letter is None else theirs.letter
    return Choice(
        letter=letter and pdf_choice.has_letter(own),
        legal=pdf_choice.usual_legal(own) if theirs.legal is None else theirs.legal,
    )


def asked(own: stationery.Stationery, covered: bool, one_client: bool) -> Choice:
    """What this request for a PDF asks for. A changed tick is kept for this person's next one."""
    args = request.args
    style = pdf_choice.known(args.get("as"))
    if not style and args.get("appendix") == "0":  # the review's two-page summary, as it was called
        style = SUMMARY
    style = style or (DETAILED if is_staff() else SUMMARY)
    if not is_staff() or not one_client:
        return Choice(style)
    now = _ticks(own, covered)
    if not args.get("chosen"):
        return replace(now, style=style)
    choice = Choice(style, letter="letter" in args and pdf_choice.has_letter(own), legal="legal" in args)
    _remember(choice, now, own, covered)
    return choice


def _remember(choice: Choice, now: Choice, own: stationery.Stationery, covered: bool) -> None:
    """Keep a tick that was changed. Changed back to what the settings say, it follows them again."""
    user = g.get("user")
    if user is None or g.get("public_demo"):
        return
    kept = _theirs()
    if choice.letter != now.letter:
        kept = replace(kept, letter=None if choice.letter == pdf_choice.usual_letter(own, covered) else choice.letter)
    if choice.legal != now.legal:
        kept = replace(kept, legal=None if choice.legal == pdf_choice.usual_legal(own) else choice.legal)
    if kept.dump() != (user["pdf"] or ""):
        try_write(g.db, "UPDATE users SET pdf = ? WHERE id = ?", (kept.dump(), user["id"]))


@bp.record_once
def _globals(state):
    state.app.jinja_env.globals.update(pdf_menu=menu, pdf_about=pdf_choice.ABOUT)
