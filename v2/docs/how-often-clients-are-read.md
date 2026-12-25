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
| New sign-ins (Entra ID P1) | About every 15 minutes | See [Sign-ins through the day](#sign-ins-through-the-day) |
| Everything else: people, licences, mailboxes, devices, settings, sites | Every night, and when you press **Refresh now** on a report | After the next collection |

Most of that time is Microsoft's. It takes a few minutes to list a change, and now and then an hour or more. One it lists
late is still found, by the next night at the latest.

Reading by day needs no new permission and nothing from your clients. It starts for each client after its first nightly
collection, for what its licences and permissions let Office Sentry read.

<!-- /since -->

<!-- since 2.17.0 -->
## Sign-ins through the day

For clients with Entra ID P1, new sign-ins are read about every 15 minutes too. They reach you in two steps:

| Where | When |
|---|---|
| **Activity history**, and *Sign-in history* on a person's page | Usually within half an hour |
| **Sign-in activity**, **Conditional Access in practice**, *Recent sign-ins* on a person's page, and the check on risky sign-ins with its alert | Every 4 hours |

Reading sign-ins is quick, but working out a week of them for every report isn't, so that's done a few times a day. To have a
report up to date sooner, press **Refresh now** on it. **Last read** on these reports is when they were last worked out.

- **Sign-ins Microsoft lists late** are still found: most of them by day, the rest by the next night. Each is counted once.
- **What Microsoft adds afterwards**, such as how risky a sign-in was, is filled in when it's read again.
- **What alerts comes first.** When there's a queue, sign-ins wait for admin changes, risky users and Defender alerts. During the
  night's collection they aren't read by day at all, because the night reads them.
- **When Microsoft asks for fewer requests**, sign-ins are read every 30 minutes instead, then every hour, two and four, and more
  often again once it stops. That's for the one client, or for everyone if Microsoft holds back the whole app. *Settings →
  Data collection* shows it.

By a simulation with 1-second answers from Microsoft, 250 clients are each read every 15 minutes, 500 about every 20 and
1,000 about every 40. It hasn't been measured on real clients yet.

**Nightly only** covers sign-ins as well.
<!-- /since -->

<!-- since 2.15.0 -->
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

One round takes five requests a client, or six with Entra ID P1, whatever the client's size. *Settings → Data collection* shows how many your
clients take and how often each one is read at the moment.

Reading Microsoft's outages adds two requests a client to each round, so seven in all, or eight with Entra ID P1. By the same calculation, 250 clients take about 10 minutes a round and 1,000 about 40. <!-- since 2.18.0 -->

- **The night goes first.** A client that's being collected isn't read by day, and while the night's collection is on only one
  client at a time is.
- **Microsoft's limits are shared with care.** Some cover all your clients together. Reads by day use a quarter of those at
  most, so a refresh or an emailed report never waits for them.
- **More clients than fit in 15 minutes?** Everyone is read a little less often, and the longest ago is always next. That
  isn't a fault, and nothing is missed.

By calculation, 250 clients take about 6 minutes a round. 1,000 take about 30, so each is read about every 30 minutes. That's
from Microsoft's published limits and a simulation, not measured on real clients yet.
<!-- /since -->
