"""The report behind each check: where the accounts, settings or devices it judged are listed in full, so a client's
worst findings can lead to the report that explains them (``worst``, on its Reports tab)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..checks import SEVERITY_RANK
from ..text import plural
from .findings_report import is_accepted

REPORT = {
    "mfa_enforced": "conditional-access",
    "legacy_auth_blocked": "conditional-access",
    "device_code_blocked": "conditional-access",
    "ca_device_required": "conditional-access",
    "admin_mfa": "admins",
    "admins_ca_mfa": "admins",
    "global_admin_count": "admins",
    "guest_admins": "admins",
    "service_principal_admins": "admins",
    "cloud_only_admins": "admins",
    "admin_routes": "routes-to-admin",
    "admin_phishing_resistant": "auth-methods",
    "phone_only_mfa": "auth-methods",
    "users_mfa_registered": "mfa",
    "stale_users": "inactive",
    "licensed_disabled": "licences",
    "unassigned_licences": "licences",
    "licence_assignment_errors": "licences",
    "subscriptions_lapsing": "subscriptions",
    "external_forwarding": "mailboxes",
    "suspicious_inbox_rules": "inbox-rules",
    "shared_mailbox_signin": "shared-mailboxes",
    "mailbox_auditing": "mailbox-auditing",
    "smtp_auth": "legacy-auth",
    "mailbox_quota": "mailbox-size",
    "mail_rule_spam_bypass": "mail-protection",
    "mail_rule_external_copy": "mail-protection",
    "spam_allowed_domains": "mail-protection",
    "spoof_protection": "mail-protection",
    "malware_file_filter": "mail-protection",
    "auto_forward_policy": "mail-protection",
    "spf_record": "domains",
    "dmarc_policy": "domains",
    "dkim_enabled": "domains",
    "mta_sts": "domains",
    "tls_rpt": "domains",
    "domain_federation_changed": "admin-activity",
    "risky_app_permissions": "apps",
    "app_credentials": "apps",
    "user_consent": "tenant-settings",
    "tenant_creation": "tenant-settings",
    "app_registration": "tenant-settings",
    "guest_access_level": "tenant-settings",
    "guest_invites": "tenant-settings",
    "admin_consent_workflow": "tenant-settings",
    "pending_guests": "guests",
    "sharepoint_sharing": "sharepoint",
    "sharepoint_storage_space": "sharepoint-storage",
    "anyone_links": "shared-files",
    "outside_edit_access": "shared-files",
    "site_owners": "site-permissions",
    "site_guest_full_control": "site-permissions",
    "onedrive_quota": "onedrive",
    "ownerless_groups": "groups",
    "guest_owners": "groups",
    "device_compliance": "devices",
    "device_checkin": "devices",
    "stale_devices": "devices",
    "intune_enrolled": "devices",
    "device_encryption": "laptop-protection",
    "bitlocker_keys": "laptop-protection",
    "laps_backups": "laptop-protection",
    "supported_windows": "laptop-replacement",
    "intune_compliance_coverage": "intune-policies",
    "directory_sync_running": "hybrid",
    "password_hash_sync": "hybrid",
    "risky_sign_ins": "sign-ins",
    "risky_users": "risky-users",
    "defender_alerts": "security-alerts",
    "phishing_training": "phishing-training",
    "cloud_pcs_unused": "cloud-pcs",
    "admin_access_reviews": "access-reviews",
    "guest_access_reviews": "access-reviews",
    "antivirus_on": "laptop-protection",
    "software_attacks": "software-weaknesses",
    "software_supported": "software-weaknesses",
    "dlp_test_mode": "data-protection",
    "azure_server_backup": "azure-backup",
    "azure_open_to_internet": "azure-security",
}

# Where the same findings are listed for a client without Intune, which these reports need.
INSTEAD = {"laptop-protection": "devices", "laptop-replacement": "devices"}


@dataclass
class Worst:
    """A report worth opening for a client, and the finding that says so."""

    key: str
    severity: str
    why: str


def worst(
    conn, tenant_id: int, now: datetime, *, opens, without=frozenset(), empty=frozenset(), limit: int = 4
) -> list[Worst]:
    """The reports behind the client's worst open findings, worst first, one line each. ``opens`` says whether the
    person opens a report on this client; ``without`` is the checks a client account doesn't see
    (``reporting.left_out_checks``), and ``empty`` the reports with nothing to show there (``set_aside``). Accepted
    risks don't count."""
    found: dict[str, list] = {}
    for f in conn.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL AND severity IN ('critical', 'high')"
        " ORDER BY subject COLLATE NOCASE, id",
        (tenant_id,),
    ):
        key = REPORT.get(f["rule_key"])
        if key in empty:
            key = INSTEAD.get(key, key)
        if key and f["rule_key"] not in without and not is_accepted(f, now) and opens(key):
            found.setdefault(key, []).append(f)
    out = []
    for key, rows in found.items():
        rows.sort(key=lambda f: SEVERITY_RANK[f["severity"]])
        first = rows[0]
        name = first["detail"] if first["subject"] in ("Tenant", "Organisation") else first["subject"]
        more = f" and {plural(len(rows) - 1, 'other finding')}" if len(rows) > 1 else ""
        out.append((SEVERITY_RANK[first["severity"]], -len(rows), Worst(key, first["severity"], f"{name}{more}")))
    out.sort(key=lambda x: x[:2])
    return [w for *_, w in out[:limit]]
