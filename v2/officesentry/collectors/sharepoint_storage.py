"""SharePoint storage: what fills a tenant's quota and what can be cleaned up.

Walks every document library on every SharePoint site (Sites.Read.All) and
reads SharePoint's own storage metrics for each file and folder:

* ``SMTotalSize``: the item with all its versions (a folder: everything in it)
* ``SMTotalFileStreamSize``: the current version only
* ``SMTotalFileCount``: files in a folder, at any depth

so older versions are ``SMTotalSize - SMTotalFileStreamSize``, except where that can't
be right (``split_versions``). Each site's default drive gives its quota and recycle bin
size. Sites Microsoft keeps for itself aren't walked: only what they use is kept, as it
counts towards the total. OneDrives don't count
towards the tenant's SharePoint storage; they're only walked when nearly full.

Only totals per site and library and the largest few hundred files, folders
and recycle bin items are stored. Everything here is GET only.
"""

from __future__ import annotations

import heapq
import itertools
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlparse

from ..file_kinds import Tally
from ..graph import GraphError, PermissionMissing, unanswered
from ..snapshot import TenantSnapshot
from ..text import plural
from ..times import ISO
from ..usage_sites import finder
from ..values import int_or_none
from .base import Collector, RunContext, register
from .sharepoint import record_total
from .sharepoint_lookup import DRIVE_FIELDS, SITE_FIELDS, Lookups, is_system_site, plain, refused

ITEM_FIELDS = "FileLeafRef,FileRef,FSObjType,SMTotalSize,SMTotalFileStreamSize,SMTotalFileCount,_UIVersionString"
ITEM_PARAMS = {
    "$top": "999",
    "$select": "id,webUrl,lastModifiedDateTime,lastModifiedBy",
    "$expand": f"fields($select={ITEM_FIELDS})",
}
LIST_PARAMS = {"$select": "id,name,displayName,webUrl,list,system,lastModifiedDateTime"}
# Libraries hold files; other lists (calendars, task lists, galleries) are small.
LIBRARY_TEMPLATES = {
    "documentLibrary",
    "mySiteDocumentLibrary",
    "webPageLibrary",
    "pictureLibrary",
    "formLibrary",
    "assetLibrary",
}
PRESERVATION_HOLD = "PreservationHoldLibrary"
# A site with no storage limit of its own shows 25 TB, SharePoint's ceiling.
NO_SITE_LIMIT = 25 * 1024**4

STALE_DAYS = 730  # "old" files: not changed in two years
NEARLY_FULL = 0.8  # OneDrives this full get walked for cleanup detail
TOP_FILES = 200  # per list of files kept (largest, most versions, oldest)
TOP_FOLDERS = 150
MAX_SITES = 3000
MAX_PAGES_PER_LIBRARY = 200  # 200 pages of 999 items: about 200,000 items per library
MAX_PAGES = 6000  # per run, so one huge tenant can't hold the worker for a day
TALLY = "library_tally"
RECYCLE_SITES = 25  # sites whose recycle bins are listed item by item
RECYCLE_PAGES = 20
RECYCLE_TOP = 25  # items kept per site


def _int(value) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _told(value) -> bool:
    return value is not None and value != ""


def version_number(value) -> int:
    """``_UIVersionString`` "512.0" -> 512. Minor (draft) versions count with their major."""
    return _int(str(value or "0").split(".", 1)[0])


def split_versions(total: int, stream: int, version) -> tuple[int | None, int | None]:
    """A file's current size and its older versions' (``total`` is both). ``stream`` is what SharePoint says the
    current version takes, which can be 0, or less than the file for no reason it gives:

    * a file with one version has no older ones, whatever ``stream`` says
    * a file with more, whose current version supposedly takes nothing, is (None, None): it isn't known
    """
    if str(version or "").strip() in ("1.0", "0.1"):
        return total, 0
    if total and stream <= 0:
        return None, None
    return min(stream, total), max(total - stream, 0)


def _who(identity: dict | None) -> str | None:
    user = (identity or {}).get("user") or {}
    return user.get("email") or user.get("displayName") or None


def is_library(lst: dict) -> bool:
    template = (lst.get("list") or {}).get("template") or ""
    return template in LIBRARY_TEMPLATES or lst.get("name") == PRESERVATION_HOLD


def quota_row(drive: dict | None) -> dict:
    """What a site or OneDrive uses, as SharePoint gives it with a drive: None for what it doesn't say, never 0."""
    q = (drive or {}).get("quota") or {}
    total = _int(q.get("total"))
    return {
        "used": int_or_none(q.get("used")),
        "recycleBin": int_or_none(q.get("deleted")),
        "limit": total if 0 < total < NO_SITE_LIMIT else None,
        "state": q.get("state"),
    }


class _Top:
    """The ``n`` largest rows by a key, without holding every row."""

    def __init__(self, n: int):
        self.n, self.heap, self.tie = n, [], itertools.count()

    def add(self, value: int, row: dict) -> None:
        if value <= 0:
            return
        entry = (value, next(self.tie), row)
        if len(self.heap) < self.n:
            heapq.heappush(self.heap, entry)
        elif value > self.heap[0][0]:
            heapq.heapreplace(self.heap, entry)

    def without(self, sites: set[str]) -> None:
        self.heap = [e for e in self.heap if e[2]["siteUrl"] not in sites]
        heapq.heapify(self.heap)

    def rows(self) -> list[dict]:
        return [row for _, _, row in sorted(self.heap, key=lambda e: (-e[0], e[1]))]


class _Scan:
    """Running totals and top lists across every library walked in one run."""

    def __init__(self, now: datetime):
        self.now, self.tallies = now, []  # each library's files, counted by kind, age and size
        self.stale_before = (now - timedelta(days=STALE_DAYS)).strftime(ISO)
        self.largest, self.versions, self.stale = _Top(TOP_FILES), _Top(TOP_FILES), _Top(TOP_FILES)
        self.folders = _Top(TOP_FOLDERS)
        self.onedrive = _Top(TOP_FILES)  # OneDrive files are kept apart: they don't use the tenant's storage
        self.pages = 0
        self.unanswered = False  # Microsoft didn't answer for a library of the site being read

    @property
    def out_of_pages(self) -> bool:
        return self.pages >= MAX_PAGES

    def keep(self, last: TenantSnapshot, collector: str, sites: set[str]) -> None:
        """The files and folders last listed for some sites, in place of what was read of them now."""
        for kind, top, size in (
            ("large_file", self.largest, "total"),
            ("version_file", self.versions, "versions"),
            ("stale_file", self.stale, "total"),
            ("large_folder", self.folders, "total"),
        ):
            top.without(sites)
            for row in last.objects(collector, kind) or []:
                if row.get("siteUrl") in sites:
                    top.add(row.get(size) or 0, plain(row))
        self.tallies = [t for t in self.tallies if t["siteUrl"] not in sites]
        self.tallies += [plain(t) for t in last.objects(collector, TALLY) or [] if t.get("siteUrl") in sites]

    def library(self, ctx: RunContext, path: str, lst: dict, where: dict) -> dict | None:
        """Walk one library's items. Returns its totals, or None if it couldn't be read."""
        try:
            result = ctx.graph.get_all(
                f"{path}/items", ITEM_PARAMS, max_pages=min(MAX_PAGES_PER_LIBRARY, MAX_PAGES - self.pages)
            )
        except GraphError as exc:
            ctx.log(f"Couldn't read {lst.get('webUrl') or lst.get('id')}: {exc.message}", "warning")
            if unanswered(exc):
                self.unanswered = True
            return None
        self.pages += result.pages
        root = unquote(urlparse(lst.get("webUrl") or "").path).rstrip("/")
        lib = {
            **where,
            "library": lst.get("displayName") or lst.get("name"),
            "webUrl": lst.get("webUrl"),
            "preservationHold": lst.get("name") == PRESERVATION_HOLD,
            "files": 0,
            "folders": 0,
            "total": 0,
            "current": 0,
            "versions": 0,
            "unsplit": 0,  # files with older versions, where SharePoint doesn't say how much of them those are
            "staleFiles": 0,
            "staleBytes": 0,
            "maxVersion": 0,
            "lastModified": None,
            "complete": not result.truncated,
        }
        tally = Tally(self.now)
        for item in result.items:
            f = item.get("fields") or {}
            ref = f.get("FileRef") or ""
            rel = ref[len(root) :].lstrip("/") if root and ref.startswith(root) else (f.get("FileLeafRef") or "")
            total = _int(f.get("SMTotalSize"))
            modified = item.get("lastModifiedDateTime")
            base = {
                **where,
                "library": lib["library"],
                "name": f.get("FileLeafRef"),
                "path": rel,
                "webUrl": item.get("webUrl"),
                "total": total,
                "lastModified": modified,
                "modifiedBy": _who(item.get("lastModifiedBy")),
            }
            if str(f.get("FSObjType")) == "1":
                lib["folders"] += 1
                if where["personal"]:
                    continue
                self.folders.add(total, {**base, "files": _int(f.get("SMTotalFileCount")), "depth": rel.count("/") + 1})
                continue
            stream = _int(f.get("SMTotalFileStreamSize"))
            total = total or stream
            current, versions = split_versions(total, stream, f.get("_UIVersionString"))
            version = version_number(f.get("_UIVersionString"))
            row = {**base, "total": total, "current": current, "versions": versions, "version": version}
            lib["files"] += 1
            lib["total"] += total
            lib["current"] += current or 0
            lib["versions"] += versions or 0
            lib["unsplit"] += total if current is None else 0
            lib["maxVersion"] = max(lib["maxVersion"], version)
            if modified and (lib["lastModified"] is None or modified > lib["lastModified"]):
                lib["lastModified"] = modified
            stale = bool(modified and modified < self.stale_before)
            if stale:
                lib["staleFiles"] += 1
                lib["staleBytes"] += total
            if where["personal"]:
                self.onedrive.add(total, row)
                continue
            tally.add(f.get("FileLeafRef"), ref, total, modified, _told(f.get("SMTotalSize")))
            self.largest.add(total, row)
            self.versions.add(versions or 0, row)
            if stale:
                self.stale.add(total, row)
        if result.truncated:
            ctx.warn(f"Stopped reading {lst.get('webUrl')} after {result.pages} pages; its totals are partial")
            ctx.truncated = True
        if not where["personal"]:
            same = ("site", "siteUrl", "library", "webUrl", "preservationHold", "files", "total", "complete")
            self.tallies.append({k: lib[k] for k in same} | tally.data())
        return lib


@register
class SharePointStorage(Collector):
    key = "sharepoint_storage"
    title = "SharePoint storage"
    description = (
        "What fills each site's storage: libraries, folders, large and old files, version history and "
        "recycle bins. Needs the Sites.Read.All permission."
    )
    permissions = ("Sites.Read.All",)
    needs = ("sharepoint",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("sharepoint") is False:
            ctx.log("Tenant has no SharePoint licence; nothing to scan")
            ctx.objects("storage_status", [("status", {"available": False, "reason": "no_sharepoint"})])
            return
        catalog = Lookups(ctx, self.key, SITE_FIELDS, DRIVE_FIELDS)
        try:
            sites = catalog.sites()
        except PermissionMissing as exc:
            reason, why = refused(ctx, "reading storage", exc)
            ctx.warn(why)
            ctx.objects("storage_status", [("status", {"available": False, "reason": reason})])
            return

        scan = _Scan(datetime.now(UTC))
        team_sites = [
            s for s in sites if not s.get("isPersonalSite") and "-my.sharepoint." not in (s.get("webUrl") or "")
        ]
        last = TenantSnapshot(ctx.conn, ctx.tenant)
        usage = finder(last)
        rows_before = {r["_id"]: r for r in last.objects(self.key, "site_storage") or []}
        unread: set[str] = set()  # addresses of sites Microsoft didn't answer for, which keep what was read last
        site_rows, libraries, recycle_candidates, skipped = [], [], [], 0
        for site in team_sites[:MAX_SITES]:
            name = site.get("displayName") or site.get("webUrl")
            no_library = False
            where = {"site": name, "siteUrl": site.get("webUrl"), "personal": False}
            try:
                drive = ctx.graph.get(f"/sites/{site['id']}/drive", {"$select": "id,quota"})
            except GraphError as exc:
                drive = None
                no_library = exc.status == 404  # some system sites have no default library
                if unanswered(exc) and site["id"] in rows_before:
                    ctx.log(f"Couldn't read the storage of {site.get('webUrl')}: {exc.message}", "warning")
                    unread.add(site.get("webUrl"))
                    continue
            system = is_system_site(site.get("webUrl"), usage(site["id"], site.get("webUrl")).get("template"))
            try:
                lists = [] if system else ctx.graph.get_all(f"/sites/{site['id']}/lists", LIST_PARAMS).items
            except GraphError as exc:
                if unanswered(exc) and site["id"] in rows_before:
                    unread.add(site.get("webUrl"))
                else:
                    skipped += 1
                ctx.log(f"Couldn't list libraries of {site.get('webUrl')}: {exc.message}", "warning")
                continue
            libs, scan.unanswered = [], False
            for lst in (x for x in lists if is_library(x)):
                if scan.out_of_pages:
                    break
                lib = scan.library(ctx, f"/sites/{site['id']}/lists/{lst['id']}", lst, where)
                if lib is not None:
                    libs.append(lib)
            if scan.unanswered and site["id"] in rows_before:
                unread.add(site.get("webUrl"))
                continue
            libraries += libs
            q = quota_row(drive)
            if no_library and not libs:
                q |= {"used": 0, "recycleBin": 0}  # nowhere to keep files, which isn't the same as not being told
            row = {
                **where,
                "url": site.get("webUrl"),
                "system": system,
                **q,
                "files": sum(x["files"] for x in libs),
                "total": sum(x["total"] for x in libs),
                "current": sum(x["current"] for x in libs if not x["preservationHold"]),
                "versions": sum(x["versions"] for x in libs if not x["preservationHold"]),
                "unsplit": sum(x["unsplit"] for x in libs if not x["preservationHold"]),
                "preservationHold": sum(x["total"] for x in libs if x["preservationHold"]),
                "staleBytes": sum(x["staleBytes"] for x in libs),
                "libraries": len(libs),
                "complete": all(x["complete"] for x in libs) and not scan.out_of_pages,
                "lastModified": max((x["lastModified"] for x in libs if x["lastModified"]), default=None),
            }
            site_rows.append((site["id"], row))
            if q["recycleBin"] and not system:
                recycle_candidates.append((q["recycleBin"], site))
        if scan.out_of_pages:
            ctx.warn(f"Stopped after reading {MAX_PAGES:,} pages of files; later sites aren't fully counted")
            ctx.truncated = True
        if len(team_sites) > MAX_SITES:
            ctx.warn(f"Scanned the first {MAX_SITES} of {len(team_sites)} sites")
            ctx.truncated = True
        if skipped:
            ctx.warn(f"{plural(skipped, 'site')} couldn't be read")
        if unread:
            ctx.warn(f"{plural(len(unread), 'site')} couldn't be read, so what was read last is kept")
            libraries += [plain(r) for r in last.objects(self.key, "library_storage") or [] if r["siteUrl"] in unread]
            site_rows += [(i, plain(r)) for i, r in rows_before.items() if r.get("url") in unread]
            scan.keep(last, self.key, unread)

        recycled = self._recycle_bins(ctx, recycle_candidates, unread)
        recycled += [
            (r["_id"], plain(r)) for r in last.objects(self.key, "recycle_item") or [] if r["siteUrl"] in unread
        ]
        onedrives = self._onedrives(ctx, scan, catalog)
        if catalog.unread:
            ctx.warn(f"{plural(len(catalog.unread), 'OneDrive')} couldn't be read, so what was read last is kept")
            before = last.objects(self.key, "onedrive_storage") or []
            onedrives += [(r["_id"], plain(r)) for r in before if (r.get("owner") or "").lower() in catalog.unread]
        catalog.save()

        ctx.objects("site_storage", site_rows)
        for kind, found in (("library_storage", libraries), (TALLY, scan.tallies)):
            ctx.objects(kind, [(f"{x['siteUrl']}|{x['webUrl']}".lower(), x) for x in found])
        for kind, top in (
            ("large_file", scan.largest),
            ("version_file", scan.versions),
            ("stale_file", scan.stale),
            ("large_folder", scan.folders),
            ("onedrive_file", scan.onedrive),
        ):
            ctx.objects(kind, [(r["webUrl"] or f"{r['siteUrl']}/{r['path']}", r) for r in top.rows()])
        ctx.objects("recycle_item", recycled)
        ctx.objects("onedrive_storage", onedrives)
        ctx.objects(
            "storage_status",
            [
                (
                    "status",
                    {
                        "available": True,
                        "sites": sum(not r["system"] for _, r in site_rows),
                        "libraries": len(libraries),
                        "pages": scan.pages,
                        "files": sum(x["files"] for x in libraries if not x["personal"]),
                        "staleDays": STALE_DAYS,
                        "complete": not ctx.truncated,
                    },
                )
            ],
        )

        rows = [r for _, r in site_rows]
        record_total(ctx, "sharepoint.storage.used_bytes", rows, "used")
        rows = [r for r in rows if not r["system"]]  # the report's own figures leave Microsoft's sites out
        ctx.metric("sharepoint.storage.versions_bytes", sum(r["versions"] for r in rows))
        record_total(ctx, "sharepoint.storage.recycle_bin_bytes", rows, "recycleBin")
        ctx.metric("sharepoint.storage.stale_bytes", sum(r["staleBytes"] for r in rows))
        ctx.metric("sharepoint.storage.preservation_hold_bytes", sum(r["preservationHold"] for r in rows))

    def _recycle_bins(
        self, ctx: RunContext, candidates: list[tuple[int, dict]], unread: set[str]
    ) -> list[tuple[str, dict]]:
        """The largest items in the fullest recycle bins (Microsoft lists them in beta only). A bin Microsoft doesn't
        answer for is added to ``unread``."""
        stored = []
        for _, site in sorted(candidates, key=lambda c: -c[0])[:RECYCLE_SITES]:
            try:
                items = ctx.graph.get_all(
                    f"/sites/{site['id']}/recycleBin/items", version="beta", max_pages=RECYCLE_PAGES
                ).items
            except GraphError as exc:
                ctx.log(f"Couldn't list the recycle bin of {site.get('webUrl')}: {exc.message}", "warning")
                if unanswered(exc):
                    unread.add(site.get("webUrl"))
                continue
            top = _Top(RECYCLE_TOP)
            for i in items:
                top.add(
                    _int(i.get("size")),
                    {
                        "name": i.get("name") or i.get("title"),
                        "size": _int(i.get("size")),
                        "deleted": i.get("deletedDateTime"),
                        "from": i.get("deletedFromLocation"),
                        "deletedBy": _who(i.get("lastModifiedBy")) or _who(i.get("deletedBy")),
                        "site": site.get("displayName") or site.get("webUrl"),
                        "siteUrl": site.get("webUrl"),
                    },
                )
            stored += [(f"{site['id']}:{i}", r) for i, r in enumerate(top.rows())]
        return stored

    def _onedrives(self, ctx: RunContext, scan: _Scan, catalog: Lookups) -> list[tuple[str, dict]]:
        """Each licensed person's OneDrive quota; the nearly full ones are walked like a library."""
        stored = []
        for user in TenantSnapshot(ctx.conn, ctx.tenant).objects("users", "user") or []:
            if user.get("userType") != "Member" or not user.get("licensed"):
                continue
            drive = catalog.onedrive(user)
            if drive is None:
                continue  # never opened, or no OneDrive licence
            q = quota_row(drive)
            upn = user.get("userPrincipalName")
            total = _int((drive.get("quota") or {}).get("total"))
            row = {"owner": upn, "url": drive.get("webUrl"), **q, "limit": total or None, "scanned": False}
            if total and q["used"] is not None and q["used"] / total >= NEARLY_FULL and not scan.out_of_pages:
                try:
                    lst = ctx.graph.get(f"/drives/{drive['id']}/list", {"$select": "id,name,displayName,webUrl"})
                except GraphError:
                    lst = None
                if lst:
                    where = {"site": f"OneDrive of {upn}", "siteUrl": drive.get("webUrl"), "personal": True}
                    lib = scan.library(ctx, f"/drives/{drive['id']}/list", lst, where)
                    if lib:
                        row.update(
                            scanned=True,
                            current=lib["current"],
                            versions=lib["versions"],
                            files=lib["files"],
                            staleBytes=lib["staleBytes"],
                        )
            stored.append(((upn or drive["id"]).lower(), row))
        return stored
