"""Teams phone numbers (the 2.10 permission batch): one a person uses, a blocked and a deleted account's, a spare, an
auto attendant's, a conference bridge's, one Microsoft failed to assign and one whose use it doesn't say. The numbers
are from the ranges Ofcom and the North American Numbering Plan keep for fiction. ``u1`` and ``u2`` are the people in
``tests.test_collectors.USERS``."""

from __future__ import annotations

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
