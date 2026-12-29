"""An installed copy of Office Sentry holds only the files ``pyproject.toml`` lists."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_file_the_app_reads_is_installed():
    """A folder that's renamed or added, but not listed, works in a checkout and is missing once installed."""
    listed = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]
    package = ROOT / "officesentry"
    installed = {path for pattern in listed["officesentry"] for path in package.glob(pattern)}
    files = {p for p in package.rglob("*") if p.is_file() and p.suffix not in {".py", ".pyc"}}
    assert files and sorted(str(p.relative_to(package)) for p in files - installed) == []
