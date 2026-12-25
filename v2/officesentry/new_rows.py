"""What's new on a list since it was last checked, for emails that go only when there's something new.

A row is new when it's on the list now and wasn't at the last good check. Rows are told apart by the columns that say
who or what they're about (``Section.named_by``), never by a date, a size or a count, and the whole table is compared
before a view hides or moves its columns. Everything here is for one saved view of one scheduled email and one client.

Data that's missing must never make a list look all new, or a row look gone:

* something that was read last time is missing now, or its latest try failed: **not checked**. Nothing is new, nothing
  is forgotten, and the next good check compares with the last good one, so news is late and never lost;
* the same thing is missing as last time: what's new is new, and nothing is forgotten;
* something can be read that couldn't be: rows that weren't known might have been there all along, so they're kept
  apart from the new ones (``MAYBE``);
* something has been missing for ``SETTLES`` days while the rest was read: that becomes the new starting point.

What's kept of a row is a code made from it with a random key of this install (``row_key``), so no name is stored a
second time. Whoever has both the database and its keys can still test a guess, so the codes aren't anonymous.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from cryptography.fernet import InvalidToken

from . import __version__, clouds, store
from .collectors import REGISTRY, for_tenant
from .reports import data_reports, findings_report, views
from .reports.data_reports import DataReport, Link, Section
from .snapshot import TenantSnapshot
from .text import day, listed, plural, verb
from .times import ISO, parse_iso

KEY_SETTING = "email.new_rows_key_enc"
ENCRYPTED_KEYS = (KEY_SETTING,)  # for ``rotate-keys``

MAX_ROWS = 10_000  # rows of one client's list that are compared; a longer one has to be filtered first
SETTLES = timedelta(days=14)  # how long something is missing before the list starts again without it
OVERDUE = timedelta(days=3)  # how long a list goes unchecked before the team is told
UNUSUAL_FROM = 20  # a list this long with more than half of it new is sent with a warning
_CODE = 16  # bytes of a row's code

NEW, MAYBE = "new", "maybe"
# A warning that says the client doesn't have something, which is the same every night: what was read is complete.
_WITHOUT = re.compile(r"\bneeds?\b.*\b(licen[cs]e|permission|P1|P2)\b|\blicen[cs]es? don't include\b", re.IGNORECASE)
# A report that says the client's licences don't include what it's made from: there's nothing to check, every night.
_NOT_LICENSED = re.compile(
    r"\b(tenant|client)( doesn't have\b| has neither\b| has no\b.*\blicence)|\blicences don't include\b"
    r"|\b(needs|requires) Entra ID P[12]\b"
)


def without_licence(error: str) -> bool:
    """Whether a warning or an error only says the client doesn't have what it's about, the same every night."""
    return bool(_WITHOUT.search(error))


# -- Rows as codes ------------------------------------------------------------------------


def row_key(conn, vault) -> bytes:
    """The key the codes are made with: random, one for this install, and stored encrypted like its other secrets. It
    isn't made from the encryption key, which can be replaced: every row would look new."""
    read = "SELECT value FROM settings WHERE key = ?"
    row = conn.execute(read, (KEY_SETTING,)).fetchone()
    if row is not None:
        try:
            return vault.decrypt(row[0]).encode()
        except InvalidToken:  # its encryption key is gone, so every list starts again (``_mark``)
            conn.execute("DELETE FROM settings WHERE key = ? AND value = ?", (KEY_SETTING, row[0]))
    conn.execute(  # two processes may make one at once: the first to write wins, and both read it back
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        (KEY_SETTING, vault.encrypt(secrets.token_urlsafe(32))),
    )
    return vault.decrypt(conn.execute(read, (KEY_SETTING,)).fetchone()[0]).encode()


def _mark(key: bytes) -> str:
    """Says which key made some codes without giving it away."""
    return hmac.new(key, b"which key", hashlib.sha256).hexdigest()[:16]


def cell_id(cell) -> str:
    """What a naming cell links to (an account, a group, a file), which stays the same when it's renamed, or ""."""
    if href := getattr(cell, "page_href", ""):
        return f"page {href}"
    return f"link {cell.href}" if isinstance(cell, Link) and cell.href else ""


def cell_text(cell) -> str:
    return " ".join(str(cell).split()).casefold()


@dataclass
class Row:
    """One row's codes. ``mask`` says which of its naming columns had an id, a bit for each. There's a code for every
    part of the mask, made from the ids of the columns in it and the text of the others: two rows are compared by id
    where both have one, and by text where one of them doesn't."""

    mask: int
    codes: dict[int, bytes]
    at: int = -1  # its place in the table; -1 for one that's stored


def _parts(mask: int) -> list[int]:
    """Every part of a mask, the whole of it first."""
    out, part = [], mask
    while True:
        out.append(part)
        if not part:
            return out
        part = (part - 1) & mask


def codes_of(key: bytes, about: tuple, cells: list, at: int = -1) -> Row:
    """A row by the cells that name it. ``about`` says which email, client and table it's in, so the same name has
    another code in each."""
    ids = [cell_id(c) for c in cells]
    mask = sum(1 << i for i, found in enumerate(ids) if found)
    codes = {}
    for part in _parts(mask):
        said = [["id", ids[i]] if part >> i & 1 else ["is", cell_text(c)] for i, c in enumerate(cells)]
        text = json.dumps([*about, said], ensure_ascii=False, separators=(",", ":"))
        codes[part] = hmac.new(key, text.encode(), hashlib.sha256).digest()[:_CODE]
    return Row(mask, codes, at)


def packed(rows: Iterable[Row]) -> bytes:
    return b"".join(bytes([r.mask]) + b"".join(r.codes[p] for p in _parts(r.mask)) for r in rows)


def unpacked(blob: bytes) -> list[Row]:
    out, i = [], 0
    while i < len(blob):
        mask, i = blob[i], i + 1
        codes = {}
        for part in _parts(mask):
            codes[part] = blob[i : i + _CODE]
            i += _CODE
        out.append(Row(mask, codes))
    return out


def unmatched(before: list[Row], now: list[Row]) -> tuple[list[Row], list[Row]]:
    """The rows of ``now`` that weren't there before, and those of ``before`` that aren't here now. Each row matches one
    other at most, so a second John Smith is new. Two that both have an id match by it alone: a new guest who took the
    name of an old one is new."""
    known: dict[tuple[int, int, bytes], list[int]] = defaultdict(list)
    for i, row in enumerate(before):
        for part, code in row.codes.items():
            known[(row.mask, part, code)].append(i)
    masks = {row.mask for row in before}
    left, used = list(now), set()
    # Rows that share the most ids first, so one with only its name in common can't take the place of the real match.
    for shared in sorted({(r.mask & m).bit_count() for r in now for m in masks}, reverse=True):
        still = []
        for row in left:
            match = None
            for mask in masks:
                part = row.mask & mask
                if part.bit_count() != shared:
                    continue
                found = known.get((mask, part, row.codes[part]), [])
                while found and found[-1] in used:
                    found.pop()
                if found:
                    match = found.pop()
                    break
            if match is None:
                still.append(row)
            else:
                used.add(match)
        left = still
    return left, [row for i, row in enumerate(before) if i not in used]


# -- What was read --------------------------------------------------------------------------


@dataclass
class Sources:
    """What a report was made from: for each source, when it was read and what was missing from it ({what: whether
    that's only something the client doesn't have, the same every night}). ``problem`` says why the report is no good
    to compare."""

    read: dict[str, dict] = field(default_factory=dict)
    problem: str = ""
    kept: bool = False  # findings stay on their list while their check can't run, so a gap never makes one leave

    def gaps(self) -> dict[tuple[str, str], bool]:
        return _gaps(self.read)

    def dumps(self) -> str:
        return json.dumps(self.read, separators=(",", ":"), sort_keys=True)


def _gaps(read: dict) -> dict[tuple[str, str], bool]:
    return {(source, what): bool(plain) for source, r in read.items() for what, plain in r.get("gaps", {}).items()}


def _stem(warning: str) -> str:
    """What a collector's warning is about, without the numbers and names that change every night."""
    return " ".join(re.sub(r"[\d,.]+", "", warning.partition(":")[0]).lower().split()[:3])


def _warnings(run) -> dict[str, bool]:
    out = {}
    for w in (run["error"] or "").split("; "):
        # A warning can have a "; " of its own: "Sign-in activity needs Entra ID P1; collected users without it".
        if _stem(w) and not (out and w[:1].islower()):
            out[_stem(w)] = without_licence(w)
    if run["status"] == "partial" and not out:
        out["part of it"] = False
    if run["truncated"]:
        out["more than is read"] = False
    return out


def _title(source: str) -> str:
    if source.startswith("part "):
        return "Part of the report"
    if source.startswith("rule "):
        return "A check"
    return REGISTRY[source].title if source in REGISTRY else "Some of the data"


def sources_of(conn, tenant, key: str, snap: TenantSnapshot, report: DataReport) -> Sources:
    """What ``report`` was made from. Call it before its names are linked, which reads sources of its own."""
    out = Sources()
    if report.unavailable:
        out.problem = report.unavailable.rstrip(".")
        return out
    needed = set(data_reports.REPORTS[key][2])
    has_it = set(for_tenant(conn, tenant))
    cloud = clouds.of(tenant)
    query = store.latest_runs_sql("status IN ('succeeded', 'partial', 'failed')")
    latest = {r["collector"]: r for r in conn.execute(query, {"tenant": tenant["id"]})}
    problems = []
    for source in sorted(needed | snap.asked):
        if source not in REGISTRY:
            continue
        run, last = snap.runs.get(source), latest.get(source)
        failed = last is not None and last["status"] == "failed"
        never_here = clouds.missing(cloud, source) is not None
        if run is None:
            plain = never_here or source not in has_it or (failed and without_licence(last["error"] or ""))
            if source in needed and not plain:
                problems.append((source, last["finished_at"] if failed else None))
            else:
                out.read[source] = {"at": None, "gaps": {"never read": True}}
            continue
        if failed and last["id"] > run["id"]:
            problems.append((source, last["finished_at"]))
        elif data_reports.detail_removed(conn, source, run):
            problems.append((source, run["finished_at"]))
        gaps = {what: plain or never_here for what, plain in _warnings(run).items()}
        out.read[source] = {"at": run["finished_at"], "gaps": gaps}
    for part, how in report.parts.items():
        out.read[f"part {part}"] = {"at": None, "gaps": {} if how == "read" else {how: how == "waiting"}}
    for section in report.sections:
        if {*section.unread} & {*section.named_by}:  # its rows go by other names once those can be read
            out.read[f"part {section.title}"] = {"at": None, "gaps": {"names": False}}
    if problems:
        titles = listed([_title(source) for source, _ in problems])
        when = max((at for _, at in problems if at), default=None)
        out.problem = f"{titles} {verb(len(problems), 'was', 'were')}n't read" + (
            f" on {day(when)}" if when else " yet"
        )
    return out


def findings_sources(conn, tenant, held: Iterable[str], now: datetime) -> Sources:
    """The same for a list of findings. One stays on it while its check can't run, so what's missing is only which
    checks couldn't: what they find once they can may have been there all along. ``held`` are the checks this list
    leaves out."""
    from .checks import evaluate

    snap = TenantSnapshot(conn, tenant)
    at = max((r["finished_at"] for r in snap.runs.values() if r["finished_at"]), default=None)
    out = Sources({"findings": {"at": at, "gaps": {}}}, kept=True)
    results = evaluate(snap, now) if snap.runs else []
    if not any(r.status != "unavailable" for r in results):
        out.problem = "No check has been able to run on this client's data"
        return out
    out.read |= {
        f"rule {r.key}": {"at": None, "gaps": {"can't run": True}} for r in results if r.status == "unavailable"
    }
    for rule in held:
        out.read[f"rule {rule}"] = {"at": None, "gaps": {"left out": True}}
    return out


# -- Which lists can be compared ------------------------------------------------------------


def shaped(view: views.View) -> list[str]:
    """The tables (by slug) a view filters, sorts or arranges, less those it leaves out."""
    named = dict.fromkeys(value.partition("/")[0].partition(":")[0] for _, value in view.params())
    return [t for t in named if t not in view.omitted]


def watched(report: DataReport, view: views.View) -> list[tuple[str, Section]]:
    """The tables a view is about: those it shapes, else every one it sends, as in an email across clients
    (``delivery.views_data``). None when the report leaves out the ones it shapes, which it may while they're empty:
    what's new on some other table isn't what was asked for."""
    slugs = views.table_slugs(report)
    pairs = [
        (slug, s) for slug, s in zip(slugs, report.sections, strict=True) if slug not in views.left_out(report, view)
    ]
    touched = shaped(view)
    return [p for p in pairs if p[0] in touched] if touched else pairs


def can_compare(section: Section) -> bool:
    return bool(section.named_by) and set(section.named_by) <= set(section.columns) and not section.private


def why_not(view: views.View) -> str:
    """Why a saved view can't be sent only when it has something new, or ""."""
    if any(t not in view.omitted for t in view.tops):
        return "it shows only the first rows, and a row can move in or out of those because another one changed"
    if view.borrowed:
        return "it has a column from another report, and that report can change without this list changing"
    return ""


def same_filter(kept: str, now: str) -> bool:
    """Whether a filter kept by an earlier version (``filter_of``) is this one, once what it names is called what it is
    now (``views.RENAMED_VALUES``)."""
    if kept == now:
        return True
    try:
        report_key, pairs = json.loads(kept)
        return filter_of(report_key, views.View.parse([(name, value) for name, value in pairs])) == now
    except (TypeError, ValueError):
        return False


def filter_of(report_key: str, view: views.View) -> str:
    """The part of a view that decides which rows are on it. Changing that takes a new starting point; hiding, moving
    or sorting columns doesn't."""
    kept = sorted(p for p in view.params() if p[0] in ("f", "x", "age", "omit"))
    return json.dumps([report_key, kept], ensure_ascii=False, separators=(",", ":"))


# -- Comparing -----------------------------------------------------------------------------------


@dataclass
class Table:
    """What one table of a list has that it didn't."""

    slug: str
    title: str
    total: int  # rows on the list now
    rows: dict[int, str] = field(default_factory=dict)  # NEW or MAYBE, by the row's place in the full table
    gone: int | None = None  # how many left it; None when that can't be told
    kept: bytes = b""  # the codes to store
    named_by: tuple[str, ...] = ()

    def count(self, kind: str) -> int:
        return sum(1 for k in self.rows.values() if k == kind)

    @property
    def unusual(self) -> bool:
        return self.total >= UNUSUAL_FROM and self.count(NEW) * 2 > self.total


@dataclass
class Check:
    """One look at one saved view for one client. ``problem`` says why it couldn't be compared; ``started`` that it had
    no starting point, and this is it."""

    view_id: int
    tenant_id: int
    client: str
    filter: str
    prior: dict | None
    problem: str = ""
    started: bool = False
    tables: list[Table] = field(default_factory=list)
    empty: list[Table] = field(default_factory=list)  # tables it had last time and the report leaves out now
    notes: list[str] = field(default_factory=list)  # what somebody reading what's new should know
    to_say: str = ""  # a new starting point to mention in the next email
    sources: Sources = field(default_factory=Sources)
    mark: str = ""

    @property
    def since(self) -> str | None:
        """When the last good check was, for "New since 17 Dec 2026"."""
        return self.prior["checked_at"] if self.prior else None

    @property
    def total(self) -> int:
        return sum(t.total for t in self.tables)

    def count(self, kind: str) -> int:
        return sum(t.count(kind) for t in self.tables)

    @property
    def news(self) -> int:
        return sum(len(t.rows) for t in self.tables)

    def unchecked_since(self, now: datetime) -> str:
        """Since when it hasn't been checked, once this one failed."""
        prior = self.prior or {}
        return prior.get("checked_at") or prior.get("problem_since") or now.strftime(ISO)


def prior_of(conn, view_id: int, tenant_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM view_checks WHERE view_id = ? AND tenant_id = ?", (view_id, tenant_id)).fetchone()
    return dict(row) if row else None


def _stored(conn, prior: dict) -> dict[str, tuple[tuple[str, ...], list[Row]]]:
    rows = conn.execute("SELECT * FROM view_check_rows WHERE check_id = ?", (prior["id"],))
    return {r["tbl"]: (tuple(json.loads(r["named_by"])), unpacked(r["codes"])) for r in rows}


def _older(then: dict, now: dict) -> tuple[bool, bool]:
    """Whether any source is older than it was then, and whether any is newer."""
    pairs = [(r.get("at") or "", then.get(source, {}).get("at") or "") for source, r in now.items()]
    return any(a < b for a, b in pairs), any(a > b for a, b in pairs)


def compare(
    conn,
    key: bytes,
    *,
    view_id: int,
    tenant,
    report_key: str,
    view: views.View,
    sources: Sources,
    tables: list[tuple[str, Section, list[int]]],
    now: datetime,
    naming: Callable[[Section, int], list] | None = None,
    reason: Callable[[Section, int], str] | None = None,
) -> Check:
    """Compare one client's rows with its last good check. ``tables`` are the watched ones, each with the places of the
    client's rows the view keeps. ``naming(section, row)`` gives the cells that name a row, when its columns don't have
    all there is to go by (a finding's id). ``reason(section, row)`` names the check behind a finding, so one whose
    check couldn't run or was left out last time is kept apart, or "update" for one an update to Office Sentry opened.
    Stores nothing (``save``)."""
    filtered = filter_of(report_key, view)
    prior = prior_of(conn, view_id, tenant["id"])
    out = Check(view_id, tenant["id"], tenant["name"], filtered, prior, sources=sources, mark=_mark(key))
    if sources.problem:
        out.problem = sources.problem
        return out
    if too_long := next((s for _, s, rows in tables if len(rows) > MAX_ROWS), None):
        out.problem = f"{too_long.title} has over {MAX_ROWS:,} rows. Filter the view so it has fewer"
        return out

    good = prior is not None and prior["checked_at"] is not None
    settled = False  # what's missing has been for long enough that the list starts again without it
    maybe = ""  # why a row that wasn't known may have been there all along
    was_missing: set[tuple[str, str]] = set()
    if good and not same_filter(prior["filter"], filtered):
        good, out.to_say = False, "Its filter changed, so what's on it now is the new starting point."
    elif good and prior["key_mark"] != out.mark:
        good = False
        out.to_say = "Office Sentry can't read what was on it before, so what's on it now is the new starting point."
    if good:
        then = json.loads(prior["sources"])
        before, missing = _gaps(then), sources.gaps()
        older, newer = _older(then, sources.read)
        if older:
            out.problem = f"Its data is older than when it was last checked, on {day(prior['checked_at'])}"
            return out
        if not newer:
            out.problem = f"Nothing has been collected since it was last checked, on {day(prior['checked_at'])}"
            return out
        lost = sorted({_title(source) for source, _ in missing.keys() - before.keys()})
        if lost and not sources.kept:
            what = f"{listed(lost)} couldn't be read in full"
            since = prior["problem_since"]
            if not since or now - parse_iso(since) < SETTLES:
                out.problem = what
                return out
            settled = True
            maybe = f"{what} for two weeks, so this is the new starting point. Can't tell if these are new."
        was_missing = before.keys() - missing.keys()
        if was_missing and not sources.kept and not maybe:
            read = listed(sorted({_title(source) for source, _ in was_missing}))
            maybe = f"{read} can be read in full now, and couldn't before. These may have been there all along."

    out.started = not good
    stored = _stored(conn, prior) if good else {}
    partial = any(
        not plain for plain in sources.gaps().values()
    )  # something's missing that differs from night to night
    whole = settled or not partial
    for slug, section, places in tables:
        where = [section.columns.index(c) for c in section.named_by]
        about = (view_id, tenant["id"], slug)
        rows = [
            codes_of(key, about, naming(section, p) if naming else [section.rows[p][i] for i in where], p)
            for p in places
        ]
        table = Table(slug, section.title, len(rows), named_by=section.named_by)
        out.tables.append(table)
        table.kept = packed(rows)
        if out.started:
            continue
        if slug in stored and stored[slug][0] != section.named_by:
            _say(out, f"An update changed {section.title}, so what's on it now is the new starting point.")
            continue
        if slug not in stored and prior["version"] != __version__:
            _say(out, f"{section.title} came with an update, so what's on it now is its starting point.")
            continue
        fresh, gone = unmatched(stored[slug][1] if slug in stored else [], rows)
        if whole:
            table.gone = len(gone)
        else:
            table.kept = packed([*rows, *gone[-(2 * MAX_ROWS) :]])
        for row in fresh:
            kind = MAYBE if maybe else NEW
            if reason is not None:
                why = reason(section, row.at)
                if (f"rule {why}", "left out") in was_missing:
                    _say(out, "Findings that weren't on this list before because of who gets it aren't marked as new.")
                    continue
                if why == "update" or (f"rule {why}", "can't run") in was_missing:
                    kind = MAYBE
                    maybe_why = "A check behind these couldn't run before, or was changed by an update."
                    if maybe_why not in out.notes:
                        out.notes.append(maybe_why)
            table.rows[row.at] = kind
    if not out.started:
        for slug, (named_by, rows) in stored.items():
            if all(t.slug != slug for t in out.tables):  # the report leaves the table out while it has no rows
                out.empty.append(Table(slug, "", 0, kept=b"" if whole else packed(rows), named_by=named_by))
        _notes(out, maybe, partial and not maybe)
    return out


def _say(check: Check, words: str) -> None:
    if words not in check.to_say:
        check.to_say = f"{check.to_say} {words}".strip()


def _notes(check: Check, maybe: str, partial: bool) -> None:
    if maybe and check.count(MAYBE):
        check.notes.append(maybe)
    if partial and check.count(NEW):
        short = listed(sorted({_title(s) for (s, _), plain in check.sources.gaps().items() if not plain}))
        check.notes.append(f"{short} couldn't be read in full, now or last time, so one of these may not be new.")
    for table in check.tables:
        if table.unusual:
            check.notes.append(
                f"{table.count(NEW):,} of the {table.total:,} rows on {table.title} are new, which is unusual. "
                "Check the report before acting on it."
            )


# -- Keeping it ----------------------------------------------------------------------------------


def save(conn, checks: list[Check], now: datetime, *, said: bool) -> None:
    """Store what was compared, in the caller's transaction: the one that records the email, so a send that failed
    leaves the starting point where it was. A list whose email or filter was changed meanwhile, or that something else
    checked in the meantime, is left as it is. ``said`` is whether an email went, with what each had to say in it."""
    ts = now.strftime(ISO)
    for c in checks:
        on = conn.execute(
            "SELECT v.report_key, v.query FROM email_schedule_views v JOIN email_schedules s ON s.id = v.schedule_id"
            " WHERE v.id = ? AND s.only_new = 1 AND EXISTS (SELECT 1 FROM tenants WHERE id = ?)",
            (c.view_id, c.tenant_id),
        ).fetchone()
        if on is None or filter_of(on["report_key"], views.View.parse(on["query"])) != c.filter:
            continue
        held = prior_of(conn, c.view_id, c.tenant_id)
        if (held or {}).get("checked_at") != (c.prior or {}).get("checked_at"):
            continue
        if c.problem:
            conn.execute(
                "INSERT INTO view_checks (view_id, tenant_id, tried_at, problem, problem_since) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(view_id, tenant_id) DO UPDATE SET tried_at = excluded.tried_at,"
                " problem = excluded.problem, problem_since = IFNULL(problem_since, excluded.problem_since)",
                (c.view_id, c.tenant_id, ts, c.problem, ts),
            )
            continue
        earlier = (held or {}).get("to_say", "")
        say = "" if said else c.to_say or earlier
        conn.execute(
            "INSERT INTO view_checks (view_id, tenant_id, filter, key_mark, version, checked_at, sources, to_say,"
            " tried_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(view_id, tenant_id) DO UPDATE SET filter = excluded.filter, key_mark = excluded.key_mark,"
            " version = excluded.version, checked_at = excluded.checked_at, sources = excluded.sources,"
            " to_say = excluded.to_say, tried_at = excluded.tried_at, problem = '', problem_since = NULL,"
            " told_at = NULL",
            (c.view_id, c.tenant_id, c.filter, c.mark, __version__, ts, c.sources.dumps(), say, ts),
        )
        check_id = conn.execute(
            "SELECT id FROM view_checks WHERE view_id = ? AND tenant_id = ?", (c.view_id, c.tenant_id)
        ).fetchone()[0]
        conn.execute("DELETE FROM view_check_rows WHERE check_id = ?", (check_id,))
        conn.executemany(
            "INSERT INTO view_check_rows (check_id, tbl, named_by, codes) VALUES (?, ?, ?, ?)",
            [(check_id, t.slug, json.dumps(t.named_by), t.kept) for t in [*c.tables, *c.empty]],
        )


def drop(conn, view_id: int, tenant_ids: Iterable[int]) -> None:
    """Drop what's kept of some clients on one list, such as that it couldn't be checked before their licences were
    known."""
    conn.executemany(
        "DELETE FROM view_checks WHERE view_id = ? AND tenant_id = ?",
        [(view_id, tenant_id) for tenant_id in tenant_ids],
    )


def forget(conn, schedule_id: int, covered: Iterable[int] | None = None) -> None:
    """Drop a scheduled email's starting points: all of them, or those of clients it no longer covers. A client that's
    paused still counts as covered: what was on its list is kept for when it's back."""
    ids = list(covered) if covered is not None else []
    keep = f" AND tenant_id NOT IN ({','.join('?' * len(ids))})" if covered is not None and ids else ""
    conn.execute(
        "DELETE FROM view_checks WHERE view_id IN (SELECT id FROM email_schedule_views WHERE schedule_id = ?)" + keep,
        (schedule_id, *ids),
    )


# -- How it stands -------------------------------------------------------------------------------


@dataclass
class Standing:
    """How a scheduled email's lists stand, for Emailed reports."""

    text: str
    tone: str = ""  # "warn" when something couldn't be checked
    details: list[str] = field(default_factory=list)


def standing(conn, schedule) -> Standing:
    """In words: "Checked 24 Dec 2026: nothing new", or since when what couldn't be checked, and why."""
    rows = conn.execute(
        "SELECT c.*, v.name, t.name AS client FROM view_checks c JOIN email_schedule_views v ON v.id = c.view_id"
        " JOIN tenants t ON t.id = c.tenant_id WHERE v.schedule_id = ? AND t.enabled = 1 AND t.archived_at IS NULL"
        " ORDER BY t.name COLLATE NOCASE, v.position",
        (schedule["id"],),
    ).fetchall()
    if not rows:
        return Standing(
            "Not checked yet. The first check notes what's on the list, and emails only how many rows it has."
        )
    bad = [r for r in rows if r["problem"]]
    checked = max((r["checked_at"] for r in rows if r["checked_at"]), default=None)
    across = schedule["kind"] == "digest"

    def about(r) -> str:
        who = f"{r['client']}, {r['name']}" if across else r["name"]
        when = r["checked_at"] or r["problem_since"]
        return f"{who}: couldn't be checked since {day(when)}. {r['problem']}."

    if bad and (len(bad) == len(rows) or not checked):
        since = min(r["checked_at"] or r["problem_since"] for r in bad)
        why = bad[0]["problem"] if len({r["problem"] for r in bad}) == 1 else "See why below"
        details = [about(r) for r in bad] if len(rows) > 1 else []
        return Standing(f"Couldn't be checked since {day(since)}: {why}.", "warn", details)
    sent = schedule["last_sent_at"]
    text = f"Checked {day(checked)}: " + ("an email was sent" if sent and sent >= checked else "nothing new")
    if bad:
        what = plural(len({r["tenant_id"] for r in bad}), "client") if across else plural(len(bad), "list")
        return Standing(f"{text}. {what} couldn't be checked.", "warn", [about(r) for r in bad])
    return Standing(f"{text}.")


def not_licensed(problem: str) -> bool:
    return bool(_NOT_LICENSED.search(problem))


def of_findings(report_key: str) -> bool:
    return report_key in findings_report.TITLES
