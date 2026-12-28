# What size server?

**2 CPUs and 4 GB of memory is enough to start.** After that, two things matter: disk grows with the number of accounts
across all your clients, and pages slow down with the size of your biggest client. The figures here were measured on
made-up data.

## How much memory and how many CPUs

Measured with memory and CPU held to 4 GB and 2 CPUs, no swap, and people opening pages for 15 minutes while the night's
collection ran:

| | 100 clients, 5 people | 250 clients, 8 people |
|---|---|---|
| Accounts in all | 19,000 | 83,000 |
| Most memory used, portal and worker together | 1.5 GB | 2.1 GB |
| Half the pages opened in under | 0.15 s | 0.25 s |
| 19 in 20 opened in under | 4 s | 4 s |
| Errors | none | none |

So 4 GB leaves room at both sizes. The operating system, Docker and anything else on the server come on top.

- **More CPUs help more than more memory.** Pages are slowest while the night's collection runs. If your team works then, or
  you have more than 100 clients, 4 CPUs are worth having.
- **A very large client needs the most memory.** Working out the figures of one with 6,000 accounts takes the worker 1.1 GB for
  about a minute. It does one client at a time.
- **So does a very large spreadsheet.** *Files and mailbox access* for that client is 15 MB and takes the portal about 0.5 GB
  while it's made, or 0.9 GB for two at once.
- **On Kubernetes** the limits in `deploy/kubernetes/deployment.yaml` (2 GB each for the portal and the worker) are enough for
  both sizes: the worker reached 1.5 GB and the portal 1.2 GB.
  If you have clients with thousands of accounts and several people make their spreadsheets at once, give the portal 3 GB.

## How much disk

After a year of nightly collection, with the default *Data retention* settings:

| Clients | Accounts in all | Database | Sign-in history | One nightly backup | Disk to plan for |
|---|---|---|---|---|---|
| 25 | 2,500 | 1.1 GB | 0.2 GB | about 0.6 GB | 20 GB |
| 100 | 19,000 | 5 GB | 1.7 GB | 2.5 GB (3 minutes) | 60 GB |
| 250 | 83,000 | 15 GB | 7.6 GB | 8.5 GB (8 minutes) | 150 GB |

The number of accounts matters more than the number of clients: use the row
nearest your total. The figures with "about" are worked out from the other
rows. "Disk to plan for" covers the operating system and Docker, the database,
the sign-in history and its own compressed copy, the 7 nightly backups the
[worker keeps](backups.md), the room a backup needs while it's being made (about
one and a half times the database's size), and some room to grow. If you keep
more backups, add one backup's size for each.

**The audit log** is what takes room. For the clients who approve it, a year of activity takes about 0.5 GB for every 1,000 accounts it covers, and its compressed
copy takes about 0.3 GB. Allow 1 GB.

**The Intune, provisioning and Windows 365 logs** take almost nothing: about 100 bytes a change, so a few MB a year for
1,000 accounts. The admin changes kept from the audit log take about the same.

<!-- since 2.31.0 -->
**The rest of the extra detail** takes about 0.1 MB for a client with 120 accounts, because only the latest reading is kept.
It adds about a fifth to the requests made each night. For 150 clients that's roughly 9,000 more, or about 12 minutes if
Microsoft answers each in a third of a second. The first night after updating reads up to a year of Intune, provisioning and
Windows 365 changes, so allow about 40 minutes more once. These are estimates from made-up clients, not a real install.
<!-- /since -->

**From 2.15, the sign-in history takes about twice the room**, since each sign-in is kept with its session, device, browser
and network. For a client with 2,000 people who each sign in five times a day, that's about 200 MB more at the default 180
days. For the sizes above, add about 0.3, 2 and 9 GB. The disk to plan for still covers it.

Run history and trend figures are kept for good and grow by about 1.5 MB per
client a month, and the sign-in history grows with the number of sign-ins.

## How fast

On the same installs, on 4 cores with nothing else running. "Normal" is an ordinary day, after the worker's nightly work.
"First" is a page nobody has opened since an upgrade or a restore, when the portal builds what the worker hasn't yet. Each
size is an install of its own.

| Page | 25 clients, normal | 25, first | 100 clients, normal | 100, first | 250 clients, normal | 250, first |
|---|---|---|---|---|---|---|
| Dashboard | 0.2 s | 2 s | 0.7 s | about 4 s | 1.8 s | 6 s |
| Today | 0.1 s | 0.6 s | 0.4 s | 2 s | 1.1 s | 6 s |
| Costs by client | 0.1 s | 4 s | 0.2 s | 13 s | 1 s | 6 s |
| Clients: checks | 0.1 s | 1 s | 0.2 s | 4 s | 0.5 s | 4 s |
| Clients: insurance evidence | 0.05 s | 2 s | 0.1 s | about 4 s | 0.4 s | 5 s |
| Clients: another report | 0.05 s | 0.4 s | 0.1 s | 1.2 s | 0.3 s | 3 s |
| What changed, every client | 0.2 s | 4 s | 0.7 s | 5 s | 2 s | 6 s |
| Projects | 0.05 s | 0.1 s | 0.1 s | 0.3 s | 0.4 s | 4 s |
| Coming up | 0.1 s | 0.4 s | 0.2 s | 0.3 s | 0.3 s | 0.4 s |
| Reviews | 0.05 s | 0.1 s | 0.1 s | 0.2 s | 0.3 s | 6 s |
| Search for a name or an IP address | 0.3 s | 0.3 s | 0.9 s | 1 s | 1.3 s | 3.5 s |

After an upgrade at 250 clients, the Dashboard is complete within a minute of the worker starting, the reports picked on it in
a few minutes, and What changed in 15 to 20 minutes. Until then those pages open in a few seconds, and say which clients are
still being worked out. Costs by client, Reviews, Projects and Clients: checks do the same.

**Every row of a report, for every client,** is kept ready by the worker, client by client, so it opens in under 1 second at
150 clients for every report but file and mailbox activity. With columns added from another report, or for somebody who can't
open everything the report draws on, it's worked out when it's opened: a few seconds for most reports, and 10 or more for
Admin activity and Licence changes. So are its downloads when something has changed since. Pick a client group to make those
quicker.

After an upgrade or a change in *Settings* the worker makes the rows again. Until it has, the page says which clients' rows are
older and when they're from, or how many clients are still being worked out.

**What keeping them takes:** 47 MB of disk for 150 clients with about 120 accounts each, and 1.5 MB for one with 6,000. They're
left out of backups, since the worker can make them again. Working out a client's figures takes about a tenth longer, and up to
50 MB more memory for a client with 6,000 accounts.

### One client's pages

A client's own pages depend on that client's size, not on how many clients there are:

| One client | About 80 accounts | 2,000 accounts | 6,000 accounts |
|---|---|---|---|
| Overview | 0.1 s | 0.6 s | 1.6 s |
| Findings | 0.1 s | 0.3 s | 0.8 s |
| What changed | 0.1 s | 0.5 s | 1.3 s |
| What changed PDF | 5 s | 22 s | 22 s |
| Findings PDF | 6 s | 5 s | 7 s |
| Monthly review PDF | 2.4 s | 4 s | 5 s |

A PDF's time and memory are in the rendering, which is why PDFs keep 500 rows of a table
and say how many there are. The spreadsheet has every row.

### Background jobs

| Worker job, at 250 clients | Time |
|---|---|
| Working out every client's figures (after each night's collection, and once a day) | 12 to 14 minutes in all: 1 to 2 s for most clients, about a minute for one with 6,000 accounts |
| Retention pass | 8 s |
| Compressed backup | 8 minutes for the database; the first copy of the activity history takes about as long |

### The night's collection

This is set by how fast Microsoft answers, its limits and the size of each
client. In a simulated night for 200 small clients (`scripts/month_end_dry_run.py`, with Microsoft's
documented limits enforced as 429s and its random 429s and 503s thrown in), the worker made about
58,000 requests, roughly 290 a client. About 1,100 of them were throttled, and every one was retried
and recovered. Most of the throttling is on the sign-in log, under Microsoft's per-tenant limit on
identity reports, so clients with many sign-ins take longest. Each run's page (a client's *Data
collection*, then a data source) shows its requests, how many Microsoft throttled and how long it
waited; if the night isn't finished by morning, raise `OFFICESENTRY_WORKER_CONCURRENCY`
([When things run](../DEPLOY.md#when-things-run)).

## Getting space back after an old version

Early versions stored collected data uncompressed. An install that began on
one compresses its older data a few seconds a minute in the background after
updating; the file then stops growing for a long while but doesn't shrink by
itself. To get the space back
at once, run this at a quiet time (it pauses collections while it runs; on a
large database expect several minutes):

```bash
docker compose stop worker
docker compose run --rm --no-deps worker python -m officesentry compact
docker compose start worker
```
