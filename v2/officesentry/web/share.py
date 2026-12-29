"""Links for auditors and insurers: one evidence pack, opened without an account (``share_links.py``).

Staff make and revoke links on the client's Share page (``/tenants/<id>/evidence/<scheme>/share``), and an admin turns
the feature on and sees every link in Settings, Auditor links. The auditor's side is two routes under
``bearer.LINK_PATH``: the pack's page and its downloads, which open on a secret in the address:

* The secret says which client, scheme and files; nothing else in the address does.
* They never read or set the session cookie, so everyone gets the same page (``bearer.ignores_session``).
* The page was drawn once, when somebody shared it, and the files are the ones kept then. Nothing is built here.
* Every open asks again whether the link still works: not expired or revoked, the feature on, the client here and
  not archived, and the person who made it still able to download this client's evidence. Anything else, malformed
  and unknown links included, is one page saying the link doesn't work, so a guess learns nothing.
* Opens are counted in the activity log, and an address that keeps opening links that don't work is told to wait
  (429). Links that work still open there. What it tried is never stored.
"""

from __future__ import annotations

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import client_portal, client_settings, company_words, reach, roles, share_links
from ..db import audit_counted
from ..issued import IssuedFile
from ..reports import branding, export, scheme_export, schemes, tables
from ..reports.docx_writer import MIMETYPE as DOCX
from . import bearer, client_overrides
from .access import can_see_tenant, needs, tenant_or_404
from .confirm import confirm_first
from .current import app_config
from .evidence import scheme_or_404
from .printing import MIMETYPES, pdf_response

bp = Blueprint("share", __name__)

NEEDS = ("reports.security", "export")  # what making a link takes, and what its maker must still hold
# The downloads, in the order the page offers them.
FORMATS = {"pdf": "PDF", "docx": "Word", "xlsx": "XLSX", "csv": "CSV", "txt": "Text"}


# -- Making and revoking them (staff) -----------------------------------------------------------------------


def _available(tenant_id: int | None = None) -> bool:
    """Whether links can be made here at all (for this client): never on the public demo."""
    if g.get("public_demo"):
        return False
    return share_links.enabled(g.db) if tenant_id is None else share_links.allowed(g.db, tenant_id)


def _files(r: schemes.SchemeResult) -> dict[str, IssuedFile]:
    """The pack's downloads as they are now, by extension. No PDF where the server can't make one (WeasyPrint)."""
    brand = branding.load(g.db)
    stem = f"evidence-{tables.slug(r.tenant['name'])}-{r.scheme.key}"
    table = tables.Table(r.scheme.title, scheme_export.columns(r), scheme_export.rows(r))
    built: dict[str, tuple[str, bytes]] = {
        "docx": (DOCX, scheme_export.to_docx(r, brand.display_name)),
        "xlsx": (MIMETYPES["xlsx"], scheme_export.to_xlsx(r, brand=brand)),
        "csv": ("text/csv; charset=utf-8", tables.to_csv(table)),
        "txt": ("text/plain; charset=utf-8", scheme_export.to_text(r, brand.display_name).encode("utf-8")),
    }
    if export.pdf_available():
        pdf = pdf_response("reports/scheme_pack.html", stem, r=r, V=schemes, no_letter=True)
        built["pdf"] = (MIMETYPES["pdf"], pdf.get_data())
    return {
        ext: IssuedFile(
            f"{share_links.ISSUED_KIND}{r.scheme.key}",
            f"{r.scheme.title} evidence",
            f"{stem}.{ext}",
            *built[ext],
        )
        for ext in FORMATS
        if ext in built
    }


def _page(r: schemes.SchemeResult, name: str, expires_at: str, files) -> str:
    """The page the link opens, drawn once. Its downloads are relative addresses, so the secret isn't in it, and
    ``look`` is empty so it doesn't take on the colours of whoever shared it."""
    with company_words.for_outside():
        return render_template(
            "reports/scheme_pack.html",
            r=r,
            V=schemes,
            pdf=False,
            print_view=False,
            css_href=url_for("static", filename="report.css"),
            look=None,
            shared={
                "name": name,
                "expires_at": expires_at,
                "files": [(f"pack.{ext}", label) for ext, label in FORMATS.items() if ext in files],
            },
        )


def _still_allowed(link: share_links.Link) -> bool:
    """Whether the person who made the link could make it now: their account works, is staff, sees this client and
    holds ``NEEDS`` on it."""
    if link.created_by_id is None:
        return False
    user = g.db.execute("SELECT * FROM users WHERE id = ?", (link.created_by_id,)).fetchone()
    if user is None or user["disabled"]:
        return False
    a = roles.access_for(g.db, user)
    return a.is_staff and can_see_tenant(g.db, user, link.tenant_id) and a.can_all(NEEDS, link.tenant_id)


def _listed(links) -> list[dict]:
    """Links for a list, with ``stopped`` for one that looks active but whose maker lost access."""
    return [
        {
            "link": link,
            "state": link.state(),
            "stopped": link.active and not _still_allowed(link),
            "left_out": link.active and share_links.left_out(g.db, link.tenant_id),
        }
        for link in links
    ]


def _staff_page(tenant, scheme: schemes.Scheme, made: str | None = None):
    return render_template(
        "share_link.html",
        tenant=tenant,
        scheme=scheme,
        links=_listed(share_links.for_tenant(g.db, tenant["id"])),
        days=share_links.DAYS,
        default_days=share_links.DEFAULT_DAYS,
        newest=max((link.id for link in share_links.for_tenant(g.db, tenant["id"])), default=0),
        name_max=share_links.NAME_MAX,
        made=made,
        reach=reach.of(g.db, app_config()),
        left_out=schemes.left_out_for(scheme, client_portal.checks_held_back(g.db, tenant["id"])),
    )


def _sent_again(tenant_id: int, scheme: str, name: str) -> bool:
    """Whether this form already made its link: the page with the link was refreshed, which sends the form once
    more. The form says which of the client's links was the newest when it was drawn (``newest``), so making a
    second link for the same person on purpose, from a fresh form, still works."""
    newest = request.form.get("newest", type=int)
    return newest is not None and any(
        link.id > newest and link.created_by_id == g.user["id"] and (link.scheme, link.name) == (scheme, name)
        for link in share_links.for_tenant(g.db, tenant_id)
    )


@bp.get("/tenants/<int:tenant_id>/evidence/<scheme>/share")
@needs(*NEEDS, kind="staff")
def manage(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    found = scheme_or_404(scheme)
    if not _available(t["id"]):
        abort(404)
    return _staff_page(t, found)


@bp.post("/tenants/<int:tenant_id>/evidence/<scheme>/share")
@needs(*NEEDS, kind="staff")
@confirm_first("make a link that opens without signing in")
def create(tenant_id: int, scheme: str):
    t = tenant_or_404(tenant_id)
    found = scheme_or_404(scheme)
    if not _available(t["id"]):
        abort(404)
    if t["archived_at"]:
        flash(f"{t['name']} is archived. Restore it before sharing its evidence.", "error")
        return redirect(url_for(".manage", tenant_id=t["id"], scheme=found.key))
    try:
        name, expires_at = share_links.check(
            g.db, t["id"], request.form.get("name"), request.form.get("days", type=int)
        )
        if _sent_again(t["id"], found.key, name):
            flash(
                f"You've already made this link for {name}, and it's only shown once. If you didn't copy it, revoke"
                " it below and make another.",
                "error",
            )
            return redirect(url_for(".manage", tenant_id=t["id"], scheme=found.key))
        r = schemes.assess(g.db, t, found.key)
        files = _files(r)
        _, secret = share_links.create(
            g.db, g.user, t["id"], found.key, found.title, name, expires_at, _page(r, name, expires_at, files), files
        )
    except share_links.ShareError as exc:
        flash(str(exc), "error")
        return redirect(url_for(".manage", tenant_id=t["id"], scheme=found.key))
    # Shown in this answer only: never in the session, a redirect or a flash message.
    base = current_app.extensions["officesentry.config"].base_url.rstrip("/")
    return _staff_page(t, found, made=base + url_for(".pack", secret=secret))


@bp.post("/tenants/<int:tenant_id>/evidence-links/<int:link_id>/revoke")
@needs(*NEEDS, kind="staff")
def revoke(tenant_id: int, link_id: int):
    t = tenant_or_404(tenant_id)
    if g.public_demo:
        abort(404)
    link = share_links.revoke(g.db, t["id"], link_id, g.user["username"])
    if link is None:
        abort(404)
    flash(f"The link for {link.name} no longer works.", "success")
    if request.form.get("from") == "settings":
        return redirect(url_for(".settings"))
    # Revoking still works while links are switched off, but the Share page doesn't open then.
    if not _available(t["id"]) or link.scheme not in schemes.SCHEMES:
        return redirect(url_for("reports.evidence_pack", tenant_id=t["id"]))
    return redirect(url_for(".manage", tenant_id=t["id"], scheme=link.scheme))


# -- Turning them on (admins) -------------------------------------------------------------------------------


@bp.get("/admin/auditor-links")
@needs("settings.manage", kind="admin")
def settings():
    if g.public_demo:
        abort(404)
    clients = {row["id"]: row["name"] for row in g.db.execute("SELECT id, name FROM tenants")}
    return render_template(
        "share_settings.html",
        enabled=share_links.enabled(g.db),
        links=_listed(share_links.everyone(g.db)),
        clients=clients,
        max_days=share_links.MAX_DAYS,
        differing=client_overrides.differing(client_settings.SHARE_KEY),
    )


@bp.post("/admin/auditor-links")
@needs("settings.manage", kind="admin")
@confirm_first("turn links for auditors on", when=lambda: request.form.get("enabled") == "on")
def switch():
    if g.public_demo:
        abort(404)
    choice = request.form.get("enabled")
    if choice not in ("on", "off"):
        abort(400)
    if share_links.switch(g.db, choice == "on", g.user["username"]):
        flash(
            "Links for auditors are on." if choice == "on" else "Links for auditors are off. None work now.", "success"
        )
    return redirect(url_for(".settings"))


# -- What the auditor opens (no sign-in) --------------------------------------------------------------------


def closed(code: int, headers: dict | None = None):
    """The one page for a link that doesn't open, whatever the reason; 429 and errors only say to try later."""
    return render_template("share_closed.html", code=code), code, headers or {}


def _open(raw: str, what: str) -> share_links.Link:
    """The link this address opens now, counted, or the closed page."""
    if not _available():
        abort(404)
    ip = bearer.address()
    link = share_links.find(g.db, raw)
    if link is None or share_links.left_out(g.db, link.tenant_id) or not _still_allowed(link):
        # Only a link that doesn't work is refused: behind a proxy the portal isn't told about, every auditor has
        # the same address, and one person's old link mustn't shut the others out.
        if (wait := share_links.refused_for(g.db, ip)) is not None:
            abort(Response(*closed(429, {"Retry-After": str(wait)})))
        share_links.note_refusal(g.db, ip)
        audit_counted(g.db, "share_link_refused", ip)
        abort(404)
    share_links.count_open(g.db, link, ip, what)
    return link


@bp.get(f"{bearer.LINK_PATH}<secret>/")
def pack(secret: str):
    return Response(share_links.page(g.db, _open(secret, "the page")), mimetype="text/html")


@bp.get(f"{bearer.LINK_PATH}<secret>/pack.<ext>")
def download(secret: str, ext: str):
    link = _open(secret, ext if ext in FORMATS else "a file it doesn't have")
    f = share_links.file(g.db, link, ext)
    if f is None:
        abort(404)
    return Response(
        bytes(f["data"]),
        content_type=f["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{f["filename"]}"'},
    )
