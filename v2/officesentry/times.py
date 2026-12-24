"""How times are stored: UTC to the second, "2026-10-01T09:30:00Z", so they sort as text.

``db.iso`` writes a time this way, whatever its time zone. For a time that's already in UTC, ``strftime(ISO)`` does.
"""

from __future__ import annotations

ISO = "%Y-%m-%dT%H:%M:%SZ"
