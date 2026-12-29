# Roadmap

Office Sentry is a read-only Microsoft 365 reporting tool for MSPs. This page says what's
planned for at least the next year, roughly in order. It has no dates, and it changes as I learn what other MSPs need.
Ideas and questions are welcome in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions).

What has already shipped is in the [changelog](CHANGELOG.md).

## Now: 2.31

2.31 is the current release. It turns the add-ons into one product and redesigns every PDF, with no new permissions:

- **Nothing waits to be switched on.** One page, *What's collected*, shows how each client stands and switches the extra detail off.
- **The audit log and Defender for Endpoint** start by themselves once a client has approved them.
- **One sign-in for every Microsoft app**, and one link for a client to approve them all.
- **One client can differ** in many more settings, from its alerts and tickets to the answers on its forms.
- **Every PDF is new**: a Summary for the client's owner, or a Detailed one for whoever does the work.
- **A shorter menu**, and tables and reports that fit a tablet.

2.30 gives every page the same clear look, with nothing new to approve:

- **Every client on one row**, with every figure in it, and lists whose counts are their filters.
- **A client's Reports page that says what every report found**, in a sentence each.
- **Custom reports that show exactly what you want**: hide any figure, mix figures from different reports, and go back to an earlier
  version.
- **An easier report library to search**, with reports that repeated each other together, which leaves about 1,500.

2.29 adds to the report library, still with no new permissions:

- **More than 400 new reports**, with ones about email, devices, files, Teams, alerts and licences.
- **What changed overnight** in mailboxes, forwarding, inbox rules, sharing and more, and who makes the changes.
- **Extra detail** (on for every client from 2.31): the apps on each company computer, who changed what in
  Intune, Exchange and SharePoint, and what was behind each security alert.

It also holds everything planned for 2.28, which wasn't released by itself.

2.27 makes installing quicker and answers far more questions:

- **The report library**: specific reports, each the answer to one question, for one client or all of them.
- **Install with one command**, or from one form in Azure.
- **More answers with no new permissions**: Exchange's own admin groups, sign-ins from unmanaged devices, who can use each app,
  unused groups, cost by department and more.

2.26 makes starting easier:

- **A setup guide for new installs**, from the first sign-in to the first reports, for your own company or for clients you look
  after.
- **Office Sentry for one company**, without the pages that compare clients.

2.25 is about deciding once, and seeing what's coming before it arrives:

- **Three places for what there is to do**, each saying how much is waiting, with one owner for each job.
- **Old findings**, decided once for every client they're at.
- **Microsoft's changes**, **Renewals to prepare** and a **Year plan** for each client.
- **Checks of your own**, and checks that look at what happened, not only at settings.
- **A person's page that opens with the answer**, and one plain page for whoever decides at a client.

It also holds everything planned for 2.19 to 2.24, which weren't released by themselves.

2.18 is about running the work: one list of everything handed to you, every client against the checks you
promise, and distributors' bills compared with the licences each client really has. Nearly every report opens with its
answer, and graphs say what moved a figure.

2.15 reads security data through the day, so you hear about a risky user or a Defender alert
usually within half an hour. It says when each report was last read, and keeps more of the history Microsoft deletes.

2.14 made reports easier to find and opened whatever you select, with a page for each device. It
emails a list only when there's something new on it.

2.13 added five reports on who can get in, new starters and domain names, and *Seats to bill*. It
also connects to ConnectWise PSA, HaloPSA, Hudu and IT Glue. Those four connections are built from the vendors'
documentation and haven't been tried on a real account yet, and nor have the [Azure reports](v2/docs/azure.md) from
2.11. If you try one, please [say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose).

2.12 made Office Sentry dependable: quicker with many clients, a settled
[read-only API](v2/docs/api.md), and an Update button that can install 3.0 when it's out.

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

Backups to Azure Blob Storage have now been tried on a real account, apart from restoring a whole server from one. The
other kinds of cloud storage, the cloud copy of the activity log, audit log alerts through the day and the watch on
Office Sentry's own app haven't been tried on real accounts yet. If you try one, please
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
