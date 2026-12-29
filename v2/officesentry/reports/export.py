"""Report exports: XLSX (always) and PDF (when WeasyPrint is installed)."""

from __future__ import annotations

import functools
import io
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from .. import memory, numerals
from ..text import subject_label
from .monthly_review import Report
from .summary import LEFT_OUT, NOT_CHECKED
from .workbook import Book, Cover


def pdf_available() -> bool:
    try:
        import weasyprint  # noqa: F401
    except (ImportError, OSError):  # OSError: missing pango/cairo system libraries
        return False
    return True


# The only files a PDF may load: the report stylesheet, fonts and icons shipped with the app.
STATIC_DIR = (Path(__file__).resolve().parent.parent / "web" / "static").resolve()


def allowed_url(url: str) -> bool:
    """True for ``data:`` URIs and files inside STATIC_DIR. Everything else (other files, http(s),
    ftp, other hosts' file shares) is refused, so a slip that lets tenant data into PDF HTML can't
    read /keys/secrets.json or reach the network from the server."""
    scheme = url.split(":", 1)[0].lower() if ":" in url else ""
    if scheme == "data":
        return True
    if scheme != "file":
        return False
    parts = urlsplit(url)
    if parts.netloc not in ("", "localhost"):
        return False
    try:
        path = Path(url2pathname(unquote(parts.path))).resolve()
    except (OSError, ValueError):
        return False
    return path.is_relative_to(STATIC_DIR) and path.is_file()


@functools.lru_cache(maxsize=16)
def _unpacked_font(path: str, mtime: float) -> bytes:
    """A shipped WOFF2 font as plain OpenType, unpacked once per process. WeasyPrint unpacks every
    font a stylesheet names for every PDF, which took most of a short PDF's time."""
    from fontTools.ttLib import woff2

    out = io.BytesIO()
    woff2.decompress(io.BytesIO(Path(path).read_bytes()), out)
    return out.getvalue()


def _font(url: str) -> bytes | None:
    """The unpacked font for an allowed ``.woff2`` URL, else None (fetch it as usual)."""
    if not url.lower().startswith("file:") or not urlsplit(url).path.lower().endswith(".woff2"):
        return None
    path = Path(url2pathname(unquote(urlsplit(url).path))).resolve()
    return _unpacked_font(str(path), path.stat().st_mtime)


def url_fetcher():
    """A WeasyPrint URL fetcher that only fetches what ``allowed_url`` allows."""
    from weasyprint import urls

    if hasattr(urls, "URLFetcher"):  # WeasyPrint 65 and later

        class StaticOnlyFetcher(urls.URLFetcher):
            def fetch(self, url, headers=None):
                if not allowed_url(url):
                    raise ValueError(f"Office Sentry doesn't load {url[:100]} into PDFs")
                if (font := _font(url)) is not None:
                    return urls.URLFetcherResponse(url, font, {"Content-Type": "font/otf"})
                return super().fetch(url, headers)

        return StaticOnlyFetcher(allowed_protocols=("data", "file"), allow_redirects=False)

    def fetch(url, *args, **kwargs):  # older WeasyPrint: a plain function
        if not allowed_url(url):
            raise ValueError(f"Office Sentry doesn't load {url[:100]} into PDFs")
        if (font := _font(url)) is not None:
            return {"string": font, "mime_type": "font/otf", "redirected_url": url}
        return urls.default_url_fetcher(url, *args, **kwargs)

    return fetch


# Tagged PDF/UA: headings, tables and reading order are marked up for screen readers, and the
# document's language and title are set, which insurers and public-sector clients increasingly ask for.
PDF_VARIANT = "pdf/ua-1"


# WeasyPrint takes about 1 MB of memory for each 1,000 characters it lays out. So a process makes one large PDF at a
# time, and beside it one short one, so nobody waits half a minute for two pages. Python lays out one at a time however
# many are asked for: two at once took twice the memory, and twice as long as two in turn.
LARGE_PDF = 100_000
_large_pdf = threading.Lock()
_short_pdf = threading.Lock()
_next_large = threading.Lock()  # held by the one person waiting for it


_patience: ContextVar[tuple[float, object] | None] = ContextVar("pdf_patience", default=None)
_asking: set = set()  # who a large PDF is being made for, or waits for its turn
_asking_lock = threading.Lock()


class Busy(Exception):
    """Other large PDFs are being made, and the person asking should try again."""


@contextmanager
def waiting_at_most(seconds: float, who: object = None) -> Iterator[None]:
    """For someone waiting at a browser: a large PDF made in here is ``Busy`` when its turn takes longer than this, or
    at once when somebody is waiting already, because each person who waits keeps one of the process's few threads from
    everybody's pages. ``who`` is asking: each person has one large PDF at a time, and another of theirs is
    ``Busy`` at once. Anywhere else it waits as long as it takes: a report that's emailed still has to go out."""
    before = _patience.set((seconds, who))
    try:
        yield
    finally:
        _patience.reset(before)


@contextmanager
def _only_one_for(who: object) -> Iterator[None]:
    if who is None:
        yield
        return
    with _asking_lock:
        if who in _asking:
            raise Busy
        _asking.add(who)
    try:
        yield
    finally:
        with _asking_lock:
            _asking.discard(who)


@contextmanager
def _turn() -> Iterator[None]:
    wait, who = _patience.get() or (None, None)
    with _only_one_for(who), _large(wait):
        yield


@contextmanager
def _large(wait: float | None) -> Iterator[None]:
    if wait is None:
        _large_pdf.acquire()
    elif not _large_pdf.acquire(blocking=False):
        if not _next_large.acquire(blocking=False):
            raise Busy
        try:
            if not _large_pdf.acquire(timeout=wait):
                raise Busy
        finally:
            _next_large.release()
    try:
        yield
    finally:
        _large_pdf.release()


_FONTS = "officesentry-pdf-"  # in the temporary folder: the fonts of a PDF being made, then its process's number


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):  # somebody else's, or no process's number at all
        return True
    return True


def _clear_fonts() -> None:
    """Remove the fonts left by processes that were stopped half-way through a PDF. The temporary folder is memory in
    Docker, so each one stopped for using too much left less for the next."""
    if sys.platform == "win32":  # os.kill would stop the process there, not ask after it
        return
    for folder in Path(tempfile.gettempdir()).glob(f"{_FONTS}*"):
        pid = folder.name.removeprefix(_FONTS).partition("-")[0]
        if pid.isdecimal() and not _running(int(pid)):
            shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def _fonts() -> Iterator:
    """WeasyPrint's fonts for one PDF, in a folder that's removed with it. WeasyPrint's own stays until Python next
    sweeps up, and says nothing about whose it is.

    Older versions of Pango, which sets the text (Ubuntu 24.04's, not the Docker image's), never let go of the list of
    fonts they were given: 0.3 MB for every PDF until the process restarts. Given no list instead, they let go."""
    from weasyprint.text.ffi import ffi, pangoft2
    from weasyprint.text.fonts import FontConfiguration

    _clear_fonts()
    fonts = FontConfiguration()
    fonts._folder = folder = Path(tempfile.mkdtemp(prefix=f"{_FONTS}{os.getpid()}-"))
    try:
        yield fonts
    finally:
        pangoft2.pango_fc_font_map_set_config(ffi.cast("PangoFcFontMap *", fonts.font_map), ffi.NULL)
        shutil.rmtree(folder, ignore_errors=True)


def _draw(html: str, base_url: str) -> bytes:
    with _fonts() as fonts:
        return lay_out(html, base_url, fonts).write_pdf(pdf_variant=PDF_VARIANT)


LOOSE = '<body class="loose '  # how the page of a style that can be set closer starts
FULL = 0.25  # how far down the last page the report itself has to go, before the small print
# What puts more on it: a deeper foot on every page (it's 13 or 18 mm), then the last parts on a page of their own.
FULLER = (
    *(f"@page {{ margin-bottom: {mm}mm }}" for mm in (19, 25, 31, 40)),
    *(f"main > :nth-last-child({n}) {{ break-before: page }}" for n in (2, 3)),
)
MOST_AGAIN = 400_000  # letters of HTML: laying out a longer one again takes too long
AGAIN_FOR = 12  # seconds, after which it's good enough as it is


def lay_out(html: str, base_url: str, fonts=None):
    """The document's pages. A Summary has its story and what's suggested on one page when they fit. A last page with a
    few lines on it looks like a mistake, so in the styles that can be set closer the document is laid out again,
    closer, to lose it. When it can't be lost, it gets more of the report: the pages before it end a little higher, or
    the last part or two starts on it."""
    import weasyprint

    def pages(said: str):
        page = weasyprint.HTML(string=said, base_url=base_url, url_fetcher=url_fetcher())
        return page.render(font_config=fonts, pdf_variant=PDF_VARIANT)

    def full(laid) -> bool:
        return len(laid.pages) < 2 or reach(laid.pages[-1]) >= FULL

    def named(*classes: str) -> str:
        return html.replace(LOOSE, LOOSE.replace("loose", " ".join(classes)), 1)

    def ruled(said: str, rule: str) -> str:
        return said.replace("</head>", f"<style>{rule}</style></head>", 1)

    began = time.monotonic()
    document = pages(html)
    if LOOSE not in html or len(html) > MOST_AGAIN:
        return document
    before = 2 if '<section class="letter' in html else 1  # the cover, and a letter
    if f"{LOOSE}magazine" in html and len(document.pages) > before + 1:
        for classes in (("together",), ("together", "tight")):
            fewer = pages(named(*classes))
            if len(fewer.pages) == before + 1:
                return fewer
    if full(document):
        return document
    closer = pages(named("tight"))
    if len(closer.pages) < len(document.pages) and full(closer):
        return closer
    for said, rule in ((said, rule) for said in (html, named("tight")) for rule in FULLER):
        if time.monotonic() - began > AGAIN_FOR:
            break
        fuller = pages(ruled(said, rule))
        if len(fuller.pages) <= len(document.pages) and full(fuller):
            return fuller
    return min(closer, document, key=lambda laid: len(laid.pages))


def reach(page) -> float:
    """How far down a laid out page its words go, as a share of its height; not counting the margins or the small print
    a report ends with, so a page with nothing else on it is an empty one."""
    from weasyprint.formatting_structure import boxes

    lowest, left = 0.0, [b for b in page._page_box.children if not isinstance(b, boxes.MarginBox)]
    while left:
        box = left.pop()
        if isinstance(box, boxes.TextBox):
            lowest = max(lowest, box.position_y + box.height)
        left += [b for b in getattr(box, "children", ()) if not _small_print(b)]
    return lowest / page.height if page.height else 1.0


def _small_print(box) -> bool:
    return box.element is not None and "ending" in (box.element.get("class") or "").split()


def to_pdf(html: str, base_url: str) -> bytes:
    """Every PDF the app makes goes through here (web downloads and emailed reports)."""
    html = numerals.document(html)  # figures in the install's style
    with _turn() if len(html) > LARGE_PDF else _short_pdf:
        try:
            return _draw(html, base_url)
        finally:
            memory.give_back()  # before the next large one starts


RESULTS = {"pass": "Passed", "fail": "Needs attention", "unavailable": "Not checked", "accepted": "Accepted risk"}


def _kpi_value(k):
    if k is None:
        return None
    if k.value is None:
        return k.note or None
    return f"{k.value:g}%" if k.unit == "%" else k.value


def _collected(f) -> str:
    if not f.finished_at:
        return "Not collected"
    if f.stale:
        return "Out of date, partial" if f.partial else "Out of date"
    return "Partial" if f.partial else "Up to date"


def to_xlsx(report: Report, brand=None) -> bytes:
    book = Book(brand.accent if brand else "")
    book.table(
        "Checks",
        ["Category", "Check", "Result", "Severity", "What was found", "Recommendation"],
        [
            (
                r.category,
                r.name,
                RESULTS.get(r.status, r.status),
                (r.severity or "").capitalize() or None,
                r.summary,
                r.recommendation,
            )
            for r in report.results
        ],
        description="Every check, passed or not",
    )
    book.table(
        "Findings",
        ["Severity", "Check", "Account or item", "Detail", "New this period"],
        [
            (f.severity.capitalize(), r.summary, subject_label(f.subject), f.detail, "Yes" if f.new else None)
            for r in [*report.failing, *report.unavailable]
            for f in r.findings
        ],
        description="One row per account or setting to fix",
    )
    if report.standard and report.standard.items:
        from .our_standard import STATES  # it imports the pages over every client

        book.table(
            "What we promised",
            ["Check", "Result", "What was found", "Look again"],
            [(i.title, STATES[i.state], i.summary, (i.until or "")[:10] or None) for i in report.standard.items],
            description=f"The checks in {report.standard.standard}, and whether each is met",
        )
    book.table(
        "Licences",
        [
            "Licence",
            "Part number",
            "Purchased",
            "Assigned",
            "Unassigned",
            "On disabled users",
            "On inactive users",
            f"Monthly price ({report.currency})",
            f"Monthly waste ({report.currency})",
            "Free or trial",
        ],
        [
            (
                ln.name,
                ln.part_number,
                ln.purchased,
                ln.assigned,
                ln.unassigned,
                ln.on_disabled_users,
                ln.on_stale_users,
                ln.monthly_price,
                ln.monthly_waste,
                "Yes" if ln.free else None,
            )
            for ln in report.licences.lines
        ],
        description="Each subscription and what's unused",
    )
    book.table(
        "Data freshness",
        ["Data", "Last collected (UTC)", "Status"],
        [
            (
                f.title,
                f.finished_at,
                _collected(f),
            )
            for f in report.freshness
        ],
        description="When each part of the data was read from Microsoft 365",
    )

    since = f"{report.period_start.day} {report.period_start:%b %Y}" if report.period_start else "30 days ago"
    facts = []
    for k in report.kpis:
        before = (
            "" if k.previous is None else (f"{k.previous:,.2f}" if k.unit == "currency" else f"{k.previous:g}{k.unit}")
        )
        # With no figure, its place says why; saying it again beside it adds nothing.
        note = (k.note if k.value is not None else "") or (f"{before} on {since}" if before else "")
        facts.append((k.label + (f" ({report.currency})" if k.unit == "currency" else ""), _kpi_value(k), note))
    by_sev = [f"{n} {s}" for s, n in report.counts.items() if n]
    facts += [
        (
            "Checks needing attention",
            len(report.failing) or (NOT_CHECKED if report.checks_note else "" if report.withheld else 0),
            ". ".join(x for x in (", ".join(by_sev) + " findings" if by_sev else "", report.checks_note) if x),
        ),
        ("Checks passed", len(report.passing), ""),
        ("Not checked", len(report.unavailable), ""),
    ]
    if report.withheld:
        facts.append(("Left out", "", LEFT_OUT))
    cover = Cover(
        report.title,
        report.tenant["name"],
        report.generated_at,
        brand.display_name if brand else "",
        report.tenant["tenant_ref"],
        brand.accent if brand else "",
        f"Security checks, key figures and licences for {report.tenant['name']}.",
        facts,
    )
    return book.save(cover)
