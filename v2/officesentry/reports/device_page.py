"""One page per device: everything Office Sentry has collected about one computer, phone or tablet.

What Intune says about it (compliance, encryption, check-ins, who uses it), whether its Windows still gets security
updates, whether its BitLocker recovery key and local admin password are saved, what antivirus and Defender for
Endpoint found on it, when it's due to be replaced, how Autopilot set it up, its Entra ID record, open findings and
what changed between collections. Built the way the mailbox, group and site pages are (``object_page``).

The facts are read out of the reports that have them, by the rows that open this page, so the page uses the same
words and rules as they do. A report the reader can't open isn't read, and the page then says that what it shows is
from the reports they can.

A device Intune and Entra ID both know is one page, under its Intune ID; one that only Entra ID knows is under its
record's (``devices.pages``). Either service's ID opens it. Two devices can share a name, so tables link devices by ID
(``data_reports.device_link``); only a table that has nothing but the name goes by that, and never when two share it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from datetime import UTC, datetime

from .. import compliance, devices, laptops, store
from ..happenings import Happening, noticed
from ..snapshot import TenantSnapshot
from ..text import day, plural
from . import autopilot, data_reports, laptop_protection, laptop_replacement, software_weaknesses
from .data_reports import (
    COMPLIANCE,
    JOIN_TYPES,
    PAGE_INDEXES,
    RECOVERY_KEYS,
    REPORTS,
    SUPPORT,
    DataReport,
    Highlight,
    Opens,
    PageIndex,
    Section,
    _device_problems,
)
from .data_reports import LAPS_SECTION as LAPS
from .object_page import (
    ObjectPage,
    Subject,
    attention_tile,
    build_parts,
    findings_for,
    part,
    sort_attention,
)
from .profile.base import HISTORY_LIMIT, Part

KIND = "device"
MANAGED = "Managed devices"
RECORDS = "Entra ID device records"
# Columns whose cells are only ever a device's name, in tables that don't know which device by its ID.
NAMED_IN = frozenset({"Which devices", "Name in Intune"})
TONES = {"critical": "bad", "high": "bad", "medium": "warn", "low": "warn"}


def _index(snap: TenantSnapshot) -> dict[str, str]:
    tid = snap.tenant["id"]
    return {name: devices.page_path(tid, page) for name, page in devices.pages(snap).by_name.items()}


PAGE_INDEXES.append(PageIndex(_index, lambda _table, column: column in NAMED_IN))


class Device(Subject):
    kind = KIND

    def __init__(self, snap: TenantSnapshot, page: str, now: datetime, opens: Opens):
        self.path = devices.page_path(snap.tenant["id"], page)
        mine = lambda d: devices.page_of(snap, d) == self.path  # noqa: E731
        status = devices.objects(snap, "intune_status") or []
        self.intune = bool(status and status[0].get("available"))
        managed = (devices.objects(snap, "managed_device") or []) if self.intune else []
        self.managed = next((d for d in managed if mine(d)), None)
        records = [d for d in devices.objects(snap, "entra_device") or [] if mine(d)]
        self.entra = records[0] if records else None
        super().__init__(snap, self.managed or self.entra or {"_id": page}, now, opens)
        self.page = page
        self.ids = {str(d["_id"]) for d in (self.managed, *records) if d}
        self.name = (self.managed or {}).get("deviceName") or (self.entra or {}).get("displayName") or "Unnamed device"
        self.user = (self.managed or {}).get("userPrincipalName") or ""
        self.sources: dict[str, str | None] = {}
        self._built: dict[str, DataReport | None] = {}
        self.read = snap.read_at("devices", now)

    def is_me(self, href: str) -> bool:
        return href == self.path

    @property
    def device(self) -> dict:
        return self.managed or self.entra or {}

    def built(self, key: str) -> DataReport | None:
        """A detail report as the reader would see it, or None when they can't open it."""
        if key not in self._built:
            found = None
            if self.opens(key):
                found = data_reports.build(
                    self.snap.conn, self.snap.tenant, key, self.now, snap=self.snap, opens=self.opens
                )
                self.sources |= dict(found.sources)
            self._built[key] = found
        return self._built[key]

    def rows(self, key: str, title: str) -> Iterator[tuple[dict[str, object], str | None]]:
        """The rows of one of a report's tables that are about this device, by column, each with its flag."""
        report = self.built(key)
        table = next((s for s in report.sections if s.title == title), None) if report else None
        for row, flag in zip(table.rows, table.flags, strict=True) if table else ():
            if any(getattr(v, "page_href", "") == self.path for v in row):
                yield dict(zip(table.columns, row, strict=True)), flag

    def row(self, key: str, title: str) -> tuple[dict[str, object], str | None] | None:
        return next(self.rows(key, title), None)


def _facts(cells: dict[str, object], *leave_out: str) -> list[tuple[str, object]]:
    """A row's cells as facts, without the blank ones and those the page says elsewhere."""
    return [(name, v) for name, v in cells.items() if name not in leave_out and str(v).strip()]


# -- Parts --------------------------------------------------------------------------------


@part(KIND, 10)
def intune_part(s: Device) -> Part:
    result = Part("intune", "Intune")
    if not s.intune:
        result.unavailable = "This client has no Intune, so only the device's Entra ID record is known."
        return result
    found = s.row("devices", MANAGED)
    if s.managed is None or found is None:
        result.summary, result.empty = "Not enrolled", "Intune doesn't manage this device."
        return result
    cells, _ = found
    keys = devices.recovery_keys(s.snap) if devices.bitlocker_state(s.snap) == "read" else None
    joins = {(s.managed.get("azureADDeviceId") or "").lower(): (s.entra or {}).get("trustType")}
    problems = _device_problems(s.managed, s.now, keys, joins, s.read)
    why = compliance.why(s.snap, s.managed)
    for text, severity in problems:
        because = f": {compliance.in_a_sentence(why)}" if text == "Not compliant" and why else ""
        s.flag(severity, f"{text}{because}.", "intune")
    out = compliance.certificate_out(s.managed, s.read)
    if out:
        ran_out = f"Its management certificate ran out on {day(out.isoformat())}, so it has to be enrolled again."
        s.flag("low", ran_out, "intune")
    result.facts = _facts(cells, "Device", "Operating system")
    result.summary = COMPLIANCE.get(s.managed.get("complianceState"), "") or "Enrolled"
    worst = min((x for _, x in problems), key=("high", "medium", "low").index, default="low")
    result.tone = "ok" if worst == "low" else TONES[worst]  # a small thing doesn't make a compliant device look wrong
    return result


@part(KIND, 20)
def updates_part(s: Device) -> Part | None:
    if not devices.is_windows(s.device):
        return None
    support = devices.windows_support(devices.version(s.device), s.now.date())
    result = Part("updates", "Windows updates", summary=SUPPORT.get(support.status, "Unknown"))
    result.tone = {"supported": "ok", "ending": "warn", "pro_ended": "warn", "ended": "bad"}.get(support.status)
    result.facts = [("Windows", devices.os_label(s.device)), ("Security updates", result.summary)]
    if support.end:
        result.facts.append(("Home and Pro end", f"{support.end.day} {support.end:%b %Y}"))
    result.note = support.detail if support.status != "supported" else ""
    if s.managed is None and support.status in ("ended", "pro_ended"):  # Intune's own problems say it otherwise
        s.flag("high" if support.status == "ended" else "medium", support.detail, "updates")
    return result


@part(KIND, 30)
def keys_part(s: Device) -> Part | None:
    """Whether what a locked or broken computer needs is saved. Never the key or the password: neither is read."""
    key, password = s.row("devices", RECOVERY_KEYS), s.row("devices", LAPS)
    if key is None and password is None:
        return None
    result = Part("keys", "Recovery key and local admin password", tone="ok")
    said = []
    if key is not None:
        cells, flag = key
        saved = str(cells["Recovery key saved"]) == "Yes"
        result.facts += [
            ("BitLocker recovery key saved", cells["Recovery key saved"]),
            *([("Keys saved", cells["Keys saved"]), ("Last saved", cells["Last saved"])] if saved else []),
        ]
        said.append("Key saved" if saved else "No key saved")
        if flag:
            result.tone = "warn"
    if password is not None:
        cells, flag = password
        backed_up = str(cells["Password backed up"]) == "Yes"
        result.facts += [
            ("Local admin password backed up", cells["Password backed up"]),
            *_facts({k: cells[k] for k in ("Last backed up", "Next change")}),
        ]
        said.append("password backed up" if backed_up else "password not backed up")
        if flag:
            result.tone = "warn"
            s.flag(flag, "Its local admin password isn't backed up in Entra ID with Windows LAPS.", "keys")
    result.summary = ", ".join(said)
    result.summary = result.summary[:1].upper() + result.summary[1:]
    result.note = (
        "Office Sentry only reads that they're saved, never the key or the password. Those in on-premises Active "
        "Directory can't be seen."
    )
    return result


def _table(title: str, rows: list[tuple[dict[str, object], str | None]], *leave_out: str) -> Section:
    table = Section(title, [c for c in rows[0][0] if c not in leave_out], compare=False)
    for cells, flag in rows:
        table.add([v for name, v in cells.items() if name not in leave_out], flag)
    return table


@part(KIND, 40)
def antivirus_part(s: Device) -> Part | None:
    report = s.built("laptop-protection")
    if report is None or s.managed is None or not laptops.is_pc(s.managed):
        return None
    result = Part("antivirus", "Antivirus", reports=("laptop-protection",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    found = s.row("laptop-protection", laptop_protection.EVERY)
    if found is None:
        result.summary = "Not known"
        result.empty = "Intune reports antivirus for Windows only, and has nothing for this computer."
        return result
    cells, flag = found
    state = str(cells["Protection"])
    result.summary = state
    result.tone = TONES.get(flag, "ok" if state == laptops.PROTECTED else None)
    result.facts = _facts(cells, "Computer", "User", "Owner")
    if state in laptop_protection.ATTENTION:
        s.flag(flag or "medium", f"Antivirus: {str(cells['Why'] or state)}.", "antivirus")
    if threats := list(s.rows("laptop-protection", laptop_protection.FOUND)):
        result.tables.append(_table("Threats found", threats, "Computer", "User"))
    return result


@part(KIND, 50)
def weaknesses_part(s: Device) -> Part | None:
    report = s.built("software-weaknesses")
    if report is None:
        return None
    result = Part("weaknesses", "Software weaknesses", reports=("software-weaknesses",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    found = s.row("software-weaknesses", software_weaknesses.DEVICES)
    if found is None:
        if not devices.is_computer(s.device):
            return None
        result.summary, result.empty = "Not known", "Defender for Endpoint doesn't list this device."
        return result
    cells, flag = found
    result.summary = str(cells["State"])
    result.tone = TONES.get(flag, "ok")
    result.facts = _facts(cells, "Device", "User", "State", "System")
    if cells["State"] == software_weaknesses.FIRST:
        count = cells["With a known attack"] or cells["Critical"]
        kind = "with a published attack" if cells["With a known attack"] else "that are critical"
        said = plural(count, "known weakness", "known weaknesses") if isinstance(count, int) else "Known weaknesses"
        s.flag(
            "high",
            f"{said} {kind}. Update {software_weaknesses.update_first(report, cells) or 'its software'}.",
            "weaknesses",
        )
    return result


@part(KIND, 60)
def replacement_part(s: Device) -> Part | None:
    found = s.row("laptop-replacement", laptop_replacement.PLAN)
    if found is None:
        return None
    cells, flag = found
    result = Part("replacement", "When to replace it", reports=("laptop-replacement",))
    result.summary = str(cells["Replace"])
    result.tone = TONES.get(flag, "ok")
    result.facts = _facts(cells, "Laptop", "User", "Model", "Enrolled")
    if cells["Replace"] == laptops.NOW:
        s.flag("medium", f"Due to be replaced now: {cells['Why']}.".replace("..", "."), "replacement")
    return result


@part(KIND, 70)
def autopilot_part(s: Device) -> Part | None:
    found = s.row("autopilot", autopilot.COMPUTERS)
    if found is None:
        return None
    cells, flag = found
    result = Part("autopilot", "Autopilot", summary=str(cells["State"]), tone=TONES.get(flag), reports=("autopilot",))
    result.facts = _facts(cells, "Name in Intune")
    return result


@part(KIND, 80)
def entra_part(s: Device) -> Part:
    result = Part("entra", "Entra ID record")
    found = s.row("devices", RECORDS)
    if found is None:
        result.summary, result.empty = "None", "Entra ID has no record of this device."
        return result
    cells, flag = found
    result.facts = _facts(cells, "Device", "Operating system")
    result.summary = str(cells["Join type"])
    if flag:
        result.tone = "warn"
        if s.managed is None:
            s.flag(
                flag,
                f"Not seen for more than {devices.STALE_DAYS} days, so it has probably gone. Its record can be "
                "disabled, then deleted.",
                "entra",
            )
    return result


# -- What changed -------------------------------------------------------------------------


def _yes(value) -> str:
    return "yes" if value else "no"


def _history(s: Device) -> tuple[list[Happening], str | None]:
    """What changed about it between collections, from both services' records."""
    events: list[Happening] = []
    since = None
    watched = {
        "managed_device": (
            ("deviceName", "Name", None),
            ("userPrincipalName", "Person", None),
            ("complianceState", "Compliance", lambda v: COMPLIANCE.get(v, v)),
            ("isEncrypted", "Encrypted", _yes),
            ("managedDeviceOwnerType", "Owner", str.capitalize),
        ),
        "entra_device": (
            ("accountEnabled", "Enabled in Entra ID", _yes),
            ("trustType", "Join type", lambda v: JOIN_TYPES.get(v, v)),
        ),
    }
    bad = {("complianceState", "noncompliant"), ("isEncrypted", False)}
    for kind, stored in (("managed_device", s.managed), ("entra_device", s.entra)):
        if stored is None:
            continue
        copies = [
            (when, devices.clean(d))
            for when, d in store.object_copies(s.snap.conn, s.tenant_id, "devices", kind, stored["_id"])
        ]
        if copies:
            since = min(since or copies[0][0], copies[0][0])
        for (_, old), (when, new) in zip(copies, copies[1:], strict=False):
            for name, label, words in watched[kind]:
                a, b = old.get(name), new.get(name)
                if a == b or a is None or b is None or a == "" or b == "":
                    continue
                said = words or str
                tone = "warn" if (name, b) in bad else None
                events.append(noticed("devices", when, label, f"Changed from {said(a)} to {said(b)}", tone))
            if kind == "managed_device" or s.managed is None:
                a, b = (devices.windows_support(devices.version(d), s.now.date()).release for d in (old, new))
                if devices.is_windows(new) and a != b:
                    events.append(noticed("devices", when, "Windows", f"Changed from {a} to {b}"))
    events.sort(key=lambda e: e.at, reverse=True)
    return events[:HISTORY_LIMIT], since


# -- The page -----------------------------------------------------------------------------


def _about(s: Device) -> list[tuple[str, object]]:
    d = s.device
    facts: list[tuple[str, object]] = []
    if s.user:
        facts.append(("Person", s.user))
    facts.append(("Operating system", devices.os_label(d)))
    if model := " ".join(filter(None, (d.get("manufacturer"), d.get("model")))):
        facts.append(("Model", model))
    if s.managed and s.managed.get("managedDeviceOwnerType"):
        facts.append(("Owner", s.managed["managedDeviceOwnerType"].capitalize()))
    return facts


def _reports(s: Device) -> list[tuple[str, str]]:
    table = MANAGED if s.managed else RECORDS
    links = [("Devices", s.report("devices", table, "Device", s.name))]
    for key, title, column in (
        ("laptop-protection", laptop_protection.EVERY, "Computer"),
        ("software-weaknesses", software_weaknesses.DEVICES, "Device"),
        ("laptop-replacement", laptop_replacement.PLAN, "Laptop"),
    ):
        if s.opens(key) and s.row(key, title):
            links.append((REPORTS[key][0], s.report(key, title, column, s.name)))
    return links


def build(
    conn,
    tenant,
    device_id: str,
    opens: Opens,
    now: datetime | None = None,
    without: Collection[str] = (),
    findings: bool = True,
) -> ObjectPage | None:
    """The page for one device, by any of its IDs, or None when the latest collection doesn't have it. ``opens`` is
    which detail reports the reader can open; ``without`` and ``findings`` are as in ``site_page.build``."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    page_id = devices.pages(snap).by_id.get(device_id.lower())
    if page_id is None:
        return None
    s = Device(snap, page_id, now, opens)
    tid = tenant["id"]
    page = ObjectPage(
        KIND,
        dict(tenant),
        page_id,
        now,
        s.name,
        s.path,
        "Devices",
        f"/tenants/{tid}/data/devices",
        subtitle=devices.os_label(s.device),
        description=f"Everything collected about the device {s.name}.",
        about_title="Device",
        nothing="Nothing stands out for this device in the data collected.",
    )
    page.parts = build_parts(s)
    about = Section("", ["Detail", "Value"], rows=[list(f) for f in _about(s)])
    s.link([about])
    page.about = [(label, value) for label, value in about.rows]
    page.attention = sort_attention(s.attention)
    page.findings = findings_for(snap, s.ids, set(), without) if findings else None
    page.history, page.history_since = _history(s)
    page.reports = _reports(s)
    page.sources = list(s.sources.items())

    if s.managed is None:
        page.badges = [("Entra ID only" if s.intune else "Entra ID record", None)]
    elif devices.is_personal(s.managed):
        page.badges = [("Personal", "warn")]
    if s.entra is not None and s.entra.get("accountEnabled") is False:
        page.badges.append(("Disabled", "warn"))

    page.closed = s.reader.closed
    page.cut = bool(without)
    if page.closed or page.cut:
        page.nothing = "Nothing stands out in the reports you can open."
    page.tiles = [attention_tile(page.attention, page.closed or page.cut, page.outstanding)]
    feet = {
        "intune": "Compliance, from Intune",
        "updates": "Windows security updates",
        "antivirus": "From Intune",
        "weaknesses": "From Defender for Endpoint",
    }
    parts = {p.key: p for p in page.parts}
    for key, foot in feet.items():
        if (p := parts.get(key)) and p.summary and not p.unavailable:
            page.tiles.append(Highlight(p.title, p.summary, foot, p.tone, part=key))
    if s.managed is None and (seen := s.row("devices", RECORDS)):
        page.tiles.append(
            Highlight("Last seen", seen[0]["Last seen"], "By Entra ID", parts["entra"].tone, part="entra")
        )
    return page
