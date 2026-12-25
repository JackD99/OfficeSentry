"""What we call ourselves wherever a client can read who did something: the MSP's name, never a member of staff's.

A report, review, email or download is read by clients or sent on to them, and one copy of each serves everybody. So
whoever accepted a risk, confirmed a change or gave an answer is "Harbour IT" there. Pages only the team opens, and the
activity log, name the person.
"""

from __future__ import annotations

UNNAMED = "your IT provider"  # inside a sentence, until there's a name under Branding


def ours(conn) -> str:
    """The MSP's name, or "your IT provider" until there's one."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'brand_name'").fetchone()
    return (row[0] if row else "") or UNNAMED


def starting(name: str) -> str:
    """``ours`` at the start of a sentence or alone in a cell. A name somebody chose stays as they wrote it."""
    return "Your IT provider" if name == UNNAMED else name
