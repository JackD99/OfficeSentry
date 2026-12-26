"""Finding a specific report by what somebody types, in their words rather than ours: "logged in" finds sign-ins, and
"disabled user" a blocked account (``SAME``).

A word counts for most in a report's title, then among the words people use for it, then in its line, its family and
topic, and the detail report it comes from; and a rare word counts for more than one that half the library has. Reports
that have every word come first. When few do, those that only miss a little follow them (``Found.near``), so a question
typed whole finds something.

Entries of one family are found together, so a search answers with pages and not with every variation of the same one.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from math import log

from ...typed import LINKING, tokens_of, word_score, words_of
from ..registry import KEYWORDS, REPORTS, SOURCES
from .entry import ENTRIES, Entry, Family

NAME, WORDS, REST = 1.0, 0.75, 0.3
STARTS = 0.15  # the first word typed starts the title
WHOLE = 0.1  # a family's whole table, before its parts
COVERS = 0.6  # how much of the title was typed, at most
FEW = 5  # families with every word: with fewer than this, close ones are shown too
CLOSE = 0.6  # how much of what was typed a close one has, by how much each word tells

# What people call the same thing. Each group's words find each other, a notch below the word itself.
SAME = (
    ("account", "accounts", "user", "users", "people", "person", "staff", "member", "members", "employee", "employees"),
    ("blocked", "disabled", "off"),
    ("signin", "sign-in", "sign-ins", "signed", "sign", "login", "logins", "logon", "logged", "log"),
    ("guest", "guests", "external", "externals", "outsider", "outsiders", "outside"),
    ("admin", "admins", "administrator", "administrators", "privileged"),
    ("role", "roles", "rights", "privileges"),
    ("mfa", "2fa", "two-step", "multifactor", "multi-factor", "authenticator"),
    ("leaver", "leavers", "left", "ex-employee", "ex-employees", "offboarding"),
    ("starter", "starters", "joiner", "joiners", "onboarding"),
    ("licence", "licences", "licensed", "license", "licenses", "subscription", "subscriptions"),
    ("unused", "inactive", "stale", "dormant", "idle"),
    ("text", "texts", "sms", "phone", "call", "calls"),
    ("excluded", "exclusion", "exclusions", "exception", "exceptions", "exempt"),
    ("covered", "coverage", "covers", "protected"),
    ("legacy", "older", "old", "basic"),
    ("computer", "computers", "laptop", "laptops", "pc", "pcs", "device", "devices"),
    ("mobile", "mobiles", "phones", "tablets"),
    ("restore", "recover", "undelete", "restored"),
    ("spam", "junk", "phishing"),
    ("cost", "costs", "price", "spend", "spending", "money"),
    ("failed", "failing", "failure", "failures", "fail"),
    ("abroad", "foreign", "overseas", "country", "countries", "location", "locations"),
    ("never", "haven't", "hasn't", "without", "no"),
)
_SAME: dict[str, frozenset[str]] = {w: frozenset(group) for group in SAME for w in group}
ALIKE = 0.6


@dataclass
class Found:
    """Families, best first, each as its entries that match, best first."""

    exact: list[list[Entry]] = field(default_factory=list)  # with every word typed
    near: list[list[Entry]] = field(default_factory=list)  # with most of them


@dataclass
class _Index:
    words: dict[str, dict[str, float]]  # word -> {entry key: how much a match there counts}
    titles: dict[str, tuple[str, ...]]  # each entry's title, without the words that only join others


_indexes: dict[int, _Index] = {}  # by how many entries it was made from: they're all there before anybody searches


def _index() -> _Index:
    if (known := _indexes.get(len(ENTRIES))) is not None:
        return known
    index = _Index({}, {})
    for e in ENTRIES.values():
        within = f"{e.label} {e.family.title} {' '.join(f'{t.title} {t.category.title}' for t in e.topics)}"
        data = SOURCES[e.report].title if e.source else f"{REPORTS[e.report][0]} {KEYWORDS.get(e.report, '')}"
        rest = f"{e.about} {within} {data}"
        for text, weight in ((rest, REST), (e.words, WORDS), (e.title, NAME)):
            for word in words_of(text):
                index.words.setdefault(word, {})[e.key] = weight
        index.titles[e.key] = tuple(w for w in words_of(e.title) if w not in LINKING)
    _indexes.clear()
    _indexes[len(ENTRIES)] = index
    return index


def _matching(token: str) -> dict[str, float]:
    """How well each entry has a word, from 0 to 1."""
    alike = _SAME.get(token, frozenset())
    best: dict[str, float] = {}
    for word, entries in _index().words.items():
        score = max(word_score(token, word) / 3, ALIKE if word in alike else 0)
        if score > 0:
            for key, weight in entries.items():
                best[key] = max(best.get(key, 0), score * weight)
    return best


def _covered(tokens: list[str], title: tuple[str, ...]) -> float:
    """How much of a title was typed, in anybody's words."""
    if not title:
        return 0
    each = (max(1.0 if word_score(t, w) >= 2 else 0.4 if w in _SAME.get(t, ()) else 0 for t in tokens) for w in title)
    return sum(each) / len(title)


def search(q: str, among: Iterable[Entry]) -> Found:
    tokens = list(dict.fromkeys(tokens_of(q)))
    if not tokens:
        return Found()
    index, matches = _index(), [_matching(t) for t in tokens]
    size = len(index.titles) or 1
    # What a word tells: one that nothing has tells nothing, so a misspelt or stray one doesn't hide the rest.
    tells = [log(1 + size / len(m)) if m else 0 for m in matches]
    most = sum(tells)
    if not most:
        return Found()
    exact, near = {}, {}
    for e in among:
        has = [m.get(e.key, 0) for m in matches]
        points = sum(h * t for h, t in zip(has, tells, strict=True)) / most
        if not points:
            continue
        title = index.titles[e.key]
        points += COVERS * _covered(tokens, title)
        points += STARTS if title and word_score(tokens[0], title[0]) >= 2 else 0
        points += 0 if e.view.fewer_rows else WHOLE
        if all(has):
            exact[e.key] = points
        elif sum(t for h, t in zip(has, tells, strict=True) if h) >= CLOSE * most:
            near[e.key] = points
    out = Found(_families(exact))
    if len(out.exact) < FEW:
        shown = {id(f[0].family) for f in out.exact}
        out.near = [f for f in _families(near) if id(f[0].family) not in shown][: 2 * FEW]
    return out


def _families(points: dict[str, float]) -> list[list[Entry]]:
    found: dict[int, tuple[Family, list[Entry]]] = {}
    for key in sorted(points, key=lambda k: -points[k]):
        entry = ENTRIES[key]
        found.setdefault(id(entry.family), (entry.family, []))[1].append(entry)
    return [entries for _, entries in found.values()]
