# Roadmap

Office Sentry is a read-only Microsoft 365 reporting tool for MSPs. This page says what's
planned, roughly in order. It has no dates, and it changes as I learn what other MSPs need.
Ideas and questions are welcome in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions).

What has already shipped is in the [changelog](CHANGELOG.md).

## Now: 2.7

2.7.0 is the current release. It added a read-only API for staff, a client portal where you
choose what each client sees and they can reply to recommendations, and reports on Conditional
Access changes and session controls, Message centre revisions, mailbox auditing and PIM role
activations.

## Next: 2.8

2.8 finishes the work already started. Nothing else is being added to it.

- **Numbers that agree.** The same client shows the same totals on every page, PDF, spreadsheet
  and chart. The findings spreadsheet follows what you left out at month-end, an emergency account
  isn't recognised by its name alone, and every page agrees on when data is out of date.
- **Clearer pages.** Report pages, the client comparison, the report catalogue, evidence and
  settings get a design pass. The custom report designer's drag and drop becomes predictable, and
  it works on a phone.
- **New identity and device reports.** Risk detections, access reviews, PIM for groups
  assignments, Intune admins, phishing simulations and training, Autopilot and enrolment, and
  Windows 365 Cloud PCs. These need new read-only permissions, which each client approves once.
- **More from data already collected.** More on unused apps, quarantined mail, number and
  currency formats, and scheduled report cards in Teams.
- **MCP tools for staff**, with the same read-only access as the API.
- **Peer comparison**, so a client can see how it compares with your others without naming them,
  and **time-limited links for auditors**.
- **A safer server.** Only the background worker can use the keys to your clients' tenants, and
  the Update button can install changes to the server files too.

## Then: deeper reports, from 2.9

The next few releases add the report depth that's still missing, above all from the higher-end parts of Microsoft
365 such as Purview and Microsoft Defender. The aim isn't the longest list. It's reports you'll
use, and that you can put in front of a client.

New read-only permissions come in as few batches as possible, so your clients aren't asked often,
and 3.0 won't ask for any. A list of the reports you opened last will sit beside your
favourites.

If there's a report you miss, now is the time to
[ask for it](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## Before 3.0: a stability release

No new features. It makes Office Sentry dependable enough to stay on.

- **Tested at size.** Up to 250 made-up clients with more than 50,000 accounts and a year of
  history, very large tenants, failed collections and several people using it at once. The
  results, and the server each size needs, will be in the
  [install guide](v2/DEPLOY.md#how-fast).
- **Reporting fixes.** Partly collected data says so on every review, PDF and spreadsheet, and
  comparing evidence with an earlier day uses that day's accepted risks and licences.
- **Better recovery** of findings and emails after a crash, and restore checks that notice missing
  history.
- **A smoother first setup.**
- **A simple way to update to 3.0, and to stay on it.**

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
- audit log alerts through the day instead of once a night;
- API access for client accounts;
- encrypting collected data inside Office Sentry, on top of your server's disk encryption.

If you run Office Sentry for real clients, tell me what's missing in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions). It helps more than anything
else on this page.

## Not planned

Office Sentry never writes to a client's tenant. Management actions, bulk changes, fixing
findings, incident response, reading mail or chat content, an on-premises agent, GDAP management
and a Graph Explorer are out of scope.

It stays free and open source (AGPL-3.0), with no paid editions and no telemetry.
