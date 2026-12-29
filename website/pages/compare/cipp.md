# Office Sentry and CIPP

CIPP, the CyberDrain Improved Partner Portal, is the open-source tool many MSPs use to manage their clients'
Microsoft 365: creating and offboarding users, applying standard settings across every tenant, and alerting. It has
reports of its own too, and [has added more](https://github.com/CyberDrain/CIPP/releases) this autumn.
Office Sentry does a different job: it reads every client's Microsoft 365 each night, keeps the history and
turns it into the reports you send. They work well side by side: CIPP to make changes, Office Sentry to
report on them.

Checked on 29 December 2026 from CIPP's own site and documentation, linked under the table. If something here is out of date,
[tell us](https://github.com/JackD99/OfficeSentry/issues/new/choose) and we'll correct it.

## Side by side

| | CIPP | Office Sentry |
|---|---|---|
| **Main job** | Managing many tenants: users, mailboxes, licences, standards, alerts | Reporting on many tenants: monthly reviews, evidence, every report with its history |
| **Changes tenants** | Yes, that's the point | Never: it only reads |
| **Cost** | Free to self-host (CIPP's FAQ puts the Azure costs at about €25 a month); hosted by CyberDrain for €99 a month, however many tenants you have | Free; it runs on a server you already have, or a cloud server with 2 CPUs and 4 GB of memory |
| **Licence** | Open source (AGPL-3.0) | Open source (AGPL-3.0) |
| **Runs on** | Azure: one container on a web app, with a storage account and a key vault. Or CyberDrain hosts it for you | Two Docker containers on any Linux server, with SQLite, or Windows without Docker |
| **Reaches clients through** | GDAP relationships in Partner Center, or a service account in each client without one | One read-only app that each client's admin approves from a link, or your technician approves through GDAP, and lists your GDAP customers to add in one go |
| **History** | Secure Score over time, a timeline of what its baselines found and changed in each tenant, licence changes in the last 30 days, and the PDFs its report builder made, for 90 days by default (180 at most). Its documentation doesn't describe comparing a report with an earlier one | Each day for 30 days and each month for a year by default: what changed since last month on every report, and sign-ins and admin changes beyond Microsoft's 30 days |
| **Reports for clients** | A report builder: branded PDFs made from blocks and sent on a schedule. A cyber insurance report that answers an application's questions from the tenant's settings, and licence suggestions with the estimated saving | A branded monthly review you approve before it goes, Cyber Essentials, ISO 27001 and insurance evidence, quarterly reviews and project proposals, emailed on a schedule, and client users who sign in with their own Microsoft account |
| **Alerts** | Audit log alerts as entries arrive, which can also act, such as disabling the user, and scheduled checks as often as every 30 minutes. They go to email, a webhook or your PSA, and scheduled checks can go to your own phone or computer too. An alert that keeps coming back can be raised in severity | New findings, failed collections and its own problems, to email, Teams, Slack or a webhook; risky changes in a client's tenant (a new admin, Conditional Access or security defaults turned off) at the next collection and, from the audit log, outside forwarding, mass deletes and mailbox exports, usually within about two hours, to Teams, Slack, a webhook or your team's email; any of them can open a ticket in Autotask, ConnectWise PSA or HaloPSA |
| **Your team** | Four built-in roles, one of them read-only, and your own, which can be limited to the clients you choose | Seven built-in roles and your own, each limited to the clients you grant |

Sources: [pricing](https://cyberdrain.com/pricing/),
[FAQ](https://docs.cipp.app/troubleshooting/frequently-asked-questions),
[what it does](https://cyberdrain.com/products/cipp/features/),
[what it needs in Azure](https://docs.cipp.app/setup/setting-up-cipp/install),
[adding tenants](https://docs.cipp.app/setup/installation/gdap-invite-wizard),
[report builder](https://docs.cipp.app/user-documentation/tools/general/report-builder/builder),
[how long reports are kept](https://docs.cipp.app/user-documentation/cipp/settings-menu/settings),
[cyber insurance report](https://docs.cipp.app/user-documentation/security/posture/cyber-insurance),
[licence suggestions](https://docs.cipp.app/user-documentation/tenant/licences-and-usage/list-licenses/optimization),
[licence changes](https://docs.cipp.app/user-documentation/tenant/licences-and-usage/list-licenses/changes),
[Secure Score](https://docs.cipp.app/user-documentation/security/posture/securescore),
[baseline history](https://docs.cipp.app/user-documentation/tenant/baselines-and-alerts/baselines/alignment),
[alerts](https://docs.cipp.app/user-documentation/tenant/baselines-and-alerts/alert-configuration/alert),
[roles](https://docs.cipp.app/setup/resources/how-cipp-evaluates-roles).

## Why use both

- **Different permissions for different jobs.** CIPP needs admin rights to make changes, even though you can give
  someone a read-only role in it. Office Sentry only ever reads, so account managers, auditors and the clients themselves can use it without
  any risk of changing a tenant.
- **A record of what changed.** CIPP's timeline shows what its baselines did. Office Sentry's next collection shows the
  effect, whoever made the change: findings fixed, MFA coverage up, and the before and after in the monthly review.
- **Clients outside Partner Center.** Both can add a client without GDAP. CIPP uses a service account with admin roles
  in that tenant; for Office Sentry, the client approves its read-only app themselves.
- **They don't get in each other's way.** Office Sentry uses its own app with its own permissions, and only reads;
  nothing in CIPP needs to change.
- **Alerts and reports at different speeds.** CIPP's alerts tell you as things happen; Office Sentry's nightly
  collection tells the client what changed over the month.

## When one is enough

If you mainly manage tenants, and its report builder and insurance report cover what clients ask for, CIPP alone is enough. If you only need
reporting and evidence, or your clients want a tool that can't change anything, Office Sentry alone covers it.

[Try the Office Sentry demo](https://demo.officesentry.co.uk) ·
[All the tools compared](reporting-tools.md) · [Install Office Sentry](../../../README.md#quick-start)
