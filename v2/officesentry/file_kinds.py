"""What's in a document library, counted as its files go by: kinds of file by their ending, how old they are, how large,
and how near their paths come to SharePoint's limit. Only counts are kept, never a file's name."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta

MB, GB = 1024**2, 1024**3
KINDS_KEPT = 40  # endings kept for each library, besides those below; the rest are counted together
OTHER, NONE = "other", ""  # the endings not kept, and files without one
PATH_LIMIT, PATH_NEAR = 400, 350  # characters after the site's address: Microsoft's limit, and close to it
AGES = (1, 3, 5, 7)  # years: under 1, 1 to 3, 3 to 5, 5 to 7, over 7, then no date
SIZES = (MB, 10 * MB, 100 * MB, GB)  # empty, under each of these, larger, then not said

# Each kind, and the endings that say so. A report groups by these, so a change here needs no new scan.
KINDS = {
    "Documents": "docx dotx docm dotm odt rtf txt md pages wpd",
    "Spreadsheets": "xlsx xlsm xlsb xltx xltm csv ods numbers",
    "Presentations": "pptx pptm ppsx potx potm odp key",
    "Old Office files": "doc dot xls xlt xla pps ppt pot pub",
    "PDF": "pdf xps",
    "Pictures": "jpg jpeg png gif bmp tif tiff heic heif webp svg ico raw cr2 cr3 nef arw dng psd",
    "Video": "mp4 m4v mov avi wmv mkv webm mpg mpeg mts m2ts 3gp flv",
    "Audio": "mp3 m4a wav wma aac flac ogg opus amr",
    "Emails": "msg eml",
    "Mail archives": "pst ost mbox olm",
    "Backups and disk images": "bak bkf vhd vhdx vmdk ova ovf iso img dmg tib vbk vib gho wim qbb",
    "Zipped files": "zip rar 7z tar gz tgz bz2 xz cab",
    "Programs": "exe msi msix appx dll com scr apk pkg jar sys",
    "Scripts": "ps1 psm1 bat cmd vbs vbe js jse wsf hta sh py reg",
    "Databases": "accdb mdb accde mde sqlite sqlite3 db dbf mdf ldf fdb qbw qbm",
    "Drawings and design": "dwg dxf dwf rvt skp vsd vsdx ai eps indd stl step stp",
    "Notebooks": "one onetoc2 onepkg",
    "Web pages": "aspx html htm css json xml",
}  # fmt: skip
KIND_OF = {ending: kind for kind, endings in KINDS.items() for ending in endings.split()}
# Endings always kept, however few there are: a report asks after each of these by name.
ASKED_FOR = frozenset(
    ending
    for kind in ("Old Office files", "Mail archives", "Backups and disk images", "Programs", "Scripts", "Databases")
    for ending in KINDS[kind].split()
)
# Kinds of file worth naming the largest of, and why.
PROGRAM, ARCHIVE, DATABASE, LONG_PATH = "program", "archive", "database", "long path"
WORTH_NAMING = {
    "Programs": PROGRAM,
    "Scripts": PROGRAM,
    "Mail archives": ARCHIVE,
    "Backups and disk images": ARCHIVE,
    "Databases": DATABASE,
}
_ENDING = re.compile(r"[a-z0-9]{1,10}")


def ending(name) -> str:
    """ "docx" for "Plan v2.docx". Something after a dot that isn't like an ending doesn't count ("Notes 1. draft")."""
    if not isinstance(name, str) or "." not in name.strip("."):
        return NONE
    last = name.rsplit(".", 1)[1].lower()
    return last if _ENDING.fullmatch(last) and not last.isdigit() else NONE


def kind_of(ending: str) -> str:
    return "No ending" if ending == NONE else KIND_OF.get(ending, "Everything else")


class Tally:
    """One library's files, counted."""

    def __init__(self, now: datetime):
        self.lines = [(now - timedelta(days=round(365.25 * y))).strftime("%Y-%m-%dT%H:%M:%SZ") for y in AGES]
        self.files, self.bytes = Counter(), Counter()
        self.ages = [[0, 0] for _ in range(len(AGES) + 2)]
        self.sizes = [[0, 0] for _ in range(len(SIZES) + 3)]
        self.long, self.near = 0, 0

    def add(self, name, path: str, size: int, modified, sized: bool) -> None:
        """``path`` is the file's from the start of its site. ``sized`` is whether SharePoint gave a size at all: a
        file it says nothing of isn't an empty one."""
        kind = ending(name)
        self.files[kind] += 1
        self.bytes[kind] += size
        old = sum(modified < line for line in self.lines) if modified else len(AGES) + 1
        large = len(SIZES) + 2 if not sized else 0 if size <= 0 else 1 + sum(size >= limit for limit in SIZES)
        for band in (self.ages[old], self.sizes[large]):
            band[0] += 1
            band[1] += size
        length = len(path.strip("/"))
        self.long += length > PATH_LIMIT
        self.near += PATH_NEAR <= length <= PATH_LIMIT

    def data(self) -> dict:
        first = sorted(self.files, key=lambda k: (-self.bytes[k], -self.files[k], k))
        kept = set(first[:KINDS_KEPT]) | (ASKED_FOR & self.files.keys())
        kinds = {k: [self.files[k], self.bytes[k]] for k in sorted(kept)}
        if rest := self.files.keys() - kept:
            kinds[OTHER] = [sum(self.files[k] for k in rest), sum(self.bytes[k] for k in rest)]
        return {"kinds": kinds, "ages": self.ages, "sizes": self.sizes, "longPaths": [self.long, self.near]}
