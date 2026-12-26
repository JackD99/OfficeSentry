"""How this Office Sentry is used, and the walkthrough that sets a new one up.

Someone runs it for the **clients** they look after (an MSP), or for their **own company** alone. An MSP reaches its
clients through Microsoft partner access (GDAP), or each client approves separately. Three settings hold it all: what
they said (``USE``, ``WAY``) and whose screen the walkthrough is open on (``OPEN``).

Only creating the first admin opens the walkthrough (``begin``), so an install that's already in use is never
interrupted by it. Its steps are the Get started checklist's (``first_run.py``), read from what's stored.

An install that never said is an MSP's, as every one was before 2.26.0. Saying something else changes which pages the
menu and Settings offer and some words, and nothing that's stored: it can be changed back at any time.
"""

from __future__ import annotations

from dataclasses import dataclass

USE, WAY, OPEN = "setup_guide.use", "setup_guide.way", "setup_guide.open"
COMPANY, MSP = "company", "msp"
USES = (COMPANY, MSP)
GDAP, EACH = "gdap", "each"
WAYS = (GDAP, EACH)

_SAVE = "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value"


@dataclass(frozen=True)
class Choice:
    use: str = ""  # COMPANY, MSP or "" when nobody has said
    way: str = ""  # GDAP, EACH or "": only asked of an MSP

    @property
    def company(self) -> bool:
        return self.use == COMPANY

    @property
    def gdap(self) -> bool:
        return self.use == MSP and self.way == GDAP

    @property
    def made(self) -> bool:
        """Whether every question that applies has been answered."""
        return self.company or bool(self.use and self.way)


def choice(conn) -> Choice:
    found = {
        r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings WHERE key IN (?, ?)", (USE, WAY))
    }
    use, way = found.get(USE), found.get(WAY)
    return Choice(use if use in USES else "", way if way in WAYS else "")


def choose(conn, use: str, way: str = "") -> Choice:
    """Keep what they said. An MSP that hasn't said how it reaches its clients yet is asked next."""
    if use not in USES or (way and way not in WAYS):
        raise ValueError(use, way)
    conn.execute(_SAVE, (USE, use))
    if way or use == COMPANY:
        conn.execute(_SAVE, (WAY, way))
    return choice(conn)


def one_company(conn) -> bool:
    """Whether to leave out what's only for looking after several clients: they said it's their own company, and there
    is one tenant at most. With a second one there is something to compare, so everything is back."""
    if not choice(conn).company:
        return False
    return conn.execute("SELECT COUNT(*) FROM tenants WHERE archived_at IS NULL").fetchone()[0] <= 1


def begin(conn, user_id: int) -> None:
    """Open the walkthrough on this person's screen, until they put it away or finish it."""
    conn.execute(_SAVE, (OPEN, str(user_id)))


def put_away(conn, user_id: int) -> None:
    conn.execute("DELETE FROM settings WHERE key = ? AND value = ?", (OPEN, str(user_id)))


def is_open(conn, user_id: int) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (OPEN,)).fetchone()
    return row is not None and row["value"] == str(user_id)
