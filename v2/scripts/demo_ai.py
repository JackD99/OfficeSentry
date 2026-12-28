"""The AI tools people at the demo clients have connected or installed. Each app's ID is the real one, since that's how
Office Sentry knows it (``officesentry/known_apps.py``); who has it and what they agreed to are made up."""

from __future__ import annotations

import zlib

from officesentry import ai_tools, known_apps, store
from officesentry.snapshot import TenantSnapshot
from scripts.demo_admin_routes import _plus
from tests import graphdata, trustdata

# (tool, what people agreed to, whether an admin agreed for everyone, days since anyone used it, how many people in 100)
CONNECTED = (
    ("ChatGPT", "openid profile offline_access User.Read Files.Read.All Sites.Read.All", False, 0, 14),
    ("Otter.ai", "openid email offline_access User.Read Calendars.Read OnlineMeetings.Read", False, 3, 6),
    ("Claude", "openid profile offline_access User.Read Mail.Read Files.Read.All Calendars.Read", True, 1, 0),
    ("Read AI", "openid email profile User.Read", False, 12, 4),
    ("Fireflies.ai", "openid offline_access User.Read Calendars.Read Mail.Send", False, 96, 2),
)
INSTALLED = (("ChatGPT", "1.2025.329", "OpenAI", 10), ("Claude", "1.0.1405", "Anthropic, PBC", 7))
OLLAMA = ("Ollama version 0.13.0", "0.13.0", "Ollama", 1)


def _some(name: str, things: list, share: int) -> list:
    """About ``share`` in 100 of them, at least one, and the same ones every time."""
    ordered = sorted(things, key=lambda t: zlib.crc32(f"{name} {t['id']}".encode()))
    return ordered[: max(1, round(len(things) * share / 100))]


def add(swaps: dict, client: str, people: list[dict], devices: list[dict], tools: int) -> dict:
    """The first ``tools`` of them at a client: its apps and consents go in ``swaps``, and what its devices have is
    what ``tests.seed.seed_tenant`` takes."""
    apps, grants, used = [], [], []
    for name, scopes, everyone, days, share in CONNECTED[:tools]:
        app = next(a for a in known_apps.APPS if a.name == name and a.kind == known_apps.AI)
        sid = f"ai-{app.app_id[:8]}"
        apps.append(
            {
                "id": sid,
                "appId": app.app_id,
                "displayName": name,
                "appOwnerOrganizationId": f"org-{sid}",
                "publisherName": app.maker,
                "verifiedPublisher": {"displayName": app.maker},
                "servicePrincipalType": "Application",
                "accountEnabled": True,
                "appRoleAssignmentRequired": False,
                "passwordCredentials": [],
                "keyCredentials": [],
            }
        )
        for who in [None] if everyone else _some(f"{client} {name}", people, share):
            kind = {"consentType": "Principal", "principalId": who["id"]} if who else {"consentType": "AllPrincipals"}
            where = {"clientId": sid, "resourceId": "sp-graph", "scope": scopes}
            grants.append({"id": f"{sid}-{who['id'] if who else 'all'}", **where, **kind})
        used.append(graphdata._activity(app.app_id, delegatedClient=days))
    _plus(swaps, graphdata, "SERVICE_PRINCIPALS", apps)
    _plus(swaps, graphdata, "DELEGATED_GRANTS", grants)
    _plus(swaps, graphdata, "APP_SIGN_INS", used)
    computers = [d for d in devices if d["operatingSystem"] in ("Windows", "macOS")]
    rows, on = [], {}
    for n, (name, version, maker, share) in enumerate((*INSTALLED, OLLAMA)[:tools] if computers else ()):
        found = _some(f"{client} {name} installed", computers, share)
        rows.append(trustdata._app(f"ai-app{n}", name, version, len(found), maker))
        fields = ("id", "deviceName", "userPrincipalName", "managedDeviceOwnerType")
        on[f"ai-app{n}"] = [{k: d.get(k) for k in fields} for d in found]
    return {"detected_apps": rows, "on_devices": on}


def allow(db, tenant_id: int, name: str, user: str) -> None:
    """Mark one as allowed, as an engineer would on the report."""
    for tool in ai_tools.tools(TenantSnapshot(db, store.get_tenant(db, tenant_id))):
        if tool.name == name:
            ai_tools.allow(db, tenant_id, tool, user)
