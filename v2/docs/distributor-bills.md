<!-- since 2.18.0 -->
# Distributors' bills

Your distributor bills you for the licences each client has. **Distributors' bills** in the menu compares that bill with what each client really has and shows only the differences: licences you pay for that aren't at the client, licences at the client that aren't on the bill, and prices that aren't the ones you entered.

It's for your team. Your clients never see it: not in the client portal, not in a report, an email or a link for an auditor. It doesn't change anything at your distributor or in Microsoft 365, and it needs no new permission from your clients.

## Add a bill

1. At your distributor, download the bill as a **CSV** with a line for each licence at each client. The one-page invoice isn't enough. If you only get an Excel workbook, open it and save it as CSV.
2. In **Distributors' bills**, press **Add a bill**, say which distributor it's from and choose the file. Use the same distributor name each month.
3. Check what was read. Compare **Comes to** with the total before tax on the invoice. Choose the month to compare it with, then press **Add the bill**.
4. Match the names it asks about. You're asked once for each distributor, and the next bill uses your answers.

A file can be up to 4 MB, with up to 10,000 rows.

### Which files it reads

The file's headings say which column is which, in any order. Office Sentry knows the headings of Microsoft's own reconciliation file and of Pax8's invoice items, which are published, and the words most other exports use. Other distributors don't publish what their files look like, so check the first one closely. If a column is missing or wrong, choose it under **Which column is which**. Your choice is remembered while that distributor's headings stay the same.

A bill needs the client's name, the product, how many, and what each line comes to before tax or the price of one. The dates each charge covers help a lot. If every date could be read either way round, such as 01/02/2026, you're asked which it is.

## Names are never guessed

A client is matched without asking when the bill has its Microsoft tenant ID or one of its domains, or when exactly one client here has the same name. A product is matched when it has a licence's own name or part number. When two could fit, or none does, you're asked. Names that look alike are offered first, but nothing is chosen for you.

Choose **Leave out** for a client you don't look after here, or a product that isn't a Microsoft 365 licence. To change an answer, open **Matched names** and press **Forget**.

## Read the differences

Open a month. Each difference shows what the bill says beside what the client has, the day the client was read, and the lines of the bill it comes from, with their row in the file.

| Result | What it means |
|---|---|
| Paying for too many | The bill has more licences than the client. It says what the extra ones cost a month. |
| Not on the bill | The client has more than the bill. If they buy them somewhere else, press **Bought elsewhere?** and say how many. |
| Price differs | The bill's price for one a month isn't the one you entered under **Licence prices**. That's the price before your margin. |
| Can't tell | Something isn't known, and it says what. It's never shown as a difference. |

This month is compared with what clients have now, and an earlier month with what they had at its end. A client's licences are the paid ones, assigned or not, without trials and free ones. If a client was last read over a week before, the result is *Can't tell*.

**XLSX** and **CSV** have everything that was compared, with what you pay. They're for your team, not for a client.

## Things a bill does

- **Part months.** When licences are added or removed during a month, distributors charge or refund part of it. Those lines are added to, or taken off, the full charge. A part-month charge on its own doesn't say how many licences there are now, so that shows *Can't tell*.
- **Credits.** Rebates, fees and credits count in what the bill comes to, never as licences.
- **Paid ahead.** A charge for longer than a month, such as a year, still counts in the months it covers.
- **Two distributors.** Add both bills. They're compared together. If a distributor billed you lately but not yet for this month, the page says so, and what it usually charges for isn't shown as missing.
- **Currencies.** If the file names no currency, you choose it. Amounts in different currencies are never added together or converted, and a price is only compared with yours in the same currency.
- **The same bill twice.** A bill that's already here is refused, even with its lines in another order. If you add a second, different bill from one distributor for one month, you say whether it goes beside the first or replaces it.

## What's kept, and how to delete it

Office Sentry keeps the lines it read, and not the file. A file you haven't finished adding is kept for a day, then deleted.

Bills are kept for **25 months**. Change that under **Settings → Data retention**. To delete one sooner, open the month, open the bill, and press **Delete this bill**. The names you matched are kept, and you can add the bill again. Bills are also in your [backups](backups.md) until those expire.

When you delete a client from Office Sentry, the lines matched to it are deleted from every bill, and so are the names matched to it. A name nobody ever matched can't be recognised as theirs, so delete those bills yourself if you need to.

## Who can see it

What you pay is more sensitive than most of what's here, and one bill is about many clients. So only an administrator has it to start with. You can give *Distributors' bills* to another role under **Settings → Roles**. It only works for someone who sees every client, and taking it away on one client takes it away on all. Downloading needs *Download files* too. A client role can't be given it.

The activity log says who added or deleted a bill and who matched names. It doesn't say which names, or any amount. The API, AI assistants and the support package never include a bill.
<!-- /since -->
