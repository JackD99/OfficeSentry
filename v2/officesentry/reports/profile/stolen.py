"""Whether an account may be in somebody else's hands: the signs of it, and what to do in Microsoft, in order.

Only what Microsoft is sure enough of counts: an account or a successful sign-in still rated high risk, one an admin
confirmed compromised, or a detection that names the theft itself, such as a leaked password (``CERTAIN``). A medium
risk or an unusual country stays under *Needs attention*. A warning on accounts nobody has touched would soon be
ignored on the one that matters. Nothing is said that the reader couldn't open: each sign takes the report it's from.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ... import devices, identity_protection, signins
from ...text import day
from .base import Person

# Detections that say somebody else has the password or the session, whatever level Microsoft gives them.
CERTAIN = {
    "leakedCredentials": "Its password was found in a leak",
    "adminConfirmedUserCompromised": "An admin confirmed it was compromised",
    "attackerinTheMiddle": "It was signed in to through an attacker's page",
    "maliciousIPAddressValidCredentialsBlockedIP": "Somebody had the right password at a blocked address",
    "userReportedSuspiciousActivity": "They reported an MFA request that wasn't theirs",
}
# Risk an admin or Microsoft has closed since: what was detected before it is over.
CLOSED = identity_protection.RESOLVED_STATES


@dataclass(frozen=True)
class Step:
    """One thing to do. ``part`` is the part of the page that has what to look at."""

    text: str
    part: str = ""


@dataclass
class Stolen:
    signs: list[str]
    steps: list[Step] = field(default_factory=list)
    phone: str = ""  # who a client calls or writes to; empty for the team, who put it right themselves
    email: str = ""

    def lines(self) -> list[str]:
        """The same for a copy: a PDF, a spreadsheet or a ticket."""
        steps = [f"{n}. {s.text}" for n, s in enumerate(self.steps, 1)]
        ways = [f"{name}: {to}." for name, to in (("Phone", self.phone), ("Email", self.email)) if to]
        return [f"{LEAD} {self.said}", *steps, *ways]

    @property
    def said(self) -> str:
        return f"{'; '.join([self.signs[0], *(s[:1].lower() + s[1:] for s in self.signs[1:])])}."


def for_client(found: Stolen, brand) -> Stolen:
    """The same signs for a client's own people, who can't put it right in Microsoft: who to ask, and what to do until
    then. ``brand`` has the support contact this client was given."""
    who = brand.support_name or brand.sender
    steps = [
        Step(f"Get in touch now with {who}. They can secure the account."),
        Step("Until they say it's safe, don't open links or files this account sends, or pay anything it asks for."),
    ]
    return Stolen(found.signs, steps, brand.support_phone, brand.support_email)


LEAD = "This account may be stolen."


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _on(value) -> str:
    return f" on {day(value)}" if devices.parse_ts(value) else ""


def _signs(p: Person) -> list[str]:
    signs = []
    mine = lambda r: isinstance(r, dict) and (r.get("userId") == p.id or p.named(r.get("user")))  # noqa: E731
    row = None
    users = identity_protection.rows(p.snap)
    if users and p.repeats("risky-users"):
        row = next((r for r in users if mine(r)), None)
        if row and identity_protection.open_risk(row) and identity_protection.severity(row) == "high":
            confirmed = row.get("state") == "confirmedCompromised"
            signs.append("An admin confirmed it was compromised" if confirmed else "Microsoft rates it high risk")
    closed = _text(row.get("updated")) if row and row.get("state") in CLOSED else ""
    detections = p.snap.objects("risk_detections", "risk_detection") or []
    if detections and p.repeats("risk-detections"):  # asked whoever they're about, or asking would say who is at risk
        found: dict[str, str] = {}
        for r in detections:
            if mine(r) and r.get("kind") in CERTAIN and identity_protection.open_risk(r):
                at = _text(r.get("detected"))
                if not closed or at > closed:
                    found[r["kind"]] = max(found.get(r["kind"], ""), at)
        for kind in CERTAIN:
            if kind in found and CERTAIN[kind] not in signs:
                signs.append(CERTAIN[kind] + _on(found[kind]))
    risky = p.snap.objects("sign_ins", "risky_sign_in") or []
    if risky and p.repeats("sign-ins"):
        risky = [
            r
            for r in risky
            if mine(r)
            and r.get("succeeded")
            and signins.risk_severity(r.get("level"), r.get("state")) == "high"
            and (not closed or _text(r.get("time")) > closed)
        ]
        if risky:
            last = max(risky, key=lambda r: _text(r.get("time")))
            where = f" from {signins.country(last['country'])}" if _text(last.get("country")) else ""
            signs.append(f"Somebody got in{where}{_on(last.get('time'))}, in a sign-in Microsoft rates high risk")
    return signs


def look(p: Person, parts: dict) -> Stolen | None:
    """What says this account may be stolen, or None. ``parts`` are the page's, by key, for what to look at."""
    if not (signs := _signs(p)):
        return None

    def at(key: str) -> str:
        return key if key in parts and not parts[key].unavailable else ""

    steps = [
        Step("Block sign-in in the Microsoft 365 admin centre until the rest is done.")
        if p.enabled
        else Step("Sign-in is already blocked. Keep it that way until the rest is done."),
        Step("Reset the password in Active Directory, twice, and give them the new one by phone, not by email.")
        if p.user.get("onPremisesSyncEnabled")
        else Step("Reset the password, and give them the new one by phone, not by email."),
        Step("Revoke their sessions in Entra, so whoever is signed in has to sign in again."),
        Step("Remove any MFA method, inbox rule, forwarding or app they don't recognise.", at("mailbox")),
        Step("Ask them which of the recent sign-ins were theirs.", at("signins")),
    ]
    try:
        admin = p.admin
    except Exception:  # odd role data: the part about roles says it couldn't be checked
        admin = False
    if admin:
        steps.append(Step("They're an admin: check what was changed with the account.", at("activity")))
    steps.append(Step("When it's safe, dismiss the risk in Entra and allow sign-in again."))
    return Stolen(signs, steps)
