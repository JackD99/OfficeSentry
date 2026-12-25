<!-- since 2.24.0 -->
# Year plan

Clients ask what they'll need to spend next year. **Year plan** puts it on one page for each client, by quarter: laptops to replace, licences that renew, Microsoft's deadlines, the projects we recommend, and anything you add yourself. It makes a one-page PDF for the client with only the lines and prices you choose.

It's for your team. It needs no new permission from your clients, reads nothing new, and changes nothing at Microsoft.

## Open it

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

## Move, price and agree

Press **Change** on a line.

- **Quarter** moves it. You can move it back to when it's due.
- **Client's price** is what the client pays. For laptops it's for each one, and for a renewal it's for 12 months.
- **The client has agreed this** records who ticked it and when. For a project, it sets the project's own status to agreed.

If the number of licences to renew changes after you price it, the old price stops counting and the page asks you to type it again. A price typed for this year's renewal isn't used for next year's.

## Costs

- **Client's price** is one you typed.
- **Worked out** is a cost from **Settings → Licence prices** or the laptop price you set. That may be what you pay, so it never reaches the client.
- **Not priced** means nobody has given a price. It's never shown as £0, and every total says how many lines it leaves out.
- **Nothing to pay** is a licence you've decided not to renew.

What your distributor bills you isn't used here.

## The client's version

1. Under **Client sees**, tick **Line** for each line they should see.
2. Tick **Price** where they should see it. You can only tick a price you typed.
3. Press **Save what the client sees**.
4. Press **PDF for the client**. Read it before you send it.

Nothing is ticked to start with. A ticked line with no price, or a price you didn't tick, shows *Price to follow*, and the total says how many items it leaves out. About 18 lines fit on one page, and the plan tells you when there are more.

The words on your own lines can go to the client, so anything in them that looks like an amount of money is refused. Not every wording can be caught, so read the page first.

The plan isn't in the client portal, scheduled emails, the API or an AI assistant. The PDF is the only thing made for the client.

## When something isn't known

- **A report couldn't be read.** The page says which, and the total leaves it out.
- **A laptop has no age**, or hasn't been seen lately. It's counted under **What to know**, not planned.
- **A Microsoft change couldn't be checked** for this client. That's counted there too.
- **A renewal has no date.** It's under **No quarter yet**, which isn't in the total.

## Who can use it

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
<!-- /since -->
