"""Attack simulation training helpers shared by the report, the check and the evidence answer: who was sent a
simulated phish, who fell for it or reported it, and whether they finished the training they were given.

``collectors/phishing_training.py`` stores the last ``DAYS`` days of simulations with each person's result, and
Microsoft's lists of repeat offenders and training. "Fell for it" is Microsoft's *compromised*: they gave away a
password, opened the attachment or did whatever the simulation was after. Clicking the link alone counts as clicked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .devices import parse_ts
from .snapshot import TenantSnapshot

COLLECTOR = "phishing_training"
PERMISSION = "AttackSimulation.Read.All"  # added in 2.8
DAYS = 365
NEWEST = 24  # simulations whose results are read, newest first: two a month for a year

# Parts read separately, so one that fails doesn't lose the others: each is "read" or ``PART_FAILED`` in the status.
RESULTS, REPEAT, TRAINING = "results", "repeat", "training"
PART_FAILED = "failed"

TECHNIQUES = {
    "credentialHarvesting": "Fake sign-in page",
    "attachmentMalware": "Malware attachment",
    "driveByUrl": "Link to a harmful page",
    "linkInAttachment": "Link in an attachment",
    "linkToMalwareFile": "Link to malware",
    "oAuthConsentGrant": "App asking for access",
}
DONE = "completed"
TRAINING_STATUS = {DONE: "Finished", "inProgress": "Started", "assigned": "Not started", "overdue": "Overdue"}


def status(snap: TenantSnapshot) -> dict | None:
    """``state`` and each part's state from the last collection; None when never collected."""
    rows = snap.objects(COLLECTOR, "phishing_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def simulations(snap: TenantSnapshot) -> list[dict]:
    """The simulations launched in the last year, newest first."""
    rows = [s for s in snap.objects(COLLECTOR, "phishing_simulation") or [] if parse_ts(s.get("launched"))]
    return sorted(rows, key=lambda s: (parse_ts(s["launched"]), s["_id"]), reverse=True)


@dataclass
class Person:
    id: str
    name: str = ""
    email: str = ""
    sent: int = 0  # simulations they were in
    clicked: int = 0
    fell: int = 0
    reported: int = 0
    last_fell: str | None = None
    repeat: int = 0  # how often Microsoft says they were caught, over all its history
    trainings: list[dict] = field(default_factory=list)
    staff: bool = False  # an enabled, licensed member account now
    left: bool = False  # the account is blocked or gone, so nobody will finish its training

    @property
    def label(self) -> str:
        return self.email or self.name or self.id

    @property
    def finished(self) -> int:
        return sum(t.get("status") == DONE for t in self.trainings)

    @property
    def to_do(self) -> list[dict]:
        return [t for t in self.trainings if t.get("status") != DONE]

    @property
    def keeps_falling(self) -> bool:
        return self.repeat >= 2 or self.fell >= 2

    @property
    def training(self) -> str:
        """How far they are with it, in a few words."""
        if not self.trainings:
            return "None given"
        return "Finished" if not self.to_do else f"{self.finished} of {len(self.trainings)} finished"


def _is_staff(user: dict) -> bool:
    return user.get("accountEnabled") is True and user.get("userType") != "Guest" and bool(user.get("skuIds"))


def staff(snap: TenantSnapshot) -> int:
    """How many enabled, licensed member accounts there are: the people training is for."""
    return sum(_is_staff(u) for u in snap.objects("users", "user") or [])


def people(snap: TenantSnapshot) -> list[Person]:
    """Everyone who was sent a simulation, was given training or is a repeat offender, by address."""
    out: dict[str, Person] = {}

    def person(row: dict) -> Person | None:
        uid = row.get("userId") if isinstance(row.get("userId"), str) and row["userId"] else row.get("email")
        if not isinstance(uid, str) or not uid:
            return None
        found = out.setdefault(uid.lower(), Person(uid))
        found.name = found.name or (row.get("name") if isinstance(row.get("name"), str) else "") or ""
        found.email = found.email or (row.get("email") if isinstance(row.get("email"), str) else "") or ""
        return found

    for r in snap.objects(COLLECTOR, "phishing_result") or []:
        if (p := person(r)) is None:
            continue
        p.sent += 1
        p.clicked += r.get("clicked") is True
        p.reported += r.get("reported") is True
        if r.get("compromised") is True:
            p.fell += 1
            when = parse_ts(r.get("compromisedAt"))
            if when and (p.last_fell is None or when > parse_ts(p.last_fell)):
                p.last_fell = r["compromisedAt"]
    for r in snap.objects(COLLECTOR, "phishing_repeat") or []:
        if (p := person(r)) is not None:
            p.repeat = r["times"] if isinstance(r.get("times"), int) else 0
    for r in snap.objects(COLLECTOR, "phishing_training") or []:
        if (p := person(r)) is not None:
            p.trainings = [t for t in r.get("trainings") or [] if isinstance(t, dict)]

    # The training list may leave names out: Users has them, and says who has left.
    accounts = {}
    for u in snap.objects("users", "user") or []:
        for key in (u.get("userPrincipalName"), u.get("_id")):
            if isinstance(key, str) and key:
                accounts[key.lower()] = u
    for p in out.values():
        account = accounts.get(p.id.lower()) or accounts.get(p.email.lower())
        if account:
            p.name = p.name or account.get("displayName") or ""
            p.email = p.email or account.get("userPrincipalName") or ""
            p.staff = _is_staff(account)
        p.left = account.get("accountEnabled") is False if account else bool(accounts)
    return sorted(out.values(), key=lambda p: (p.label.lower(), p.id))


def share(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None
