"""Whether antivirus is on, up to date and scanning on Windows computers."""

from __future__ import annotations

from datetime import datetime

from .. import laptops
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .base import Finding, _absent, _all_are, _nothing, _open_now, _too_old, _unavailable, rule
from .devices import _device_label

OFF_ON_MOST = "defender-off"  # the one finding for a client whose computers mostly have Defender off
MOST, STILL_MOST = 0.5, 0.1  # the share of computers it starts at, and the share it stays until


def _antivirus_only(report: dict) -> dict:
    """An antivirus report without how cleaning up after a threat is going: threats aren't this check's business, and
    unfinished cleaning would hide that Defender is off."""
    return {k: v for k, v in report.items() if k != "deviceState"}


def computers(snap: TenantSnapshot, now: datetime, scans: bool = True) -> list[tuple[dict, str, list[str]]]:
    """Each Windows computer in Intune, how its antivirus is (``laptops.STATES``) and what's wrong. ``scans`` False
    doesn't count a late scan, so one that's late says nothing for a computer whose antivirus isn't known to be on."""
    reports = {
        str(r.get("_id")).lower(): r
        for r in snap.objects(laptops.COLLECTOR, "antivirus_state") or []
        if isinstance(r, dict)
    }
    if not scans:
        reports = {k: {**r, "quickScanOverdue": False} if r.get("quickScanOverdue") else r for k, r in reports.items()}
    read = snap.read_at(laptops.COLLECTOR, now)
    return [
        (d, *laptops.protection(d, _antivirus_only(reports.get(str(d["_id"]).lower(), {})), False, read))
        for d in laptops.managed(snap)
        if laptops.is_pc(d) and laptops.has_antivirus(d)
    ]


@rule(
    "antivirus_on",
    "Antivirus is on, up to date and scanning on Windows computers",
    "Antivirus is off, out of date or not scanning on Windows computers",
    "Devices",
    "Open Laptop protection to see each computer and what's wrong with it. Turn on real-time protection and keep "
    "definitions up to date with an Intune antivirus policy (Endpoint security > Antivirus). If another antivirus "
    "product protects these computers instead, check there that it's on, and it can be recorded as agreed.",
    needs=("intune",),
    revised="2.14",
    lapses=True,
)
def antivirus_on(snap: TenantSnapshot, now: datetime):
    available, status = laptops.intune(snap), laptops.status(snap)
    if available is None or status is None:
        return _unavailable("Antivirus hasn't been collected yet")
    state = status.get(laptops.ANTIVIRUS)
    if available is False or state == laptops.UNLICENSED:
        return _absent("The tenant has no Intune licence, or Intune isn't readable")
    if state != laptops.READ:
        return _unavailable("Whether antivirus is on couldn't be read")
    if old := _too_old(snap, now, "devices", laptops.COLLECTOR):
        return _unavailable(old)
    pcs = computers(snap, now)
    if not pcs:
        return _nothing("No Windows computers are enrolled in Intune")

    others, off, silent = [], [], []
    for d, state, problems in pcs:
        if state == laptops.SILENT:
            silent.append(d["_id"])
        elif state != laptops.PROTECTED:
            found = Finding(laptops.FLAGS[state], _device_label(d), ". ".join(problems), d["_id"])
            (off if state == laptops.OFF else others).append(found)
    heard, wrong = len(pcs) - len(silent), len(off) + len(others)
    already = _open_now(snap, "antivirus_on")
    rest = [f for f in off if f.object_id not in already]
    share = STILL_MOST if OFF_ON_MOST in already else MOST
    if rest and len(off) > 1 and len(off) >= heard * share and (OFF_ON_MOST in already or len(rest) > 1):
        # Another product's doing, most likely: one thing to find out, not a problem with each computer. Those already
        # listed by name stay, since they'd close as fixed on the day more are off. And the one finding stays until
        # hardly any are left: a client near half would swap it for one for each computer and back, with an alert for
        # every one, and lose the risk that was accepted on it.
        named = f". {plural(len(off) - len(rest), 'of them is', 'of them are')} listed by name" if rest != off else ""
        detail = (
            f"Microsoft Defender is off on {len(off)} of the {heard} Windows computers that reported{named}. Another "
            "antivirus product may be protecting them: Intune doesn't say, so check there"
        )
        off = [f for f in off if f.object_id in already] + [Finding("medium", "Tenant", detail, OFF_ON_MOST)]
    findings = off + others
    unknown = f"; {len(silent)} with no recent and complete report" if silent else ""
    whole = plural(len(pcs), "Windows computer")
    if findings:
        summary = f"Antivirus is off, out of date or not scanning on {wrong} of {whole}{unknown}"
        return ("fail", summary, findings, None, silent)
    if heard < len(silent):  # a few that are fine say little about the rest
        return _unavailable(
            f"Only {heard} of {whole} {verb(heard, 'has', 'have')} a recent and complete antivirus report"
            if heard
            else "No Windows computer has a recent and complete antivirus report"
        )
    if silent:
        return ("pass", f"{heard} of {whole} protected{unknown}", [], None, silent)
    return ("pass", _all_are(len(pcs), "Windows computer") + " protected", [])
