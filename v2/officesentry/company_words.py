"""The words for one company's own Office Sentry (``setup_guide.py``), where nobody is a client.

Every sentence in the portal is written for an MSP and its clients. ``company_words.json`` pairs those a company would
read with the same sentence for a company ("This client has no Intune" and "Your company has no Intune").

Only words Office Sentry wrote are ever changed, and only where they're written, never in a finished page:

* A template's own text and strings, when Jinja reads the template (``Words``). Each listed one keeps both versions, and
  ``pick`` says which as the page is made. Whatever a template is given (names from Microsoft 365, notes people typed,
  a stored page) isn't in the template, so none of this ever sees it.
* A fixed string in the code, such as a setting's name, where a template marks it with ``|ours`` (``said``). It has
  to be the whole of a listed string. Never mark a value that can hold somebody else's words.

Text the code puts together around names and figures, spreadsheets, CSV files and the API stay as they're written.

A file or a shared link can be read outside the company, by an insurer say, so those say "the company"
(``for_outside``). ``tests/test_company_words.py`` fails when a listed sentence is no longer in the code.
"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from flask.templating import Environment
from jinja2 import Template, nodes
from jinja2.visitor import NodeTransformer
from markupsafe import Markup

from . import formatting

WORDS = Path(__file__).with_name("company_words.json")
_WHOLE = 2  # up to this many words, a phrase has to be all that's between two tags
_ALONE = {"Client": "Company", "Clients": "Companies"}
_TAG = re.compile(r"(<[^>]*(?:>|$))")  # or as much of one as comes before a value
_BLOCK = re.compile(r"<(/?)(script|style|textarea)\b", re.I)
_SPOKEN = re.compile(r"""(\s(?:title|aria-label|placeholder|data-confirm|data-title|data-label)=")([^"]*)(")""")
_PARTS = re.compile(r"((?: |^)(?:·|&middot;|←|&larr;) |: |(?<!\s)\s+\()")  # "← All clients", "All clients (1)"
_ESCAPED = {"'": "(?:'|&#39;)", '"': '(?:"|&#34;|&quot;)'}
_OUTSIDE: ContextVar[bool] = ContextVar("read_outside", default=False)


@lru_cache(maxsize=1)
def words() -> dict[str, dict[str, str]]:
    """What's written for an MSP, and for a company: ``templates`` has phrases in the templates, ``code`` whole strings
    in the code."""
    return json.loads(WORDS.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _phrases() -> tuple[dict[str, str], list[tuple[str, str]]]:
    """(the short ones, looked up whole; the rest, longest first, so a sentence wins over a part of it)."""
    pairs = words()["templates"]
    short = {k: v for k, v in pairs.items() if len(k.split()) <= _WHOLE}
    return short, sorted(((k, v) for k, v in pairs.items() if k not in short), key=lambda p: -len(p[0]))


@lru_cache(maxsize=4096)
def _pattern(phrase: str) -> re.Pattern:
    """The phrase as a template may have it: wrapped over lines, and with its quotes escaped."""
    words = ["".join(_ESCAPED.get(c, re.escape(c)) for c in word) for word in phrase.split()]
    start = r"(?<!\w)" if phrase[0].isalnum() else ""
    end = r"(?!\w)" if phrase[-1].isalnum() else ""
    return re.compile(start + r"\s+".join(words) + end)


def _plain(piece: str) -> str:
    return " ".join(piece.replace("&#39;", "'").replace("&#34;", '"').replace("&quot;", '"').split())


@lru_cache(maxsize=4096)
def _reword(piece: str) -> str:
    """Words of ours, for a company."""
    if "lient" not in piece:
        return piece
    short, long = _phrases()
    parts = _PARTS.split(piece)
    for i, part in enumerate(parts):
        whole = _plain(part)
        if words := short.get(whole) or _ALONE.get(whole):
            parts[i] = _pattern(whole).sub(lambda _, w=words: w, part)
    piece = "".join(parts)
    plain = _plain(piece)
    for phrase, words in long:
        if phrase in plain:
            piece = _pattern(phrase).sub(lambda _, w=words: w, piece)
            plain = _plain(piece)
            if "lient" not in plain:
                break
    return piece


def _outside(words: str) -> str:
    return words.replace("your company", "the company").replace("Your company", "The company")


@contextmanager
def for_outside(outside: bool = True):
    """What's written meanwhile may be read outside the company."""
    token = _OUTSIDE.set(outside or _OUTSIDE.get())
    try:
        yield
    finally:
        _OUTSIDE.reset(token)


def pick(written: str, inside: str, outside: str) -> str:
    """A template's words, for whoever reads the page being made."""
    if not formatting.current().company:
        return written
    return outside if _OUTSIDE.get() or formatting.current().outside else inside


def pick_html(written: str, inside: str, outside: str) -> Markup:
    return Markup(pick(written, inside, outside))  # noqa: S704 (a template's own text, never a value)


def said(text: str) -> str:
    """A fixed string of our own, whole, as whoever reads it needs it; anything else as it is. Never call it with what
    may be a name or a note: one that's the same as a listed string would change."""
    if not formatting.current().company or not isinstance(text, str):
        return text
    inside = words()["code"].get(text, text)
    return pick(text, inside, _outside(inside))


def column(name: str) -> str:
    """A report table's heading, which is always the code's own."""
    return pick(name, _ALONE.get(name, name), _ALONE.get(name, name))


class _Rewriter(NodeTransformer):
    """A template whose listed words come in both versions. Its names, conditions and values stay as they are."""

    def __init__(self):
        self.block = ""  # inside this element's own text: a script stays as it is, a box to copy is for outside
        self.open = False  # in the middle of a tag

    def visit_TemplateData(self, node):
        inside = self._html(node.data)
        if inside == node.data:
            return node
        return _call("pick_html", node, node.data, inside, _outside(inside))

    def _html(self, data: str) -> str:
        done = []
        if self.open and ">" in data:  # the rest of a tag with a value in it
            rest, data = data.split(">", 1)
            done.append(_reword(rest) + ">")
            self.open = False
        self.open = data.rfind("<") > data.rfind(">") or self.open
        for i, piece in enumerate(_TAG.split(data)):
            if i % 2:
                if (m := _BLOCK.match(piece)) and not piece.endswith("/>"):
                    self.block = "" if m[1] else m[2].lower()
                piece = _SPOKEN.sub(lambda a: a[1] + _reword(a[2]) + a[3], piece)
            elif self.block in ("script", "style"):
                pass
            elif self.block == "textarea":
                piece = _outside(_reword(piece))
            else:
                piece = _reword(piece)
            done.append(piece)
        return "".join(done)

    def visit_Const(self, node):
        inside = _reword(node.value) if isinstance(node.value, str) else node.value
        if inside == node.value:
            return node
        return _call("pick", node, node.value, inside, _outside(inside))

    def visit_Compare(self, node):
        return node  # "All clients" compared with what the code calls it

    visit_Test = visit_Getitem = visit_Compare

    def visit_Pair(self, node):
        node.value = self.visit(node.value)
        return node

    def visit_Filter(self, node):
        if node.name in ("plural", "counted"):
            node.args = [_noun(a) for a in node.args]
        return self.generic_visit(node)

    def visit_CondExpr(self, node):
        if _is(node.expr1, "client") and _is(node.expr2, "clients"):
            node.expr1, node.expr2 = _noun(node.expr1), _noun(node.expr2)
        return self.generic_visit(node)

    def visit_Keyword(self, node):
        if node.key == "noun":
            node.value = _noun(node.value)
        return self.generic_visit(node)


def _is(node, value: str) -> bool:
    return isinstance(node, nodes.Const) and node.value == value


def _noun(node):
    """The bare word, which is changed only where it's plainly what's counted: elsewhere it's a role or a key."""
    for word, ours in (("client", "company"), ("clients", "companies")):
        if _is(node, word):
            return _call("pick", node, word, ours, ours)
    return node


def _call(name: str, node, *versions: str):
    args = [nodes.Const(v, lineno=node.lineno) for v in versions]
    return nodes.Call(
        nodes.ImportedName(f"{__name__}.{name}", lineno=node.lineno), args, [], None, None, lineno=node.lineno
    )


class _Page(Template):
    def render(self, *args, **kwargs):
        given = dict(*args, **kwargs)
        with for_outside(any(given.get(k) for k in ("pdf", "print_view"))):
            return super().render(given)


class Words(Environment):
    """Flask's templates, with both versions of every listed sentence."""

    template_class = _Page

    def _parse(self, source, name, filename):
        return _Rewriter().visit(super()._parse(source, name, filename))
