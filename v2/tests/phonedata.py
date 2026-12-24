"""Teams phone numbers (the 2.10 permission batch): one a person uses, a blocked and a deleted account's, a spare, an
auto attendant's, a conference bridge's, one Microsoft failed to assign and one whose use it doesn't say. The numbers
are from the ranges Ofcom and the North American Numbering Plan keep for fiction. ``u1`` and ``u2`` are the people in
``tests.test_collectors.USERS``.

The calls are two of Ann's this month and more last month, one to a customer abroad, one Bob took, one nobody did, calls
on the desk's number and a call to a number assigned to nobody. ``OUTSIDE`` is who was on the other end: none of it may
be found anywhere afterwards."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from officesentry.phone_calls import month_back

URL = "https://graph.microsoft.com/v1.0/admin/teams/telephoneNumberManagement/numberAssignments"


def number(id_, telephone, use="unassigned", target=None, *, kind="callingPlan", state="activated", **extra) -> dict:
    return {
        "id": id_,
        "telephoneNumber": telephone,
        "operatorId": "83d289bc-a4d3-41e6-8a3f-cff260a3f091",
        "numberType": kind,
        "activationState": state,
        "capabilities": ["userAssignment"],
        "locationId": None,
        "assignmentTargetId": target,
        "assignmentCategory": "primary",
        "portInStatus": None,
        "assignmentStatus": use,
        "isoCountryCode": "GB",
        "city": "Leeds",
        "numberSource": "online",
        **extra,
    }


NUMBERS = [
    number("n-ann", "+441632960123", "userAssigned", "u1"),
    number("n-bob", "+441632960456", "userAssigned", "U2"),
    number("n-gone", "+441632960789", "userAssigned", "left-long-ago", kind="operatorConnect"),
    number("n-spare", "+441632960200"),
    number("n-desk", "+441632960300", "voiceApplicationAssigned", "u2", kind="directRouting", city=None),
    number("n-conf", "+12025550147", "conferenceAssigned", "bridge", isoCountryCode="US", city="Washington"),
    number("n-stuck", "+441632960400", "userAssigned", "u1", state="assignmentFailed", assignmentCategory="private"),
    number("n-odd", "+35312020555", "internalError", kind="internalError", isoCountryCode="IE", city="Dublin"),
]
FULL = [n["telephoneNumber"] for n in NUMBERS]

CALLING_PLAN = {
    "skuId": "sku-plan",
    "skuPartNumber": "MCOPSTN1",
    "appliesTo": "User",
    "capabilityStatus": "Enabled",
    "prepaidUnits": {"enabled": 5, "warning": 0, "suspended": 0},
    "consumedUnits": 2,
    "servicePlans": [{"servicePlanName": "MCOPSTN1", "provisioningStatus": "Success"}],
}


# -- Calls ------------------------------------------------------------------------------------------------

CALLS_URL = re.compile(r"https://graph\.microsoft\.com/v1\.0/communications/callRecords/get(Pstn|DirectRouting)Calls")
ASKED = re.compile(r"/(get\w+Calls)\(fromDateTime=([\d-]+),toDateTime=([\d-]+)\)")
ANN, DESK, SPARE = "+441632960123", "+441632960300", "+441632960200"
CUSTOMER, ABROAD, CALLER = "+441632960901", "+33199009902", "+441632960903"
TRUNK, SERVER = "sbc1.phone-system.example", "203.0.113.77"
OUTSIDE = [CUSTOMER[1:], ABROAD[1:], CALLER[1:], TRUNK, SERVER]


def this_month() -> str:
    return f"{datetime.now(UTC):%Y-%m}"


def last_month() -> str:
    return month_back(this_month(), 1)


def call(
    id_, started, call_type="user_out", user="u1", *, caller=ANN, callee=CUSTOMER, seconds=120, charge=0.0, **extra
):
    """A row of ``getPstnCalls``, as Microsoft documents it. ``started`` is a day or a time."""
    people = {"u1": ("Ann", "ann@x.com"), "u2": ("Bob", "bob@x.com"), None: (None, None)}
    name, upn = people.get(user, ("Gone Person", "gone@x.com"))
    started = started if "T" in started else f"{started}T10:11:12Z"
    return {
        "id": id_,
        "callId": f"{id_}_112562680@{SERVER}",
        "userId": user,
        "userPrincipalName": upn,
        "userDisplayName": name,
        "startDateTime": started,
        "endDateTime": started,
        "duration": seconds,
        "charge": charge,
        "callType": call_type,
        "currency": "GBP",
        "calleeNumber": callee,
        "usageCountryCode": "GB",
        "tenantCountryCode": "GB",
        "connectionCharge": 0.5,
        "callerNumber": caller,
        "destinationContext": "Domestic",
        "destinationName": "United Kingdom",
        "conferenceId": None,
        "licenseCapability": "MCOPSTN1",
        "inventoryType": "Subscriber",
        "operator": "Microsoft",
        "callDurationSource": "microsoft",
        **extra,
    }


def direct_call(id_, started, call_type="dr_out", user=None, *, caller=DESK, callee=CUSTOMER, seconds=300, **extra):
    """A row of ``getDirectRoutingCalls``."""
    row = call(id_, started, call_type, user, caller=caller, callee=callee, seconds=seconds)
    kept = ("id", "userId", "userPrincipalName", "userDisplayName", "startDateTime", "endDateTime", "duration")
    return {
        **{k: row[k] for k in (*kept, "callType", "callerNumber", "calleeNumber")},
        "correlationId": row["callId"],
        "successfulCall": seconds > 0,
        "trunkFullyQualifiedDomainName": TRUNK,
        "mediaPathLocation": "UKSO",
        **extra,
    }


ABROAD_TO = {"destinationContext": "International", "destinationName": "France"}


def calls() -> list[dict]:
    this, last = this_month(), last_month()
    return [
        call("c1", f"{this}-01", charge=0.25),
        call("c2", f"{this}-01", callee=ABROAD, seconds=600, charge=3.0, **ABROAD_TO),
        call("c3", f"{last}-05", seconds=1200),
        call("c4", f"{last}-06", callee=ABROAD, seconds=1800, charge=9.5, **ABROAD_TO),
        call("c5", f"{last}-07", "user_in", "u2", caller=CALLER, callee="+441632960456", seconds=60),
        call("c6", f"{last}-08", "unassigned_in", None, caller=CALLER, callee=SPARE, seconds=15),
        call("c7", f"{last}-09", "ucap_in", None, caller=CALLER, callee="+12025550147", seconds=90),
        call("c8", f"{last}-09", seconds=60, operator="Example Telecom", callee=CUSTOMER),
    ]


def direct_calls() -> list[dict]:
    last = last_month()
    return [
        direct_call("d1", f"{last}-10"),
        direct_call("d2", f"{last}-11", "dr_in", caller=CALLER, callee=DESK, seconds=60),
        direct_call("d3", f"{last}-12", seconds=0),  # nobody answered
    ]
