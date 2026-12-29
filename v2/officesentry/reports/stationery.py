"""What an MSP's reports are printed on: the cover, the letter behind it, the paper, and the wording at the end.

``branding.Brand`` says whose report it is (name, logo, colour, contact line) and is needed on every page of the
portal. A ``Stationery`` is only needed where a report is drawn, so it's loaded there (``web/branding.py``'s
``stationery_for``, which ``templates/reports/_layout.html`` calls for the client the report is about). It's one JSON
setting for all clients (``KEY``) and one per client (``client_settings.STATIONERY_KEY``), which holds only what that
client has of its own: who the letter is to, its logo, its letter and its limit on liability.

Everything here is typed or uploaded by the MSP and ends up in documents its clients open, so ``clean`` runs on the way
in and on the way out: text is cut to its length and escaped by the templates like any other, a choice is one of its
options, and a picture is a PNG or JPEG or nothing. Words in ``{braces}`` are filled in by ``fill``, in one pass, so
a client whose name has braces in it can't bring in another.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, fields, replace

from .. import client_settings
from . import branding

KEY = "report_stationery"

LETTER_ON = {"reviews": "Reviews and evidence packs", "every": "Every client report"}
PAPERS = {"a4": "A4", "letter": "US Letter"}
SUMMARY_LOOKS = {"magazine": "Magazine", "number": "One number", "board": "Board paper"}
LETTER_CHOICES = {"": "As for all clients", "on": "With a letter", "off": "No letter"}

MAX_TEXT = 1200  # each notice
MAX_LETTER = 2500
LINE, LETTER_LINES, ROOMY_LINES = (
    88,
    34,
    18,
)  # letters a line holds; the most lines a page has room for, and in full size
SHORT = {"label": 30, "signer": 80, "signer_title": 80, "addressee": 80}
SHORT |= {"legal_name": 120, "number": 40, "place": 60, "address": 200, "tax": 40}
PICTURES = ("logo_on_colour", "signature", "client_logo")

FIRST = " The most important points come first, with the detail behind them after that."
LETTER = (
    "Please find enclosed the report we've prepared for {client}.\n\n"
    "{about}" + FIRST + " We read everything with "
    "read-only access, so nothing in your systems was changed.\n\n"
    "If anything is unclear, or you'd like to talk it through, please get in touch. We're happy to help."
)
ABOUT = "It shows how your Microsoft 365 is set up, what needs attention and what we suggest doing about it."


@dataclass(frozen=True)
class Notice:
    key: str
    title: str
    text: str  # what it says until the MSP writes its own
    on: bool  # whether reports carry it before anybody has chosen
    about: str


# A limit on liability speaks for the MSP in a way it hasn't agreed to yet, so it waits to be ticked. So does the
# note about prices, which only matters to those who show them.
NOTICES = (
    Notice(
        "confidential",
        "Confidentiality",
        "This document is confidential and was prepared for {client}. Share it only with people who need it.",
        True,
        "Who may read it.",
    ),
    Notice(
        "accuracy",
        "Accuracy",
        "This report describes what Microsoft 365 showed when the data was collected. Settings, accounts and licences "
        "change, so check anything important before acting on it.",
        True,
        "It was right on the day.",
    ),
    Notice(
        "estimates",
        "Prices and savings",
        "Prices and savings are estimates to help you plan. They aren't a quote, and what you pay depends on your "
        "agreement and renewal dates.",
        False,
        "Figures in money are a guide.",
    ),
    Notice(
        "liability",
        "Limit on liability",
        "This report is for information and relies on data supplied by Microsoft. It isn't a full security audit, a "
        "certification or legal advice. As far as the law allows, {company} isn't liable for loss caused by relying on "
        "it, or by anyone other than {client} using it. This doesn't limit any liability that can't be limited by law, "
        "and it doesn't change any agreement between {company} and {client}.",
        False,
        "What you do and don't answer for.",
    ),
)
BY_KEY = {n.key: n for n in NOTICES}


@dataclass(frozen=True)
class Stationery:
    letter_on: str = "reviews"  # which PDFs have the letter unless somebody says otherwise
    paper: str = "a4"
    summary_look: str = "magazine"  # styles.LOOKS
    label: str = "Confidential"  # at the foot of every page and on the cover
    logo_on_colour: str = ""  # data: URI, for a coloured cover; the usual logo sits on white there without it
    letter: bool = False
    letter_text: str = ""
    signer: str = ""
    signer_title: str = ""
    signature: str = ""  # data: URI
    notices: dict = field(default_factory=dict)  # key -> {"on": bool, "text": str}, only what was chosen
    legal_name: str = ""
    number: str = ""
    place: str = ""
    address: str = ""
    tax: str = ""
    # One client's own
    addressee: str = ""
    client_logo: str = ""

    def has(self, key: str) -> bool:
        return bool(self.notices.get(key, {}).get("on", BY_KEY[key].on))

    def text(self, key: str) -> str:
        """A notice's words, with its {placeholders}."""
        return self.notices.get(key, {}).get("text") or BY_KEY[key].text

    def said(self, client: str, company: str) -> list[tuple[str, str]]:
        """The notices a client's report ends with: (title, words)."""
        words = {"client": client, "company": self.legal_name or company}
        return [(n.title, fill(self.text(n.key), words)) for n in NOTICES if self.has(n.key)]

    def letter_paragraphs(
        self, client: str, company: str, report: str, about: str = "", empty: bool = False
    ) -> list[str]:
        """``about``: what this report covers, as a sentence (``papers.model.Paper.letter``). ``empty`` when it has
        nothing to show, so our own words don't promise its most important points."""
        words = {"client": client, "company": company, "report": report, "about": about or ABOUT}
        text = fill(self.letter_text or (LETTER.replace(FIRST, "") if empty else LETTER), words)
        return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]

    @property
    def long_letter(self) -> bool:
        """Set smaller, so it stays on its page."""
        return letter_lines(self.letter_text) > ROOMY_LINES

    @property
    def company_line(self) -> str:
        """The company details a business puts on its letters, as sentences; "" when none are filled in."""
        out = [self.legal_name] if self.legal_name else []
        if self.number:
            out.append(f"Registered in {self.place}, number {self.number}" if self.place else f"Company {self.number}")
        elif self.place:
            out.append(f"Registered in {self.place}")
        if self.address:
            out.append(f"Registered office: {self.address}")
        if self.tax:
            out.append(f"VAT or tax number: {self.tax}")
        return " ".join(f"{part.rstrip('.')}." for part in out)

    @property
    def css(self) -> str:
        """The rules a style sheet can't take from a variable: the paper's size."""
        if self.paper != "letter":
            return ""
        return "@page{size:letter}@page wide{size:letter landscape}:root{--sheet-w:215.9mm;--sheet-h:279.4mm}"


FIELDS = {f.name for f in fields(Stationery)}
CLIENT_FIELDS = (
    "addressee",
    "client_logo",
    "summary_look",
    "letter",
    "letter_text",
    "signer",
    "signer_title",
    "notices",
)


def fill(text: str, words: dict[str, str]) -> str:
    """``text`` with each {word} it knows filled in, once: what's filled in isn't looked at again."""
    return re.sub(r"\{(\w+)\}", lambda m: str(words.get(m[1], m[0])), text)


def tidy(text, limit: int) -> str:
    """Several paragraphs as typed, without the odd characters a paste brings (which some PDF readers show as boxes)."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c == "\n" or (c.isprintable() or c == "\t"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]


def letter_lines(text: str) -> int:
    """About how many lines a letter takes on the page, blank ones included."""
    return sum(max(1, -(-len(line) // LINE)) for line in text.split("\n"))


def picture(uri) -> str:
    """A stored picture if it's one Office Sentry stored, else nothing."""
    if not isinstance(uri, str) or not re.fullmatch(r"data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+", uri):
        return ""
    return uri


def clean(raw) -> dict:
    """The parts of ``raw`` that are a stationery's, each made safe; what isn't there is left out."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key, options in (
        ("letter_on", LETTER_ON),
        ("paper", PAPERS),
        ("summary_look", SUMMARY_LOOKS),
    ):
        if isinstance(raw.get(key), str) and raw[key] in options:
            out[key] = raw[key]
    for key, limit in SHORT.items():
        if isinstance(raw.get(key), str):
            out[key] = " ".join(tidy(raw[key], limit * 2).split())[:limit]
    if isinstance(raw.get("letter"), bool):
        out["letter"] = raw["letter"]
    if isinstance(raw.get("letter_text"), str):
        out["letter_text"] = tidy(raw["letter_text"], MAX_LETTER)
    for key in PICTURES:
        if key in raw:
            out[key] = picture(raw[key])
    if isinstance(raw.get("notices"), dict):
        notices = {}
        for key, said in raw["notices"].items():
            if key in BY_KEY and isinstance(said, dict):
                notices[key] = {"text": tidy(said.get("text"), MAX_TEXT)}
                if isinstance(said.get("on"), bool):  # without it: as usual (for one client, as for all of them)
                    notices[key]["on"] = said["on"]
        out["notices"] = notices
    return out


def parse(value: str | None) -> dict:
    """The parts in a stored value; none when it can't be read."""
    try:
        return clean(json.loads(value or "{}"))
    except ValueError:
        return {}


def load(conn, tenant_id: int | None = None) -> Stationery:
    """What reports are printed on, with one client's own parts when it names a client that has any."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (KEY,)).fetchone()
    stored = {k: v for k, v in parse(row["value"] if row else None).items() if k not in ("addressee", "client_logo")}
    shared = Stationery(**stored)
    if tenant_id is None:
        return shared
    out = with_own(shared, own(conn, tenant_id))
    return out if out.addressee else replace(out, addressee=writes_to(conn, tenant_id))


def own(conn, tenant_id: int) -> dict:
    """The parts one client has of its own."""
    key = client_settings.STATIONERY_KEY
    stored = parse(client_settings.own(conn, tenant_id, (key,)).get(key))
    return {k: v for k, v in stored.items() if k in CLIENT_FIELDS}


OWN_WORDS = {
    "addressee": "who it's written to",
    "client_logo": "its logo",
    "summary_look": "its Summary",
    "letter_text": "the letter",
    "signer": "who signs",
    "notices": "legal wording",
}


def own_words(mine: dict) -> str:
    """Which parts a client has of its own, for a settings row: "No letter, its logo"."""
    out = [LETTER_CHOICES["on" if mine["letter"] else "off"]] if "letter" in mine else []
    out += [words for key, words in OWN_WORDS.items() if mine.get(key)]
    said = ", ".join(out)
    return said[:1].upper() + said[1:]


def with_own(shared: Stationery, mine: dict) -> Stationery:
    """``shared`` with a client's own parts over it. A blank one follows the default. Somebody else signs with no
    signature, rather than with the usual person's."""
    changes = {k: v for k, v in mine.items() if k != "notices" and (v or k == "letter")}
    if mine.get("signer") and mine["signer"] != shared.signer:
        changes["signature"] = ""
        changes.setdefault("signer_title", "")
    if mine.get("notices"):
        changes["notices"] = {**shared.notices}
        for key, said in mine["notices"].items():
            changes["notices"][key] = {**shared.notices.get(key, {}), **{k: v for k, v in said.items() if v != ""}}
    return replace(shared, **changes)


def dump(parts: dict) -> str:
    return json.dumps(clean(parts), sort_keys=True)


def picture_uri(data: bytes) -> str | None:
    """An uploaded picture as it's stored, or None when it isn't a PNG or JPEG of a sensible size. A small file can
    unpack into a very large picture, which every PDF would then take the memory for."""
    uri, size = branding.logo_data_uri(data), branding.image_size(data)
    if uri is None or not size or not all(0 < side <= MAX_SIDE for side in size):
        return None
    return uri


MAX_SIDE = 4000  # pixels


def writes_to(conn, tenant_id: int) -> str:
    """Who a client's letters are to when nobody has said: its contact for reports, when it has one with a name."""
    rows = conn.execute("SELECT name FROM contacts WHERE tenant_id = ? LIMIT 2", (tenant_id,)).fetchall()
    return rows[0]["name"].strip()[: SHORT["addressee"]] if len(rows) == 1 else ""
