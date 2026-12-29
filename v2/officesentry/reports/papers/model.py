"""How a report says what its two PDFs hold (``Paper``): the Summary for a client's owner, and the Detailed one for
whoever does the work.

The modules beside this one each have the papers of one area. A report without one still gets both PDFs, drawn from
its own figures and tables (``detailed.py``, ``owner.py``); a paper says it better. Nothing here counts anything: a
paper names the report's tables, columns and figures, and works from those alone.

Words that somebody reads can hold links: "[SharePoint admin centre](sharepoint)" opens that admin centre for the
client, by a name in ``microsoft_links.ADDRESSES``. Where there's no such page for the client, the words stay.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field

from ...text import plural
from .. import cover_pictures
from ..data_reports import DataReport, Section

# Behind white words, and in a chart. A job has one colour on its card, its heading and its bars.
COLOURS = {
    "red": ("#b93a16", "#d9480f"), "amber": ("#8a5a0c", "#c58a1e"), "teal": ("#0f766e", "#0f766e"),
    "blue": ("#2f5f8f", "#7fa3c7"), "slate": ("#4f6070", "#a3b0bd"), "critical": ("#9b1c12", "#c0261a"),
}  # fmt: skip
SEVERITIES = (  # as ``Section.flags`` has them
    ("critical", "Critical", "critical"),
    ("high", "High", "red"),
    ("medium", "Medium", "amber"),
    ("low", "Low", "blue"),
    ("info", "To know", "slate"),
)
AMOUNT = re.compile(r"[+£$€]?\s?([\d,]+(?:\.\d+)?)\s?(%|bytes|KB|MB|GB|TB)?")
UNITS = {"KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
WORDS = "No One Two Three Four Five Six Seven Eight Nine".split()


def amount(value) -> float | None:
    """The number a cell says: "£1,204.50", "68.0 GB", "12" or "88%"."""
    found = AMOUNT.fullmatch(str(value).strip())
    return float(found[1].replace(",", "")) * UNITS.get(found[2] or "", 1) if found else None


def blank(value) -> bool:
    return value is None or str(value).strip() in ("", "–", "None")


def number(n: int) -> str:
    """A number that starts a sentence."""
    return WORDS[n] if 0 <= n < len(WORDS) else f"{n:,}"


def in_words(n: int) -> str:
    """ "forty-eight", for a number under a thousand that has to be read as a word."""
    ones = [*(w.lower() for w in WORDS), *"ten eleven twelve thirteen fourteen fifteen sixteen".split()]
    ones += "seventeen eighteen nineteen".split()
    if n < 20:
        return ones[n]
    if n < 100:
        tens = "twenty thirty forty fifty sixty seventy eighty ninety".split()[n // 10 - 2]
        return f"{tens}-{ones[n % 10]}" if n % 10 else tens
    rest = f" and {in_words(n % 100)}" if n % 100 else ""
    return f"{ones[n // 100]} hundred{rest}"


def counted(n: int, noun: str) -> str:
    """ "Three people", "1 account" and so on, starting a sentence."""
    return f"{number(n)} {plural(n, noun).split(' ', 1)[1]}"


# -- Detailed -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    """One of the report's tables: a job to work through when it has ``do``, and otherwise something to look up.

    It's drawn as rows in two columns down the page (``name``, a small line ``under`` it, when, and a figure with a
    bar), which fits the most; or, with ``columns``, as a table across the page."""

    table: str  # its title in the report
    do: str = ""  # what to do, as a heading: "Empty the recycle bins"
    how: str = ""  # how, in a sentence or two, with links to where it's done
    title: str = ""  # a plainer heading than the report's own, for one with nothing to do
    short: str = ""  # for the links at the top of every page, when the heading is long
    colour: str = ""  # in COLOURS; by how serious its rows are when it isn't said
    worth: str | Callable[[DataReport], str] = ""  # a figure on its card: one of the report's by its label, or made
    noun: str = "item"  # what a row is, for a card with no such figure
    # A row. Parts of ``under`` are columns, or words with columns in them: "{Version} versions". One is left out
    # when the row has nothing in its columns. "{File:folder}" and "{File:name}" are a path's two halves, and
    # "{App>App ID}" says the one and opens the other.
    name: str = ""
    under: tuple[str, ...] = ()
    when: str = ""
    figure: str = ""
    columns: tuple[str, ...] = ()  # or these, as a table across the page
    widths: tuple[int, ...] = ()  # of those columns, in percent, when the usual won't do
    # The heading rows come under: a column ("Location" goes by its site), or "" for how serious they are.
    group: str = ""
    ungrouped: bool = False
    opens: tuple[tuple[str, str], ...] = ()  # links beside a group's name: (words, a kind in ``links.SITE_PAGES``)
    only: Callable[[dict], bool] | None = None  # the rows it's about, by {column: cell} and "flag"
    most: int = 0  # rows to print, and in each group, when the usual number is wrong
    each: int = 0
    facts: bool = False  # a label and its value side by side, not one under the other
    every: bool = False  # print all its columns, however many: a comparison without one says less


@dataclass(frozen=True)
class Where:
    """The table beside the answer on the first page: a row for each place or thing, and what each has of every job.
    A figure's shade is its share of the most, and it opens the job, or the page where that place is put right."""

    table: str
    name: str
    plain: tuple[tuple[str, str], ...] = ()  # (column, heading): figures that are only to know
    shaded: tuple[tuple[str, str, str, str], ...] = ()  # (column, heading, colour, opens: a job's table or a kind)
    title: str = "Where it is"
    most: int = 10


@dataclass
class Bit:
    """Some of what the main figure is made of."""

    label: str
    value: str
    amount: float
    colour: str  # in COLOURS, or "free" for what's left


@dataclass
class Answer:
    """The report's main figure, large, and what it's made of."""

    big: str  # "88% full"
    say: str = ""
    bits: list[Bit] = field(default_factory=list)
    said: tuple[str, ...] = ()  # the report's own figures this says, by label, so they aren't said again


# -- Summary --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Story:
    """The cover: a headline of two to four words, a sentence, and a picture that counts what the sentence counts."""

    headline: str
    deck: str
    picture: Callable[[cover_pictures.Ink], str] | None = None  # draws it in the MSP's colour
    inside: str = ""  # the headline of the story itself, on the next page

    @property
    def size(self) -> str:
        """How large its headline can be set."""
        long = max(map(len, self.headline.split()), default=0)
        if len(self.headline) <= 11 and long <= 6:
            return "huge"
        # Two lines at most, or it runs into the sentence under it: about twelve letters fit on one.
        return "large" if long <= 9 and len(textwrap.wrap(self.headline, 12)) <= 2 else "usual"


@dataclass
class Ask:
    """Something we suggest: what, why it's worth doing in the reader's terms, and what we need from them."""

    title: str
    why: str = ""
    you: str = ""


@dataclass
class Table:
    """A short list the reader would want to see, in their words. Give it every row, in order: as many are printed as
    there's room for, and ``cut`` says so."""

    title: str
    columns: tuple[str, ...]
    rows: list[tuple]
    cut: str = "{shown} of {all}. We can send you them all."
    most: int = 6

    def shown(self, room: int) -> list[tuple]:
        return self.rows[: min(room, self.most)]

    def said(self, room: int) -> str:
        shown = len(self.shown(room))
        return self.cut.format(shown=shown, all=f"{len(self.rows):,}") if shown < len(self.rows) else ""


@dataclass
class Owner:
    """What the Summary says, written for somebody who runs the business and doesn't work in IT."""

    story: Story
    lead: str = ""  # one sentence that would do on its own
    text: list[str] = field(default_factory=list)  # two to four short paragraphs: what it is, why it matters, what next
    figures: list[tuple[str, str, str]] = field(default_factory=list)  # up to four: (value, label, a few words)
    blocks: list[tuple[str, str, float, str]] = field(default_factory=list)  # to scale: (label, value, share, colour)
    asks: list[Ask] = field(default_factory=list)  # in order, three at most
    table: Table | None = None
    pull: str = ""  # a short line worth setting large, where there are no figures to show
    asking: str = "What we suggest"  # the heading over ``asks``
    asking_for: str = ""  # and a sentence under it
    feet: list[tuple[str, str]] = field(default_factory=list)  # the foot of the cover, when it isn't figures and asks
    # Short lists of what was done and what's still owed: a heading, up to four lines, and what else there is.
    lists: list[tuple[str, list[str], str]] = field(default_factory=list)
    then: tuple[str, list[Ask]] | None = None  # what the MSP recommends besides ``asks``, under a heading of its own
    typed: int = 0  # how many of ``text``, from the first, the MSP typed: their figures stay as they were typed

    @property
    def strip(self) -> list[Bit]:
        """The parts of a whole, for one bar."""
        return [Bit(label, value, share, colour) for label, value, share, colour in self.blocks]

    @property
    def long(self) -> bool:
        """Whether what's asked fills a page by itself, so the list has the next one."""
        return sum(len(a.title) * 2 + len(a.why) + len(a.you) for a in self.asks) > 1000

    @property
    def lines(self) -> list[tuple[str, str]]:
        """What's at the foot of the cover: up to two figures, and how much is asked of the reader."""
        if self.feet:
            return self.feet[:3]
        out = [(value, label) for value, label, _ in self.figures if len(value) <= 22][:2]
        if self.asks:
            n = len(self.asks)
            out.append((f"{number(n)} {'suggestion' if n == 1 else 'suggestions'}", "In the order we'd do them"))
        return out


class Read:
    """A report's own figures and rows, for a rule that writes about them. What it doesn't have is None or empty, and
    a rule that needs it gives up (returns None), so the PDF never says more than the report does."""

    def __init__(self, report: DataReport):
        self.report, self.facts = report, report.facts

    def said(self, label: str) -> str:
        """A figure as the report says it, by its label, or ""."""
        found = next((t for t in (*self.report.tiles, *self.report.highlights) if t.label == label), None)
        return str(found.value) if found else ""

    def count(self, label: str) -> int | None:
        """The whole number a figure is, or starts with ("26 of 55"), or None when it isn't one ("Not checked")."""
        found = re.match(r"([\d,]+)(?= of |$)", self.said(label))
        return int(found[1].replace(",", "")) if found else None

    def section(self, title: str) -> Section | None:
        return next((s for s in self.report.sections if s.title == title), None)

    def rows(self, title: str) -> list[dict]:
        """A table's rows as {column: cell}, with how serious each is as "flag"."""
        s = self.section(title)
        if s is None:
            return []
        flags = [*s.flags, *[None] * (len(s.rows) - len(s.flags))]
        return [dict(zip(s.columns, row, strict=True)) | {"flag": f} for row, f in zip(s.rows, flags, strict=True)]


@dataclass(frozen=True)
class Paper:
    # What it covers, as a sentence for the covering letter: "It shows who your phones ring, and when nobody answers."
    letter: str = ""
    blocks: tuple[Block, ...] = ()  # jobs in the order to do them, then what there is to look up
    before: str = ""  # said before the work starts
    where: Where | None = None
    answer: Callable[[Read], Answer | None] | None = None
    figures: tuple[str, ...] | None = None  # which of its figures the first page has, by label; None for all of them
    chart: bool = True  # False: the Detailed PDF leaves out the report's chart, because its answer says it already
    beside: tuple[str, ...] = ()  # tables only the spreadsheet has, because they say the same thing another way
    elsewhere: tuple[str, ...] = ()  # tables whose rows without a job here are all in another table's job
    owner: Callable[[Read], Owner | None] | None = None
