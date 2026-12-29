"""MSP branding: the MSP's name, logo, colour and contact details on client reports and the portal.

Also gives every template ``brand`` (loaded only when a template uses it) and
the report helpers ``summary``, ``stacked_bar``, ``meter`` and ``sparkline``.

``/brand.css`` and ``/brand/logo`` (also ``/favicon.ico``) are deliberately
public: the sign-in page shows the MSP's colour and logo before anyone signs
in. They serve only the accent colours and the uploaded logo (or the default
icon), never any other file or setting.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from zoneinfo import available_timezones

from flask import Blueprint, Response, current_app, flash, g, redirect, render_template, request, url_for
from jinja2 import pass_context
from markupsafe import escape
from werkzeug.local import LocalProxy

from .. import client_settings, first_reports, formatting, numerals
from ..db import audit, connect, transaction
from ..mailer import valid_email
from ..reports import branding, charts, cover_pictures, detailed, pdf_choice, stationery, stories, styles, summary
from ..reports.monthly_review import setting
from ..reports.papers import model
from . import client_overrides
from .access import needs

bp = Blueprint("branding", __name__)

DEFAULT_ICON = Path(__file__).parent / "static" / "favicon.svg"
# Public, versioned URLs (?v=<brand.version>), so browsers may keep them for a while. Private: a signed-in
# visitor's response also refreshes their session cookie, which a shared cache or CDN must never keep.
CACHE = "private, max-age=3600"
TITLE_SUFFIX = " · " + branding.DEFAULT_NAME


def current_brand() -> branding.Brand:
    """The brand for this request, or (outside a request, e.g. the worker emailing a report) from the database."""
    if "brand" in g:
        return g.brand
    if "db" in g:
        brand = branding.load(g.db)
    else:
        conn = connect(current_app.extensions["officesentry.config"].db_path)
        try:
            brand = branding.load(conn)
        finally:
            conn.close()
    g.brand = brand
    return brand


@pass_context
def _printed_on(ctx, tenant=None) -> stationery.Stationery:
    """``stationery_for`` in a template, with or without the letter and the wording as asked for this PDF."""
    choice = ctx.get("choice")
    own = stationery_for(tenant)
    return pdf_choice.printed_on(own, choice) if isinstance(choice, pdf_choice.Choice) else own


def stationery_for(tenant=None) -> stationery.Stationery:
    """What a report about ``tenant`` (a row or anything with its id) is printed on; every client's when it's about
    none, or more than one."""
    try:
        tenant_id = tenant["id"] if tenant is not None else None
    except (KeyError, IndexError, TypeError):
        tenant_id = getattr(tenant, "id", None)
    if "db" in g:
        return stationery.load(g.db, tenant_id)
    conn = connect(current_app.extensions["officesentry.config"].db_path)
    try:
        return stationery.load(conn, tenant_id)
    finally:
        conn.close()


def _today() -> str:
    """The date on a letter: today's, in the portal's time zone, with the month in full."""
    today = formatting.local(datetime.now(UTC))
    if formatting.current().style == "us":
        return f"{today:%B} {today.day}, {today.year}"
    return f"{today.day} {today:%B %Y}"


@bp.app_context_processor
def _inject():
    return {"brand": LocalProxy(current_brand)}


def page_title(title: str) -> str:
    """A page's <title> ending with the MSP's name, so every browser tab says whose portal it is.

    "Users · Office Sentry" becomes "Users · Harbour IT", and a title that names something else
    ("Adele Vance · Fabrikam") gets the name after it.
    """
    name = escape(current_brand().display_name)  # the block's text arrives escaped; a plain str wouldn't be
    title = (title or "").strip()
    if title == branding.DEFAULT_NAME or not title:
        return name
    if title.endswith(TITLE_SUFFIX):
        title = title[: -len(TITLE_SUFFIX)]
    if title == name or title.endswith(" · " + name):
        return title
    return title + " · " + name


@pass_context
def _style_href(ctx, style: str) -> str:
    """A style's sheet: a file for a PDF, an address for the page a browser prints."""
    name = f"report-{style}.css"
    return (styles.STATIC / name).as_uri() if ctx.get("pdf") else url_for("static", filename=name)


@bp.record_once
def _globals(state):
    state.app.jinja_env.globals.update(
        summary=summary,
        first_reports=first_reports,
        stacked_bar=charts.stacked_bar,
        meter=charts.meter,
        sparkline=charts.sparkline,
        stationery_for=_printed_on,
        letter_date=_today,
        style_href=_style_href,
        review_story=stories.review,
        in_words=stories.number,
        shades=lambda: cover_pictures.ink(current_brand().accent),
        paper_strip=detailed.strip,
        paper_bar=detailed.bar,
        paper_colours=model.COLOURS,
        style_css=lambda own, **how: styles.css(current_brand(), own, **how),
    )
    state.app.jinja_env.filters["page_title"] = page_title
    state.app.jinja_env.tests["amounts"] = lambda value: model.amount(value) is not None


@bp.get("/brand.css")
def brand_css():
    # Public (see the module docstring): colours only.
    resp = Response(current_brand().css, mimetype="text/css")
    resp.headers["Cache-Control"] = CACHE
    return resp


@bp.get("/favicon.ico")  # what browsers ask for on their own
@bp.get("/brand/logo")  # registered first, so url_for gives this one
def logo():
    """The uploaded logo (PNG or JPEG), or the default icon. Public: the sign-in page and favicon use it."""
    image = branding.logo_image(current_brand())
    if image and image[0] in branding.LOGO_TYPES.values():
        resp = Response(image[1], mimetype=image[0])
    else:
        resp = Response(DEFAULT_ICON.read_bytes(), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = CACHE
    return resp


def _save(values: dict[str, str]) -> None:
    with transaction(g.db):
        for key, value in values.items():
            g.db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        audit(g.db, g.user["username"], "branding_updated", detail=", ".join(sorted(values)))


@bp.route("/admin/branding", methods=["GET", "POST"])
@needs("settings.manage")
def settings():
    if request.method == "POST":
        values = {
            "brand_name": request.form.get("name", "").strip()[:80],
            "brand_contact": request.form.get("contact", "").strip()[:160],
            "brand_support_name": request.form.get("support_name", "").strip()[:80],
            "brand_support_email": request.form.get("support_email", "").strip()[:254],
            "brand_support_phone": request.form.get("support_phone", "").strip()[:40],
            "brand_report_footer": " ".join(request.form.get("report_footer", "").split())[: branding.MAX_FOOTER],
        }
        if values["brand_support_email"] and not valid_email(values["brand_support_email"]):
            flash("Enter a support email like help@harbourit.example.", "error")
            return redirect(url_for("branding.settings"))
        accent = request.form.get("accent", "").strip()
        if accent and not branding.HEX_RE.match(accent):
            flash("Pick a colour like #2b4a6b.", "error")
            return redirect(url_for("branding.settings"))
        values["brand_accent"] = accent.lower() or branding.DEFAULT_ACCENT
        zone = request.form.get("timezone", "").strip()
        if zone:
            if zone not in _zones():
                flash("Pick a time zone from the list, like Europe/London or America/New_York.", "error")
                return redirect(url_for("branding.settings"))
            values[formatting.TIMEZONE_KEY] = zone
        style = request.form.get("date_style", "")
        if style in formatting.STYLES:
            values[formatting.STYLE_KEY] = style
        if (numbers := request.form.get("numbers", "")) in formatting.NUMBER_STYLES:
            values[formatting.NUMBERS_KEY] = numbers
        if (place := request.form.get("currency_place", "")) in formatting.CURRENCY_PLACES:
            values[formatting.CURRENCY_KEY] = place
        upload = request.files.get("logo")
        if request.form.get("remove_logo"):
            values["brand_logo"] = ""
        elif upload and upload.filename:
            uri = branding.logo_data_uri(upload.read(branding.MAX_LOGO_BYTES + 1))
            if uri is None:
                flash("The logo must be a PNG or JPEG under 512 KB.", "error")
                return redirect(url_for("branding.settings"))
            values["brand_logo"] = uri
        _save(values)
        flash("Branding saved. The portal, new reports and emails use it straight away.", "success")
        return redirect(url_for("branding.settings"))
    sample = g.db.execute("SELECT id FROM tenants ORDER BY name LIMIT 1").fetchone()
    shown = formatting.display_for(g.db, current_app.extensions["officesentry.config"].timezone)
    now = datetime.now(UTC)
    return render_template(
        "branding.html",
        b=current_brand(),
        default_accent=branding.DEFAULT_ACCENT,
        max_footer=branding.MAX_FOOTER,
        sample_tenant=sample["id"] if sample else None,
        display=shown,
        zones=_zones(),
        differing=client_overrides.differing(client_settings.SUPPORT_KEY),
        styles=[(key, label, _example(shown.zone, key, now)) for key, label in formatting.STYLES.items()],
        number_styles=[
            (key, s.label, numerals.number("1,234,567.89", formatting.Display(numbers=key)))
            for key, s in formatting.NUMBER_STYLES.items()
        ],
        currency_places=[
            (key, label, _amount(shown, key, setting(g.db, "currency", "GBP")))
            for key, label in formatting.CURRENCY_PLACES.items()
        ],
    )


def _amount(shown: formatting.Display, place: str, currency: str) -> str:
    """An amount in the portal's currency, as each choice shows it."""
    return numerals.text(formatting.money(1234.56, currency, 2), replace(shown, currency=place))


def _example(zone: str, style: str, now: datetime) -> str:
    """Now, as the style shows it in the chosen zone, beside each choice."""
    with formatting.using(formatting.Display(zone, style)):
        return formatting.when(now)


@cache
def _zones() -> tuple[str, ...]:
    """Every time zone name the server knows ("Europe/London"), for the Dates and times list."""
    return ("UTC", *sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/"))))
