"""Phone number helpers shared by the collector, the report and the settings page: how a number is shown, what it's
used for and which ones are held for nobody.

A number is personal data once somebody has it, so every page, download and API answer gets it part-hidden (the
country code and the last three digits) unless an administrator chose to show numbers in full. The report's builder
does the hiding (``shown``), so a full number never reaches a row it isn't meant for.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import client_settings
from .snapshot import TenantSnapshot

COLLECTOR = "phone_numbers"
PERMISSION = "TeamsTelephoneNumber.Read.All"  # added in 2.10

# -- Showing a number -------------------------------------------------------------------------------

FULL_KEY = "phone_numbers.full"  # setting: "1" shows every number in full, for all clients
SETTINGS = (FULL_KEY,)
HIDDEN = "•••"
UNKNOWN = "Not known"
KEEP = 3  # digits left showing at the end
MIN_HIDDEN = 3  # and never fewer than this many hidden, or a short number would be as good as shown

# Country codes with one or two digits (ITU-T E.164); every other one has three.
_ONE = ("1", "7")
_TWO = frozenset(
    "20 27 30 31 32 33 34 36 39 40 41 43 44 45 46 47 48 49 51 52 53 54 55 56 57 58 60 61 62 63 64 65 66 81 82 84 86 90 "
    "91 92 93 94 95 98".split()
)


def show_full(conn, tenant_id: int | None = None) -> bool:
    """Whether numbers show in full: for this client, or (without one) for every client without a choice of its own."""
    if tenant_id is not None:
        own = client_settings.given(conn, tenant_id, (FULL_KEY,)).get(FULL_KEY)
        if own is not None:
            return own == "1"
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (FULL_KEY,)).fetchone()
    return row is not None and row[0] == "1"


def in_full(conn, tenant_ids) -> set[int]:
    """Those of these clients whose numbers show in full."""
    everyone, own = show_full(conn), client_settings.given_every(conn, (FULL_KEY,))
    return {t for t in tenant_ids if (own[t][FULL_KEY] == "1" if t in own else everyone)}


def save_full(conn, on: bool) -> None:
    if on:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, '1') ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (FULL_KEY,),
        )
    else:
        conn.execute("DELETE FROM settings WHERE key = ?", (FULL_KEY,))


def _country_code(digits: str) -> str:
    if digits[:1] in _ONE:
        return digits[:1]
    return digits[:2] if digits[:2] in _TWO else digits[:3]


def masked(number) -> str:
    """ "+44 ••• 123" for "+441632960123": enough to tell a number by for someone who knows it, not to ring it.
    An extension (";ext=1234") keeps its last three digits the same way."""
    if not isinstance(number, str):
        return UNKNOWN
    main, _, extension = number.strip().lower().partition(";ext=")
    digits = re.sub(r"\D", "", main)
    if not digits:
        return UNKNOWN
    if main.startswith("+"):
        code = _country_code(digits)
        text = f"+{code} {HIDDEN}"
        rest = digits[len(code) :]
    else:
        text, rest = HIDDEN, digits
    if len(rest) >= KEEP + MIN_HIDDEN:
        text += f" {rest[-KEEP:]}"
    extension = re.sub(r"\D", "", extension)
    if extension:
        text += f" ext. {HIDDEN}" + (f" {extension[-KEEP:]}" if len(extension) >= KEEP + MIN_HIDDEN else "")
    return text


def shown(number, full: bool) -> str:
    """A number as reports show it."""
    if not full:
        return masked(number)
    return number.strip().replace(";ext=", " ext. ") if isinstance(number, str) and number.strip() else UNKNOWN


# -- What a number is for ---------------------------------------------------------------------------

KINDS = {
    "callingPlan": "Calling Plan",
    "operatorConnect": "Operator Connect",
    "directRouting": "Direct Routing",
}
PERSON, NOBODY = "userAssigned", "unassigned"
USES = {
    PERSON: "A person",
    NOBODY: "Nobody",
    "voiceApplicationAssigned": "Auto attendant or call queue",
    "conferenceAssigned": "Audio conferencing",
    "thirdPartyAppAssigned": "Another app",
    "policyAssigned": "A calling policy",
}
STATES = {
    "activated": "Working",
    "assignmentPending": "Being assigned",
    "assignmentFailed": "Assigning it failed",
    "updatePending": "Being changed",
    "updateFailed": "Changing it failed",
}
LINES = {"primary": "Main", "private": "Private line", "alternate": "Other"}
FAILED_STATES = ("assignmentFailed", "updateFailed")


def _word(words: dict[str, str], value) -> str:
    return words.get(value, UNKNOWN) if isinstance(value, str) else UNKNOWN


@dataclass
class Number:
    id: str
    row: dict = field(repr=False)
    user: dict | None = field(default=None, repr=False)  # the account it's assigned to, from Users
    users_known: bool = False  # whether Users was collected at all

    @property
    def number(self):
        return self.row.get("number")

    @property
    def kind(self) -> str:
        return _word(KINDS, self.row.get("type"))

    @property
    def use(self) -> str:
        return _word(USES, self.row.get("use"))

    @property
    def state(self) -> str:
        return _word(STATES, self.row.get("state"))

    @property
    def line(self) -> str:
        return LINES.get(self.row.get("line"), "")

    @property
    def place(self) -> str:
        """ "Leeds, GB", as far as Microsoft says."""
        return ", ".join(v for v in (self.row.get("city"), self.row.get("country")) if isinstance(v, str) and v)

    @property
    def holder(self) -> str:
        """Who or what has it: a person's sign-in name, an auto attendant's or call queue's account name."""
        if self.user is None:
            return ""
        name, upn = self.user.get("displayName"), self.user.get("userPrincipalName")
        return (upn or name or "") if self.row.get("use") == PERSON else (name or upn or "")

    def unused(self) -> str:
        """Why nobody is using it, or "" when somebody is or it isn't known. An auto attendant's or call queue's
        account is always blocked from signing in, so that says nothing about its number."""
        use = self.row.get("use")
        if use == NOBODY:
            return "Not assigned to anyone"
        if use != PERSON or not self.users_known or not self.row.get("target"):
            return ""
        if self.user is None:
            return "Its user's account no longer exists"
        if self.user.get("accountEnabled") is False:
            return "Its user's account is blocked"
        return ""


def status(snap: TenantSnapshot) -> dict | None:
    """What the last collection read: ``state`` and whether it was cut. None when never collected."""
    rows = snap.objects(COLLECTOR, "phone_numbers_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def numbers(snap: TenantSnapshot) -> list[Number]:
    """Every phone number, by number, with the account it's assigned to."""
    users = snap.objects("users", "user")
    people = {u["_id"].lower(): u for u in users or [] if isinstance(u.get("_id"), str)}
    out = []
    for r in snap.objects(COLLECTOR, "phone_number") or []:
        target = r.get("target")
        user = people.get(target.lower()) if isinstance(target, str) else None
        out.append(Number(r["_id"], r, user, bool(people)))
    return sorted(out, key=lambda n: (str(n.number or ""), n.id))


# -- Calling Plan licences ----------------------------------------------------------------------------

_PLAN = "MCOPSTN"  # Microsoft's Calling Plan service plans: MCOPSTN1 (domestic), MCOPSTN2 (international), ...
_NOT_PLANS = ("MCOPSTNC", "MCOPSTNPP")  # Communications Credits: a balance to spend, not a plan with a number


def calling_plan(sku: dict) -> bool:
    """Whether a subscribed licence includes a Calling Plan, on its own or in a bundle."""
    plans = sku.get("servicePlans")
    names = [p.get("servicePlanName") for p in plans if isinstance(p, dict)] if isinstance(plans, list) else []
    return any(
        isinstance(n, str) and n.startswith(_PLAN) and not n.startswith(_NOT_PLANS)
        for n in (*names, sku.get("skuPartNumber"))
    )


def without_a_number(snap: TenantSnapshot, held: list[Number]) -> list[tuple[dict, dict]] | None:
    """(account, licence) for everyone whose Calling Plan licence has no number behind it, or None when Users or the
    licences haven't been collected."""
    users, skus = snap.objects("users", "user"), snap.objects("tenant_profile", "subscribed_sku")
    if users is None or skus is None:
        return None
    plans = {s.get("skuId"): s for s in skus if calling_plan(s)}
    have = {str(n.row["target"]).lower() for n in held if n.row.get("target")}
    out = []
    for u in users:
        if u["_id"].lower() in have or not isinstance(u.get("skuIds"), list):
            continue
        out += [(u, plans[i]) for i in dict.fromkeys(u["skuIds"]) if i in plans]
    return sorted(out, key=lambda pair: (str(pair[0].get("userPrincipalName") or "").lower(), pair[0]["_id"]))
