"""The styles a client report's PDF comes in, each for somebody different (``Style``).

A style has a template for the monthly review and one for a table report. What a table report says in each is made by
``owner.py`` (Summary) and ``detailed.py`` from the report itself, so they all show the same
figures. Everything else the app prints (checklists, forms and packs) has one design, ``reports/_layout.html``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import branding, cover_pictures, detailed, owner, paper_names, review_papers, stationery
from .paper_links import Links
from .papers import PAPERS
from .papers.model import COLOURS

STATIC = Path(__file__).parent.parent / "web" / "static"
MONTH = "It covers the past month: what got better, what still needs attention, and what we need from you."
REVIEW, TABLE = "reports/monthly_review.html", "reports/detail.html"


@dataclass(frozen=True)
class Style:
    key: str
    name: str
    reader: str  # who it's for, in a few words
    about: str


STYLES = {
    s.key: s
    for s in (
        Style("magazine", "Magazine", "For a client's owner", "A cover, the story in plain words, and what to decide."),
        Style("number", "One number", "For somebody with a minute", "One page: the main figure, and what to do."),
        Style("board", "Board paper", "For a directors' meeting", "Numbered, with each decision to agree and sign."),
        Style("detailed", "Detailed", "For whoever does the work", "What was found, what to do about it, and lists."),
    )
}


LOOKS = {k: s for k, s in STYLES.items() if k != "detailed"}  # what a Summary can look like


def template(style: str, usual: str) -> str:
    """The template that draws ``usual`` in a style, or ``usual`` when the style doesn't draw it."""
    kind = {REVIEW: "review", TABLE: "table"}.get(usual)
    return f"reports/styles/{style}_{kind}.html" if style in STYLES and kind else usual


def context(style: str, usual: str, given: dict, snap=None) -> dict:
    """What the style's template needs besides what the usual one is given. ``snap`` is the client's
    ``TenantSnapshot``, for links to what's named, or None where there are to be none."""
    if template(style, usual) == usual:
        return {}
    report = given["report"]
    if usual == TABLE and report.unavailable:
        about = {"letter_about": owner.would_show(report), "letter_empty": True}
        return about | _content(style, usual, given, snap)
    if usual == TABLE and report.key in PAPERS:
        return {"letter_about": PAPERS[report.key].letter} | _content(style, usual, given, snap)
    return {"letter_about": MONTH if usual == REVIEW else ""} | _content(style, usual, given, snap)


def _content(style: str, usual: str, given: dict, snap) -> dict:
    report = given["report"]
    people = given["people"]() if style in LOOKS and given.get("people") else {}
    if usual == REVIEW:
        month, msp = given.get("month_end"), given.get("msp", "")
        if style in LOOKS:
            return {"owner": paper_names.say(review_papers.owner(report, month, msp), people), "links": Links(snap)}
        sheet, read = review_papers.detailed(report, month, msp, Links(snap))
        return {"sheet": sheet, "month": read}
    if style in LOOKS:
        return {"owner": paper_names.say(owner.of(report), people), "links": Links(snap)}
    return {"sheet": detailed.of(report, Links(snap))}


# The Magazine is drawn for A4. US Letter is wider and 18 mm shorter: its cover and picture are fitted to that, and its
# pages have less white above and below.
LETTER = (
    "@page{margin-top:19mm;margin-bottom:14mm}@page cover{margin:0}.cover{height:279.4mm}"
    ".art{transform:scale(1.0281,.9407);transform-origin:0 0}.cover h1{top:32mm}.cover h1.large{font-size:75pt}"
    ".cover h1.huge{font-size:105pt}.deck{top:92mm}.huge + .deck{top:106mm}"
    ".tight h2:not(.lesser){font-size:42pt;margin-bottom:4mm}.tight .decision{margin-bottom:3.4mm;padding-top:2.6mm}"
    ".tight .list{margin-top:6mm}.tight .rows td,.tight .rows th{padding-top:1.3mm;padding-bottom:1.3mm}"
)


def css(brand, own: stationery.Stationery, wide: bool = False, magazine: bool = False) -> str:
    """The MSP's colour and paper, for a style's sheet: only validated colours, so it's safe inline."""
    page = ""
    if own.paper == "letter":
        page = f"@page{{size:letter{' landscape' if wide else ''}}}@page letter{{size:letter}}"
        page += LETTER if magazine else ""
    ink = cover_pictures.ink(brand.accent)
    behind = "".join(
        f".h-{c}-{n + 1}{{background:{branding.mix('#ffffff', chart, 0.1 + 0.4 * n / (detailed.SHADES - 1))}}}"
        for c, (_, chart) in COLOURS.items()
        for n in range(detailed.SHADES)
    )
    root = f":root{{--accent:var(--brand-ink);--deep:{ink.base};--deeper:{ink.deep};--mid:{ink.mid}}}"
    if wide:  # and how wide a column of a table is, where its paper says (papers.model.Block.widths)
        behind += "".join(f".w-{n}{{width:{n}%}}" for n in range(3, 91))
    return f"{page}{brand.css}{root}{behind if wide else ''}"
