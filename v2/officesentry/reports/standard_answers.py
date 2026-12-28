"""The MSP's standard answers: what it says about its own service (backups, antivirus, remote access) on every form,
written once and used for the clients somebody chose.

A standard answer fills a question only where all of this holds (``evidence_answers.apply_answers``):

* somebody ticked this client for it, or ticked "clients we add later" and this client came after that;
* nobody has saved an answer for this client, which always wins and is never changed from here;
* Microsoft 365 data doesn't answer the question, or argue against the answer;
* it was written or confirmed in the last year (``MAX_AGE_DAYS``).

It's read as the form is built, never copied into a client's answers, and nothing makes one from what was written for
a client: an answer about one client can't reach another's form.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from .. import our_name
from ..db import audit, transaction, utcnow
from .evidence_base import MAX_NOTE, NO, PARTLY, YES, Standard, saved_version

ANSWERS = (YES, PARTLY, NO)
MAX_AGE_DAYS = 365  # after this, somebody has to say an answer is still right


class Changed(Exception):
    """Somebody else changed the answer after the page was opened."""


def is_old(at: str | None, now: datetime | None = None) -> bool:
    """Whether an answer last written or confirmed ``at`` needs confirming. One with no readable date does."""
    try:
        when = datetime.fromisoformat((at or "").replace("Z", "+00:00"))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return (now or datetime.now(UTC)) - when > timedelta(days=MAX_AGE_DAYS)


def _standard(row, now: datetime | None, ours: str, used: bool = False) -> Standard:
    return Standard(
        row["question_key"],
        row["answer"],
        row["note"],
        bool(row["new_clients"]),
        row["written_by"],
        row["written_at"],
        row["confirmed_by"] or "",
        row["confirmed_at"] or "",
        is_old(row["confirmed_at"] or row["written_at"], now),
        used,
        ours,
    )


def for_tenant(conn, tenant_id: int, now: datetime | None = None) -> dict[str, Standard]:
    """Every standard answer by question, each saying whether it's used for this client."""
    rows = conn.execute(
        "SELECT s.*, COALESCE(c.used, s.new_clients) AS used FROM standard_answers s"
        " LEFT JOIN standard_answer_clients c ON c.question_key = s.question_key AND c.tenant_id = ?"
        " ORDER BY s.question_key",
        (tenant_id,),
    )
    ours = our_name.ours(conn)
    return {r["question_key"]: _standard(r, now, ours, bool(r["used"])) for r in rows}


def every(conn, now: datetime | None = None) -> dict[str, Standard]:
    ours = our_name.ours(conn)
    return {r["question_key"]: _standard(r, now, ours) for r in conn.execute("SELECT * FROM standard_answers")}


def clients(conn, key: str) -> set[int]:
    """The clients a standard answer is used for, those with an answer of their own included."""
    rows = conn.execute(
        "SELECT t.id FROM standard_answers s JOIN tenants t"
        " LEFT JOIN standard_answer_clients c ON c.question_key = s.question_key AND c.tenant_id = t.id"
        " WHERE s.question_key = ? AND COALESCE(c.used, s.new_clients) = 1",
        (key,),
    )
    return {r["id"] for r in rows}


def with_own(conn, key: str) -> set[int]:
    """The clients somebody has saved an answer for, which the standard one leaves alone."""
    rows = conn.execute("SELECT tenant_id FROM evidence_answer_overrides WHERE question_key = ?", (key,))
    return {r["tenant_id"] for r in rows}


def own_counts(conn, keys: Collection[str]) -> dict[int, int]:
    """How many of these questions each client has an answer of its own to, for those with any."""
    marks = ",".join("?" * len(keys))
    rows = conn.execute(
        f"SELECT tenant_id, COUNT(*) AS n FROM evidence_answer_overrides WHERE question_key IN ({marks})"
        " GROUP BY tenant_id",
        tuple(keys),
    )
    return {r["tenant_id"]: r["n"] for r in rows}


def page_version(conn, key: str) -> str:
    """What the page to edit an answer was drawn from: its words and its clients."""
    found = every(conn).get(key)
    return saved_version(found.version, found.new_clients, sorted(clients(conn, key))) if found else ""


def save(
    conn,
    key: str,
    answer: str,
    note: str,
    chosen: Collection[int],
    shown: Collection[int],
    new_clients: bool,
    username: str,
    seen: str,
) -> None:
    """Write the answer and who it's used for. ``shown`` are the clients on the page the choice was made on: one added
    since keeps following ``new_clients``. ``seen`` is that page's ``page_version``."""
    note = note.replace("\r\n", "\n").strip()[:MAX_NOTE]
    if answer not in ANSWERS or not note:
        raise ValueError("an answer and its text are needed")
    with transaction(conn):
        if page_version(conn, key) != seen:
            raise Changed
        before, used = every(conn).get(key), clients(conn, key)
        now = utcnow()
        if before is None:
            conn.execute(
                "INSERT INTO standard_answers (question_key, answer, note, new_clients, written_by, written_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (key, answer, note, int(new_clients), username, now),
            )
        elif (before.answer, before.note) != (answer, note):
            conn.execute(
                "UPDATE standard_answers SET answer = ?, note = ?, new_clients = ?, written_by = ?, written_at = ?,"
                " confirmed_by = NULL, confirmed_at = NULL WHERE question_key = ?",
                (answer, note, int(new_clients), username, now, key),
            )
        else:  # only its clients: the words are still from who wrote them, when they did
            conn.execute("UPDATE standard_answers SET new_clients = ? WHERE question_key = ?", (int(new_clients), key))
        known = {r["id"] for r in conn.execute("SELECT id FROM tenants")} & set(shown)
        conn.executemany(
            "INSERT INTO standard_answer_clients (question_key, tenant_id, used) VALUES (?, ?, ?)"
            " ON CONFLICT (question_key, tenant_id) DO UPDATE SET used = excluded.used",
            [(key, t, int(t in chosen)) for t in sorted(known)],
        )
        # The words can say anything, so the log records only the question, the answer and who it's used for.
        if before is None or (before.answer, before.note) != (answer, note):
            audit(conn, username, "standard_answer_written", detail=f"{key}: {answer}")
        if new_clients != (before.new_clients if before else False):
            audit(conn, username, "standard_answer_new_clients", detail=f"{key}: {'on' if new_clients else 'off'}")
        after = clients(conn, key)
        for tenant_id in sorted(after - used):
            audit(conn, username, "standard_answer_used", tenant_id, key)
        for tenant_id in sorted(used - after):
            audit(conn, username, "standard_answer_not_used", tenant_id, key)


def use(conn, key: str, tenant_id: int, used: bool, username: str) -> bool:
    """Use the standard answer for one client, or stop. Returns whether anything changed."""
    with transaction(conn):
        if key not in every(conn) or used == (tenant_id in clients(conn, key)):
            return False
        conn.execute(
            "INSERT INTO standard_answer_clients (question_key, tenant_id, used) VALUES (?, ?, ?)"
            " ON CONFLICT (question_key, tenant_id) DO UPDATE SET used = excluded.used",
            (key, tenant_id, int(used)),
        )
        audit(conn, username, "standard_answer_used" if used else "standard_answer_not_used", tenant_id, key)
    return True


def confirm(conn, key: str, username: str, seen: str) -> None:
    """Say the answer is still right, for every client it's used for. ``seen`` is the ``version`` they read."""
    with transaction(conn):
        found = every(conn).get(key)
        if found is None or found.version != seen:
            raise Changed
        conn.execute(
            "UPDATE standard_answers SET confirmed_by = ?, confirmed_at = ? WHERE question_key = ?",
            (username, utcnow(), key),
        )
        audit(conn, username, "standard_answer_confirmed", detail=key)


def remove(conn, key: str, username: str) -> bool:
    with transaction(conn):
        used = clients(conn, key)
        gone = conn.execute("DELETE FROM standard_answers WHERE question_key = ?", (key,)).rowcount
        if gone:
            for tenant_id in sorted(used):
                audit(conn, username, "standard_answer_not_used", tenant_id, key)
            audit(conn, username, "standard_answer_deleted", detail=key)
    return bool(gone)


def cache_facts(conn, tenant_id: int, now: datetime) -> list:
    """What a stored row built from this client's answers depends on here (``precomputed.py``)."""
    return [[s.key, s.answer, s.version, s.old] for s in for_tenant(conn, tenant_id, now).values() if s.used]
