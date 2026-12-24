# Find inactive users in Microsoft 365

An account nobody uses is easy to break into without anyone noticing, and it often still holds a paid licence. Microsoft
has no ready-made report of them, but it does record when each account last signed in, so you can make one.

**You need** Entra ID P1 or P2 in the tenant (Business Premium and E3 include P1), and an account with the Reports Reader role.

## In the Entra admin centre

1. Open **Entra ID → Users** in the [Entra admin centre](https://entra.microsoft.com).
2. Choose **Manage view → Edit columns**, add **Last interactive sign-in time** and save.
3. Choose **Add filter**, pick the same column, set the operator to **<=** and give a date, such as 90 days ago.

It's fine for a quick look. The catch is that this column also moves when a sign-in **fails**. An account someone is guessing
passwords on looks busy, even though its owner left last year.

## With PowerShell, using successful sign-ins

This lists enabled accounts with no successful sign-in for 90 days. It leaves out accounts made in the last 30 days, which may
belong to people who haven't started yet.

It uses the Microsoft Graph PowerShell module (`Install-Module Microsoft.Graph -Scope CurrentUser`) and only reads. The first
time, an administrator has to approve the two permissions it asks for, and both of those are read-only too.

```powershell
Connect-MgGraph -Scopes "User.Read.All", "AuditLog.Read.All"
$cutoff = (Get-Date).AddDays(-90)

Get-MgUser -All -Property UserPrincipalName, UserType, AccountEnabled, CreatedDateTime,
    AssignedLicenses, SignInActivity |
    Where-Object { $_.AccountEnabled -and $_.CreatedDateTime -lt (Get-Date).AddDays(-30) } |
    Where-Object {
        $last = $_.SignInActivity.LastSuccessfulSignInDateTime
        -not $last -or $last -lt $cutoff
    } |
    Select-Object UserPrincipalName, UserType, CreatedDateTime,
        @{ Name = "LastSignIn"; Expression = { $_.SignInActivity.LastSuccessfulSignInDateTime } },
        @{ Name = "Licences"; Expression = { $_.AssignedLicenses.Count } } |
    Export-Csv inactive-users.csv -NoTypeInformation
```

**If `LastSignIn` is empty for everyone,** don't use the list. Update the module (`Update-Module Microsoft.Graph`), open a new
PowerShell window and run it again: some versions have left the sign-in dates out, which makes every account look unused.

**If it's empty for one account,** the account has never signed in, or last did so before December 2023, when Microsoft
started recording successful sign-ins. The date can also be up to a day behind.

## Before you block anything

Some accounts are meant to be quiet. Check for these first:

- **Emergency admin accounts,** which should almost never sign in.
- **Shared mailboxes and meeting rooms.** Their accounts don't need to sign in at all, so block sign-in rather than delete them.
- **People on long leave.** Ask their manager.
- **Accounts a device or script uses.** Look at the sign-in logs before you decide.

Then block sign-in, wait a few weeks, and remove the licence and the account if nobody asks. Start with administrators, then
accounts with a paid licence.

## Every client, every night

Office Sentry's **Inactive accounts** report makes this list for every client each night, administrators and licensed accounts
first. It covers:

- members and guests with no sign-in for 90 days, or never used and over 30 days old
- guest invitations nobody accepted after 30 days
- blocked accounts that still hold a licence or an admin role.

A client without Entra ID P1 shows as **Not checked** rather than as having none. **Licence waste** puts a price on the licences
these accounts hold, and **Leavers, fully closed** shows what is still open on each blocked account.

[Open Inactive accounts in the demo](https://demo.officesentry.co.uk/across/inactive) ·
[Find unused licences](unused-licences.md) · [Every Microsoft 365 report](reports.md) ·
[Install Office Sentry](../../../README.md#quick-start)

Checked on 24 December 2026 against Microsoft's pages on
[inactive accounts](https://learn.microsoft.com/en-us/entra/identity/monitoring-health/howto-manage-inactive-user-accounts),
[Get-MgUser](https://learn.microsoft.com/en-us/powershell/module/microsoft.graph.users/get-mguser) and
[the sign-in dates it records](https://learn.microsoft.com/en-us/graph/api/resources/signinactivity).
