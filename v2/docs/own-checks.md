<!-- since 2.24.0 -->
# Our own checks

Every MSP has rules that no product knows about, such as "only finance opens the accounts mailbox". Turn a filtered report
into a check, and every client you choose is judged by it after each collection. It takes about two minutes, and there's
nothing to write but its name.

## Make one

1. Open a report for any client, and filter it until only the rows that **shouldn't be there** are left.
2. Choose **Views**, then **Make a check of this**.
3. Give it two names: how things should be ("Only finance opens the accounts mailbox"), and what's wrong when they aren't
   ("Somebody outside finance can open the accounts mailbox").
4. Say how serious it is and what to do about it.
5. Pick every client, or client groups by **Settings → Client groups**, and save.

The page says what it finds at the client you started from before you save. The other clients are checked in the next few
minutes, from what's already collected.

Some views can't be a check, and the page says why: one cut to its first rows, one filtered by a single date or by a column
added from another report, and a table that's a log or a list of totals.

## Read the results

**Settings → Our own checks** has every check and how many clients pass it. A client's own results are under **Findings →
Our own checks**.

| Result | What it means |
|---|---|
| Needs attention | Something is on its list. Each row is a finding |
| Passed | The report was read in full in the last eight days, and nothing is on its list |
| Accepted | Everything it found is an accepted risk |
| Couldn't run | It can't be sure. It says why, and it never counts as passed |
| Not checked yet | It's new, or it was changed, and hasn't looked since |

A check couldn't run when the report wasn't read, was read only in part or is too old, when the client's licence lacks
what the filter looks at, or when the filter's table or column isn't in the report any more. A row where the filtered column says
"Unknown" counts as not known, not as fine. What the check found before stays open until it can look again.

What's there the first time is listed, and nobody is alerted. After that, a new finding goes out with your other alerts,
unless you untick **Alert us about new findings**. New critical and high ones are on Today too. They all say "our own
check".

To agree to one, choose **Accept risk** and say why. A critical or high one needs an owner and a review date.

You can also put a check in [our own standard](our-standard.md), next to the built-in ones.

## What it doesn't change

Our own checks never change a [client's grade](client-grades.md). They aren't in the monthly review, the forms for
insurers, projects or the API either.

## Change or delete one

- **A new name, severity or advice** changes only that.
- **A new filter**: open the report with the filter you want, choose **Make a check of this**, and pick the check under
  **Use this filter for a check you have**. It starts again. Things it still finds keep their history and accepted risks.
  The others are removed, and aren't counted as fixed.
- **Deleting it**, or taking a client off it, removes what it found there, with the accepted risks.

After an update, open **Our own checks** and look for any that couldn't run. If an update renames a column that a check
uses, the check says so and stops until you choose its filter again. If an update words a value in that column differently,
such as "Switched off" for "Disabled", the check can't always tell, so look at the ones that matter to you.

## Who can do what

- **To make, change or delete one**, you need to manage client groups and see every client, and to be able to open the whole report
  everywhere. Each change is in the activity log.
- **Your team** sees a check at the clients they're given, if they can open its report there. Nobody else is told what it's called or what it found.
  In a standard they read "One of our own checks", as not known. Alert emails follow the same rule for each address with an account.
  A Teams, Slack or webhook post goes to the channel you chose, whoever is in it.
- **Clients** see a check only if you tick **Share it with clients**, and only where their portal shows Findings and that
  report. They read its names, what to do and their own rows, and not your reasons for accepting a risk.
<!-- /since -->
