# Client grades

Every client gets a grade from **A** to **E**: one letter to put in front of a client, worked out the same
way for everyone, with the rules published so you can explain exactly why a client is a C and what would
make it a B. The grade sits beside the client's name on every page about them and on the Clients page,
first among the figures on their Overview, and on its own page (**Grade**, from that figure) with how it was
worked out, twelve months of history and how the client compares with others you look after.

## How a grade is worked out

**Five parts.** The checks are grouped into five parts. Checks about cost, capacity and housekeeping
(unused licences and Cloud PCs, storage quotas, a blocked manager), and a few that only some clients
can fail (unfinished phishing training, access reviews), don't count towards a grade; they stay on the Findings
tab and in the monthly review.

| Part | What it covers |
|---|---|
| Admin accounts | Who holds admin roles: MFA registered and required for every admin, phishing-resistant methods, how many Global Administrators, guests and apps with admin roles, cloud-only admins, and changes to how domains sign in |
| Sign-in and accounts | Everyone else's sign-in: MFA enforced and registered, legacy sign-in methods, text or call as the only second factor, risky sign-ins and at-risk accounts, inactive accounts, password hash sync, and open Defender alerts |
| Mail | Forwarding outside the organisation and inbox rules that hide mail, mail flow rules, spam, spoof and malware filtering, the audit log and mailbox auditing, SMTP AUTH, shared mailbox sign-in, and each domain's SPF, DKIM, DMARC, MTA-STS and TLS-RPT |
| Devices | Intune enrolment, compliance policies and whether devices meet them, encryption and saved BitLocker keys, Windows versions still getting updates, devices checking in, old device records, LAPS, personal devices kept out by default, and whether Conditional Access requires a compliant or hybrid-joined device |
| Sharing and apps | Anyone links and sharing outside the organisation, site owners and guests with full control, who can invite guests and create groups, ownerless groups and group expiry, what users may do with apps and registrations, and third-party apps' permissions and credentials |

The Grade page lists every check in each part under *What each part checks*.

<!-- since 2.22.0 -->
**Some checks count only when it's serious.** These can't look at every client, because they need a licence, an approval
or a role that not everyone has:

| Part | What counts when it's critical or high |
|---|---|
| Admin accounts | A hidden route to admin |
| Sign-in and accounts | Directory sync that stopped |
| Devices | Software with a known attack or past its support date, antivirus switched off, and Azure servers open to the internet |

A client with software under known attack is a D, never an A. Anything medium or low from these checks stays on the Findings
tab and out of the grade, so nobody is marked down for something small you couldn't look for at another client.

**What the letter can't say is written beside it.** When software or antivirus couldn't be looked at, the grade says so: *a
problem there isn't in the grade*. When something is urgent but isn't about security, such as subscriptions about to
lapse or a full mailbox, it's named beside the letter as not being in it.
<!-- /since -->

**A part's grade is its worst open finding.** A critical finding makes the part an **E**, a high finding
a **D**, a medium one a **C**, only low findings a **B**, and a part whose every check passed is an
**A**. The page says so when an A rests on accepted risks or on checks that couldn't run. Accepted risks
are set aside first, so a risk the client has signed off doesn't count against them, and an *info*
finding is a note, not a problem, so it doesn't count either. Each finding counts at its check's
severity, the one shown on the Findings tab.

<!-- since 2.20.0 -->
The Grade page says how many critical and high risks were accepted, so set aside, and the client's Overview says how many
checks the letter is from.
<!-- /since -->

<!-- since 2.22.0 -->
**A setting that isn't working isn't a pass.** When a policy says old sign-ins are blocked, and somebody still signed in
that way in the last 30 days, the check fails and names them. An admin counts as a high finding and anyone else as medium,
so a client's grade can drop although nobody changed a setting. It goes back up 30 days after the last time, or sooner if
the risk is accepted. If you had clients before 2.22, this waits until you start it, like everything under
[When you update to 2.22](#when-you-update-to-222).

**Leaving something out of a client's review doesn't change the letter.** The client's grade counts every check, as your
team's does. Some checks don't count towards a grade at all, so whenever something was left out, the client's home page says
*It may not count everything we found.* It never says how many problems were left out, and *How you compare* then has no
figure for open findings.
<!-- /since -->

**A part needs half its checks.** A part is only graded when at least half its checks could run. A client
without Intune has no Devices grade, a client without Entra ID P1 may have no Sign-in grade, and nothing is
graded before the first collection. The part says why, and the grade comes from the parts that were graded;
if fewer than half of all the counted checks could run, the page says so beside the letter.

**The grade is the worst part.** One critical gap keeps a client out of A and B, whatever else is in good
shape. A critical or high finding counts even in a part that isn't graded, and the grade's
sentence names that part. Each part says what moves it: fix the checks at its worst level and it takes its
next grade. The Grade page's *Next step* is the grade the client gets once the worst part's checks are fixed,
and *How the grade is worked out* lists those checks.

An **E** means one of two things today, because only two checks are ever critical: an admin has no MFA (`admin_mfa`), or
directory sync has stopped for days (`directory_sync_running`). Every other check is at most high. The
[check catalogue](checks.md) has every check's severity.

<!-- since 2.22.0 -->
## One verdict, and the reasons behind it

A client has a grade, a Secure Score, a sentence on the monthly review and, when you've made one, a result against
[our standard](our-standard.md). The **grade is the verdict**. The others are reasons for it or a different measure, and
the Grade page sets them out under *What stands behind it*:

- **The monthly review** takes its words from the letter, so the two can't disagree: E is *Action needed*, D is *Needs
  attention*, C is *Some gaps to close*, and A and B are *In good shape*. A first report still says *Starting point*, and one
  where most checks couldn't run says *Partly checked*. A client's copy that leaves something out
  never says that the rest is in good shape: when nothing it shows explains the letter, it says *Not the full picture*.
- **Our standard** is what you promised. A client can meet it and still be a D, because the grade counts every check. The
  sentence says so.
- **Secure Score** is Microsoft's own measure. It adds up points for what's switched on, so it can be high while one serious
  problem is open.

The same sentence opens the client's Overview and Grade page, and is on its Our standard page and beside the verdict when
you review a month: *Tidewick Logistics is an E because of Sign-in and accounts: not syncing: last sync 5 days ago, and it's
below Our standard, with 12 of 24 promised checks missing.*

## What was done, when the letter hasn't moved

One problem can hold a letter where it is all year while dozens are fixed. So beside the grade it always says:

- how many problems were fixed, counted from the start of the twelve months the grade page shows, or from the client's first
  collection when that's later;
- which parts of the grade are better than they were then, and which are worse;
- what stands between the client and the next letter.

If nothing was fixed and no part got better, it says that too. The Overview, the client's home page, the monthly review
with its PDF and email, and the quarterly review and other reports with a verdict all have the same lines. Clients see them
wherever they see their grade. A copy that leaves a problem out speaks only of what's in it: the fixes it shows, the parts *in what this
report covers*, and the next step with *There may be more that isn't in this report*. It never says how many problems were
left out, how serious they are or which part they're in.
<!-- /since -->

## Twelve months of grades

The Grade page shows the grade on each of the last twelve month-ends, with this month so far at the end,
and says how it moved ("Rose from D to C in July"). Nothing extra is stored for it: each month's grade is worked
out from the findings that were open at that month-end (first seen by then, not yet fixed, and not an
accepted risk at the time), using each finding's current severity, the parts that are graded today and today's rules.
An accepted risk that was renewed or withdrawn later still counts as accepted for the months it was.
Months before the client's first collection aren't graded. Because resolved findings are kept
(*Settings → Data retention*), the history reaches back as far as they do.

<!-- since 2.23.0 -->
**A month keeps the grade its reports went out with.** When a month's reports are approved or sent, the grade in the
client's copy is kept, and that month is marked *sent*. Point at it to see how many checks could run then, and what the
grade would be if it were worked out today. Months sent before this update, and months nothing was sent for, are worked out
as above. *Rose from D to C* always compares months worked out today, so a change to the rules never reads as the client
getting better or worse.
<!-- /since -->

<!-- since 2.22.0 -->
## When you update to 2.22

Counting every serious problem gives some clients a lower grade although nothing changed at them. So if you had clients
before the update, **nothing changes until you say so**. Every grade, review and email goes on as before.

1. Open *See which clients' grades will change* on Today, Clients or Reviews. It lists each client with its grade now, the one
   it will get, and why. Everyone on your team who sees findings can open the list, for the clients they're given.
2. Fix or accept what you can, and tell the clients you want to hear it from you first.
3. Someone who can change settings presses **Start for every client**. It can't be switched back.

From then on your team and your clients see the new letters, and reviews take their words from them. For three months a
client whose letter is different only because of the rules says so (*A until 3 January 2027, when grades began to count more*),
instead of *Dropped from A to D*. A client whose copy leaves a problem out sees neither line, because the first would hint at
what it was. The twelve months of grades are all worked out by the new rules, so the row compares
like with like.

A month you approved before you pressed Start stays as it was, on the web and in the files that were sent. A new
install uses these rules from its first day and has nothing to start.
<!-- /since -->

## Compared with your other clients

The Grade page sets the client beside the other clients you can see, so you can say "better than 7 of the
11 clients of this size we look after" without naming any of them:

- Clients are compared with others of about the same size by licensed users (up to 24, 25 to 99, 100 to
  499, 500 or more). When fewer than two other clients are that size, every other client is used instead,
  and with fewer than two other clients in all, nothing is said.
  The card's heading says which it is: *Compared with your clients of a similar size*, or *Compared with
  your other clients*. The Overview's comparison (below) always uses every other client, so its usual
  range can differ from the median here.
- The figures are the median grade, Secure Score, users with MFA, open critical and high findings, and
  licence waste per licensed user a month, each marked better, worse or the same as the median. You only see
  the figures of the report areas you can open on the client.
  Open critical and high findings are only compared for clients where at least half of the checks could run.
- The others' figures are what was last worked out for the Clients list (they're refreshed after each
  collection and once a day); paused and archived clients are left out.
- Nothing about any client leaves your install, and no other client is ever named.

## Showing a client how they compare

The comparison above is for your team. **Peer comparison** is the one you can put in front of a client: their
grade, Secure Score, users with MFA, privileged accounts, open critical and high findings and licence waste per
user, each beside the usual range of your other clients, and whether they're ahead of most, in the usual range or
behind most. It's off until you choose it, in either place or both:

- **In a report.** Add the *Compared with other clients* block to a custom report, then send that report with the
  report plan of the clients who should get it. No starting design has the block.
- **On the client's home page.** Tick *How they compare* under **Settings → Client portal**, for every client, a
  group or one client.

Your team sees the same table on a client's Overview, under *Compared with your other clients*, whether or not the
client does.

What it says is kept to what can't give another client away:

- Each figure needs **at least five other clients** that have it. With fewer, it says there aren't enough clients
  to compare; when that's true of every figure, the comparison isn't shown at all.
- The **usual range** is the middle half of the other clients, with their median. No client is named or counted,
  and the lowest and highest are never shown.
- The range is rounded: percentages to the nearest five, counts to the nearest five from ten up, and waste per user
  to the nearest half of your currency. The client's own figure is shown as it is, and rounded the same way to say
  where it stands.
- The range is worked out **once a month**, on the first day of the month the worker runs, and stays as it was
  until the next. Archiving or deleting a client changes nothing until then, so nobody can take one client's
  figure from the difference. The client's own figures are always today's.
- Every other client counts, whatever its size, unless it was paused or archived or hadn't been collected in the 31
  days before. A client you add during a month gets a comparison from the next one.
- For each client, Office Sentry keeps only that rounded range and which clients are behind it.

A figure stays out for someone who can't open its report area on that client, and for a client whose month-end
review left it out. The grade is only compared where the client's page or report may show grades.

**Staff limited to some clients**, and client accounts that hold several, see a figure's range in two cases: when
they can open that figure on every client behind it, or when at least five of those clients are ones they can't.
Otherwise what they know of the rest would give away the ones they can't open, so it says there aren't enough
clients to compare. This holds on the Overview, the client's home page and its preview, and a custom report's page,
previews and downloads.

A report file made to be sent has the range whoever opens it: the comparison is there for the client who gets it.
So limited staff who open a file with the block from Report history, or are sent a copy, still see the range. Leave
the block out of the reports of clients they look after if that matters to you.

Two things to know before you switch it on. If you look after only six or seven clients who know each other,
someone could still guess at the range's ends from what they know of the others. And someone who writes the range
down each month can see it move when you gain or lose a client. Rounding and the monthly range blunt both, but
don't rule them out.

## Who sees it

The grade shows to staff roles that can see **Security findings and reviews** on the client, on the pages
they already open; a first-line role without findings sees no grade. Clients don't see the Grade page.
<!-- since 2.22.0 -->
A client sees its letter on its home page, and in its monthly review, custom reports and email, unless you switch off *Their
grade* under **Settings → Client portal** or grades in client reports under **Settings → Branding**.
<!-- /since -->
