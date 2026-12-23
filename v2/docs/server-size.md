# What size server?

**2 CPUs and 4 GB of memory is enough to start.** After that, two things matter: disk grows with the number of accounts
across all your clients, and pages slow down with the size of your biggest client. The figures here were measured on
made-up data.

## How much disk

After a year of nightly collection, with the default *Data retention* settings:

| Clients | Accounts in all | Database | Sign-in history | One nightly backup | Disk to plan for |
|---|---|---|---|---|---|
| 25 | 2,800 | 0.5 GB | about 0.3 GB | 0.2 GB | 20 GB |
| 100 | 19,000 | 3.9 GB | 1.6 GB | about 2 GB | 60 GB |
| 250 | 84,000 | 12 GB | 7.5 GB | 6.5 GB (6 minutes) | 150 GB |

The number of accounts matters more than the number of clients: use the row
nearest your total. The figures with "about" are worked out from the other
rows. "Disk to plan for" covers the operating system and Docker, the database,
the sign-in history and its own compressed copy, the 7 nightly backups the
[worker keeps](backups.md), the room a backup needs while it's being made (about
one and a half times the database's size), and some room to grow. If you keep
more backups, add one backup's size for each.

Run history and trend figures are kept for good and grow by about 1.5 MB per
client a month, and the sign-in history grows with the number of sign-ins.

## How fast

On the same installs, on 4 cores with nothing else running. "Normal" is an ordinary day, after the worker's nightly work.
"First" is a page nobody has opened since an upgrade or a restore, when the portal builds what the worker hasn't yet. The
100-client figures are for someone who looks after 100 of the 250 clients.

| Page | 25 clients, normal | 25, first | 100 clients, normal | 100, first | 250 clients, normal |
|---|---|---|---|---|---|
| Dashboard | 0.2 s | 1.6 s | 0.6 s | 9 s | 2 s |
| Today | 0.3 s | 0.5 s | 0.7 s | 1.5 s | 1.8 s |
| Renewals and costs | 0.1 s | 4 s | 0.5 s | 24 s | 1.6 s |
| Clients: checks | 0.05 s | 0.7 s | 0.2 s | 6 s | 0.5 s |
| Clients: insurance evidence | 0.05 s | 1.5 s | 0.2 s | 11 s | 0.3 s |
| Clients: another report | 0.05 s | 0.3 s | 0.1 s | 1.9 s | 0.3 s |
| Clients: every row of a report | 0.3 s | 0.4 s | 1.7 s | 1.8 s | 7 s |
| What changed, every client | 0.5 s | 4 s | 0.6 s | 4 s | 1.8 s |
| Projects | 0.05 s | 0.8 s | 0.1 s | 6 s | 0.3 s |
| Coming up | 0.2 s | 0.3 s | 0.6 s | 1.4 s | 1.1 s |
| Reviews | 0.1 s | 2 s | 0.1 s | 9 s | 0.3 s |
| Search for a name or an IP address | 0.1 s | 0.3 s | 0.3 s | 1.4 s | 0.7 s |

After an upgrade at 250 clients, the worker has the home pages ready in about 3 minutes; before that,
Renewals and costs can take a minute and a half. What changed takes the worker 15 to 20 minutes to finish. Until
then the page opens in about 7 seconds (up to 30 on a server that has just restarted), shows new and
fixed findings and scores for everyone, and says which clients' changes are still being worked out.

### One client's pages

A client's own pages depend on that client's size, not on how many clients there are:

| One client | About 100 accounts | 2,000 accounts | 6,000 accounts |
|---|---|---|---|
| Overview | 0.1 s | 0.7 s | 2.7 s |
| Findings | 0.1 s | 0.4 s | 1.1 s |
| What changed | 0.1 s | 0.5 s | 1.5 s |
| What changed PDF | 5 s | 23 s | 26 s |
| Findings PDF | 6 s | 6 s | 9 s |
| Monthly review PDF | 2.4 s | 6 s | 6 s |

A PDF's time and memory are in the rendering, which is why PDFs keep 500 rows of a table
and say how many there are. The spreadsheet has every row.

### Background jobs

| Worker job, at 250 clients | Time |
|---|---|
| Rebuild of every precomputed row (after each night's collection, and once a day) | 15 to 20 minutes in all: 1 to 2 s for most clients, about 50 s for one with 6,000 accounts |
| Retention pass | 8 s |
| Compressed backup | 6 minutes |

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
