<!-- since 2.18.0 -->
# Our own standard

You promise different things to different clients. A **standard** is your list of the checks a client should pass, and
you can have one for each service level. Office Sentry then shows every client against its own: what's met, what's
missing, what slipped, and what you agreed to leave.

## Set one up

1. Put your clients in groups by service level under **Settings → Client groups**, if you haven't yet.
2. Open **Settings → Our standards** and choose **Start with our suggestion**. It ticks 16 checks that suit most
   clients: MFA, old sign-in methods, admins, mail forwarding, the audit log, app consent and mail domains. None of them
   needs Intune or Entra ID P2.
3. Tick or untick checks until the list is what you promise, and give it a name, such as Gold.
4. Tick the client groups it's for, and save.

<!-- /since -->
<!-- since 2.24.0 -->
[Our own checks](own-checks.md) are at the end of the list, marked as yours. Somebody who can't open the report one is made
from reads "One of our own checks" there, as not known.
<!-- /since -->
<!-- since 2.18.0 -->

For the next service level, open the first one and choose **Copy to a new standard**.

A group has one standard. A client in two groups with different standards is held to every check in both. A client in no
such group has no standard, and the page says how many of those there are.

## See who is below it

**Clients → Change report → Our standard** lists every client you see, those missing the most first.

| Result | What it means |
|---|---|
| Below standard | At least one promised check is missing |
| Can't tell yet | Nothing is known to be missing, but something couldn't be read |
| Meets it | Every promised check is met, or not met and agreed as an exception |

Open a client for its own list. Each check there is one of these:

| | What it means |
|---|---|
| Met | The check passed, and everything it looks at was read in the last eight days |
| Missing | The check found something nobody has agreed to leave |
| Exception | Everything it found is an accepted risk. You see who accepted it, why, and when to look at it again |
| Couldn't be read | The licence or permission isn't there, Microsoft didn't answer, or the data is too old. It never counts as met |
| Nothing to check | The client has no mailboxes, SharePoint or teams for it to look at, so it's left out of the count |

A setting that looks right doesn't count as met while somebody got past it in the last 30 days: the check says who. <!-- since 2.22.0 -->

**Slipped** means missing now, and met or an agreed exception 30 days ago. If the data from then can't say, nothing is
claimed.

The XLSX download has the clients shown, every promised check and every exception.

## Agree an exception

There's nothing new to learn. Open the finding, choose **Accept risk**, say why, and set a date to look at it again. The
check becomes an exception, and is missing again from that date.

<!-- /since -->
<!-- since 2.23.0 -->
## Problems outside what you promise

A check that isn't in a client's standard still runs, and its findings stay open. To say you've seen them and they aren't
yours to fix, open **Today**, choose **Old findings**, and pick **Not part of our service**. Checks that the standard
leaves out are marked there, client by client. A check the standard does promise still reads **Missing**, whatever anybody
says there, and only your team sees the decision.
<!-- /since -->
<!-- since 2.18.0 -->

## Put it in the monthly review

It's off until you choose it. Then the client's monthly review has a part called **What we promised**: the standard's
name, how many of its checks are met, and which are missing, agreed as exceptions or couldn't be read. An exception shows
only the check and when you'll look at it again. The page, the PDF and the workbook all have it.

<!-- /since -->
<!-- since 2.24.0 -->
Our own checks aren't in the review. It says how many more checks the standard has.
<!-- /since -->
<!-- since 2.18.0 -->

- **For every client on a standard**: tick **Show each client its own result** on the standard.
- **For one client**: open its **Our standard** page and choose **Show it**, or **Leave it out**. That beats what the
  standard says.
- **For one month**: untick **What we promised** when you review the month. A check you leave out of the month isn't named
  here either. The part then says how many of its checks the report doesn't cover.

The review's own **Accepted risks** part still says why each risk was accepted, and that your company accepted it, never who on
your team did. Leave that part out if the client shouldn't read it.

## Who can do what

Administrators and team leaders make, change and delete standards. Everybody on the team who sees a client's findings
sees how that client stands, for the clients they're given. Whoever reviews a client's month chooses whether its review
shows it. Clients don't see these pages. Each change is in the activity log, with the checks added and taken out.

A standard changes no finding, alert or grade. [Client grades](client-grades.md) use the same rules for every client,
and the Grade page says how the two fit together.
<!-- /since -->
