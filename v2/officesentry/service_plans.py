"""Plain names for the services inside a licence, for the reports on services switched off for somebody.

Microsoft gives a service plan's part name (``PROJECTWORKMANAGEMENT``). Its published list, "Product names and service
plan identifiers for licensing", has a name for each, but one for every edition and some that are years old, so the
ones in the plans businesses buy are written here as people know them now. Anything else shows its part name.
"""

from __future__ import annotations

import re

# The first that fits the whole part name, whatever its case.
_NAMES = tuple(
    (re.compile(pattern, re.IGNORECASE), name)
    for pattern, name in (
        (r"EXCHANGE_S_ARCHIVE.*", "Email archive"),
        (r"EXCHANGE_S_FOUNDATION", "Exchange foundation"),
        (r"EXCHANGE_S_(DESKLESS|STANDARD|ENTERPRISE).*", "Email (Exchange Online)"),
        (r"EXCHANGE_ANALYTICS|MYANALYTICS_P2|INSIGHTS_BY_MYANALYTICS|MICROSOFT_MYANALYTICS_FULL", "Viva Insights"),
        (r"SHAREPOINT(DESKLESS|STANDARD|ENTERPRISE).*", "SharePoint and OneDrive"),
        (r"ONEDRIVE.*", "OneDrive"),
        (r"SHAREPOINTWAC.*", "Office for the web"),
        (r"TEAMS1", "Teams"),
        (r"MCO(IMP|STANDARD)", "Skype for Business"),
        (r"MCOEV.*", "Teams Phone"),
        (r"MCOMEETADV.*", "Audio Conferencing"),
        (r"MICROSOFT_TEAMS_EVENTS", "Teams events"),
        (r"MESH_AVATARS.*", "Teams avatars"),
        (r"MESH_IMMERSIVE.*", "Teams immersive spaces"),
        (r"OFFICESUBSCRIPTION.*|OFFICE_BUSINESS", "Office desktop apps"),
        (r"OFFICEMOBILE_SUBSCRIPTION", "Office phone apps"),
        (r"OFFICE_SHARED_COMPUTER_ACTIVATION", "Office on shared computers"),
        (r"YAMMER.*|VIVAENGAGE_CORE", "Viva Engage"),
        (r"VIVA_LEARNING.*", "Viva Learning"),
        (r"PROJECTWORKMANAGEMENT.*", "Planner"),
        (r"PROJECT_O365_.*", "Project for the web (view)"),
        (r"BPOS_S_TODO.*", "To Do"),
        (r"BPOS_S_DLPADDON|COMMUNICATIONS_DLP|MICROSOFTENDPOINTDLP", "Data loss prevention"),
        (r"FORMS_PLAN.*", "Forms"),
        (r"STREAM_O365.*", "Stream"),
        (r"WHITEBOARD.*", "Whiteboard"),
        (r"SWAY", "Sway"),
        (r"MICROSOFTBOOKINGS", "Bookings"),
        (r"MICROSOFT_LOOP", "Loop"),
        (r"CLIPCHAMP", "Clipchamp"),
        (r"KAIZALA.*", "Kaizala"),
        (r"DESKLESS", "Shifts"),
        (r"NUCLEUS", "Offline sync for web apps"),
        (r"MICROSOFT_SEARCH|GRAPH_CONNECTORS_SEARCH_INDEX", "Microsoft Search"),
        (r"BING_CHAT_ENTERPRISE", "Copilot Chat data protection"),
        (r"M365_COPILOT_APPS", "Copilot in the Office apps"),
        (r"M365_COPILOT_BUSINESS_CHAT", "Copilot Chat on work data"),
        (r"M365_COPILOT_TEAMS", "Copilot in Teams"),
        (r"M365_COPILOT_INTELLIGENT_SEARCH", "Copilot search"),
        (r"M365_COPILOT_CONNECTORS|GRAPH_CONNECTORS_COPILOT", "Copilot connectors"),
        (r"FLOW_O365.*", "Power Automate"),
        (r"POWERAPPS_O365.*", "Power Apps"),
        (r"POWER_VIRTUAL_AGENTS_O365.*", "Copilot Studio in Teams"),
        (r"(DYN365_)?CDS_O365.*", "Dataverse"),
        (r"BI_AZURE_P2", "Power BI Pro"),
        (r"EXCEL_PREMIUM", "Excel advanced analytics"),
        (r"AAD_PREMIUM_P2", "Entra ID P2"),
        (r"AAD_PREMIUM", "Entra ID P1"),
        (r"MFA_PREMIUM", "Multi-factor authentication"),
        (r"INTUNE_O365", "Basic mobile device management"),
        (r"INTUNE_(A|SMBIZ)", "Intune"),
        (r"WINDOWS_AUTOPATCH|WINDOWSUPDATEFORBUSINESS.*", "Windows Autopatch"),
        (r"WIN10_.*|WINBIZ", "Windows"),
        (r"UNIVERSAL_PRINT.*", "Universal Print"),
        (r"MDE_(LITE|SMB)|WINDEFATP", "Defender for Endpoint"),
        (r"ATP_ENTERPRISE|THREAT_INTELLIGENCE", "Defender for Office 365"),
        (r"ATA", "Defender for Identity"),
        (r"ADALLOM.*", "Defender for Cloud Apps"),
        (r"MTP", "Defender portal"),
        (r"SAFEDOCS", "Safe Documents"),
        (r"RMS_S_.*|PREMIUM_ENCRYPTION", "Email and file encryption"),
        (r"MIP_S_.*", "Sensitivity labels"),
        (r"EQUIVIO_ANALYTICS|PURVIEW_DISCOVERY", "eDiscovery"),
        (r"INFO_GOVERNANCE|RECORDS_MANAGEMENT", "Retention and records"),
        (r"INSIDER_RISK.*", "Insider risk management"),
        (r"INFORMATION_BARRIERS", "Information barriers"),
        (r"(MICROSOFT_)?COMMUNICATIONS?_COMPLIANCE", "Communication compliance"),
        (r"LOCKBOX_ENTERPRISE|CUSTOMERLOCKBOX.*", "Customer Lockbox"),
        (r"CUSTOMER_KEY", "Customer Key"),
        (r"M365_ADVANCED_AUDITING|M365_AUDIT_PLATFORM", "Audit log"),
    )
)


def name(part: str) -> str:
    """What people call a service plan, or its part name when it isn't one of these."""
    return next((said for fits, said in _NAMES if fits.fullmatch(part)), part)


def in_licence(sku: dict) -> dict[str, str]:
    """The services inside a licence a client has: service plan ID -> its name."""
    return {
        str(p["servicePlanId"]).lower(): name(str(p.get("servicePlanName") or p["servicePlanId"]))
        for p in sku.get("servicePlans") or []
        if isinstance(p, dict) and p.get("servicePlanId")
    }


def switched_off(licences) -> dict[str, list[str]]:
    """The services switched off in each licence somebody has, or a group gives, from their ``assignedLicenses``:
    licence ID -> service plan IDs. A licence with every service on isn't in it."""
    return {
        lic["skuId"]: sorted(p.lower() for p in lic["disabledPlans"] if isinstance(p, str))
        for lic in licences or []
        if isinstance(lic, dict) and lic.get("skuId") and lic.get("disabledPlans")
    }
