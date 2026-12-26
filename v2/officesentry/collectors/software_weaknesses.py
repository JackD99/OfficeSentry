"""Software weaknesses: what Defender for Endpoint knows about the software on each device.

Four lists, each with a permission of its own, read once a night: the devices, the software on each one (and when
support for it ends), every known weakness (CVE) in it, and what Defender recommends. The weaknesses run to about 1 KB a
row and hundreds of rows a device, so they are added up a page at a time and only the totals are stored: per device, per
piece of software, and per weakness an attack has been published for. File paths and registry keys, which can name a
person, are never kept.

Microsoft's documentation says Defender for Business and Defender for Endpoint Plan 2 give this data and Plan 1 doesn't,
and nobody has checked what each really answers. So a part that comes back empty when it shouldn't is stored as
``empty`` and never as nought: weaknesses are only nought when Microsoft listed the software and counted none in it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator

from .. import defender_app
from .. import weaknesses as w
from ..defender_api import DefenderAccessDenied, DefenderError, DefenderUnlicensed
from ..entra import DEFENDER_APP_ID, label
from ..snapshot import TenantSnapshot
from ..text import counted
from ..values import trimmed
from .base import Collector, RunContext, register
from .connection import awaiting

PERMISSIONS = {
    part: label(DEFENDER_APP_ID, name)
    for part, name in (
        (w.DEVICES, "Machine.Read.All"),
        (w.SOFTWARE, "Software.Read.All"),
        (w.WEAKNESSES, "Vulnerability.Read.All"),
        (w.ADVICE, "SecurityRecommendation.Read.All"),
    )
}
PATHS = {
    w.DEVICES: ("/machines", {"$top": "10000"}, 20),
    w.SOFTWARE: ("/machines/SoftwareInventoryByMachine", {"pageSize": "20000"}, 100),
    w.WEAKNESSES: ("/machines/SoftwareVulnerabilitiesByMachine", {"pageSize": "10000"}, 300),  # 3 million rows
    w.ADVICE: ("/recommendations", {"$top": "10000"}, 10),
}
WHAT = {
    w.DEVICES: "the devices in Defender for Endpoint",
    w.SOFTWARE: "the software on each device",
    w.WEAKNESSES: "known weaknesses",
    w.ADVICE: "Defender's recommendations",
}
ATTACK_LIMIT = 1_000
CVE_LIMIT = 5000  # weaknesses in the list of them all, the worst first


class _Stopped(Exception):
    """A part that couldn't be read to the end; ``state`` says why."""

    def __init__(self, state: str):
        super().__init__(state)
        self.state = state


def _number(value) -> int:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) and value > 0 else 0


def _level(value, levels: tuple[str, ...]) -> str | None:
    """One of Microsoft's own levels, or None for no answer or a word that isn't one of them."""
    return next((level for level in levels if trimmed(value).lower() == level.lower()), None)


def _key(row: dict) -> str:
    """What Defender calls the software in its recommendations: ``va-_-google-_-chrome``."""
    reference = trimmed(row.get("recommendationReference"))
    return reference or f"va-_-{trimmed(row.get('softwareVendor'))}-_-{trimmed(row.get('softwareName'))}"


class _Software:
    """The weaknesses in one piece of software, across every device."""

    __slots__ = ("vendor", "name", "counts", "cves", "devices", "attack", "updates", "first")

    def __init__(self, row: dict):
        self.vendor, self.name = trimmed(row.get("softwareVendor")), trimmed(row.get("softwareName"))
        self.counts: Counter = Counter()
        self.cves: set[str] = set()
        self.devices: set[str] = set()
        self.attack = ""
        self.updates: Counter = Counter()
        self.first = ""


class _Weakness:
    """One weakness, by its CVE number, in whatever software has it."""

    __slots__ = ("severity", "score", "attack", "software", "devices", "unfixed", "first")

    def __init__(self):
        self.severity, self.score, self.attack, self.first = "", None, "", ""
        self.software: set[str] = set()
        self.devices: set[str] = set()
        self.unfixed = 0


@register
class SoftwareWeaknesses(Collector):
    key = "software_weaknesses"
    title = "Software weaknesses"
    description = (
        "Known weaknesses in the software on each device, the updates that fix them, and software that is out of "
        "support, from Microsoft Defender for Endpoint (needs Defender for Business or Defender for Endpoint Plan 2)."
    )
    permissions = tuple(PERMISSIONS.values())

    def collect(self, ctx: RunContext) -> None:
        self.states: dict[str, str] = {}
        self.cut: list[str] = []
        self.left_out = 0  # weaknesses past ``CVE_LIMIT``
        self.licensed = defender_app.licensed(
            TenantSnapshot(ctx.conn, ctx.tenant).objects("tenant_profile", "subscribed_sku")
        )

        devices = self._devices(ctx)
        installed = self._software(ctx, devices)
        found = self._weaknesses(ctx, devices, installed)
        self._advice(ctx, found)

        ctx.objects(
            "weakness_status",
            [
                (
                    "status",
                    {"parts": self.states, "cut": self.cut, "licensed": self.licensed, "cvesLeftOut": self.left_out},
                )
            ],
        )
        if self.states[w.DEVICES] == w.READ or devices:
            ctx.objects("weakness_device", list(devices.items()))

    # -- Reading ------------------------------------------------------------------------------------

    def _pages(self, ctx: RunContext, part: str) -> Iterator[list[dict]]:
        """A part's rows a page at a time, its state set by how reading it went."""
        what, permission = WHAT[part], PERMISSIONS[part]
        path, params, most = PATHS[part]
        self.states[part] = w.FAILED
        if awaiting(ctx, permission):
            self._waiting(ctx, part, f"Waiting for the client to approve {permission}")
        try:
            for page in ctx.defender.pages(path, params, max_pages=most):
                yield page.items
                if page.truncated:
                    ctx.truncated = True
                    self.cut.append(part)
                    ctx.warn(f"There was more than Office Sentry reads at once of {what}; the rest was left out")
        except DefenderUnlicensed as exc:
            ctx.log(f"The client's licences don't include {what} ({exc.message})")
            self._stop(part, w.UNLICENSED)
        except DefenderAccessDenied as exc:
            self._waiting(ctx, part, f"{permission} isn't approved yet ({exc.message})")
        except DefenderError as exc:
            if part == w.DEVICES and exc.status == 404:  # Microsoft's answer when no device has reported lately
                self.states[part] = w.READ
                return
            ctx.warn(f"Couldn't read {what}: {exc.message}")
            self._stop(part, w.FAILED)
        self.states[part] = w.READ

    def _waiting(self, ctx: RunContext, part: str, why: str) -> None:
        """Refused, or not approved. A client without the licence has nothing to approve it for."""
        ctx.log(f"{why}; {WHAT[part]} skipped")
        self._stop(part, w.UNLICENSED if self.licensed is False else w.WAITING)

    def _stop(self, part: str, state: str) -> None:
        self.states[part] = state
        raise _Stopped(state)

    # -- The four parts -----------------------------------------------------------------------------

    def _devices(self, ctx: RunContext) -> dict[str, dict]:
        devices: dict[str, dict] = {}
        try:
            for rows in self._pages(ctx, w.DEVICES):
                for d in rows:
                    if trimmed(d.get("id")):
                        devices[d["id"]] = {
                            "name": trimmed(d.get("computerDnsName")),
                            "os": trimmed(d.get("osPlatform")),
                            "version": trimmed(d.get("version")),
                            "lastSeen": trimmed(d.get("lastSeen")),
                            "health": trimmed(d.get("healthStatus")),
                            "onboarding": trimmed(d.get("onboardingStatus")),
                            "entraId": trimmed(d.get("aadDeviceId")),
                            "riskScore": _level(d.get("riskScore"), w.RISKS),
                            "exposureLevel": _level(d.get("exposureLevel"), w.EXPOSURES),
                        }
        except _Stopped:
            pass  # the exports name their devices too
        return devices

    @staticmethod
    def _device(devices: dict[str, dict], row: dict) -> dict | None:
        """The device an export's row is about, added when the list of devices didn't have it."""
        id_ = trimmed(row.get("deviceId"))
        if not id_:
            return None
        return devices.setdefault(id_, {"name": trimmed(row.get("deviceName")), "os": trimmed(row.get("osPlatform"))})

    def _software(self, ctx: RunContext, devices: dict[str, dict]) -> int | None:
        """Which software is out of support, or will be. Returns how many weaknesses Microsoft counted in all the
        software it listed, or None when it listed none."""
        ending: dict[str, dict] = {}
        rows_read = weaknesses = 0
        try:
            for rows in self._pages(ctx, w.SOFTWARE):
                for r in rows:
                    device = self._device(devices, r)
                    if device is None:
                        continue
                    rows_read += 1
                    weaknesses += _number(r.get("numberOfWeaknesses"))
                    device["software"] = device.get("software", 0) + 1
                    status, day = trimmed(r.get("endOfSupportStatus")), trimmed(r.get("endOfSupportDate"))[:10]
                    if status in ("", "None"):
                        continue
                    vendor, name = trimmed(r.get("softwareVendor")), trimmed(r.get("softwareName"))
                    one = ending.setdefault(
                        "|".join((vendor, name, status, day)),
                        {"vendor": vendor, "name": name, "status": status, "date": day, "on": {}, "versions": set()},
                    )
                    one["on"][r["deviceId"]] = True
                    one["versions"].add(trimmed(r.get("softwareVersion")))
        except _Stopped:
            self._forget(devices, "software")
            return None
        if not rows_read:
            if devices:
                ctx.log("Defender listed devices but no software on them")
            self.states[w.SOFTWARE] = w.EMPTY
            return None
        ctx.objects(
            "software_ending",
            [
                (
                    key,
                    {
                        **{k: one[k] for k in ("vendor", "name", "status", "date")},
                        "versions": sorted(v for v in one["versions"] if v),
                        "devices": sorted(one["on"]),
                    },
                )
                for key, one in ending.items()
            ],
        )
        return weaknesses

    def _weaknesses(self, ctx: RunContext, devices: dict[str, dict], installed: int | None) -> dict[str, _Software]:
        found: dict[str, _Software] = {}
        cves: dict[str, _Weakness] = {}
        total: Counter = Counter()
        try:
            for rows in self._pages(ctx, w.WEAKNESSES):
                for r in rows:
                    self._add(r, devices, found, cves, total)
        except _Stopped:
            self._forget(devices, "weaknesses", "critical", "high", "attack")
            return {}
        if not total["all"]:
            if installed is None:  # neither list says anything, so nothing is known
                self.states[w.WEAKNESSES] = w.EMPTY
                return {}
            if installed:
                ctx.warn(
                    f"Defender counts {counted(installed, 'weakness', 'weaknesses')} in the software it lists but "
                    "didn't say what they are"
                )
                self.states[w.WEAKNESSES] = w.FAILED
                return {}
        if w.WEAKNESSES not in self.cut:  # part of a count would show as a drop
            ctx.metric("software_weaknesses.open", total["all"])
            ctx.metric("software_weaknesses.attack", total["attack"])
            ctx.metric("software_weaknesses.devices", sum(bool(d.get("weaknesses")) for d in devices.values()))
        self._attacks(ctx, {cve: one for cve, one in cves.items() if one.attack})
        self._cves(ctx, cves)
        return found

    def _add(self, r: dict, devices: dict, found: dict, cves: dict, total: Counter) -> None:
        """One weakness, in one copy of a piece of software, on one device. Software with none has a row too, with
        no CVE."""
        cve, device = trimmed(r.get("cveId")), self._device(devices, r)
        if not cve or device is None:
            return
        key = _key(r)
        software = found.get(key) or found.setdefault(key, _Software(r))
        severity = trimmed(r.get("vulnerabilitySeverityLevel")).lower()
        attack = trimmed(r.get("exploitabilityLevel"))
        attack = attack if attack in w.ATTACKS else ""
        unfixed = r.get("securityUpdateAvailable") is False
        counts = {"all"} | {severity} & {"critical", "high"}
        if attack:
            counts.add("attack")
        if unfixed:
            counts.add("unfixed")
        for name in counts:
            total[name] += 1
            software.counts[name] += 1
        for name in counts - {"unfixed"}:
            field = {"all": "weaknesses"}.get(name, name)
            device[field] = device.get(field, 0) + 1
        software.cves.add(cve)
        software.devices.add(r["deviceId"])
        software.attack = w.worse(software.attack, attack)
        if update := w.update_name(trimmed(r.get("recommendedSecurityUpdate"))):
            software.updates[update] += 1
        first = trimmed(r.get("firstSeenTimestamp"))[:10]
        if first and (not software.first or first < software.first):
            software.first = first
        one = cves.get(cve) or cves.setdefault(cve, _Weakness())
        one.severity = severity or one.severity
        score = r.get("cvssScore")
        one.score = score if isinstance(score, int | float) and not isinstance(score, bool) else one.score
        one.attack = w.worse(one.attack, attack)
        one.software.add(key)
        one.devices.add(r["deviceId"])
        one.unfixed += unfixed
        if first and (not one.first or first < one.first):
            one.first = first

    @staticmethod
    def _forget(devices: dict[str, dict], *fields: str) -> None:
        """Take out counts from a list that stopped part way: part of it would read as all of it."""
        for d in devices.values():
            for field in fields:
                d.pop(field, None)

    def _attacks(self, ctx: RunContext, attacks: dict[str, _Weakness]) -> None:
        worst = sorted(attacks.items(), key=lambda a: (-w.ATTACKS.index(a[1].attack), -len(a[1].devices), a[0]))
        if len(worst) > ATTACK_LIMIT:
            self.cut.append("attacks")
            ctx.log(f"Kept the worst {ATTACK_LIMIT:,} of {len(worst):,} weaknesses with a published attack")
        ctx.objects(
            "weakness_attack",
            [
                (
                    cve,
                    {
                        "severity": a.severity,
                        "score": a.score,
                        "attack": a.attack,
                        "software": sorted(a.software),
                        "devices": len(a.devices),
                        "unfixed": a.unfixed,
                    },
                )
                for cve, a in worst[:ATTACK_LIMIT]
            ],
        )

    def _cves(self, ctx: RunContext, cves: dict[str, _Weakness]) -> None:
        """Every weakness once, the worst first. Only the latest list is kept (``retention.LATEST_ONLY``)."""
        order = ("critical", "high", "medium", "low")
        rank = {severity: n for n, severity in enumerate(order)}
        worst = sorted(cves.items(), key=lambda c: (rank.get(c[1].severity, len(order)), -len(c[1].devices), c[0]))
        self.left_out = max(0, len(worst) - CVE_LIMIT)
        if self.left_out:
            ctx.log(f"Kept the worst {CVE_LIMIT:,} of {len(worst):,} weaknesses for the list of them all")
        ctx.objects(
            "weakness_cve",
            [
                (
                    cve,
                    {
                        "severity": one.severity,
                        "score": one.score,
                        "attack": one.attack,
                        "software": sorted(one.software),
                        "devices": len(one.devices),
                        "unfixed": one.unfixed,
                        "first": one.first,
                    },
                )
                for cve, one in worst[:CVE_LIMIT]
            ],
        )

    def _advice(self, ctx: RunContext, found: dict[str, _Software]) -> None:
        """What Defender recommends for the software with weaknesses, stored with it."""
        advice: dict[str, dict] = {}
        try:
            for rows in self._pages(ctx, w.ADVICE):
                for r in rows:
                    if trimmed(r.get("id")) in found:
                        advice[r["id"]] = {
                            "advice": trimmed(r.get("recommendationName")),
                            "version": trimmed(r.get("recommendedVersion")),
                            "fix": trimmed(r.get("remediationType")),
                            "title": trimmed(r.get("relatedComponent")),
                            "excepted": trimmed(r.get("status")).lower() == "exception",
                        }
        except _Stopped:
            pass
        if self.states[w.WEAKNESSES] != w.READ:
            return
        ctx.objects(
            "weak_software",
            [
                (
                    key,
                    {
                        "vendor": s.vendor,
                        "name": s.name,
                        "weaknesses": s.counts["all"],
                        "critical": s.counts["critical"],
                        "high": s.counts["high"],
                        "withAttack": s.counts["attack"],
                        "unfixed": s.counts["unfixed"],
                        "cves": len(s.cves),
                        "attack": s.attack,
                        "update": s.updates.most_common(1)[0][0] if s.updates else "",
                        "first": s.first,
                        "devices": sorted(s.devices),
                        **advice.get(key, {}),
                    },
                )
                for key, s in found.items()
            ],
        )
