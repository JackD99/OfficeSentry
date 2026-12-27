"""Rows for the entries that name files, and who last changed them: who last changed the files on each site, files named
like passwords or keys, and the largest programs, archives and databases with the longest paths.
``file_names_joined.py`` has the entries.

All are for staff alone (``staff_tables.ABOUT_ONE_PERSON``), and nothing is read until the client has been told
(``extra_data.py``). Each list is cut (``collectors/sharepoint_files.py``), so the page says how many there are in all.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from ... import extra_data, file_kinds
from ...collectors.sharepoint_files import CHANGERS, EACH_MOST, KINDS, NOTABLE, PEOPLE_MOST, SECRETS
from ...file_kinds import ARCHIVE, DATABASE, LONG_PATH, PROGRAM
from ...file_names import CLIENT_MOST, SITE_MOST
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Link, Section, _date
from ..registry import source
from ..sharepoint import NOT_KNOWN, size, url_key
from .files_tables import BLOCKED, DELETED, FILES, IDENTITY, People, tail
from .libraries_tables import NOT_HELD, _counted, _share, _site
from .staff_tables import ABOUT_ONE_PERSON

STORAGE = "sharepoint_storage"
LAST_ONLY = "It says who changed each file last, not everybody who worked on it."


def _read(snap: TenantSnapshot, report: DataReport, item: str) -> tuple[list[dict], list[dict]] | None:
    """(the libraries it was read for, the rows kept), or None with ``report.unavailable`` set."""
    if why := extra_data.why_not(snap, item, STORAGE):
        report.unavailable = why
        return None
    libraries = _counted(snap, report)
    if libraries is None:
        return None
    read = [r for r in libraries if item in (r.get("byName") or ())]
    if libraries and not read:
        report.unavailable = "This hasn't been read yet. The next collection reads it."
        return None
    if missing := len(libraries) - len(read):
        report.notes.append(f"{plural(missing, 'library', 'libraries')} haven't been read for this yet.")
    return read, snap.objects(STORAGE, KINDS[item]) or []


def _file(r: dict):
    name = r.get("name") or "?"
    return Link(name, r["webUrl"]) if r.get("webUrl") else name


def _folder(r: dict) -> str:
    return "/".join([r.get("library") or "?", *str(r.get("path") or "").split("/")[:-1]])


# -- Who last changed them -------------------------------------------------------------------------


@source(
    "site-last-changed",
    "Who last changed the files on each site",
    "The people who last changed the files on each SharePoint site, and how many of those people have left.",
    (STORAGE, "users", "user_details"),
    needs=(FILES, IDENTITY),
    **ABOUT_ONE_PERSON,
)
def site_last_changed(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found = _read(snap, report, CHANGERS)
    if found is None:
        return
    people = People(snap)
    each = Section(
        "Who last changed the files on each site",
        ["Site", "Person", "Account", "Department", "Files", "Share of the site's files", "Latest change"],
        intro=f"{LAST_ONLY} A sync, a move or a tool can change many files at once. {NOT_HELD}",
        empty="There are no files.",
        needs=(STORAGE, "users"),
        about=("Site", "Person"),
        compare=False,
    )
    sites = Section(
        "Sites whose files were last changed by people who have left",
        ["Site", "Files", "People", "Files by people who have left", "Share of the files", "Their latest change"],
        intro=f"People whose account is blocked or deleted. {LAST_ONLY} {NOT_HELD}",
        empty="There are no files.",
        needs=(STORAGE, "users"),
        about=("Site",),
        compare=False,
    )
    lines = []
    for r in sorted(found[1], key=lambda r: str(r.get("site") or "").lower()):
        editors, more = r.get("editors") or [], (r.get("others") or 0) + (r.get("unnamed") or 0)
        files = sum(n for _, n, _ in editors) + more
        if not files:
            continue
        gone, latest, unsure = 0, "", bool(more)
        for who, n, last in editors:
            account = people.status(who)
            left = account in (BLOCKED, DELETED)
            unsure = unsure or account == NOT_KNOWN
            if left:
                gone, latest = gone + n, max(latest, last or "")
            each.add(
                [
                    _site(r),
                    who,
                    account,
                    people.department(people.find(who)),
                    n,
                    _share(n, files),
                    _date(last) or NOT_KNOWN,
                ],
                "low" if left else None,
            )
        for n, called in ((r.get("others"), f"Everybody past the first {PEOPLE_MOST}"), (r.get("unnamed"), "No name")):
            if n:
                each.add([_site(r), called, "", "", n, _share(n, files), ""])
        lines.append(
            [
                _site(r),
                files,
                f"Over {PEOPLE_MOST}" if r.get("others") else len(editors),
                gone if gone or not unsure else NOT_KNOWN,
                _share(gone, files) if gone or not unsure else NOT_KNOWN,
                _date(latest) or "",
            ]
        )
    for line in sorted(lines, key=lambda x: -(x[3] if isinstance(x[3], int) else 0) / x[1]):
        sites.add(line, "medium" if isinstance(line[3], int) and line[3] * 2 > line[1] else None)
    tail(report, each, sites, people=people)


# -- Named like passwords --------------------------------------------------------------------------


@source(
    "library-secret-names",
    "Files named like passwords or keys",
    "Files anywhere in SharePoint whose names look like passwords, sign-in details or keys.",
    (STORAGE, "users"),
    needs=(FILES, IDENTITY),
    **ABOUT_ONE_PERSON,
)
def library_secret_names(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found = _read(snap, report, SECRETS)
    if found is None:
        return
    libraries, files = found
    people = People(snap)
    table = Section(
        "Files named like passwords or keys",
        ["File", "Why it's here", "Site", "Folder", "Last changed", "Last changed by", "Account"],
        intro="A name is a hint, not proof. If a file does hold passwords, move them to a password manager and delete "
        f"the file, older versions too. Only English words are looked for. {NOT_HELD}",
        empty="No file has a name like a password or a key.",
        needs=(STORAGE,),
        about=("File", "Site"),
        compare=False,
    )
    for r in sorted(files, key=lambda r: str(r.get("lastModified") or ""), reverse=True):
        why = r.get("why") or ""
        table.add(
            [
                _file(r),
                f"Ends in {why}" if why.startswith(".") else f"Says “{why}”",
                _site(r),
                _folder(r),
                _date(r.get("lastModified")) or NOT_KNOWN,
                r.get("modifiedBy") or NOT_KNOWN,
                people.status(r.get("modifiedBy")),
            ],
            "medium",
        )
    sites = Section(
        "Sites with files named like passwords or keys",
        ["Site", "Files", "Listed by name"],
        intro=f"Every file is counted, and up to {SITE_MOST} a site are listed by name. {NOT_HELD}",
        empty="No file has a name like a password or a key.",
        needs=(STORAGE,),
        about=("Site",),
        compare=False,
    )
    counted: dict[str, list] = {}
    for r in libraries:
        counted.setdefault(url_key(r.get("siteUrl")), [r, 0])[1] += r.get("namedLikeSecrets") or 0
    listed: dict[str, int] = defaultdict(int)
    for r in files:
        listed[url_key(r.get("siteUrl"))] += 1
    for key, (r, n) in sorted(counted.items(), key=lambda kv: -kv[1][1]):
        if n:
            sites.add([_site(r), n, listed[key]], "medium")
    if (whole := sum(n for _, n in counted.values())) > len(files):
        report.notes.append(
            f"{whole:,} files have names like these. This lists {len(files):,}, the latest changed: at most "
            f"{SITE_MOST} for each site and {CLIENT_MOST} in all."
        )
    tail(report, table, sites)


# -- Worth a look ----------------------------------------------------------------------------------

CALLED = {PROGRAM: "Program or script", ARCHIVE: "Mail archive or backup", DATABASE: "Database"}
IN_ALL = {PROGRAM: "programs and scripts", ARCHIVE: "mail archives and backups", DATABASE: "databases"}


@source(
    "notable-files",
    "Programs, archives, databases and long paths",
    "The largest programs, mail archives, backups and databases in SharePoint, and files whose paths are too long.",
    (STORAGE, "users"),
    needs=(FILES, IDENTITY),
    **ABOUT_ONE_PERSON,
)
def notable_files(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found = _read(snap, report, NOTABLE)
    if found is None:
        return
    libraries, files = found
    people = People(snap)

    def changed(r: dict) -> list:
        who = r.get("modifiedBy")
        return [_date(r.get("lastModified")) or NOT_KNOWN, who or NOT_KNOWN, people.status(who)]

    table = Section(
        "Largest programs, archives and databases",
        ["File", "What it is", "Kind", "Site", "Folder", "Size", "Last changed", "Last changed by", "Account"],
        intro=f"Told by the end of each file's name, such as .exe. Sizes include older versions. {NOT_HELD}",
        empty="There are no files like these.",
        needs=(STORAGE,),
        about=("File", "Site"),
        compare=False,
    )
    for r in sorted(files, key=lambda r: -(r.get("total") or 0)):
        ending = file_kinds.ending(r.get("name"))
        for why in r.get("why") or ():
            if why in CALLED:
                table.add(
                    [
                        _file(r),
                        CALLED[why],
                        file_kinds.kind_of(ending),
                        _site(r),
                        _folder(r),
                        size(r.get("total") or 0),
                        *changed(r),
                    ]
                )
    paths = Section(
        "Files with paths over 400 letters",
        ["File", "Letters", "Site", "Folder", "Size", "Last changed", "Last changed by", "Account"],
        intro="SharePoint allows 400 letters for a file's folders and name together. Longer ones often stop it "
        f"syncing or opening. {NOT_HELD}",
        empty="No path is over 400 letters.",
        needs=(STORAGE,),
        about=("File", "Folder"),
        compare=False,
    )
    long = [r for r in files if LONG_PATH in (r.get("why") or ())]
    for r in sorted(long, key=lambda r: -(r.get("pathLength") or 0)):
        paths.add([_file(r), r.get("pathLength"), _site(r), _folder(r), size(r.get("total") or 0), *changed(r)], "low")
    whole: dict[str, int] = defaultdict(int)
    for r in libraries:
        whole[LONG_PATH] += r["longPaths"][0]
        for ending, (n, _) in (r.get("kinds") or {}).items():
            whole[file_kinds.WORTH_NAMING.get(file_kinds.kind_of(ending), "")] += n
    cut = [f"{whole[why]:,} {words}" for why, words in IN_ALL.items() if whole[why] > EACH_MOST]
    if whole[LONG_PATH] > EACH_MOST:
        cut.append(f"{whole[LONG_PATH]:,} files with paths over 400 letters")
    if cut:
        report.notes.append(f"There are {' and '.join(cut)} in all. The {EACH_MOST} largest or longest are listed.")
    tail(report, table, paths)
