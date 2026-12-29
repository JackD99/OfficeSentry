# Prices, seats, renewals and the year plan

What a client's licences cost, how many people and computers to bill, what to renew and what to plan for. It's all for your team:
clients never see your prices.

## Licence prices

**Settings → Licence prices** has what a client pays for each licence a month. It's used to cost licence waste, right-sizing savings,
renewals and *To propose*.

- A licence's price is your own when you've entered one, else Microsoft's US list price, plus **your margin**. List prices come with
  Office Sentry, are dated, and only apply when the currency is USD. You can turn them off.
- **Your margin** is one percentage on every price, negative for a discount. A client can have its own instead.
- Priced reports tell the team where their prices came from. Clients and downloads never see the margin.

**Import a price list** on the same page takes whatever your reseller exports, in any currency. The headings on the first row say which
column has the licence and which has the price, and a year's prices are divided by 12. You see every row and what will change before
anything is saved.

**Laptops**, at the foot of the page, is what you'd quote for a new one and the age you replace one at. The *Laptop replacement
plan* uses both. With no price it leaves the cost out.

## Seats to bill

If you charge by the person or the computer, **Planning → Seats to bill** says how many each client has this month, beside the number you agreed with them. It names everyone who counts and everyone who doesn't, with the reason, so you can check a number before you bill it and explain it afterwards.

It's for your team. Your clients never see it: not in the client portal, not in a report or an email. It doesn't send bills and it doesn't change anything in Autotask or in Microsoft 365. It needs no new permission from your clients.

### Seats at every client

**Seats to bill** lists your clients, the ones with more than you agreed first. For each it shows the count, the number agreed, how many were added and how many have gone since last month, and what it comes to at the price you agreed.

- Choose a month at the top. This month is as things are now. An earlier one is as things stood at its end.
- **XLSX** and **CSV** have every client with the agreed numbers and prices. They're for your team, not for a client.
- Paused clients are left out.

### Seats at one client

Open a client from that list, or **Seats to bill** on the client's Reports tab. Below the figures are:

- **Changed since** last month: who was added, who no longer counts, and why.
- **People counted** and **People left out**, then the same for computers, and for shared mailboxes if you charge for them. Everyone is in one of the two lists.

The **PDF**, **XLSX** and **CSV** on this page have the count and the names without the numbers or prices you agreed, and without your notes. You can send them to the client.

### Say what you agreed

On the client's page, under **What's agreed**, enter the number of people and computers in your contract, the price for each a month if you want amounts, and the month it starts. When the contract changes, enter the new numbers from the month they start. Earlier months keep the numbers they had.

### Choose what counts

**Settings → What counts as a seat** has the rules for all clients. As Office Sentry comes:

| | Counted | Left out |
|---|---|---|
| People | Anyone who can sign in and has a paid licence | Guests and members from another organisation, people blocked from signing in, the accounts behind shared mailboxes, rooms and equipment, service accounts, anyone with no licence or only free ones |
| Computers | Windows, Mac and Linux computers in Entra ID or Intune | Servers, personal computers, disabled ones, and ones not seen for 90 days. Phones and tablets never count |
| Shared mailboxes | Not charged for, unless you turn it on | Rooms and equipment |

You can count anyone who can sign in, licence or not, count only computers in Intune, change the number of days, count any of the kinds that are left out, and list the starts of names that aren't people, such as *scanner* or *reception*. A client's file gives your rules in words, so clients can read those too.

One client can have rules of its own: on its page, **Change the rules for this client**. Anything you leave the same as all clients follows that when it changes.

<!-- since 2.32.0 -->
Several clients that need the same can get it from their client group instead: [Settings for a group of clients](client-overrides.md#settings-for-a-group-of-clients).
<!-- /since -->

**One account or computer:** press **Change** beside it on the client's page to always count it or never count it, whatever the rules say, with a note of why.

Two things to know:

- Service, directory sync and emergency accounts are found by their names, such as *svc-backup* or *breakglass*. Check that nobody under **Service accounts** is a person.
- Microsoft lists some computers more than once, for example after one is set up again. Records with the same Windows name, or the same serial number, count as one computer. The others are listed as *Another record of the same computer*.

### When a count isn't known

A bill shouldn't rest on half an answer. A count shows **Not known**, with the reason, when what it's made of:

- failed to collect, was cut short or came back empty;
- is missing a part Microsoft refused, such as the computers in Intune;
- is more than a week old.

It then says what the last complete count was and when. It never shows a lower number because something is missing. Fix the client's connection or collect again, and the count comes back. The amount for the client waits too, because a total without one of its lines would be too low.

For a month that's over, the last complete collection of its final week is used, and the page says from which day.

### Keep a month as you billed it

Press **Record** on the client's page, or tick clients in the list and press **Record the ticked clients**. The figures, the names, the rules and the agreed numbers are kept as they are then, and nothing that happens later changes them. Next month is compared with what you recorded.

- If the count or the agreed number changed since you opened the page, nothing is recorded and you're asked to look again.
- If a number isn't known, the client's page can still record the month, with that line as *not known*. The list can't.
- If you change what's agreed for a month after recording it, the page says so and compares the recorded count with what's agreed now. The recorded month itself stays as it was.
- To correct a recorded month, press **Count it again**, then record it again and say why. Both versions stay.

The names in recorded months are kept for 25 months, then only the figures. Change that under **Settings → Data retention**, for all clients or one.

### Who can see seats

| To | You need | Who has it to start with |
|---|---|---|
| Open Seats to bill | *Seats to bill* on that client | Administrator, Team leader, Account manager |
| Download it | *Seats to bill* and *Download files* | The same |
| Enter what's agreed, record a month, change a client's rules | *Agree seats and record months* on that client | The same |
| Change the rules for all clients | *Settings* | Administrator |

A client role can't be given either. A role you had changed before the update keeps what you chose, so add them under **Settings → Roles** if you want them.

The activity log notes who changed an agreed number, a rule or an account, and who recorded a month. It says what was changed, not the number or the price. Deleting a client clears the names from its lines. API tokens, AI assistants and the support package never include agreed numbers or prices.

## Renewals to prepare

When a client's licences renew, you have a few days to get the number right. After that they pay for it until the next renewal. **Renewals to prepare** gives you one page for each renewal in the next 90 days: what's renewing and when, how many aren't used, who could move to a cheaper licence, who was given or lost one lately, and how many we'd suggest renewing, with what that costs.

It's for your team. Prices, costs and the suggestion never reach a client: not in the client portal, not in a report, an email, the API or an AI assistant. The one thing made for the client is a one-page PDF with the numbers and reasons, and no prices. It needs no new permission from your clients, and it changes nothing at Microsoft or your distributor.

### Renewals at every client

Open **Planning → Coming up** and choose **Renewals**. Everything one client has that renews on the same day is one renewal. What has already lapsed comes first, then the soonest.

- **To prepare** and **Prepared** show how far you've got.
- **Date not known** lists licences Microsoft gives no renewal date for, or gives one that has passed.
- **Renewals not known** lists clients whose subscriptions haven't been read or were refused, with the reason.
- Trials and free licences aren't listed, and nor are paused clients.

### Prepare a renewal

1. Open the client. If it has more than one renewal, choose the date at the top.
2. Check **How many to renew**. Each licence shows how many there are, how many aren't used, the number suggested, and what it costs a month now and would cost.
3. Change any number you don't agree with and say why. Your client reads the reason, so anything that looks like an amount of money in it is refused. Not every price can be told from a count of people, so read the page before you send it.
4. Press **Save these numbers**.
5. Press **PDF for the client to approve**, and send it. It has space for a name, a signature and a date.

**Forget these and go back to the suggestion** removes what was saved. If the licences or the suggestion change after you save, the page says what changed, so an old number doesn't go out.

### How the suggestion is worked out

It's the licences in use:

- the ones assigned,
- less those on accounts blocked from sign-in,
- less those on accounts nobody has signed in to for 90 days,
- less what the client's other subscriptions for the same licence cover.

These are the same numbers as **Licence waste**. If a licence renews on two dates, the spare ones come off the first renewal only, so they're never taken off twice. When more are in use than the client has, it suggests more.

**People who could move to a cheaper licence** come from **Licence right-sizing**. The suggestion doesn't count on them moving, because you need to ask them first. **Start from the numbers with those moves** takes them into account, and adds the cheaper licences to buy.

### When part of a renewal isn't known

- **No price.** A licence without one shows *Not priced*. It's left out of the cost, and the page names it. Add it under **Settings → Licence prices**.
- **No date.** The page says so, and the PDF says *Date to be confirmed*.
- **No count.** If Microsoft doesn't say how many are assigned, there's no suggestion. You can still type a number.
- **No sign-in dates.** They need Entra ID P1. Without it, unused accounts can't be found, so only blocked ones are taken off.
- **Old numbers.** The page says when licences or accounts were last read more than a week ago.

Microsoft doesn't say whether a subscription renews by itself, how long for, or at what price. Check that where you buy it. Licences can be taken off within 7 days of renewing. After that they can only be added until the next renewal.

### Who can prepare renewals

It uses the same two capabilities as [Seats to bill](#who-can-see-seats). *Seats to bill*, with the client's tenant and licence reports, opens it. *Agree seats and record months* saves numbers. Administrator, Team leader and Account manager have both to start with, and no client role can be given either. The PDF needs *Download files* too. The activity log says who saved a renewal and which date it was for, not the numbers.

## Year plan

Clients ask what they'll need to spend next year. **Year plan** puts it on one page for each client, by quarter: laptops to replace, licences that renew, Microsoft's deadlines, the projects we recommend, and anything you add yourself. It makes a one-page PDF for the client with only the lines and prices you choose.

It's for your team. It needs no new permission from your clients, reads nothing new, and changes nothing at Microsoft.

### Open the plan

Open a client, then **Reports → Year plan**, or search for *Year plan*. It covers four quarters from this one, or from the next when this one ends within 30 days. Change **Starts** to begin in any of the next four.

| Lines from | What's on the plan | Which quarter |
|---|---|---|
| Laptop replacement plan | Each laptop to replace | When it's due |
| Renewals | Each licence, at the cost of 12 months | Its next renewal date |
| Microsoft's changes | Each change that affects this client | Microsoft's date |
| Recommended projects | Each one your checks still call for, unless it's declined | None until you choose one |
| Added by your team | Your own lines | The one you choose |

Every line opens the record it came from. Nothing is copied: when a laptop is replaced or a change is finished, its line leaves the plan. If you had priced, moved, ticked or agreed it, the page names it under **No longer in its report** until you clear it.

A laptop or renewal is only ever on the plan once, even if you move it or a laptop is enrolled in Intune twice. Laptops in the same quarter are one line. Open **Change** to pick which of them to move or price.

A project or a Windows change can cover the same computers as the laptop lines. The page says so on those lines, so price each only once.

### Move, price and agree

Press **Change** on a line.

- **Quarter** moves it. You can move it back to when it's due.
- **Client's price** is what the client pays. For laptops it's for each one, and for a renewal it's for 12 months.
- **The client has agreed this** records who ticked it and when. For a project, it sets the project's own status to agreed.

If the number of licences to renew changes after you price it, the old price stops counting and the page asks you to type it again. A price typed for this year's renewal isn't used for next year's.

### Costs

- **Client's price** is one you typed.
- **Worked out** is a cost from **Settings → Licence prices** or the laptop price you set. That may be what you pay, so it never reaches the client.
- **Not priced** means nobody has given a price. It's never shown as £0, and every total says how many lines it leaves out.
- **Nothing to pay** is a licence you've decided not to renew.

### The client's version

1. Under **Client sees**, tick **Line** for each line they should see.
2. Tick **Price** where they should see it. You can only tick a price you typed.
3. Press **Save what the client sees**.
4. Press **PDF for the client**. Read it before you send it.

Nothing is ticked to start with. A ticked line with no price, or a price you didn't tick, shows *Price to follow*, and the total says how many items it leaves out. About 18 lines fit on one page, and the plan tells you when there are more.

The words on your own lines can go to the client, so anything in them that looks like an amount of money is refused. Not every wording can be caught, so read the page first.

The plan isn't in the client portal, scheduled emails, the API or an AI assistant. The PDF is the only thing made for the client.

### When part of the plan isn't known

- **A report couldn't be read.** The page says which, and the total leaves it out.
- **A laptop has no age**, or hasn't been seen lately. It's counted under **What to know**, not planned.
- **A Microsoft change couldn't be checked** for this client. That's counted there too.
- **A renewal has no date.** It's under **No quarter yet**, which isn't in the total.

### Who can use the year plan

| To | You need |
|---|---|
| Open it | *Seats to bill* and *Tenant and licence reports*, on that client |
| See laptop lines | *Devices and apps reports* too |
| See projects | *Recommended projects* too |
| Move, price, tick and add | *Agree seats and record months* |
| Mark a project as agreed | *Update projects* too |
| Download the PDF | *Download files* too |

No client role can be given *Seats to bill* or *Agree seats and record months*. If your role can't open one of the reports, the page says what's left out. You can't download the PDF if it has lines you can't open.

The activity log says who changed a plan and how many lines, not the prices or what they were called.
