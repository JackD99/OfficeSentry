"""Finding a specific report by what somebody types, in their words rather than ours: "logged in" finds sign-ins, and
"disabled user" a blocked account (``SAME``).

A word counts for most in a report's title, then among the words people use for it, then in its line, its family and
topic, and the detail report it comes from; and a rare word counts for more than one that half the library has. A word
finds its other endings too ("forwarded", "forwarding"), but not a longer word that only starts the same, unless it's
the last one, which may still be being typed. Reports that have every word come first, with any that miss one and still
fit better (``Found.exact``). When few do, those that only miss a little follow them (``Found.near``), so a question
typed whole finds something.

Entries of one family are found together, so a search answers with pages and not with every variation of the same one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from math import log

from ...typed import LINKING, fold, slips, slips_allowed, tokens_of, words_of
from ..registry import KEYWORDS, REPORTS, SOURCES
from .entry import ENTRIES, Entry, Family
from .jobs import JOBS
from .retired import RETIRED

NAME, WORDS, REST = 1.0, 0.8, 0.3
WAS = 0.6  # the name of a report that was folded into it
STARTS = 0.05  # the first word typed starts the title
WHOLE = 0.1  # a family's whole table, before its parts
COVERS = 0.5  # how much of the title was typed, at most
DENIES = 0.15  # "without antivirus" is about what isn't there, and so is the report
PICKED = 0.15  # one that somebody chose for a job (jobs.py)
LOGS = 0.2  # what changed comes after how things are now, unless a question is about a change
FEW = 5  # families with every word: with fewer than this, close ones are shown too
CLOSE = 0.5  # how much of what was typed a close one has, by how much each word tells

# Words of a question that say nothing about which report answers it, besides those every search leaves out (LINKING).
ASKING = frozenset(
    "i we us me my you your he she him her them someone somebody please about get got getting have had having would "
    "could should will actually really tomorrow today now one some thing things tell give see want know help report "
    "reports company client their's too more also enabled setup set nobody but if or than into over just by up was "
    "were".split()
)
FILLING = frozenset(
    "within days day each every all day-by-day whose switched turned".split()
)  # and of a title, that nobody types
DENYING = frozenset(
    "no not never without isn't aren't hasn't haven't don't doesn't can't missing off unused nobody".split()
)

CHANGING = frozenset(
    "change changed changes who's when added removed deleted gave given made turned switched reset history yesterday "
    "log logs audit did created overnight invited approved wiped".split()
)
# "Who deleted it" is a question about a change, and "who is" isn't.
DID = re.compile(
    r"\bwho (?:has )?(?:changed|deleted|removed|added|created|gave|made|reset|blocked|invited|approved|wiped|"
    r"(?:switched|turned) (?:on|off))\b"
)
EVERYWHERE = re.compile(r"\b(?:microsoft|office|ms)[ -]?365\b|\bm365\b|\bo365\b")  # what every report is about

# What's said in several words, as the word the reports use.
PHRASES = tuple(
    (re.compile(rf"\b(?:{said})\b"), meant)
    for said, meant in (
        ("out of office|ooo", "automatic reply"),
        ("one drive", "onedrive"),
        ("share point", "sharepoint"),
        ("get (?:it |them |this )?back", "restore"),
        ("ex[ -](?:staff|employees?|users?)|former (?:staff|employees?)", "leavers"),
        ("(?:about to|going to|due to) (?:expire|end|run out)|expir(?:ing|es) soon", "ending"),
        ("(?:sign|signed|log|logged)[- ]?(?:ins?|ons?)", "signin"),
        ("(?:out of|past|no longer) support(?:ed)?|end of life|no more (?:security )?(?:updates|fixes)", "unsupported"),
        ("(?:run|runs|running) out", "ending"),
        ("last (?:week|month|night)", ""),
    )
)

# What people call the same thing. Each group's words find each other, a notch below the word itself. The endings of a
# word (``_stem``) needn't be spelt out.
SAME = (
    ("account", "user", "people", "person", "staff", "member", "employee"),
    ("blocked", "disabled", "off"),
    ("guest", "external", "outsider", "outside"),
    ("admin", "administrator", "privileged"),
    ("role", "rights", "privileges"),
    ("mfa", "2fa", "two-step", "multifactor", "multi-factor", "authenticator"),
    ("leaver", "left", "ex-employee", "offboarding", "ex"),
    ("starter", "joiner", "onboarding"),
    ("licence", "licensed", "license", "subscription"),
    ("unused", "inactive", "stale", "dormant", "idle", "quiet"),
    ("text", "sms", "phone", "call"),
    ("excluded", "exclusion", "exception", "exempt"),
    ("covered", "coverage", "protected"),
    ("legacy", "older", "old", "basic", "outdated"),
    ("computer", "laptop", "pc", "device", "machine", "desktop"),
    ("mobile", "phones", "tablets", "handset"),
    ("restore", "recover", "undelete", "restored", "back"),
    ("spam", "junk", "phishing"),
    ("cost", "price", "spend", "money", "pay", "paying", "paid"),
    ("failed", "failing", "failure", "fail", "bouncing", "bounced"),
    ("abroad", "foreign", "overseas", "country", "location"),
    ("expire", "expiring", "ending", "ends", "end", "expiry", "renew"),
    ("waste", "wasted", "wasting", "unused", "spare"),
    ("mail", "email", "mailbox"),
    ("patch", "updates", "update"),
    ("antivirus", "anti-virus", "av", "defender"),
    ("encrypted", "encryption", "bitlocker", "unencrypted"),
    ("server", "vm", "vms", "virtual"),
    ("stuck", "waiting", "held"),
    ("read", "open", "access", "reach"),
    ("everyone", "everybody", "anyone", "anybody"),
    ("change", "changed", "edited", "modified"),
    ("suspicious", "odd", "dodgy", "strange", "check"),
    ("enforced", "stops", "enforce"),
    ("full", "space", "storage", "size"),
    ("slow", "speed", "start"),
    ("group", "list"),
    ("replace", "replacement", "refresh"),
    ("use", "uses", "used", "using"),
    ("deleted", "removed", "gone"),
    ("unassigned", "spare"),
)
ALIKE = 0.6
AS_GOOD = 0.85
RAREST = 4.0  # what a word tells, at most: a rare one may only be a name
ENDINGS = (("ies", "y"), ("er", ""), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""), ("e", ""))


@lru_cache(maxsize=20_000)  # words people type are kept too, so it has to stop somewhere
def _stem(word: str) -> str:
    """A word without its ending, so "forwards", "forwarded" and "forwarding" are one."""
    word = word.replace("'s", "").strip("'")
    if len(word) < 4 or not word.isalpha():
        return word
    word = word.removesuffix("s") if word.endswith("s") and not word.endswith(("ss", "us")) else word
    for ending, instead in ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 2:
            word = word.removesuffix(ending) + instead
            break
    return word[:-1] if len(word) > 4 and word[-1] == word[-2] and word[-1] not in "ls" else word


_SAME: dict[str, frozenset[str]] = {}
for _group in SAME:
    for _word in {_stem(w) for w in _group}:
        _SAME[_word] = _SAME.get(_word, frozenset()) | {_stem(w) for w in _group}


def _fits(token: str, word: str, last: bool) -> float:
    """How well a typed word fits one of a report's, from 0 to 1. The last one typed may be the start of a word."""
    if word == token:
        return 1
    stem, other = _stem(token), _stem(word)
    if stem == other:
        return 0.95
    if last and len(token) >= 2 and word.startswith(token):
        return 0.7
    return ALIKE if other in _SAME.get(stem, ()) else 0


@dataclass
class Found:
    """Families, best first, each as its entries that match, best first."""

    exact: list[list[Entry]] = field(default_factory=list)  # with every word typed, or that fit better than those
    near: list[list[Entry]] = field(default_factory=list)  # with most of them


@dataclass
class _Index:
    words: dict[str, dict[str, float]]  # word -> {entry key: how much a match there counts}
    titles: dict[str, tuple[str, ...]]  # each entry's title, without the words that only join others
    denies: frozenset[str]  # entries about what isn't there


_indexes: dict[int, _Index] = {}  # by how many entries it was made from: they're all there before anybody searches


def _plainly(text: str) -> str:
    text = fold(text)
    for said, meant in PHRASES:
        text = said.sub(meant, text)
    return text


def _index() -> _Index:
    if (known := _indexes.get(len(ENTRIES))) is not None:
        return known
    index, denies = _Index({}, {}, frozenset()), set()
    was: dict[str, str] = {}
    for r in RETIRED.values():
        was[r.into] = f"{was.get(r.into, '')} {r.title} {r.words}"
    for e in ENTRIES.values():
        within = f"{e.label} {e.family.title} {' '.join(f'{t.title} {t.category.title}' for t in e.topics)}"
        data = SOURCES[e.report].title if e.source else f"{REPORTS[e.report][0]} {KEYWORDS.get(e.report, '')}"
        rest = f"{e.about} {within} {data}"
        for text, weight in ((rest, REST), (was.get(e.key, ""), WAS), (e.words, WORDS), (e.title, NAME)):
            for word in words_of(_plainly(text)):
                index.words.setdefault(word, {})[e.key] = weight
        index.titles[e.key] = tuple(
            w for w in words_of(_plainly(e.title)) if w not in LINKING | ASKING | FILLING | DENYING and not w.isdigit()
        )
        if DENYING & {*words_of(f"{e.label} {e.title}")}:
            denies.add(e.key)
    index.denies = frozenset(denies)
    _indexes.clear()
    _indexes[len(ENTRIES)] = index
    return index


def _matching(token: str, last: bool) -> dict[str, float]:
    """How well each entry has a word, from 0 to 1."""
    best: dict[str, float] = {}
    for word, entries in _index().words.items():
        if (score := _fits(token, word, last)) > 0:
            for key, weight in entries.items():
                best[key] = max(best.get(key, 0), score * weight)
    return best


def _spelt(token: str, last: bool) -> str:
    """The word somebody meant by one that nothing has: the closest a report has, the commonest of those."""
    if (most := slips_allowed(token)) == 0 or _matching(token, last):
        return token
    close = [(n, -len(has), w) for w, has in _index().words.items() if (n := slips(token, w, most)) is not None]
    return min(close)[2] if close else token


def _covered(tokens: list[str], title: tuple[str, ...]) -> float:
    """How much of a title was typed, in anybody's words."""
    if not title:
        return 0
    return sum(max(_fits(t, w, False) for t in tokens) for w in title) / len(title)


def search(q: str, among: Iterable[Entry]) -> Found:
    q = _plainly(q)
    typed = list(dict.fromkeys(tokens_of(EVERYWHERE.sub(" ", q)) or tokens_of(q)))
    tokens = [t for t in typed if t not in ASKING and t not in LINKING] or typed
    if not tokens:
        return Found()
    tokens = [_spelt(t, t == typed[-1]) for t in tokens]
    index, matches = _index(), [_matching(t, t == typed[-1]) for t in tokens]
    size = len(index.titles) or 1
    # What a word tells: one that nothing has tells nothing, so a misspelt or stray one doesn't hide the rest.
    tells = [min(log(1 + size / len(m)), RAREST) if m else 0 for m in matches]
    most = sum(tells)
    if not most:
        return Found()
    words = set(q.rstrip("? ").split())
    denied, changed = bool(DENYING & words), bool(CHANGING & words)
    did = bool(DID.search(q))
    picked = {k for job in JOBS for k in job.entries}
    exact, near = {}, {}
    for e in among:
        has = [m.get(e.key, 0) for m in matches]
        points = sum(h * t for h, t in zip(has, tells, strict=True)) / most
        if not points:
            continue
        title = index.titles[e.key]
        points += COVERS * _covered(tokens, title) * points
        points += STARTS if title and _fits(tokens[0], title[0], False) >= ALIKE else 0
        points += 0 if e.view.fewer_rows else WHOLE
        points += DENIES if denied and e.key in index.denies else 0
        points += PICKED if e.key in picked else 0
        if e.category.key == "activity":
            points += LOGS if did else 0 if changed else -LOGS
        if all(h or not t for h, t in zip(has, tells, strict=True)):
            exact[e.key] = points
        elif sum(t for h, t in zip(has, tells, strict=True) if h) >= CLOSE * most:
            near[e.key] = points
    if exact:  # one that misses a word, and still fits about as well as the best of those that have them all
        enough = AS_GOOD * max(exact.values())
        exact |= {k: p for k, p in near.items() if p > enough}
    out = Found(_families(exact))
    if len(out.exact) < FEW:
        shown = {id(f[0].family) for f in out.exact}
        out.near = [f for f in _families(near) if id(f[0].family) not in shown][: 2 * FEW]
    return out


READY = 0.55  # how well one to send a client fits before a search names it
READY_MOST = 3


def ready(q: str, found: Found, keys: Iterable[str]) -> list[str]:
    """The reports made to be sent to a client that answer the same question, best first, for above what a search finds
    in the library: by their own names, and by the rows the best of the library's are from."""
    tokens = [t for t in dict.fromkeys(tokens_of(EVERYWHERE.sub(" ", _plainly(q)))) if t not in ASKING | LINKING]
    behind: dict[str, float] = {}
    for n, (best, *_) in enumerate(found.exact[:FEW]):
        behind[best.report] = max(behind.get(best.report, 0), 0.6 - 0.1 * n)
    points = {}
    for key in keys:
        title = tuple(w for w in words_of(_plainly(REPORTS[key][0])) if w not in LINKING | ASKING)
        named = sum(max((_fits(t, w, t == tokens[-1]) for w in title), default=0) for t in tokens)
        points[key] = behind.get(key, 0) + (named / len(tokens) if tokens else 0)
    return sorted((k for k, p in points.items() if p >= READY), key=lambda k: -points[k])[:READY_MOST]


def _families(points: dict[str, float]) -> list[list[Entry]]:
    found: dict[int, tuple[Family, list[Entry]]] = {}
    for key in sorted(points, key=lambda k: -points[k]):
        entry = ENTRIES[key]
        found.setdefault(id(entry.family), (entry.family, []))[1].append(entry)
    return [entries for _, entries in found.values()]
