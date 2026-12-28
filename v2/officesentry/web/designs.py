"""Report designs: the list, the editor (blocks dragged into place, settings in a side panel, a live preview
on a real tenant), and each tenant's copy of every design as a page and a PDF.

Designs belong to the MSP, not to a tenant, so staff manage them (admins and analysts: account managers
are analysts). Nothing here reads from Microsoft; a design is rendered from stored data like every other
report. The editor saves with fetch as JSON; ``designs.clean`` decides what is stored, whatever arrives.
"""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import month_end
from ..db import audit, transaction
from ..formatting import parse
from ..reports import branding, data_reports, design_versions, designs
from ..reports.export import pdf_available
from .access import can, hidden_reports, needs, report_capability, sees_behind, tenant_or_404, visible_tenants
from .filters import ago
from .first_report import not_ready
from .printing import pdf_response

bp = Blueprint("designs", __name__)
MAX_DOCUMENT_BYTES = 256 * 1024
# The preview is a report page framed by the editor: the portal's policy, except that it may be framed
# by the portal itself and runs no script at all.
PREVIEW_CSP = (
    "default-src 'self'; script-src 'none'; style-src 'self'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
)


def _design_or_404(design_id: int):
    row = designs.get(g.db, design_id)
    if row is None:
        abort(404)
    return row


def _tenants():
    """The tenants a design can be previewed on: every block reads the security review, so ones whose
    findings the person may open."""
    return [t for t in visible_tenants(g.db, g.user) if not t["archived_at"] and can("reports.security", t["id"])]


def _preview_tenant(tenants):
    """The tenant the editor previews on: ``?tenant=`` when it's one the person sees, else the first."""
    wanted = request.args.get("tenant", type=int)
    return next((t for t in tenants if t["id"] == wanted), tenants[0] if tenants else None)


def _opens(tenant):
    """Whether the person opens a detail report on this client, as ``designs.Context`` asks."""
    return lambda key: can(report_capability(key), tenant["id"])


def _report_context(tenant, row, *, preview: bool = False, period: str | None = None, client_copy=False) -> dict:
    """What ``reports/design.html`` needs, with the month's client-safe commentary and notes, less what the
    month-end review left out of this client's copy. Tables of detail reports the person can't open on this
    tenant are left out."""
    period = period or month_end.current_period(_cfg().timezone)
    me = month_end.report_context(g.db, tenant["id"], period, staff=False)["month_end"]
    return designs.context(
        g.db,
        tenant,
        row,
        brand=branding.load(g.db),
        month_end=me,
        preview=preview,
        client_copy=client_copy,
        opens=_opens(tenant),
        sees=sees_behind(),
    )


def _cfg():
    from flask import current_app

    return current_app.extensions["officesentry.config"]


def _slug(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "report"


# -- The MSP's designs ----------------------------------------------------------------------------------


@bp.get("/reporting/designs")
@needs("designs.manage")
def index():
    rows = designs.list_designs(g.db)
    folders, removed = designs.folders(rows), designs.removed(g.db)
    chosen = request.args.get("folder", "")
    in_removed = "removed" in request.args
    shown = removed if in_removed else [r for r in rows if chosen not in folders or r["folder"] == chosen]
    docs = {r["id"]: designs.document(r) for r in shown}
    return render_template(
        "designs.html",
        designs=shown,
        docs=docs,
        sketches={k: designs.sketch(d) for k, d in docs.items()},
        total=len(rows),
        folders=folders,
        chosen=chosen if chosen in folders else "",
        in_removed=in_removed,
        removed=len(removed),
        removed_days=designs.REMOVED_FOR.days,
        gone_on={r["id"]: (parse(r["removed_at"]) + designs.REMOVED_FOR).date() for r in shown if in_removed},
        used=designs.usage(g.db),
        apart=designs.apart(shown),
        tenants=_tenants(),
    )


@bp.get("/reporting/designs/new")
@needs("designs.manage")
def new():
    rows = designs.list_designs(g.db)
    return render_template(
        "design_new.html",
        starters=designs.STARTERS,
        sketches={k: designs.sketch(designs.clean(doc)) for k, (_l, _d, doc) in designs.STARTERS.items()},
        folders=designs.folders(rows),
    )


@bp.post("/reporting/designs")
@needs("designs.manage")
def create():
    name = request.form.get("name", "").strip()
    starter = request.form.get("starter", "blank")
    if starter not in designs.STARTERS:
        abort(400)
    label, description, doc = designs.STARTERS[starter]
    if not name:
        name = designs.free_name(g.db, label if starter != "blank" else "Untitled report")
    about, folder = description if starter != "blank" else "", request.form.get("folder", "")
    design_id = designs.create(g.db, name, g.user["username"], doc, about, folder)
    audit(g.db, g.user["username"], "report_design_created", None, f"{design_id}: {name}")
    return redirect(url_for("designs.edit", design_id=design_id))


@bp.get("/reporting/designs/<int:design_id>")
@needs("designs.manage")
def edit(design_id: int):
    row = _design_or_404(design_id)
    tenants = _tenants()
    tenant = _preview_tenant(tenants)
    return render_template(
        "design_editor.html",
        design=row,
        doc=designs.document(row),
        palette=designs.palette(hidden_reports()),
        tenants=tenants,
        tenant=tenant,
        pdf_available=pdf_available(),
        text_max=designs.TEXT_MAX,
        max_blocks=designs.MAX_BLOCKS,
        placeholders=designs.PLACEHOLDERS,
        folders=designs.folders(designs.list_designs(g.db)),
        folder_max=designs.FOLDER_MAX,
        preview_url=url_for("designs.preview", design_id=row["id"], tenant=tenant["id"]) if tenant else "",
    )


@bp.post("/reporting/designs/<int:design_id>")
@needs("designs.manage")
def save(design_id: int):
    """The editor's autosave: the whole document as JSON. Answers with what was stored, and the revision to send with
    the next one. A save that began from an older revision than the stored one is refused (409), so two people with the
    same report open don't undo each other's work without knowing, unless it says to go ahead (``over``)."""
    if request.content_length and request.content_length > MAX_DOCUMENT_BYTES:
        abort(413)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    if isinstance(body.get("blocks"), list) and len(body["blocks"]) > designs.MAX_BLOCKS:
        # Refused whole, rather than keeping the first ones and dropping the rest without a word.
        error = f"Not saved: a design holds {designs.MAX_BLOCKS} blocks at most. Remove some and it saves."
        return jsonify({"ok": False, "error": error}), 400
    texts = {k: body[k] for k in ("name", "description", "folder") if isinstance(body.get(k), str)}
    with transaction(g.db):
        row = _design_or_404(design_id)
        began = body.get("revision")
        if isinstance(began, int) and began != row["revision"] and body.get("over") is not True:
            who = row["updated_by"] or "Somebody"
            who = "You" if who == g.user["username"] else who
            error = f"{who} changed this report {ago(row['updated_at'])}, after you opened it here."
            return jsonify({"ok": False, "conflict": True, "error": error}), 409
        doc = designs.save(g.db, row["id"], body, user=g.user["username"], **texts)
        saved = designs.get(g.db, row["id"])
        if saved["revision"] != row["revision"]:
            audit(g.db, g.user["username"], "report_design_saved", None, f"{row['id']}: {len(doc['blocks'])} blocks")
    return jsonify({"ok": True, "document": doc, "name": saved["name"], "revision": saved["revision"]})


@bp.get("/reporting/designs/<int:design_id>/figures")
@needs("designs.manage")
def figures(design_id: int):
    """The headline figures of one detail report on the client previewed, for the editor to pick from."""
    _design_or_404(design_id)
    key, tenant = request.args.get("report", ""), _preview_tenant(_tenants())
    if tenant is None or key not in data_reports.REPORTS or key in hidden_reports(tenant["id"]):
        abort(404)
    if not _opens(tenant)(key):
        abort(403)
    ctx = designs.Context(g.db, tenant, opens=_opens(tenant))
    found = designs.figures_of(ctx, key)
    return jsonify({"figures": [{"label": label, "value": value} for label, value in found]})


def _back():
    """The list the form was on, in the folder it showed."""
    folder = request.form.get("from", "")
    return redirect(url_for("designs.index", folder=folder if folder in designs.folders(_all()) else None))


def _all():
    return designs.list_designs(g.db)


@bp.post("/reporting/designs/<int:design_id>/rename")
@needs("designs.manage")
def rename(design_id: int):
    row = _design_or_404(design_id)
    name = request.form.get("name", "").strip()
    if not name:
        flash("Give the design a name.", "error")
    else:
        designs.save(
            g.db,
            row["id"],
            designs.document(row),
            name=name,
            description=request.form.get("description", "").strip(),
            user=g.user["username"],
            folder=request.form.get("folder"),
        )
        audit(g.db, g.user["username"], "report_design_renamed", None, f"{row['id']}: {name}")
        flash("Saved.", "success")
    return _back()


@bp.post("/reporting/designs/<int:design_id>/duplicate")
@needs("designs.manage")
def duplicate(design_id: int):
    row = _design_or_404(design_id)
    new_id = designs.create(
        g.db, f"{row['name']} (copy)", g.user["username"], designs.document(row), row["description"], row["folder"]
    )
    audit(g.db, g.user["username"], "report_design_created", None, f"{new_id}: copy of {row['id']}")
    return redirect(url_for("designs.edit", design_id=new_id))


@bp.post("/reporting/designs/<int:design_id>/delete")
@needs("designs.manage", "settings.manage")  # it also drops the design from every plan and schedule
def delete(design_id: int):
    row = _design_or_404(design_id)
    emptied = designs.remove(g.db, row["id"], g.user["username"])
    audit(g.db, g.user["username"], "report_design_deleted", None, f"{row['id']}: {row['name']}")
    flash(
        f"Removed “{row['name']}”. Plans and schedules that sent it no longer do. It can be put back from Removed for"
        f" {designs.REMOVED_FOR.days} days.",
        "success",
    )
    if emptied:
        names = ", ".join(f"“{n}”" for n in emptied)
        flash(
            f"{names} {'has' if len(emptied) == 1 else 'have'} no reports left, so nothing is approved or sent"
            f" from {'it' if len(emptied) == 1 else 'them'} until you choose one under Report plans.",
            "error",
        )
    return _back()


def _removed_or_404(design_id: int):
    row = designs.get_removed(g.db, design_id)
    if row is None:
        abort(404)
    return row


@bp.post("/reporting/designs/<int:design_id>/put-back")
@needs("designs.manage", "settings.manage")
def put_back(design_id: int):
    row = _removed_or_404(design_id)
    designs.put_back(g.db, row["id"])
    audit(g.db, g.user["username"], "report_design_put_back", None, f"{row['id']}: {row['name']}")
    flash(f"“{row['name']}” is back. Tick it again in the plans and schedules that should send it.", "success")
    return redirect(url_for("designs.index"))


@bp.post("/reporting/designs/<int:design_id>/delete-for-good")
@needs("designs.manage", "settings.manage")
def delete_for_good(design_id: int):
    row = _removed_or_404(design_id)
    designs.delete(g.db, row["id"])
    audit(g.db, g.user["username"], "report_design_deleted", None, f"{row['id']}: {row['name']}, for good")
    flash(f"Deleted “{row['name']}” and its versions.", "success")
    return redirect(url_for("designs.index", removed=1) if designs.removed(g.db) else url_for("designs.index"))


# -- Versions ----------------------------------------------------------------------------------------------


def _version_or_404(row, version_id: int):
    version = design_versions.get(g.db, row["id"], version_id)
    if version is None:
        abort(404)
    return version


@bp.get("/reporting/designs/<int:design_id>/versions")
@needs("designs.manage")
def versions(design_id: int):
    row = _design_or_404(design_id)
    found = design_versions.of(g.db, row)
    docs = [designs.document(v) for v in found]
    said = [designs.difference(before, doc) for doc, before in zip(docs, docs[1:], strict=False)]
    chosen = request.args.get("version", type=int)
    chosen = next((v for v in found if v["id"] == chosen), found[0] if found else None)
    tenants = _tenants()
    tenant = _preview_tenant(tenants)
    return render_template(
        "design_versions.html",
        design=row,
        versions=list(zip(found, docs, [*said, "The first version kept"], strict=True)) if found else [],
        chosen=chosen,
        kept=design_versions.KEPT,
        label_max=design_versions.LABEL_MAX,
        tenant=tenant,
        preview_url=url_for(
            "designs.preview", design_id=row["id"], tenant=tenant["id"], version=chosen["id"] if chosen else None
        )
        if tenant
        else "",
    )


@bp.post("/reporting/designs/<int:design_id>/versions/<int:version_id>/restore")
@needs("designs.manage")
def restore_version(design_id: int, version_id: int):
    """Makes an earlier version the report again. How it was until now stays in the list, so this can be undone too."""
    row = _design_or_404(design_id)
    version = _version_or_404(row, version_id)
    designs.save(g.db, row["id"], designs.document(version), name=version["name"], user=g.user["username"], apart=True)
    audit(g.db, g.user["username"], "report_design_restored", None, f"{row['id']}: version {version['id']}")
    flash("Back to that version. The one before it is still in the list.", "success")
    return redirect(url_for("designs.edit", design_id=row["id"]))


@bp.post("/reporting/designs/<int:design_id>/versions/name")
@needs("designs.manage")
def name_version(design_id: int):
    """Names a version (``version``), or the report as it is now, so it's kept however much is changed after it."""
    row = _design_or_404(design_id)
    version_id = request.form.get("version", type=int)
    label = " ".join(request.form.get("label", "").split())
    if version_id is None and not label:
        flash("Give the version a name.", "error")
    elif not design_versions.name_it(g.db, row, version_id, label, g.user["username"]):
        abort(404)
    else:
        audit(g.db, g.user["username"], "report_design_version_named", None, f"{row['id']}")
        flash("Saved." if label else "Name taken off.", "success")
    return redirect(url_for("designs.versions", design_id=row["id"], version=version_id))


@bp.get("/reporting/designs/<int:design_id>/preview")
@needs("designs.manage")
def preview(design_id: int):
    """The design on one tenant, as the editor's preview pane shows it (empty blocks named, no toolbar), or one of its
    versions (``?version=``)."""
    row = _design_or_404(design_id)
    if (version_id := request.args.get("version", type=int)) is not None:
        version = _version_or_404(row, version_id)
        row = dict(row) | {k: version[k] for k in ("name", "settings", "blocks")}
    tenant = _preview_tenant(_tenants())
    g.csp_override = PREVIEW_CSP
    if tenant is None:
        return render_template("design_preview_empty.html"), 200
    return render_template(
        "reports/design.html",
        pdf=False,
        paper=True,  # light, as the PDF is
        css_href=url_for("static", filename="report.css"),
        **_report_context(tenant, row, preview=True),
    )


# -- A tenant's copy -------------------------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/designs")
@needs("reports.security", kind="staff")
def tenant_designs(tenant_id: int):
    t = tenant_or_404(tenant_id)
    return render_template(
        "tenant_designs.html",
        tenant=t,
        designs=designs.list_designs(g.db),
        pdf_available=pdf_available(),
        sent=designs.sent_to(g.db, t["id"]),  # which of the client's emails already send each one
    )


@bp.get("/tenants/<int:tenant_id>/designs/<int:design_id>")
@needs("reports.security", kind="staff")
def tenant_design(tenant_id: int, design_id: int):
    t = tenant_or_404(tenant_id)
    row = _design_or_404(design_id)
    return render_template(
        "reports/design.html",
        pdf=False,
        css_href=url_for("static", filename="report.css"),
        pdf_available=pdf_available(),
        **_report_context(t, row),
    )


@bp.get("/tenants/<int:tenant_id>/designs/<int:design_id>.pdf")
@needs("reports.security", "export", kind="staff")
def tenant_design_pdf(tenant_id: int, design_id: int):
    t = tenant_or_404(tenant_id)
    row = _design_or_404(design_id)
    if (wait := not_ready(t)) is not None:
        return wait
    resp = pdf_response("reports/design.html", f"{_slug(row['name'])}-{_slug(t['name'])}", **_report_context(t, row))
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"design:{row['id']} pdf")
    return resp
