# Roadmap

Office Sentry is a read-only Microsoft 365 reporting tool for MSPs. This page says what's
planned, roughly in order. It has no dates, and it changes as I learn what other MSPs need.
Ideas and questions are welcome in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions).

What has already shipped is in the [changelog](CHANGELOG.md).

## Now: 2.8

2.8 is the current release. It finishes the work that was already started:

- **Numbers that agree.** A client's open findings are counted the same way on every page, PDF,
  spreadsheet and chart, and every page agrees on when data is out of date.
- **Clearer pages.** Report pages, the client comparison, the report catalogue, evidence and
  settings had a design pass. The custom report designer's drag and drop is predictable, and it
  works on a phone.
- **New identity and device reports.** Risk detections, access reviews, Intune admins, phishing
  simulations and training, Autopilot and enrolment, and Windows 365 Cloud PCs. They need new
  read-only permissions, which each client approves once.
- **A warning for people who lose text and voice codes.** When Microsoft stops sending its own
  sign-in codes, you'll already know who has no other second factor.
- **More from data already collected.** Quarantined mail and threats, more on unused apps, a choice
  of number and currency formats, and key figures in the report posts to Teams.
- **AI assistants, if you want them.** Staff can ask an assistant about the clients they look
  after. It's read-only and off until you turn it on, and you choose which clients assistants may
  read.
- **Peer comparison**, which shows how a client compares with your others without naming them, and
  **time-limited links for auditors**.
- **Safer keys and easier updates.** Only the background worker can use the keys to your clients'
  tenants, and from this release on the Update button can install changes to the server files too.

## Next: 2.9

2.9 brings the first of the deeper reports, using permissions your clients have already approved,
and makes Office Sentry easier to run and protect.

- **Backups in the app.** See that backups work, make one and restore one from a page, without a
  command line. Copies can also go to cloud storage you choose, encrypted before they leave your
  server and locked so they can't be deleted early.
- **Help if someone breaks in.** Alerts about security events in Office Sentry itself, and one page
  to act from: lock everything down, shut out one account, or cut off one client. These controls
  act on Office Sentry only, and never change anything in a client's tenant.
- **Settings that can differ per client.** How long data is kept, alerts, support contact and more
  keep one default for everyone, with an exception for the client that needs one.
- **Faster pages for large MSPs**, starting with What changed.
- **A fuller demo**, with a few dozen varied made-up clients and about a year of history.

## Then: 2.10 and deeper reports

The releases after that add the report depth that's still missing, above all from the higher-end
parts of Microsoft 365 such as Purview and Microsoft Defender. The aim isn't the longest list. It's
reports you'll use, and that you can put in front of a client.

New read-only permissions come in as few batches as possible, so your clients aren't asked often,
and 3.0 won't ask for any. A list of the reports you opened last will sit beside your favourites.

2.10 also finishes the backups, with more places to keep the copies and a guided restore onto a new
server.

If there's a report you miss, now is the time to
[ask for it](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## Before 3.0: a stability release

No new features. It makes Office Sentry dependable enough to stay on.

- **Tested at size, again.** The first load test is done: 250 made-up clients with 84,000 accounts
  and a year of history, with some collections failing and a dozen people using it at once. Nothing
  crashed, and most pages opened in about two seconds. The slowest ones, mostly for very large
  clients, are being made faster in 2.9. This release repeats the test with every report added
  since. The results, and the server each size needs, will be in the
  [install guide](v2/docs/server-size.md#how-fast).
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
