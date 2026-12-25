"""What figures that have been given another name are still called where a name is kept.

One name means one number: ``tests/test_public_demo_data.py`` builds the demo clients' pages and fails when a name says
two. A figure that shared its name with another is called something else on the page, but addresses and the
API go on using the name it had: the graph a bookmark opens (``?graph=``) and a column's key in the API, which promises
its names for all of 2.x. Its history needs nothing, because it's kept by its metric's key and never by its name.
"""

from __future__ import annotations

# Report -> {what the figure is called now: what it was called}
FIGURES: dict[str, dict[str, str]] = {
    "admin-activity": {"Changes to review in 30 days": "Changes to review"},
    "agents": {"New agents in 30 days": "New in 30 days"},
    "cloud-pcs": {"Unused Cloud PCs": "Nobody uses", "Unused Cloud PC cost / month": "Unused cost / month"},
    "conditional-access": {"No policy requires MFA": "MFA not required"},
    "copilot": {
        "People with Copilot": "Copilot licences",
        "Unused Copilot licences": "Unused licences",
        "Unused Copilot cost / month": "Unused cost / month",
    },
    "copilot-ready": {"People with Copilot": "Copilot licences"},
    "distribution-lists": {"Lists without an owner": "Without an owner"},
    "domains": {"Domains checked": "Domains"},
    "groups": {"Teams and groups without an owner": "Without an owner"},
    "intune-admins": {"Intune admins without MFA": "Without MFA"},
    "laptop-protection": {"Computers needing attention": "Need attention"},
    "licence-changes": {
        "Change in licences bought": "Licences bought",
        "Change in monthly cost": "Monthly cost",
    },
    "mail-flow": {"Messages that failed": "Failed"},
    "onedrive": {"OneDrive storage used": "Storage used"},
    "phone-numbers": {"Unused phone numbers": "Nobody uses"},
    "risk-detections": {"Detections still open": "Still open"},
    "risky-users": {"Risky users recently resolved": "Recently resolved"},
    "security-alerts": {
        "Open security incidents": "Open incidents",
        "Alerts recently resolved": "Recently resolved",
    },
    "service-health": {"Open service incidents": "Open incidents"},
    "sharepoint": {"SharePoint storage used": "Storage used"},
    "sharepoint-storage": {"Storage limit used": "Storage used"},
    "sign-ins": {"Sign-ins without MFA": "Without MFA"},
    "usage": {
        "Using email": "Email",
        "Using OneDrive": "OneDrive",
        "Using SharePoint": "SharePoint",
        "Using Teams": "Teams",
    },
}


def kept_as(report: str, label: str) -> str:
    """The name a report's figure has in addresses and the API, whatever the page calls it."""
    return FIGURES.get(report, {}).get(label, label)
