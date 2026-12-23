"""Numbers and money in the install's style: 1,234.56, 1.234,56 or 1 234,56, and £1,234 or 1,234 £.

Reports, charts, pages and emails write every figure one way ("1,234.56", "£1,234.56"), because saved views,
sorting, filters, CSV files and spreadsheets read those figures back. An admin's own style (Settings, Branding:
"Numbers and money") is applied to the finished document instead, in one place: ``document`` rewrites the figures in
an HTML page, email or PDF, and ``text`` those in a plain sentence. An install that keeps the standard style never
runs any of this.

Only what is plainly a figure changes: grouped thousands, an amount with a currency sign, and decimals with a unit
("45.3%", "105.4 GB") or in a cell or tile that holds nothing but a number. Version numbers, IP addresses, file names
and dates stay as they are, and so does anything inside an element marked ``data-verbatim`` (what the MSP typed).
"""

from __future__ import annotations

import re
from html import unescape

from .formatting import CURRENCY_SYMBOLS, NUMBER_STYLES, Display, current

NBSP = "\u00a0"
_DONE = "data-numbers"  # on <html>: this document's figures are already in the install's style
_SKIP = {"textarea", "pre", "code", "option"}  # scripts and styles are passed over whole (_TAG)
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_FIGURE_CLASSES = {"num", "value", "big", "delta", "bar-value"}  # elements that hold a figure and nothing else
_INLINE = {"a", "b", "span", "strong"}  # inside one of those, still that figure

_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_GROUPED = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"
_DECIMAL = r"\d+\.\d+"
_CODES = "|".join(CURRENCY_SYMBOLS)
_SYMBOLS = "|".join(re.escape(s) for s in sorted(CURRENCY_SYMBOLS.values(), key=len, reverse=True))
_UNITS = (
    r"%|(?:bytes|KB|MB|GB|TB|pts|points?|seconds?|minutes?|hours?|days?|weeks?|months?|years?|times|licences?|s|min|h|"
    rf"of (?=\d)|{_CODES})\b"
)
# Nothing a figure is part of on either side: "v2.7.0", "10.0.0.1", "Quote-1,200.pdf", "2026-10-16".
_BEFORE = r"(?<![\w.,/:\\#-])"
_AFTER = r"(?![\w/\\]|[.,:-]\w)"
_FIGURE = re.compile(
    rf"(?<![\w.,/\\#])(?P<sign>[+\u2212-]?)(?P<symbol>{_SYMBOLS})(?P<amount>{_AMOUNT}){_AFTER}"
    rf"|{_BEFORE}(?P<grouped>{_GROUPED})(?={_AFTER}|\s?(?:{_UNITS}))"
    rf"|{_BEFORE}(?P<decimal>{_DECIMAL})(?=\s?(?:{_UNITS}))"
    rf"|(?<![\w.,/:\\#-])(?P<signed>[+\u2212-](?:{_GROUPED}|{_DECIMAL}))(?={_AFTER}|\s?(?:{_UNITS}))"
)
_COUNTED = re.compile(rf"\s?(?:[a-z\u2192\u00b7\u00d7]|{_UNITS})")  # what follows a count: "1,234 rows"
_BARE = re.compile(rf"^(\s*[+\u2212-]?)({_GROUPED}|{_DECIMAL})(\s*)$")
_TAG = re.compile(r"(<!--.*?-->|<script\b.*?</script\s*>|<style\b.*?</style\s*>|<[^>]*>)", re.S | re.I)
_NAME = re.compile(r"</?\s*([a-zA-Z][\w:-]*)")
_CLASS = re.compile(r"""\sclass\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_SPOKEN = re.compile(r"""(\s(?:title|aria-label)=")([^"]*\d[^"]*)(")""")
_HTML = re.compile(r"<html\b", re.I)


def is_standard(display: Display) -> bool:
    return display.numbers == "en" and display.currency == "before"


def number(plain: str, display: Display | None = None) -> str:
    """A figure as reports write it ("1,234.56") in the install's style."""
    style = NUMBER_STYLES[(display or current()).numbers]
    return plain.translate({ord(","): style.group, ord("."): style.decimal})


def _is_figure(m: re.Match) -> bool:
    """Whether grouped digits in a sentence are a count rather than part of a name ("Route 1,234"): they open or
    are the whole text, or have an ordinary lower-case word, a unit or a sign beside them."""
    before, after = m.string[: m.start()].rstrip(), m.string[m.end() :]
    if not before or before[-1] in "(:;,.+\u2212\u00b7\u2192/\u00d7=~":
        return True
    word = re.split(r"[\s(]", before)[-1]
    return word[:1].islower() or word[:1].isdigit() or bool(_COUNTED.match(after))


def _rewrite(m: re.Match, display: Display) -> str:
    if m["symbol"]:
        amount = number(m["amount"], display)
        if display.currency == "after":
            return f"{m['sign']}{amount}{NBSP}{m['symbol']}"
        return f"{m['sign']}{m['symbol']}{amount}"
    if (m["grouped"] or (m["signed"] and "," in m["signed"])) and not _is_figure(m):
        return m[0]
    return number(m[0], display)


def text(value: str, display: Display | None = None) -> str:
    """A sentence or label with its figures in the install's style."""
    display = display or current()
    if is_standard(display) or not value:
        return value
    return _FIGURE.sub(lambda m: _rewrite(m, display), value)


def _figure_only(tag: str) -> bool:
    m = _CLASS.search(tag)
    return bool(m) and not _FIGURE_CLASSES.isdisjoint((m[1] or m[2] or "").split())


def document(html: str, display: Display | None = None) -> str:
    """An HTML page, email or part of a page with its figures in the install's style. Running it again on the same
    document changes nothing."""
    display = display or current()
    if is_standard(display):
        return html
    if whole := _HTML.search(html, 0, 2000):
        if _DONE in html[whole.start() : html.find(">", whole.start())]:
            return html
        html = f'{html[: whole.end()]} {_DONE}="{display.numbers}"{html[whole.end() :]}'
    pieces = _TAG.split(html)
    skip, depth = None, 0  # inside this element, which is left alone, nested this deep
    figures: list[bool] = []  # for each open element, whether it holds a figure and nothing else
    names: list[str] = []
    for i, piece in enumerate(pieces):
        if i % 2 == 0:  # text between tags
            if skip or not piece or not any(c.isdigit() for c in piece):
                continue
            if figures and figures[-1] and (m := _BARE.match(piece)):
                new = m[1] + number(m[2], display) + m[3]
            else:
                new = text(piece, display)
            if new != piece:
                _keep_sortable(pieces, i)
                pieces[i] = new
            continue
        m = _NAME.match(piece)
        name = m[1].lower() if m else "script"
        if name in ("script", "style"):
            continue
        closing = piece.startswith("</")
        if skip:
            if name == skip and not piece.endswith("/>"):
                depth += -1 if closing else 1
                if not depth:
                    skip = None
            continue
        if closing:
            if name in names:  # an element closed for it, as </td> closes an open <p>
                while names.pop() != name:
                    figures.pop()
                figures.pop()
            continue
        if "title=" in piece or "aria-label=" in piece:
            pieces[i] = piece = _SPOKEN.sub(lambda a: a[1] + text(a[2], display) + a[3], piece)
        if name in _VOID or piece.endswith("/>"):
            continue
        if name in _SKIP or "data-verbatim" in piece:
            skip, depth = name, 1
            continue
        names.append(name)
        figures.append(_figure_only(piece) or (name in _INLINE and bool(figures) and figures[-1]))
    return "".join(pieces)


def _keep_sortable(pieces: list[str], i: int) -> None:
    """A table cell that is only a number keeps the plain one in data-sort, which tables.js sorts by."""
    if i == 0 or i + 1 >= len(pieces):
        return
    tag = pieces[i - 1]
    if not re.match(r"<td\b", tag) or "data-sort" in tag or not pieces[i + 1].startswith("</td"):
        return
    try:
        plain = float(unescape(pieces[i]).strip().replace(",", "").replace("\u2212", "-"))
    except ValueError:
        return
    pieces[i - 1] = f'{tag[:-1]} data-sort="{plain:.15g}">'
