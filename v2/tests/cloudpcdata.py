"""Windows 365 Cloud PCs (the 2.8 permission batch), with dates relative to now: one in use, one nobody has signed in
to for months, a blocked leaver's, one that never had a sign-in, a shared Frontline one, one that failed and one in
its grace period. ``u1``, ``u2`` and the rest are the people in ``tests.test_collectors.USERS``."""

from __future__ import annotations

from tests.devicedata import days_ago

GRAPH = "https://graph.microsoft.com"
URL = f"{GRAPH}/beta/deviceManagement/virtualEndpoint/cloudPCs"
V1_URL = f"{GRAPH}/v1.0/deviceManagement/virtualEndpoint/cloudPCs"
BETA_ONLY = ("status", "productType", "provisionedDateTime", "lastLoginResult", "lastLogoffDateTime")


def cloud_pc(
    id_,
    name,
    user,
    plan="Cloud PC Enterprise 2vCPU/8GB/128GB",
    *,
    status="provisioned",
    used=None,
    signed_out=None,
    product="enterprise",
    kind="dedicated",
    set_up=200,
    grace=None,
) -> dict:
    """``used`` and ``signed_out`` are days since the last sign-in and sign-out; ``grace`` days until it's removed."""
    return {
        "id": id_,
        "displayName": name,
        "userPrincipalName": user,
        "servicePlanName": plan,
        "provisioningPolicyName": "Standard Cloud PCs",
        "provisioningType": kind,
        "imageDisplayName": "Windows 11 Enterprise + Microsoft 365 Apps 25H2",
        "managedDeviceName": f"CPC-{id_.upper()}",
        "gracePeriodEndDateTime": days_ago(-grace) if grace is not None else None,
        "status": status,
        "productType": product,
        "provisionedDateTime": days_ago(set_up),
        "lastLoginResult": {"time": days_ago(used)} if used is not None else None,
        "lastLogoffDateTime": days_ago(signed_out) if signed_out is not None else None,
    }


CLOUD_PCS = [
    cloud_pc("cpc-ann", "Ann's Cloud PC", "ann@x.com", used=1, signed_out=1),
    cloud_pc("cpc-idle", "Finance archive PC", "ann@x.com", used=120, signed_out=119),
    cloud_pc("cpc-gone", "Old starter PC", "nobody@x.com", used=3),
    cloud_pc("cpc-new", "Spare Cloud PC", "ann@x.com", "Cloud PC Enterprise 4vCPU/16GB/256GB", set_up=60),
    cloud_pc(
        "cpc-shift",
        "Shift desk 1",
        None,
        "Cloud PC Frontline 2vCPU/4GB/64GB",
        used=45,
        product="frontline",
        kind="sharedByUser",
    ),
    cloud_pc("cpc-failed", "Broken Cloud PC", "ann@x.com", status="failed", used=2),
    cloud_pc("cpc-grace", "Leaver's Cloud PC", "bob@x.com", status="inGracePeriod", used=5, grace=4),
]

LICENCE = {
    "skuId": "sku-cpc",
    "skuPartNumber": "CPC_E_2C_8GB_128GB",
    "appliesTo": "User",
    "capabilityStatus": "Enabled",
    "prepaidUnits": {"enabled": 6, "warning": 0, "suspended": 0},
    "consumedUnits": 5,
    "servicePlans": [],
}
