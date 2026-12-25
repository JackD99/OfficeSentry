# Client grades

Every client gets a grade from **A** to **E**: one letter to put in front of a client, worked out the same
way for everyone, with the rules published so you can explain exactly why a client is a C and what would
make it a B. The grade sits beside the client's name on every page about them and on the Clients page,
first among the figures on their Overview, and on its own page (**Grade**, from that figure) with how it was
worked out, twelve months of history and how the client compares with others you look after.

## How a grade is worked out

**Five parts.** The checks are grouped into five parts. Checks about cost, capacity and housekeeping
(unused licences and Cloud PCs, storage quotas, directory sync, a blocked manager), and those only some clients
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

**A part's grade is its worst open finding.** A critical finding makes the part an **E**, a high finding
a **D**, a medium one a **C**, only low findings a **B**, and a part whose every check passed is an
**A**. The page says so when an A rests on accepted risks or on checks that couldn't run. Accepted risks
are set aside first, so a risk the client has signed off doesn't count against them, and an *info*
finding is a note, not a problem, so it doesn't count either. Each finding counts at its check's
severity, the one shown on the Findings tab.

<!-- since 2.22.0 -->
**Leaving something out of a client's review doesn't change the letter.** The client's grade counts every check, as your
team's does. Some checks don't count towards a grade at all, so whenever something was left out, the client's home page says
*It may not count everything we found.* It never says how many problems were left out, and *How you compare* then has no
figure for open findings.
<!-- /since -->

<!-- since 2.20.0 -->
The Grade page says how many critical and high risks were accepted, so set aside, and the client's Overview says how many
checks the letter is from.
<!-- /since -->

**A part needs half its checks.** A part is only graded when at least half its checks could run. A client
without Intune has no Devices grade, a client without Entra ID P1 may have no Sign-in grade, and nothing is
graded before the first collection. The part says why, and the grade comes from the parts that were graded;
if fewer than half of all the counted checks could run, the page says so beside the letter.

**The grade is the worst part.** One critical gap keeps a client out of A and B, whatever else is in good
shape. A critical finding counts even in a part that isn't graded: the client is an E, and the grade's
sentence names that part. Each part says what moves it: fix the checks at its worst level and it takes its
next grade. The Grade page's *Next step* is the grade the client gets once the worst part's checks are fixed,
and *How the grade is worked out* lists those checks.

Only `admin_mfa` (an admin without MFA) is ever critical, so an E always means that: every other check is at
most high. The [check catalogue](checks.md) has every check's severity.

## Twelve months of grades

The Grade page shows the grade on each of the last twelve month-ends, with this month so far at the end,
and says how it moved ("Rose from D to C in July"). Nothing extra is stored for it: each month's grade is worked
out from the findings that were open at that month-end (first seen by then, not yet fixed, and not an
accepted risk at the time), using each finding's current severity and the parts that are graded today.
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
