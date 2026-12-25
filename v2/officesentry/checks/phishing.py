"""Check on phishing simulations: people who fell for one finish the training they're given."""

from __future__ import annotations

from datetime import datetime

from .. import clouds, phishing
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .base import Finding, _unavailable, rule


def _detail(p: phishing.Person) -> str:
    fell = f"Fell for {plural(p.fell, 'simulation')} in the last 12 months"
    if not p.trainings:
        return f"{fell} and was given no training"
    left = len(p.to_do)
    return f"{fell} and hasn't finished {left} of {plural(len(p.trainings), 'training course')}"


@rule(
    "phishing_training",
    "People who fell for a phishing simulation finished their training",
    "People who fell for a phishing simulation haven't finished their training",
    "Email",
    "Remind them to finish it: Microsoft Defender portal > Email & collaboration > Attack simulation training. Talk to "
    "anyone who keeps falling for simulations, give them training if they've had none, and make sure their account "
    "is protected with phishing-resistant MFA.",
    needs=("defender_o365_p2",),
)
def phishing_training(snap: TenantSnapshot, now: datetime):
    if why := clouds.missing(clouds.of(snap.tenant), phishing.COLLECTOR):
        return _unavailable(why)
    status = phishing.status(snap)
    if status is None:
        return _unavailable("Phishing simulations haven't been collected yet")
    state = status.get("state")
    if state == "waiting":
        return _unavailable(f"Waiting for {phishing.PERMISSION} to be approved")
    if state == "unlicensed":
        return _unavailable("The tenant doesn't have Attack simulation training (Defender for Office 365 Plan 2)")
    if state != "read" or phishing.PART_FAILED in (status.get(phishing.RESULTS), status.get(phishing.TRAINING)):
        return _unavailable("Phishing simulations couldn't be read")
    if not phishing.simulations(snap):
        return _unavailable("No phishing simulations in the last 12 months")
    fell = [p for p in phishing.people(snap) if p.fell and not p.left]
    findings = [
        Finding("medium" if p.keeps_falling else "low", p.label, _detail(p), p.id)
        for p in fell
        if p.to_do or (p.keeps_falling and not p.trainings)
    ]
    if findings:
        return (
            "fail",
            f"{len(findings)} of {plural(len(fell), 'person', 'people')} who fell for a simulation "
            f"{verb(len(findings), 'has', 'have')} training to finish or be given",
            findings,
        )
    if not fell:
        return ("pass", "Nobody fell for a phishing simulation in the last 12 months", [])
    return ("pass", f"Nobody who fell for a simulation has training left to do ({len(fell)} fell for one)", [])
