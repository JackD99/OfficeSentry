# Office Sentry

**Branded Microsoft 365 security and licensing reports for every client, without gathering anything by hand.**
Office Sentry reads each client's Microsoft 365 every night, keeps the history, and turns it into the reports an MSP
actually sends: a monthly review, evidence for Cyber Essentials and insurance forms, 69 detail reports, a page for
every person, mailbox, group and site, a view across all clients, and what changed since last month. It never changes
anything in a client's tenant.

- **Free and open source** (AGPL-3.0), every feature included: no editions, no per-client pricing, no telemetry.
- **Self-hosted** on a small server of your own: Linux with Docker (2 CPUs and 4 GB of memory), or Windows. Your
  clients' data stays with you.
- **One read-only app per client**, approved by the client's admin from a link you send, or by your technician
  through GDAP, picking clients from your Partner Center customer list. No agents, and Partner Center is optional.

[![CI](https://github.com/JackD99/OfficeSentry/actions/workflows/v2.yml/badge.svg)](https://github.com/JackD99/OfficeSentry/actions/workflows/v2.yml)
[![Release](https://img.shields.io/github/v/release/JackD99/OfficeSentry?label=release&color=2b4a6b)](https://github.com/JackD99/OfficeSentry/releases/latest)
[![Image](https://img.shields.io/badge/image-ghcr.io%2Fjackd99%2Fofficesentry-2b4a6b)](https://github.com/JackD99/OfficeSentry/pkgs/container/officesentry)
[![Licence](https://img.shields.io/badge/licence-AGPL--3.0-2b4a6b)](LICENSE)

[Website](https://officesentry.co.uk) · [Live demo](https://demo.officesentry.co.uk) (fictional clients, no sign-up) · [Example reports (PDF)](examples/) · [Quick start](#quick-start) ·
[How it compares](website/pages/compare/reporting-tools.md) · [What it reads](v2/docs/what-office-sentry-reads.md) · [Security model](#security-model) · [Getting help](SUPPORT.md) ·
[Technical reference](v2/README.md)

![A client's overview: key figures, what needs attention and what changed since last month](docs/screenshots/tenant-overview.png)

<sub>Every screenshot and example report here comes from fictional demo data: made-up companies, people and
`.example` domains.</sub>

## Why

An MSP's technical lead spends days a month on the same chores for every client: exporting MFA status, checking
who forwards mail outside, counting licences nobody uses, filling in insurance questionnaires, and pasting it all
into a report the client will understand. Microsoft keeps the answers in a dozen admin centres, in its own words,
with no history.

Office Sentry does the gathering every night for every client and keeps the results. The report is ready when you
need it: branded with your logo, in plain English, with what changed since last time and what to fix first. You
review it and send it, or let it email itself.

### Instead of a paid tool?

For reporting, it does the job paid tools are bought for: monthly client reviews, evidence for Cyber Essentials,
ISO 27001, CIS and insurers, 69 detail reports and 77 checks across every client, with history. What it doesn't do,
plainly:

- **It reports; it doesn't manage.** It never creates users, changes settings or fixes findings, so it sits beside
  CIPP or your RMM rather than replacing them.
- **Nightly, not real time.** It collects every night, or when you ask, and alerts by email, Teams, Slack, a
  webhook or a ticket in Autotask PSA (other PSAs through the webhook).
- **You run it.** There's no hosted version, and support is the docs and GitHub Discussions.

[How it compares](website/pages/compare/reporting-tools.md) with Microsoft's admin centres, PowerShell, CIPP and
AdminDroid, and [Office Sentry vs AdminDroid](website/pages/compare/admindroid.md) and
[Office Sentry and CIPP](website/pages/compare/cipp.md) side by side.

## What you get

### Client reports and PDFs

The **Monthly Security & Licensing Review** leads with the answer on two summary pages. *At a glance* has what was
checked, what changed, the key figures with their 4-week change and the findings by severity. *This month* has the
findings found and fixed each month, what was done and what to do next. The detail follows as an appendix: what
changed, the Secure Score trend, each failing check with the accounts affected, licence waste in money and the checks
that passed. It is a web page, a branded PDF and a spreadsheet, and reads well on a phone. The **Summary PDF** is the
two summary pages on their own ([open it](examples/monthly-review-summary.pdf)), and report plans and email schedules
can send just that.

Dates and times read the way your clients write them: pick a time zone and a date style (16 Oct 2026, Oct 16, 2026
with a 12-hour clock, or 2026-10-16) under *Settings → Branding*, and pages, emails and client reports follow.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/review.png" alt="Monthly review in the browser"></td>
    <td width="25%"><img src="docs/screenshots/pdf-review.png" alt="Monthly review PDF cover"></td>
    <td width="25%"><img src="docs/screenshots/phone-review.png" alt="Monthly review on a phone"></td>
  </tr>
  <tr>
    <td>The review in the portal</td>
    <td>The PDF, with your branding (<a href="examples/monthly-security-licensing-review.pdf">open it</a>)</td>
    <td>On a phone</td>
  </tr>
</table>

![This month: findings found and fixed each month, what was done and what to do next](docs/screenshots/review-attention.png)

Before a month's reports go out, **Month-end** lists every client to review. On each one you write the commentary,
pick what you recommend next, add notes to findings and leave out anything that client shouldn't get this month (a
check, a key figure, a whole part of the report), with a preview of the client's copy beside you. Then approve
one client or many: each is frozen as it is and emailed or published to the client's portal.
Anything you change after approving waits for a new version, so the client's portal always matches what they were sent.

**Custom reports** let an account manager build their own client report without code: drag in blocks (a
verdict, key figures, failing checks, what changed, licences, a table from any detail report, your own text),
set each one up, see it on a real client as you go, and send it with a report plan or a client's email
schedule (*Send on a schedule* on the client's Custom reports page starts one with it ticked). Start from an
executive summary, a full review, a licensing review or a **Quarterly review**: three months of Secure Score
and findings, what was fixed, the projects on the table and where each stands, licence spend and what's coming
up in the next 90 days ([example PDF](examples/quarterly-review.pdf)).

**Client documentation** is a custom report of its own: how the client's Microsoft 365 is set up today (domains
and DNS, admins, Conditional Access in plain words, sign-in methods, tenant settings, mail rules and protection,
licences and what they cover, apps, Intune and devices, Teams and SharePoint), one section per topic, without the
to-do lists. Send it monthly with a plan or email schedule and the newest copy in the client's Report history is
always the current one, instead of a document someone wrote once and nobody updated.

![The custom report editor with the Quarterly review: blocks, the layout, and a preview on a real client](docs/screenshots/design-editor.png)

### SharePoint storage: why it's full and what to clean up

When a client's SharePoint fills up, the storage report shows how full it is (its quota worked out from
its licences) and when it will be full at the current rate, where the space goes (current files, older versions,
recycle bins, Preservation Hold libraries), every site and library by size, and the largest folders and files,
files with the most version history, large files nobody has touched for two years and the biggest recycle bin
items, each with what to do about it. OneDrives that are nearly full get the same treatment.
See the full [example PDF](examples/sharepoint-storage.pdf) for a client at 88%.

![SharePoint storage: 88% used, full in about 3 months, and where the space goes](docs/screenshots/sharepoint-storage.png)

<table>
  <tr>
    <td width="60%"><img src="docs/screenshots/sharepoint-storage-files.png" alt="Largest files, with versions and last change"></td>
    <td width="40%"><img src="docs/screenshots/pdf-sharepoint-storage.png" alt="SharePoint storage PDF"></td>
  </tr>
  <tr>
    <td>The largest files, with their version history and who changed them last</td>
    <td>The same report as a PDF for the client (<a href="examples/sharepoint-storage.pdf">open it</a>)</td>
  </tr>
</table>

### Who can reach each site and team

**Site access** shows who owns, administers and can reach each SharePoint site: sites with no enabled owner or
only one, each site's owners, administrators, members and guests, what the default library grants and to whom,
every guest with the sites they can reach, and who administers many sites. **Site permissions** goes a level
deeper with SharePoint's own groups: who is in each site's owners, members, visitors and other groups, any guest in
an owners group, and the lists, libraries and subsites with permissions of their own.
**File and folder permissions** answers who can open what: every file and folder with permissions of its own, who
shared it and when, links past or near their expiry, and people outside who can edit. **Teams channels, guests and
apps** does the same for Teams: each team's private and shared channels with their members, the guests and people
from other organisations in them, the apps added to each team (custom uploads flagged) and teams nobody has used in
90 days.

![Site permissions: guests in owners groups, sites open to everyone, and who is in each site's SharePoint groups](docs/screenshots/site-permissions.png)

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/site-access.png" alt="Site access"></td>
    <td width="50%"><img src="docs/screenshots/file-permissions.png" alt="File and folder permissions"></td>
  </tr>
  <tr>
    <td>Site access: sites with no owner or one, guests, and sites open to everyone</td>
    <td>File and folder permissions: what was newly shared, links expiring, and who can open each item</td>
  </tr>
</table>

### Who deleted, shared or opened what

The optional **audit log add-on** reads each approving client's Microsoft 365 audit log every night. **Files and
mailbox access** then shows who deleted, downloaded, moved or shared files, the anyone links made, mail read, sent
or deleted by an admin or a delegate, and inbox rules, forwarding and mailbox permissions set up, with what needs a
look first at the top. It keeps two years by default, where Microsoft's own search keeps 180 days, and never what's
in a file or an email. Every client, with the add-on or not, is also checked for an audit log that's switched off.
[Setting up the add-on](v2/docs/audit-log-addon.md)

<!-- since 2.10.0 -->
What can't wait, such as mail being forwarded outside or a mass delete, is looked for every 30 minutes, and you
usually hear within about two hours in Teams, Slack, email or Autotask.
<!-- /since -->

### Detail reports you can filter, save and export

69 detail reports across identity, email, files and Teams, devices and licences. Every table can be filtered by its
values (or by age, for dates), sorted and have columns hidden; the view can be saved and reused on any client, and
the PDF, XLSX and CSV downloads contain exactly the rows shown. Every headline figure opens the rows behind it.
Trim a long report before it goes to a client: leave out the rows with a value you don't need, keep only the first 10,
25, 50 or 100 rows in the order you sorted, or leave a whole table out. Make the view the team's default and the report
opens that way for every client.
Star the reports you use most and they list first on every client, and *Switch client* starts with the clients you
opened last.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/mfa.png" alt="MFA coverage"><br>MFA coverage: who has set up MFA, who is required to, and where the two don't match</td>
    <td width="50%"><img src="docs/screenshots/mail-forwarding.png" alt="Mail forwarding"><br>Mail forwarding: every forward outside, by admin setting or inbox rule</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/mailbox-permissions.png" alt="Mailbox permissions"><br>Mailbox permissions, with leavers and outside accounts flagged</td>
    <td><img src="docs/screenshots/licence-rightsizing.png" alt="Licence right-sizing"><br>Licence right-sizing: who could move to a cheaper licence, and the saving</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/sign-ins.png" alt="Sign-in activity"><br>Sign-in activity: password guessing, unusual countries, sign-ins without MFA</td>
    <td><img src="docs/screenshots/subscriptions.png" alt="Licences and subscriptions"><br>Licences and subscriptions: cost, renewals, trials and assignment errors</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/conditional-access.png" alt="Conditional Access coverage"><br>Conditional Access in plain words, and who each policy really covers</td>
    <td><img src="docs/screenshots/devices.png" alt="Devices"><br>Devices: Windows support dates, compliance, encryption, check-ins</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/licence-changes.png" alt="Licence changes"><br>Licence changes: who was given or lost a licence, and licences bought and assigned month by month</td>
    <td><img src="docs/screenshots/mail-flow.png" alt="Mail flow by domain"><br>Mail flow by domain: mail received and sent, quarantined and failed mail, top spam and phishing recipients</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/teams.png" alt="Teams channels, guests and apps"><br>Teams: private and shared channels, the guests in them and the apps added</td>
    <td><img src="docs/screenshots/admin-units.png" alt="Administrative units"><br>Administrative units: membership and who administers each unit</td>
  </tr>
</table>

There are 69 in all: mailboxes, inbox rules, shared mailboxes, mailbox size and its trend, automatic replies, mobile
devices, distribution lists, mail flow per domain, legacy sign-ins, passwords and sign-in methods, admins and roles,
administrative units, apps and consents, guests and sharing, groups and Teams, Teams channels with their guests and
apps, empty, nested and expiring groups, who can reach each SharePoint site and who is in its groups, who can open
each shared file and folder, email domains with SPF, DKIM, DMARC and MTA-STS, hybrid identity, admin activity,
licence changes month by month, tenant settings, Microsoft 365 usage, Secure Score and more. The
[technical reference](v2/README.md#reports) describes them by area, and the
[catalogue](v2/docs/checks.md#detail-reports) lists every one with the data it reads. The **Reports** page finds any
of them by name or by the job you're doing ("Offboarding check", "Insurance renewal", "Storage cleanup").

<!-- since 2.9.0 -->
New in 2.9: **Laptop replacement plan** shows which laptops to replace now and over the next few years, why, and what to
budget, from their age and whether they can run Windows 11. **Laptop protection** shows whether Microsoft Defender
Antivirus is on, up to date and scanning on every Windows computer, and which threats still need someone.

**People to look at first** shows whose account would worry you most if it were stolen, with the reasons in words, and
**Leavers, fully closed** lists everyone who has left with what's still open on their account: licences, forwarding,
phones, shared files, devices and groups.

**Microsoft deadlines** takes the changes Microsoft has given a date for, such as the end of text and voice
codes, Exchange Web Services and email sent with just a password, and shows which ones affect this client, who and what
is affected, and what to do before the day. Each links to the Microsoft page the date comes from.
**Coming up** adds Apple's certificate and tokens in Intune before they run out, **Admins and roles** shows what
each role asks for when someone activates it, and **Security alerts** shows data loss and insider risk alerts apart from
the rest. None of it needs a new permission.
<!-- /since -->

New in 2.8: **Quarantine and threats** shows what Exchange Online quarantined, who is sent the most phishing and
malware, and the threats someone released. **Risk detections** says why Microsoft flagged each risky sign-in or
account, and **Access reviews** shows every review, who reviews and what they decided. **Intune admins** lists who can
manage devices and whether they have MFA. **Autopilot and enrolment** lists the computers registered with Windows
Autopilot, which of them were never set up, and whether Intune lets people enrol their own devices. **Windows 365 Cloud
PCs** shows who has a Cloud PC, when each was last used, and what the ones nobody uses cost a month. **Phishing
simulations and training** shows what each of Microsoft Defender's simulated phishing emails caught, who keeps falling
for them and who still has training to finish, and answers the insurance and compliance questions about staff training
where it shows enough. **Unused apps** now lists the client's own app registrations too, and flags the ones nobody uses
whose secret or certificate still works.

<!-- since 2.9.0 -->
New in 2.9: **What email protection stopped** shows the phishing, malware and spam Microsoft caught over 90 days, the
dangerous links people clicked, and the email settings weaker than Microsoft recommends.
<!-- /since -->

<!-- since 2.10.0 -->
New in 2.10: **Data protection** shows whether anything stops sensitive data from leaving by email, files or Teams, who
can use which sensitivity label, and how long things are kept. **Ready for Copilot** shows what people could suddenly
find if Copilot were switched on: sites and files open to everyone, sites nobody looks after, and what keeps sensitive
files out of its answers.

New in 2.10: **Software weaknesses** shows which updates would close the most known weaknesses on a client's devices,
which ones already have a published attack, and which software is no longer supported, with a short summary the client
can read. It needs Defender for Business or Defender for Endpoint Plan 2.

New in 2.10: **Teams phone numbers** lists every number a client has in Teams, the ones nobody uses, and the people
paying for a Calling Plan without a number. **Teams phone calls** shows what calls cost each month, who made them, where
they went and which numbers nobody rings. It keeps monthly totals only, never a call or the number at the other end, and
opens only for the roles you choose.
<!-- /since -->

Also new in 2.8: staff can connect an AI assistant such as Claude or Microsoft Copilot through a
[read-only connection](v2/docs/mcp.md) that sees only what they see, off until an administrator turns it on, with a
choice of which clients it may read. Figures are written the way you choose, such as 1,234.56 or 1.234,56, with the
currency sign before or after the amount.

New in 2.7: **Conditional Access change history** shows every policy added, edited or removed in the last 90 days, with
the values before and after, and **Conditional Access session controls** shows how often people must sign in and what
happens to their sessions. **Message centre revision history** shows which of Microsoft's announcements changed, and
which deadlines moved. **Mailbox auditing** compares each mailbox with the organisation's default, and **PIM role
activations** shows who switched on an admin role and when. None of them needs a new permission.

New in 2.6: **Microsoft 365 Copilot** shows who uses the Copilot licences you pay for and in which apps, the unused
ones and what they cost a month, and the busiest people without Copilot to give one to. **AI agents** lists the
agents with their own identity in Entra ID, which app made each and what it can reach on its own, flagging those that
can read mail or files or hold an admin role. It needs one new read-only permission, `AgentIdentity.Read.All`.
**Outlook and mail apps** shows who is still on an Outlook Microsoft no longer supports and who sends or fetches
mail with POP, IMAP or SMTP apps, and **Licence features** shows what a client's licences actually cover and which
reports and checks they leave out.

New in 2.4: **Security alerts**, Microsoft Defender's open incidents and alerts with who is dealing with each, and **Service health**, Microsoft's outages and the message centre's changes with a date to act by. The Devices report adds which computers back up their local admin password with Windows LAPS. **Installed apps** lists every app Intune has found on managed devices, remote access tools first, and **Trusted organisations and locations** shows whose MFA the tenant accepts and the named locations Conditional Access trusts.

![The Reports page: every report, searchable, grouped by job](docs/screenshots/reports-library.png)

### A page for every person, mailbox, group and site

Everything about one account on one page: sign-in, MFA and methods, admin roles, licences and what they're used for,
mailbox forwarding and delegates, devices, sharing, the administrative units it's in, and a "Needs attention" list,
with how the account has changed over time. Useful for offboarding checks and "was this account compromised?"
questions.

![An account page: needs attention, MFA, admin roles, licences and devices](docs/screenshots/person.png)

Mailboxes get the same treatment: **Users → Mailboxes** lists every mailbox with its size, forwarding and who
else can open it, and each has a page with its size and growth over time, inbox rules, access, protocols, automatic
reply, the phones syncing it and what changed. Mailbox addresses in reports and search results open it.
So do groups: **Users → Groups and teams** lists every team, Microsoft 365 group, security group and distribution
list, and each has a page with its owners and members, what membership gives (Conditional Access, admin roles,
licences), its mail and team site, how it's set up and what changed.
And SharePoint sites: **Users → Sites** lists every site with its storage, sharing links and last activity, and
each has a page with its storage and what fills it, how it's shared, the team behind it, its activity and what
changed. Site addresses in reports and on group pages open it.

<table>
  <tr>
    <td width="33%"><img src="docs/screenshots/mailbox-page.png" alt="A shared mailbox's page"></td>
    <td width="33%"><img src="docs/screenshots/group-page.png" alt="A team's page"></td>
    <td width="33%"><img src="docs/screenshots/site-page.png" alt="A SharePoint site's page"></td>
  </tr>
  <tr>
    <td>A shared mailbox: size, rules, who can open it</td>
    <td>A team: owners, members and what membership gives</td>
    <td>A site: storage, sharing, the team behind it and its findings</td>
  </tr>
</table>

### Acting on a finding

Open any row of a client's Findings tab and the finding's sheet opens beside the table: the evidence behind it
(for an account, the facts from its page), its history (first seen, came back, accepted and by whom), where else
the same check fails across your clients, the fix as numbered steps, and the text to act on it. **Copy for a
ticket** puts a ready-made ticket on the clipboard, **Email the contact** opens a prefilled email to the client's
contact in your own mail app (Office Sentry sends nothing itself), and **Accept risk** is there too. The team can
keep a note on a finding and hand it to a colleague who sees that client; notes and hand-offs stay inside the
team and never reach a client's reports or emails. Nothing is ever written to the client's tenant.

![A finding's sheet beside the Findings table: evidence, history, where else it fails, the fix and the ticket text](docs/screenshots/finding-sheet.png)

### Across all clients, and what changed

The **Clients** page puts every client side by side, worst first, with the monthly review's figures; pick any
report from its menu to compare it across every client (one row each, every figure clickable). **What changed**
lists month-over-month changes: new and fixed findings, admin, account, Conditional Access, forwarding, app, device
and group changes, and a row-by-row comparison of every detail report.

**Over time** puts one measure for every client side by side, month by month over the last year: open critical and
high findings, Secure Score, users with MFA or unassigned paid licences. Each value is shaded by how good it is, and
the clients that slipped come first.

**Our work this quarter** shows what your team got done across its clients over the last three months: findings
fixed (and how many were critical or high), risks accepted with the client, whose Secure Score went up and how many
unused paid licences were cut, by client, by month, by check and by the person each finding was handed to. Take it
to the management meeting as a branded PDF, or show a prospect the same PDF with client and team names left out.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/all-tenants.png" alt="The Clients page showing MFA coverage for every client"></td>
    <td width="50%"><img src="docs/screenshots/what-changed.png" alt="What changed across all clients"></td>
  </tr>
  <tr>
    <td>Clients, with MFA coverage picked: one report for every client (the monthly review's figures as a <a href="examples/all-clients-monthly-review.pdf">PDF</a>)</td>
    <td>What changed in the last 30 days, most important first (<a href="examples/what-changed-all-clients.pdf">PDF</a>)</td>
  </tr>
</table>

The **Office board** puts every client on one dark screen for the office TV: a tile per client with its grade, open
critical and high findings and Secure Score, the ones with something new, a failed collection or something due
first, and the day's figures above them. It refreshes itself, and when the clients don't all fit, the quiet ones
take turns.

### Emailed reports and alerts

Send any mix of reports weekly, monthly or quarterly at a time in the client's timezone: the client's people get
the email, your team a hidden copy. Saved views go too, with your filters, columns and sort, for one client or
across every client. Stale data is collected again first. There's a cross-client digest for your team, alert
emails when a scan finds something new and critical, and Teams, Slack or webhook alerts, including "the October
report for Contoso is ready" with a link into the portal. Every send is
logged, failures retry automatically, and you can preview at desktop and phone width.

The same webhook can tell you when someone makes a risky change in a client's tenant, read from its directory audit
log at each collection: "Contoso: bob@contoso.com made Global Administrator", a Conditional Access policy deleted or
turned off, security defaults turned off, or a sign-in method removed from an admin. Each change is posted once,
with who made it and when.
With the audit log add-on on, it also tells you when mail forwarding is set or an inbox rule forwards or deletes mail,
someone deletes 100 files in an hour, an admin opens someone else's mailbox, auditing is turned off or a mailbox
export is requested. A team without Teams or Slack can have these changes emailed to its team contacts instead.

Today's ledger can also go to your team by email every weekday morning: what happened across your clients since
the last one, worst first, for people who start the day in their inbox.

With **Autotask PSA** connected, the alerts you choose become tickets in your Autotask, in the client's company:
new findings, risky changes, a collection that starts failing and Office Sentry's own problems. One ticket per
problem, with the priority set by its severity and a note added when it clears.
[Connecting Autotask](v2/docs/autotask.md)

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/emailed-reports.png" alt="A client's emailed reports"></td>
    <td width="50%"><img src="docs/screenshots/email-schedule-form.png" alt="Scheduling an email"></td>
  </tr>
  <tr>
    <td>Schedules, alerts, contacts and the delivery history</td>
    <td>Choosing what to send and when</td>
  </tr>
</table>

### Evidence and certifications

The **Evidence page** starts with the scheme the client is going for. **Cyber Essentials** and **Cyber
Essentials Plus** are judged from the data as an assessor would, control by control: *Pass*, *Fail* (any gap
fails; the auto-fail questions are marked), *Partly*, or *Your evidence* where Microsoft 365 can't show it
(firewalls, patching, anti-malware), with the figures, the fix and a text to paste. A control isn't a Pass while
something it rests on couldn't be checked. The page leads with what to
fix before applying, compares with last month or last year, says what the CE Plus assessor will test, and
carries the answers for the IASME portal with one-tap copy; downloads come as PDF, Word, text, XLSX and CSV.
**IASME Cyber Assurance**, **ISO/IEC 27001 Annex A** and **UK GDPR** (the ICO's security outcomes and the
accountability records) are judged the same way, and so are the **CIS Microsoft 365 benchmark**, **NIST CSF
2.0**, **SOC 2** and Australia's **Essential Eight** for clients asked to map to them. The **cyber insurance proposal** and **supplier security
questionnaire** packs turn the same data into answers in each form's wording, with a text to complete where
Microsoft 365 can't answer; one written answer fills every pack.

For US healthcare clients and their business associates, the **HIPAA Security Rule** pack judges the administrative,
physical and technical safeguards Microsoft 365 can show (unique accounts, MFA, audit logs, encryption, sharing and
how mail travels), says which are required and which addressable, and leaves the risk analysis, training,
contingency plans and business associate agreements as text to complete.

![The Evidence page: each pack's verdict, grouped by UK certification, insurance and supplier questionnaires, data protection and frameworks](docs/screenshots/evidence.png)

<table>
  <tr>
    <td width="60%"><img src="docs/screenshots/cyber-essentials.png" alt="Cyber Essentials evidence"></td>
    <td width="40%"><img src="docs/screenshots/pdf-evidence.png" alt="Cyber Essentials evidence PDF"></td>
  </tr>
  <tr>
    <td>Cyber Essentials: what to fix, each control's verdict and the text to paste</td>
    <td>The pack as a PDF (<a href="examples/cyber-essentials-evidence.pdf">open it</a>; the <a href="examples/insurance-evidence-pack.pdf">insurance pack</a>)</td>
  </tr>
</table>

### Recommended projects

**Projects** turns each client's findings into the projects an account manager can sell: no Conditional Access
becomes an *Identity and Conditional Access* project, unencrypted laptops a *Device management* one, missing
Business Premium features a *Security licence upgrade*, a small business still syncing accounts from an office
server *Move to cloud-only accounts*, and so on. A project is half a day's work or more; anything smaller, like
registering MFA for one admin, and repairs, like directory sync that has stopped, are quick fixes the team just
does, listed on the client's page. Every client's recommendations sit in one list, worst first, with what was
found, how big the job is, a rough estimate and where it stands (suggested, proposed, agreed or declined, with a
note). Each client's page downloads a branded proposal PDF to send them, listing only the work their findings call
for. A project drops off by itself once its findings are fixed.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/projects.png" alt="Recommended projects for every client"></td>
    <td width="50%"><img src="docs/screenshots/tenant-projects.png" alt="One client's recommended projects"></td>
  </tr>
  <tr>
    <td>Every client's recommended projects, worst first</td>
    <td>One client's projects with the findings behind them (<a href="examples/recommended-projects.pdf">proposal PDF</a>)</td>
  </tr>
</table>

**Check a prospect** does the same groundwork for a company that isn't a client yet. Type its domain (or paste
its web address or someone's email address) and Office Sentry reads what anyone on the internet can see: whether
it's on Microsoft 365, whether its people sign in with Microsoft or through another system such as AD FS, who
receives its mail, and its SPF, DMARC, DKIM, MTA-STS and TLS reporting records. Nothing is read from their tenant
and nobody there is asked anything. The result is a verdict, what to raise in the meeting with why it matters and
what you'd do, and what's already good, with a branded PDF to leave behind. It opens from the Clients page and the
Projects page, for whoever updates projects.

### A grade for every client

Every client gets a **grade from A to E**: one letter to put in front of a client, worked out the same way for
everyone, with the rules published so you can say exactly why they are a C and what makes them a B. The checks are
grouped into five parts (admin accounts, sign-in and accounts, mail, devices, and sharing and apps); a part's grade
is its worst open finding after accepted risks are set aside, and the grade is the worst part, so one critical gap
keeps a client out of A and B whatever else is in good shape. A critical finding still counts when its part isn't
graded. The grade sits beside the client's name on every page about them, shows on the Clients page and leads the
figures on their Overview, and its own page shows what moves each part, the grade on each of the last twelve
month-ends, and how the client compares with the others you look after of about the same size (the median grade,
Secure Score, MFA coverage, open critical and high findings and licence waste per user), without naming any of
them. Nothing about a client leaves your install. The rules are in [Client grades](v2/docs/client-grades.md).

You can show a client how they compare, too: their grade and key figures beside the usual range of your other
clients, as a block in a custom report or on their home page. It's off until you choose it, never names or counts
another client, and leaves out any figure fewer than five others have.

### Links for auditors

Give an auditor or insurer one client's evidence pack without an account. The link opens a copy of that pack, with
your branding and its downloads, for 30 days at most. You can revoke it at any time and see when it was opened. It's
off until an administrator turns it on ([Auditor links](v2/docs/auditor-links.md)).

### A view for clients

Client users can sign in too. They see only their own organisation's reports, key numbers and downloads, never
collection internals, run logs or other clients. You choose which pages, detail reports and evidence schemes they see,
for every client, a client group or one client, and *See as this client* shows you the result. Clients can mark a
recommendation done on their side or ask you about it; their replies appear on your Today page, and you answer on the
client's page. Nothing they do changes Microsoft 365 ([Client portal](v2/docs/client-portal.md)).

They can sign in with their own work Microsoft account, under
their organisation's own MFA, from their own tenant only: no guest accounts in yours and no passwords to hand
out ([Client sign-in](v2/docs/client-sign-in.md)).

![What a client sees when they sign in](docs/screenshots/client-view.png)

### Your team, each with the access they need

Everyone at your MSP has a role made of capabilities, and sees only the clients they're given. Seven roles are built
in: Administrator, Team leader, Second line, First line (looks things up, changes nothing), Account manager
(licences, renewals, month-end reports and projects), Auditor (every report, read-only) and Client viewer. **Settings
→ Users → Roles** changes what a built-in role holds or adds your own, and **Customise** on a person's page gives or
takes away single capabilities, everywhere or on one client. Staff can sign in with their Microsoft work account,
under your own Conditional Access and MFA, with their role assigned in Entra ([Staff
sign-in](v2/docs/staff-sign-in.md)).

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/roles.png" alt="Roles"></td>
    <td width="50%"><img src="docs/screenshots/staff-sign-in.png" alt="Staff sign-in"></td>
  </tr>
  <tr>
    <td>Roles: what each kind of person can see and do</td>
    <td>Staff sign-in: one button sets up sign-in with Microsoft</td>
  </tr>
</table>

### Use the data in your own tools

A **read-only API** gives your own scripts and reporting tools the same clients, findings, reports, changes and evidence
as the portal, as JSON. It's off until an administrator turns it on. Each person makes their own token, which expires and
never sees more than that person can. Client accounts can't use it. [Read-only API](v2/docs/api.md) has the steps and
every address.

### Managing clients

Adding a client shows a setup checklist that ticks itself off: admin consent, Global Reader, the first collection
and every permission granted. **Client settings** lists every client's connection health, worst first, and each
client's **Settings → Manage** page says in plain words what's wrong and where to click to fix it. When a release asks for new
permissions, **Update the app** adds them to your app registration with one sign-in, and the Onboarding tracker
lists the clients still to approve them, each with a **What's new** page: the email to send, the approval link and a
PDF saying what each permission reads. Clients can be paused or archived, and **Offboard** walks through a final
export and the client's side, then deletes the client and everything stored for it, with no SQL.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/client-tenants.png" alt="Client settings: connection health for every client"></td>
    <td width="50%"><img src="docs/screenshots/manage-tenant.png" alt="A client's Manage page"></td>
  </tr>
  <tr>
    <td>Connection health for every client</td>
    <td>One client's connection, permissions and settings</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/onboarding.png" alt="The onboarding checklist for a new client"></td>
    <td><img src="docs/screenshots/dark-sharepoint-storage.png" alt="Dark mode"></td>
  </tr>
  <tr>
    <td>The checklist for a client being added</td>
    <td>Dark mode follows your system setting
    unless you choose Light or Dark on your My account page, where staff also pick a colour
    </td>
  </tr>
</table>

## Example reports

[`examples/`](examples/) has real exports from the demo data: the monthly review (PDF and XLSX) and its summary PDF,
a quarterly review, Cyber Essentials evidence, the insurance evidence pack, SharePoint storage, MFA coverage, mailbox
permissions, mail forwarding, licence right-sizing, sign-in activity, sign-in methods, subscriptions, Conditional
Access, an account page, What changed, the Clients page and a recommended projects proposal. All of it is fictional.

## Security model

Office Sentry holds read access to many clients, so it is built to do as little as possible with it.

- **Read-only by construction.** One multi-tenant Entra app asks only for read permissions (`*.Read*`, plus
  `Exchange.ManageAsApp`). The Graph client has no write methods, and the Exchange client refuses any cmdlet that
  isn't on a fixed allow-list of `Get-` cmdlets. It never creates or changes anything in a client's tenant.
- **The audit log add-on is a second app with one permission** (`ActivityFeed.Read`), off until you turn it on and approved by each client you ask. It keeps file, sharing and mailbox events, never what's in a file or an email.
- **The Defender app is another**, with four read permissions, approved only by the clients that have Defender for Endpoint. <!-- since 2.10.0 -->
- **Certificate sign-in, no credential files.** The app signs in with a certificate whose private key is encrypted
  in the database. Secrets and private keys are never downloadable; only the public `.cer` is, by admins.
- **Tenant isolation and roles.** Deny by default: people see only the clients they're granted, every client
  page goes through one access check, and anything else returns 404. What they may do there is a role made of
  capabilities ([Your team](#your-team-each-with-the-access-they-need)), narrowed or widened per person and per
  client by an admin. Clients see only their own reports.
- **The one thing it sends is your own email:** reports and alerts, through your mail server or a separate app in
  your own tenant that can only send mail (`Mail.Send`).
- **The portal itself:** staff can sign in with their own Microsoft account (Entra ID, under your Conditional
  Access and MFA; roles assigned in Entra), or with two-step sign-in, which is required for everyone on new
  installs, client accounts included; wrong passwords
  slow down the address they come from rather than locking the account, so nobody can lock a colleague out;
  server-side sessions, CSRF protection, a strict Content Security Policy with no external assets, and encrypted
  secrets with key rotation.

Details are in [SECURITY.md](SECURITY.md) and [Securing the portal](v2/docs/securing-the-portal.md).

## What it reads

[What Office Sentry reads](v2/docs/what-office-sentry-reads.md) is written for a client's owner or IT contact who
has been asked to approve access: every permission, what is and isn't read (no email contents), where the data is
kept and how to remove access. Send it with the consent link.

## Quick start

Office Sentry runs as two containers (the portal and a worker) from one image, with everything stored in one
Docker volume.

Download `docker-compose.yml`, `Caddyfile` and `env.example` from the newest
[release](https://github.com/JackD99/OfficeSentry/releases) into a folder on a Linux server with Docker, then:

```bash
cp env.example .env           # set OFFICESENTRY_BASE_URL, OFFICESENTRY_DOMAIN and OFFICESENTRY_TIMEZONE
echo COMPOSE_PROFILES=https >> .env    # Caddy, for HTTPS with a certificate from Let's Encrypt
docker compose up -d
```

The image is [`ghcr.io/jackd99/officesentry`](https://github.com/JackD99/OfficeSentry/pkgs/container/officesentry),
public, for amd64 (Intel and AMD) and arm64 servers. It is built and
scanned by GitHub Actions from a tagged release, with a signed build provenance you can check
([SECURITY.md, "Checking a release"](SECURITY.md#checking-a-release)). Each release lists what changed,
and anything to do before updating, in [CHANGELOG.md](CHANGELOG.md). **Settings → Updates** shows those notes for
every newer release, and an optional **Update** button installs one: it checks the release's signature, restarts
Office Sentry on it and goes back by itself if it doesn't start ([The Update button](v2/DEPLOY.md#the-update-button)).

Leave out the `COMPOSE_PROFILES` line if you already have a reverse proxy, and point it at
`http://127.0.0.1:8000`. Then:

1. Run `docker compose logs web` and open the link on the line starting **No admin account yet** to create the
   first admin (with two-step sign-in). Your home page then shows a **Get started** checklist (the app connection,
   your first client, its consent and its first collection), which ticks itself off as you go.
2. Open **Settings → App connection** and press **Sign in to Microsoft**. The page shows a code and Microsoft's
   link: enter the code there and sign in as an admin of **your own** (MSP) tenant who can create app
   registrations. Office Sentry then creates its multi-tenant, read-only app with a certificate and saves it, with
   nothing to type on the server. (`docker compose run --rm worker python -m officesentry create-app` does the
   same from the command line.)
3. Add your first client on the same page and follow its checklist: a Global Administrator of the client's
   tenant grants consent, you assign Global Reader, and the first collection runs.

Stuck? [Troubleshooting](v2/docs/troubleshooting.md) covers the common errors, such as `AADSTS50011` on the
consent page, mailboxes failing without Global Reader and the worker not running. For anything else,
**Settings → Support** makes a support package to attach to a bug report, with secrets and client names taken
out ([Getting help](v2/docs/getting-help.md)).

[v2/DEPLOY.md](v2/DEPLOY.md) covers HTTPS, the collection schedule, retention, backups and updating. Running
Portainer, a NAS, Kubernetes, Azure, AWS or another cloud? The [deploy guides](v2/docs/deploy/README.md) start
from there.

## Documentation

- [Technical reference](v2/README.md): every report and check by area, Exchange data, sign-in security and settings
- [Running it on your own server](v2/DEPLOY.md)
- [Deploy guides](v2/docs/deploy/README.md): Portainer and other container managers, Unraid, Synology and
  TrueNAS, Kubernetes, Azure, AWS, other clouds and Cloudflare
- [Staff sign-in with Microsoft](v2/docs/staff-sign-in.md): let your team sign in with their Entra ID account
- [Client sign-in with Microsoft](v2/docs/client-sign-in.md): let your clients' people sign in with their own
  work account
- [Adding a client](v2/docs/onboarding-a-client.md): from a client's name to their first report
- [Adding many clients](v2/docs/onboarding-many-clients.md): a spreadsheet or Partner Center, and following approvals
- [Connection health and data collection](v2/docs/client-connection.md): every warning and error, and its fix
- [Pausing, archiving and offboarding](v2/docs/offboarding-a-client.md)
- [Client grades](v2/docs/client-grades.md): how a client's A to E grade is worked out, its history and comparison
- [What Office Sentry reads](v2/docs/what-office-sentry-reads.md): for clients approving access
- [Check catalogue](v2/docs/checks.md): every check, data source, detail report and permission
- [Troubleshooting](v2/docs/troubleshooting.md): the common setup and collection errors and their fixes
- [Getting help](v2/docs/getting-help.md): where to look first, the support package and what it leaves out
- [Autotask PSA](v2/docs/autotask.md): tickets in your Autotask for the alerts you choose
- [If someone gets in](v2/docs/if-someone-gets-in.md): security alerts, lockdown, and what to do about a compromised account, client or server <!-- since 2.9.0 -->
- [Securing the portal](v2/docs/securing-the-portal.md): hardening defaults, what you have to do, reverse proxies
- [How it compares](website/pages/compare/reporting-tools.md): Office Sentry next to Microsoft's admin centres,
  PowerShell, CIPP and AdminDroid
- [Example reports](examples/)
- [Roadmap](ROADMAP.md): what's planned next, and what never will be
- [Changelog](CHANGELOG.md): what changed in each release

## Development

All code is in [`v2/`](v2/): Flask, SQLite and WeasyPrint, with one background worker and no Redis or Celery.

```bash
cd v2
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff format . && ruff check . && pytest
OFFICESENTRY_INSECURE_COOKIES=1 python -m officesentry web   # http://127.0.0.1:8000
```

`python scripts/demo_data.py --data-dir /tmp/officesentry-demo` builds demo clients to click around in.
The screenshots and example reports here are made by `python scripts/screenshots.py` from the same demo data;
re-run it when the UI or reports change. [DEVELOPING.md](DEVELOPING.md) is a short tour of the code and tests, and
[CONTRIBUTING.md](CONTRIBUTING.md) has the conventions.

## Getting help and contributing

[SUPPORT.md](SUPPORT.md) says where to go for what: [Troubleshooting](v2/docs/troubleshooting.md) for setup
errors, [Discussions](https://github.com/JackD99/OfficeSentry/discussions) for questions, and the
[issue forms](https://github.com/JackD99/OfficeSentry/issues/new/choose) for bugs (attach the support package
from the portal's Settings) and for report, check and feature requests. Issues are public: never paste a
client's data.

Pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the conventions and how every change is
checked, and [DEVELOPING.md](DEVELOPING.md) is the tour of the code. Everyone taking part agrees to the
[code of conduct](CODE_OF_CONDUCT.md).

## Security issues

Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md). Don't open a public issue.

## Licence

Office Sentry is free software under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only).
You can use, change and share it; if you run a modified version for others over a network, you must offer them
its source code under the same licence.
