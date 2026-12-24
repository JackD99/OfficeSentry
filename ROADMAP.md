# Roadmap

Office Sentry is a read-only Microsoft 365 reporting tool for MSPs. This page says what's
planned, roughly in order. It has no dates, and it changes as I learn what other MSPs need.
Ideas and questions are welcome in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions).

What has already shipped is in the [changelog](CHANGELOG.md).

## Now: 2.12

2.12 is the current release. It adds no reports: it makes Office Sentry dependable before 3.0.

- **A simple way to 3.0, and to stay on it.** The Update button can install 3.0 when it's out, and you
  choose whether to follow the long-term version or every release.
- **Quicker with many clients**, and tested again with every report: 250 made-up clients with 83,000
  accounts fit on a server with 4 GB of memory. [What size server?](v2/docs/server-size.md) has the results.
- **Reporting fixes.** An earlier day keeps the risks accepted then, and a figure that may be short says so.
- **An API to build on**, with every field described and a test that none disappears.

2.11, just before it, added [reports on a client's Azure](v2/docs/azure.md), for the clients
you switch it on for: what's there and what it costs, whether servers are backed up and up to date,
and who can get in. They haven't been tried on a real Azure account yet. If you try them, please
[say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose).

2.10 was the first release since 2.8: what was planned for 2.9 is in it.
It brought deeper reports, and made Office Sentry easier to run and protect:

- **Backups in the app.** See that backups work, make one and restore one from a page, without a
  command line. Copies can also go to cloud storage you choose, encrypted before they leave your
  server and locked so they can't be deleted early. If the server is lost, a new one brings them
  back from its first page.
- **Help if someone breaks in.** Alerts about security events in Office Sentry itself, and one page
  to act from: lock everything down, shut out one account, or cut off one client. These controls
  act on Office Sentry only, and never change anything in a client's tenant.
- **Settings that can differ per client.** How long data is kept, alerts, support contact and more
  keep one default for everyone, with an exception for the client that needs one.
- **Eleven new reports.** Six use permissions your clients have already approved: people to look at
  first, leavers with something still open, what email protection stopped, Microsoft's deadlines,
  laptop replacement and laptop protection. Five need new read-only ones or, for software
  weaknesses, a separate app: data protection, ready for Copilot, software weaknesses, and Teams
  phone numbers and calls.
- **Audit log alerts through the day** instead of once a night.
- **A clearer look**, with one menu in both layouts, and a monthly review that opens with what needs
  a decision.
- **Faster pages for large MSPs**, starting with What changed.
- **A fuller demo**, with 32 varied made-up clients and a year of history.

Cloud backups, Azure Blob Storage above all, the cloud copy of the activity log, audit log alerts
through the day and the watch on Office Sentry's own app are new and haven't been tried on real accounts yet. If you try one, please
[say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## Next: more depth

More of the report depth that's still missing, above all from the higher-end parts of Microsoft 365
such as Purview and Microsoft Defender. The aim isn't the longest list. It's reports you'll use, and
that you can put in front of a client.

New read-only permissions come in as few batches as possible, so your clients aren't asked often,
and 3.0 won't ask for any.

If there's a report you miss, now is the time to
[ask for it](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## Before 3.0

What's left to make Office Sentry dependable enough to stay on:

- **Better recovery** of findings and emails after a crash.
- **A smoother first setup.**

## 3.0: the long-term support version

By 3.0 Office Sentry should be mostly complete: one product that works the same way throughout,
that you can install, update and leave running. It adds no big features. It brings:

- updates and restores tested from the versions before it;
- guides checked against the product, page by page;
- an API you can build on without it changing under you;
- fixes and security updates for around two years.

4.0 comes after that, a long way off.

## Ideas without a release yet

Some of these may make it in before 3.0. What other MSPs ask for decides which:

- tickets in ConnectWise and HaloPSA, and pushes to Hudu and IT Glue;
- API access for client accounts;
- backup copies to a NAS or over SFTP;
- encrypting collected data inside Office Sentry, on top of your server's disk encryption.

If you run Office Sentry for real clients, tell me what's missing in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions). It helps more than anything
else on this page.

## Not planned

Office Sentry never writes to a client's tenant. Management actions, bulk changes, fixing
findings, incident response, reading mail or chat content, an on-premises agent, GDAP management
and a Graph Explorer are out of scope.

It stays free and open source (AGPL-3.0), with no paid editions and no telemetry.
