"""How the portal looks to each person (Account, Appearance): light, dark or the device's setting, and for
staff one of the colour themes in ``static/themes.css`` and either the previous UI or Compare and inspect.
Light or dark and the colour theme are stored on the person (``users.theme``, ``users.accent``, migration
0047). Previous UI or Compare and inspect is kept in this browser's cookie, for signed-in staff and for the
public demo. ``base.html`` draws ``data-theme``, ``data-accent`` and ``data-design`` on ``<html>``. Only
their own screen changes: client reports, PDFs and emails never read it."""

from __future__ import annotations

from dataclasses import dataclass

from flask import current_app, g, has_request_context, request

# Light or dark: "system" follows the device (no data-theme, so tokens.css's media query decides).
MODES = {
    "system": ("Same as this device", "Light or dark as your computer or phone is set."),
    "light": ("Light", ""),
    "dark": ("Dark", ""),
}
# Colour themes, in the order the Account page offers them; the first is the default. Each is a block in
# themes.css, and only the accent and the menu change. "green" (the column's default, and 2.4.0's default
# theme) is no longer a key, so a row that still says it gets the default, Harbour; Bottle green is "bottle".
THEMES = {
    "harbour": "Harbour",
    "ink": "Ink",
    "bottle": "Bottle green",
    "navy": "Navy",
    "claret": "Claret",
    "graphite": "Graphite",
    "plum": "Plum",
}
DESIGNS = {
    "compare": ("Compare and inspect", "Compare clients, then inspect the selected one."),
    "previous": ("Previous UI", "The layout from before Compare and inspect."),
}
DEFAULT_MODE = "system"
DEFAULT_THEME = "harbour"
DEFAULT_DESIGN = "compare"
COOKIE = "officesentry_design"
COOKIE_MAX_AGE = 365 * 24 * 3600


@dataclass(frozen=True)
class Look:
    theme: str  # "light", "dark" or "" (follow the device)
    accent: str  # a key of THEMES, or "" for the default
    design: str = DEFAULT_DESIGN  # "compare" or "previous"


def mode_of(user) -> str:
    value = _get(user, "theme")
    return value if value in MODES else DEFAULT_MODE


def theme_of(user) -> str:
    value = _get(user, "accent")
    return value if value in THEMES else DEFAULT_THEME


def look(user) -> Look:
    """What ``base.html`` puts on ``<html>`` for this person: nothing for the defaults or nobody signed in.
    Colour themes and the design switch are for staff; a client account keeps the portal's own colours
    and Compare and inspect. Staff and the public demo read the design from this browser's cookie."""
    if user is None:
        return Look("", "")
    mode = mode_of(user)
    staff = user["role"] != "client"
    accent = theme_of(user) if staff else DEFAULT_THEME
    return Look(
        "" if mode == DEFAULT_MODE else mode,
        "" if accent == DEFAULT_THEME else accent,
        cookie_design() if staff else DEFAULT_DESIGN,
    )


def current() -> Look:
    """The look for this request, or the defaults outside one."""
    if not has_request_context():
        return Look("", "")
    return look(g.get("user"))


def previous() -> bool:
    return current().design == "previous"


def cookie_design() -> str:
    if not has_request_context():
        return DEFAULT_DESIGN
    value = request.cookies.get(COOKIE, "")
    return value if value in DESIGNS else DEFAULT_DESIGN


def remember_design(response, design: str):
    """Keep Previous UI or Compare and inspect in this browser. The cookie is not a sign-in."""
    response.set_cookie(
        COOKIE,
        design if design in DESIGNS else DEFAULT_DESIGN,
        max_age=COOKIE_MAX_AGE,
        samesite="Lax",
        secure=current_app.config["SESSION_COOKIE_SECURE"],
        httponly=True,
    )
    return response


def _get(user, column: str) -> str:
    try:
        return user[column] or ""
    except (IndexError, KeyError, TypeError):
        return ""
