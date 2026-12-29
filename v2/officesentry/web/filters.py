"""Jinja filters for people-friendly dates and labels."""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime

from .. import company_words
from ..coverage import apart
from ..formatting import capability, day, money, parse, strftime, when
from ..mail_text import mail_detail, mail_name
from ..reports import since
from ..reports.cells import breakable, display, in_print, pdf_cell, wrappable
from ..reports.summary import possessive
from ..reports.tables import slug
from ..store import retry_pending
from ..text import counted, listed, plural, subject_label

_strftime = strftime  # its old name, still used by templates' datefmt and email.py


def ago(value, now: datetime | None = None) -> str:
    """'just now', '5 minutes ago', '3 hours ago', 'yesterday', '12 days ago', or a date."""
    dt = parse(value)
    if dt is None:
        return ""
    secs = ((now or datetime.now(UTC)) - dt).total_seconds()
    if secs < 0:
        return "in the future" if secs < -300 else "just now"
    if secs < 60:
        return "just now"
    for unit, size in (("minute", 60), ("hour", 3600)):
        n = int(secs // size)
        if n < (60 if unit == "minute" else 24):
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    days = int(secs // 86400)
    if days == 1:
        return "yesterday"
    if days < 45:
        return f"{days} days ago"
    return day(dt)


def until(value, now: datetime | None = None) -> str:
    """'in 4 minutes' or 'in 2 hours', for a time to come."""
    minutes = max(1, math.ceil((parse(value) - (now or datetime.now(UTC))).total_seconds() / 60))
    return "in " + (plural(minutes, "minute") if minutes < 90 else plural(round(minutes / 60), "hour"))


def hours_before(value, later) -> float:
    """How many hours ``value`` was before ``later``."""
    return (parse(later) - parse(value)).total_seconds() / 3600


def fromjson(value, default=None):
    try:
        return json.loads(value) if value else (default if default is not None else [])
    except ValueError:
        return default if default is not None else []


# Intune's answer for an address its service doesn't have, and the reference numbers it puts after an error.
_NO_ROUTE = re.compile(r"No OData route exists[^;]*? for request [^;\s]+", re.IGNORECASE)
_REFERENCES = re.compile(r"\.?\s+- Operation ID \(for customer support\):[^;]*")
NO_ROUTE = "Microsoft doesn't offer this at the address Office Sentry asked. There's nothing for you to fix."


def run_error(text: str | None) -> str:
    """A failed run's error in plain words; raw Microsoft sign-in errors (from older runs) and Intune's "No OData
    route exists" are translated."""
    from ..connection_check import explain

    if not text or text.startswith("Sign-in failed:"):
        return text or ""
    problem = explain(text)
    if problem:
        return f"Sign-in failed: {problem}"
    return _REFERENCES.sub(".", _NO_ROUTE.sub(NO_ROUTE, text)).replace(".;", ";")


def retrying(run) -> str:
    """For a failed run still to be tried again by itself (``store.plan_retry``), when; else ""."""
    if not run or not retry_pending(run):
        return ""
    minutes = max(1, round((parse(run["retry_at"]) - datetime.now(UTC)).total_seconds() / 60))
    soon = plural(minutes, "minute") if minutes < 90 else plural(round(minutes / 60), "hour")
    return f"Office Sentry tries again by itself in about {soon}."


FIGURE = re.compile(r"^[-+]?[£$€]?\d[\d,.]*(%| of \d[\d,]*| [KMGT]?B)?$")


def figure_columns(rollup) -> set[str]:
    """Text columns of an All tenants table whose every value is a figure ("12", "1 of 3", "3.0 GB"),
    so they line up on the right like the number columns."""
    keys = set()
    for c in rollup.columns:
        if c.kind == "change":
            keys.add(c.key)
        if c.kind != "text":
            continue
        values = [r.values.get(c.key) for r in rollup.rows if not r.note]
        values = [v for v in values if v not in (None, "")]
        if values and all(isinstance(v, int | float) or FIGURE.match(str(v).strip()) for v in values):
            keys.add(c.key)
    return keys


FRACTION = re.compile(r"^\d[\d,]* of \d[\d,]*$")


def fraction_columns(rollup) -> set[str]:
    """Columns whose figures are all "28 of 55" or a word such as "Not checked"."""
    keys = set()
    for c in rollup.columns:
        values = [str(r.values.get(c.key) or "") for r in rollup.rows if not r.note]
        if any(FRACTION.match(v) for v in values) and not any(v.isdigit() for v in values):
            keys.add(c.key)
    return keys


UNIT = re.compile(r"^([+\-−]?[£$€]?\d[\d.,]*%?)\s+((?!of\b)(?:[KMGT]B\b|[a-z]).*)$")


def figure_parts(value) -> tuple[str, str]:
    """A headline figure and its unit, drawn smaller beside it: "+2.5 points" is ("+2.5", "points"), and a
    whole value such as "28 of 55" or a word has no unit."""
    m = UNIT.match(str(value))
    return (m[1], m[2]) if m else (str(value), "")


def is_said(value) -> bool:
    """Whether a headline figure is really a sentence ("Not enough history"), which reads as text."""
    return isinstance(value, str) and len(value) > 9 and not re.search(r"\d", value)


# Widths a comparison table may need before its rows become cards, in rem (layouts.css has a class for each).
FITS = (40, 46, 52, 58, 64, 70, 76)


def table_fit(columns, rollup) -> int:
    """How wide a comparison table must be to keep every heading's words whole and its figures on one line:
    the smallest of ``FITS`` that holds it. Narrower than that, layouts.css draws its rows as cards. An
    estimate from the longest words, about half a rem a character, so three short columns stay a table on a
    screen where seven don't."""
    need = 16.0  # the client's name, and the button beside it
    for c in columns:
        word = max((len(w) for w in re.split(r"[\s/-]+", c.label)), default=0)
        cells = [str(r.values.get(c.key) or "") for r in rollup.rows]
        figure = 12 if c.kind == "sev" else max((min(len(v), 12) for v in cells), default=0)
        need += max(word, figure) * 0.5 + 2
    return next((f for f in FITS if need <= f), FITS[-1])


def role_words(role, field: str) -> str:
    """A role's name or description. A built-in one's own words are Office Sentry's; a role people named or described
    themselves reads as they typed it."""
    written = getattr(role, field)
    ours = role.template and getattr(role.template, field) == written
    return company_words.said(written) if ours else written


def register(app) -> None:
    app.jinja_env.filters.update(
        ago=ago,
        when=when,
        day=day,
        datefmt=_strftime,
        capability=capability,
        change=since.words,
        money=money,
        ours=company_words.said,
        column=company_words.column,
        role_words=role_words,
        fromjson=fromjson,
        run_error=run_error,
        retrying=retrying,
        plural=plural,
        listed=listed,
        until=until,
        hours_before=hours_before,
        counted=counted,
        possessive=possessive,  # "Northwind Traders'", not "Northwind Traders's"
        figure_columns=figure_columns,
        fraction_columns=fraction_columns,
        table_fit=table_fit,
        figure_parts=figure_parts,
        is_said=is_said,
        pdf_cell=pdf_cell,
        readable=display,
        breakable=breakable,
        in_print=in_print,
        wrappable=wrappable,
        subject_label=subject_label,
        set_apart=apart,
        mail_name=mail_name,
        mail_detail=mail_detail,
        slug=slug,
    )
