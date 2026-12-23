"""The HIPAA Security Rule: the safeguards a Microsoft 365 tenant holding health information gives evidence for.

The US HIPAA Security Rule (45 CFR Part 164, Subpart C) asks covered entities and their business associates to
protect electronic protected health information (ePHI) with administrative (§164.308), physical (§164.310) and
technical (§164.312) safeguards. Each standard has implementation specifications that are either required or
addressable (put in place where reasonable, or document why not and what's done instead). Microsoft 365 data
speaks to access, authentication, audit, encryption and transmission; risk analysis, training, contingency
plans, facilities and contracts carry text to complete. Section numbers are the regulation's; the requirements
are paraphrased.

Not ``strict``: HIPAA isn't a certification, and an addressable specification can be met another way.
"""

from __future__ import annotations

from . import evidence_topics  # noqa: F401  (the topics the controls name must be registered first)
from .schemes import TRAINING, Control, Scheme, Theme, figures_admins, figures_devices, figures_mfa_users, register

OUTSIDE = "All of this. Answer from the organisation's own policies and records."
REQUIRED = " Required."
ADDRESSABLE = " Addressable: put it in place, or record why not and what's done instead."

ADMINISTRATIVE = Theme(
    "administrative",
    "Administrative safeguards (§164.308)",
    "Risk analysis and management, someone responsible, access given and removed by process, training, "
    "incidents, contingency plans and business associates.",
    (
        Control(
            "risk_analysis",
            "164.308(a)(1)(ii)(A-B)",
            "Risk analysis and risk management",
            "An accurate and thorough assessment of the risks to ePHI, and security measures that reduce them to a "
            "reasonable level." + REQUIRED,
            topic="risk_assessment",
            scope=OUTSIDE,
        ),
        Control(
            "activity_review",
            "164.308(a)(1)(ii)(D)",
            "Information system activity review",
            "Records of system activity, such as audit logs, access reports and security incident reports, are "
            "reviewed regularly." + REQUIRED,
            rules=("audit_log", "mailbox_auditing"),
            topic="log_review",
            support=("defender_alerts",),
            report="admin-activity",
            scope="Microsoft 365 shows the audit log is on and kept; describe who reviews it and how often.",
        ),
        Control(
            "security_official",
            "164.308(a)(2)",
            "Assigned security responsibility",
            "One named security official is responsible for the security policies and procedures." + REQUIRED,
            topic="security_responsibility",
            scope=OUTSIDE,
        ),
        Control(
            "termination",
            "164.308(a)(3)(ii)(C)",
            "Termination procedures",
            "Access to ePHI ends when someone leaves or no longer needs it." + ADDRESSABLE,
            rules=("stale_users", "licensed_disabled"),
            topic="leavers",
            report="inactive",
            scope="Judged from Entra ID sign-in activity and disabled accounts. Describe the leaver process.",
        ),
        Control(
            "access_authorization",
            "164.308(a)(4)(ii)(B-C)",
            "Access authorisation and modification",
            "Access to ePHI is granted, reviewed and changed by policy, and only to what each role needs; admin "
            "rights are few." + ADDRESSABLE,
            rules=("global_admin_count", "guest_admins", "service_principal_admins"),
            topic="least_privilege",
            support=("guest_invites", "pending_guests", "admin_access_reviews", "guest_access_reviews"),
            report="admins",
            figures=figures_admins,
            scope="Judged from Entra ID admin roles and guest settings. Describe how access is approved.",
        ),
        Control(
            "training",
            "164.308(a)(5)(i)",
            "Security awareness and training",
            "Everyone who works with ePHI, managers included, has security awareness training." + REQUIRED,
            **TRAINING,
        ),
        Control(
            "malicious_software",
            "164.308(a)(5)(ii)(B)",
            "Protection from malicious software",
            "Procedures to guard against, detect and report malicious software." + ADDRESSABLE,
            topic="anti_malware",
            support=("malware_file_filter", "intune_enrolled", "intune_compliance_coverage"),
            report="devices",
            figures=figures_devices,
            scope="Microsoft 365 shows whether mail is filtered and devices are managed, not whether each one runs "
            "malware protection; describe the anti-malware product.",
        ),
        Control(
            "login_monitoring",
            "164.308(a)(5)(ii)(C)",
            "Log-in monitoring",
            "Log-in attempts are monitored and discrepancies reported." + ADDRESSABLE,
            rules=("risky_sign_ins", "risky_users"),
            topic="risk_detection",
            report="risky-users",
            scope="Judged from Entra ID Protection's risky sign-ins and users. Needs Entra ID P2 for the detail.",
        ),
        Control(
            "password_management",
            "164.308(a)(5)(ii)(D)",
            "Password management",
            "Procedures for creating, changing and protecting passwords." + ADDRESSABLE,
            topic="password_policy",
            support=("users_mfa_registered",),
            scope="Describe the password policy; MFA registration is shown as supporting evidence.",
        ),
        Control(
            "incident_procedures",
            "164.308(a)(6)",
            "Security incident procedures",
            "Suspected and known security incidents are identified, responded to, mitigated and documented." + REQUIRED,
            topic="incident_response",
            scope=OUTSIDE,
        ),
        Control(
            "backup_plan",
            "164.308(a)(7)(ii)(A)",
            "Data backup plan",
            "Retrievable exact copies of ePHI are made and kept." + REQUIRED,
            topic="backups",
            scope="Microsoft 365 doesn't back itself up for this purpose; describe the backup of Microsoft 365 too.",
        ),
        Control(
            "disaster_recovery",
            "164.308(a)(7)(ii)(B-C)",
            "Disaster recovery and emergency mode operation",
            "Procedures restore lost data and keep critical processes protecting ePHI running in an emergency."
            + REQUIRED,
            topic="bcp_dr",
            scope=OUTSIDE,
        ),
        Control(
            "business_associates",
            "164.308(b)(1)",
            "Business associate contracts",
            "Each business associate that creates, receives, keeps or sends ePHI on the organisation's behalf has "
            "signed a business associate agreement; apps given access to the data are reviewed." + REQUIRED,
            rules=("user_consent", "risky_app_permissions"),
            topic="supplier_security",
            report="apps",
            scope="Microsoft 365 shows which apps reach its data; list the business associate agreements, "
            "Microsoft's included.",
        ),
    ),
)

PHYSICAL = Theme(
    "physical",
    "Physical safeguards (§164.310)",
    "Facilities, workstations and the devices and media that hold ePHI.",
    (
        Control(
            "facility_access",
            "164.310(a)(1)",
            "Facility access controls",
            "Physical access to systems holding ePHI, and the buildings they're in, is limited to authorised "
            "people." + ADDRESSABLE,
            topic="physical_security",
            scope=OUTSIDE,
        ),
        Control(
            "workstation_security",
            "164.310(c)",
            "Workstation security",
            "Workstations that reach ePHI are protected and restricted to authorised users." + REQUIRED,
            rules=("intune_enrolled", "intune_compliance_coverage", "device_compliance"),
            topic="devices_managed",
            support=("device_encryption", "stale_devices"),
            report="devices",
            figures=figures_devices,
            scope="Judged from the devices Intune manages. Add devices it doesn't.",
        ),
        Control(
            "disposal",
            "164.310(d)(2)(i-ii)",
            "Disposal and media re-use",
            "ePHI is removed from hardware and media before they're disposed of or re-used." + REQUIRED,
            topic="secure_disposal",
            scope=OUTSIDE,
        ),
    ),
)

TECHNICAL = Theme(
    "technical",
    "Technical safeguards (§164.312)",
    "Unique accounts, automatic logoff, encryption, audit controls, integrity, authentication and transmission "
    "security.",
    (
        Control(
            "unique_ids",
            "164.312(a)(2)(i)",
            "Unique user identification",
            "Everyone who uses systems holding ePHI has their own name or number, so what they do can be traced "
            "to them; shared mailboxes aren't signed in to." + REQUIRED,
            rules=("shared_mailbox_signin",),
            topic="shared_accounts",
            report="shared-mailboxes",
            scope="Microsoft 365 shows shared mailboxes that can be signed in to; describe any other shared logins.",
        ),
        Control(
            "automatic_logoff",
            "164.312(a)(2)(iii)",
            "Automatic logoff",
            "Sessions end, or screens lock, after a set time without use." + ADDRESSABLE,
            topic="device_lock",
            scope="Describe the screen lock and session timeout set by Intune or Group Policy.",
        ),
        Control(
            "encryption_at_rest",
            "164.312(a)(2)(iv)",
            "Encryption and decryption",
            "ePHI on devices is encrypted, and recovery keys are kept." + ADDRESSABLE,
            rules=("device_encryption", "bitlocker_keys"),
            topic="devices_encrypted",
            report="devices",
            figures=figures_devices,
            scope="Judged from Intune's encryption reports and Entra ID's BitLocker keys. Microsoft 365 encrypts "
            "its own storage.",
        ),
        Control(
            "audit_controls",
            "164.312(b)",
            "Audit controls",
            "Hardware, software or procedures record and let you examine activity in systems holding ePHI." + REQUIRED,
            rules=("audit_log", "mailbox_auditing"),
            topic="audit_logs",
            report="admin-activity",
            scope="Judged from Microsoft 365's unified audit log and mailbox auditing.",
        ),
        Control(
            "integrity",
            "164.312(c)(1)",
            "Integrity",
            "ePHI is protected from being changed or destroyed improperly: files aren't open to anyone with the "
            "link, and outsiders can't edit." + ADDRESSABLE,
            rules=("sharepoint_sharing", "anyone_links", "outside_edit_access"),
            topic="external_sharing",
            report="shared-files",
            scope="Judged from SharePoint and OneDrive sharing. Describe other systems holding ePHI.",
        ),
        Control(
            "authentication",
            "164.312(d)",
            "Person or entity authentication",
            "Anyone asking for access to ePHI proves who they are: multi-factor sign-in for everyone, admins "
            "included, and legacy protocols that skip it blocked." + REQUIRED,
            rules=("mfa_enforced", "admins_ca_mfa", "legacy_auth_blocked"),
            topic="mfa_remote",
            support=("admin_phishing_resistant", "phone_only_mfa"),
            report="mfa",
            figures=figures_mfa_users,
            scope="Judged for Microsoft 365 sign-ins. Add other systems holding ePHI.",
        ),
        Control(
            "transmission",
            "164.312(e)(1)",
            "Transmission security",
            "ePHI sent over networks is protected from being read or changed: mail arrives encrypted, isn't "
            "forwarded outside unnoticed, and old protocols that send passwords are off." + ADDRESSABLE,
            rules=("mta_sts", "external_forwarding", "auto_forward_policy", "smtp_auth"),
            topic="forwarding",
            support=("tls_rpt", "dmarc_policy"),
            report="inbox-rules",
            scope="Judged from Exchange Online and public DNS. Describe secure email for messages to patients and "
            "other providers.",
        ),
    ),
)

HIPAA = register(
    Scheme(
        "hipaa",
        "HIPAA Security Rule",
        "HIPAA",
        "US Department of Health and Human Services",
        "privacy",
        "The administrative, physical and technical safeguards Microsoft 365 gives evidence for, judged from the "
        "data, with text to complete for the rest. For US healthcare clients and their business associates.",
        (ADMINISTRATIVE, PHYSICAL, TECHNICAL),
        "45 CFR Part 164, Subpart C (the Security Rule as in force)",
        "Section numbers are the regulation's; requirements are paraphrased, and each says whether it's required "
        "or addressable. This pack covers the specifications Microsoft 365 speaks to, not every one.",
        "https://www.hhs.gov/hipaa/for-professionals/security/index.html",
        renewal="12 months",
        order=110,  # after UK GDPR
        notes=(
            "A Pass is evidence for the Microsoft 365 part of a safeguard; the risk analysis must still cover "
            "every system holding ePHI.",
            "HHS proposed changes to the Security Rule in January 2025 that would make encryption and multi-factor "
            "authentication required rather than addressable. They aren't in force yet; this pack judges both "
            "already, so a client that passes here is ready for them.",
        ),
    )
)
