"""Teams phone numbers and calls for the demo clients, for ``demo_data.py``: a client with Calling Plans, one whose
phone company connects the numbers and one with its own phone system. Every number is from the ranges Ofcom, Arcep and
the North American plan keep for fiction."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from tests import phonedata

CALLING_PLAN = "MCOPSTN1"
# Who provides the numbers, how they start, where they are, how many staff have one, and how many are spare.
CLIENTS = {
    "Northwind Traders": dict(kind="operatorConnect", start="+4420794600", city="London", staff=9, spare=2),
    "Fabrikam Dental Group": dict(kind="callingPlan", start="+4416149600", city="Manchester", staff=14, spare=4),
    "Contoso Legal LLP": dict(kind="directRouting", start="+4412149600", city="Birmingham", staff=7, spare=1),
}
OPERATOR = "Example Telecom"
OUTSIDE = [f"+441632960{n}" for n in range(500, 540)]
ABROAD = [  # country, number, a minute's price
    ("France", "+33199001234", 0.09),
    ("United States", "+12125550147", 0.04),
    ("Australia", "+61255501234", 0.21),
]
SHARED_LINES = (("Reception", 6), ("Bookings", 4))  # what an auto attendant and a queue answer, and calls a day


def _client(t: dict) -> dict | None:
    """Its numbers: the public demo's clients (``demo_world.py``) bring their own, with who holds one."""
    return t.get("phones") or CLIENTS.get(t["name"])


def _number(client: dict, n: int, use="unassigned", target=None) -> dict:
    number = f"{client['start']}{n:02d}"
    # Every seventh was missed when the office's address was put on them, and one is still coming from the old provider.
    address = None if n % 7 == 0 else "4040949c-2424-469c-a9bc-563a5e5964f3"
    menu = use == "voiceApplicationAssigned" or n == 61
    return phonedata.number(
        f"tn-{number[1:]}",
        number,
        use,
        target,
        kind=client["kind"],
        city=client["city"],
        locationId=address,
        portInStatus="firmOrderCommitmentAccepted" if n == 60 else None,
        capabilities=["voiceApplicationAssignment" if menu else "userAssignment"],
    )


def holders(t: dict, everyone: list[dict]) -> list[dict]:
    """The staff with a number, and somebody who has kept one since their account was blocked."""
    client = _client(t)
    if client is None:
        return []
    if "holders" in client:
        return [u for u in everyone if u["id"] in client["holders"]]
    licensed = [u for u in everyone if u["userType"] == "Member" and u.get("assignedLicenses")]
    blocked = [u for u in licensed if u.get("accountEnabled") is False][:1]
    working = [u for u in licensed if u.get("accountEnabled") is not False][1::2]
    return (blocked + working)[: client["staff"]]


def plan_holders(t: dict, everyone: list[dict]) -> list[dict]:
    """The staff with a Calling Plan licence: those with a number, and two who never got one."""
    client = _client(t)
    if client is None or client["kind"] != "callingPlan":
        return []
    have = holders(t, everyone)
    ids = {u["id"] for u in have}
    others = [
        u
        for u in everyone
        if u["userType"] == "Member"
        and u.get("assignedLicenses")
        and u.get("accountEnabled") is not False
        and u["id"] not in ids
    ]
    return have + others[:2]


def numbers(t: dict, everyone: list[dict]) -> list[dict]:
    client, people = _client(t), holders(t, everyone)
    if client is None:
        return []
    lines = [_number(client, n, "userAssigned", u["id"]) for n, u in enumerate(people, 10)]
    lines += [_number(client, n, "voiceApplicationAssigned", f"line-{n}") for n in range(len(SHARED_LINES))]
    return lines + [_number(client, n) for n in range(60, 60 + client["spare"])]


def calls(t: dict, everyone: list[dict], now: datetime, days: int = 100) -> dict:
    """What ``tests.seed.mock_phone_calls`` answers with: the working days' calls since ``days`` ago."""
    client = _client(t)
    if client is None:
        return {"calls": [], "direct": []}
    direct = client["kind"] == "directRouting"
    rng = random.Random(t["name"] + "calls")  # noqa: S311 (demo data, not security)
    # The last two people never use theirs, and neither does whoever left.
    people = [(n, u) for n, u in enumerate(holders(t, everyone), 10) if u.get("accountEnabled") is not False][:-2]
    rows = []

    def add(day: datetime, u: dict | None, ours: str, out: bool, kind: str) -> None:
        country, theirs, price = None, rng.choice(OUTSIDE), 0.0
        if out and not direct and rng.random() < 0.07:
            country, theirs, price = rng.choice(ABROAD)
        seconds = rng.choice((0, 25, 70, 140, 260, 480, 900))
        when = day.replace(hour=rng.randint(8, 17), minute=rng.randint(0, 59), second=0, microsecond=0)
        if when > now:
            return
        extra = {
            "caller": ours if out else theirs,
            "callee": theirs if out else ours,
            "seconds": seconds,
        }
        if u:
            extra |= {
                "userId": u["id"],
                "userPrincipalName": u["userPrincipalName"],
                "userDisplayName": u["displayName"],
            }
        make = phonedata.direct_call if direct else phonedata.call
        if not direct:
            # An operator sends its own bill, so Microsoft lists its calls without a charge.
            charge = 0.0 if client["kind"] == "operatorConnect" else price * -(-seconds // 60)
            extra["charge"] = round(charge, 4)
            extra["connectionCharge"] = 0.0
            if country:
                extra |= {"destinationContext": "International", "destinationName": country}
            if client["kind"] == "operatorConnect":
                extra["operator"] = OPERATOR
        way = "out" if out else "in"
        rows.append(make(f"call-{len(rows)}", f"{when:%Y-%m-%dT%H:%M:%SZ}", f"{kind}_{way}", None, **extra))

    person, line = ("dr", "dr") if direct else ("user", "ucap")
    for back in range(days, -1, -1):
        day = now - timedelta(days=back)
        if day.weekday() > 4:
            continue
        for n, u in people:
            for _ in range(rng.randint(0, 3 if n % 3 else 7)):
                add(day, u, f"{client['start']}{n:02d}", rng.random() < 0.6, person)
        for n, (_, most) in enumerate(SHARED_LINES):
            for _ in range(rng.randint(1, most)):
                add(day, None, f"{client['start']}{n:02d}", False, line)
        if client["kind"] == "callingPlan" and day.day % 6 == 0:  # an old number people still ring
            add(day, None, f"{client['start']}60", False, "unassigned")
    return {"calls": [] if direct else rows, "direct": rows if direct else []}
