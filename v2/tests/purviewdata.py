"""Purview fixtures: what Security & Compliance PowerShell's Get- commands answer, in Microsoft's documented shapes.

A made-up tenant with one data loss policy that is on, one still testing and one that is off; four sensitivity labels
(one of them only a heading); and retention for email but not for Teams chats.
"""

import json

COPILOT_APP = "470f2276-e011-4e9d-a6ec-20768be3a4b0"

CARDS, STAFF, OLD, COPILOT = (f"d1000000-0000-4000-8000-{n:012d}" for n in range(1, 5))
PUBLIC, CONFIDENTIAL, FINANCE, PERSONAL = (f"1abe1000-0000-4000-8000-{n:012d}" for n in range(1, 5))
KEEP_MAIL, KEEP_FILES = (f"4e000000-0000-4000-8000-{n:012d}" for n in range(1, 3))
ALL = [{"DisplayName": "All", "Name": "All"}]


def dlp_policy(guid: str, name: str, mode: str = "Enable", **more) -> dict:
    empty = dict.fromkeys(
        (
            "ExchangeLocation",
            "SharePointLocation",
            "SharePointLocationException",
            "OneDriveLocation",
            "OneDriveLocationException",
            "TeamsLocation",
            "TeamsLocationException",
            "EndpointDlpLocation",
            "EndpointDlpLocationException",
            "ExchangeSenderMemberOf",
        ),
        [],
    )
    return {
        "Name": name,
        "DisplayName": name,
        "Guid": guid,
        "Mode": mode,
        "Enabled": mode != "Disable",
        "Workload": "Exchange, SharePoint, OneDriveForBusiness, Teams",  # not where the policy applies
        "Priority": 0,
    } | {**empty, **more}


def dlp_rule(policy: str, policy_name: str, name: str, **more) -> dict:
    return {
        "Name": name,
        "Guid": f"{policy[:-4]}9{len(name):03d}",
        "Policy": policy,
        "ParentPolicyName": policy_name,
        "Disabled": False,
        "ReportSeverityLevel": "Low",
        "BlockAccess": False,
        "BlockAccessScope": None,
        "AccessScope": None,
        "NotifyUser": [],
        "NotifyAllowOverride": [],
        "GenerateAlert": [],
    } | more


def kinds(*names: str) -> list[dict]:
    """ContentContainsSensitiveInformation as a rule made in the portal holds it."""
    types = [{"name": n, "id": "50842eb7-edc8-4019-85dd-5a5c1f2bb085", "mincount": "1"} for n in names]
    return [{"operator": "And", "groups": [{"name": "Default", "operator": "Or", "sensitivetypes": types}]}]


DLP_POLICIES = [
    dlp_policy(
        CARDS,
        "Card and passport numbers",
        ExchangeLocation=ALL,
        SharePointLocation=ALL,
        OneDriveLocation=ALL,
        OneDriveLocationException=[],
    ),
    dlp_policy(STAFF, "Staff records", "TestWithNotifications", TeamsLocation=ALL, ExchangeLocation=ALL),
    dlp_policy(OLD, "Old finance rules", "Disable", ExchangeLocation=ALL),
]
DLP_RULES = [
    dlp_rule(
        CARDS,
        "Card and passport numbers",
        "Shared outside",
        ContentContainsSensitiveInformation=kinds("Credit Card Number", "U.K. Passport Number"),
        AccessScope="NotInOrganization",
        BlockAccess=True,
        BlockAccessScope="PerUser",
        NotifyUser=["LastModifier"],
        NotifyAllowOverride=["WithJustification"],
        GenerateAlert=["SiteAdmin"],
        ReportSeverityLevel="High",
    ),
    dlp_rule(
        STAFF,
        "Staff records",
        "National Insurance numbers",
        AdvancedRule=json.dumps(
            {
                "Version": "1.0",
                "Condition": {
                    "Operator": "And",
                    "SubConditions": [
                        {
                            "ConditionName": "ContentContainsSensitiveInformation",
                            "Value": [
                                {
                                    "groups": [
                                        {
                                            "Operator": "Or",
                                            "Sensitivetypes": [
                                                {"Name": "U.K. National Insurance Number (NINO)", "Mincount": 1}
                                            ],
                                        }
                                    ]
                                }
                            ],
                        }
                    ],
                },
            }
        ),
        BlockAccess=True,
        BlockAccessScope="All",
    ),
]


def _action(kind: str, **settings) -> str:
    return json.dumps(
        {"Type": kind, "SubType": None, "Settings": [{"Key": k, "Value": v} for k, v in settings.items()]}
    )


LABELS = [
    {
        "Name": "Public",
        "DisplayName": "Public",
        "Guid": PUBLIC,
        "ImmutableId": PUBLIC,
        "Priority": 0,
        "Disabled": False,
        "ParentId": None,
        "ContentType": "File, Email",
        "LabelActions": [],
    },
    {
        "Name": "Confidential",
        "DisplayName": "Confidential",
        "Guid": CONFIDENTIAL,
        "ImmutableId": CONFIDENTIAL,
        "Priority": 1,
        "Disabled": False,
        "ParentId": None,
        "ContentType": "File, Email",
        "LabelActions": [],
    },
    {
        "Name": "e52a4aa2-finance",
        "DisplayName": "Finance only",
        "Guid": FINANCE,
        "ImmutableId": FINANCE,
        "Priority": 2,
        "Disabled": False,
        "ParentId": CONFIDENTIAL,
        "ContentType": "File, Email, Site, UnifiedGroup",
        "LabelActions": [
            _action(
                "encrypt",
                protectiontype="template",
                disabled="false",
                rightsdefinitions=json.dumps([{"Identity": "finance@x.com", "Rights": "VIEW,EDIT,EXTRACT"}]),
            ),
            _action("applycontentmarking", text="Confidential", disabled="false"),
        ],
    },
    {
        "Name": "Personal",
        "DisplayName": "Personal",
        "Guid": PERSONAL,
        "ImmutableId": PERSONAL,
        "Priority": 3,
        "Disabled": False,
        "ParentId": None,
        "ContentType": "File",
        "LabelActions": [],
    },
]
LABEL_POLICIES = [
    {
        "Name": "Everyone's labels",
        "Guid": "1abe1000-0000-4000-8000-000000000101",
        "Enabled": True,
        "Mode": "Enforce",
        "Labels": [PUBLIC, CONFIDENTIAL],
        "ExchangeLocation": ALL,
        "Settings": ["[mandatory, true]", "[requiredowngradejustification, true]", f"[defaultlabelid, {PUBLIC}]"],
    },
    {
        "Name": "Finance labels",
        "Guid": "1abe1000-0000-4000-8000-000000000102",
        "Enabled": True,
        "Mode": "Enforce",
        "Labels": [FINANCE],
        "ExchangeLocation": [{"DisplayName": "Finance team", "Name": "finance@x.com"}],
        "Settings": [],
    },
]
AUTO_LABELS = [
    {
        "Name": "Label bank details",
        "Guid": "1abe1000-0000-4000-8000-000000000201",
        "Mode": "TestWithoutNotifications",
        "Enabled": True,
        "ApplySensitivityLabel": FINANCE,
        "LabelDisplayName": "Finance only",
        "SharePointLocation": ALL,
        "OneDriveLocation": ALL,
        "ExchangeLocation": [],
    }
]
RETENTION_POLICIES = [
    {
        "Name": "Keep email",
        "Guid": KEEP_MAIL,
        "Enabled": True,
        "Mode": "Enforce",
        "RestrictiveRetention": True,
        "ExchangeLocation": ALL,
        "ModernGroupLocation": ALL,
    },
    {
        "Name": "Keep finance files",
        "Guid": KEEP_FILES,
        "Enabled": True,
        "Mode": "Enforce",
        "RestrictiveRetention": False,
        "SharePointLocation": [{"DisplayName": "Finance", "Name": "https://x.sharepoint.com/sites/finance"}],
    },
]
RETENTION_RULES = [
    {
        "Name": "Keep email rule",
        "Guid": "4e000000-0000-4000-8000-000000000101",
        "Policy": KEEP_MAIL,
        "Disabled": False,
        "RetentionDuration": 2555,
        "RetentionComplianceAction": "KeepAndDelete",
        "ExpirationDateOption": "CreationAgeInDays",
    },
    {
        "Name": "Keep finance files rule",
        "Guid": "4e000000-0000-4000-8000-000000000102",
        "Policy": KEEP_FILES,
        "Disabled": False,
        "RetentionDuration": "Unlimited",
        "RetentionComplianceAction": "Keep",
        "ExpirationDateOption": "ModificationAgeInDays",
    },
]
RETENTION_LABELS = [
    {
        "Name": "Contract",
        "Guid": "4e000000-0000-4000-8000-000000000201",
        "RetentionAction": "Keep",
        "RetentionDuration": 2190,
        "RetentionType": "TaggedAgeInDays",
        "IsRecordLabel": True,
        "Regulatory": False,
    }
]
ALERT_RULES = [
    {
        "Name": "Elevation of Exchange admin privilege",
        "Guid": "a1000000-0000-4000-8000-000000000001",
        "Category": "AccessGovernance",
        "Severity": "Low",
        "Disabled": False,
        "NotificationEnabled": True,
        "NotifyUser": ["TenantAdmins"],
        "IsSystemRule": True,
    },
    {
        "Name": "Unusual volume of file deletion",
        "Guid": "a1000000-0000-4000-8000-000000000002",
        "Category": "DataGovernance",
        "Severity": "High",
        "Disabled": True,
        "NotificationEnabled": True,
        "NotifyUser": ["security@x.com"],
        "IsSystemRule": False,
    },
]

ANSWERS = {
    "Get-DlpCompliancePolicy": DLP_POLICIES,
    "Get-DlpComplianceRule": DLP_RULES,
    "Get-Label": LABELS,
    "Get-LabelPolicy": LABEL_POLICIES,
    "Get-AutoSensitivityLabelPolicy": AUTO_LABELS,
    "Get-RetentionCompliancePolicy": RETENTION_POLICIES,
    "Get-RetentionComplianceRule": RETENTION_RULES,
    "Get-ComplianceTag": RETENTION_LABELS,
    "Get-ProtectionAlert": ALERT_RULES,
}

# A policy that keeps labelled files out of Copilot's answers.
COPILOT_POLICY = dlp_policy(
    COPILOT,
    "Keep finance out of Copilot",
    Locations=json.dumps(
        [
            {
                "Workload": "Applications",
                "Location": COPILOT_APP,
                "Inclusions": [{"Type": "Tenant", "Identity": "All"}],
            }
        ]
    ),
    EnforcementPlanes=["CopilotExperiences"],
)
COPILOT_RULE = dlp_rule(
    COPILOT,
    "Keep finance out of Copilot",
    "Labelled finance",
    AdvancedRule=json.dumps(
        {
            "Condition": {
                "Operator": "And",
                "SubConditions": [
                    {
                        "ConditionName": "ContentContainsSensitiveInformation",
                        "Value": [
                            {"groups": [{"Operator": "Or", "labels": [{"name": FINANCE, "type": "Sensitivity"}]}]}
                        ],
                    }
                ],
            }
        }
    ),
    RestrictAccess=[{"setting": "ExcludeContentProcessing", "value": "Block"}],
)

# For the live tenant's recording, made before Purview was read: only the alerts Microsoft sets up itself.
LIVE_STAND_INS = {command: {"value": [r for r in rows if r.get("IsSystemRule")]} for command, rows in ANSWERS.items()}
