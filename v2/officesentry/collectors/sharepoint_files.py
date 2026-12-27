"""What the storage scan keeps about files by name, for a client that has been told (``extra_data.py``): who last
changed the files on each site, files named like passwords or keys, and the largest programs, archives and databases
with the longest paths. Each is cut to a number, held as it is now and no further back (``retention.LATEST_ONLY``), and
only shown to staff. OneDrives and files kept by a retention hold are left out.
"""

from __future__ import annotations

import heapq
import itertools
from collections import defaultdict
from collections.abc import Callable

from ..file_kinds import LONG_PATH, PATH_LIMIT, WORTH_NAMING, ending, kind_of
from ..file_names import CLIENT_MOST, SITE_MOST, looks_secret
from ..snapshot import TenantSnapshot
from .sharepoint_lookup import plain

CHANGERS, SECRETS, NOTABLE = "site_changers", "secret_names", "notable_files"  # what the client is told of
KINDS = {CHANGERS: "site_editors", SECRETS: "named_file", NOTABLE: "noted_file"}  # what each is stored as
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


class _Library:
    """One library's files as they go by."""

    def __init__(self, all_of_it: FilesByName, where: dict):
        self.to, self.where, self.secrets, self.length = all_of_it, where, 0, 0
        self.changes = all_of_it.changes(where) if CHANGERS in all_of_it.keeps else None

    def add(self, row: dict, ref: str) -> None:
        if self.changes:
            self.changes.add(row["modifiedBy"], row["lastModified"])
        if SECRETS in self.to.keeps and (why := looks_secret(row["name"])):
            self.secrets += 1
            self.to.secret({**row, "why": why})
        if NOTABLE in self.to.keeps:
            self.to.note(row, len(ref.strip("/")))

    def data(self) -> dict:
        """What goes with the library's own counts: which of these were read for it, and how many names there were
        before the list was cut."""
        read = {"byName": sorted(self.to.keeps)}
        return read | {"namedLikeSecrets": self.secrets} if SECRETS in self.to.keeps else read


class FilesByName:
    """The three lists across every library walked in one run. ``keeps`` says whether the client has been told of one:
    what they haven't been told of isn't looked at, stored, or carried over from the time before."""

    def __init__(self, keeps: Callable[[str], bool]):
        self.keeps = frozenset(item for item in KINDS if keeps(item))
        self.sites: dict[str, _Changes] = {}
        self.kept: list[dict] = []  # sites as they were read last
        self.names: dict[str, Top] = defaultdict(lambda: Top(SITE_MOST))
        self.noted = {why: Top(EACH_MOST) for why in dict.fromkeys((LONG_PATH, *WORTH_NAMING.values()))}

    def library(self, where: dict) -> _Library | None:
        return _Library(self, where) if self.keeps else None

    def changes(self, where: dict) -> _Changes:
        return self.sites.setdefault(where["siteUrl"], _Changes(where["site"]))

    def secret(self, row: dict) -> None:
        self.names[row["siteUrl"]].add(_when(row), row)

    def note(self, row: dict, length: int) -> None:
        reasons = [WORTH_NAMING[kind]] if (kind := kind_of(ending(row["name"]))) in WORTH_NAMING else []
        if length > PATH_LIMIT:
            reasons.append(LONG_PATH)
        if reasons:
            self._note({**row, "why": reasons, "pathLength": length})

    def _note(self, row: dict) -> None:
        for why in row["why"]:
            self.noted[why].add(row["pathLength"] if why == LONG_PATH else row["total"] or 1, row)

    def keep(self, last: TenantSnapshot, collector: str, sites: set[str]) -> None:
        """What was last kept for some sites, in place of what was read of them now."""

        def then(item: str) -> list[dict]:
            rows = last.objects(collector, KINDS[item]) or [] if item in self.keeps else []
            return [plain(r) for r in rows if r.get("siteUrl") in sites]

        for site in sites:
            self.sites.pop(site, None)
            self.names.pop(site, None)
        for top in self.noted.values():
            top.without(sites)
        self.kept = then(CHANGERS)
        for row in then(SECRETS):
            self.secret(row)
        for row in then(NOTABLE):
            self._note(row)

    def counts(self, tally: dict) -> dict:
        """A library's counts as they were read last, without any the client is no longer told of."""
        known = {k: v for k, v in tally.items() if k != "namedLikeSecrets" or SECRETS in self.keeps}
        return known | ({"byName": sorted(self.keeps & set(tally["byName"]))} if "byName" in tally else {})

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
        return {
            KINDS[CHANGERS]: [(r["siteUrl"].lower(), r) for r in sites],
            KINDS[SECRETS]: [(_id(r), r) for r in newest.rows()],
            KINDS[NOTABLE]: list(noted.items()),
        }


def _id(row: dict) -> str:
    return row["webUrl"] or f"{row['siteUrl']}/{row['path']}"


def _when(row: dict) -> int:
    """When a file was last changed, as a number to put the newest first by."""
    return int("".join(c for c in (row.get("lastModified") or "")[:19] if c.isdigit()) or 1)
