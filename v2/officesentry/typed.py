"""What someone typed into a search, as words: how it's split, which words only join the others, how well a word fits a
name, and how close a misspelt one is.

Shared by the search index (``search_index.py``), what a search finds (``web/search.py``) and the jump box
(``web/jump.py``), so the same words find the same things in each. Nothing here knows about clients or who's asking.
"""

from __future__ import annotations

import re
import unicodedata

_SPLIT = re.compile(r"[^a-z0-9]+")
# Letters that aren't a plain one with a mark on it, so Unicode's decomposition leaves them as they are.
_PLAIN = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ð": "d", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th", "ı": "i"})


def fold(text: str) -> str:
    """Lower case, without accents and with a straight apostrophe, so "Zoe" finds Zoë and "lukasz" Łukasz."""
    text = text.lower()
    if text.isascii():
        return text
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return text.translate(_PLAIN).replace("\u2019", "'")


def words_of(text: str) -> list[str]:
    """The lower-case words of a name: each space-separated piece whole (so "contoso.example" matches a domain
    typed with its dot), then its parts between letters and digits."""
    out: list[str] = []
    for piece in fold(text or "").split():
        for word in (piece, *_SPLIT.split(piece)):
            if word and word not in out:
                out.append(word)
    return out


# Words that say nothing about what's looked for, so a question typed whole ("who hasn't used their licence", "it's
# Alfie from Contoso") finds what its other words do. The report lists' search has the same ones (LINKING in
# static/tables.js).
LINKING = frozenset(
    "a an and any are at been being can do does find for from has hasn't have haven't how i'm in is isn't it it's many "
    "much need needs no not of on our show still that the their there they this to what what's when where "
    "which who who's whose with without".split()
)


def tokens_of(q: str) -> list[str]:
    """The words typed, without those that only join the others ("mfa for contoso"). The last one stays, since it
    may be the start of a longer word ("contoso on", on the way to OneDrive)."""
    tokens = [t for t in (w.strip(",;") for w in fold(q).rstrip("? ").split()) if t]
    return [t for i, t in enumerate(tokens, 1) if i == len(tokens) or t not in LINKING]


def word_score(token: str, word: str) -> int:
    if word == token:
        return 3
    if word.startswith(token):
        return 2
    one = token[:-2] if token.endswith(("xes", "ches", "shes", "sses")) else token[:-1]
    if len(token) >= 3 and token.endswith("s") and word == one:  # "pcs", "mailboxes"
        return 2
    if len(token) >= 3 and token in word:
        return 1
    return 0


# -- Phone numbers ----------------------------------------------------------------------------------------

_PHONE = re.compile(r"^\+?[\d\s()-]+$")
PHONE_DIGITS = 4  # fewer say too little: the end of a number is what people read out


def phone_digits(q: str) -> str | None:
    """The digits to look for when what was typed could be a phone number, however it's spaced, or None. Numbers are
    stored with their country code, so 01632 960123, +44 (0)1632 960123 and 0044 1632 960123 all come to the part
    each has in common with +441632960123."""
    if not _PHONE.match(q.strip()):
        return None
    digits = re.sub(r"\D", "", q.replace("(0)", ""))
    if len(digits) > PHONE_DIGITS:  # four are the end of a number, as in "it ends 0123"
        digits = digits[2:] if digits.startswith("00") else digits.removeprefix("0")
    return digits if len(digits) >= PHONE_DIGITS else None


# -- Spelling ---------------------------------------------------------------------------------------------

SHORTEST = 4  # a shorter word has too many neighbours to guess from
LONG = 7  # a word this long may have two slips in it


def slips_allowed(token: str) -> int:
    """How many slips a typed word may have and still count as close: none for a short word, or one with a digit or
    anything but letters in it, where a neighbour is a different thing rather than a misspelling."""
    if len(token) < SHORTEST or not token.replace("'", "").isalpha():
        return 0
    return 2 if len(token) >= LONG else 1


def slips(token: str, word: str, most: int) -> int | None:
    """How many letters were missed, added, changed or swapped with their neighbour between the two, or None when
    it's more than ``most``. A four-letter word must at least start the same."""
    if token == word:
        return 0
    if abs(len(token) - len(word)) > most or (len(token) <= SHORTEST and token[0] != word[:1]):
        return None
    before: list[int] = []
    last = list(range(len(word) + 1))
    for i, a in enumerate(token, 1):
        row = [i]
        for j, b in enumerate(word, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (a != b))
            if i > 1 and j > 1 and a == word[j - 2] and token[i - 2] == b:
                cost = min(cost, before[j - 2] + 1)
            row.append(cost)
        if min(row) > most:
            return None
        before, last = last, row
    return last[-1] if last[-1] <= most else None


def pieces(token: str) -> list[str]:
    """Parts of the word of which a name within ``slips_allowed`` holds at least one, for the database to narrow the
    names down by: with one slip, one half is right; with two, one third is. Letters swapped across the cut spoil both
    halves, so the word with them swapped back is looked for as well."""
    n = slips_allowed(token) + 1
    if n == 1:
        return [token]
    cuts = [len(token) * i // n for i in range(n + 1)]
    out = [token[a:b] for a, b in zip(cuts, cuts[1:], strict=False)]
    out += [token[: c - 1] + token[c] + token[c - 1] + token[c + 1 :] for c in cuts[1:-1]]
    return out


def closeness(token: str, words) -> int | None:
    """The fewest slips between the word typed and one of a name's (0 when one holds it), or None when none is close."""
    if any(token in w for w in words):
        return 0
    most = slips_allowed(token)
    if not most:
        return None
    return min((s for w in words if (s := slips(token, w, most)) is not None), default=None)
