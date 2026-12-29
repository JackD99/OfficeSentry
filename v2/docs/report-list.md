# Every report

What each main report shows, by its group in the report menu. How to find, filter and send one is in
[Finding and reading reports](reports.md), and the data each one reads is in the [check catalogue](checks.md#detail-reports). Who
can open one goes by its area (users and
sign-ins, email, files and Teams, devices and apps, or tenant and licences), which roles choose from.

## Users

- *All users*: every account with its department, job title, manager,
  licences, source (cloud or synced) and last sign-in; each manager with
  their direct reports; member counts by department. Accounts reporting to
  a manager whose sign-in is blocked are flagged.
  *Columns* also has each account's email address, company, office, city,
  country, employee ID and employee type, and downloads include them.
- *New starters, fully set up*: everyone whose account was added in the last 90
  days, and what's still missing: a licence, a second factor, a manager or
  department, the teams and groups most of their department is in, a device, or
  a first sign-in. What somebody should have is judged by the people they work
  with: at least three quarters of a department of three or more, or nine in ten
  of the whole company. Accounts made ready for somebody who hasn't started are
  listed apart, with what to finish before their first day. A new account with
  an admin role is always flagged, since that's also how somebody who broke in
  stays in. It says who added each account where the directory audit log has it.
  Shared mailboxes, rooms and guests aren't counted, and somebody who has left
  again is under *Leavers*. An outside account set up as a member is listed as
  from outside, with nothing to set up, unless it holds an admin role. Like *Leavers*, it leaves out what comes from a
  report you can't open.
- *Leavers, fully closed*: every blocked account with what's still open on it
  (licences and what they cost, forwarding, phones and tablets, access to other
  mailboxes, shared files, devices, admin roles, and groups and lists nobody
  else owns), what to do about each, and the leavers with nothing left. It's
  the checklist on a person's own page for everybody who has left. Shared
  mailboxes, rooms and new starters' accounts aren't counted as leavers. App
  registrations, Power Automate flows and phone numbers aren't collected.

  Both draw on other reports, and follow each person's access to them: what
  comes from a report you can't open is left out, and the page says so.
  Emailing one, or opening a copy that was emailed, needs access to all of them.
- *Inactive accounts*: members and guests with no sign-in for 90 days, or
  never signed in and created over 30 days ago (admins and licensed accounts
  first), guest invitations still unaccepted after 30 days, and disabled
  accounts still holding licences or admin roles. Sign-in dates need Entra ID
  P1.
  A sign-in counts from whichever is newer, the directory or the sign-in log, and failed tries never count.
- *Deleted users and groups*: the Entra ID recycle bin. Every deleted user
  (member or guest, the licences it held) and deleted team or Microsoft 365
  group, when it was deleted and the days left before Microsoft removes it
  for good after 30 days. Licensed members and teams with 7 days or less
  left are flagged. Restoring is done in the Entra or Microsoft 365 admin
  centre; Office Sentry only reads the recycle bin.

## Sign-in and MFA

- *MFA coverage*: who has set up MFA, who is required to use it (Security
  Defaults, Conditional Access or per-user MFA) and where the two don't match:
  how the tenant requires it, accounts with a gap (admins first), protected
  accounts by method, and whether guests are required to use it.
  *Users with MFA* counts the client's own enabled accounts, here and on every
  other page: not guests, blocked accounts or people who have left. An account
  without MFA that Microsoft lists but the directory doesn't have is named
  beside the figure.
- *Passwords and sign-in methods*: how each member signs in and how strong
  that is (phishing-resistant: passkey, security key, Windows Hello or
  certificate; Authenticator app or token; phone only; none), admins
  without a phishing-resistant method, people whose only second factor is a
  text or call, who can sign in without a password or reset their own, and
  the method each person is asked for first. The tenant's authentication
  methods policy (which methods are on and for whom, SMS, voice and email
  one-time passcodes, the registration campaign, system-preferred MFA)
  against what's recommended, and the authentication strengths Conditional
  Access requires. Password hygiene: password age, passwords set to never
  expire, accounts that never signed in with a password set long ago, and
  each domain's password expiry policy. Who hasn't set up MFA at all stays
  in *MFA coverage*.
  *Password age* also has the day each password runs out, by the policy of
  the account's domain. On-premises Active Directory and other sign-in
  services set their own, so those accounts say which one does.

  Microsoft stops sending text and voice codes on 1 February 2027, and on
  1 July 2027 for Global Administrators and external users. The report starts
  with everyone who has nothing else, each with their own date, since from then
  they must register a passkey before they can sign in. A client with its own
  telephony provider isn't affected, and Office Sentry can't see whether it has
  one.
- *Sign-in activity*: the last 7 days of interactive sign-ins from the
  Entra ID sign-in log (Entra ID P1), summarised rather than stored: accounts
  with repeated failures (wrong passwords, lockouts), addresses failing
  against several accounts (password spraying), successful sign-ins from
  countries the tenant rarely uses, successful sign-ins that needed only a
  password, failure reasons in plain English (MFA and other prompts counted
  apart from failures), and sign-ins by country, app and account. With
  Entra ID P2, risky sign-ins too. Each run reads on from where the last
  one stopped, into the activity history, and says which part is still to
  read if it stops. Each account's page shows its own summary.
  *Sign-ins from unmanaged devices* lists who signed in on a phone or computer
  that Intune doesn't manage, on what and to which apps. Computers joined to an
  on-premises domain aren't counted. Clients without Intune don't have it.
  Beside each unusual country, *Seen before* says whether it's the first time
  for anyone at the client, the first time for that person, or when they were
  last there. It looks back as far as the daily summaries go, says how far that
  is, and stays blank in a client's first month.
  The apps, countries and addresses beside sign-ins without MFA, and beside
  unusual countries, are only those of the sign-ins the row is about.
- *Conditional Access coverage*: every policy in plain words, and for each
  account which enforced policy requires MFA, whether legacy sign-in is
  blocked, which policies exclude it (group membership expanded), and whether
  an enforced policy requires a compliant or hybrid-joined device. Further down
  the page, *Session controls*: how often people must sign in, persistent
  browser, app-enforced restrictions, Defender for Cloud Apps and resilience
  defaults, per policy, with the policy state shown separately. Then *Change
  history*: policy additions, edits and removals between consecutive collections
  over the last 90 days, with before and after values. Same-day reversals stay
  separate.
  Beside each policy, *In place, last 12 months* is a strip of the year: on, report-only, off, and days that weren't read,
  with the same in words ("On since 31 January 2026, except 3 to 10 December 2026"). The CSV, XLSX and PDF have the words.
- *Conditional Access in practice*: what each policy did over the last 30 days,
  counted from the sign-in log (Entra ID P1), and what a report-only policy
  would do if it were switched on: who got in and wouldn't have, on which apps
  and devices, and who would be asked for MFA, flagged when they haven't set it
  up. A report-only policy is judged from when it was last changed. For the
  others: which stopped somebody, who and why, and which applied to nobody. It
  lists up to 500 people for a policy and counts everyone. Only sign-ins where
  somebody typed or tapped something count, not the ones apps make in the
  background. Sign-ins kept from before 2.13 are read again over the first
  nights, 50,000 a night at most.
  For the client, add it to a custom report and leave it at one table: the
  headline figures and the report-only policies, without anyone's name. Where
  you show a client this report but not *MFA coverage*, it leaves out who has
  set up MFA.
- *Legacy sign-ins*: SMTP AUTH, IMAP, POP and other basic-auth sign-ins from
  the last 30 days of the sign-in log (Entra ID P1), and which mailboxes
  still allow SMTP AUTH, POP and IMAP.
  *Columns* also shows whether each mailbox opens in Outlook, on the web, in
  phone mail apps and through EWS.
- *Hybrid identity*: whether accounts are synced from on-premises Active
  Directory, when directory sync and password hash sync last ran, which
  domains are federated, admin accounts synced from AD, and synced versus
  cloud-only account counts. Cloud-only tenants are labelled as such.
  Its *Sync clashes* table lists the accounts, groups and contacts whose
  address Microsoft left out because something else already has it, and which
  account has it, where Office Sentry knows.

## Admin rights

- *Admins and roles*: every admin role holder with MFA, PIM and sign-in
  status, privileged roles apart from the rest, and a break-glass check.
  Someone who holds a role through a group for a limited time (PIM for groups)
  shows until when. Needs `PrivilegedAssignmentSchedule.Read.AzureADGroup`,
  added in 2.8.
  With Entra ID P2 it also shows what each privileged role asks for when someone
  activates it (approval, MFA, a reason) and how long it then lasts. If someone
  is eligible for a role that doesn't ask for MFA it's flagged, and so is
  Global Administrator without approval.
  *Exchange's own admin groups* lists who was added to a group such as
  Discovery Management or Recipient Management in Exchange itself. They can do
  what it allows without holding any role in Entra ID.
  Groups that Exchange fills from an Entra ID role aren't listed, unless
  somebody put one inside another group in Exchange.
- *Routes to admin*: who could end up with admin rights they don't hold all
  the time, and by which route: owning a group that holds an admin role,
  owning an app that can hand out admin rights, holding a role that can do
  more than its name says, or being able to switch a role on. One row for each
  person or app, the most serious first, with how it works and how to close it.
  Then the apps that could hand out admin rights with nobody signed in, and
  who owns each. It ends with everything it looked at: what couldn't be read,
  isn't licensed or hasn't been collected says so, and a figure of nought then
  reads *Not known*. It draws on *Admins and roles*, *Apps and consents*,
  *Empty, nested and dynamic groups* and *Administrative units*, and leaves out
  what comes from one you can't open. The roles and permissions it goes by were
  compared with Microsoft's own lists on 24 December 2026. An empty list isn't
  proof: the page names what it doesn't look at, such as roles inside Exchange,
  Intune and Azure, who could reset somebody's password, access packages, and
  accounts synced from a client's own servers. A client's own people see it
  only when you select it by name for their portal. It needs no new permission.
  The check *Nobody can give themselves admin rights* watches for a new way in
  through a group or an app somebody controls, and alerts like any other check.
  The first complete collection is each client's starting point: those routes
  are listed as findings, and nobody is alerted. If two weeks go by without a
  complete one, what could be read by then is the starting point. After that,
  a collection that misses part of what it needs, such as the owners of one
  app, still opens new routes but closes none, and the check says what's
  missing. One that misses a whole source, such as who holds admin roles,
  opens and closes nothing. When the members of a group that holds an admin
  role couldn't be read, the finding says that it may be somebody who's already
  an admin through that group. The finding, the alert
  and the ticket carry only a reference, such as *Route 7KQ2M9XA*: who it is,
  and how, is next to the same reference in the report, for people who can
  open it. A route to full control is rated high; one with less reach, or being
  able to switch on owning a group, medium. A client's own people see the check
  only when the report is selected for them. Otherwise it's left out of their
  pages, their downloads and what you email them, and Reviews says so. An alert
  that goes to them and to your team is then sent as two emails: theirs without
  it, and your team's with everything.
- *PIM role activations*: who activated an admin role through Privileged Identity
  Management, which role and when. Only successful, completed activations count.
- *Access reviews* (Entra ID P2, or ID Governance): every access review set
  up in Entra ID, what it covers, who reviews and how often, then each round
  of the last 13 months with how many decisions were made and how many people
  are to be removed. It says first whether admin roles and guests are reviewed
  at all, and which reviews nobody acts on. Two checks and the evidence packs
  use it; a client without the licence keeps its own written answer. Needs
  `AccessReview.Read.All`, added in 2.8.
- *Intune admins*: who can manage devices through Intune's own admin roles,
  which Admins and roles doesn't show, or through an Entra ID role that covers
  Intune: through which group, over which devices and people, and whether they
  have MFA. Then each Intune role in use, built in or custom, with the groups
  that hold it. Needs Intune and `DeviceManagementRBAC.Read.All`, added in 2.8.
- *Administrative units*: every unit with its membership (assigned or
  dynamic, and whether the rule is paused), restricted management units, how
  many users, groups and devices are in each and which admins are scoped to
  it; every scoped admin, flagged when the account is blocked or a guest;
  and the members of each unit by name. Each person's page shows the units
  they are in and administer.

## Security and alerts

- *People to look at first*: whose account would worry you most if it were
  stolen, for a review call. Each person has their reasons in words, never a
  score: an account Microsoft says is at risk, mail sent outside, a dangerous
  link they went on to, a threat on their computer, an admin role, other
  people's mailboxes, a missing or weak second factor, failed phishing tests
  and a device that isn't secure. Somebody is listed when something already
  looks wrong, or when their account could do a lot of damage and is easy to
  steal. Then what to do about each reason, and what was looked at: anything
  that isn't licensed or couldn't be read says so.
  It also names an inbox rule that hides mail about invoices or payments, other
  ways somebody could get admin rights (such as owning a group that holds a
  role), and signing in with only a password through an old mail app. The ways
  to admin rights show only to somebody who can open *Routes to admin* and the
  reports it draws on. They're never in an emailed copy. A client's own people
  see them if you picked those reports for them.
- *Security alerts*: Microsoft Defender's open incidents and alerts, most severe first, with who is dealing with each and the accounts and devices each names, then the alerts resolved in the last 30 days and what they turned out to be. A check fails while a high or medium alert is open. Never the email, file name or command behind an alert.
  Alerts from data loss prevention and insider risk management are counted
  apart, and the table filters by where an alert came from.
- *Risky users* (Entra ID P2): accounts Entra ID Protection rates at risk
  or confirmed compromised, with the risk level and why, then the risk
  remediated, dismissed or confirmed safe in the last 90 days and how. A
  check fails while any account is at risk, and the account's page flags it.
  Further down the page, *Risk detections*: why each of those accounts was
  flagged, for the last 90 days. Each kind of risk (a leaked password, password spraying,
  an unfamiliar place) with how many are still open, how many accounts it
  touched and what to do about it, then every detection with its place, IP
  address and how it ended. Needs `IdentityRiskEvent.Read.All`, added in 2.8.
- *Secure Score trend*: Secure Score over time and month by month, the
  controls whose points changed in the last 30 days and what happened to each, and where the points
  are: each control's points now against the most possible, with its user
  impact and effort.
- *Data protection*: whether anything stops sensitive data from leaving by
  email, SharePoint, OneDrive, Teams or computers, and how long things are
  kept there. Data loss policies, with the ones that are only testing
  flagged, what each rule looks for and does, the sensitivity labels and who
  can use each, retention policies and labels, and the alerts that are set
  up. Read from Microsoft Purview (nine `Get-` commands); it reads the
  rules, never the files, and can't say how many files carry a label. A part
  that couldn't be read says *Not known*, never none.

## Sharing and outside access

- *Guests and sharing*: invitation, consent and SharePoint sharing settings,
  and every guest with invitation state and last sign-in.
  Each guest's *From* names the organisation it comes from, to filter on.

  Somebody who signs in with another organisation's account can be set up here
  as a member instead of a guest. Companies with several tenants often do that
  on purpose, to share their people. They're counted with the guests here, in
  *All users*, *Inactive accounts*, *Group membership* and the evidence packs,
  so the totals agree, and lists of accounts call them *Member from outside*.
  That's only a fact about the account, unless it holds an admin role, which
  the *No guests or members from outside hold admin roles* check flags.
  Conditional Access and MFA still go by how Microsoft marks the account, so
  the policies shown for each person are the ones that really apply.
- *Outside organisations*: which other companies can still reach something here,
  and through what, for when the work with a supplier has finished. It puts
  together guest accounts, shared files and folders, teams and groups, private
  and shared channels, sites, email lists, mail forwarding, inbox rules and
  admin roles by the domain after the @. Organisations that get mail
  automatically or hold a privileged role come first, then those whose guest
  accounts nobody has used for 90 days (Entra ID P1). Personal addresses, such
  as Gmail, are listed one by one, since nothing says who they work for. Files
  shared with anyone who has the link can't be put down to a company, so they're
  counted apart. An outside account is known by where it signs in, so one set up
  as a member counts too. Somebody whose only address is one of the client's own
  is listed by name under *Organisation not known*, and a note says how many
  there are and how many hold an admin role. Partners with delegated admin access and other
  companies' apps aren't counted here. Like *Leavers*, it leaves out what comes
  from a report you can't open.
- *Shared files*: every file and folder shared with anyone, with people
  outside the organisation or with the whole organisation. Needs
  `Sites.Read.All`.
  A link or somebody's access goes from the list once its end date passes. Its
  finding then closes, saying so, and isn't counted or sent as fixed.
- *File and folder permissions*: who can open each shared file or folder
  in SharePoint and OneDrive and how (given access directly, sent a link,
  an anyone or organisation-wide link), who shared it and when, what was
  newly shared in the last 30 days, links past their expiry or expiring
  within 30 days, and access by person with guests and outside addresses
  first. After a library's first walk, each night asks Microsoft only for
  what changed in it and re-reads those items' permissions; every library
  is walked whole again after 30 days. Needs `Sites.Read.All`.
  What an item inherits from its library or folder isn't counted as its own,
  even where SharePoint has copied the site's groups to it. Something shared
  before a library was first read has no shared date unless Microsoft gives
  one, and isn't counted as newly shared.
- *Trusted organisations and locations*: the cross-tenant access settings (what other organisations' people can do here, as guests and in Teams shared channels, and whether their MFA and devices are trusted), each organisation with settings of its own, and every named location with the Conditional Access policies that include or leave it out. Trusting every organisation's MFA and wide IP ranges marked trusted are flagged.

## SharePoint and OneDrive

- *SharePoint sites*: every site's storage and growth, sites shared outside
  the organisation and inactive sites, from Microsoft's usage reports.
- *Site access*: who can reach each SharePoint site and how. Sites with
  no enabled owner or a single one (the Microsoft 365 group's owners, or
  the site administrators of a site with no group), each site's owners,
  administrators, members and guests, what the default library grants
  and to whom (site groups, groups, people, "Everyone"), every guest and
  the sites they can reach, and the people who administer many sites.
  Read from each site's hidden user list and default library with
  `Sites.Read.All`; SharePoint group members on sites with no group are
  in Site permissions.
- *Site permissions*: each team site's SharePoint groups (its owners,
  members, visitors and any others) and who is in them, the lists,
  libraries and subsites that stopped inheriting their site's
  permissions, and everyone in a site's groups by person, guests first. A
  guest in an owners group has full control and fails a check. Read
  through SharePoint's own API with `Sites.Read.All` on Office 365
  SharePoint Online and the app's certificate; until the client approves
  that permission the report says it's waiting. SharePoint only tells an
  app with full control of every site who holds which permission level, so
  the report doesn't show people given access to a site one by one or a
  group whose level was changed, and it says so. A group that hides its
  members shows as hidden, never as empty.
- *SharePoint storage*: for a client whose SharePoint is filling up. How
  full the tenant is (its quota estimated from licences: 1 TB + 10 GB per
  licence + extra storage) and when it will be full at the current rate;
  where the space goes (current files, older versions, recycle bins,
  Preservation Hold libraries, other); every site and library by size;
  the largest folders and files, the files with the most version history,
  the largest files untouched for two years and the largest recycle bin
  items, each with what to do about it; and OneDrives over 80% of their own
  quota with their largest files. Sizes come from SharePoint's own storage
  figures (`SMTotalSize`), which include every version. Needs
  `Sites.Read.All`.
  A file saved once has no older versions, and where SharePoint doesn't say
  how much of a file is older versions the report says so. Microsoft's own
  sites, such as the search centre, are left out.
  *Libraries that keep few older versions* lists document libraries with
  version history off, or keeping fewer than the 100 versions Microsoft
  advises, where an overwritten or encrypted file may not come back. It needs
  the 2.2 SharePoint permission.
- *OneDrive*: the OneDrives of people who've left, what each person shares
  from their OneDrive with anyone, the whole organisation or people outside,
  and every OneDrive with its storage against its quota, files and last
  activity, with storage over time.

## Teams, groups and phones

- *Teams channels, guests and apps*: each team's private and shared
  channels with their members, owners, guests and people from other
  organisations, the apps added to each team (custom uploads flagged), and
  teams with no activity in 90 days. Channels and apps need the 2.2
  permissions; until a client approves them the report says it's waiting.
  *What members and guests can change* shows each team's settings, whether
  it's archived, and which teams let a guest delete a channel. An archived
  team isn't counted as inactive.
- *Groups and Teams*: who can create teams and groups, whether guests are
  allowed and unused groups expire, teams and Microsoft 365 groups with no
  enabled owner or a single one, every team and group with its owners,
  members and guests, every guest in a team or group, and counts of security
  groups and distribution lists.
  *Unused Microsoft 365 groups* are the ones that aren't teams, are older than
  90 days and had no activity in the last 90 days.
- *Group membership*: who is in which team, Microsoft 365 group, security
  group and distribution list: each person's groups, each group's members,
  and every membership in one table. Members are the people added to a group
  itself, not those in a group inside it.
- *Empty, nested and dynamic groups*: groups with no members, security
  groups and distribution lists that contain other groups (and how many
  levels deep), dynamic groups with their rule, flagging paused ones, teams
  and groups about to expire (and whether an owner can renew them),
  role-assignable groups, and blocked accounts still in groups.
  Shared, room and equipment mailboxes aren't counted as blocked accounts,
  because sign-in is meant to be blocked for them.
  Dynamic groups on the old memberOf rule, which Microsoft stopped updating on
  3 November 2026, are flagged until they're moved to its replacement.
- *Teams phone numbers*: every number, what it's used for and who provides it
  (a Calling Plan, Operator Connect or Direct Routing); the ones nobody uses,
  because they aren't assigned or their user is blocked or gone; and Calling
  Plan licences whose holder has no number, with what they cost at your
  prices. Numbers show the country code and last three digits unless *Settings
  → Data retention* says to show them in full. Needs
  `TeamsTelephoneNumber.Read.All`, added in 2.10. Not offered in GCC High, the
  US DoD cloud or China.
- *Teams phone calls*: what calls to and from outside numbers cost each month,
  who made them, which countries they went to, and which numbers had no calls
  in the months kept. Microsoft only prices calls on its own Calling Plans:
  where a phone company bills the calls, the report says so rather than
  showing a cost of zero, and it can't say where Direct Routing calls went.
  The collector adds calls up as it reads them, so a call, its time and the
  outside number are never stored. The tables about people are left out of
  emailed and approved copies. It opens only with the *Phone calls* capability
  (Administrator, Team leader and Account manager to start with). Needs
  `CallRecord-PstnCalls.Read.All`, added in 2.10, never the permission that
  reads every call record. Not offered in China.

## Mailboxes

- *Mail forwarding*: every forward (admin-set or inbox rule), and the
  outbound spam policies and remote domains that allow or block it.
- *Inbox rules*: rules that forward outside, delete or hide mail, every
  rule that sends mail elsewhere, and every rule in every mailbox.
- *Mailbox permissions*: full access, send as and send on behalf, by person
  and by mailbox, with blocked, guest and outside accounts flagged. Rarer
  rights are named too, such as changing who has access.
- *Shared mailboxes*: shared, room and equipment mailboxes whose account can
  be signed in to, their last sign-in, who has access, and their size.
- *Mailbox size*: each mailbox's size against its send quota
  (`Get-MailboxStatistics`), with mailboxes over 90% flagged. Further down the
  page, *Growth and forecast*: each mailbox's growth over one and three months
  from Office Sentry's own kept snapshots, the date each will fill at that
  rate, and the client's total month by month.
  *Months until full* gives the same forecast as a number to sort on.
- *Mailbox holds and archiving*: which mailboxes are on litigation hold or
  have an online archive, leavers' mailboxes (blocked or converted) that
  aren't on hold, and large mailboxes without an archive that are close to
  their quota.
- *Mailbox auditing*: the Exchange organisation default beside the auditing
  flag returned for each mailbox. Off and unknown values stay visible even
  when the organisation check passes.
  Mailboxes Exchange keeps for itself, such as the Discovery Search Mailbox,
  are left out.
- *Automatic replies*: mailboxes sending an out-of-office reply (Graph,
  `MailboxSettings.Read`), who outside hears it, and replies on for over 30
  days on an active account, dated from the kept snapshots.
- *Distribution lists*: members, owners and who outside can mail each list,
  with empty, ownerless and unused lists flagged. How much mail each gets is
  counted from the message trace (`Get-MessageTraceV2`, read 10 days at a
  time from where the last run stopped) and kept per day for 90 days.
  Lists hidden from the address list are marked.

## Email security and delivery

- *What email protection stopped*: phishing, malware and spam caught each day
  for 90 days and by which kind of check, dangerous links people clicked and
  whether any may have opened, settings weaker than Microsoft's Standard and
  Strict presets, and what the Tenant Allow/Block List lets past the filter.
  Link clicks need Defender for Office 365. Microsoft lists them for only 7
  days, so Office Sentry adds each night's to its own 90-day history. Days
  Microsoft gave no figures for, and parts that couldn't be read or aren't in
  the client's licence, are named as such and never shown as 0.
- *Quarantine and threats*: mail Microsoft quarantined in the last 30 days by
  kind (phishing, malware, spam, bulk, mail flow rules), the people sent the
  most phishing and malware, messages people asked to have released that
  nobody has answered, and phishing or malware that was released
  (`Get-QuarantineMessage`; subjects are never kept).
- *Mail rules and protection*: every mail flow (transport) rule in the order
  it runs, with what it picks mail out by, what it does and its exceptions
  in plain words; inbound and outbound connectors (servers, domains,
  encryption); and the anti-spam, anti-phishing and anti-malware policies,
  with Safe Links and Safe Attachments where Defender for Office 365 is
  licensed, each with whom it applies to and whether a Standard or Strict
  preset covers them (`Get-TransportRule`, `Get-InboundConnector`,
  `Get-OutboundConnector` and the policy and rule cmdlets of each kind).
  Rules that skip spam filtering or send mail outside, sender domains allowed
  past the spam filter and protection turned off come first.
  *Mailboxes with limits of their own* are the ones only some people can
  write to, or whose size and recipient limits aren't what most here have.
- *Email domains*: SPF (with DNS lookup count), DMARC and DKIM for every
  verified domain, from public DNS. SPF checks also catch multiple records,
  +all/?all, the ptr mechanism and includes that publish no SPF record;
  DMARC checks catch multiple records, a missing p= policy, pct below 100,
  sp=none and no rua= address. Domains that receive mail are also checked
  for MTA-STS (the `_mta-sts` record and the policy file at
  `https://mta-sts.<domain>/.well-known/mta-sts.txt`: mode, mx hosts
  covering the domain's MX, max_age; fetched like sending servers do, with
  no redirects) and TLS-RPT. MTA-STS and TLS-RPT have their own
  checks.
- *Mail flow by domain*: for each of the tenant's domains, how much mail
  came in, went out and passed between colleagues, and how much was
  delivered, sent to Junk, quarantined or failed, counted per day from the
  message trace and kept for 30 days (only counts, never subjects or
  addresses). Domains where more than 5% of mail fails are flagged. Also
  Microsoft's top 20 spam and phishing recipients for the last 30 days
  (`Get-MailTrafficSummaryReport`).
- *Phishing simulations and training*: every phishing simulation run from
  Microsoft Defender in the last 12 months, with how many people clicked,
  fell for it and reported it; who keeps falling for them; the training
  people were given and haven't finished; and everyone tested. Its check
  names people who fell for one and still have training to do. Where it
  shows two or more simulations a year reaching most of the staff, it also
  answers the staff training question on insurance and compliance forms;
  otherwise that stays yours to write. The results of the newest 24
  simulations are read. Needs Defender for Office 365 Plan 2 and
  `AttackSimulation.Read.All`, added in 2.8; until a client approves it the
  report says it's waiting. Commercial cloud only.
- *Outlook and mail apps*: which Outlook release each person connects with
  on Windows and Mac, flagged once Microsoft's support for it ends (Outlook
  2016 and 2019 ended on 14 Oct 2025, and Outlook 2021 on 13 Oct 2026),
  with whether their licence includes the desktop apps to move to Microsoft
  365's Outlook; who uses POP, IMAP or SMTP apps (a phone's own mail app, a
  scanner sending as someone); and every mail app each person used in the
  last 30 days. From Microsoft's email apps usage report
  (`Reports.Read.All`), so it needs no Entra ID P1.

## Computers and phones

- *Devices*: operating systems with Windows support dates, Intune devices
  that are non-compliant, unencrypted, out of support or not checking in,
  every managed device, which Windows computers joined to Entra ID have
  their BitLocker recovery key saved there (never the key itself), and
  every Entra ID device record by last activity. Tenants without Intune
  still get the Entra records and Windows versions.
  Windows versions cover every computer in use, whether it's in Intune or
  only known to Entra ID. Computers marked as personal in Intune aren't
  checked for encryption, and a device Intune calls compliant with no
  compliance policy behind it isn't counted as compliant.
  Also which computers back up their local admin password with Windows LAPS (never the password), with its own check.
  For each device that isn't compliant it says which settings it fails, such as
  BitLocker or an old system version. *Why devices aren't compliant* counts the
  devices behind each setting and says what puts it right. The findings and the
  device's page give the same reasons. It also has the day Intune's management
  certificate on each device runs out: once it has, the device can't check in
  until it's enrolled again. Where Microsoft won't say why, the report just says
  *Not compliant*.
- *Laptop protection*: whether Microsoft Defender Antivirus is on, up to date
  and scanning on every Windows laptop and desktop Intune manages, and each
  threat it found with what happened to it, the ones that still need someone
  first. A computer with no report in the last 30 days, or a report with gaps,
  is *Not known*, never *Protected*. Intune only knows about Microsoft's
  antivirus, so one that's off may have another product: the report says to
  check.
- *Software weaknesses*: which updates would close the most known weaknesses
  (CVEs) across a client's devices, which weaknesses have a published attack,
  which software is no longer supported or soon won't be, and what each
  device needs. It opens with a few plain answers a client can read, such as
  how much updating the first three programs would close. It reads Microsoft
  Defender for Endpoint, which Microsoft includes with Defender for Business
  (part of Microsoft 365 Business Premium) and Defender for Endpoint Plan 2,
  not Plan 1. One weakness is one CVE in one program on one device, so the
  tables add up; Microsoft's portal counts each CVE once. A device Defender
  has no software for is *Not known*, never clear, and a client without the
  licence, or that hasn't approved access to Defender yet, is told so.
- *Installed apps*: every app Intune has found on managed devices and how many devices have it, each app's versions newest first, and remote access tools (AnyDesk, ScreenConnect, TeamViewer and others) flagged to check they're expected.
- *Intune policies*: which platforms have enrolled devices but no
  compliance policy, what each compliance policy requires, configuration
  profiles and Windows update rings (deferrals, restart deadline, paused),
  endpoint security and settings catalog policies, and app protection for
  iPhones and Android phones (PIN, sharing, copy and paste, backups), each
  with who it's assigned to. Policies assigned to nobody and paused update
  rings are flagged.
- *Autopilot and enrolment*: every computer registered with Windows
  Autopilot by serial number, and whether it's set up, never was (still in
  its box, or set up another way), failed, or has left Intune since. Then
  who may enrol a device, for each platform and policy: whether it's
  allowed, whether people's own devices are, and which OS versions; and the
  personal devices enrolled now. Its check fails while the default policy
  lets personal devices in. Needs Intune and
  `DeviceManagementServiceConfig.Read.All`, added in 2.8; until a client
  approves it the report says it's waiting.
  It also lists Intune's Apple push certificate, app purchase tokens and
  enrolment tokens, when each runs out and the Apple account it was made with.
- *Laptop replacement plan*: which of a client's laptops to replace now,
  within 12 months and in each year after, with why, and what to budget when
  you've set a price. A laptop is due when it reaches the age you replace them
  at (4 years unless you change it) or can't run Windows 11. Microsoft gives
  no purchase date, so age counts from the day a laptop was enrolled in
  Intune: one bought earlier, or wiped and enrolled again, is older than it
  looks. Slow starts, blue screens, a nearly full drive, a hard disk and an
  unsupported Windows version are listed as problems to look at first. Those,
  and whether a laptop can run Windows 11, need Endpoint analytics; without it
  the plan goes by age and says so. Desktops, personal and virtual computers
  are left out and counted.
- *Mobile devices*: phones and tablets syncing mail (`Get-MobileDevice` and
  `Get-MobileDeviceStatistics`), with which app and when each last synced;
  leavers' devices still connected, ones waiting for approval and ones
  unused for 90 days come first.

## Apps and Copilot

- *Apps and consents*: third-party apps with what they were granted
  (application permissions, tenant-wide and per-user consent), and app
  registration secrets or certificates expiring.
  *Single sign-on certificates* lists each app people sign in to through SAML
  and when its certificate runs out, with whether another lasts longer. Coming
  up lists them too.
  *Who can use each app* says whether everyone here can sign in to an app or
  only the people and groups it was given to, and who they are. *Owners* says
  whose name is on each app registered in the tenant.
  It also has the secrets and certificates added to each app inside the client
  (their dates and IDs, never the secrets), each app's ID, which opens every
  client that has it, and a table of the apps that hold no permissions.
- *Unused apps*: every app from outside Microsoft with when it last signed
  in (signing people in, on its own, or called as an API), from Entra ID's
  app sign-in activity (needs Entra ID P1). Apps unused for 90 days that
  still hold application permissions or consent are flagged.
  Each app also shows the delegated permissions people or an admin gave it,
  and the apps registered in the tenant have their own table: registrations
  unused for 90 days whose secret or certificate still works are flagged.
- *AI tools and agents*: the AI tools people have connected to their work
  account or have on a managed device, such as ChatGPT or Otter.ai: who has
  each, what it can reach (email, files, meetings), when it was last used
  and whether an admin approved it. Every number opens the people or devices
  behind it. Mark the ones a client is happy with as allowed and only the
  others stay flagged; one that can reach more later is flagged again.
  Only devices the company owns are named; personal ones are counted.
  That's a note in Office Sentry and changes nothing at Microsoft.
  Connected tools are recognised by their app ID and installed ones by their
  whole name,
  never by a word in a name. A tool used in a browser without connecting an
  account can't be seen. Last used needs Entra ID P1, and devices need
  Intune. *AI agents*, below, is on the same page.
- *AI agents*: the AI agents with their own identity in Entra ID
  (Microsoft Entra Agent ID, from tools such as Copilot Studio): which app
  made each and from which blueprint, whether it's switched on, what it can
  reach on its own (application permissions) or for people (consent), and
  any admin role it holds. Agents that can read mail or files, change the
  directory or hold a powerful role, and agents Microsoft has switched off,
  are flagged. Needs `AgentIdentity.Read.All`, added in 2.6; until a client
  approves it the report says it's waiting.
- *Ready for Copilot*: what people could suddenly find if Copilot were
  switched on. Sites everyone can open (shared with everyone, or a public
  team), files and folders shared with everyone and whether Copilot finds
  them straight away or only for people who opened the link, sites with no
  owner, whether labels and data loss rules keep anything out, and how many
  people already have a Copilot licence. *Check first* is a guess from names
  ("payroll", "contract"): what's inside a file is never read. Needs no
  Copilot licence and no new permission; the labels and data loss rules come
  from *Data protection*, and say *Not known* without it.
- *Microsoft 365 Copilot*: who uses the Copilot licences you pay for (share
  of people with Copilot who used it in the last 30 days, with a trend from
  Office Sentry's own history), in which apps (Copilot Chat, Teams, Outlook,
  Word, Excel, PowerPoint, OneNote, Loop), how much each person used it in
  the last 7 days (the things Copilot did for them, and on how many days,
  from Microsoft's daily Copilot report, a preview), and a chart of how many
  used it each day over Microsoft's last 90 days. Unused Copilot licences
  (not used in 30 days, never used, or on a blocked account; licences given
  in the last 14 days aren't counted yet) with what each costs a month at
  your prices, licences bought but not assigned, and the busiest people
  without Copilot, by Teams meetings, messages and emails sent, to give an
  unused licence or a trial to. A Copilot licence is told by its service
  plan, so the add-on, Copilot Business and suites that include Copilot (E7)
  all count; a suite's Copilot has no price of its own, so it isn't costed.
  From Microsoft's Copilot usage reports (`Reports.Read.All`); not offered
  in GCC High, DoD or 21Vianet.
  For Copilot Business it also shows what Microsoft's extra charges could come
  to. Between January and March 2027 Microsoft starts switching on
  pay-as-you-go charges by default when a partner buys a new subscription. The
  table has each licence, how many are paid for, when the newest was bought and
  the most they could add in a month at Microsoft's standard limit (4,000
  credits a person, in US dollars). It's a ceiling: Office Sentry can't see the
  real spending, whether charges are on or whether someone changed the limit,
  so it links to Cost Management in Microsoft's admin center. Trials, other
  Copilot licences, and education, nonprofit and government editions that say so
  in their part number aren't counted. Compare the report across clients, or
  open the change in *Microsoft's changes*, for every client to check. A bundle
  is recognised by its part number or its Business mailbox plan, because
  Microsoft's licence list doesn't have these yet.

## Licences and usage

- *Licence waste*: paid licences nobody uses (unassigned, or on disabled or
  inactive accounts), by subscription and in money a month and a year at
  your prices; the disabled and inactive accounts holding them, most
  expensive first; and people holding a licence whose features another
  licence they have already includes. Free and trial licences are left out.
- *Licence right-sizing*: people who could move to a cheaper licence, with
  the saving at your prices: nothing used in 30 days (remove the licence,
  or convert to a shared mailbox when it still receives mail), Copilot
  unused, only email used (Exchange Online Plan 1, or Plan 2 for big,
  archived or held mailboxes), no desktop Office apps used (Business
  Standard to Basic, Office 365 E3 to E1, apps-only plans removed), and
  Exchange Online Plan 2 on small mailboxes. Also lists services people are
  licensed for but don't use. Disabled and inactive accounts stay in
  Licence waste so nothing is counted twice. When the tenant hides names in
  usage reports, people show as short codes, licences are read from
  Microsoft's product names, and the page explains how to show names.
- *Licences and subscriptions*: for renewals and fixing licence problems.
  Every product with licences purchased, in a grace period, suspended,
  assigned and available, and its monthly cost at your prices; every
  subscription behind them (`/directory/subscriptions`) with its status and
  the date it next renews, lapses or is deleted, with trials and
  subscriptions in their grace period, suspended or locked listed first and
  bucketed into 30, 60 and 90 days; who holds which licence, directly or by
  group (filter by licence); group licensing errors (not enough licences,
  conflicting or missing base licences, usage location) in plain words with
  what to do; licensed accounts without a usage location; licences assigned
  both directly and by a group; and the groups that hand licences out.
  *Cost by department* adds up what the licences people hold cost a month by
  the department on their account, with what nobody has on a line of its own,
  so it comes to the same as the monthly cost. It shows to whoever can also
  open *All users*, and emailed copies leave it out.
- *Licence changes*: every paid licence given to or taken from an account,
  from Office Sentry's own kept collections (to the day for the last month,
  to the month before that), whether it came directly or from a group, and
  who made the change and when where the directory audit log has been read
  (Admin activity). Licences bought and assigned at the end of each month
  for the last year, with the cost at your prices and a chart of assigned
  against bought; headline figures say how bought licences and the monthly
  cost moved since a month ago. Free licences are left out.
- *Licence features*: what the client's licences actually cover. Each
  feature Office Sentry reports on (Entra ID P1 and P2, Intune, Defender for
  Office 365 P1 and P2, Exchange Online, SharePoint) with whether it's
  covered, the licences that provide it, how many active accounts hold it,
  and the reports and checks that have nothing to show without it; every
  licence with the features inside it; and the reports and checks this
  client's licences leave out, so nobody hunts for data that can't exist.
  The client's report lists say so too: a report its licences leave out keeps
  its place with a small lock on the Reports page and in the
  report menu, and is under *Nothing to show* on the Reports tab; its description starts with what it needs (*Needs Entra ID P2*,
  say), and its page says the licence is missing, with a link here.
  Features come from the service plans inside the licences.
- *Microsoft 365 usage*: who used email, Teams, OneDrive, SharePoint and
  the Office apps in the last 30 days (share of licensed people per
  service, and a trend from Office Sentry's own history), when each person
  was last active in each service, Office apps by platform (Windows, Mac,
  mobile, web), Office installs per person, and email and Teams activity
  counts. From Microsoft's usage reports (`Reports.Read.All`).
- In the detailed reports, what people do: what each person uses Teams on,
  how many files they open, sync and share in OneDrive and SharePoint, who
  uses Viva Engage, and how many people use each service each day. Meetings
  and hours in them are only added up by department, office, company or
  country, with groups of under five people put together with others. Also
  who sold each subscription and which services are switched off inside
  somebody's licence. No extra permission.
- In the detailed reports, who Microsoft writes to: the technical, security
  and privacy contacts Microsoft has for the client, which of them have left,
  and which were never filled in. No extra permission.
- In the detailed reports, what was behind the alerts: the files (by hash),
  links (by domain), addresses and apps Microsoft Defender calls harmful, what
  it did about each, and which are behind several alerts. Only for staff. No
  extra permission.
- Some detailed reports name what others only count: see [The extra detail](reports.md#the-extra-detail).
- *Windows 365 Cloud PCs*: every Cloud PC with its user, plan, state, when
  it was last used and what its licence costs at your prices; and the ones
  nobody uses, with no sign-in for 30 days or an account that's blocked or
  gone. One Microsoft has no sign-in for is counted separately, never as
  unused. Its check names each unused one. Needs `CloudPC.Read.All`, added
  in 2.8; until a client approves it the report says it's waiting. Not
  offered in the US DoD cloud or in China.

## Settings and service health

- *Tenant settings*: what users and guests can do without an admin
  (create tenants, register apps, join by verifying an email address,
  sign up for trials, guest directory access) against the recommended
  value, and the admin consent request workflow (reviewers, emails,
  expiry).
- *Domain names*, once you turn on [domain lookups](reading-microsoft-365.md#domain-names-and-renewals): when each of the client's domain names runs out,
  who it's registered with, its name servers and the day those changed, from the public registries. A name the registry
  extended by itself is flagged, because its new date doesn't show that anybody paid. Where a registry gives no date, the
  report says so and never works one out.
- *Microsoft deadlines*: the changes Microsoft has given a date for, and which
  ones affect this client: text and voice codes, security questions, email sent
  with just a password (SMTP AUTH), Exchange Web Services, SharePoint and
  OneDrive plans sold on their own, OneDrives going back to a smaller limit,
  custom controls in Conditional Access, older versions of Entra Connect Sync, the old memberOf rule and Windows 11 versions.
  For each: the date, who and what is affected, what happens and what to do,
  with a link to Microsoft's page. A change that couldn't be checked is listed
  as that, with the reason, never as fine. The dates come with each version of
  Office Sentry; the report says when they were last checked.
  It also has the extra charges Microsoft switches on with new Copilot Business
  licences.
- *Service health*: whether each Microsoft 365 service is working for the client, Microsoft's open outages and advisories and those resolved in the last 30 days, and the message centre's upcoming changes, those with a date to act by first (flagged when due within 30 days), then major changes. Further down the page, *Message centre revisions*: changes to Microsoft 365 post titles, deadlines and other metadata over the last 90 days. Post bodies are not read.
  It also lists the collections that couldn't be compared, and why.

## Azure

- *Azure on a page*, for clients with [Azure](azure.md) switched on: each subscription and what's in it, what it has
  spent this month against its budget, Azure Advisor's ways to spend less, and the services Microsoft is retiring that
  something there still uses.
- *Azure security and access*, for clients with [Azure](azure.md) switched on: who can change things in Azure and
  how they got that, access left behind by deleted accounts, what the network rules let anyone on the internet reach on
  each server's public address, and Defender for Cloud's score and recommendations.
- *Azure backup and updates*, for clients with [Azure](azure.md) switched on: every server in Azure with whether
  Azure Backup is really backing it up, when it last worked, the security and other updates waiting on it and whether it
  needs a restart; everything else that's backed up; and each backup vault with whether deleted backups are kept.

## Activity

- *Admin activity*: security-relevant changes from the Entra ID directory
  audit log over the last 12 months of the activity history (Microsoft keeps
  30 days, or 7 without Entra ID P1, so the history starts when Office Sentry
  first read the tenant): admin roles granted or removed (including PIM), Conditional
  Access policies added, changed or deleted, consents and app permissions,
  secrets and certificates added to apps, domain and federation changes,
  admin password resets, deleted users, security info changed by admins or
  removed by its owner, and security defaults turned on or off. Federation
  changes, new app credentials, powerful permissions approved for an app
  across the whole organisation (Office Sentry's own aside), role grants,
  Conditional Access policies deleted or switched off and security defaults
  turned off are listed first, then every change and who made them.
  Each row is one thing somebody did, though Microsoft logs one event for each
  permission or role. Those made by the same person, to the same thing, within a
  minute are one row, such as "Admin consent for everyone: 14 permissions,
  including Mail.ReadWrite", which opens to list them. The counts are of rows.
  A row is as serious as the worst event in it, and failed attempts and other
  IP addresses stay apart.
  An app that renewed its own certificate says so, and is still listed.
  An approval that covers one person says who. It's worth a second look when
  that person is an administrator, or when it reaches mail, files or accounts.
  *We expected this*, beside each change to review, records that somebody
  checked it and why, such as "Yearly renewal, ticket 4417". Anyone who can
  accept risks can use it. The change moves to *Expected changes*, with why
  and when, and is no longer counted as one to review. It stays
  under *All admin changes* and on What changed, and findings and alerts
  don't look at it. Its details say which of your staff confirmed it, and when
  the same person made the change, where that can be told. Taking it back is recorded too, and
  nothing said is ever edited. It's kept as long as the client's audit log.
  Each confirmation is for that change alone: the next one like it is there to
  review, and says when the last was confirmed. A client who can open the
  report sees why, and that your company confirmed it (the name under Branding),
  never which of your staff. So do reviews, emails, downloads and the API. All of this stays in Office
  Sentry: nothing changes in the client's Microsoft 365. The HIPAA evidence pack
  counts how many changes there were in the last 30 days, and how many were
  confirmed.
- *Files and mailbox access*, for clients who approve reading [the audit log](audit-log-addon.md): who deleted, downloaded and shared files, who opened someone else's mailbox, and the inbox rules, forwarding and mailbox permissions set up, from the client's Microsoft 365 audit log.
