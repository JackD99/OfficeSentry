"""Reads the figures off a page as a person does, and finds those that share a name and not a number."""

from __future__ import annotations

import re
from collections import defaultdict
from html.parser import HTMLParser

VOID = {"br", "img", "input", "meta", "link", "hr", "col", "source", "wbr", "path", "circle", "rect", "line", "use"}
UNSEEN = {"script", "style", "svg", "head"}
PARTS = {"label": "label", "value": "value", "foot": "foot", "note": "foot"}
# A number as printed: "1,204", "£4,310.00", "-£12.30", "84.1%", "1.39 TB"
NUMBER = re.compile(r"^([-+−]?)\D{0,2}(\d[\d,]*(?:\.\d+)?)\s?(%|[KMGT]B)?")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list[tuple[str, bool]] = []  # each element we're in, and whether nobody sees what's in it
        self.figures: list[tuple[str, str]] = []
        self.rows: list[list[tuple[str, str]]] = []  # every table row as (the column's name on a phone, what it says)
        self.tile: dict | None = None
        self.cell: list | None = None

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        hidden = tag in UNSEEN or "sr-only" in classes or (bool(self.open) and self.open[-1][1])
        self.open.append((tag, hidden))
        depth = len(self.open)
        if self.tile is None and {"tile", "kpi"} & set(classes) and tag != "tr":
            # An email's tiles have no classes inside them: a cell with a line each for its name, number and words
            self.tile = {"at": depth, "label": "", "value": "", "foot": "", "part": None, "email": tag == "td", "n": 0}
        elif self.tile:
            part = next((PARTS[c] for c in classes if c in PARTS), None)
            if self.tile["email"] and tag == "div":
                part, self.tile["n"] = ("label", "value", "foot")[min(self.tile["n"], 2)], self.tile["n"] + 1
            if part:
                self.tile["part"] = (part, depth)
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.cell = [depth, attrs.get("data-label") or "", "", False]
        elif "sevbar" in classes and self.cell:
            self.cell[3] = True  # findings by severity, a number each: what they come to is what other pages say

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        while self.open:
            depth = len(self.open)
            closed, _ = self.open.pop()
            if self.tile and self.tile["part"] and self.tile["part"][1] == depth:
                self.tile["part"] = None
            if self.tile and self.tile["at"] == depth:
                self.figures.append((_words(self.tile["label"]), _words(self.tile["value"])))
                self.tile = None
            if self.cell and self.cell[0] == depth:
                said = _words(self.cell[2])
                self.rows[-1].append((self.cell[1], str(sum(map(int, said.split()))) if self.cell[3] else said))
                self.cell = None
            if closed == tag:
                break

    def handle_data(self, data):
        if self.open and self.open[-1][1]:
            return
        if self.tile and self.tile["part"]:
            self.tile[self.tile["part"][0]] += data
        if self.cell:
            self.cell[2] += f" {data} " if self.cell[3] else data


def _words(text: str) -> str:
    return " ".join(text.split())


def read(html: str) -> tuple[list[tuple[str, str]], list[list[tuple[str, str]]]]:
    """A page's headline figures as (name, what it says), and its tables' rows as (column, what it says)."""
    page = _Page()
    page.feed(html)
    return page.figures, page.rows


def number(said) -> str | None:
    """The number a figure gives, however it's printed (£640.60 and 640.6 are one), or None when it gives none."""
    found = NUMBER.match(str(said).strip())
    if not found:
        return None
    sign, digits, unit = found.groups()
    return f"{'-' if sign in ('-', '−') else ''}{float(digits.replace(',', '')):g}{unit or ''}"


class Figures:
    """Every figure seen, by whom it's about and its name. ``clashes`` are the names that gave two answers."""

    def __init__(self):
        self.seen: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    def add(self, about: str, name: str, said, where: str) -> None:
        if name and (n := number(said)) is not None:
            self.seen[about, name.casefold()][n].append(where)

    def clashes(self, apart: dict[str, str]) -> list[str]:
        """``apart`` are the names that may differ, with the reason."""
        return [
            f"{about}, {name!r}: " + "; ".join(f"{n} on {', '.join(sorted(set(w))[:4])}" for n, w in said.items())
            for (about, name), said in sorted(self.seen.items())
            if len(said) > 1 and name not in apart
        ]
