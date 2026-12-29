"""Writes the number of reports and checks into the documents and the website, from the code, so nobody types them:

    cd v2; PYTHONPATH=. python scripts/fill_counts.py

``tests/test_report_counts.py`` fails until it's been run, and says so.
"""

from __future__ import annotations

import re
from pathlib import Path

from officesentry.reports import library, specific
from officesentry.rules import RULES

ROOT = Path(__file__).resolve().parents[2]
PLACES = (
    (ROOT, "*.md"),
    (ROOT / "v2", "*.md"),
    (ROOT / "v2" / "docs", "**/*.md"),
    (ROOT / "website" / "pages", "**/*.md"),
    (ROOT / "website" / "templates", "**/*.html"),
)
# Another product's reports, a client's own choice of them, or a release's.
NOT_OURS = re.compile(r"(over|than|first|its|new|of) $", re.I)
DETAILED = re.compile(r"(?<=about )[\d,]{5,}(?=\s+(?:of them behind|detailed|specific))")


def filled(text: str) -> str:
    """``text`` with today's numbers in it."""
    for what, right in (("reports", library.count()), ("checks", len(RULES))):

        def number(m: re.Match, right=right) -> str:
            # Fewer than half are some of them, such as the checks in one standard.
            some = int(m[0]) < right / 2 or NOT_OURS.search(m.string[max(0, m.start() - 8) : m.start()])
            return m[0] if some else str(right)

        text = re.sub(rf"\b(?!365)\d{{2,}}(?= {what}\b(?! could run))", number, text)
    return DETAILED.sub(f"{specific.count() // 100 * 100:,}", text)


def documents():
    for folder, pattern in PLACES:
        for path in sorted(folder.glob(pattern)):
            if path.name != "CHANGELOG.md":  # what each release had
                yield path


def main() -> None:
    for path in documents():
        text = path.read_text(encoding="utf-8")
        if (new := filled(text)) != text:
            path.write_text(new, encoding="utf-8")
            print(path.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    main()
