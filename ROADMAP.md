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

Earlier releases are in the [changelog](CHANGELOG.md).

**Not yet tried on a real account:** the connections to ConnectWise PSA, HaloPSA, Hudu and IT Glue, the
[Azure reports](v2/docs/azure.md), backups to cloud storage other than Azure Blob Storage, the cloud copy of the activity log, audit log
alerts through the day and the watch on Office Sentry's own app. They're built from Microsoft's and the vendors' documentation. If
you try one, please [say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose).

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
