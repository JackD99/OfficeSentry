<!-- since 2.15.0 -->
# How often clients are read

Office Sentry reads everything about every client each night. What can't wait until tomorrow is read through the day as
well, about every 15 minutes.

| What | When | A new one shows, and alerts |
|---|---|---|
| Changes admins make: roles given, Conditional Access and security defaults, sign-in methods removed | About every 15 minutes | Usually within half an hour |
| Risky users and risk detections (Entra ID P2) | About every 15 minutes | Usually within half an hour |
| Microsoft Defender alerts and incidents | About every 15 minutes | Usually within half an hour |
| Microsoft's own outages | About every 15 minutes | Shows usually within half an hour. An outage isn't alerted | <!-- since 2.18.0 -->
| Files and mailbox access, with the [audit log add-on](audit-log-addon.md#alerts-through-the-day) | Every 30 minutes | Usually within about two hours |
| Everything else: people, licences, mailboxes, devices, settings, sites | Every night, and when you press **Refresh now** on a report | After the next collection |

Most of that time is Microsoft's. It takes a few minutes to list a change, and now and then an hour or more. One it lists
late is still found, by the next night at the latest.

Reading by day needs no new permission and nothing from your clients. It starts for each client after its first nightly
collection, for what its licences and permissions let Office Sentry read.

## See when a report was last read, and read it again

Each report says when its data was **last read**, under its name. When some of it is more than an hour older than the rest, it
says that too, and the foot of the report has the time for each part. Point at a time to see the exact one.

**Refresh now**, beside it, reads that report's data again and shows the new report when it's done. You see it if you have
*Refresh data*, on the clients and reports you can open. To keep within Microsoft's limits, each kind of data waits before it
can be read again, whoever asks:

| Data | Wait |
|---|---|
| Most of it | 5 minutes |
| What took more than 50 requests last time, such as mailboxes for a client with many people | An hour |
| People, because Microsoft gives their last sign-ins for all clients together only ten times a minute | An hour |

When only part of a report can be read again, that part is, and a message names the rest. If a refresh fails, the report stays
as it was and says so. A refresh is a full collection of that data, so it counts in history as one.

## Read clients at night only

- **All clients:** *Settings → Data collection*, choose **Nightly only** and save.
- **One client:** open it, then *Settings → Defaults and overrides → How often it's read*. A client's own choice stays when
  the one for all clients changes.

You need *Settings*, and for one client *Manage clients* too. The change counts from the next few minutes on.

## What stays nightly

- **History, trends and What changed** compare one night with another, so a busy day doesn't fill them with every step in
  between.
- **A report for a past date** shows what that night read.
- **Everything that takes a request for each person or mailbox.** Reading those every few minutes would use up what
  Microsoft allows, for a large client in particular.

## When a read by day fails

Nothing changes: what's shown stays, no finding closes, and nobody is alerted. Office Sentry tries again after 30 minutes,
then an hour, two and four. You're only told that collecting has failed if the night can't read it either.

An alert goes out once, whether the day or the night found the problem first. A risky user or Defender alert that goes and
comes back within 20 hours, no worse than before, isn't alerted again.

## With many clients

One round takes five requests a client, whatever the client's size. *Settings → Data collection* shows how many your
clients take and how often each one is read at the moment.

Reading Microsoft's outages adds two requests a client to each round, so seven in all. <!-- since 2.18.0 -->

- **The night goes first.** A client that's being collected isn't read by day, and while the night's collection is on only one
  client at a time is.
- **Microsoft's limits are shared with care.** Some cover all your clients together. Reads by day use a quarter of those at
  most, so a refresh or an emailed report never waits for them.
- **More clients than fit in 15 minutes?** Everyone is read a little less often, and the longest ago is always next. That
  isn't a fault, and nothing is missed.

By calculation, 250 clients take about 6 minutes a round. 1,000 take about 25, so each is read about every 25 minutes. That's
from Microsoft's published limits and a simulation, not measured on real clients yet.
<!-- /since -->
