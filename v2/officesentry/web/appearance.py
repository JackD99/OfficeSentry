"""Account appearance for the portal only. Staff layouts retain their original template and cookie keys.
An unset layout honours existing browser choices. The public demo only uses a cookie and never changes
the shared account. Client reports, PDFs and emails keep their own branding."""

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
# The keys are what accounts and browsers have saved since the layouts had other names. Everything else (Look.layout,
# data-design on a page, templates/compact/) says "compact" and "modern".
DESIGNS = {
    "previous": ("Compact", "Smaller text and shorter rows"),
    "compare": ("Modern", "Larger text and more room"),
}
# The two layouts show the same things. They differ in where the menu is and how much fits: on a wide screen Compact's
# menu is down the side, and on a narrow one both have theirs behind Menu.
DESIGN_NOTES = {
    "previous": (
        "The menu down the left, with smaller text and shorter rows, so more fits on the screen.",
        "Smaller text and shorter rows, so more fits on the screen.",
    ),
    "compare": (
        "The menu along the top, with larger text and more room between rows.",
        "Larger text and more room between rows.",
    ),
}
# How tall the rows of lists and tables are, in either layout (--row-h in pages.css). Phones keep rows a thumb can hit.
ROWS = {
    "tight": ("Tight", "The most on the screen at once."),
    "standard": ("Standard", "The layout's own height."),
    "roomy": ("Roomy", "Easier to read across and to point at."),
}
DEFAULT_MODE = "system"
DEFAULT_THEME = "harbour"
DEFAULT_DESIGN = "compare"
DEFAULT_ROWS = "standard"
COOKIE = "officesentry_design"
COOKIE_MAX_AGE = 365 * 24 * 3600


@dataclass(frozen=True)
class Look:
    theme: str  # "light", "dark" or "" (follow the device)
    accent: str  # a key of THEMES, or "" for the default
    design: str = DEFAULT_DESIGN  # as saved: "compare" (Modern) or "previous" (Compact)
    rows: str = ""  # "tight", "roomy" or "" for the layout's own

    @property
    def layout(self) -> str:
        """The layout by its name: "compact" or "modern"."""
        return "compact" if self.design == "previous" else "modern"


def mode_of(user) -> str:
    value = cookie_look()[1] if _demo() else _get(user, "theme")
    return value if value in MODES else DEFAULT_MODE


def theme_of(user) -> str:
    value = cookie_look()[2] if _demo() else _get(user, "accent")
    return value if value in THEMES else DEFAULT_THEME


def rows_of(user) -> str:
    value = cookie_look()[3] if _demo() else _get(user, "row_height")
    return value if value in ROWS else DEFAULT_ROWS


def look(user) -> Look:
    """Client accounts choose light or dark only."""
    if user is None:
        return Look("", "")
    mode = mode_of(user)
    staff = user["role"] != "client"
    accent = theme_of(user) if staff else DEFAULT_THEME
    layout = _get(user, "layout")
    if layout not in DESIGNS or _demo():
        layout = cookie_design()
    return Look(
        "" if mode == DEFAULT_MODE else mode,
        "" if accent == DEFAULT_THEME else accent,
        layout if staff else DEFAULT_DESIGN,
        rows if staff and (rows := rows_of(user)) != DEFAULT_ROWS else "",
    )


def described(user) -> str:
    """What this person has chosen, in words: "Modern, Standard rows, Dark, Navy" (light or dark only for a client)."""
    parts = [MODES[mode_of(user)][0]]
    if user["role"] != "client":
        parts = [DESIGNS[look(user).design][0], f"{ROWS[rows_of(user)][0]} rows", *parts, THEMES[theme_of(user)]]
    return ", ".join(parts)


def current() -> Look:
    """The look for this request, or the defaults outside one."""
    if not has_request_context():
        return Look("", "")
    return look(g.get("user"))


def compact() -> bool:
    return current().layout == "compact"


def cookie_design() -> str:
    if not has_request_context():
        return DEFAULT_DESIGN
    value = cookie_look()[0]
    if value in DESIGNS:
        return value
    # First-time visitors see the full monthly table. Staff keep their existing default.
    return "previous" if g.get("public_demo") else DEFAULT_DESIGN


def _demo() -> bool:
    return has_request_context() and bool(g.get("public_demo"))


def cookie_look() -> tuple[str, str, str, str]:
    """The layout, light or dark, colour and row height a demo visitor chose, as their browser says ("" for any it
    doesn't). Whoever reads one checks it's a choice we offer: a cookie can say anything."""
    parts = [*request.cookies.get(COOKIE, "").split("."), "", "", ""] if has_request_context() else [""] * 4
    return parts[0], parts[1], parts[2], parts[3]


def remember_look(response, design: str, mode: str, accent: str, rows: str):
    """Keep a demo visitor's look in their own browser. The cookie is not a sign-in."""
    response.set_cookie(
        COOKIE,
        ".".join((design, mode, accent, rows)),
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
