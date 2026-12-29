"""Questions an approver asks a colleague about a client's month before approving it (``review_questions``).

One question goes to one person who can open that client's review. It waits on their My work until somebody answers, and
the answer shows on the review. It's for the team only: no report, client portal, API answer or email reads this table,
and a question that's open warns whoever approves but doesn't stop them.
"""

from __future__ import annotations

from .db import utcnow

MAX = 1000  # characters of a question or an answer

_WITH_NAMES = (
    "SELECT q.*, u.username AS asked_name FROM review_questions q LEFT JOIN users u ON u.id = q.asked_of WHERE "
)


def of_month(conn, tenant_id: int, period: str) -> list:
    """A client's questions for one month, those still open first, then the latest."""
    return conn.execute(
        _WITH_NAMES + "q.tenant_id = ? AND q.period = ? ORDER BY q.answered_at IS NOT NULL, q.id DESC",
        (tenant_id, period),
    ).fetchall()


def get(conn, question_id: int):
    return conn.execute(_WITH_NAMES + "q.id = ?", (question_id,)).fetchone()


def ask(conn, tenant_id: int, period: str, question: str, by: str, of: int) -> int:
    return conn.execute(
        "INSERT INTO review_questions (tenant_id, period, question, asked_by, asked_of, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, period, question, by, of, utcnow()),
    ).lastrowid


def answer(conn, question_id: int, text: str, by: str) -> bool:
    """Whether this was the answer: the first one stays."""
    return (
        conn.execute(
            "UPDATE review_questions SET answer = ?, answered_by = ?, answered_at = ?"
            " WHERE id = ? AND answered_at IS NULL",
            (text, by, utcnow(), question_id),
        ).rowcount
        > 0
    )


def waiting_for(conn, user_id: int, tenant_ids) -> list:
    """The open questions asked of somebody, oldest first, at these clients only."""
    seen = set(tenant_ids)
    rows = conn.execute(_WITH_NAMES + "q.asked_of = ? AND q.answered_at IS NULL ORDER BY q.id", (user_id,)).fetchall()
    return [q for q in rows if q["tenant_id"] in seen]
