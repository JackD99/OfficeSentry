"""How times are stored: UTC to the second, "2026-10-01T09:30:00Z", so they sort as text.

``db.iso`` writes a time this way, whatever its time zone. For a time that's already in UTC, ``strftime(ISO)`` does.
"""

from __future__ import annotations

from datetime import UTC, datetime

ISO = "%Y-%m-%dT%H:%M:%SZ"


def parse_iso(value: str) -> datetime:
    """A time we stored. For one from Microsoft, which may be missing or unreadable, use ``devices.parse_ts``."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def from_unix(ts: int) -> str:
    """Seconds since 1970, as times are stored."""
    return datetime.fromtimestamp(ts, UTC).strftime(ISO)


def to_the_minute(value) -> str:
    """A stored time as reports list it, "2026-10-01 09:30"; "" for anything else."""
    return value[:16].replace("T", " ") if isinstance(value, str) and len(value) >= 16 else ""
