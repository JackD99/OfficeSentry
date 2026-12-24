"""Memory handed back after large work (memory.py), and large PDFs made one after another (reports/export.py)."""

from __future__ import annotations

import ast
import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from officesentry import memory
from officesentry.reports import export
from officesentry.web import printing
from tests.conftest import login, make_user
from tests.seed import seed_tenant

MB = 1024 * 1024
needs_pdf = pytest.mark.skipif(not export.pdf_available(), reason="PDF export needs WeasyPrint with Pango")


@pytest.fixture
def process(monkeypatch):
    """A process whose memory is what the test says. ``swept`` is how many times it gave some back."""

    class Process:
        used, needs, swept = 0, 0, 0

        def trim(self):
            self.used, self.swept = self.needs, self.swept + 1

    p = Process()
    monkeypatch.setattr(memory, "in_use", lambda: p.used * MB)
    monkeypatch.setattr(memory, "_trim", p.trim)
    monkeypatch.setattr(memory, "_at_rest", 0)
    monkeypatch.setattr(memory, "_last", 0)
    return p


def test_a_process_gives_back_only_once_it_has_grown(process):
    process.used = process.needs = 100
    assert memory.give_back(at_rest=True)  # the first time finds out what it needs
    process.used = 160
    assert not memory.give_back(at_rest=True)
    process.used = 540
    assert memory.give_back(at_rest=True) and process.used == 100
    assert not memory.give_back(at_rest=True)


def test_a_large_page_still_being_made_isnt_looked_through_after_every_small_one(process):
    process.used = process.needs = 100
    memory.give_back(at_rest=True)
    process.used = process.needs = 600  # someone's large page, still being made
    assert memory.give_back() and process.swept == 2
    process.used = 610
    assert not memory.give_back()
    # It's done, and nothing else is going on: less than it held last time, but far more than it needs.
    process.used, process.needs = 590, 100
    assert memory.give_back(at_rest=True) and process.used == 100


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Only Linux says what a process holds")
def test_memory_really_goes_back():
    script = (
        "import gc\n"
        "from officesentry import memory\n"
        "gc.disable()\n"
        "memory.give_back(at_rest=True)\n"
        "before = memory.in_use()\n"
        "def loops():\n"
        "    for n in range(400_000):\n"
        "        a = {'n': 'x' * 100 + str(n)}\n"
        "        a['me'] = a\n"
        "loops()\n"
        "grown = memory.in_use() - before\n"
        "assert memory.give_back(at_rest=True)\n"
        "print(grown // 2**20, (memory.in_use() - before) // 2**20)\n"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)  # noqa: S603 (its own words, above)
    grown, left = map(int, out.split())
    assert grown > 100
    assert left < 40


def test_the_portal_gives_back_after_the_answer_is_sent(monkeypatch):
    asked = []
    monkeypatch.setattr(memory, "give_back", asked.append)
    app = memory.GivesBack(lambda environ, start: [b"a page"])
    first, second = app({}, None), app({}, None)
    assert b"".join(first) == b"a page" and asked == []  # still being sent
    first.close()
    assert asked == [False]  # the other one isn't done
    second.close()
    assert asked == [False, True]

    def broken(environ, start):
        raise ValueError("no")

    with pytest.raises(ValueError):
        memory.GivesBack(broken)({}, None)
    assert asked == [False, True, True]

    class FileWrapper(list):
        pass

    body = FileWrapper([b"a file"])
    assert memory.GivesBack(lambda environ, start: body)({"wsgi.file_wrapper": FileWrapper}, None) is body
    assert asked == [False, True, True, True]


def test_one_large_pdf_is_made_at_a_time_and_one_short_one_beside_it(monkeypatch):
    making, most, started = [], [], threading.Semaphore(0)
    carry_on = {"L": threading.Event(), "s": threading.Event()}

    def draw(html, base_url):
        making.append(html[0])
        most.append(making.count(html[0]))
        started.release()
        carry_on[html[0]].wait(10)
        making.remove(html[0])
        return b"%PDF"

    monkeypatch.setattr(export, "_draw", draw)
    asked = ["L" * (export.LARGE_PDF + 1), "short"] * 3
    threads = [threading.Thread(target=export.to_pdf, args=(html, "")) for html in asked]
    for t in threads:
        t.start()
    assert started.acquire(timeout=10) and started.acquire(timeout=10)
    time.sleep(0.1)
    assert sorted(making) == ["L", "s"]
    carry_on["s"].set()
    for t in threads[1::2]:
        t.join(10)
    assert making == ["L"]  # the short ones are done, and didn't wait for it
    carry_on["L"].set()
    for t in threads:
        t.join(10)
    assert most == [1] * 6


def test_a_pdf_that_fails_lets_the_next_one_start(monkeypatch):
    large = "L" * (export.LARGE_PDF + 1)

    def broken(html, base_url):
        raise ValueError("no")

    monkeypatch.setattr(export, "_draw", broken)
    for html in (large, "short") * 2:
        with pytest.raises(ValueError):
            export.to_pdf(html, "")
    assert not export._large_pdf.locked() and not export._short_pdf.locked()


@pytest.fixture
def being_made(monkeypatch):
    """Somebody else's long PDF, which is done when the test calls this."""
    export._large_pdf.acquire()
    held = [True]

    def done():
        if held:
            held.pop()
            export._large_pdf.release()

    monkeypatch.setattr(export, "_draw", lambda html, base_url: b"%PDF")
    yield done
    done()


def _ask(answers: list, seconds: float | None, who=None) -> threading.Thread:
    def ask():
        large = "L" * (export.LARGE_PDF + 1)
        try:
            with export.waiting_at_most(seconds, who) if seconds is not None else contextlib.nullcontext():
                answers.append(export.to_pdf(large, ""))
        except export.Busy:
            answers.append("busy")

    thread = threading.Thread(target=ask)
    thread.start()
    return thread


def test_one_person_waits_for_a_long_pdf_and_the_next_is_told_at_once(being_made):
    first, second = [], []
    waiting = _ask(first, 10)
    while not export._next_large.locked():
        time.sleep(0.01)
    _ask(second, 10).join(5)
    assert second == ["busy"] and first == []
    being_made()
    waiting.join(5)
    assert first == [b"%PDF"]
    assert not export._next_large.locked() and not export._large_pdf.locked()


def test_each_person_has_one_long_pdf_at_a_time(monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(export, "_draw", lambda html, base_url: go.wait(5) and b"%PDF")
    first, second, other = [], [], []
    making = _ask(first, 10, who=1)
    while not export._large_pdf.locked():
        time.sleep(0.01)
    _ask(second, 10, who=1).join(5)
    assert second == ["busy"] and not export._next_large.locked()
    waiting = _ask(other, 10, who=2)
    while not export._next_large.locked():
        time.sleep(0.01)
    go.set()
    for t in (making, waiting):
        t.join(5)
    assert first == other == [b"%PDF"] and not export._asking


def test_a_wait_ends(being_made):
    answers = []
    _ask(answers, 0.05).join(5)
    assert answers == ["busy"] and not export._next_large.locked()


def test_emailed_reports_wait_as_long_as_it_takes_and_all_go_out(being_made):
    answers = []
    emails = [_ask(answers, None) for _ in range(3)]
    time.sleep(0.2)
    assert answers == []
    being_made()
    for t in emails:
        t.join(5)
    assert answers == [b"%PDF"] * 3


@needs_pdf
@pytest.mark.parametrize("design", ["compare", "previous"])
def test_someone_waiting_gets_a_page_that_asks_again_and_other_pages_still_open(
    app, client, db, two_tenants, being_made, monkeypatch, design
):
    make_user(db, "alice")
    login(client, "alice")
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    client.set_cookie("officesentry_design", design)
    monkeypatch.setattr(export, "LARGE_PDF", 100)
    monkeypatch.setattr(printing, "PDF_WAIT", 0.01)
    url = f"/tenants/{alpha}/data/mfa.pdf"
    r = client.get(url)
    page = r.get_data(as_text=True)
    assert r.status_code == 503 and r.headers["X-PDF-Waiting"] == "1" and r.headers["Retry-After"] == "15"
    assert "Your PDF is waiting its turn" in page and "data-pdf-waiting" in page and "503" not in page
    # The page asks again by itself (app.js), so the browser only does where there's no JavaScript.
    assert '<noscript><meta http-equiv="refresh" content="15"></noscript>' in page and "Refresh" not in r.headers
    assert client.get(f"/tenants/{alpha}/data/mfa").status_code == 200
    assert db.execute("SELECT COUNT(*) FROM download_claims").fetchone()[0] == 0  # it isn't counted as a download
    being_made()
    assert client.get(url).data == b"%PDF"


@needs_pdf
def test_the_activity_log_has_a_pdf_once_its_made_and_not_while_it_waits(
    app, client, db, two_tenants, being_made, monkeypatch
):
    make_user(db, "admin")
    login(client, "admin")
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    monkeypatch.setattr(export, "LARGE_PDF", 100)
    monkeypatch.setattr(printing, "PDF_WAIT", 0.01)
    urls = {
        f"/tenants/{alpha}/data/mfa.pdf": (alpha, "mfa.pdf"),
        f"/tenants/{alpha}/report.pdf?appendix=0": (alpha, "pdf summary"),
        f"/tenants/{alpha}/findings.pdf": (alpha, "findings.pdf"),
        f"/tenants/{alpha}/changes.pdf?days=30": (alpha, "changes-30-days.pdf"),
        "/across/inbox-rules.pdf": (None, "inbox-rules.pdf"),
        "/changes.pdf?days=7": (None, "changes-7d.pdf"),
        "/upcoming.pdf": (None, "upcoming.pdf"),
    }

    def recorded():
        rows = db.execute("SELECT tenant_id, detail FROM audit_log WHERE action LIKE '%_downloaded' ORDER BY id")
        return [tuple(r) for r in rows]

    for url in urls:
        assert client.get(url).status_code == 503, url
    assert recorded() == []
    being_made()
    for url in urls:
        assert client.get(url).data == b"%PDF", url
    assert recorded() == list(urls.values())


def test_every_page_records_a_pdf_after_making_it():
    """A long PDF may have to wait and be asked for again, so a page that records it first records it each time."""
    # The files behind an auditor link are recorded with the link, and the style guide holds no data.
    not_downloads = {("share.py", "_files"), ("styleguide.py", "report_components_pdf")}
    made = 0
    for path in sorted(Path(printing.__file__).parent.glob("*.py")):
        for view in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(view, ast.FunctionDef):
                continue
            calls = [c for c in ast.walk(view) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)]
            pdfs = [c.lineno for c in calls if c.func.id == "pdf_response"]
            records = [c.lineno for c in calls if c.func.id == "audit"]
            if pdfs and (path.name, view.name) not in not_downloads:
                made += 1
                assert records, f"{path.name}: {view.name} doesn't record the PDF"
                assert min(records) > max(pdfs), f"{path.name}: {view.name} records the PDF before it's made"
    assert made > 20


@needs_pdf
def test_a_form_waits_for_its_pdf_as_the_browser_cant_ask_for_it_again(app, being_made, monkeypatch):
    monkeypatch.setattr(printing, "render_template", lambda *a, **k: "L" * (export.LARGE_PDF + 1))
    monkeypatch.setattr(printing, "PDF_WAIT", 0.01)
    for method in ("GET", "HEAD"):  # a HEAD runs the same view
        with app.test_request_context(method=method), pytest.raises(export.Busy):
            printing.pdf_response("a.html", "a")
    threading.Timer(0.3, being_made).start()
    with app.test_request_context(method="POST"):
        assert printing.pdf_response("a.html", "a").data == b"%PDF"


@needs_pdf
@pytest.mark.skipif(sys.platform == "win32", reason="Windows can't ask whether a process is running")
def test_a_pdfs_fonts_go_with_it_and_with_a_process_that_was_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    left = tmp_path / f"officesentry-pdf-{gone.pid}-abc"
    being_made = tmp_path / f"officesentry-pdf-{os.getpid()}-abc"
    someone_elses = tmp_path / "weasyprint-abc"
    no_number = tmp_path / f"officesentry-pdf-{'9' * 30}-abc"
    for folder in (left, being_made, someone_elses, no_number):
        folder.mkdir()
        (folder / "font").write_bytes(b"x")
    during = []
    fetch = export._font
    monkeypatch.setattr(export, "_font", lambda url: during.append(sorted(tmp_path.iterdir())) or fetch(url))
    css = (export.STATIC_DIR / "report.css").as_uri()
    html = (
        f'<html lang="en"><head><title>A report</title><link rel="stylesheet" href="{css}"></head><p>Hello</p></html>'
    )
    assert export.to_pdf(html, export.STATIC_DIR.as_uri() + "/").startswith(b"%PDF")
    assert any(f.name.startswith("weasyprint-") for f in tmp_path.iterdir())
    assert during and all(left not in seen and len(seen) == 4 for seen in during)  # its fonts are in our folder
    assert sorted(tmp_path.iterdir()) == sorted([being_made, someone_elses, no_number])


def test_the_portal_does_it_and_the_worker_does_it_between_jobs():
    root = Path(memory.__file__).parent
    assert "memory.GivesBack(app.wsgi_app)" in (root / "web" / "__init__.py").read_text(encoding="utf-8")
    assert "memory.give_back(at_rest=not liveness.runs)" in (root / "worker.py").read_text(encoding="utf-8")
