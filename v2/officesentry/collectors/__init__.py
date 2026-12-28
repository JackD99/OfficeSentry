"""Collector registry. Importing this package registers every collector.

Import order is run order for scheduled collections: tenant_profile first
(licence capabilities), then the connection check (permissions and Global
Reader), then users (other collectors reuse that snapshot).
"""

from . import tenant_profile, connection, users  # noqa: F401, I001  (registration side effects, order matters)
from . import identity, per_user_mfa, secure_score  # noqa: F401
from . import auth_methods  # noqa: F401
from . import admin_activity  # noqa: F401
from . import apps, policies  # noqa: F401
from . import app_people  # noqa: F401  (reads the apps just collected)
from . import groups  # noqa: F401
from . import deleted_items  # noqa: F401
from . import exchange, mail_rules, mail_usage  # noqa: F401, I001  (these reuse the mailbox snapshot)
from . import mobile_devices, auto_replies, distribution_lists  # noqa: F401, I001  (these too)
from . import exchange_admins  # noqa: F401  (Admins and roles joins it to Admin roles)
from . import sign_ins, risky_users, risk_detections  # noqa: F401, I001
from . import security_alerts  # noqa: F401
from . import domains  # noqa: F401
from . import devices  # noqa: F401
from . import intune_policies  # noqa: F401  (its report counts the devices snapshot by platform)
from . import intune_apps  # noqa: F401  (reads the app protection policies just collected)
from . import detected_apps, intune_roles  # noqa: F401
from . import computer_apps, phone_work_apps  # noqa: F401  (both read the devices snapshot; only for clients told)
from . import device_health  # noqa: F401  (its reports join the devices snapshot)
from . import software_weaknesses  # noqa: F401  (its report joins the devices snapshot)
from . import autopilot  # noqa: F401  (its report names computers by the devices snapshot)
from . import apple_tokens  # noqa: F401
from . import microsoft_baseline  # noqa: F401  (judged with nearly everything above)
from . import directory_sync  # noqa: F401
from . import sharepoint  # noqa: F401  (shared files reuse the users and tenant profile snapshots)
from . import sharepoint_storage  # noqa: F401
from . import site_permissions  # noqa: F401  (reuses the site list)
from . import site_access  # noqa: F401  (reuses the site list and the groups, users and site permissions snapshots)
from . import data_protection  # noqa: F401  (Purview; Ready for Copilot joins it to the two above)
from . import usage  # noqa: F401
from . import teams  # noqa: F401
from . import mail_flow, quarantine  # noqa: F401
from . import mail_protection  # noqa: F401  (its report tells outside addresses by the mailbox snapshot's domains)
from . import mail_policies  # noqa: F401  (its reports join the mailboxes and the policies above)
from . import email_threats  # noqa: F401  (its report joins Mail rules and protection)
from . import mail_extras  # noqa: F401  (only for clients who have been told; reads whose domains are whose above)
from . import app_sign_ins, group_nesting, user_details  # noqa: F401  (their reports join Apps, Groups and Users)
from . import admin_units  # noqa: F401  (its report joins Admin roles, Users and Groups)
from . import access_reviews  # noqa: F401  (its report joins Admin roles and Users)
from . import service_health  # noqa: F401
from . import agents  # noqa: F401  (its report joins Apps and consents and Admin roles)
from . import phishing_training  # noqa: F401  (its report joins Users)
from . import cloud_pcs  # noqa: F401  (its report joins Users and the licences)
from . import phone_numbers  # noqa: F401  (its report joins Users and the licences)
from . import phone_calls  # noqa: F401  (counts calls on the numbers just read)
from . import admin_apps  # noqa: F401  (reads the apps and the admin roles just collected)
from . import own_app  # noqa: F401  (reads the connection check's permissions and roles)
from . import azure_estate, azure_security  # noqa: F401  (only for clients Azure is switched on for)
from . import domain_registration  # noqa: F401  (only while domain lookups are on; reuses the domains read above)
from . import admin_logs  # noqa: F401  (only for clients told that these logs are kept)
from . import audit_activity  # noqa: F401  (the audit log add-on's; only for clients it's on for)
from .base import REGISTRY, Collector, RunContext, core, for_tenant

__all__ = ["REGISTRY", "Collector", "RunContext", "core", "for_tenant"]
