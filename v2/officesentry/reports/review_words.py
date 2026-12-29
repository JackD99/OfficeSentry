"""What each check means, for the monthly review's PDFs: one line for the client's owner, and for whoever does the work
what to do and why. The full advice (``Rule.recommendation``) stays in the app, where there's room for it.
"""

from __future__ import annotations

from typing import NamedTuple


class Words(NamedTuple):
    owner: str  # what's wrong, for somebody who doesn't work in IT
    unit: str  # what its findings are, one of them; "" when it's one setting for everybody
    do: str
    why: str


CHECKS = {
    "mfa_enforced": Words(
        "Not everybody has to give a second sign-in step",
        "",
        "Require MFA for all users and all apps with Conditional Access, or turn on Security Defaults. Leave out only "
        "emergency accounts.",
        "One stolen password is enough to get in.",
    ),
    "legacy_auth_blocked": Words(
        "Old ways of signing in still work, and they skip the second step",
        "",
        "Block Exchange ActiveSync and other legacy clients with a Conditional Access policy for all users.",
        "They can't ask for MFA, so attackers try passwords there first.",
    ),
    "device_code_blocked": Words(
        "People can be tricked into signing somebody else in with a code",
        "",
        "Block the device code flow with Conditional Access, in report-only mode first. Leave out emergency accounts "
        "and anything that needs a code, such as meeting rooms.",
        "A caller can talk somebody into typing a code that signs the caller in.",
    ),
    "admin_mfa": Words(
        "Administrators may be able to sign in with only a password",
        "account",
        "Have each one register an authenticator app or a security key, or take the role away. Keep an emergency "
        "account's key offline.",
        "One of these passwords could change everything in the tenant.",
    ),
    "global_admin_count": Words(
        "The number of people with full control isn't right",
        "",
        "Keep two to four Global Administrators, and move day-to-day work to narrower roles.",
        "Enough to get back in after a problem, and few enough to protect.",
    ),
    "guest_admins": Words(
        "Somebody outside your company has administrator rights",
        "account",
        "Take the role away. If a partner needs access, use GDAP or an account in this tenant with MFA.",
        "Another organisation decides how these accounts are protected.",
    ),
    "service_principal_admins": Words(
        "Apps have administrator rights",
        "app",
        "Check that each app still needs its role, and take away those it doesn't.",
        "An app's secret works without MFA.",
    ),
    "admin_routes": Words(
        "Some accounts could give themselves administrator rights",
        "account",
        "Open Routes to admin and look for the reference. Find out who set it up, then close it or accept the risk.",
        "Whoever has the account can make themselves an administrator.",
    ),
    "users_mfa_registered": Words(
        "People haven't set up a second sign-in step",
        "person",
        "Ask each one to set up Microsoft Authenticator.",
        "Until they do, whoever has the password can set it up in their place.",
    ),
    "stale_users": Words(
        "Accounts nobody uses can still be signed in to",
        "account",
        "Check with their managers, disable the accounts, then take back the licences.",
        "Nobody would notice somebody else using one.",
    ),
    "licensed_disabled": Words(
        "You pay for licences on accounts that are closed",
        "account",
        "Make a leaver's mailbox a shared one if it's to be kept, then remove the licence.",
        "They cost the same as one in use.",
    ),
    "unassigned_licences": Words(
        "You pay for licences nobody has been given",
        "licence type",
        "Use the spares for new starters, or take them off at the next renewal.",
        "They cost the same as one in use.",
    ),
    "admins_ca_mfa": Words(
        "Administrators aren't always asked for a second sign-in step",
        "account",
        "Include each one in a Conditional Access policy that requires MFA for all apps, and check no group leaves "
        "them out. Give emergency accounts a policy of their own.",
        "Setting MFA up doesn't help if they're never asked for it.",
    ),
    "external_forwarding": Words(
        "Email is being sent on to addresses outside your company",
        "case",
        "Ask the owner of each mailbox, and remove forwarding nobody can explain.",
        "It keeps working for an attacker after the password is changed.",
    ),
    "suspicious_inbox_rules": Words(
        "A mailbox has a rule that hides emails, as a hacked one does",
        "rule",
        "Ask the mailbox's owner. If it isn't theirs, reset the password, sign them out everywhere and check their "
        "sign-ins.",
        "Attackers hide replies about payments and security this way.",
    ),
    "auto_forward_policy": Words(
        "Anybody can forward their email outside your company",
        "",
        "Turn automatic forwarding off in the outbound spam policy, and allow named mailboxes with a policy of their "
        "own.",
        "Forwarding is how a hacked mailbox goes on being read.",
    ),
    "shared_mailbox_signin": Words(
        "Shared mailboxes can be signed in to directly",
        "mailbox",
        "Block sign-in for each shared mailbox's account.",
        "Nobody needs it, and it usually has no MFA.",
    ),
    "audit_log": Words(
        "Microsoft 365 isn't keeping a record of who did what",
        "",
        "Turn the audit log on in Microsoft Purview, under Audit.",
        "Without it nobody can say what was opened, copied or deleted.",
    ),
    "mailbox_auditing": Words(
        "There's no record of who opened or deleted emails",
        "",
        "Turn mailbox auditing back on: Set-OrganizationConfig -AuditDisabled $false.",
        "After a break-in, nobody could say what was read.",
    ),
    "smtp_auth": Words(
        "An old way to send email still works with only a password",
        "",
        "Turn SMTP AUTH off for the organisation, and on only for the scanners and apps that need it.",
        "It can't ask for MFA.",
    ),
    "mail_rule_spam_bypass": Words(
        "Some email skips the junk filter",
        "rule",
        "Remove rules that let senders skip the filter by address, domain or header. Use enhanced filtering for a "
        "filtering service in front of Microsoft 365.",
        "Anybody can fake what these rules look for.",
    ),
    "mail_rule_external_copy": Words(
        "A rule sends copies of your email outside the company",
        "rule",
        "Find out who asked for each rule, and remove it unless there's a written reason, such as archiving.",
        "One rule can copy everybody's mail.",
    ),
    "spam_allowed_domains": Words(
        "Email that claims to be from certain companies skips the junk filter",
        "list",
        "Take the domains off the allowed list. Report mail that's wrongly caught to Microsoft instead.",
        "Anybody can claim to send from these domains.",
    ),
    "spoof_protection": Words(
        "Protection against faked senders has been turned down",
        "policy",
        "Turn spoof intelligence and “Honour DMARC policy” back on in the anti-phishing policies.",
        "Mail that pretends to be from other companies gets delivered.",
    ),
    "malware_file_filter": Words(
        "Risky kinds of attachment get through",
        "policy",
        "Turn on the common attachments filter in the anti-malware policies.",
        "It holds back programs and scripts sent by email.",
    ),
    "risky_app_permissions": Words(
        "Other companies' apps can read your email or files",
        "app",
        "Ask who uses each app. Remove those nobody knows, and check the rest still need what they have.",
        "These apps work without anybody signed in.",
    ),
    "user_consent": Words(
        "Staff can let any app into company data",
        "",
        "Allow consent only for verified publishers and low-risk permissions, or turn it off and have requests "
        "approved.",
        "Fake apps ask for access instead of a password.",
    ),
    "app_credentials": Words(
        "A connection between two systems is about to stop, or has",
        "app",
        "Renew the secret or certificate before it runs out. Delete apps nobody uses.",
        "The app stops working on the day it expires.",
    ),
    "tenant_creation": Words(
        "Anybody can set up a separate Microsoft 365 of their own",
        "",
        "Set “Restrict non-admin users from creating tenants” to Yes, in Entra's user settings.",
        "None of this tenant's protection applies there.",
    ),
    "app_registration": Words(
        "Anybody can connect a new app to your Microsoft 365",
        "",
        "Set “Users can register applications” to No, and give those who need it the Application Developer role.",
        "Apps nobody looks after are left with access.",
    ),
    "guest_access_level": Words(
        "People you invite from outside can look up all your staff",
        "",
        "Limit what guests can see, under External collaboration settings.",
        "A list of names and roles helps somebody pretend to be a colleague.",
    ),
    "email_verified_join": Words(
        "Somebody can join your Microsoft 365 without being invited",
        "",
        "Turn off email-verified sign-up: Update-MgPolicyAuthorizationPolicy "
        "-AllowEmailVerifiedUsersToJoinOrganization:$false.",
        "Accounts should only come from an administrator or an invitation.",
    ),
    "admin_consent_workflow": Words(
        "Staff can't ask for an app to be approved",
        "",
        "Turn on admin consent requests, and choose who reviews them.",
        "People blocked with nobody to ask look for a way round.",
    ),
    "sharepoint_sharing": Words(
        "Files can be shared with links that anybody can open",
        "",
        "Set SharePoint sharing to “New and existing guests”. Where open links are needed, make them expire and "
        "view-only.",
        "An open link works for whoever it's passed on to.",
    ),
    "guest_invites": Words(
        "Guests can invite more guests",
        "",
        "Let only administrators and Guest Inviters invite, or at least only members.",
        "People get in whom nobody here chose.",
    ),
    "pending_guests": Words(
        "Old invitations to people outside were never used",
        "invitation",
        "Delete guests who haven't accepted after 30 days. Invite them again if they're still needed.",
        "They clutter every review of who has access.",
    ),
    "mta_sts": Words(
        "Other companies aren't told to send you email securely",
        "domain",
        "Publish an MTA-STS policy for each domain, in testing mode first.",
        "Without it, mail to you can be delivered unencrypted.",
    ),
    "tls_rpt": Words(
        "Nobody is told when email can't reach you securely",
        "domain",
        "Publish a TLS-RPT record for each domain, with an address somebody reads.",
        "Failures go unseen, before and after MTA-STS is on.",
    ),
    "spf_record": Words(
        "Your email isn't fully marked as coming from you",
        "domain",
        "Publish one SPF record for each domain, ending in -all. A domain that never sends needs “v=spf1 -all”.",
        "It says which servers may send as the domain.",
    ),
    "dmarc_policy": Words(
        "Somebody else could send email that looks like yours",
        "domain",
        "Publish DMARC with a reporting address at p=none, check who sends, then move to quarantine and reject.",
        "Until it's enforced, faked mail from the domain is delivered.",
    ),
    "dkim_enabled": Words(
        "Your email isn't signed, so it's harder to trust",
        "domain",
        "Turn DKIM on for each domain in Defender, and publish the two records it shows.",
        "Signed mail is less likely to land in junk, and harder to fake.",
    ),
    "ownerless_groups": Words(
        "Teams have nobody in charge of them",
        "team",
        "Give each one an owner who still works here, ideally two.",
        "Nobody approves members or looks after the files.",
    ),
    "guest_owners": Words(
        "Somebody outside your company is in charge of a team",
        "team",
        "Make a member of staff the owner, then take ownership from the guest.",
        "An owner can add people and see everything in it.",
    ),
    "group_creation": Words(
        "Anybody can create a team and invite guests to it",
        "",
        "Limit who can create teams and groups to people who will look after them.",
        "Teams get made, shared and forgotten.",
    ),
    "group_expiration": Words(
        "Teams nobody uses are never tidied away",
        "",
        "Set an expiration policy for all groups, such as 365 days. Those in use renew by themselves.",
        "Old teams keep their files and guests.",
    ),
    "ca_device_required": Words(
        "Company data can be opened on any computer",
        "",
        "Require a compliant or hybrid-joined device with Conditional Access. Try it in report-only mode first, and "
        "leave out emergency accounts.",
        "Nothing is known about how those computers are protected.",
    ),
    "device_compliance": Words(
        "Company computers don't meet your own security rules",
        "computer",
        "Put right what each one fails, or retire it. The Devices report says what that is.",
        "Then only compliant devices can be let in.",
    ),
    "device_encryption": Words(
        "If one of these computers were lost, its files could be read",
        "computer",
        "Turn on BitLocker or FileVault with an Intune disk encryption policy, and save the keys to Entra ID.",
        "A lost laptop gives up its files without it.",
    ),
    "supported_windows": Words(
        "Computers no longer get security updates, or soon won't",
        "computer",
        "Move each one to the current Windows 11 release. Replace those that can't run it.",
        "New holes in Windows stay open on them.",
    ),
    "intune_enrolled": Words(
        "Company computers aren't being managed",
        "computer",
        "Turn on automatic enrolment in Intune, and enrol these.",
        "Encryption and updates can't be enforced on them.",
    ),
    "device_checkin": Words(
        "Computers and phones have stopped reporting in",
        "device",
        "Find out whether each is lost, replaced or broken. Retire it, or enrol it again.",
        "Nobody knows whether they're still protected.",
    ),
    "stale_devices": Words(
        "Computers you no longer have are still on the list",
        "device",
        "Disable each one, then delete it after 30 days. Save any BitLocker key you may need first.",
        "Old records hide the ones that matter.",
    ),
    "bitlocker_keys": Words(
        "If one of these computers locks itself, nobody could open it",
        "computer",
        "Save each recovery key to Entra ID, and require that in Intune's disk encryption policy.",
        "Without the key, its files are lost.",
    ),
    "laps_backups": Words(
        "Computers may share the same administrator password",
        "computer",
        "Turn LAPS on in Entra ID, and assign an Intune policy that saves each password there.",
        "One password could open them all.",
    ),
    "intune_compliance_coverage": Words(
        "Some kinds of device have no security rules",
        "platform",
        "Assign a compliance policy to each platform, with encryption, a screen lock and a minimum version.",
        "Until then these devices count as compliant.",
    ),
    "personal_enrolment": Words(
        "Anybody can add their own device as if it were the company's",
        "",
        "Block personal devices in Intune's default enrolment policy, and allow the groups that need it.",
        "Personal devices end up with company settings and access.",
    ),
    "directory_sync_running": Words(
        "Accounts closed in your office may still work in Microsoft 365",
        "",
        "Check the Entra Connect server and its sync service.",
        "Changes in Active Directory aren't reaching Microsoft 365.",
    ),
    "password_hash_sync": Words(
        "Sign-in depends on a server in your office",
        "",
        "Turn on password hash synchronisation in Entra Connect.",
        "People could still sign in if those servers fail, and leaked passwords get noticed.",
    ),
    "cloud_only_admins": Words(
        "A break-in at your office could reach Microsoft 365 too",
        "account",
        "Give each administrator a separate cloud-only account for the role, and take it from the synced one.",
        "Whoever controls Active Directory can reset these passwords.",
    ),
    "domain_federation_changed": Words(
        "The way one of your domains signs people in was changed",
        "domain",
        "Find out who made the change and why. If nobody can say, switch the domain back to managed sign-in and treat "
        "it as a break-in.",
        "It can let an attacker sign in as anybody.",
    ),
    "anyone_links": Words(
        "Files are shared with links that anybody can open",
        "file",
        "Remove links nobody needs. Make the rest view-only, with an end date.",
        "Whoever has the link can open the file.",
    ),
    "sharepoint_storage_space": Words(
        "You're running out of room for shared files",
        "",
        "Free space, starting with what the SharePoint storage report puts first, or buy more.",
        "When it's full, nobody can save.",
    ),
    "site_owners": Words(
        "Shared sites depend on one person, or nobody",
        "site",
        "Give each site a second owner.",
        "Requests go unanswered when the only owner leaves.",
    ),
    "site_guest_full_control": Words(
        "Somebody outside your company has full control of a shared site",
        "site",
        "Move guests from the owners group to members or visitors.",
        "They can delete everything, or let others in.",
    ),
    "outside_edit_access": Words(
        "People outside your company can change your files",
        "file",
        "Change sharing to view-only unless they need to edit, and remove what's no longer needed.",
        "They can alter or delete what they can edit.",
    ),
    "admin_phishing_resistant": Words(
        "Administrators could be tricked by a fake sign-in page",
        "account",
        "Have each one set up a passkey or Windows Hello, then require phishing-resistant MFA for admin roles.",
        "A fake page can pass on a code or an approval.",
    ),
    "phone_only_mfa": Words(
        "People rely on a text message or call as their second step",
        "person",
        "Ask them to set up Microsoft Authenticator, then turn texts and calls off or keep them as a backup.",
        "A phone number can be stolen.",
    ),
    "licence_assignment_errors": Words(
        "Some people haven't got the licence they were given",
        "person",
        "Fix each one from the group's Licenses page: too few licences, a clash, or no country set.",
        "They may be missing apps or email.",
    ),
    "subscriptions_lapsing": Words(
        "A subscription is about to end, or already has",
        "subscription",
        "Renew it, or move people off it first.",
        "People lose access, and later their data, when it ends.",
    ),
    "cloud_pcs_unused": Words(
        "You pay for cloud computers nobody uses",
        "cloud PC",
        "Ask whether each one is needed, copy off anything saved on it, then take the licence back.",
        "Each one costs the same whether it's used or not.",
    ),
    "risky_sign_ins": Words(
        "Somebody may have signed in as one of your staff",
        "sign-in",
        "Ask the person. If it wasn't them, reset the password, sign them out everywhere, and check MFA methods, inbox "
        "rules and apps.",
        "Microsoft judged these risky, and they got in.",
    ),
    "risky_users": Words(
        "Microsoft thinks some accounts may have been taken over",
        "account",
        "Ask the person. If it wasn't them, reset the password, sign them out everywhere, and check MFA methods, inbox "
        "rules and apps. Otherwise dismiss the risk.",
        "The risk stays until somebody decides.",
    ),
    "blocked_manager": Words(
        "Some staff still report to somebody who has left",
        "person",
        "Set a current manager on each account.",
        "Approvals and leaver notices go nowhere.",
    ),
    "mailbox_quota": Words(
        "Mailboxes are nearly full",
        "mailbox",
        "Turn on the online archive with a policy that moves old mail, or clear large items.",
        "A full mailbox can't send, and soon can't receive.",
    ),
    "onedrive_quota": Words(
        "People are running out of room for their files",
        "person",
        "Ask each one to clear old files, or raise their limit in the SharePoint admin centre.",
        "A full OneDrive stops saving.",
    ),
    "defender_alerts": Words(
        "Security warnings are waiting for somebody to look at them",
        "alert",
        "Give each alert to somebody, check the account or device it names, then say whether it was real.",
        "An alert nobody reads stops nothing.",
    ),
    "phishing_training": Words(
        "People who fell for a practice scam email haven't done their training",
        "person",
        "Remind them, and talk to anybody who keeps being caught.",
        "They're the likeliest to be caught by a real one.",
    ),
    "admin_access_reviews": Words(
        "Nobody regularly checks who has administrator rights",
        "",
        "Set up an access review of admin roles every quarter, with a named reviewer.",
        "Rights given for one job are kept for years.",
    ),
    "guest_access_reviews": Words(
        "Nobody regularly checks which outsiders still have access",
        "",
        "Set up an access review of guests every quarter, answered by each group's owners.",
        "Guests keep access long after the work ends.",
    ),
    "antivirus_on": Words(
        "Virus protection is off or out of date on some computers",
        "computer",
        "Turn protection on and keep it current with an Intune antivirus policy. If another product protects them, "
        "check it there, then accept the risk.",
        "Nothing would stop a harmful file on them.",
    ),
    "software_attacks": Words(
        "Programs have a fault that attackers are already using",
        "program",
        "Install the update on every device that Software weaknesses lists, and turn on automatic updates.",
        "These faults are being used in real attacks.",
    ),
    "software_supported": Words(
        "Programs are too old to be fixed any more",
        "program",
        "Move to a version its maker still supports, or remove it. Software weaknesses says where it is.",
        "New faults in it are never put right.",
    ),
    "dlp_test_mode": Words(
        "Rules meant to stop sensitive data leaving are only being tested",
        "policy",
        "Look at what each policy would have stopped, then turn it on, or delete it.",
        "In test mode it stops nothing.",
    ),
    "azure_server_backup": Words(
        "Servers aren't backed up properly",
        "server",
        "Turn on Azure Backup for those without it, and find out why the others failed. If another product backs one "
        "up, check it works, then accept the risk.",
        "What's on them couldn't be brought back.",
    ),
    "azure_open_to_internet": Words(
        "Servers can be reached by anybody on the internet",
        "server",
        "Close the port in the network security group, and use Azure Bastion, a VPN or named addresses instead.",
        "Attackers find open servers within hours.",
    ),
}
