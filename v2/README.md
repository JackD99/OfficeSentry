# Office Sentry: where everything is

Office Sentry reads each client's Microsoft 365 every night and turns it into reports, checks and evidence for an MSP. It's one web
app and one background worker on a server of your own, and it only ever reads. The [product page](../README.md) shows what it does,
with screenshots.

## Install it

| You have | Start with |
|---|---|
| A Linux server | [Running it on your own server](DEPLOY.md), with one command or step by step |
| Portainer, a NAS, Kubernetes, Azure, AWS or another cloud | [The deploy guides](docs/deploy/README.md) |
| Only your own computer, to try it | [Try it on your own computer](DEPLOY.md#try-it-on-your-own-computer) |
| Nothing yet | [The live demo](https://demo.officesentry.co.uk), with made-up clients |

Then follow **Get started** on your home page. [Onboarding a client](docs/onboarding-a-client.md) has the same steps in more detail,
up to the first report.

## Set it up

| To | Read |
|---|---|
| Add clients and get their approval | [Onboarding a client](docs/onboarding-a-client.md), [Onboarding many clients](docs/onboarding-many-clients.md) |
| Show a client what they're approving | [What Office Sentry reads](docs/what-office-sentry-reads.md) |
| Fix a client's connection | [A client's connection](docs/client-connection.md) |
| Give your team access | [Users, roles and sign-in](docs/users-and-roles.md), [Staff sign-in with Microsoft](docs/staff-sign-in.md) |
| Choose how often clients are read, and set up Defender, domain names or a national cloud | [Reading Microsoft 365](docs/reading-microsoft-365.md) |
| Read who opened, shared or deleted files | [The audit log](docs/audit-log-addon.md) |
| Report on Azure | [Azure](docs/azure.md) |
| Give one client, or a group, its own settings | [Defaults and overrides](docs/client-overrides.md) |
| Stop looking after a client | [Offboarding a client](docs/offboarding-a-client.md) |

## Use it every day

| To | Read |
|---|---|
| See what's new, hand on work and deal with findings | [Your day in Office Sentry](docs/daily-work.md) |
| Find a report, filter it, save it and see what changed | [Finding and reading reports](docs/reports.md) |
| Look up a person, device, mailbox, group or site, or close a leaver's account | [People, devices, mailboxes, groups and sites](docs/people-and-devices.md) |
| Compare clients | [Comparing your clients](docs/comparing-clients.md) |
| Know how checks work, promise a list of them or add your own | [Checks and our own standard](docs/standards-and-checks.md) |
| Understand a client's grade | [Client grades](docs/client-grades.md) |
| Bill seats, prepare renewals and plan the year | [Prices, seats, renewals and the year plan](docs/seats-and-renewals.md) |

## Send it to clients

| To | Read |
|---|---|
| Send the monthly review, and check it first | [Sending reports to clients](docs/sending-reports.md) |
| Design a report of your own | [Custom reports](docs/custom-reports.md) |
| Change the covers, the letter and the legal wording | [Report PDFs, covers and wording](docs/report-covers.md) |
| Fill in Cyber Essentials, insurance and supplier forms, or share them with an auditor | [Evidence](docs/evidence.md) |
| Choose what clients see, and let them sign in | [Client portal](docs/client-portal.md), [Client sign-in with Microsoft](docs/client-sign-in.md) |

## Connect your tools

[Alerts](docs/alerts.md) in Teams, Slack, email or a webhook · [Ticketing](docs/ticketing.md) in Autotask, ConnectWise PSA or HaloPSA ·
[Hudu and IT Glue](docs/hudu-and-it-glue.md) · [Read-only API](docs/api.md) · [AI assistants](docs/mcp.md)

## Look after the server

| To | Read |
|---|---|
| Update it | [Updating](docs/updating.md) |
| Back it up, and put a backup back | [Backups](docs/backups.md), [Restoring](docs/restoring.md), [The two key files](docs/keys.md) |
| Pick a server, or make it faster | [What size server?](docs/server-size.md) |
| Keep it safe | [Securing the portal](docs/securing-the-portal.md), [Keep it off the internet](docs/deploy/private.md), [If someone gets in](docs/if-someone-gets-in.md) |
| Fix something | [Troubleshooting](docs/troubleshooting.md), [Known problems](docs/known-problems.md), [Getting help](docs/getting-help.md) |

## Look something up

- [Every report](docs/report-list.md): what each one shows.
- [The check catalogue](docs/checks.md): every check, data source and permission, made from the code.
- [Security](../SECURITY.md): how your clients' data is protected, and how to report a problem.
- [What's new](../CHANGELOG.md) in each version, and [what's next](../ROADMAP.md).
- [Developer guide](../DEVELOPING.md), to change the code.
