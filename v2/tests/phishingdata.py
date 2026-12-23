"""Attack simulation training (the 2.8 permission batch), with dates relative to now: three simulations of the last
year with everyone's results, one older than that and a draft, the repeat offenders and the training people were
given. The people are ``STAFF``, made for this, and Bob from ``tests.test_collectors.USERS``, who has left."""

from __future__ import annotations

from tests.devicedata import days_ago

GRAPH = "https://graph.microsoft.com/v1.0"
SIMULATIONS_URL = f"{GRAPH}/security/attackSimulation/simulations"
REPEAT_URL = f"{GRAPH}/reports/security/getAttackSimulationRepeatOffenders"
TRAINING_URL = f"{GRAPH}/reports/security/getAttackSimulationTrainingUserCoverage"

# Defender for Office 365 Plan 2, for a tenant that has Attack simulation training.
LICENCE = {
    "skuId": "sku-mdo2",
    "skuPartNumber": "THREAT_INTELLIGENCE",
    "appliesTo": "User",
    "capabilityStatus": "Enabled",
    "prepaidUnits": {"enabled": 10},
    "consumedUnits": 5,
    "servicePlans": [{"servicePlanName": "THREAT_INTELLIGENCE", "provisioningStatus": "Success"}],
}


def results_url(simulation: str) -> str:
    return f"{SIMULATIONS_URL}/{simulation}/report/simulationUsers"


def staff(id_: str, name: str) -> dict:
    return {
        "id": id_,
        "displayName": name,
        "userPrincipalName": f"{name.split()[0].lower()}@x.com",
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [{"skuId": "sku-bp"}],
        "licenseAssignmentStates": [],
        "usageLocation": "GB",
    }


STAFF = [staff("p1", "Priya Shah"), staff("p2", "Quentin Day"), staff("p3", "Rosa Lind"), staff("p4", "Sam Ortiz")]


def who(id_: str, email: str, name: str) -> dict:
    return {"userId": id_, "displayName": name, "email": email}


def _who(user: dict) -> dict:
    return who(user["id"], user["userPrincipalName"], user["displayName"])


PRIYA, QUENTIN, ROSA, SAM = (_who(u) for u in STAFF)
BOB = who("u2", "bob@x.com", "Bob")


def simulation(id_, name, ago, *, status="succeeded", technique="credentialHarvesting", automated=False) -> dict:
    return {
        "id": id_,
        "displayName": name,
        "attackTechnique": technique,
        "status": status,
        "launchDateTime": days_ago(ago) if ago is not None else None,
        "completionDateTime": days_ago(ago - 7) if status == "succeeded" else None,
        "isAutomated": automated,
        "payloadDeliveryPlatform": "email",
    }


def result(user: dict, *, clicked=False, fell=None, reported=None, assigned=0, completed=0) -> dict:
    """``fell`` and ``reported`` are the days since. The click carries an address and a browser, never stored."""
    events = [{"eventName": "SuccessfullyDeliveredEmail"}]
    if clicked:
        events.append({"eventName": "EmailLinkClicked", "ipAddress": "203.0.113.9", "browser": "Edge"})
    return {
        "isCompromised": fell is not None,
        "compromisedDateTime": days_ago(fell) if fell is not None else None,
        "reportedPhishDateTime": days_ago(reported) if reported is not None else None,
        "assignedTrainingsCount": assigned,
        "completedTrainingsCount": completed,
        "inProgressTrainingsCount": 0,
        "simulationUser": user,
        "simulationEvents": events,
        "trainingEvents": [],
    }


SIMULATIONS = [
    simulation("s1", "Parcel delivery", 200),
    simulation("s2", "Shared invoice", 100, technique="linkInAttachment"),
    simulation("s3", "Password expiring", 3, status="running", automated=True),
    simulation("s-old", "Two years ago", 700),
    simulation("s-draft", "Not sent yet", None, status="draft"),
]
RESULTS = {
    "s1": [
        result(PRIYA, clicked=True, fell=199, assigned=1),
        result(QUENTIN, reported=200),
        result(ROSA, clicked=True),
        result(SAM),
        result(BOB, clicked=True, fell=198, assigned=1),
    ],
    "s2": [
        result(PRIYA, clicked=True, fell=99, assigned=1),
        result(QUENTIN, clicked=True, fell=98, assigned=1, completed=1),
        result(ROSA, reported=100),
        result(SAM, reported=99),
    ],
    "s3": [result(PRIYA), result(QUENTIN), result(ROSA, reported=3), result(SAM, clicked=True, fell=2, assigned=1)],
}


def training(user: dict, *given) -> dict:
    """``given`` are (name, status, days since it was assigned, days since it was finished)."""
    return {
        "attackSimulationUser": user,
        "userTrainings": [
            {
                "displayName": name,
                "trainingStatus": status,
                "assignedDateTime": days_ago(assigned),
                "completionDateTime": days_ago(done) if done is not None else None,
            }
            for name, status, assigned, done in given
        ],
    }


REPEAT = [
    {"repeatOffenceCount": 4, "attackSimulationUser": PRIYA},
    {"repeatOffenceCount": 2, "attackSimulationUser": BOB},
]
TRAINING = [
    training(PRIYA, ("Phishing basics", "completed", 199, 190), ("Attachments", "overdue", 99, None)),
    training(QUENTIN, ("Attachments", "completed", 98, 90)),
    training(SAM, ("Passwords", "assigned", 2, None)),
    training(BOB, ("Phishing basics", "assigned", 198, None)),
]
