"""What only the worker does for Hudu and IT Glue: everything that needs the API key, which the portal can't open.

Before each write the record is read, and nothing is written unless it's still ours (our type, in the client's company,
with the client's reference) and says what Office Sentry last left there. If anybody changed it, a person decides
(``sync.CHOICES``). There's a moment between that read and the write in which an edit would be lost, except from the
tool's own history: neither API offers a way to write only if nothing changed. Afterwards it's read once more, to
keep what it looks like now and to notice a field that didn't take.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from .. import alerts, outside_services, schedule, tasks
from ..db import audit, iso, transaction, utcnow
from ..devices import parse_ts
from . import content, settings, sync, tools

log = logging.getLogger(__name__)

CHECK, MAKE_TYPE = "check", "make_type"
WAIT = 15 * 60  # seconds, when the tool can't be reached or is busy and doesn't say how long
RETRY_AFTER = tuple(timedelta(minutes=m) for m in (5, 30, 120, 480))
TRIES = 8  # of a leftover, before it waits for a person
CONNECTED_WITH = ("documentation.tool", "documentation.address", "key")


# -- The connection --------------------------------------------------------------------


def ask(conn, what: str, by: str) -> int:
    """Have the worker check the connection, or make the record type. Returns the task."""
    return outside_services.queue(conn, settings.load(conn)["documentation.tool"], what, by)


def _look(tool: tools.Tool) -> tuple[list[tuple[str, str]], tools.RecordType | None, str]:
    """The companies, the record type, and why the one there won't do."""
    companies = tool.companies()
    if not companies:
        raise tools.ToolError(f"{tool.label} answered, but this key sees no {tool.companies_word}.")
    try:
        return companies, tool.record_type(), ""
    except tools.ToolError as exc:
        if exc.everyone:
            raise
        return companies, None, str(exc)


def _for_log(exc: tools.ToolError, s: dict) -> str:
    return outside_services.for_log(exc, settings.label(s), settings.address(s))


def _connection(ctx, make: bool) -> str:
    conn, s = ctx.conn, settings.load(ctx.conn)
    by = ctx.task["requested_by"] or ""
    try:
        tool = settings.open_tool(conn, ctx.vault, s)
        ctx.progress(f"Reading the {tool.companies_word} in {tool.label}")
        companies, kind, wrong = _look(tool)
        made = make and kind is None and not wrong
        if made:
            tool.make_type()
            kind = tool.record_type()
            if kind is None:
                raise tools.ToolError(f"{tool.label} took the record type, but it isn't there.")
    except tools.ToolError as exc:
        audit(conn, by, "documentation_check_failed", detail=_for_log(exc, s))
        raise
    with transaction(conn, immediate=True):
        now = settings.load(conn)
        if any(now[k] != s[k] for k in CONNECTED_WITH):
            raise tools.ToolError("The connection was changed while it was being checked. Check it again.")
        settings.keep_companies(conn, companies)
        settings.save(
            conn,
            {
                "documentation.checked_at": utcnow(),
                "documentation.problem": "",
                "documentation.wait_until": "",
                "documentation.wait_why": "",
                "documentation.type_id": kind.id if kind else "",
            },
        )
        audit(conn, by, "documentation_checked", detail=f"companies={len(companies)}")
        if made:
            audit(conn, by, "documentation_type_made", detail=content.TYPE_NAME)
    word = tool.company if len(companies) == 1 else tool.companies_word
    said = f"Connected to {tool.label}: {len(companies):,} {word} read."
    return " ".join(filter(None, (said, "The record type was made." if made else "", wrong)))


def check(ctx) -> str:
    """Read the companies and look for the record type. Writes nothing there."""
    return _connection(ctx, make=False)


def make_type(ctx) -> str:
    """The same, and make the record type if there's none by its name."""
    return _connection(ctx, make=True)


for key in tools.TOOLS:
    outside_services.action(key, CHECK)(check)
    outside_services.action(key, MAKE_TYPE)(make_type)


# -- What's due ---------------------------------------------------------------------------

_DUE = """
    SELECT d.tenant_id FROM documentation_clients d JOIN tenants t ON t.id = d.tenant_id
    WHERE d.on_at IS NOT NULL AND d.stopped IS NULL AND t.enabled = 1 AND t.archived_at IS NULL
      AND CASE WHEN d.retry_at IS NOT NULL THEN d.retry_at <= :now ELSE d.checked_at IS NULL OR EXISTS (
          SELECT 1 FROM runs r WHERE r.tenant_id = d.tenant_id AND r.finished_at >= d.checked_at) END
      AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.tenant_id = d.tenant_id AND r.status IN ('queued', 'running'))
      AND NOT EXISTS (SELECT 1 FROM documentation_leftovers l WHERE l.reference = :ours || d.tenant_id)
    ORDER BY d.checked_at, d.tenant_id
"""


@schedule.periodic("documentation")
def queue(ctx) -> None:
    """Each minute: queue the records to look at. One left behind goes before its client's new one, so a record in the
    wrong company is emptied first."""
    s, now = settings.load(ctx.conn), iso(ctx.now)
    if not settings.ready(s) or settings.waiting(s, now):
        return
    with transaction(ctx.conn):
        ours = content.reference(settings.install(ctx.conn), {"id": ""})
        left = ctx.conn.execute("SELECT id FROM documentation_leftovers WHERE retry_at <= ? ORDER BY id", (now,))
        for row in left.fetchall():
            tasks.enqueue(ctx.conn, sync.TASK, key=sync.leftover_key(row["id"]), payload={"leftover": row["id"]})
        for row in ctx.conn.execute(_DUE, {"now": now, "ours": ours}).fetchall():
            tasks.enqueue(ctx.conn, sync.TASK, key=sync.key_of(row["tenant_id"]), tenant_id=row["tenant_id"])


@tasks.handler(sync.TASK, one_at_a_time=True)
def write(ctx) -> dict:
    """One client's record, or the last write of one left behind."""
    conn, s = ctx.conn, settings.load(ctx.conn)
    if not settings.ready(s) or settings.waiting(s, utcnow()):
        return {"skipped": "not connected, or waiting"}
    kept = _Leftover(ctx, s) if "leftover" in ctx.payload else _Client(ctx, s)
    try:
        return {"did": kept.do()}
    except _Stop as stop:
        with transaction(conn, immediate=True):
            kept.stop(stop)
        return {"stopped": stop.why}
    except tools.ToolError as exc:
        with transaction(conn, immediate=True):
            # Everyone's, and only of the connection it was made with.
            if exc.everyone and all(settings.load(conn)[k] == s[k] for k in CONNECTED_WITH):
                _everyone_waits(conn, exc, s)
            if not (exc.everyone and exc.retry):
                kept.failed(str(exc))
        raise tasks.TaskFailed(_for_log(exc, s)) from exc
    except Exception:
        kept.failed("Something went wrong in Office Sentry. The server's log says what.")
        raise


def _everyone_waits(conn, exc: tools.ToolError, s: dict) -> None:
    if exc.retry:
        until = iso(parse_ts(utcnow()) + timedelta(seconds=exc.wait or WAIT))
        settings.save(conn, {"documentation.wait_until": until, "documentation.wait_why": str(exc)})
    else:
        settings.save(conn, {"documentation.problem": str(exc)})
        audit(conn, "", "documentation_stopped", detail=_for_log(exc, s))


class _Stop(Exception):
    """A person has to decide. ``why`` is a key of sync.CHOICES. ``found``: the record as it was then."""

    def __init__(self, why: str, words: str, found: tools.Found | None = None):
        super().__init__(words)
        self.why, self.found = why, found


def _retry_at(attempts: int) -> str:
    return iso(parse_ts(utcnow()) + RETRY_AFTER[min(attempts, len(RETRY_AFTER) - 1)])


# -- Whether a record may be written -------------------------------------------------------


class _Kept:
    """A record to write: a client's (``_Client``) or one left behind (``_Leftover``)."""

    def __init__(self, ctx, s: dict):
        self.ctx, self.conn, self.s = ctx, ctx.conn, s
        self.tool: tools.Tool | None = None
        self.kind: tools.RecordType | None = None
        self.install = settings.install(ctx.conn)

    def open(self) -> None:
        self.tool = settings.open_tool(self.conn, self.ctx.vault, self.s)
        self.kind = self.tool.record_type()
        if self.kind is None or self.kind.id != self.s["documentation.type_id"]:
            raise tools.ToolError(f"The record type “{content.TYPE_NAME}” isn't there any more.", everyone=True)

    def may_write(self, found: tools.Found | None, company_id: str, reference: str, seen, sending) -> tools.Found:
        """The record, if it's still ours and says what we left there. Raises _Stop if not."""
        name, company = self.tool.label, self.tool.company
        if found is None:
            raise _Stop(sync.DELETED, f"Its record isn't in {name} any more.")
        if found.type_id != self.kind.id:
            raise _Stop(sync.UNMARKED, f"Its record in {name} is another type of record now.")
        if found.company_id != str(company_id):
            raise _Stop(sync.MOVED, f"Its record was moved to another {company} in {name}.")
        if found.values["reference"] != reference:
            raise _Stop(sync.UNMARKED, f"The reference was taken out of its record in {name}, or changed.")
        if found.archived:
            raise _Stop(sync.ARCHIVED, f"Its record was archived in {name}.")
        if sending == f"{sync.REPLACING}{found.fingerprint}":
            return found
        if found.others:
            fields = ", ".join(f"“{f}”" for f, _ in found.others[:3])
            raise _Stop(sync.OTHERS, f"Somebody added to its record in {name} ({fields}).", found)
        if found.fingerprint != seen and found.wording != sending:
            raise _Stop(sync.EDITED, f"Somebody edited its record in {name}.", found)
        return found

    def write(self, company_id: str, record_id: str, name: str, values: dict[str, str]) -> tools.Found:
        """Write one of ours, and read it back."""
        self.tool.update(self.kind, company_id, record_id, name, values)
        return self.read_back(company_id, record_id, name, values)

    def read_back(self, company_id: str, record_id: str, name: str, values: dict[str, str]) -> tools.Found:
        found = self.tool.record(self.kind, company_id, record_id)
        if found is None:
            raise tools.ToolError(f"{self.tool.label} took the record, but it isn't there.", retry=True)
        lost = [f.name for f in content.FIELDS if bool(values.get(f.key)) != bool(found.values[f.key])]
        if lost or " ".join(found.name.split()) != " ".join(name.split()):
            what = ", ".join(lost[:3]) or "its title"
            raise tools.ToolError(
                f"{self.tool.label} took the record, but {what} didn't read back as sent, so it isn't as it should be. "
                "Please report this: Office Sentry was built from its documentation.",
                everyone=True,
            )
        return found


class _Client(_Kept):
    """The client's own record."""

    def __init__(self, ctx, s: dict):
        super().__init__(ctx, s)
        self.tenant = ctx.tenant
        self.row = settings.client(self.conn, self.tenant["id"]) if self.tenant else None

    def stop(self, stop: _Stop) -> None:
        there = stop.found.fingerprint if stop.found else None
        self._save(stopped=stop.why, problem=str(stop), there=there, checked_at=utcnow(), retry_at=None, attempts=0)
        audit(self.conn, "", "documentation_record_stopped", self.tenant["id"], stop.why)

    def failed(self, words: str) -> None:
        now = settings.client(self.conn, self.tenant["id"])
        if now is not None:
            self._save(problem=words, attempts=now["attempts"] + 1, retry_at=_retry_at(now["attempts"]))

    def _save(self, **values) -> None:
        sync.update(self.conn, self.tenant["id"], **values)

    def do(self) -> str:
        t, row = self.tenant, self.row
        if t is None or not t["enabled"] or t["archived_at"] or row is None or not row["on_at"] or row["stopped"]:
            return "nothing"
        if sync.left_by(self.conn, t):
            return "nothing"  # its old record first: it may be another client's company that holds it
        began = utcnow()
        record = content.build(
            self.conn,
            t,
            parts=settings.chosen_parts(settings.load(self.conn, t["id"])),
            link=alerts.tenant_link(self.ctx.cfg.base_url, t),
            install=self.install,
        )
        fresh = row["sent_at"] and (parse_ts(began) - parse_ts(row["sent_at"])) < sync.RENEW_AFTER
        same = record.digest == row["digest"] and (fresh or record.confirmed <= row["sent_at"])
        if same or not content.worth_sending(record):
            self._save(checked_at=began, problem=None, retry_at=None, attempts=0)
            return "nothing"
        self.open()
        self._right_company()
        wording = tools.wording(record.name, record.values)
        record_id = row["record_id"] or self._existing()
        if record_id:
            self._save(record_id=record_id)
            row = self.row = settings.client(self.conn, t["id"])
            old = self.tool.record(self.kind, row["company_id"], record_id)
            old = self.may_write(old, row["company_id"], record.values["reference"], row["seen"], row["sending"])
            # What's there now may be written over, whether it's ours or somebody chose to replace it. If the write
            # doesn't get there, it still may, but nothing newer.
            if not self._claim(sending=wording, seen=old.fingerprint):
                return "nothing"
            found = self.write(row["company_id"], record_id, record.name, record.values)
        else:
            emptied = self._emptied_before()
            # From here there may be a record whose ID nobody knows, so that's written down first.
            if not self._claim(creating_at=began, sending=wording):
                return "nothing"
            if emptied:
                record_id = emptied.id
                self.tool.update(self.kind, row["company_id"], record_id, record.name, record.values)
            else:
                record_id = self.tool.create(self.kind, row["company_id"], record.name, record.values)
            self._save(record_id=record_id)
            where = f"{row['company_name']} (#{row['company_id']}){', emptied before' if emptied else ''}"
            audit(self.conn, "", "documentation_record_made", t["id"], f"record {record_id} in {where}")
            found = self.read_back(row["company_id"], record_id, record.name, record.values)
        self._written(found, record, began)
        return "wrote"

    def _claim(self, **values) -> bool:
        """Note what's about to be written, unless the client was switched off, matched to another company or deleted
        since this began."""
        sets = ", ".join(f"{k} = ?" for k in values)
        sql = f"UPDATE documentation_clients SET {sets} WHERE tenant_id = ? AND company_id = ? AND on_at IS NOT NULL"
        where = (self.tenant["id"], self.row["company_id"])
        return self.conn.execute(sql, (*values.values(), *where)).rowcount == 1

    def _right_company(self) -> None:
        """The company is there, and called what it was when somebody said it's this client's."""
        row, called = self.row, self.tool.company_name(self.row["company_id"])
        if called is None:
            raise _Stop(sync.NO_COMPANY, f"{row['company_name']} isn't in {self.tool.label} any more, or is archived.")
        called = called[: settings.NAME_MAX]
        if called != row["company_name"]:
            settings.keep_name(self.conn, row["company_id"], called)
            raise _Stop(sync.RENAMED, f"{row['company_name']} is called {called} in {self.tool.label} now.")

    def _existing(self) -> str | None:
        """The record that a try which was cut off made. Any other that says it's this client's is a question."""
        row, reference = self.row, content.reference(self.install, self.tenant)
        ignored = set(row["ignored"].split())
        there = [r for r in self.tool.records(self.kind, row["company_id"]) if r.id not in ignored]
        mine = [r for r in there if r.values["reference"] == reference]
        if mine:
            if row["creating_at"] and len(mine) == 1:
                return mine[0].id
            self._save(record_id=mine[0].id, record_url=mine[0].url)
            raise _Stop(sync.FOUND, f"{self.tool.label} already has a record that says it's this client's.", mine[0])
        return None

    def _emptied_before(self) -> tools.Found | None:
        """This client's own record in this company, if it was emptied and nobody has touched it since. Another
        client's is never used: the tool keeps what it said before."""
        sql = "SELECT record_id FROM documentation_emptied WHERE tenant_id = ? AND company_id = ? ORDER BY rowid DESC"
        rows = self.conn.execute(sql, (self.tenant["id"], self.row["company_id"])).fetchall()
        values = content.emptied(self.install)
        emptied = tools.wording(content.CLEARED_NAME, values)
        for r in rows:
            if r["record_id"] in self.row["ignored"].split():
                continue
            found = self.tool.record(self.kind, self.row["company_id"], r["record_id"])
            if found is None or found.archived or found.others or found.wording != emptied:
                continue
            if any(found.values[k] for k, v in values.items() if not v):
                continue  # a picture has no words
            if found.type_id == self.kind.id and found.company_id == self.row["company_id"]:
                return found
        return None

    def _written(self, found: tools.Found, record: content.Record, began: str) -> None:
        with transaction(self.conn, immediate=True):
            now = settings.client(self.conn, self.tenant["id"])
            kept = {"record_url": found.url, "seen": found.fingerprint, "digest": record.digest}
            kept |= {"sending": None, "there": None}
            if now is None or now["record_id"] != found.id:
                # Deleted while it was being written, or matched to another company: its last write is still to come.
                sql = "UPDATE documentation_leftovers SET seen = ?, record_url = ? WHERE record_id = ?"
                self.conn.execute(sql, (found.fingerprint, found.url, found.id))
                return
            done = {"creating_at": None, "sent_at": began, "checked_at": began, "problem": None, "retry_at": None}
            self._save(**kept, **done, attempts=0)


class _Leftover(_Kept):
    """The last write of a record nobody keeps any more."""

    def __init__(self, ctx, s: dict):
        super().__init__(ctx, s)
        sql = "SELECT * FROM documentation_leftovers WHERE id = ?"
        self.row = self.conn.execute(sql, (ctx.payload["leftover"],)).fetchone()

    def _save(self, **values) -> None:
        sql = f"UPDATE documentation_leftovers SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?"
        self.conn.execute(sql, (*values.values(), self.row["id"]))

    def stop(self, stop: _Stop) -> None:
        if stop.why != sync.DELETED:
            self._save(problem=f"{stop} It was left as it is.", retry_at=None)
        elif self.row["what"] == sync.MARK:
            self._done("it isn't there any more")
        else:
            # A key that can't see the company any more gets the same answer, and the client's details are still there.
            self._save(problem=f"It isn't in {self.tool.label} any more, or this key can't see it.", retry_at=None)
            audit(
                self.conn, "", "documentation_record_not_emptied", detail=f"record {self.row['record_id']}: not found"
            )

    def failed(self, words: str) -> None:
        tried = self.row["attempts"] + 1
        self._save(problem=words, attempts=tried, retry_at=_retry_at(tried - 1) if tried < TRIES else None)

    def _done(self, how: str) -> None:
        self.conn.execute("DELETE FROM documentation_leftovers WHERE id = ?", (self.row["id"],))
        audit(self.conn, "", "documentation_record_left", detail=f"record {self.row['record_id']}: {how}")

    def do(self) -> str:
        row = self.row
        if row is None:
            return "nothing"
        self.open()
        company, record_id = row["company_id"], row["record_id"]
        if record_id is None:
            there = self.tool.records(self.kind, company)
            record_id = next((r.id for r in there if r.values["reference"] == row["reference"]), None)
            if record_id is None:
                if row["what"] == sync.EMPTY and self.tool.company_name(company) is None:
                    raise _Stop(sync.DELETED, "It isn't there, and nor is its company.")
                self._done("it was never made")
                return "nothing"
            self._save(record_id=record_id)
            # The client may still have it too, without knowing its ID either.
            self.conn.execute(
                "UPDATE documentation_clients SET record_id = ?, creating_at = NULL WHERE record_id IS NULL"
                " AND creating_at IS NOT NULL AND company_id = ? AND ? = ? || tenant_id",
                (record_id, company, row["reference"], content.reference(self.install, {"id": ""})),
            )
        old = self.tool.record(self.kind, company, record_id)
        empty = content.emptied(self.install)
        if row["what"] == sync.EMPTY:
            name, values, how = content.CLEARED_NAME, empty, "emptied"
        else:
            since = content.day(parse_ts(row["created_at"]))
            name = old.name if old else ""
            values = (old.values if old else {}) | {"state": f"{content.STOPPED} {since}"}
            how = "marked as no longer updated"
        if old and old.company_id == company and old.wording == tools.wording(name, values):
            found = old  # a try that was cut off had done it
        else:
            self.may_write(old, company, row["reference"], row["seen"], row["sending"])
            self._save(sending=tools.wording(name, values))
            found = self.write(company, record_id, name, values)
        with transaction(self.conn, immediate=True):
            self._done(how)
            if row["what"] == sync.EMPTY:
                sql = (
                    "INSERT OR REPLACE INTO documentation_emptied (record_id, tenant_id, company_id)"
                    " SELECT ?, id, ? FROM tenants WHERE ? || id = ?"
                )
                ours = content.reference(self.install, {"id": ""})
                self.conn.execute(sql, (record_id, company, ours, row["reference"]))
            # A client that's off still has it: switching it on goes on from what it says now.
            sql = "UPDATE documentation_clients SET seen = ?, sending = NULL, digest = NULL WHERE record_id = ?"
            self.conn.execute(sql, (found.fingerprint, record_id))
        return how
