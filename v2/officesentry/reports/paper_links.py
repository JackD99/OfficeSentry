"""Where a name in a Detailed PDF opens: the file, site, person, device, group or policy itself, in the client's own
Microsoft 365, so whoever has the PDF gets on with the job.

Every address is Microsoft's. A file's or site's is the one Microsoft gave with it; the rest are
``microsoft_links``'s, made from what's stored: the client's tenant ID or Microsoft domain and the thing's own ID. A
link gives nobody access. It opens in the reader's browser, with their own sign-in and whatever they may do there.
"""

from __future__ import annotations

import re

from .. import microsoft_links
from ..snapshot import TenantSnapshot
from ..usage_sites import listed, usage_sites
from .data_reports import people_index
from .sharepoint import site_name, site_names

PAGE = re.compile(r"/tenants/\d+/(users|devices|groups|mailboxes|sites)/([^/?#]+)")
MICROSOFT = re.compile(
    r"https://([a-z0-9-]+\.)+(microsoft\.(com|us)|microsoftonline\.(com|us|cn)|azure\.(com|us|cn)|office\.com|office365\.us"
    r"|apps\.mil|sharepoint(-mil)?\.(com|us|cn))(/|$)",
    re.I,
)
SHAREPOINT = re.compile(r"https://(?![a-z0-9-]+-admin\.)[a-z0-9-]+\.sharepoint(-mil)?\.(com|us|cn)(/|$)", re.I)
# Columns that say a name alone. It opens when only one thing at the client has it.
SITES = ("Site", "Sites", "Which sites", "Where", "Location")
OWNERS = ("Owner", "Owners", "Admins")
APPS = ("App", "Tool", "Target")
# A page of one site, by kind. The recycle bin's is in Microsoft's documentation; the storage page's isn't.
SITE_PAGES = {
    "site": "",
    "recycle_bin": "/_layouts/15/RecycleBin.aspx?view=5",
    "storage": "/_layouts/15/storman.aspx",
    "permissions": "/_layouts/15/user.aspx",
}


class Links:
    """One client's. ``Links(None)`` is for a report about no one client, or an install whose clients are made up
    (the public demo): only the addresses its cells hold already are links."""

    def __init__(self, snap: TenantSnapshot | None):
        self.snap = snap
        self.client = microsoft_links.Client(snap) if snap is not None else None
        self._known: dict[tuple, str] = {}
        self._indexes: dict[tuple, dict[str, str]] = {}

    def _once(self, key: tuple, make) -> str:
        if key not in self._known:
            found = make() if self.client is not None else None
            self._known[key] = found.href if found else ""
        return self._known[key]

    def place(self, name: str) -> str:
        """An admin centre's page, by its name in ``microsoft_links.ADDRESSES``, or an address of Microsoft's."""
        if name.startswith("https://learn.microsoft.com/"):
            return name
        return self._once(("place", name), lambda: self.client.link(name))

    def person(self, name: str) -> str:
        """An account by its sign-in name or address, when there is one."""
        if self.client is None or "@" not in name:
            return ""
        found = people_index(self.snap).get(name.lower())
        return self._once(("person", found), lambda: self.client.person(found)) if found else ""

    def cell(self, value, column: str = "") -> str:
        """Where a cell opens, or "" when it isn't a thing with a page."""
        if href := getattr(value, "safe_href", None):
            return href if MICROSOFT.match(href) else ""
        said = str(value).strip()
        if self.client is None or not said:
            return ""
        if said.startswith("https://"):
            host = re.match(r"https://[^/?#]+", said.lower())
            return said if host and self.client.cloud.is_sharepoint(host[0]) else ""
        if found := PAGE.search(getattr(value, "page_href", "") or ""):
            kind, thing = found.groups()
            if kind == "users":
                return self._once((kind, thing), lambda: self.client.person(thing))
            if kind == "devices":
                return self._once((kind, thing), lambda: self.client.device(thing))
            if kind == "groups":
                return self._once((kind, thing), lambda: self.client.group(thing, said))
            if kind == "mailboxes":
                return self.person(said) or self.place("mailboxes")
        if column in SITES and (found := self._site(said.split(" / ")[0])):
            return found
        if column in OWNERS and (found := self._named(said)):
            return found
        if column in APPS and (found := self._app_named(said)):
            return found
        if column == "What" and (found := self._anything(said)):
            return found
        if column == "App ID":
            return self._once(("app", said), lambda: self.client.app(said))
        if column == "Policy":
            return self._once(("policy", said), lambda: self.client.policy_named(said))
        return self.person(said)

    def for_owner(self, value, column: str = "") -> str:
        """The same for a Summary: only a file or a site, since its reader can't open an admin centre."""
        href = self.cell(value, column)
        return href if SHAREPOINT.match(href) else ""

    def _index(self, kind: str, make) -> dict[str, str]:
        """What a name stands for, for the names only one thing has."""
        if ("index", kind) not in self._indexes:
            found: dict[str, set[str]] = {}
            for name, thing in make():
                if isinstance(name, str) and name.strip() and thing:
                    found.setdefault(name.strip().lower(), set()).add(thing)
            self._indexes["index", kind] = {
                name: next(iter(things)) for name, things in found.items() if len(things) == 1
            }
        return self._indexes["index", kind]

    def _site(self, name: str) -> str:
        """A site's own address, by its name: from the list of sites, or the usage report and SharePoint storage."""
        href = self._index("sites", self._sites).get(name.lower(), "")
        return href if MICROSOFT.match(href) else ""

    def _sites(self):
        looked_up = [(s["name"], s["url"]) for s in listed(self.snap).values()]
        if looked_up:
            return looked_up
        names = site_names(self.snap)
        used = usage_sites(self.snap) or []
        return [*((site_name(r, names), r["url"]) for r in used if r.get("url")), *((n, u) for u, n in names.items())]

    def of_kind(self, value, kind: str) -> str:
        """A computer by its name, in a table whose Kind column says that's what it is."""
        if kind not in ("Computer", "Device") or self.client is None:
            return ""
        ours = lambda: self.snap.objects("devices", "managed_device") or []  # noqa: E731
        devices = lambda: ((d.get("deviceName"), d["_id"]) for d in ours())  # noqa: E731
        found = self._index("devices", devices).get(str(value).strip().lower())
        return self._once(("devices", found), lambda: self.client.device(found)) if found else ""

    def _named(self, name: str) -> str:
        """An account by its display name, which reports add " (disabled)" to."""
        users = lambda: ((u.get("displayName"), u["_id"]) for u in self.snap.objects("users", "user") or [])  # noqa: E731
        found = self._index("people", users).get(name.removesuffix(" (disabled)").lower())
        return self._once(("person", found), lambda: self.client.person(found)) if found else ""

    def _app_named(self, name: str) -> str:
        """An enterprise app by its name."""
        apps = lambda: self.snap.objects("app_consents", "service_principal") or []  # noqa: E731
        found = self._index("apps", lambda: ((a.get("displayName"), a.get("appId")) for a in apps())).get(name.lower())
        return self._once(("app", found), lambda: self.client.app(found)) if found else ""

    def _anything(self, name: str) -> str:
        """What a change is about, when only one thing at the client is called that."""
        kinds = (self.person(name), self._named(name), self.of_kind(name, "Computer"), self._app_named(name))
        found = [href for href in (*kinds, self._site(name)) if href]
        return found[0] if len(set(found)) == 1 else ""

    def beside(self, site, kind: str) -> str:
        """A page of a site, whose own address its cell holds."""
        root = self.cell(site) if getattr(site, "safe_href", None) else ""
        return root.rstrip("/") + SITE_PAGES[kind] if root else ""

    def check(self, key: str) -> tuple[str, str]:
        """Where what a check finds is put right: what the link says, and its address."""
        near = microsoft_links.CHECKS.get(key)
        if self.client is None or near is None or not (href := self.place(near.address)):
            return "", ""
        return f"Open {microsoft_links.NAMES[microsoft_links.ADDRESSES[near.address].place]}", href

    def finding(self, result, found) -> str:
        """The person, device or group a finding is about, when it's about one."""
        if self.client is None:
            return ""
        if href := self.person(found.subject):
            return href
        about = {"rule_key": result.key, "subject": found.subject, "object_id": found.object_id}
        person = found.object_id if found.object_id in set(people_index(self.snap).values()) else ""
        near = self.place(near.address) if (near := microsoft_links.CHECKS.get(result.key)) else ""
        links = self.client.finding(about, result.category, person)
        return next((link.href for link in links if link.href != near), "")  # the check's own page is beside its name
