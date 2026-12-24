# Microsoft 365 reporting tools for MSPs compared

If you look after Microsoft 365 for several clients, reporting comes from one of four places: Microsoft's own
admin centres, PowerShell scripts, management platforms that also report (such as CIPP), and dedicated
reporting tools (such as AdminDroid and Office Sentry). Each is good at something different, and plenty of
MSPs use two of them together. This page sets out which is good at what.

Checked on 24 December 2026 from each product's own site and documentation, linked below. Where a vendor
doesn't say, this page says so. Products change, so check the details that matter to you with them.

## At a glance

| | Main job | Cost | Changes tenants | History |
|---|---|---|---|---|
| **Microsoft admin centres** | Running one tenant, with some views across several | Included | Yes | Sign-ins and admin changes for 30 days, or 7 without Entra ID P1 |
| **PowerShell scripts** | Whatever you write | Free, plus your time | If you write it to | What you keep |
| **CIPP** | Managing many tenants | Free to self-host (about €25 a month of Azure), or €99 a month hosted | Yes | Secure Score over time, a timeline of its baselines, and the reports it made for up to 180 days |
| **AdminDroid** | Reporting and auditing | Free edition; paid editions priced by licensed users | Yes | Audit records for as long as you choose |
| **Office Sentry** | Reporting for MSPs | Free, on a small server of your own | Never | Each day for 30 days, then each month for a year, by default |

## Which ones are free?

- **Microsoft's own reports** come with every tenant. [Where to find each one](../how-to/reports.md).
- **PowerShell** is free, and so are the scripts in our [how-to guides](../how-to/reports.md).
- **CIPP** is free and open source if you host it yourself. You pay Microsoft for the Azure it runs on.
- **AdminDroid** has a free edition with over 140 Microsoft 365 reports. The rest are in its paid editions.
- **Office Sentry** is free and open source, with every feature included. You provide the server.

Of the tools here, CIPP and Office Sentry are open source, both under the AGPL-3.0.

## Each one in more detail

### Microsoft admin centres

Included with every tenant and the place to change anything. Most pages show one tenant at a time.
Microsoft 365 Lighthouse adds some views across clients for partners, and since November 2026 the Microsoft 365 admin
center lets you switch between tenants, with settings baselines, AI agents and AI costs across tenants in preview. Sign-in and audit logs go back 30 days (7 without
Entra ID P1 or P2) and usage reports up to 180 days, and there's nothing ready to hand to a client.

Sources: [how long Entra keeps logs](https://learn.microsoft.com/en-us/entra/identity/monitoring-health/reference-reports-data-retention),
[usage reports](https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/activity-reports),
[Microsoft 365 Lighthouse](https://learn.microsoft.com/en-us/microsoft-365/lighthouse/m365-lighthouse-overview),
[managing several tenants](https://techcommunity.microsoft.com/t5/microsoft-365-blog/multi-tenant-management-tenants-agents-and-ai-spend-in-one-place/ba-p/4573372).

### PowerShell scripts

Free and as flexible as you make them, running on your own machine or in Azure Automation, with an app or a
sign-in per tenant. History is whatever you save, and every report for a client is one you build and keep
working as Microsoft's modules change.

### CIPP

Open source (AGPL-3.0) and built for managing many tenants: users, mailboxes, licences, standard settings and
alerts. It runs in your own Azure subscription or on CyberDrain's hosting and reaches clients through GDAP in
Partner Center, or a service account in each client without it. It has a report builder for branded, scheduled reports, a
cyber insurance report and licence suggestions. It shows Secure Score over time and a timeline of what its baselines
changed. Its documentation doesn't describe comparing a report with last month's.
[Office Sentry and CIPP compared](cipp.md).

Sources: [pricing](https://cyberdrain.com/pricing/),
[FAQ](https://docs.cipp.app/troubleshooting/frequently-asked-questions),
[adding tenants](https://docs.cipp.app/setup/installation/gdap-invite-wizard),
[report builder](https://docs.cipp.app/user-documentation/tools/general/report-builder/builder),
[how long reports are kept](https://docs.cipp.app/user-documentation/cipp/settings-menu/settings),
[cyber insurance report](https://docs.cipp.app/user-documentation/security/posture/cyber-insurance),
[licence suggestions](https://docs.cipp.app/user-documentation/tenant/licences-and-usage/list-licenses/optimization),
[Secure Score](https://docs.cipp.app/user-documentation/security/posture/securescore),
[baseline history](https://docs.cipp.app/user-documentation/tenant/baselines-and-alerts/baselines/alignment).

### AdminDroid

A commercial reporting and auditing tool on a Windows server you run. The paid editions have thousands of
reports, keep the unified audit log (file, sharing and mailbox activity) for as long as you choose and can
make changes from the same screen. It reaches clients through GDAP, switches between tenants, runs one report
across a group of them, and emails branded reports on a schedule.
[Office Sentry vs AdminDroid](admindroid.md).

Sources: [for MSPs](https://admindroid.com/microsoft-365-management-tool-for-msp),
[licensing FAQ (PDF)](https://admindroid.com/resources/pdf/product/microsoft365-management/licensing-faq.pdf),
[general FAQ (PDF)](https://downloads.admindroid.com/resources/pdf/product/microsoft365-management/general-faq.pdf).

### Office Sentry

Open source (AGPL-3.0), read-only and built for MSPs: two Docker containers on a server you run (Linux, or
Windows without Docker), with one read-only app that each client's admin approves from a link, or your
technician approves through GDAP. It has 79 detail reports and 85 checks, and every report has a view across
all clients, worst first. History is kept (each day for 30 days and each month for a year by default, longer
if you choose), so each report shows what changed since last month. Sign-ins and admin changes go back
beyond Microsoft's 30 days. For clients it writes a branded monthly review, evidence for Cyber Essentials,
ISO 27001, CIS and other schemes, and insurance questionnaires, as PDF and Excel, which you approve before
they go.

## Which fits

- **A couple of clients and the odd question:** the admin centres and a few scripts are enough.
- **Changing settings across many tenants** (new users, standard settings, alerts): CIPP is built for that.
- **The biggest catalogue of reports and a long audit trail** of file, mailbox and sharing activity, with
  alerts on it: AdminDroid.
- **Monthly reporting to clients**, with history, evidence for Cyber Essentials and insurers, and every client
  side by side, from something that can't change a tenant: Office Sentry.

Many MSPs combine a management tool with a reporting one: CIPP to make the changes, Office Sentry to report
on them and keep the record.

## What Office Sentry doesn't do

Being plain about it saves everyone time:

- It never changes anything in a tenant. That's deliberate: clients and insurers can approve it knowing it can
  only read.
- It doesn't read on-premises Active Directory. File, sharing and mailbox activity from the unified audit
  log comes from the optional [audit log add-on](../../../v2/docs/audit-log-addon.md), for clients who
  approve it.
- It has 79 detail reports with filters, saved views and exports, not thousands of report variants.
- It reads each client once a night, or when you ask, and security data about every 15 minutes: admin changes, risky users
  and Defender alerts. That isn't real time. With the audit log add-on, what can't wait there is looked for every 30
  minutes. It alerts by email, Teams, Slack, a
  webhook or a ticket in Autotask, ConnectWise PSA or HaloPSA; other PSAs take alerts through the webhook.
- You run it yourself, on a Linux server with Docker (or Windows without it). There's no hosted version, and
  support is the docs and GitHub Discussions.

## Compare in detail

- [Office Sentry vs AdminDroid](admindroid.md)
- [Office Sentry and CIPP](cipp.md)

[Try the live demo](https://demo.officesentry.co.uk) · [Install Office Sentry](../../../README.md#quick-start)
