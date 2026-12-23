# Roadmap

Office Sentry is a read-only Microsoft 365 reporting tool for MSPs. This page says what's
planned, roughly in order. It changes as we learn; ideas and questions are welcome in
Discussions.

What has shipped is in the [changelog](CHANGELOG.md). 2.2 brought a page for every mailbox,
group and site; the Teams, Site access, Site permissions, File and folder permissions, Mail
flow, Administrative units and Licence changes reports; Cyber Essentials, cyber insurance and
supplier questionnaires judged from the data; evidence packs for IASME Cyber Assurance, ISO
27001, UK GDPR, CIS Microsoft 365, NIST CSF 2.0, SOC 2 and the Essential Eight; and roles and
staff sign-in with Microsoft. 2.3 brought client sign-in with Microsoft; an Update button that
installs a release from the portal; a month-end review that leaves things out of one client's
report; the Intune policies and Mail rules and protection reports, BitLocker recovery keys and
PIM for groups; and projects you'd put on a quote. 2.4 brought the optional audit log add-on
and a check that each client's audit log is on; the Security alerts, Service health, Installed
apps and Trusted organisations and locations reports; Windows LAPS on the Devices report; a
new look, with light and dark for each person; and Switch client and search from any page.
2.5 and 2.6 brought usage and Copilot reports, AI agent identities, Outlook and mail apps,
licence features, and later reporting and portal work listed in the changelog. 2.6.1 brought
report trimming, team default views, audit log alerts, dates and times, a prospect check and
a HIPAA evidence pack. 2.6.2 brought Compare and inspect, with Previous UI still available.
2.6.3 brought the reporting-trust fixes
([#261](https://github.com/JackD99/OfficeSentry/pull/261)): a partial collection is not a
pass, incomplete evidence is not an A, figures stay with the run that produced them,
across-client exports filter before they cap, and unpriced licence waste is not shown as
zero. 2.6.4 renamed the two layouts Compact and Modern, saved each person's choice to their
account, opened the public demo in Compact and rebuilt the website around a fictional
branded monthly review ([#264](https://github.com/JackD99/OfficeSentry/pull/264)).
2.6.5 polished the everyday staff pages in both layouts: one Clients page for Compact and
Modern, a clearer selected client, Today and Accounts that lead with their answer, a tidier
All reports menu, the monthly review on small phones, and a preview of the monthly review
on the website ([#266](https://github.com/JackD99/OfficeSentry/pull/266)).

## Now

2.7.0 is the current release. It adds a read-only API for staff, a curated client portal
with client replies, and six reports from data already held: Conditional Access change
history, Message centre revisions, Conditional Access session controls, mailbox auditing,
PIM role activations, and a Devices check that Conditional Access requires a compliant or
hybrid-joined device. Charts can be selected to open that day, and the audit log add-on is
easier to find.

## Next

**2.6.6** is the leftover reporting-trust work that 2.6.3 did not take: a client's findings
CSV follows month-end leave-out; an as-of evidence comparison uses acceptance and licences
as of that day; break-glass is not inferred from a name alone; partial sources say Partial
on the review, PDF and spreadsheet; What changed CSV keeps "Not compared" notes; and
first-report wording, the evidence-pack source sentence, unknown licence values, the
grade-history label, and the 24-hour and 36-hour stale windows are aligned.

Still planned after 2.7.0: MCP tools for staff; peer comparison and time-limited auditor
links; keys only the worker can use, and updates that can install server file changes; one
batch of new read-only Microsoft permissions with identity, device, training and
data-protection reports; more reports from data already held, including unused apps,
quarantine, number and currency formats, and scheduled report cards in Teams; then a UI
pass on the 2.6.2 layout.

## Later, toward 3.0

3.0 is the release after which updates should be small: Microsoft API changes, security
fixes, and the live canary.

Toward that: recoverable findings sync and mail delivery; restore checks that notice a
missing month of activity history; daily history that refuses a mismatched series;
Conditional Access change history including reversals; explanations of MFA and licence-cost
movement; the next read-only permission batch (Defender for Endpoint, Teams settings,
directory recommendations, and related reports); mailbox audit bypass; app registration
owners; Intune compliance outcomes; Teams activity in the audit log add-on, still without
message content; encryption of collected data at rest after the worker-only keys change.

## Not planned

Office Sentry never writes to a client tenant. Management actions, bulk changes,
remediation, incident response, reading mail or chat content, an on-premises agent, GDAP
management and a Graph Explorer are out of scope unless the owner later asks.

The product stays free and open source (AGPL-3.0), with no paid editions and no telemetry.
