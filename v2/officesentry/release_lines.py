"""Release numbers, and the lines of releases kept going for years beside ``main``.

A line is a major and minor version: 3.0.0, 3.0.1 and so on are the 3.0 line. Releases are made from ``main``.
Once ``main`` has moved past a long-term version, that version's fixes are made from its maintenance branch
(``maintenance-3.0``) instead (CONTRIBUTING.md, "Fixes to the long-term version").

The portal, the updater, the release workflow (``scripts/release_line.py``) and the image clean-up
(``scripts/prune_images.py``) all go by this file. The scripts load it by its path on a bare Python, so it
uses the standard library only and imports nothing of Office Sentry's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# The long-term versions. The updater takes a release from a maintenance branch only for a line listed here,
# in the code of the release that is already running, so the next one goes in here, and in a fix to the one before
# it, ahead of its first release. Each is the first version of a major one (X.0): that is what an install that
# follows the long-term version is offered next (``updates.fits``).
LONG_TERM = ((3, 0),)

VERSION = re.compile(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})", re.ASCII)


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str | None) -> Version | None:
        """``2.3.0`` (or ``v2.3.0``) as a Version; None for anything else, pre-releases included."""
        match = VERSION.fullmatch((text or "").strip().removeprefix("v"))
        return cls(*(int(p) for p in match.groups())) if match else None

    @property
    def line(self) -> tuple[int, int]:
        return self.major, self.minor

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


def maintenance_branch(version: Version) -> str:
    """The branch besides ``main`` that ``version`` may be released from, or "". Only a fix to a long-term
    version has one: its first release (3.0.0) comes from ``main`` like any other."""
    return f"maintenance-{version.major}.{version.minor}" if version.line in LONG_TERM and version.patch else ""
