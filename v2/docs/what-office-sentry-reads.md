# What Office Sentry reads in your Microsoft 365

This page is for the owner of a business, or their IT contact, who has been
asked by their IT provider (MSP) to approve access for **Office Sentry**. It
explains what you are approving, what it can and can't see, where the
information goes and how to take the access away again.

> **In short.** Your MSP asks a Global Administrator to approve one app,
> usually called *Office Sentry (read-only)*. It reads your Microsoft 365
> settings, accounts, licences and sign-in records each night and can't
> change anything. They may also ask you to give that app the Global Reader
> role, so mailbox settings can be read too. It never opens email, files or
> chats, although Microsoft's permission to list your files
> [would allow opening them](#what-office-sentry-never-opens), and you can remove it yourself at any time
> ([How to remove access](#how-to-remove-access)).

Words used on this page:

- **Tenant**: your organisation's Microsoft 365 account, with all its users,
  mailboxes and settings.
- **Microsoft Graph**: the official Microsoft service that programs use to
  read information from Microsoft 365.
- **Permission**: a specific thing Microsoft lets a program do, such as "read
  the list of users". A program can only do what its permissions allow.
- **Consent**: your approval for a program to use its permissions in your
  tenant. Only a Global Administrator (or a Privileged Role Administrator)
  can give it for the whole organisation.

## What Office Sentry is

Office Sentry is a reporting tool your MSP runs. Every night it reads the
security and licence settings of your Microsoft 365 tenant and turns them into
reports: a monthly security and licensing review, lists of things to fix, and
detail reports on mailboxes, apps, sign-in policies, email domains, guests and
devices.

Through the day, about every 15 minutes, it also reads what your MSP should hear about soon: changes your admins make,
risky users and risk detections, and Microsoft Defender alerts. It's the same read-only access, and your MSP can choose to
read at night only.

If you have Entra ID P1, it reads new sign-ins about as often. They're the same sign-ins it has always read at night, kept for
the same time.

It reads which Microsoft 365 services Microsoft says are having trouble at the same times.

It connects as a program (an "app"), not as a person. It signs in with a
certificate that your MSP holds, not with anybody's password.

## Read-only by design

Office Sentry is built so that it can't change anything in your tenant.

- **It asks only for read permissions.** Every permission in the table below
  has `.Read` in its name (such as `User.Read.All`, `MailboxSettings.Read` or
  `Channel.ReadBasic.All`), except `Exchange.ManageAsApp`, which is explained
  under [Exchange Online](#exchange-online-and-the-global-reader-role).
  Microsoft Purview has a permission of the same name, explained there too.
- **The program can only read.** The part of Office Sentry that talks to
  Microsoft Graph has no way to send changes: it can only make "GET" (read)
  requests. The only other request it makes is to Microsoft's login service,
  to sign in.
- **Exchange commands are limited to a fixed list.** Exchange Online's admin
  service uses the same kind of request for reading and for changing things,
  so Office Sentry refuses to run any command that isn't on its list. Every
  command on the list starts with `Get-` (Exchange's word for "show me"):

  `Get-AcceptedDomain`, `Get-AdminAuditLogConfig`, `Get-AntiPhishPolicy`, `Get-AntiPhishRule`, `Get-ATPProtectionPolicyRule`,
  `Get-CASMailbox`, `Get-DistributionGroup`, `Get-DistributionGroupMember`,
  `Get-EOPProtectionPolicyRule`, `Get-HostedContentFilterPolicy`, `Get-HostedContentFilterRule`,
  `Get-HostedOutboundSpamFilterPolicy`, `Get-InboundConnector`, `Get-InboxRule`, `Get-Mailbox`,
  `Get-MailboxPermission`, `Get-MailboxStatistics`, `Get-MailTrafficSummaryReport`,
  `Get-MalwareFilterPolicy`, `Get-MalwareFilterRule`, `Get-MessageTraceV2`, `Get-MobileDevice`,
  `Get-MobileDeviceStatistics`, `Get-OrganizationConfig`, `Get-OutboundConnector`, `Get-Recipient`,
  `Get-RecipientPermission`, `Get-RemoteDomain`, `Get-SafeAttachmentPolicy`, `Get-SafeAttachmentRule`,
  `Get-SafeLinksPolicy`, `Get-SafeLinksRule`, `Get-TransportConfig`, `Get-TransportRule`.
  From 2.27 also `Get-RoleGroup` and `Get-RoleGroupMember`, which return
  Exchange's own admin groups, what each allows and who is in it.

  From 2.29 also `Get-ActiveSyncDeviceAccessRule`, `Get-ActiveSyncOrganizationSettings`,
  `Get-ApplicationAccessPolicy`, `Get-ArcConfig`, `Get-AuthenticationPolicy`,
  `Get-BlockedConnector`, `Get-BlockedSenderAddress`, `Get-DkimSigningConfig`,
  `Get-DynamicDistributionGroup`, `Get-ExternalInOutlook`, `Get-HostedConnectionFilterPolicy`,
  `Get-HostedOutboundSpamFilterRule`, `Get-JournalRule`, `Get-MailContact`, `Get-MailFlowStatusReport`,
  `Get-MailTrafficPolicyReport`, `Get-MailUser`, `Get-MobileDeviceMailboxPolicy`,
  `Get-OrganizationRelationship`, `Get-OwaMailboxPolicy`, `Get-QuarantinePolicy`,
  `Get-ReportSubmissionPolicy`, `Get-RetentionPolicy`, `Get-RetentionPolicyTag`, `Get-SharingPolicy`
  and `Get-TenantAllowBlockListSpoofItems`. They return email settings: what webmail and phones may do,
  who may forward mail outside, how long mail is kept, what's allowed past the filter, what people can
  do with held mail, how much of a calendar may be shared, dynamic lists and the outside contacts in
  your address book (their names and addresses, not their phone numbers). `Get-BlockedSenderAddress`
  names mailboxes Microsoft has stopped from sending. `Get-DkimSigningConfig` says when each domain's
  signing key was made and how long it is; Office Sentry never keeps the key. The two reports are
  Microsoft's daily counts of mail and of how often each mail flow rule was used, with no sender or
  recipient.

  None of these return the contents of any email. `Get-MailboxStatistics`
  returns a mailbox's size and number of items, and `Get-CASMailbox` returns
  which ways of connecting (such as POP, IMAP and SMTP AUTH) a mailbox allows.
  `Get-MobileDevice` and `Get-MobileDeviceStatistics` return the phones and
  tablets that sync with each mailbox (model, operating system, access state
  and when each last synced). `Get-MessageTraceV2` is Exchange's message trace,
  which lists each message's sender, recipients, subject and time. Office
  Sentry keeps only counts from it: how many messages each distribution list
  received per day and when the last one arrived, and how many messages each
  of the tenant's domains received, sent and delivered, sent to Junk,
  quarantined or failed per day. It never keeps subjects, senders or
  recipients. `Get-MailTrafficSummaryReport` returns Microsoft's own summary
  of the 20 people who got the most spam and phishing in the last 30 days:
  their addresses and how many such messages each got. `Get-TransportRule`
  returns the organisation's mail flow rules (their conditions, actions and
  exceptions, and the addresses a rule sends copies to), and the connector,
  policy and rule cmdlets return how mail is routed and filtered: the anti-spam,
  anti-phishing, anti-malware, Safe Links and Safe Attachments settings and whom
  each policy applies to. Office Sentry keeps the settings it reports on, cuts
  free text such as a disclaimer short, and only counts the people an
  anti-phishing policy protects from impersonation. The Safe Links, Safe
  Attachments and `Get-ATPProtectionPolicyRule` commands are only run for
  clients with Defender for Office 365. `Get-AdminAuditLogConfig` returns
  whether your Microsoft 365 audit log is recording; Office Sentry keeps only
  that yes or no.

  `Get-QuarantineMessage` is on the list too. It returns the mail Microsoft held
  back in the last 30 days. Office Sentry keeps counts from it: how many messages
  of each kind (phishing, malware, spam and so on) each person was sent per day.
  For a message someone asked to have released, and for phishing or malware that
  was released, it also keeps who sent it, who it was to, the policy that held
  it, when it arrived and when it's deleted. It never keeps a subject. It
  never opens a quarantined message, although the Global Reader role
  [would allow that](#what-office-sentry-never-opens), and it can't release or
  delete one.

  Five more are for the report on what email protection stopped.
  `Get-MailTrafficATPReport` returns how many messages Microsoft caught each day,
  as what (phishing, malware or spam) and by which kind of detection. It's counts
  only, with no message, sender or recipient. `Get-SafeLinksAggregateReport`
  returns how many links people clicked and how many were blocked.
  `Get-SafeLinksDetailReport` lists clicks one by one. Office Sentry asks only for
  the clicks that were blocked, or that went ahead before or despite a warning,
  never for ordinary ones. It keeps who clicked, when, in which app, what
  happened and the link's domain. The report covers the last 90 days, and older
  collections are kept as described in [how long it is kept](#how-long-it-is-kept).
  It never keeps the full link, the message or its sender. These two are only run for clients with Defender for
  Office 365. `Get-ConfigAnalyzerPolicyRecommendation` returns the email
  protection settings weaker than Microsoft's Standard and Strict presets.
  `Get-TenantAllowBlockListItems` returns the senders, links, files and addresses
  someone has allowed past the filter or blocked. Office Sentry keeps each
  allowed one with its note, dates and who changed it, and only counts the
  blocked ones.

  From 2.29, unless [the extra detail](#the-extra-detail) is switched off for you, four of these reports say more. The blocked
  entries are kept too, without their notes. So are the names of your own people that an anti-phishing policy
  protects from impersonation. Two more commands are run: `Get-SpoofIntelligenceInsight` returns who has sent email
  with a faked address, how much of it and whether it was let in, and `Get-User`, asked only for priority accounts,
  returns who they are. Office Sentry keeps the sign-in name and account ID, and nothing else about them. People from outside are
  only counted, and only the latest nightly reading is kept.

  Nine commands ask Microsoft Purview, Microsoft's data protection service, for
  the *Data protection* and *Ready for Copilot* reports. `Get-DlpCompliancePolicy`
  and `Get-DlpComplianceRule` return the data loss rules: where they apply, what
  they look for (such as card numbers) and what they do. `Get-Label`,
  `Get-LabelPolicy` and `Get-AutoSensitivityLabelPolicy` return the sensitivity
  labels and who is given them. `Get-RetentionCompliancePolicy`,
  `Get-RetentionComplianceRule` and `Get-ComplianceTag` return how long things are
  kept. `Get-ProtectionAlert` returns the alerts that are set up and who they
  email. They return the rules, never the files, emails or messages the rules
  protect, and never which file or person broke one. Office Sentry keeps the
  names of the policies, rules and labels, their settings, and the people, groups
  and sites each one names, at most 50 of each.

The only things Office Sentry ever creates or changes are its own apps, all
registered in your **MSP's** tenant:

- **Office Sentry (read-only)**, the one that reads your tenant. It's created
  once, and updated when a new release asks for more permissions.
- **Office Sentry sign-in**, if your MSP uses it, which people sign in to
  Office Sentry with. It can't read anything in your tenant: it only learns
  the name and sign-in address of whoever signs in with it.
- **Office Sentry audit log**, if you approve it ([below](#the-audit-log-if-you-approve-it)). If your MSP made it before Office Sentry 2.31, it's called "Office Sentry audit log add-on".
- **Office Sentry for Defender (read-only)**, if you have Defender for Endpoint and approve it ([below](#the-defender-app-if-you-approve-it)).

Your MSP may also send report emails through an app of their own that can
send mail from their mailbox; it has no access to your tenant either.

Office Sentry never creates or changes anything in your tenant. Approving
consent makes Microsoft add the app to your *Enterprise applications* list,
and deleting it from there is how you remove access.

## The permissions you are approving

The Microsoft consent page shows these permissions, in Microsoft's wording,
before you approve. All of
them are *application* permissions: they apply to the whole tenant, not to one
person's account, which is why a Global Administrator has to approve them.

A permission often covers more than Office Sentry uses. The table says what it
uses each one for, and [What Office Sentry never opens](#what-office-sentry-never-opens)
says where the difference matters.

"Used by" names the Office Sentry reports that rely on the permission. The
*Monthly Security & Licensing Review* and the *insurance evidence pack* are
built from the checks, so they use all of the information below.

| Permission | What Office Sentry reads with it | Why it's needed | Used by |
|---|---|---|---|
| `Organization.Read.All` | Your organisation's name, domains and subscriptions (which licences you've bought and how many are in use). | To know which licences you have, so it only runs checks your licences support, and to work out unused licences. | Licence waste; Licences and subscriptions; Hybrid identity; email domain checks (to know your domains). |
| `User.Read.All` | Every user and guest account: name, email address, department, job title, office, city, country, company, employee ID, employee type and manager, whether it's enabled, which licences it holds and whether each was assigned directly or through a group (with any assignment error), its usage location (country), when its password was last changed and whether it's set to never expire. Never the password itself. | Account and licence checks, and password age. | Licence checks; Licences and subscriptions; Licence waste; Licence changes; All users; inactive accounts; guests; shared mailboxes; Passwords and sign-in methods. |
| `AuditLog.Read.All` | Sign-in and audit records. Office Sentry reads the date each account last signed in, Microsoft's MFA registration summary and when each app connected to your tenant last signed in. It also reads the sign-in log and the directory audit log (changes made in Entra ID, such as new admins, password resets and changed policies) and keeps them beyond the 30 days Microsoft does: **every sign-in**, with the account, app, kind of client, IP address, country, city, device operating system, result, whether MFA was used and any risk Microsoft saw; a **daily summary** per account, app and country; and **every directory audit event** as Microsoft records it. See [how long it is kept](#how-long-it-is-kept). | To find accounts nobody uses, accounts without MFA, sign-ins that can't use MFA, password guessing, sign-ins from unusual places and admin changes, and to look back at what happened when something goes wrong. Sign-in records need Entra ID P1. | Inactive accounts; MFA coverage; Legacy sign-ins; Sign-in activity; Admin activity; Activity history; Unused apps. |
| `UserAuthenticationMethod.Read.All` | Which kinds of sign-in method each user has registered, such as the Authenticator app, a passkey or a phone number, and whether they've set up self-service password reset. Not the codes or secrets. Microsoft's answer can include phone numbers, which Office Sentry doesn't keep. | MFA registration, for tenants without Entra ID P1, and how strong each person's sign-in is. | MFA coverage; Passwords and sign-in methods. |
| `Directory.Read.All` | Directory information: groups and their members (and which licences a group hands out, and the rule of a dynamic group), whether each team is archived and what its members and guests may change, devices, which apps users have agreed to, each subscription's status, trial flag and next renewal or end date, and your domains with their password expiry policy. It also reads the recycle bin: users deleted in the last 30 days (name, sign-in name, job title, department and the licences they held) and deleted Microsoft 365 groups. | Which accounts a sign-in policy covers, device records, app consents, subscription renewals, password expiry, and what can still be restored. | Conditional Access coverage; Devices; Apps and consents; Licences and subscriptions; Passwords and sign-in methods; Groups and Teams; Group membership; Empty, nested and dynamic groups; Hybrid identity; Deleted users and groups; Administrative units; Teams channels, guests and apps. |
| `RoleManagement.Read.Directory` | Who holds each admin role, including roles that can be activated on demand (PIM). | Admin account checks. | Admins and roles; Conditional Access coverage; Administrative units; AI agents. |
| `Policy.Read.All` | Sign-in policies (Conditional Access, Security Defaults, which sign-in methods such as passkeys or text messages are allowed and for whom) and organisation-wide settings for guests and app consent. | MFA and legacy sign-in checks; sign-in method settings; guest and consent settings. | MFA checks; Conditional Access coverage; Passwords and sign-in methods; Guests and sharing; Tenant settings; the app consent check. |
| `Application.Read.All` | Apps connected to your tenant, what they've been allowed to do, when app secrets or certificates expire, and the dates and IDs of any secret or certificate added to a supplier's app in your tenant. Not the secrets themselves. | To list third-party apps with access to your data and expiring app credentials. | Apps and consents; AI agents. |
| `SecurityEvents.Read.All` | Your Microsoft Secure Score and its history. | The Secure Score trend in reports. | Secure Score trend. |
| `DeviceManagementManagedDevices.Read.All` | Devices managed by Intune: name, operating system, whether they're compliant, encrypted and checking in, and their main user. | Device checks. Needs an Intune licence. | Devices. |
| `SharePointTenantSettings.Read.All` | SharePoint's organisation-wide sharing settings (for example whether "anyone" links are allowed). Not sites or files. | The external sharing check. | Guests and sharing; Tenant settings. |
| `Sites.Read.All` | The list of SharePoint sites, their subsites, libraries and OneDrives, and for each file and folder its name, location, size (including older versions), version number, when it was last changed and by whom, and who it's shared with. Recycle bin item names and sizes. **Never** what's inside the files, although this permission [would allow it](#what-office-sentry-never-opens). | To show which files are shared outside the organisation, and what fills SharePoint storage so it can be cleaned up, and who owns and can reach each site. | Shared files; File and folder permissions; OneDrive; SharePoint storage; Site access. |
| `MailboxSettings.Read` | Mailbox settings: inbox rules, and whether an automatic reply (out of office) is on, for when, whom it answers, and the first 300 characters of its message. **Not** emails. | Inbox rules that forward or hide mail are a common sign of a hacked mailbox; automatic replies show who is away and what the reply tells people outside. | Mail forwarding; Inbox rules; Automatic replies. |
| `Reports.Read.All` | Microsoft 365 usage reports: for each person, when they last used email, Teams, OneDrive, SharePoint and the Office apps, on which platforms, where Office is installed, and how many emails, Teams messages, calls and meetings they had. Copilot use per app and the daily Copilot counts, and which mail apps and Outlook versions each person connects with. Storage and activity per SharePoint site and OneDrive, and when each team and Microsoft 365 group was last used. **Not** what's in any email, chat or file. | To show who actually uses what they're licensed for, suggest cheaper licences, and report SharePoint and OneDrive storage. If your tenant hides names in usage reports, Office Sentry shows codes instead. | Microsoft 365 usage; Licence right-sizing; SharePoint sites; OneDrive; Groups and Teams; Teams channels, guests and apps; Microsoft 365 Copilot; Outlook and mail apps. |
| `IdentityRiskyUser.Read.All` | Accounts Entra ID Protection has flagged as risky: sign-in name, display name, risk level, risk state, why (for example a secure password reset) and when it last changed. Office Sentry keeps the accounts at risk now and those resolved in the last 90 days. Needs Entra ID P2. | To show accounts Microsoft thinks someone else may be using, so they can be checked with the person. | Risky users; the risky users check; the account page. |
| `Channel.ReadBasic.All` *(new in 2.2)* | The names, creation dates and kinds of the channels in each team (standard, private, shared). **Not** the messages in them. | A Teams report of every team's channels, including private and shared ones. | Teams channels, guests and apps. |
| `ChannelMember.Read.All` *(new in 2.2)* | Who is a member or owner of each private and shared channel, and whether they're a guest or from another organisation. | To show who can see private and shared channels, guests and people outside the organisation first. | Teams channels, guests and apps. |
| `TeamsAppInstallation.ReadForTeam.All` *(new in 2.2)* | Which apps are added to each team, and their versions. | So apps nobody expected stand out. | Teams channels, guests and apps. |
| `ReportSettings.Read.All` *(new in 2.2)* | One setting: whether your usage reports hide people's names. | So usage reports say names are hidden by your setting, instead of showing codes without explanation. | Microsoft 365 usage; Licence right-sizing. |
| `PrivilegedEligibilitySchedule.Read.AzureADGroup` *(new in 2.2)* | Who can activate membership of a group with Privileged Identity Management (PIM for groups), and until when. | Admin rights can come through such a group; the admin checks count those people too. | Admins and roles (people who can make themselves a member of a group holding an admin role, listed as eligible). Needs Entra ID P2. |
| `BitlockerKey.ReadBasic.All` *(new in 2.2)* | Whether each device has a BitLocker recovery key saved in Entra ID, and when. **Never** the key itself. | So a lost or locked computer can be recovered: devices without a saved key are listed. | Devices (BitLocker recovery keys); the BitLocker recovery key check. |
| `DeviceManagementConfiguration.Read.All` *(new in 2.2)* | Intune configuration and compliance policies, such as firewall, screen lock, encryption and update settings, and which devices they apply to. | To show what each compliance policy requires, which platforms have none, update rings and endpoint security policies, and who each applies to. | Intune policies; the compliance policy coverage check. Needs an Intune licence. |
| `DeviceManagementApps.Read.All` *(new in 2.2)* | Intune app protection policies and the apps Intune deploys, with their versions. | To show whether company data in apps on phones (including personal ones) is protected by a PIN and kept inside managed apps. | Intune policies (app protection). Needs an Intune licence. |
| `Sites.Read.All` on **Office 365 SharePoint Online** *(new in 2.2)* | Who is in each site's SharePoint groups, and which lists and subsites have permissions of their own, and how many older versions of a file each library keeps (it needs the app's certificate). **Not** who holds which permission level: SharePoint only tells that to an app with full control of every site, which Office Sentry never asks for. Microsoft lists it under SharePoint, separately from Microsoft Graph's permission of the same name. **Never** what's inside the files, although this permission [would allow it](#what-office-sentry-never-opens) too. | Graph doesn't say who is in SharePoint's own groups, so without it "who has access to this site" is incomplete. | Site permissions; SharePoint storage; the guests with full control check. Until it's approved, Site permissions says it's waiting for it. |
| `DeviceLocalCredential.ReadBasic.All` *(new in 2.4)* | Whether each computer backs up its local administrator password in Entra ID with Windows LAPS, when it last did and when the password next changes. **Never** the password itself. | A local admin password that's the same on every computer, or never changes, lets one leak open them all: computers without a backup are listed. | Devices (Local admin passwords); the Windows LAPS check. |
| `SecurityAlert.Read.All` *(new in 2.4)* | Alerts Microsoft Defender raised: title, severity, status, who it's assigned to, which service raised it, when, what it turned out to be, and the accounts and devices it names. **Not** the emails, file names or commands behind an alert. What was harmful in it is kept as part of [the extra detail](#the-extra-detail). | So alerts nobody has looked at stand out, without signing in to the Defender portal. | Security alerts; the Defender alerts check. Not offered in Microsoft 365 operated by 21Vianet. |
| `SecurityIncident.Read.All` *(new in 2.4)* | Defender's incidents, which group related alerts: name, severity, status, who it's assigned to and when. | So one attack shows once, with whoever is dealing with it. | Security alerts. Not offered in Microsoft 365 operated by 21Vianet. |
| `ServiceHealth.Read.All` *(new in 2.4)* | Whether each Microsoft 365 service is working, and the outages and advisories Microsoft reports for your tenant: title, service, status and dates. | So a problem on Microsoft's side is known before anyone spends time troubleshooting it. | Service health. |
| `ServiceMessage.Read.All` *(new in 2.4)* | Microsoft's message centre posts for your tenant: title, services, category, whether it's a major change and any date to act by. **Not** the post's text. | So a change with a deadline, such as a feature retiring, is seen before the deadline passes. | Service health. |
| `AgentIdentity.Read.All` *(new in 2.6)* | The AI agents that have their own identity in Entra ID (Microsoft Entra Agent ID): name, whether it's switched on or Microsoft has switched it off, which app made it and from which blueprint, when, and its tags. **Not** what an agent does, or anything anyone asks it. | Agents act on their own, so one that can read mail or files or holds an admin role should be known about. What each was given comes from `Application.Read.All` and `RoleManagement.Read.Directory`. | AI agents. |
| `IdentityRiskEvent.Read.All` *(new in 2.8)* | Each risk Entra ID Protection detected on a sign-in or an account: what kind (such as an unfamiliar place, a leaked password or password spraying), how risky, whether it's still open, when, the account, IP address and place. **Never** passwords. | Risky users says *who* is at risk; this says *why*, so the right fix is clear (a leaked password needs a reset, an unfamiliar place a word with the person). | Risk detections. Needs Entra ID P2. Not offered in Microsoft 365 operated by 21Vianet. |
| `AccessReview.Read.All` *(new in 2.8)* | Your access reviews: what each one reviews (guests, admin roles, groups or apps), who reviews it, how often, when each round ran and the decisions reviewers made. | Many standards ask for access to be reviewed regularly; this shows whether reviews run and whether anyone acts on them. | Access reviews; the access review controls in the evidence packs. Needs Entra ID P2 or ID Governance. |
| `PrivilegedAssignmentSchedule.Read.AzureADGroup` *(new in 2.8)* | For a group that holds an admin role, whether each person's membership is permanent or time-limited (Privileged Identity Management for groups), and when it ends. | Admin rights that run out on their own are safer than permanent ones; the admin reports show which is which. | Admins and roles. Needs Entra ID P2. |
| `DeviceManagementRBAC.Read.All` *(new in 2.8)* | Intune's own admin roles (such as Help Desk Operator or a custom role), what each allows, and which groups hold them over which devices and users. | Someone can manage devices through an Intune role without holding any admin role in Entra ID. | Intune admins. Needs an Intune licence. |
| `AttackSimulation.Read.All` *(new in 2.8)* | Your phishing simulations and training in Microsoft Defender (Attack simulation training): when each ran and who clicked, reported it or finished the training. **Never** anyone's email. | Evidence that staff are trained to spot phishing, which insurers and Cyber Essentials ask about, and who needs more help. | Phishing simulations and training. Needs Defender for Office 365 Plan 2 (in Microsoft 365 E5, or an add-on). Offered in the commercial cloud only. |
| `DeviceManagementServiceConfig.Read.All` *(new in 2.8)* | Computers registered for Windows Autopilot (serial number, make, model, group tag and whether they've been set up) and Intune's enrolment settings, such as which platforms may enrol and whether personal devices may. | Computers that were bought but never set up, and personal devices enrolling without anyone deciding they may. | Autopilot and enrolment. Needs an Intune licence. |
| `CloudPC.Read.All` *(new in 2.8)* | Your Windows 365 Cloud PCs: name, who each belongs to, its plan and size, its status and when someone last signed in to it. **Never** what's on it. | Cloud PCs are paid for each month, so ones nobody uses are licence waste. | Windows 365 Cloud PCs. Not offered in US Government DoD or Microsoft 365 operated by 21Vianet. |
| `Exchange.ManageAsApp` | Lets the app use Exchange Online's admin commands. Office Sentry only runs the `Get-` commands listed above. | Mailbox forwarding, who has access to which mailbox, shared mailboxes, mailbox sizes, holds and archive mailboxes, how large a message each mailbox takes and who may write to it, which protocols each mailbox allows, phones and tablets syncing mail, distribution lists and how much mail they get, how much mail each domain sends and receives, organisation mail settings, whether the Microsoft 365 audit log is on, mail flow rules and connectors, the spam, phishing and malware filtering policies, and who is in Exchange's own admin groups. Works only with the Global Reader role (below). | Mail forwarding; Mailbox permissions; Shared mailboxes; Mailbox size; Mailbox size trend; Mailbox holds and archiving; Mobile devices; Distribution lists; Mail flow by domain; Mail rules and protection; Legacy sign-ins; Admins and roles; email checks. |
| `TeamsTelephoneNumber.Read.All` *(new in 2.10)* | Your Teams phone numbers: the number, its kind (such as a Microsoft calling plan or your own provider), its country or city, and who has it. | Numbers are paid for or reserved whether anyone uses them; this shows the spare ones and those left with people who have gone. | Phone numbers. Not offered in US Government GCC High or DoD, or Microsoft 365 operated by 21Vianet. |
| `CallRecord-PstnCalls.Read.All` *(new in 2.10)* | Teams' log of calls to and from outside phone numbers: when, how long, what kind and what each cost. Added up by month as it's read; the log itself isn't kept, but totals for each person are, for three months unless you change it. **Not** calls or meetings inside Teams, and never what was said. | What phone calls cost, by month and by person. | Phone calls. Not offered in Microsoft 365 operated by 21Vianet. |
| `Exchange.ManageAsApp` on **Microsoft Exchange Online Protection** *(new in 2.10)* | The data protection rules in Microsoft Purview: data loss, sensitivity label, retention and alert rules. Microsoft gives it the same name as Exchange's permission above, and nothing narrower. Office Sentry only runs the nine `Get-` commands listed above, and the Global Reader role can't change anything. **Not** your files, messages or what a rule found. | Purview's rules aren't in Microsoft Graph. | Data protection; Ready for Copilot. |

From Office Sentry 2.4, `Policy.Read.All` also reads the cross-tenant access settings (what other organisations' people can do in your tenant, and whether their MFA and devices are trusted) and Conditional Access named locations, for *Trusted organisations and locations*, and `DeviceManagementManagedDevices.Read.All` also reads which apps Intune has found on managed devices and how many devices have each, for *Installed apps*. No new permissions.

From Office Sentry 2.10, `DeviceManagementManagedDevices.Read.All` also reads, for each computer Intune manages: its serial number and storage; whether Microsoft Defender Antivirus is on, up to date and scanning; the threats it found (the threat's name and what happened to it, **not** the file or where it was); and, where the client uses Endpoint analytics, whether it can run Windows 11, how long it takes to start, and how often it restarted or crashed. For *Laptop replacement plan* and *Laptop protection*. No new permission.

From Office Sentry 2.10, four permissions you've already approved read a little more. `RoleManagement.Read.Directory` also reads what each admin role asks for when someone activates it (approval, MFA, a reason, and for how long), for *Admins and roles*. `DeviceManagementServiceConfig.Read.All` also reads when Intune's Apple push certificate, app purchase tokens and enrolment tokens run out, and the Apple account each was made with, for *Coming up* and *Autopilot and enrolment*. **Never** the certificate or the token itself. `Directory.Read.All` also reads whether a dynamic group that takes its members from other groups has moved to Microsoft's replacement for that rule, and `Exchange.ManageAsApp` whether Exchange Web Services is still on and which apps may use it, both for *Microsoft deadlines*. No new permission.

From Office Sentry 2.13, `AuditLog.Read.All` and `Policy.Read.All` together also read which Conditional Access policies applied to each sign-in and how each came out (met, asked for more, or stopped), including policies you're only trying out. It's kept with the sign-in, for as long as the sign-in is, and counted into *Conditional Access in practice*: what each policy did, and who it stopped or would stop. No new permission.

From Office Sentry 2.15, four permissions you've already approved keep a little more, mostly because Microsoft deletes it after 30 to 90 days. No new permission.

- `AuditLog.Read.All`: with each sign-in, the session it belongs to, Microsoft's number for the request and for the token it gave (**not** the token itself, which can't be worked out from it), the device's ID and whether your organisation manages it and it meets your rules, the browser and system it said it was (its user agent), the network provider's number, and how the person proved who they are (such as a code typed on another device). It's kept for as long as the sign-in is. With each admin change, it also keeps Microsoft's ID for the person who made the change and for what was changed, so a renamed account can still be recognised.
- `SecurityEvents.Read.All`: which Secure Score recommendations changed on each day, and what Microsoft said about each. It names no one.
- `Directory.Read.All`: with each device, the ID and sign-in name of the person who set it up (who registered or joined it). That's **not** always who uses it now.
- `DeviceManagementManagedDevices.Read.All`: Microsoft's ID for the person who uses each device, beside the name it already keeps, so a device still belongs to the same person when their name changes.

Office Sentry also keeps each time a problem it found was fixed and came back, not only the last time, and whether it was put right, went away with the account or device, or is no longer checked.

From Office Sentry 2.18, three permissions you've already approved read a little more, for *Devices* and *Hybrid identity*. No new permission.

- `DeviceManagementConfiguration.Read.All`: which compliance settings each device fails, only when a device isn't compliant. Microsoft's answer also names the person signed in to the device; that's **not** kept.
- `DeviceManagementManagedDevices.Read.All`: the day Intune's management certificate on each device runs out, and when a device's grace period to become compliant ends.
- `Directory.Read.All`: only where accounts are synced from Active Directory, the accounts, groups and contacts whose address clashes with another's: their name, the address, and since when.

From Office Sentry 2.25, permissions you've already approved read a little more, for *Microsoft's security baseline*. No new permission.

- `Policy.Read.All`: your policies on what apps may add, such as new passwords, and which organisations an app may be open to.
- `Application.Read.All`: with each of your own apps, whether people from other organisations can sign in to it.
- `SharePointTenantSettings.Read.All`: whether SharePoint still accepts old sign-ins from apps.
- `DeviceManagementRBAC.Read.All`: which Intune changes need a second admin's approval, and how many groups can approve them. **Not** the requests themselves.
- `DeviceManagementServiceConfig.Read.All`: the notices people get when a device is enrolled in their name, and whether everyone gets them.
- `DeviceManagementConfiguration.Read.All`: whether a device with no compliance policy counts as compliant.

From Office Sentry 2.25, `AuditLog.Read.All` keeps two more things, so a setting can be compared with what happened. No new permission.

- With each sign-in, whether it was to your own Microsoft 365 or to another organisation's.
- Who registered an app, made a group or invited a guest themselves in the last 30 days, how often, and the names of what they made. These come from the audit events it already keeps, and are kept as long as those are.

It also keeps, for the last 30 days, who signed in without the MFA, managed device or device code policy that's meant for them.

From Office Sentry 2.29, permissions you've already approved read a little more, for the detailed reports in your MSP's report library. No new permission.

- `Organization.Read.All`: which partner created each subscription, and the contacts your organisation has set for technical, security and privacy notices, with whether a security phone number is set (**never** the number).
- `User.Read.All` and `Directory.Read.All`: which services are switched off inside each licence a person holds or a group gives.
- `Reports.Read.All`: with each person's calls and meetings, for how long, and with audio, video or screen sharing on; which devices they used Teams on; the names of other organisations they share Teams channels with; how many files they opened, synced and shared, and how many SharePoint pages they visited; and whether they used Viva Engage. How many people used each service each day. For each team, how many channels are used, and how many guests and people from other organisations take part. Time in meetings is only ever shown added up for a group of people.
- `Sites.Read.All`: for each library, how many files there are of each kind, age and size (counts only). It's also used to point out shared files whose names suggest passwords, pay, health or other private papers, going by the name alone.
- `SharePointTenantSettings.Read.All`: who can create sites, signing out when idle, syncing, storage limits, and how long a deleted person's OneDrive is kept.
- `Channel.ReadBasic.All`: whether each channel is archived, and whether it has an email address (**not** the address).
- `TeamsTelephoneNumber.Read.All`: whether each number has an emergency address (**not** the address), whether it's being moved from another provider, and what it can be used for.
- `SecurityEvents.Read.All`: what each Secure Score recommendation guards against, whether your organisation marked it as ignored or covered elsewhere, with who did and when, and Microsoft's averages for other organisations.
- `SecurityAlert.Read.All`: what Defender did about each alert by itself, when it first happened, the attack methods, and any malware or attacker Microsoft named.
- `SecurityIncident.Read.All`: Microsoft's priority for each incident.

- `DeviceManagementManagedDevices.Read.All`: how each device was enrolled, its category and enrolment profile, whether an iPhone or iPad is supervised, a phone's mobile network and security patch, whether a phone security app says it's at risk, and which version of Microsoft Defender Antivirus each computer has. **Never** what an admin last did to a device, which can include a phone's new passcode: Office Sentry names the fields it wants, and that isn't one.
- `DeviceManagementApps.Read.All`: the apps your Intune sends out, who each is installed for, offered to or removed from, how many Apple licences were bought and used, and which phone apps each app protection policy covers. For settings pushed into apps, what each setting is called, **not** what it's set to.
- `DeviceManagementServiceConfig.Read.All`: how many devices each person may enrol, what a new computer waits for while it sets itself up, and your Windows Hello rules, with who gets each.
- `DeviceManagementConfiguration.Read.All`: what each setting written by hand in a custom profile is called and its path, **not** its value.
- `Application.Read.All`: how people sign in to each connected app, the name of the site it's on, whether Microsoft has blocked it, whether it's hidden from people, who Microsoft emails before its certificate ends, and which certificate is in use. For apps registered in your Microsoft 365, the permissions each asks for and the addresses it sends people to after signing in. Anything after a `?` or `#` in an address is **not** kept.
- `Machine.Read.All` and `Vulnerability.Read.All`, if you approved the Defender app: how risky and how exposed Defender says each device is, and each known weakness once, with how many devices have it.

From Office Sentry 2.10, *Software weaknesses* reads four lists from Microsoft Defender for Endpoint, if you have it: your devices (name, system, when each last reported and whether it's set up with Defender), the software on each one and when support for it ends, the known weaknesses in that software, and what Microsoft recommends. Defender for Endpoint has its own Microsoft service address and its own read-only permissions, and Office Sentry can only make "GET" (read) requests to it. Defender's lists also say where each program is installed, which can include a person's name; Office Sentry **doesn't keep** that, nor your devices' network addresses.

From Office Sentry 2.13, two permissions you've already approved read a little more, for *Routes to admin*, the report on who could end up with admin rights. `Application.Read.All` also reads who owns each app that holds an admin role or could give someone one, and who owns the apps among those owners (their name and sign-in name). `PrivilegedEligibilitySchedule.Read.AzureADGroup` also keeps who can make themselves an owner of a group that holds an admin role, not only a member.

From Office Sentry 2.25, `DeviceManagementManagedDevices.Read.All` also reads which devices have an AI tool installed (such as ChatGPT or Ollama), for *AI tools and agents*: the name of each device your organisation owns, and who uses it. Personal devices, and any whose owner Intune doesn't know, are only counted (readings from before 2.29 also hold their names, for as long as those readings are kept, but the report doesn't show them). Office Sentry doesn't ask which devices have any other app, except for [the extra detail](#the-extra-detail), and then only for computers your organisation owns. The same report uses the apps connected to your tenant and when each was last used, which it already reads. **Never** what anyone asked an AI tool, or what it answered. No new permission.

From Office Sentry 2.27, `Application.Read.All` also reads, for *Apps and consents*, which people and groups each app was given to, where an app isn't open to everyone, and who owns each app registered in your tenant (their name and sign-in name). *Sign-in activity* also says which sign-ins were on a device your organisation doesn't manage, from the sign-in records it already reads. No new permission.

A few things Office Sentry checks come from the **public internet**, not from
your tenant: the SPF, DKIM, DMARC, MTA-STS and TLS-RPT records of your email
domains in public DNS, and, for a domain that publishes an MTA-STS record, its
policy file, fetched over HTTPS from `https://mta-sts.<your domain>/.well-known/mta-sts.txt`
the same way other mail servers fetch it. Anyone on the internet can look
these up; no permission is involved.

If your MSP turns on *domain lookups*, Office Sentry also asks the registry of each of your domain names, over HTTPS, when the
name runs out and who it's registered with. The registry sees the name, the address of your MSP's server and the time, never
your organisation's name or anything from Microsoft 365. Office Sentry keeps the dates, the company the name is registered with
and its name servers, and throws away any contact details in the answer. Your MSP can leave your names out.

Adding a new permission later means a Global Administrator must approve again,
so the list is kept stable, and new permissions arrive together in one release.
Office Sentry 2.2 added the ones marked *new in 2.2*.
Office Sentry 2.4 added the ones marked *new in 2.4*.
Office Sentry 2.6 added the one marked *new in 2.6*.
Office Sentry 2.8 added the ones marked *new in 2.8*.
Office Sentry 2.10 added the ones marked *new in 2.10*.
Until you approve them,
everything else keeps working, and the reports that need them say they're
waiting for your approval. Your MSP sends you the same approval link as before,
with a short "What's new" note saying what each one reads and adds. Within the permissions above, newer versions of
Office Sentry may read more of what a permission allows (for example audit
records under `AuditLog.Read.All`), and keep it for longer, without asking
again. Your MSP's [check catalogue](checks.md) lists exactly which checks use
which data.

Office Sentry 2.10 also uses these permissions to look after you: each night it
checks its **own** app in your tenant. It reads which secrets and certificates
are on it (their names, dates and fingerprints, never the secrets), what it was
allowed to do, and, with Entra ID P1, when and from which address the app
signed in. If anyone else is using it, your MSP is alerted. Nothing about your
people is read for this.

## Exchange Online and the Global Reader role

Microsoft Graph doesn't show mailbox forwarding, mailbox permissions or
organisation mail settings. Those come from Exchange Online's admin service,
which only answers a program that has an admin role in your tenant.

Your MSP will ask you to give the Office Sentry app the **Global Reader**
role. Global Reader is Microsoft's built-in role that can view settings
across Microsoft 365 but can't change any of them. It does not give access to
anyone's mailbox, but it can open mail held in quarantine, which Office Sentry
[never does](#what-office-sentry-never-opens). Office Sentry uses it only for the Exchange
commands listed above.

This step is optional. Without it, the mailbox reports and the email checks
that need Exchange stay empty, and everything else works. Inbox rules are read
through Microsoft Graph instead, so they work either way; only the names of
the folders they move mail to come from Exchange.

**Microsoft Purview** works the same way: its data loss, sensitivity label,
retention and alert rules only answer a program with an admin role, and Global
Reader is enough. Office Sentry keeps a separate list of the nine commands it
may run there, and refuses any other. Without the role, the *Data protection*
report says it couldn't read them.

## What Office Sentry never opens

### What it has no permission to read

- **Email in anyone's mailbox**: messages, attachments or contacts.
  It doesn't have `Mail.Read` or any similar permission.
- **Teams chats and channel messages.**
- **Passwords or MFA secrets**: Microsoft never gives these to any program.
  Office Sentry sees only *which kinds* of sign-in method someone has
  registered.

### What Microsoft's permissions would allow, but it never opens

Some of Microsoft's permissions cover more than Office Sentry uses. For these,
what keeps your information closed is how Office Sentry is built, not
Microsoft.

- **What's inside your files.** `Sites.Read.All` lets an app read every
  document in SharePoint, OneDrive and Teams, including meeting recordings
  saved there, and the pages and lists on every site. Office Sentry needs it
  to list files' names, sizes, dates and sharing: that's how it shows what's shared outside your organisation and
  what fills your storage. It never opens or downloads a file, and never
  reads a page or what's in a list. Microsoft has no
  permission that covers every site and leaves the contents out.
- **Email held in quarantine.** The Global Reader role can preview and download
  the messages Microsoft held back as spam, phishing or malware. Office Sentry
  only lists them, as described [above](#read-only-by-design), and never opens
  one.
- **Meetings in someone's calendar.** It has no calendar permission, but Exchange
  has a troubleshooting command (`Get-CalendarDiagnosticObjects`) that shows a
  mailbox's meetings, and Microsoft doesn't say whether the Global Reader role
  may run it. It isn't on Office Sentry's list, so Office Sentry refuses it.
- **Details in Microsoft's answers.** Some answers hold more than Office Sentry
  needs, such as the phone number someone signs in with, a message's subject, or
  what's behind a Defender alert. It keeps what the table above describes and
  throws the rest away.

This matters if the certificate your MSP holds were ever stolen: whoever had it
could use everything the permissions allow, files included, until your MSP
replaced it or you [removed the app](#how-to-remove-access). Your MSP can tell
you how it's protected, and
[SECURITY.md](../../SECURITY.md#if-a-certificate-or-key-leaks) says what they'd
do. Office Sentry is open source, so anyone can check what it asks Microsoft
for. An automatic test stops a change that would open a file, a quarantined
message or a calendar.

### What it reads about mailboxes

What it does read about mailboxes is settings: forwarding addresses, who can
open or send from a mailbox, and inbox rules. An inbox rule includes its name,
its conditions (for example "subject contains *invoice*" or "from
*someone@example.com*"), any exceptions to them, and what it does (for example
"move to folder" or "forward to"). For rules that move mail, it also reads the name of the
destination folder from the rule in Exchange (`Get-InboxRule`). It never opens
the folder. For a mailbox with an automatic reply (out of office) turned on or
scheduled, it keeps when the reply runs, whether it also answers people outside
the organisation, and the first 300 characters of its message, so your MSP can
see what it tells people.

From 2.29 it also keeps, for each mailbox:

- its other addresses, its time zone and language, and the note Outlook shows people who write to it;
- who may write to it, who approves its mail, and whether a copy is kept of mail sent from it by others;
- how long deleted mail can be got back, which policy tidies old mail, and whether that is paused;
- when a legal hold was placed, by whom and for how long, which only your MSP's staff can see;
- which actions in it are recorded, how big its archive is, and when a shared mailbox was last used;
- which of its custom fields have something in them.

It also lists mailboxes deleted in the last 30 days, mailboxes kept without a licence, and mailbox access
left with deleted accounts. Three things Microsoft sends with these are thrown away: what is written in a
custom field, the reason somebody gave for pausing a tidy-up (only that there is one), and anybody's
working hours.

## The audit log, if you approve it

Your MSP also asks you to approve a separate app, **Office Sentry audit
log**. After you approve the main app, *Continue* takes you to it. It's optional: if you don't approve it, nothing else on
this page changes.

- **One permission**: *Read activity data for your organization*
  (`ActivityFeed.Read` on the Office 365 Management APIs). It has none of the
  permissions above.
- **What it reads**: your Microsoft 365 audit log for SharePoint, OneDrive and
  Exchange, of which it keeps a short list of activities: files deleted,
  downloaded, moved or shared; mail read, sent or deleted by someone other
  than the mailbox's owner (an admin or a delegate); inbox rules, forwarding
  and mailbox permissions set up; and changes to auditing itself. Files
  opened or edited, and people reading their own mail, are left out.
- **What it has no permission to read**: email, attachments, file contents,
  chats or channel messages. The audit log says *that* something happened and who did
  it, not what was in it, and Office Sentry doesn't keep the email subjects
  some audit records carry.
- **How often**: every night, and usually every 30 minutes through the day too, so your MSP hears soon after
  something that needs a look, such as mail being forwarded outside your organisation. It reads the same
  records either way.
- **Two requests that aren't reads.** Microsoft's audit log feed needs one to
  start and one to stop: Office Sentry sends *start* once you've approved the
  app, and *stop* when your MSP switches it off, or when part of the feed is
  turned off in your tenant (it then stops the rest). They tell Microsoft whether
  to make your new audit records available to the app; neither changes
  anything in your tenant.

It's removed the same way as the main app (see *How to remove access*,
step 2), by deleting "Office Sentry audit log" instead (or "Office Sentry audit log
add-on", its name before 2.31).

## The Defender app, if you approve it

If you have Microsoft Defender for Endpoint, your MSP asks you to approve
another separate app, **Office Sentry for Defender (read-only)**. It's
optional: if you don't approve it, nothing else on this page changes.

- **Four permissions**, all to read and all on Defender's own service
  (*WindowsDefenderATP*): `Machine.Read.All`, `Software.Read.All`,
  `Vulnerability.Read.All` and `SecurityRecommendation.Read.All`. It has none
  of the permissions above, and needs no role.
- **What it reads**: the devices Defender protects, the software on each one
  and when support for it ends, known weaknesses in that software, and the
  updates Microsoft recommends.
- **What it never reads**: files, emails, messages or browsing history.

It's removed the same way as the main app, by deleting "Office Sentry for
Defender (read-only)" instead.

## Your Azure subscriptions, if you give it a role there

If you use Azure, your MSP may ask you to include it. It's optional, and
nothing on this page lets Office Sentry see your Azure until you give it
Azure's own **Reader** role yourself, for every subscription or just one.

- **What it reads**: the names and settings of subscriptions, servers, disks,
  addresses, network rules and backup vaults, which people and apps hold a
  role there, your budgets, and what Azure Advisor and Defender for Cloud
  suggest.
- **What it never reads**: your files, databases, disks, backups, keys or
  passwords. Reader keeps nearly all of that shut as well, but anyone with it
  can see a password typed into an ordinary setting, and a few kinds of
  read-only key. Office Sentry never asks for either.
- **It can't change anything there.** Reader only allows looking, and Office
  Sentry only sends "GET" (read) requests.

To take it away, open *Access control (IAM)*, then *Role assignments*, where
you gave the role, select the Office Sentry app and choose *Remove*.

## The extra detail

Some reports name what the rest of this page only counts. It's read with the permissions you've already approved, and it's
on unless your MSP switches it off for you. Ask them to if you'd rather it wasn't kept: they can delete what was kept at the
same time. Until Office Sentry 2.31 it was off until your MSP had told you about it.

Office Sentry also keeps:

- Everything on your email block list, who added it and when it ends. Never
  the note beside it. Only as it was at the latest nightly reading.
- Which of your people are protected from being impersonated in email.
  People outside are only counted. Only as it was at the latest nightly
  reading.
- Who sends email that looks like it's from you or a company you know, and
  whether it was let in. Only as it was at the latest nightly reading.
- Which of your people are marked as priority accounts in Microsoft 365.
  Only as it was at the latest nightly reading.
- What was behind a security alert, where Microsoft calls it harmful or an
  attacker used it: the file's fingerprint, the link's domain, the internet
  address or the app's name, and what Microsoft Defender did about it. Never
  the file's name or the email. Only as it was at the latest nightly
  reading.
- Which apps, in which version, are on each computer the company owns, with
  its memory and Windows edition. Never personal devices or phones. Only as
  it was at the latest nightly reading.
- Which work apps people use on their phones and in which version, the kind
  of phone and its system version, whether it's been jailbroken, and when
  each app was first used and last checked in. Never the phone's name or
  what's in the app. Only as it was at the latest nightly reading.
- Who last changed the files on each SharePoint site, how many, and when.
  Only as it was at the latest nightly reading.
- Files whose names look like passwords or keys: the name, where it is, and
  who last changed it and when. Only as it was at the latest nightly
  reading.
- The largest programs, archives, backups and databases, and files with very
  long paths: the name, where it is, and who last changed it and when. Only
  as it was at the latest nightly reading.
- Changes to your SharePoint sites and lists, the labels on your files and
  sites, your mailboxes and distribution lists, and your email protection
  and Exchange settings: what was changed, when and by whom, and the people,
  files and senders it was about, including people outside your
  organisation. Only from now on, and kept as long as the rest of the audit
  log. Only if you approved the audit log app.
- Changes made in Intune, which manages your devices: what was changed, when
  and by whom. Read back a year the first time, and kept for a year.
- Accounts and groups that Microsoft Entra created, switched off or removed
  in your other systems by itself, and the ones it couldn't. Read back a
  month the first time, and kept for a year.
- Changes made to your Windows 365 Cloud PCs: what was changed, when and by
  whom. Read back a year the first time, and kept for a year.

It still opens no email, file or chat for any of this, and changes nothing.

## Where the information is kept

Office Sentry runs on hosting your MSP chooses, so some of the details below
depend on your MSP. Ask them where their server is and who can access it.

- **Storage.** Everything Office Sentry collects is kept on the MSP's Office
  Sentry server: in its database, and the activity history in a file per
  month beside it. It isn't sent to anyone else. These files are not
  encrypted by Office Sentry; protecting the server and its disks is part of
  your MSP's hosting.
- **The certificate key.** The private key Office Sentry signs in with is
  stored encrypted (AES with an integrity check) inside the database.
  The key that opens it isn't in the database: the server is given it as a
  setting, or keeps it in a separate file readable only by Office Sentry. The private key never
  leaves Office Sentry and can't be downloaded; only the public half of the
  certificate can be.
- **Who can open it.** In Docker and Kubernetes, only the background worker that collects the data has the
  key that opens the certificate's private key. The web portal people sign in to doesn't have it.
- **Email delivery.** If your MSP schedules monthly reports by email, the
  report is sent as PDF and spreadsheet attachments, through your MSP's own
  mail server or Microsoft 365 mailbox, to the addresses they enter.
- **Emails sent only when a list has something new.** To tell what's new, Office Sentry keeps a code for each row the list
  had at its last check, made with a secret key of its own. It isn't the name, but someone who had both the database and
  its keys could test whether a name they already know was on the list. The codes go when the email, the client or the
  saved view does. The email itself names what's new, to people who already get the whole list.

### How long it is kept

These are Office Sentry's defaults. Your MSP can change each of them under
*Settings → Data retention*, shorter or longer, and some can be set to keep
data forever; ask them what they use.
Your MSP can also set periods for your organisation alone, for example to match
your contract.

- **Activity history** (the sign-in and audit logs described under
  `AuditLog.Read.All` above): every sign-in for **180 days**, the daily
  sign-in summaries for **25 months** and every directory audit event for
  **7 years**.
  If you approved the audit log app, the activities it keeps are kept for **2 years**.
- **Detailed snapshots** (lists of users, mailboxes, policies and so on) are
  kept for the last 30 days, plus one per month for the last 12 months, and
  older ones are deleted automatically. The most recent collection of each
  kind is always kept, however old. **Daily history**, a compact record of
  how each of those items changed so any earlier day can be shown again, is
  kept for **25 months**.
- **A few long lists** are kept for less time. They're never in the daily history, and some are only ever in the latest
  collection.
- **What's read through the day** (changes your admins make, risky users, risk detections and Defender alerts) replaces
  itself each time and goes with the next night's collection. A risky change your MSP was alerted to is remembered for
  **45 days**, so nobody is told twice.
- **Microsoft's outages**, also read through the day, replace themselves each time in the same way.
- **Phone calls** are never stored one by one, only as monthly totals: how many
  calls each person made and took, for how long, how many went abroad and what
  they cost, and how many calls each of your numbers had. Never the number at
  the other end, or the day or time of a call. Totals about people are kept
  for **3 months**, counting the current one, and only in the latest
  collection. Your organisation's totals, with no names in them, are kept for
  **13 months**; if only one person makes calls, those still say what that
  person spent.
- **Numbers** used for trends (counts, scores and percentages) are kept
  indefinitely.
- **Collection logs** (what each collection did) are kept for 90 days; after
  that only their warnings and errors are kept.
- **Findings history** (each issue found, with the account or item it
  concerns, and when it was first seen and fixed), **reports sent to you**
  and the **activity log** (who in the MSP did what, including report
  downloads, with the address it came from) are kept until your MSP removes
  them; failed sign-ins in the activity log are removed after 90 days.
- **What's kept with each sign-in** (its session, device, browser and network) goes when the sign-in does, after
  **180 days**. **Secure Score changes**, **who set up each device** and **Microsoft's IDs with each admin change** are
  kept as long as the daily history, **25 months**.
- **When your MSP stops working with you** and deletes your organisation in Office
  Sentry, everything collected from it is deleted and overwritten, including
  the activity history; activity log entries keep who did what and when,
  without your people's names or addresses. The MSP's backups keep a copy
  until they rotate out: by default the nightly copies on the server go after
  two weeks, and off-site copies, if your MSP keeps them, after a year.
- **A copy of the activity log**, if your MSP turned that on, is encrypted in cloud storage of theirs and deleted after a year. Names removed from the log here stay in it until then.

### Who at your MSP can see it

Office Sentry hides every client from every user unless they are allowed to
see it. Anyone looking for a client they aren't allowed to see gets "not
found".

What each person can do is their **role**, a set of capabilities such as
which reports open for them, downloading files or approving reports, and
which clients they see:

| Office Sentry user | Can see |
|---|---|
| Administrator | Every client, plus Office Sentry's own settings and users. |
| Team leader | Every client and every report, but not Office Sentry's settings or users. |
| Second line, First line, Account manager, Auditor, and roles your MSP makes | Only the clients they've been given (one by one or through a group of clients), or every client if allowed. Within those, only what their role opens: a First line technician, for example, sees people, identity, email and device reports, but not licences. |
| Client viewer | Only the clients they've been given, and of those only the pages, reports and evidence your MSP has chosen to show, never the collection logs. Your MSP may give you and your colleagues client accounts. |

Your MSP can also give or take away single capabilities for one person, on
every client or on one; taking away always wins.

Who made phone calls and what they cost is a capability of its own. To start
with, only Administrators, Team leaders and Account managers have it, and
emailed reports leave out the tables about people. Phone numbers show only
their country code and last three digits unless your MSP chooses to show them
in full.

If your MSP charges by the person or computer, it can count yours from the same
data. The count reads nothing more from Microsoft. Months it has recorded keep
the names of the people and computers counted for 25 months unless it chooses
otherwise. To start with, only Administrators, Team leaders and Account managers
see it.

If your MSP turns on Office Sentry's read-only API, its staff can also read these
reports from their own tools, each with a personal key that opens only what that
person can already see. It reads what Office Sentry has already collected, never
your Microsoft 365 directly.

Your MSP's staff may sign in with their own Microsoft work account, under
the MSP's own sign-in policies (Conditional Access and MFA), or with a
password and a code from an authenticator app. New installs require that code
for everyone who signs in with a password, client accounts included. Client
accounts can also sign in with their own Microsoft 365 work account, under
your sign-in policies, if your MSP turns that on and your administrator
approves the *Office Sentry sign-in* app once; that app only learns each
person's name and sign-in address.
Signed-in sessions end after 2 hours without use and 8 hours in total. Report
downloads are recorded with the user's name.

## How to remove access

You can take Office Sentry's access away at any time, without your MSP's
help. You need a Global Administrator (or another admin who can manage
enterprise apps and roles).

1. **Remove the Global Reader role**, if you gave it: in the Microsoft Entra
   admin centre, go to *Roles and admins* → *Global Reader*, select the
   Office Sentry app and choose *Remove assignments*.
2. **Delete the app from your tenant**: in the Microsoft Entra admin centre,
   go to *Enterprise applications*, open the Office Sentry app (usually called
   "Office Sentry (read-only)"; your MSP can confirm the name), choose
   *Properties* and then *Delete*. This removes the consent you gave. From
   then on Office Sentry can't sign in to your tenant.
3. **Delete the sign-in app too**, the same way, if you approved it so your
   people can sign in to their reports with their Microsoft account (usually
   called "Office Sentry sign-in"; your MSP can confirm the name). After that
   they can't sign in with it.
   Delete *Office Sentry audit log* (or *Office Sentry audit log add-on*) the same way, if you approved it.
   Delete *Office Sentry for Defender (read-only)* the same way, if you approved it.
4. **Remove the Azure role**, if you gave it: where you gave it, open *Access
   control (IAM)*, then *Role assignments*, select the Office Sentry app and
   choose *Remove*. Deleting the app in step 2 ends its access to Azure too.

To see what you approved without removing it, open the same enterprise app
and choose *Permissions*.

Removing access stops new collections. It doesn't delete what Office Sentry
has already collected; ask your MSP to delete your organisation's data.
