"""How a PDF is made: which of its styles, and with or without the covering letter and the legal wording.

A report's PDF is a Summary or a Detailed one. How the Summary looks is a setting (``Stationery.summary_look``), for
every client or for one, and the other looks can be asked for by name. The letter and the wording follow the same
settings until somebody says otherwise for one download, or for the reports an email carries.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

from . import styles
from .stationery import NOTICES, Stationery

SUMMARY, DETAILED = "summary", "detailed"
ABOUT = {SUMMARY: "What matters, in plain words", DETAILED: "Everything to do, with links"}


# What the settings call "Reviews and evidence packs": they have a cover page, and the letter with it, by themselves.
COVERED = (styles.REVIEW, "reports/scheme_pack.html", "reports/design.html")


@dataclass(frozen=True)
class Choice:
    """None, or "" for the style, is as usual."""

    style: str = ""  # SUMMARY, DETAILED or one look of the Summary (styles.LOOKS)
    letter: bool | None = None
    legal: bool | None = None

    def dump(self) -> str:
        said = {"style": self.style or None, "letter": self.letter, "legal": self.legal}
        said = {k: v for k, v in said.items() if v is not None}
        return json.dumps(said, sort_keys=True) if said else ""


def parse(value: str | None) -> Choice:
    """A stored choice; as usual when it can't be read."""
    try:
        raw = json.loads(value or "{}")
    except ValueError:
        return Choice()
    if not isinstance(raw, dict):
        return Choice()
    ticks = {k: raw[k] if isinstance(raw.get(k), bool) else None for k in ("letter", "legal")}
    return Choice(known(raw.get("style")), **ticks)


def known(style) -> str:
    return style if isinstance(style, str) and style in (SUMMARY, DETAILED, *styles.LOOKS) else ""


def look(own: Stationery, style: str) -> str:
    """The style that draws it: the look a Summary has for this client, or the one asked for."""
    if style in styles.STYLES:
        return style
    return own.summary_look if own.summary_look in styles.LOOKS else next(iter(styles.LOOKS))


def suffix(style: str) -> str:
    """What the file's name ends with, so a client's Summary and Detailed PDFs can sit in one folder."""
    return (
        ""
        if style == DETAILED
        else "-" + (styles.LOOKS[style].name.lower().replace(" ", "-") if style in styles.LOOKS else style)
    )


def has_letter(own: Stationery) -> bool:
    """Whether somebody has set the letter up, so it can be added to a PDF."""
    return own.letter or bool(own.letter_text or own.signer)


def client_of(context: dict):
    """The client a document is about, from what its template is given; None when it's about several, or nobody yet."""
    holders = [context.get(k) for k in ("report", "r", "sheet", "profile")]
    for one in (context.get("tenant"), *(getattr(h, "tenant", None) for h in holders)):
        if one is not None and _id(one):  # 0 and None are several clients together
            return one
    return None


def _id(tenant) -> int | None:
    try:
        return tenant["id"]
    except (KeyError, IndexError, TypeError):
        return getattr(tenant, "id", None)


def usual_letter(own: Stationery, covered: bool) -> bool:
    """Whether a PDF has the letter when nobody has said, from the settings."""
    return own.letter and (covered or own.letter_on == "every")


def usual_legal(own: Stationery) -> bool:
    return any(own.has(n.key) for n in NOTICES)


def printed_on(own: Stationery, choice: Choice) -> Stationery:
    """``own`` as this PDF uses it."""
    if choice.letter is not None:
        own = replace(own, letter=choice.letter, letter_on="every" if choice.letter else own.letter_on)
    if choice.legal is False:
        own = replace(own, notices={n.key: {"on": False} for n in NOTICES})
    elif choice.legal and not usual_legal(own):  # none is on, and it was asked for: the ones reports start with
        own = replace(
            own, notices={**own.notices} | {n.key: {**own.notices.get(n.key, {}), "on": n.on} for n in NOTICES}
        )
    return own


def drawn(own: Stationery, choice: Choice, template: str, given: dict, snap=None) -> tuple[str, dict]:
    """The template for a PDF and what it needs besides ``given``. A document with one design stays as it is, less
    or plus the letter and the wording. ``snap`` is for links (``styles.context``)."""
    if template in (styles.REVIEW, styles.TABLE):
        if client_of(given) is None:  # it's about several clients, so there's nobody to write to
            choice = replace(choice, letter=False)
        elif choice.letter is None:
            choice = replace(choice, letter=usual_letter(own, template in COVERED))
    style = look(own, choice.style)
    more = styles.context(style, template, given, snap)
    return styles.template(style, template), {**more, "choice": choice}


def emailed(row) -> Choice:
    """How a scheduled email's PDFs are made. One from before there was a choice had every detail, so it still does."""
    choice = parse(row["pdf"] if "pdf" in row.keys() else "")  # noqa: SIM118 - a sqlite row
    return choice if choice.style else replace(choice, style=DETAILED)


@dataclass(frozen=True)
class Question:
    """What a form asks about its PDFs, answered as things stand (``templates/_pdf_form.html``)."""

    style: str
    letter: bool
    legal: bool
    letter_ready: bool
    fresh: bool  # nobody has answered: the style follows who it goes to until somebody picks one


def question(stored: str, own: Stationery, covered: bool = True, saved: bool = False) -> Question:
    """``saved``: it's an email that's already set up, so no answer is how it was before it was asked."""
    now = parse(stored)
    style = now.style or (DETAILED if saved else SUMMARY)
    return Question(
        style,
        has_letter(own) and (usual_letter(own, covered) if now.letter is None else now.letter),
        usual_legal(own) if now.legal is None else now.legal,
        has_letter(own),
        fresh=not saved and not now.style,
    )


def from_form(form, own: Stationery, covered: bool = True) -> str:
    """The answers, to store. A tick left as the settings have it follows them when they change."""
    style = form.get("pdf_style")
    letter, legal = bool(form.get("pdf_letter")), bool(form.get("pdf_legal"))
    return Choice(
        style if style in (SUMMARY, DETAILED) else SUMMARY,
        letter=None if not has_letter(own) or letter == usual_letter(own, covered) else letter,
        legal=None if legal == usual_legal(own) else legal,
    ).dump()
