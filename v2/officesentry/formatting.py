"""Numbers, money, dates and labels as people read them.

Shared by the web pages (as Jinja filters, ``web/filters.py``), the reports and
the emails, so reports never import from ``web``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import setup_guide

CAPABILITY_LABELS = {
    "entra_p1": "Entra ID P1",
    "entra_p2": "Entra ID P2",
    "intune": "Intune",
    "defender_o365_p1": "Defender for Office 365 P1",
    "defender_o365_p2": "Defender for Office 365 P2",
    "exchange": "Exchange Online",
    "sharepoint": "SharePoint Online",
}


def parse(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


NO_PAD_DAY = "%-d"  # the day without padding, which Windows' own strftime rejects


def strftime(dt: datetime, fmt: str) -> str:
    """strftime with ``%-d`` (day without padding) on every platform; Windows rejects ``%-d``."""
    return dt.strftime(fmt.replace(NO_PAD_DAY, str(dt.day)))


# -- Dates and times as this install shows them ------------------------------------------------------------------
#
# An admin picks a time zone and a date style (Settings, Branding: "Dates and times"; settings rows
# ``display.timezone`` and ``display.date_style``). ``when`` and ``day`` show stored UTC times in that zone and
# style on pages, in emails and in client reports. The portal sets it for each request and the worker for each
# task (``using``); anywhere it isn't set (tests, scripts) it's UTC with dates like "16 Oct 2026", as it always was.
# Report table cells keep UTC, as their column headings say; only their dates follow the style.

STYLES = {
    "uk": "Day month year, 24-hour clock",
    "us": "Month day, year, 12-hour clock",
    "iso": "Year-month-day, 24-hour clock",
}
DEFAULT_STYLE = "uk"
TIMEZONE_KEY = "display.timezone"
STYLE_KEY = "display.date_style"


# Numbers and money (Settings, Branding: "Numbers and money"; settings rows ``display.numbers`` and
# ``display.currency``). Everything is written as "1,234.56" and "£1,234.56"; ``numerals.py`` puts finished pages,
# emails and PDFs in the chosen style.
@dataclass(frozen=True)
class NumberStyle:
    label: str
    group: str
    decimal: str


NUMBER_STYLES = {
    "en": NumberStyle("Comma for thousands, point for decimals", ",", "."),
    "eu": NumberStyle("Point for thousands, comma for decimals", ".", ","),
    "space": NumberStyle("Space for thousands, comma for decimals", "\u00a0", ","),
    "swiss": NumberStyle("Apostrophe for thousands, point for decimals", "\u2019", "."),
}
CURRENCY_PLACES = {"before": "Before the amount", "after": "After the amount"}
NUMBERS_KEY = "display.numbers"
CURRENCY_KEY = "display.currency"


@dataclass(frozen=True)
class Display:
    zone: str = "UTC"
    style: str = DEFAULT_STYLE
    numbers: str = "en"
    currency: str = "before"
    company: bool = False  # it's one company's own install, so nobody on it is a client (``company_words.py``)
    outside: bool = False  # whoever reads this isn't in that company

    @property
    def tz(self) -> ZoneInfo:
        return _zone(self.zone)


PLAIN = Display()  # UTC, "16 Oct 2026": anywhere no install's choice is set
_DISPLAY: ContextVar[Display | None] = ContextVar("display", default=None)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def current() -> Display:
    return _DISPLAY.get() or PLAIN


def display_for(conn, default_zone: str = "UTC") -> Display:
    """This install's choice, from its settings rows; the server's time zone (``OFFICESENTRY_TIMEZONE``) until an
    admin picks one."""
    keys = (TIMEZONE_KEY, STYLE_KEY, NUMBERS_KEY, CURRENCY_KEY)
    rows = dict(conn.execute("SELECT key, value FROM settings WHERE key IN (?, ?, ?, ?)", keys).fetchall())
    zone = rows.get(TIMEZONE_KEY) or default_zone or "UTC"
    style = rows.get(STYLE_KEY) if rows.get(STYLE_KEY) in STYLES else DEFAULT_STYLE
    numbers = rows.get(NUMBERS_KEY) if rows.get(NUMBERS_KEY) in NUMBER_STYLES else "en"
    currency = rows.get(CURRENCY_KEY) if rows.get(CURRENCY_KEY) in CURRENCY_PLACES else "before"
    return Display(zone if _zone(zone).key == zone else "UTC", style, numbers, currency, setup_guide.one_company(conn))


def set_display(display: Display):
    """Show dates this way from now on in this context (a request); returns the token ``reset_display`` takes."""
    return _DISPLAY.set(display)


def reset_display(token) -> None:
    _DISPLAY.reset(token)


@contextmanager
def using(display: Display):
    token = _DISPLAY.set(display)
    try:
        yield display
    finally:
        _DISPLAY.reset(token)


def date_text(d: date, style: str | None = None) -> str:
    """A date in the install's style: "16 Oct 2026", "Oct 16, 2026" or "2026-10-16"."""
    style = style or current().style
    if style == "us":
        return f"{d:%b} {d.day}, {d.year}"
    if style == "iso":
        return d.isoformat()
    return f"{d.day} {d:%b %Y}"


def clock(dt: datetime, style: str | None = None) -> str:
    """A time of day in the install's style: "14:37" or "2:37 PM"."""
    style = style or current().style
    if style == "us":
        return f"{dt.hour % 12 or 12}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'}"
    return f"{dt:%H:%M}"


def local(value) -> datetime | None:
    """A stored time in the install's time zone."""
    dt = parse(value)
    return dt.astimezone(current().tz) if dt else None


def when(value, fmt: str | None = None) -> str:
    """A stored time as people read it: "16 Oct 2026, 14:37 BST" in the install's zone and style. With ``fmt``,
    that strftime format in UTC, as before."""
    if fmt is not None:
        dt = parse(value)
        return strftime(dt, fmt) if dt else ""
    dt = local(value)
    if dt is None:
        return ""
    style = current().style
    joiner = " " if style == "iso" else ", "
    return f"{date_text(dt.date(), style)}{joiner}{clock(dt, style)} {dt.tzname() or current().zone}"


def _date_only(value) -> bool:
    if isinstance(value, date) and not isinstance(value, datetime):
        return True
    return isinstance(value, str) and len(value.strip()) == 10


def day(value) -> str:
    """The date of a stored time (in the install's zone) or of a plain date, in the install's style."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return date_text(value)
    dt = parse(value) if _date_only(value) else local(value)
    return date_text(dt.date()) if dt else ""


def capability(key: str) -> str:
    return CAPABILITY_LABELS.get(key, key.replace("_", " ").title())


CURRENCY_SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€", "AUD": "A$", "CAD": "C$", "NZD": "NZ$"}


def money(value, currency: str = "GBP", decimals: int = 0) -> str:
    if value is None:
        return ""
    return f"{CURRENCY_SYMBOLS.get(currency, currency + ' ')}{value:,.{decimals}f}"
