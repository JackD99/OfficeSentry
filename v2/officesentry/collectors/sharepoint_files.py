"""What the storage scan keeps about files by name, unless switched off for the client (``extra_data.py``): who last
changed the files on each site, files named like passwords or keys, and the largest programs, archives and databases
with the longest paths. Each is cut to a number, held as it is now and no further back (``retention.LATEST_ONLY``), and
only shown to staff. OneDrives and files kept by a retention hold are left out.
"""

from __future__ import annotations

import heapq
import itertools
from collections import defaultdict
from collections.abc import Callable

from .. import extra_data
from ..file_kinds import LONG_PATH, PATH_LIMIT, WORTH_NAMING, ending, kind_of
from ..file_names import CLIENT_MOST, SITE_MOST, looks_secret
from ..snapshot import TenantSnapshot
from .sharepoint_lookup import plain

CHANGERS, SECRETS, NOTABLE = "site_changers", "secret_names", "notable_files"  # what the client is told of
KINDS = {CHANGERS: "site_editors", SECRETS: "named_file", NOTABLE: "noted_file"}  # what each is stored as
# How many there were on each site before the lists were cut. Their own rows, so one item can be deleted whole; and a
# site that isn't there hasn't been read for it.
TOTALS = {SECRETS: "named_file_total", NOTABLE: "noted_file_total"}
PEOPLE_MOST = 100  # people named for each site
EACH_MOST = 100  # files named for each reason


class Top:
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


class _Changes:
    """How many of a site's files each person was the last to change, and the latest day."""

    def __init__(self, site: str):
        self.site, self.people, self.unnamed = site, {}, 0

    def add(self, who: str | None, modified: str | None) -> None:
        if not who:
            self.unnamed += 1
            return
        found = self.people.setdefault(who.lower(), [who, 0, ""])
        found[1] += 1
        found[2] = max(found[2], modified or "")

    def row(self, site_url: str) -> dict:
        ranked = sorted(self.people.values(), key=lambda p: (-p[1], p[0].lower()))
        return {
            "site": self.site,
            "siteUrl": site_url,
            "editors": ranked[:PEOPLE_MOST],
            "others": sum(n for _, n, _ in ranked[PEOPLE_MOST:]),
            "unnamed": self.unnamed,
        }


class FilesByName:
    """The three lists across every library walked in one run. ``keeps`` says whether the client has been told of one:
    what they haven't been told of isn't looked at, stored, or carried over from the time before."""

    def __init__(self, keeps: Callable[[str], bool]):
        self.keeps = frozenset(item for item in KINDS if keeps(item))
        self.sites: dict[str, _Changes] = {}
        self.kept: list[dict] = []  # who changed files on the sites as they were read last
        self.names: dict[str, Top] = defaultdict(lambda: Top(SITE_MOST))
        self.noted = {why: Top(EACH_MOST) for why in dict.fromkeys((LONG_PATH, *WORTH_NAMING.values()))}
        self.totals: dict[str, dict[str, dict]] = {item: {} for item in TOTALS}

    def begin(self, where: dict) -> bool:
        """A library of this site is about to be walked. False when nothing here is kept for the client."""
        url = where["siteUrl"]
        self.sites.setdefault(url, _Changes(where["site"]))
        for found in self.totals.values():
            found.setdefault(url, {"site": where["site"], "siteUrl": url, "counts": {}})
        return bool(self.keeps)

    def add(self, row: dict, ref: str) -> None:
        if CHANGERS in self.keeps:
            self.sites[row["siteUrl"]].add(row["modifiedBy"], row["lastModified"])
        if SECRETS in self.keeps and (why := looks_secret(row["name"])):
            self._count(SECRETS, row, "files")
            self.names[row["siteUrl"]].add(_when(row), {**row, "why": why})
        if NOTABLE in self.keeps:
            kind, length = kind_of(ending(row["name"])), len(ref.strip("/"))
            reasons = [WORTH_NAMING[kind]] if kind in WORTH_NAMING else []
            if length > PATH_LIMIT:
                reasons.append(LONG_PATH)
            for why in reasons:
                self._count(NOTABLE, row, why)
            if reasons:
                self._note({**row, "why": reasons, "pathLength": length})

    def _count(self, item: str, row: dict, what: str) -> None:
        counts = self.totals[item][row["siteUrl"]]["counts"]
        counts[what] = counts.get(what, 0) + 1

    def _note(self, row: dict) -> None:
        for why in row["why"]:
            self.noted[why].add(row["pathLength"] if why == LONG_PATH else row["total"] or 1, row)

    def keep(self, last: TenantSnapshot, collector: str, sites: set[str]) -> None:
        """What was last kept for some sites, in place of what was read of them now. Not what somebody has asked to have
        deleted since, which can still be there when the client was told again straight away."""

        def then(item: str, kind: str) -> list[dict]:
            if item not in self.keeps or extra_data.why_not(last, item, collector):
                return []
            rows = last.objects(collector, kind) or []
            return [plain(r) for r in rows if r.get("siteUrl") in sites]

        for site in sites:
            for held in (self.sites, self.names, *self.totals.values()):
                held.pop(site, None)
        for top in self.noted.values():
            top.without(sites)
        self.kept = then(CHANGERS, KINDS[CHANGERS])
        for item, kind in TOTALS.items():
            self.totals[item] |= {r["siteUrl"]: r for r in then(item, kind)}
        for row in then(SECRETS, KINDS[SECRETS]):
            self.names[row["siteUrl"]].add(_when(row), row)
        for row in then(NOTABLE, KINDS[NOTABLE]):
            self._note(row)

    def rows(self) -> dict[str, list[tuple[str, dict]]]:
        """Each list as it's stored, by its kind. One the client hasn't been told of is empty."""
        sites = [*(c.row(url) for url, c in self.sites.items()), *self.kept]
        newest = Top(CLIENT_MOST)
        for held in self.names.values():
            for row in held.rows():
                newest.add(_when(row), row)
        noted: dict[str, dict] = {}
        for why, top in self.noted.items():  # only the reasons it's one of the largest for
            for row in top.rows():
                noted.setdefault(_id(row), {**row, "why": []})["why"].append(why)
        found = {
            (CHANGERS, KINDS[CHANGERS]): [(r["siteUrl"].lower(), r) for r in sites],
            (SECRETS, KINDS[SECRETS]): [(_id(r), r) for r in newest.rows()],
            (NOTABLE, KINDS[NOTABLE]): list(noted.items()),
        }
        for item, kind in TOTALS.items():
            found[item, kind] = [(url.lower(), r) for url, r in self.totals[item].items()]
        return {kind: rows if item in self.keeps else [] for (item, kind), rows in found.items()}


def _id(row: dict) -> str:
    return row["webUrl"] or f"{row['siteUrl']}/{row['path']}"


def _when(row: dict) -> int:
    """When a file was last changed, as a number to put the newest first by."""
    return int("".join(c for c in (row.get("lastModified") or "")[:19] if c.isdigit()) or 1)
