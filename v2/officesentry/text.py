"""Counted nouns for summaries people read: "1 admin", "3 admins", never "3 admin(s)"."""

from __future__ import annotations

import html
import re
import unicodedata

# Words whose plural doesn't follow the endings below.
IRREGULAR = {
    "person": "people",
    "mailbox": "mailboxes",
    "policy": "policies",
    "library": "libraries",
    "child": "children",
    "team or group": "teams and groups",
    "file or folder": "files and folders",
}


def nouns(n: int, noun: str, many: str | None = None) -> str:
    """The noun to go with ``n``: ``nouns(2, "policy")`` is "policies". ``many`` overrides the plural."""
    if n == 1:
        return noun
    if many:
        return many
    if noun in IRREGULAR:
        return IRREGULAR[noun]
    # Only the last word changes: "mail domain" -> "mail domains", "app registration" -> "app registrations".
    head, _, last = noun.rpartition(" ")
    lead = head + " " if head else ""
    if last.endswith("y") and last[-2:-1] not in "aeiou":
        return lead + last[:-1] + "ies"
    if last.endswith(("s", "x", "z", "ch", "sh")):
        return lead + last + "es"
    return lead + last + "s"


def readable(value: bytes | None, length: int) -> str:
    """A column read as ``CAST(... AS BLOB)`` as text of ``length`` bytes at most, whatever is in it. SQLite keeps
    anything in any column, and reading text that isn't UTF-8 as it is fails."""
    text = (value or b"")[:length].decode("utf-8", "replace")
    return text + "…" if len(value or b"") > length else text


def plural(n: int, noun: str, many: str | None = None) -> str:
    """``plural(3, "admin")`` is "3 admins"; ``plural(1, "admin")`` is "1 admin"."""
    return f"{n} {nouns(n, noun, many)}"


def counted(n: int, noun: str, many: str | None = None) -> str:
    """``plural`` for counts that run into thousands: ``counted(12500, "sign-in")`` is "12,500 sign-ins"."""
    return f"{n:,} {nouns(n, noun, many)}"


def verb(n: int, one: str, many: str) -> str:
    """The verb that agrees with ``n``: ``verb(n, "is", "are")``."""
    return one if n == 1 else many


# Finding subjects for settings that apply to the whole tenant rather than one account.
WHOLE_ORGANISATION = ("Tenant", "Organisation")


def subject_label(subject: str) -> str:
    """A finding's subject as a client reads it: "Whole organisation" rather than "Tenant"."""
    return "Whole organisation" if subject in WHOLE_ORGANISATION else subject


def day(iso: str | None) -> str:
    """ "1 Oct 2026" for an ISO date or timestamp, for text people read; "?" when there's none."""
    if not iso or len(iso) < 10 or not iso[:4].isdigit():
        return iso or "?"
    from datetime import date

    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d.day} {d:%b %Y}"


def every(n: int, noun: str, many: str | None = None, start: bool = False) -> str:
    """ "all 4 domains", or "the 1 domain" when there's only one. ``start`` capitalises it to open a sentence."""
    text = f"the 1 {noun}" if n == 1 else f"all {n} {nouns(n, noun, many)}"
    return text[0].upper() + text[1:] if start else text


def listed(names: list[str], most: int = 3) -> str:
    """``A, B and C``, or the first ``most`` and how many more."""
    if len(names) > most:
        return f"{', '.join(names[:most])} and {len(names) - most:,} more"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if names else ""


def duration(seconds: float) -> str:
    """How long, roughly, for text people read: "40 seconds", "12 minutes", "5 hours", "3 days"."""
    seconds = max(0, int(seconds))
    for unit, size, below in (("second", 1, 60), ("minute", 60, 3600), ("hour", 3600, 2 * 86400)):
        if seconds < below:
            return plural(seconds // size, unit)
    return plural(seconds // 86400, "day")


def one_line(text: str) -> str:
    """A name someone typed or imported, on one line: line breaks, tabs and runs of spaces become one space and
    other control characters go. A client's name goes into email subjects, which can't hold a line break."""
    return " ".join("".join(c for c in text if c.isspace() or unicodedata.category(c) != "Cc").split())


def fold(text: str) -> str:
    """``text`` as it sorts: without case or accents, so "Åsa" comes before "Bea" rather than after "Zoe"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


# A tag that never closes is read once, so a long message of them stays quick.
_TAGS = re.compile(r"<(script|style)\b.*?(?:</\1\s*>|\Z)|<[^<>]+>", re.IGNORECASE | re.DOTALL)
_SPACE = re.compile(r"\s+")


def plain_text(message, limit: int = 300) -> str:
    """HTML (an automatic reply, a mail tip) as one line of plain text, cut at ``limit`` characters."""
    if not isinstance(message, str):
        return ""
    text = _SPACE.sub(" ", html.unescape(_TAGS.sub(" ", message))).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def lower_first(text: str) -> str:
    """A check's summary inside a sentence: "MFA is not enforced" keeps its capital, "No files..." doesn't."""
    text = text.strip().rstrip(".")
    if not text or text[0].islower() or (len(text) > 1 and text[1].isupper()):
        return text
    return text[0].lower() + text[1:]
