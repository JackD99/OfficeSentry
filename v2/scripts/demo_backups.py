"""The backup products of the three demo clients (``demo_data.py``): Fabrikam's works, Contoso's went quiet, and
Northwind has none. ``demo_world.py`` gives the public demo's clients theirs."""

from __future__ import annotations

from tests import graphdata

# Those Office Sentry recognises, by the app they sign in with everywhere (officesentry/known_apps.py): ID and maker.
APPS = {
    "Barracuda Cloud-to-Cloud Backup": ("bea75f7a-2505-46e8-9bf6-d3f7da9c9da7", "Barracuda Networks"),
    "AvePoint Cloud Backup for Microsoft 365": ("4d69a8e1-9c38-4b33-b76f-9d59b5ae051b", "AvePoint"),
}
BARRACUDA, AVEPOINT = APPS
CLIENTS = {"fabrikam": (BARRACUDA, 0), "contoso": (AVEPOINT, 33)}  # by base: the product, days since it signed in


def connect(swaps: dict, base: str) -> None:
    """Add the client's backup product to what ``demo_data.collect`` swaps into the fixtures."""
    if base not in CLIENTS:
        return
    name, days = CLIENTS[base]
    app_id, maker = APPS[name]
    ours = swaps.setdefault(graphdata, {})
    ours["SERVICE_PRINCIPALS"] = [
        *ours.get("SERVICE_PRINCIPALS", graphdata.SERVICE_PRINCIPALS),
        {
            "id": "sp-backup",
            "appId": app_id,
            "displayName": name,
            "appOwnerOrganizationId": "org-sp-backup",
            "verifiedPublisher": {"displayName": maker},
            "servicePrincipalType": "Application",
            "accountEnabled": True,
            "passwordCredentials": [],
            "keyCredentials": [],
        },
    ]
    ours["APP_SIGN_INS"] = [
        *ours.get("APP_SIGN_INS", graphdata.APP_SIGN_INS),
        graphdata._activity(app_id, applicationAuthenticationClient=days),
    ]
